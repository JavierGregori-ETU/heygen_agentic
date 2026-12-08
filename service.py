"""
The service layer: one method per MCP tool / REST endpoint, plus the few
learner-side operations the Streamlit app needs. MCP and REST are thin
wrappers over this — all validation, ownership checks and caps live here.

Every author-facing method takes the calling `Customer` and only ever sees
that customer's simulations; someone else's id behaves exactly like a
missing one so ids don't leak across customers.
"""

import re
import secrets
import uuid

from catalog import AVATAR_LIBRARY, BACKGROUNDS, LANGUAGES, get_avatar, get_background
from config import Customer, Settings, get_settings
from simulation_builder import SimulationBuilder, normalize_preparation_notes
from store import LimitExceeded, Store, context_hash, context_name, now_iso

REGENERATABLE_PARTS = ("skills", "avatar", "briefing", "overview", "name", "preparation_notes")

# field -> (type check, description) for update_simulation
EDITABLE_FIELDS = {
    "simulation_name": str,
    "topic": str,
    "industry": str,
    "learner_role": str,
    "skills": list,
    "avatar_id": str,
    "avatar_name": str,
    "background_id": str,
    "persona_prompt": str,
    "opening_line": str,
    "avatar_goal": str,
    "learner_overview": str,
    "context_hint": str,
    "goal_hint": str,
    "pass_threshold": (int, type(None)),
    "language": str,
    "preparation_notes": dict,
}

# Changing any of these makes the generated briefing / learner overview stale.
_BRIEFING_INPUTS = {"topic", "industry", "learner_role", "skills", "avatar_name", "context_hint", "goal_hint", "language"}
_OVERVIEW_INPUTS = {"topic", "industry", "learner_role", "skills", "avatar_name", "language"}
_NOTES_INPUTS = _BRIEFING_INPUTS | {"persona_prompt"}


def heygen_prompt(sim: dict) -> str:
    """What the avatar is briefed with: the persona prompt plus the key facts the
    learner reads in the Preparation Notes, so the avatar never contradicts them."""
    facts = (sim.get("preparation_notes") or {}).get("key_facts") or []
    if not facts:
        return sim["persona_prompt"]
    lines = "\n".join(f"- {fact}" for fact in facts)
    return (
        f"{sim['persona_prompt']}\n\nFacts the other person has been given before this conversation. "
        f"They are true; stay consistent with them:\n{lines}"
    )

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

MOCK_LEARNER_GROUPS = [
    "Sales Team",
    "Customer Support — EMEA",
    "New Hires — Q3 2026",
    "Team Leads",
]


class ServiceError(Exception):
    """An error the caller (human or AI) can act on. `code` maps to HTTP status."""

    STATUS = {"not_found": 404, "invalid": 400, "limit_exceeded": 429, "generation_failed": 502, "conflict": 409}

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)

    @property
    def http_status(self) -> int:
        return self.STATUS.get(self.code, 400)


class SimulationService:
    def __init__(self, store: Store | None = None, settings: Settings | None = None, builder_factory=SimulationBuilder):
        self.settings = settings or get_settings()
        self.store = store or Store(self.settings.data_dir)
        self._builder_factory = builder_factory

    # ── URLs ─────────────────────────────────────────────────────────────────
    def gallery_url(self) -> str:
        return f"{self.settings.public_api_url}/gallery"

    def avatar_thumbnail_url(self, avatar_id: str) -> str:
        return f"{self.settings.public_api_url}/thumbs/avatar/{avatar_id}.jpg"

    def background_thumbnail_url(self, background_id: str) -> str:
        return f"{self.settings.public_api_url}/thumbs/background/{background_id}.jpg"

    def preview_url(self, sim: dict) -> str:
        return f"{self.settings.learner_app_url}/?sim={sim['id']}&preview={sim['preview_token']}"

    def share_url(self, sim: dict) -> str:
        return f"{self.settings.learner_app_url}/?sim={sim['id']}"

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _builder(self, customer: Customer) -> SimulationBuilder:
        try:
            self.store.consume(customer.id, "generation_calls", self.settings.generation_calls_per_day)
        except LimitExceeded as e:
            raise ServiceError("limit_exceeded", str(e)) from None
        return self._builder_factory()

    def _owned(self, customer: Customer, sim_id: str) -> dict:
        sim = self.store.load_simulation(sim_id)
        if not sim or sim.get("customer_id") != customer.id:
            raise ServiceError("not_found", f"No simulation with id '{sim_id}'. Use list_simulations to see yours.")
        return sim

    def _editable(self, customer: Customer, sim_id: str) -> dict:
        sim = self._owned(customer, sim_id)
        if sim["status"] == "archived":
            raise ServiceError("conflict", "This simulation is archived and can no longer be changed.")
        return sim

    def _save(self, sim: dict) -> None:
        sim["updated_at"] = now_iso()
        self.store.save_simulation(sim)

    def public_view(self, sim: dict) -> dict:
        """What authors (and their AI) see: no internals, plus derived URLs."""
        hidden = {"customer_id", "preview_token", "heygen_context", "avatar_image_path", "background_image_path"}
        view = {k: v for k, v in sim.items() if k not in hidden}
        view.setdefault("language", "en")
        view.setdefault("preparation_notes", None)
        view["avatar_thumbnail_url"] = self.avatar_thumbnail_url(sim["avatar_id"])
        view["preview_url"] = self.preview_url(sim) if sim["status"] != "archived" else None
        view["share_url"] = self.share_url(sim) if sim["status"] == "published" else None
        return view

    @staticmethod
    def _require_text(**fields) -> None:
        missing = [k for k, v in fields.items() if not (isinstance(v, str) and v.strip())]
        if missing:
            raise ServiceError("invalid", f"Missing required field(s): {', '.join(missing)}.")

    @staticmethod
    def _validate_skills(skills) -> list[str]:
        if not isinstance(skills, list) or not skills or not all(isinstance(s, str) and s.strip() for s in skills):
            raise ServiceError("invalid", "skills must be a non-empty list of skill names.")
        if len(skills) > 5:
            raise ServiceError("invalid", "Use at most 5 skills — scoring gets noisy beyond that.")
        return [s.strip() for s in skills]

    @staticmethod
    def _validate_threshold(value) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
            raise ServiceError("invalid", "pass_threshold must be an integer 0-100, or null to disable pass/fail.")
        return value

    @staticmethod
    def _validate_language(value) -> str:
        code = (value or "en").strip().lower() if isinstance(value, str) or value is None else value
        if code not in LANGUAGES:
            raise ServiceError("invalid", f"Unsupported language '{value}'. Use one of: {', '.join(LANGUAGES)}.")
        return code

    @staticmethod
    def _set_avatar(sim: dict, avatar: dict) -> None:
        sim["avatar_id"] = avatar["id"]
        sim["avatar_image_path"] = avatar["image_path"]

    @staticmethod
    def _set_background(sim: dict, background: dict) -> None:
        sim["background_id"] = background["id"]
        sim["background_image_path"] = background["image_path"]

    # ── Catalog ──────────────────────────────────────────────────────────────
    def list_avatars(self, industry: str | None = None) -> dict:
        avatars = AVATAR_LIBRARY
        if industry:
            wanted = industry.lower()
            avatars = [a for a in avatars if a["industry"] == "any" or a["industry"] in wanted or wanted in a["industry"]]
        return {
            "gallery_url": self.gallery_url(),
            "avatars": [
                {
                    "avatar_id": a["id"],
                    "default_name": a["name"],
                    "industry": a["industry"],
                    "supports_background_swap": a["green_screen"],
                    "thumbnail_url": self.avatar_thumbnail_url(a["id"]),
                }
                for a in avatars
            ],
        }

    def list_backgrounds(self) -> dict:
        return {
            "gallery_url": self.gallery_url(),
            "note": "Backgrounds only change the scene for avatars with supports_background_swap=true.",
            "backgrounds": [
                {
                    "background_id": b["id"],
                    "name": b["name"],
                    "thumbnail_url": self.background_thumbnail_url(b["id"]) if b["image_path"] else None,
                }
                for b in BACKGROUNDS
            ],
        }

    # ── Authoring ────────────────────────────────────────────────────────────
    def generate_simulation(
        self,
        customer: Customer,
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
    ) -> dict:
        self._require_text(topic=topic, industry=industry, learner_role=learner_role)
        language = self._validate_language(language)
        topic, industry, learner_role = topic.strip(), industry.strip(), learner_role.strip()
        if skills is not None:
            skills = self._validate_skills(skills)
        pass_threshold = self._validate_threshold(pass_threshold)
        avatar = None
        if avatar_id:
            avatar = get_avatar(avatar_id)
            if not avatar:
                raise ServiceError("invalid", f"Unknown avatar_id '{avatar_id}'. Use list_avatars.")
        background = get_background(background_id or "none")
        if not background:
            raise ServiceError("invalid", f"Unknown background_id '{background_id}'. Use list_backgrounds.")

        builder = self._builder(customer)
        if skills is None:
            skills = builder.suggest_skills(topic, industry, learner_role, language=language)
        if avatar is None:
            avatar = get_avatar(builder.suggest_avatar(topic, industry, learner_role, AVATAR_LIBRARY))
        avatar_name = (avatar_name or "").strip() or avatar["name"]

        briefing = builder.generate_avatar_briefing(
            topic, industry, learner_role, skills, avatar_name, context_hint or "", goal_hint or "", language=language
        )
        if briefing is None:
            raise ServiceError("generation_failed", "Generating the avatar briefing failed. Please retry.")

        sim = {
            "id": uuid.uuid4().hex[:12],
            "customer_id": customer.id,
            "status": "draft",
            "created_at": now_iso(),
            "simulation_name": (simulation_name or "").strip()
            or builder.suggest_simulation_name(topic, skills, language=language),
            "language": language,
            "topic": topic,
            "industry": industry,
            "learner_role": learner_role,
            "skills": skills,
            "avatar_name": avatar_name,
            "context_hint": context_hint or "",
            "goal_hint": goal_hint or "",
            "persona_prompt": briefing["persona_prompt"],
            "opening_line": briefing["opening_line"],
            "avatar_goal": briefing["avatar_goal"],
            "learner_overview": builder.generate_learner_overview(
                topic, industry, learner_role, skills, avatar_name, language=language
            ),
            "preparation_notes": builder.generate_preparation_notes(
                topic, industry, learner_role, skills, avatar_name, briefing["persona_prompt"], language=language
            ),
            "pass_fail": pass_threshold is not None,
            "pass_threshold": pass_threshold,
            "assigned_learners": [],
            "assigned_groups": [],
            "preview_token": secrets.token_urlsafe(9),
        }
        self._set_avatar(sim, avatar)
        self._set_background(sim, background)
        self._save(sim)
        return self.public_view(sim)

    def regenerate(
        self,
        customer: Customer,
        simulation_id: str,
        part: str,
        context_hint: str | None = None,
        goal_hint: str | None = None,
    ) -> dict:
        if part not in REGENERATABLE_PARTS:
            raise ServiceError("invalid", f"part must be one of: {', '.join(REGENERATABLE_PARTS)}.")
        sim = self._editable(customer, simulation_id)
        builder = self._builder(customer)
        warnings: list[str] = []
        args = (sim["topic"], sim["industry"], sim["learner_role"])
        language = sim.get("language", "en")

        if part == "skills":
            sim["skills"] = builder.suggest_skills(*args, language=language)
            warnings.append("The briefing and learner overview were written for the previous skills — regenerate 'briefing' and 'overview' to match.")
        elif part == "avatar":
            old_name = sim["avatar_name"]
            avatar = get_avatar(builder.suggest_avatar(*args, AVATAR_LIBRARY))
            self._set_avatar(sim, avatar)
            sim["avatar_name"] = avatar["name"]
            if avatar["name"] != old_name:
                warnings.append(f"The briefing still refers to '{old_name}' — regenerate 'briefing' and 'overview'.")
        elif part == "briefing":
            if context_hint is not None:
                sim["context_hint"] = context_hint
            if goal_hint is not None:
                sim["goal_hint"] = goal_hint
            briefing = builder.generate_avatar_briefing(
                *args, sim["skills"], sim["avatar_name"], sim.get("context_hint", ""), sim.get("goal_hint", ""),
                language=language,
            )
            if briefing is None:
                raise ServiceError("generation_failed", "Generating the avatar briefing failed. Please retry.")
            sim.update(briefing)
            if sim.get("preparation_notes"):
                warnings.append("The preparation notes were written for the previous briefing — regenerate 'preparation_notes' so the key facts match.")
        elif part == "overview":
            sim["learner_overview"] = builder.generate_learner_overview(
                *args, sim["skills"], sim["avatar_name"], language=language
            )
        elif part == "preparation_notes":
            notes = builder.generate_preparation_notes(
                *args, sim["skills"], sim["avatar_name"], sim["persona_prompt"], language=language
            )
            if notes is None:
                raise ServiceError("generation_failed", "Generating the preparation notes failed. Please retry.")
            sim["preparation_notes"] = notes
        elif part == "name":
            sim["simulation_name"] = builder.suggest_simulation_name(sim["topic"], sim["skills"], language=language)

        self._save(sim)
        return {"simulation": self.public_view(sim), "warnings": warnings}

    def update_simulation(self, customer: Customer, simulation_id: str, changes: dict) -> dict:
        sim = self._editable(customer, simulation_id)
        changes = {k: v for k, v in changes.items() if v is not None or k == "pass_threshold"}
        unknown = set(changes) - set(EDITABLE_FIELDS)
        if unknown:
            raise ServiceError("invalid", f"Can't edit: {', '.join(sorted(unknown))}. Editable: {', '.join(EDITABLE_FIELDS)}.")
        if not changes:
            raise ServiceError("invalid", "No changes given.")

        for key, value in changes.items():
            if not isinstance(value, EDITABLE_FIELDS[key]) or isinstance(value, bool):
                raise ServiceError("invalid", f"Wrong type for {key}.")
            if isinstance(value, str) and not value.strip() and key not in ("context_hint", "goal_hint"):
                raise ServiceError("invalid", f"{key} can't be empty.")

        warnings: list[str] = []
        if "skills" in changes:
            changes["skills"] = self._validate_skills(changes["skills"])
        if "language" in changes:
            changes["language"] = self._validate_language(changes["language"])
        if "preparation_notes" in changes:
            try:
                changes["preparation_notes"] = normalize_preparation_notes(changes["preparation_notes"])
            except ValueError as e:
                raise ServiceError("invalid", f"{e}. preparation_notes needs title, role, situation, objectives and key_facts.") from None
        if "pass_threshold" in changes:
            sim["pass_threshold"] = self._validate_threshold(changes.pop("pass_threshold"))
            sim["pass_fail"] = sim["pass_threshold"] is not None
        if "avatar_id" in changes:
            avatar = get_avatar(changes.pop("avatar_id"))
            if not avatar:
                raise ServiceError("invalid", "Unknown avatar_id. Use list_avatars.")
            previous = get_avatar(sim["avatar_id"])
            self._set_avatar(sim, avatar)
            # Follow the new avatar's name unless the author had renamed the old one.
            if "avatar_name" not in changes and previous and sim["avatar_name"] == previous["name"] != avatar["name"]:
                changes["avatar_name"] = avatar["name"]
            if not avatar["green_screen"] and sim.get("background_id", "none") != "none":
                warnings.append(f"{avatar['name']} has a scene baked into their video, so the chosen background won't be visible.")
        if "background_id" in changes:
            background = get_background(changes.pop("background_id"))
            if not background:
                raise ServiceError("invalid", "Unknown background_id. Use list_backgrounds.")
            self._set_background(sim, background)
            avatar = get_avatar(sim["avatar_id"])
            if background["id"] != "none" and avatar and not avatar["green_screen"]:
                warnings.append(f"{avatar['name']} has a scene baked into their video, so this background won't be visible.")

        changed_inputs = {k for k, v in changes.items() if sim.get(k, "en" if k == "language" else None) != v}
        sim.update({k: v.strip() if isinstance(v, str) else v for k, v in changes.items()})

        if changed_inputs & _BRIEFING_INPUTS and "persona_prompt" not in changes:
            warnings.append(
                f"You changed {', '.join(sorted(changed_inputs & _BRIEFING_INPUTS))} but not the briefing — "
                "call regenerate(part='briefing') so the avatar's behaviour matches."
            )
        if changed_inputs & _OVERVIEW_INPUTS and "learner_overview" not in changes:
            warnings.append("The learner overview may be out of date — regenerate(part='overview') to refresh it.")
        if changed_inputs & _NOTES_INPUTS and "preparation_notes" not in changes and sim.get("preparation_notes"):
            warnings.append("The preparation notes may be out of date — regenerate(part='preparation_notes') to refresh them.")
        if "language" in changed_inputs:
            for key in ("simulation_name", "skills"):
                if key not in changes:
                    part = "name" if key == "simulation_name" else "skills"
                    warnings.append(f"{key} is still in the previous language — update it or regenerate(part='{part}').")

        self._save(sim)
        return {"simulation": self.public_view(sim), "warnings": warnings}

    def get_simulation(self, customer: Customer, simulation_id: str) -> dict:
        return self.public_view(self._owned(customer, simulation_id))

    def list_simulations(self, customer: Customer, include_archived: bool = False) -> dict:
        sims = self.store.list_simulations(customer.id)
        if not include_archived:
            sims = [s for s in sims if s["status"] != "archived"]
        return {
            "simulations": [
                {
                    "id": s["id"],
                    "simulation_name": s["simulation_name"],
                    "status": s["status"],
                    "topic": s["topic"],
                    "avatar_name": s["avatar_name"],
                    "updated_at": s.get("updated_at"),
                    "attempts": len([r for r in self.store.list_results(s["id"]) if not r.get("is_test")]),
                }
                for s in sims
            ]
        }

    def publish_simulation(self, customer: Customer, simulation_id: str) -> dict:
        sim = self._editable(customer, simulation_id)
        missing = [k for k in ("persona_prompt", "opening_line", "simulation_name", "skills") if not sim.get(k)]
        if missing:
            raise ServiceError("invalid", f"Can't publish yet — missing {', '.join(missing)}.")
        if sim["status"] != "published":
            sim["status"] = "published"
            sim["published_at"] = now_iso()
            self._save(sim)
        return self.public_view(sim)

    def assign_learners(
        self, customer: Customer, simulation_id: str, emails: list[str] | None = None, groups: list[str] | None = None
    ) -> dict:
        sim = self._editable(customer, simulation_id)
        bad = [e for e in (emails or []) if not _EMAIL.match(e.strip())]
        if bad:
            raise ServiceError("invalid", f"Not valid email addresses: {', '.join(bad)}.")
        unknown = [g for g in (groups or []) if g not in MOCK_LEARNER_GROUPS]
        if unknown:
            raise ServiceError("invalid", f"Unknown group(s): {', '.join(unknown)}. Available: {', '.join(MOCK_LEARNER_GROUPS)}.")
        for e in emails or []:
            if e.strip() not in sim["assigned_learners"]:
                sim["assigned_learners"].append(e.strip())
        for g in groups or []:
            if g not in sim["assigned_groups"]:
                sim["assigned_groups"].append(g)
        self._save(sim)
        return {
            "assigned_learners": sim["assigned_learners"],
            "assigned_groups": sim["assigned_groups"],
            "note": "Prototype: assignments are recorded but no invitations are sent. Share the share_url instead.",
        }

    def get_results(
        self,
        customer: Customer,
        simulation_id: str,
        include_test_runs: bool = False,
        include_transcripts: bool = False,
        limit: int = 20,
    ) -> dict:
        sim = self._owned(customer, simulation_id)
        results = [r for r in self.store.list_results(sim["id"]) if include_test_runs or not r.get("is_test")]
        scores = [r["analysis"].get("score", 0) for r in results]
        passed = [r["passed"] for r in results if r.get("passed") is not None]
        skill_totals: dict[str, list[int]] = {}
        for r in results:
            for skill, score in (r["analysis"].get("skills") or {}).items():
                if isinstance(score, (int, float)):
                    skill_totals.setdefault(skill, []).append(score)

        attempts = []
        for r in results[-limit:]:
            attempt = {
                "id": r["id"],
                "completed_at": r["completed_at"],
                "is_test": r.get("is_test", False),
                "score": r["analysis"].get("score"),
                "passed": r.get("passed"),
                "skills": r["analysis"].get("skills"),
                "feedback": r["analysis"].get("feedback"),
                "edited_since": r.get("simulation_snapshot", {}).get("updated_at") != sim.get("updated_at"),
            }
            if include_transcripts:
                attempt["transcript"] = r.get("transcript")
            attempts.append(attempt)

        return {
            "simulation_id": sim["id"],
            "simulation_name": sim["simulation_name"],
            "attempts_count": len(results),
            "average_score": round(sum(scores) / len(scores), 1) if scores else None,
            "pass_rate": round(100 * sum(passed) / len(passed), 1) if passed else None,
            "average_skill_scores": {k: round(sum(v) / len(v), 1) for k, v in skill_totals.items()},
            "attempts": attempts,
            "note": "edited_since=true means the simulation was changed after that attempt.",
        }

    def archive_simulation(self, customer: Customer, simulation_id: str) -> dict:
        sim = self._owned(customer, simulation_id)
        if sim["status"] != "archived":
            sim["status"] = "archived"
            self._save(sim)
        return {"id": sim["id"], "status": "archived", "note": "Preview and share links no longer work."}

    # ── Learner side (used by the Streamlit app, not exposed as tools) ───────
    def open_for_learner(self, simulation_id: str | None, preview_token: str | None) -> tuple[dict, bool]:
        """Returns (sim, is_test). Raises ServiceError with a learner-safe message."""
        sim = self.store.load_simulation(simulation_id) if simulation_id else None
        if not sim or sim["status"] == "archived":
            raise ServiceError("not_found", "This simulation link isn't valid or is no longer available.")
        if preview_token:
            if not secrets.compare_digest(preview_token, sim["preview_token"]):
                raise ServiceError("not_found", "This preview link isn't valid.")
            return sim, True
        if sim["status"] != "published":
            raise ServiceError("not_found", "This simulation hasn't been published yet.")
        return sim, False

    def consume_preview_session(self, sim: dict) -> None:
        try:
            self.store.consume(sim["customer_id"], "preview_sessions", self.settings.preview_sessions_per_day)
        except LimitExceeded as e:
            raise ServiceError("limit_exceeded", str(e)) from None

    def ensure_heygen_context(self, sim: dict, client) -> str:
        """HeyGen context id for the sim's *current* persona, cached on the sim."""
        digest = context_hash(sim)
        cached = sim.get("heygen_context") or {}
        if cached.get("hash") == digest and cached.get("id"):
            return cached["id"]
        context_id = client.create_context(name=context_name(sim), prompt=heygen_prompt(sim), opening_text=sim["opening_line"])
        # Re-read before writing so we don't clobber an author edit made meanwhile.
        fresh = self.store.load_simulation(sim["id"]) or sim
        if context_hash(fresh) == digest:
            fresh["heygen_context"] = {"hash": digest, "id": context_id}
            self.store.save_simulation(fresh)
        return context_id

    def record_attempt(
        self,
        sim: dict,
        attempt_id: str,
        is_test: bool,
        transcript: str,
        analysis: dict,
        heygen_session_id: str | None = None,
    ) -> bool:
        """Saves one learner attempt. attempt_id must be stable across Streamlit
        reruns (the HeyGen session id, or an id minted when the attempt began)
        so the same attempt is never counted twice."""
        score = analysis.get("score", 0)
        result = {
            "id": re.sub(r"[^A-Za-z0-9_-]", "_", attempt_id)[:64],
            "simulation_id": sim["id"],
            "customer_id": sim["customer_id"],
            "is_test": is_test,
            "completed_at": now_iso(),
            "heygen_session_id": heygen_session_id,
            "transcript": transcript,
            "analysis": analysis,
            "passed": (score >= sim["pass_threshold"]) if sim.get("pass_fail") else None,
            "simulation_snapshot": {k: v for k, v in sim.items() if k not in ("preview_token", "heygen_context")},
        }
        return self.store.save_result(result)
