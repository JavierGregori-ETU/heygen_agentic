# heygen_agentic

Author Skillwell live (HeyGen avatar) roleplay simulations **from any AI assistant**.
A copy of `heygen_POC` with the authoring screens removed. Authoring now happens
through an MCP server (plus a REST twin), and the Streamlit app only plays simulations.
See `SPEC.md` for the decisions behind it.

```
Claude / ChatGPT ──MCP──▶ server.py :8000 ──▶ service.py ──▶ data/*.json ◀── app.py :8501 (learners)
                                   └─ Bedrock (existing SimulationBuilder prompts)
```

## Run locally

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
aws sso login                                  # Bedrock uses the default AWS credential chain
uvicorn server:app --port 8000                 # MCP + REST + gallery
streamlit run app.py --server.port 8501        # learner app
pytest -q                                      # 32 tests, no external calls
```

`.streamlit/secrets.toml` (gitignored) holds everything:

```toml
[heygen]
api_key = "..."
avatar_id = "..."

[aws]
region_name = "us-east-1"

[server]
public_api_url = "http://localhost:8000"     # the https URL once tunnelled / deployed
learner_app_url = "http://localhost:8501"

[limits]
preview_sessions_per_day = 200
generation_calls_per_day = 500

[customers.skillwell]                          # one block per customer
name = "Skillwell internal"
key = "k_..."                                  # python -c "import secrets;print('k_'+secrets.token_urlsafe(18))"
```

## Connect an AI assistant

Each customer's connector URL is `<public_api_url>/mcp/<key>`. claude.ai and ChatGPT need
public **https** URLs, so for laptop demos use two tunnels and put them in `[server]`:

```bash
cloudflared tunnel --url http://localhost:8000   # → public_api_url
cloudflared tunnel --url http://localhost:8501   # → learner_app_url (https also needed for the mic)
```

Restart both processes after changing `secrets.toml`.

- **Claude (claude.ai / Desktop):** Settings → Connectors → Add custom connector → paste the URL.
  Optionally upload `plugin/skillwell-live-simulations/skills/skillwell-live-simulations/` as a skill (zip the folder).
- **ChatGPT:** enable Developer mode (Settings → Apps & Connectors → Advanced), then create a connector with the URL and no auth. Menu names change often; look for "custom connector".
- **Claude Code:** `claude plugin marketplace add <this repo>` then `claude plugin install skillwell-live-simulations@skillwell-agentic` (asks for the connector URL). See `plugin/skillwell-live-simulations/README.md`.
- **REST:** `curl -H "Authorization: Bearer <key>" <public_api_url>/api/v1/simulations` (OpenAPI at `/docs`)

The avatar gallery is at `<public_api_url>/gallery`.

## How it fits together

| File | Role |
|---|---|
| `server.py` | MCPServer tools + `author_simulation` prompt + server instructions (the authoring know-how), REST routes, gallery, thumbnails. `CustomerKeyPath` maps `/mcp/<key>` to a customer. |
| `service.py` | All behaviour: generate / regenerate / update / publish / assign / results / archive, ownership checks, caps, learner-side helpers. |
| `store.py` | JSON files in `data/` (simulations, results, daily usage), atomic writes, locked counters. |
| `simulation_builder.py`, `analysis.py`, `heygen_client.py` | Unchanged prompts and HeyGen calls from heygen_POC, now reading `config.py` instead of `st.secrets`. |
| `catalog.py` | Avatar and background libraries, JPEG thumbnails. |
| `app.py` | Learner flow only: `?sim=<id>` (published) or `?sim=<id>&preview=<token>` (draft, test run). Saves each attempt for `get_results`. |
| `plugin/` | Claude Code plugin (MCP connection asking for the connector URL at install, skill, `/new-simulation` and `/simulation-results`). Marketplace manifest in `.claude-plugin/`. |

## Known limits (prototype)

- JSON storage on one machine; one process each. Production would use the real DB.
- A key in the URL is the only auth. Treat connector URLs as secrets and rotate by editing `secrets.toml`.
- The HeyGen session-end redirect reloads the page, so the attempt state needed for results
  is carried in the URL (`sid`).
- Fragility notes inherited from heygen_POC still apply: the HeyGen SDK is unpinned on esm.sh,
  transcript polling blocks for up to ~16s, and Bedrock JSON is extracted with find/rfind.
