"""
End-to-end over real HTTP: uvicorn serving server.app, driven by the official
MCP client (the same protocol Claude / ChatGPT speak) and by plain REST.
Bedrock is replaced by FakeBuilder; nothing external is called.
"""

import asyncio
import json
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from conftest import FakeBuilder


@pytest.fixture(scope="module")
def base_url(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("srv")
    secrets_file = tmp / "secrets.toml"
    secrets_file.write_text(
        f"""
[server]
public_api_url = "https://api.test"
learner_app_url = "https://learn.test"
data_dir = "{tmp / 'data'}"
[limits]
generation_calls_per_day = 50
[customers.acme]
key = "k_acme"
[customers.globex]
key = "k_globex"
"""
    )
    os.environ["HEYGEN_AGENTIC_SECRETS"] = str(secrets_file)
    import config

    config.get_settings.cache_clear()
    import server
    from service import SimulationService

    server.settings = config.get_settings()
    server.service = SimulationService(settings=server.settings, builder_factory=FakeBuilder)

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    srv = uvicorn.Server(uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    for _ in range(100):
        if srv.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    srv.should_exit = True
    thread.join(timeout=5)
    os.environ.pop("HEYGEN_AGENTIC_SECRETS", None)
    config.get_settings.cache_clear()


async def _mcp(base_url, key, calls):
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    out = []
    async with streamable_http_client(f"{base_url}/mcp/{key}") as streams:
        async with ClientSession(streams[0], streams[1]) as session:
            init = await session.initialize()
            out.append(init)
            for name, args in calls:
                if name == "__list_tools__":
                    out.append(await session.list_tools())
                elif name == "__prompt__":
                    out.append(await session.get_prompt("author_simulation", args))
                else:
                    out.append(await session.call_tool(name, args))
    return out


def run_mcp(base_url, key, calls):
    return asyncio.run(_mcp(base_url, key, calls))


def _json(result):
    return json.loads(result.content[0].text)


def test_mcp_full_authoring_flow(base_url):
    init, tools, avatars, gen = run_mcp(
        base_url,
        "k_acme",
        [
            ("__list_tools__", None),
            ("list_avatars", {}),
            ("generate_simulation", {"topic": "Angry guest", "industry": "Hospitality", "learner_role": "Front desk"}),
        ],
    )
    assert "Skillwell" in (init.instructions or "")
    names = {t.name for t in tools.tools}
    assert names == {
        "list_avatars", "list_backgrounds", "generate_simulation", "regenerate", "update_simulation",
        "get_simulation", "list_simulations", "publish_simulation", "assign_learners", "get_results",
        "archive_simulation",
    }
    # Thumbnails travel as real image content blocks.
    assert [c.type for c in avatars.content].count("image") == 10
    assert avatars.content[1].mime_type == "image/jpeg"
    sim = _json(gen)
    assert sim["status"] == "draft" and sim["preview_url"].startswith("https://learn.test/?sim=")

    _, upd, pub, other = run_mcp(
        base_url,
        "k_acme",
        [
            ("update_simulation", {"simulation_id": sim["id"], "opening_line": "Is anyone listening?!", "pass_threshold": 75}),
            ("publish_simulation", {"simulation_id": sim["id"]}),
            ("get_results", {"simulation_id": sim["id"]}),
        ],
    )
    assert _json(upd)["simulation"]["pass_threshold"] == 75
    assert _json(pub)["share_url"] == f"https://learn.test/?sim={sim['id']}"
    assert _json(other)["attempts_count"] == 0

    # Another customer's key can't see it.
    _, get_other, listed = run_mcp(
        base_url, "k_globex", [("get_simulation", {"simulation_id": sim["id"]}), ("list_simulations", {})]
    )
    assert get_other.is_error and "No simulation" in get_other.content[0].text
    assert _json(listed)["simulations"] == []


def test_mcp_errors_are_readable_by_the_model(base_url):
    _, bad = run_mcp(base_url, "k_acme", [("regenerate", {"simulation_id": "nope", "part": "briefing"})])
    assert bad.is_error and "list_simulations" in bad.content[0].text


def test_mcp_prompt(base_url):
    _, prompt = run_mcp(base_url, "k_acme", [("__prompt__", {"idea": "angry patient"})])
    assert "angry patient" in prompt.messages[0].content.text


def test_mcp_rejects_unknown_or_missing_key(base_url):
    assert httpx.post(f"{base_url}/mcp/k_wrong", json={}).status_code == 404
    assert httpx.post(f"{base_url}/mcp", json={}).status_code == 404


def test_rest_twin(base_url):
    h = {"Authorization": "Bearer k_acme"}
    assert httpx.get(f"{base_url}/api/v1/avatars").status_code == 401
    r = httpx.post(f"{base_url}/api/v1/simulations", headers=h,
                   json={"topic": "Late delivery", "industry": "Retail", "learner_role": "Support agent"})
    assert r.status_code == 201
    sim_id = r.json()["id"]
    r = httpx.patch(f"{base_url}/api/v1/simulations/{sim_id}", headers=h, json={"status": "published"})
    assert r.status_code == 400 and r.json()["error"] == "invalid"
    r = httpx.get(f"{base_url}/api/v1/simulations/{sim_id}", headers={"Authorization": "Bearer k_globex"})
    assert r.status_code == 404


def test_gallery_and_thumbnails_are_public(base_url):
    page = httpx.get(f"{base_url}/gallery")
    assert page.status_code == 200 and "Katya" in page.text and "avatar_id" in page.text
    img = httpx.get(f"{base_url}/thumbs/background/office.jpg")
    assert img.headers["content-type"] == "image/jpeg" and len(img.content) < 200_000
