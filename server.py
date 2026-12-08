"""
FastAPI app exposing the authoring service three ways:

  /mcp/<customer-key>   MCP (streamable HTTP, stateless) — for Claude, ChatGPT, …
  /api/v1/...           REST twin, `Authorization: Bearer <customer-key>`
  /gallery, /thumbs/... public avatar/background gallery and thumbnails

Run:  .venv/bin/uvicorn server:app --port 8000
"""

import contextlib
import html
import json

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from catalog import AVATAR_LIBRARY, BACKGROUNDS, get_avatar, get_background, thumbnail_jpeg
from config import Customer, get_settings
from service import MOCK_LEARNER_GROUPS, ServiceError, SimulationService

KEY_HEADER = "x-skillwell-customer-key"

settings = get_settings()
service = SimulationService(settings=settings)

# ─────────────────────────────────────────────────────────────────────────────
# Authoring know-how. Lives in the server (not only in a Claude skill) so every
# MCP client — Claude, ChatGPT, Copilot — gets the same guided experience.
# ─────────────────────────────────────────────────────────────────────────────

INSTRUCTIONS = """\
Skillwell Conversational Simulations: create roleplay training simulations where a learner talks, by voice, to a
lifelike AI avatar (HeyGen) and then gets scored feedback on the soft skills you choose.

How to help an author (an L&D designer, trainer or manager):
1. Understand the scenario before generating. You need: the topic (the situation to practise),
   the industry, and the learner's role. Ask briefly for whatever is missing; 1-3 short questions,
   not a form. Optional: skills to assess (max 5), the avatar's goal, tone hints, a pass mark, and the
   language learners practise in (default English).
2. Before generating, show the author a short summary of what you will create and wait for their OK:
   topic, industry, learner role, and any optional choices they gave (skills, avatar, the avatar's
   goal, tone, pass mark, language); say that anything not listed will be generated. Adjust it if they change
   something. Never call generate_simulation without that confirmation.
3. Once confirmed, call generate_simulation. It writes the skills, picks an avatar, writes the
   avatar's persona briefing, opening line, learner intro, preparation notes and a name. It takes ~15-30 seconds.
4. Show the author a concise summary: name, skills, avatar (name + thumbnail_url), the avatar's goal,
   the opening line, the preparation notes, and the preview_url. Don't paste the whole persona_prompt unless asked.
   Preparation notes are what the learner reads beside the avatar during the conversation: a title, their
   role, the situation, objectives and key facts. The avatar is told the key facts too, so it stays
   consistent with them. If preparation_notes is null, call regenerate(part="preparation_notes").
5. Invite them to try the preview_url themselves (voice, in a browser, about 2 minutes) — it is the
   best way to judge the avatar. Preview runs are tagged as tests and kept out of results.
6. Iterate on feedback:
   - "make them angrier / more sarcastic / calmer" -> regenerate(part="briefing", context_hint="...")
   - a precise wording change -> update_simulation(persona_prompt=... or opening_line=...)
   - changes to the notes ("add a fact about the bonus", "fewer objectives") -> update_simulation with the
     whole preparation_notes object, or regenerate(part="preparation_notes") to start again
   - "show me other avatars" -> list_avatars (returns images + a gallery_url to share), then
     update_simulation(avatar_id=...), then regenerate(part="briefing") if the name changed.
   Always read the `warnings` in update/regenerate responses and act on them or tell the author.
7. When they're happy: publish_simulation -> share the share_url. Optionally assign_learners (mocked).
8. Later, get_results shows scores, per-skill averages and feedback; use it to suggest improvements.

Languages: pass language (an ISO code such as "ja", "es", "de") to generate_simulation for a non-English
simulation. The avatar then speaks only that language, and the opening line, learner intro, simulation name,
generated skill names, preparation notes and scoring feedback are written in it. The persona_prompt and avatar_goal
stay in English for the author. You can describe the scenario in English. Skill names you pass in are kept as
given, so translate them yourself if learners should see them in the target language. The learner app's
buttons stay in English. To switch an existing simulation's language, call update_simulation(language=...) and
then act on its warnings (regenerate briefing, overview and name; regenerate or translate the skills).

Rules: never invent avatar ids — use list_avatars. Simulation ids are per account.
If a call fails with a daily limit, tell the author plainly; don't retry in a loop.
"""

mcp = MCPServer(
    name="skillwell-conversational-simulations",
    title="Skillwell Conversational Simulations",
    instructions=INSTRUCTIONS,
    version="0.1.0",
)


def _customer_from_ctx(ctx: Context) -> Customer:
    # The HTTP request carrying this MCP message (set by the streamable-HTTP transport);
    # CustomerKeyPath put the key from the connector URL into this header.
    request = ctx.request_context.request
    key = request.headers.get(KEY_HEADER) if request is not None else None
    customer = settings.customer_by_key(key)
    if not customer:
        raise ToolError("This connector URL has no valid Skillwell key. Ask Skillwell for your personal connector URL.")
    return customer


def _call(fn, *args, **kwargs) -> str:
    try:
        return json.dumps(fn(*args, **kwargs), ensure_ascii=False, indent=1)
    except ServiceError as e:
        raise ToolError(e.message) from None


READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def list_avatars(ctx: Context, industry: str | None = None) -> list:
    """List the avatars a simulation can use, with thumbnail images and a gallery_url to share
    with the author. Optionally filter by industry (avatars tagged 'any' always match)."""
    _customer_from_ctx(ctx)
    data = service.list_avatars(industry)
    images = [Image(data=thumbnail_jpeg(get_avatar(a["avatar_id"])["image_path"], 256), format="jpeg") for a in data["avatars"]]
    order = "Images below are in the same order as the avatars list."
    return [json.dumps(data, indent=1) + "\n" + order, *images]


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def list_backgrounds(ctx: Context) -> list:
    """List the backgrounds for the live session, with thumbnails. Only visible for avatars whose
    supports_background_swap is true."""
    _customer_from_ctx(ctx)
    data = service.list_backgrounds()
    images = [
        Image(data=thumbnail_jpeg(get_background(b["background_id"])["image_path"], 256), format="jpeg")
        for b in data["backgrounds"]
        if b["thumbnail_url"]
    ]
    return [json.dumps(data, indent=1) + "\nImages are the backgrounds that have a thumbnail, in order.", *images]


@mcp.tool(annotations=WRITE, structured_output=False)
def generate_simulation(
    ctx: Context,
    topic: str,
    industry: str,
    learner_role: str,
    skills: list[str] | None = None,
    avatar_id: str | None = None,
    avatar_name: str | None = None,
    background_id: str | None = None,
    context_hint: str = "",
    goal_hint: str = "",
    pass_threshold: int | None = None,
    simulation_name: str | None = None,
    language: str = "en",
) -> str:
    """Create a complete draft simulation. Required: topic (the situation, e.g. 'angry hotel guest whose
    room isn't ready'), industry, learner_role (who the learner plays). Anything optional you leave out is
    generated. context_hint steers the avatar's behaviour ('very impatient'); goal_hint pins what the avatar
    wants ('a refund and to feel heard'); pass_threshold (0-100) enables pass/fail. language is the ISO code
    the learner practises in (default "en"; e.g. "ja", "es", "fr", "de", "zh", "ko", "pt"). Returns the draft
    including preview_url. Takes ~15-30s."""
    customer = _customer_from_ctx(ctx)
    return _call(
        service.generate_simulation,
        customer,
        topic=topic,
        industry=industry,
        learner_role=learner_role,
        skills=skills,
        avatar_id=avatar_id,
        avatar_name=avatar_name,
        background_id=background_id,
        context_hint=context_hint,
        goal_hint=goal_hint,
        pass_threshold=pass_threshold,
        simulation_name=simulation_name,
        language=language,
    )


@mcp.tool(annotations=WRITE, structured_output=False)
def regenerate(
    ctx: Context, simulation_id: str, part: str, context_hint: str | None = None, goal_hint: str | None = None
) -> str:
    """Regenerate one part of a simulation with AI: part is one of skills, avatar, briefing, overview, name,
    preparation_notes.
    For 'briefing', pass context_hint (e.g. 'more sarcastic, interrupts a lot') and/or goal_hint to steer it.
    Returns the simulation plus warnings about other parts that may now be stale."""
    customer = _customer_from_ctx(ctx)
    return _call(service.regenerate, customer, simulation_id, part, context_hint, goal_hint)


@mcp.tool(annotations=WRITE, structured_output=False)
def update_simulation(
    ctx: Context,
    simulation_id: str,
    simulation_name: str | None = None,
    topic: str | None = None,
    industry: str | None = None,
    learner_role: str | None = None,
    skills: list[str] | None = None,
    avatar_id: str | None = None,
    avatar_name: str | None = None,
    background_id: str | None = None,
    persona_prompt: str | None = None,
    opening_line: str | None = None,
    avatar_goal: str | None = None,
    learner_overview: str | None = None,
    pass_threshold: int | None = None,
    disable_pass_fail: bool = False,
    language: str | None = None,
    preparation_notes: dict | None = None,
) -> str:
    """Edit fields of a simulation directly (only the ones you pass change). Works on drafts and published
    simulations — changes reach the live link immediately. Use disable_pass_fail=true to turn pass/fail off.
    Read the returned warnings: e.g. changing skills or avatar_name means the briefing should be regenerated.
    preparation_notes replaces the whole notes object: {"title", "role", "situation", "objectives": [...],
    "key_facts": [...]}; every field is required, lists need at least one item (limits: title 120 characters,
    role 256, situation 512, each objective or key fact 256)."""
    customer = _customer_from_ctx(ctx)
    fields = dict(
        simulation_name=simulation_name, topic=topic, industry=industry, learner_role=learner_role,
        skills=skills, avatar_id=avatar_id, avatar_name=avatar_name, background_id=background_id,
        persona_prompt=persona_prompt, opening_line=opening_line, avatar_goal=avatar_goal,
        learner_overview=learner_overview, language=language, preparation_notes=preparation_notes,
    )
    changes = {k: v for k, v in fields.items() if v is not None}
    if disable_pass_fail:
        changes["pass_threshold"] = None
    elif pass_threshold is not None:
        changes["pass_threshold"] = pass_threshold
    return _call(service.update_simulation, customer, simulation_id, changes)


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def get_simulation(ctx: Context, simulation_id: str) -> str:
    """Get one simulation in full, including persona_prompt, preview_url and (if published) share_url."""
    return _call(service.get_simulation, _customer_from_ctx(ctx), simulation_id)


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def list_simulations(ctx: Context, include_archived: bool = False) -> str:
    """List this account's simulations (newest first) with status and number of learner attempts."""
    return _call(service.list_simulations, _customer_from_ctx(ctx), include_archived)


@mcp.tool(annotations=WRITE, structured_output=False)
def publish_simulation(ctx: Context, simulation_id: str) -> str:
    """Publish a draft so learners can use it. Returns the share_url to give to learners."""
    return _call(service.publish_simulation, _customer_from_ctx(ctx), simulation_id)


@mcp.tool(
    annotations=WRITE,
    structured_output=False,
    description="Assign learners by email and/or group names (prototype: recorded only, no invitations are sent). "
    f"Available groups: {', '.join(MOCK_LEARNER_GROUPS)}.",
)
def assign_learners(
    ctx: Context, simulation_id: str, emails: list[str] | None = None, groups: list[str] | None = None
) -> str:
    return _call(service.assign_learners, _customer_from_ctx(ctx), simulation_id, emails, groups)


@mcp.tool(annotations=READ_ONLY, structured_output=False)
def get_results(
    ctx: Context,
    simulation_id: str,
    include_test_runs: bool = False,
    include_transcripts: bool = False,
    limit: int = 20,
) -> str:
    """Learner results for a simulation: attempt count, average score, pass rate, average per-skill scores,
    and the latest attempts with feedback. include_transcripts=true adds the conversations (long)."""
    return _call(
        service.get_results, _customer_from_ctx(ctx), simulation_id, include_test_runs, include_transcripts, limit
    )


@mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True), structured_output=False)
def archive_simulation(ctx: Context, simulation_id: str) -> str:
    """Archive a simulation: its preview and share links stop working. Results are kept. Confirm with the author first."""
    return _call(service.archive_simulation, _customer_from_ctx(ctx), simulation_id)


@mcp.prompt(
    name="author_simulation",
    title="Create a Conversational Simulation",
    description="Guided flow to design, preview and publish a voice roleplay simulation with an AI avatar.",
)
def author_simulation(idea: str = "") -> str:
    opening = f'The author\'s idea: "{idea}".' if idea else "Start by asking what situation they want learners to practise."
    return (
        "Help me create a Skillwell Conversational Simulation using the skillwell-conversational-simulations tools.\n"
        f"{opening}\n\n{INSTRUCTIONS}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# HTTP app: MCP mount + REST + gallery
# ─────────────────────────────────────────────────────────────────────────────

mcp_app = mcp.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    # The secret key in the URL is the gate. DNS-rebinding protection only allows
    # localhost by default, which would block the tunnel / EC2 hostnames.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


api = FastAPI(title="Skillwell Conversational Simulations API", version="0.1.0", lifespan=lifespan)


@api.exception_handler(ServiceError)
async def _service_error(_request: Request, exc: ServiceError):
    return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.http_status)


def rest_customer(authorization: str | None = Header(default=None)) -> Customer:
    key = authorization.removeprefix("Bearer ").strip() if authorization else None
    customer = settings.customer_by_key(key)
    if not customer:
        raise HTTPException(401, "Missing or invalid 'Authorization: Bearer <customer-key>'.")
    return customer


class GenerateBody(BaseModel):
    topic: str
    industry: str
    learner_role: str
    skills: list[str] | None = None
    avatar_id: str | None = None
    avatar_name: str | None = None
    background_id: str | None = None
    context_hint: str = ""
    goal_hint: str = ""
    pass_threshold: int | None = None
    simulation_name: str | None = None
    language: str = "en"


class RegenerateBody(BaseModel):
    part: str
    context_hint: str | None = None
    goal_hint: str | None = None


class AssignBody(BaseModel):
    emails: list[str] | None = None
    groups: list[str] | None = None


@api.get("/api/v1/avatars")
def rest_list_avatars(industry: str | None = None, _c: Customer = Depends(rest_customer)):
    return service.list_avatars(industry)


@api.get("/api/v1/backgrounds")
def rest_list_backgrounds(_c: Customer = Depends(rest_customer)):
    return service.list_backgrounds()


@api.post("/api/v1/simulations", status_code=201)
def rest_generate(body: GenerateBody, c: Customer = Depends(rest_customer)):
    return service.generate_simulation(c, **body.model_dump())


@api.get("/api/v1/simulations")
def rest_list(include_archived: bool = False, c: Customer = Depends(rest_customer)):
    return service.list_simulations(c, include_archived)


@api.get("/api/v1/simulations/{simulation_id}")
def rest_get(simulation_id: str, c: Customer = Depends(rest_customer)):
    return service.get_simulation(c, simulation_id)


@api.patch("/api/v1/simulations/{simulation_id}")
def rest_update(simulation_id: str, changes: dict, c: Customer = Depends(rest_customer)):
    """JSON body of fields to change. `"pass_threshold": null` disables pass/fail."""
    return service.update_simulation(c, simulation_id, changes)


@api.post("/api/v1/simulations/{simulation_id}/regenerate")
def rest_regenerate(simulation_id: str, body: RegenerateBody, c: Customer = Depends(rest_customer)):
    return service.regenerate(c, simulation_id, body.part, body.context_hint, body.goal_hint)


@api.post("/api/v1/simulations/{simulation_id}/publish")
def rest_publish(simulation_id: str, c: Customer = Depends(rest_customer)):
    return service.publish_simulation(c, simulation_id)


@api.post("/api/v1/simulations/{simulation_id}/assign")
def rest_assign(simulation_id: str, body: AssignBody, c: Customer = Depends(rest_customer)):
    return service.assign_learners(c, simulation_id, body.emails, body.groups)


@api.get("/api/v1/simulations/{simulation_id}/results")
def rest_results(
    simulation_id: str,
    include_test_runs: bool = False,
    include_transcripts: bool = False,
    limit: int = 20,
    c: Customer = Depends(rest_customer),
):
    return service.get_results(c, simulation_id, include_test_runs, include_transcripts, limit)


@api.post("/api/v1/simulations/{simulation_id}/archive")
def rest_archive(simulation_id: str, c: Customer = Depends(rest_customer)):
    return service.archive_simulation(c, simulation_id)


@api.get("/thumbs/avatar/{avatar_id}.jpg")
def avatar_thumb(avatar_id: str):
    avatar = get_avatar(avatar_id)
    if not avatar:
        raise HTTPException(404)
    return Response(thumbnail_jpeg(avatar["image_path"], 480), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"})


@api.get("/thumbs/background/{background_id}.jpg")
def background_thumb(background_id: str):
    bg = get_background(background_id)
    if not bg or not bg["image_path"]:
        raise HTTPException(404)
    return Response(thumbnail_jpeg(bg["image_path"], 640), media_type="image/jpeg",
                    headers={"Cache-Control": "public, max-age=86400"})


@api.get("/gallery", response_class=HTMLResponse)
def gallery():
    def card(img_url, title, lines):
        meta = "".join(f"<div class='meta'>{html.escape(line)}</div>" for line in lines)
        return (
            f"<figure><img src='{img_url}' alt='{html.escape(title)}' loading='lazy'>"
            f"<figcaption><strong>{html.escape(title)}</strong>{meta}</figcaption></figure>"
        )

    avatars = "".join(
        card(
            f"/thumbs/avatar/{a['id']}.jpg",
            a["name"],
            [f"Industry: {a['industry']}",
             "Background swap: yes" if a["green_screen"] else "Background swap: no (scene baked in)",
             f"avatar_id: {a['id']}"],
        )
        for a in AVATAR_LIBRARY
    )
    backgrounds = "".join(
        card(f"/thumbs/background/{b['id']}.jpg", b["name"], [f"background_id: {b['id']}"])
        for b in BACKGROUNDS
        if b["image_path"]
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Avatar Gallery</title>
<style>
:root{{--fg:#1d2430;--muted:#5b6575;--bg:#f6f8fa;--card:#fff;--line:#e3e8ee;--accent:#005e8d}}
@media (prefers-color-scheme:dark){{:root{{--fg:#e8edf3;--muted:#9aa6b4;--bg:#12161c;--card:#1b2129;--line:#2a323d;--accent:#5fb3e0}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--fg);background:var(--bg)}}
main{{max-width:1100px;margin:0 auto;padding:28px 16px 48px}}h1{{margin:0 0 4px;font-size:24px}}
h2{{margin:32px 0 12px;font-size:17px;color:var(--accent)}}p{{margin:0;color:var(--muted)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:14px}}
figure{{margin:0;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}}
img{{display:block;width:100%;aspect-ratio:4/3;object-fit:cover;background:var(--line)}}
figcaption{{padding:10px 12px}}.meta{{color:var(--muted);font-size:12.5px;overflow-wrap:anywhere}}
</style></head><body><main>
<h1>Skillwell Conversational Simulation avatars</h1>
<p>Tell your AI assistant which avatar you want by name or avatar_id. You'll meet them live through the draft's preview link.</p>
<h2>Avatars</h2><div class="grid">{avatars}</div>
<h2>Backgrounds</h2><p>Only visible for avatars marked "Background swap: yes".</p>
<div class="grid" style="margin-top:12px">{backgrounds}</div>
</main></body></html>"""


@api.get("/healthz")
def healthz():
    return {"ok": True}


api.mount("/", mcp_app)


class CustomerKeyPath:
    """Rewrites /mcp/<key>[/...] to /mcp and carries the key as a header the
    tools read. Unknown keys get 404 so a bad URL fails at connect time."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope["path"]
            if path == "/mcp" or path == "/mcp/":
                return await _plain(send, 404, "Use your personal connector URL: /mcp/<your-key>")
            if path.startswith("/mcp/"):
                key = path[len("/mcp/"):].strip("/").split("/")[0]
                if not settings.customer_by_key(key):
                    return await _plain(send, 404, "Unknown connector URL.")
                headers = [(k, v) for k, v in scope["headers"] if k.lower() != KEY_HEADER.encode()]
                headers.append((KEY_HEADER.encode(), key.encode()))
                scope = dict(scope, path="/mcp", raw_path=b"/mcp", headers=headers)
        await self.app(scope, receive, send)


async def _plain(send, status: int, text: str):
    body = text.encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


app = CustomerKeyPath(api)
