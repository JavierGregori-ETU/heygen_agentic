# heygen_agentic — Spec

A copy of `heygen_POC` with the authoring UI removed. Simulations are authored
from any AI assistant (Claude, ChatGPT, …) through a remote **MCP server** (with
a thin REST twin). The Streamlit app keeps only the learner flow.

Goal: test the *author experience* of "describe a roleplay to your AI, get a
working HeyGen simulation" — internal first, then with real customers.

## Architecture

```
 Claude / ChatGPT ──MCP (streamable HTTP)──┐
 curl / scripts ────REST──────────────────┤
                                          ▼
                     server.py  (FastAPI + MCPServer, port 8000)
                       │  /mcp/<customer-key>   MCP endpoint
                       │  /api/v1/...           REST (Bearer <customer-key>)
                       │  /gallery              avatar + background gallery (public)
                       │  /thumbs/...           small JPEG thumbnails (public)
                       ▼
                     service.py  (one function per tool; customer-scoped)
                       │  simulation_builder.py → Bedrock (existing prompts)
                       ▼
                     store.py → data/simulations/*.json, data/results/, data/usage/
                       ▲
                     app.py  (Streamlit learner app, port 8501)
                          /?sim=<id>                  published share link
                          /?sim=<id>&preview=<token>  draft/test preview
```

## Decisions

| Area | Decision |
|---|---|
| Audience | Customers testing authoring; internal first |
| Learner side | Existing Streamlit learner flow (INTRO → SIMULATION → RESULTS; no session queue, HeyGen no longer caps concurrent sessions), loads a simulation by `?sim=` |
| Storage | JSON files under `data/` (prototype; production DB later) |
| Interface | One service layer → MCP (primary) + REST |
| Content | Server runs the existing `SimulationBuilder` Bedrock prompts; caller may override any field |
| Granularity | `generate_simulation` returns a complete draft; `regenerate` redoes one part |
| Lifecycle | draft (preview link) → `publish_simulation` (share link) → `archive_simulation`. Published sims stay editable, no versioning; each result stores a snapshot of the sim |
| Authoring know-how | MCP server `instructions` + `author_simulation` prompt; Claude skill is a thin wrapper. The AI confirms a summary with the author before calling `generate_simulation` |
| Clients | Claude Desktop / claude.ai, ChatGPT developer mode |
| Hosting | Laptop + tunnel, then a single EC2 box |
| Auth | Secret customer key in the connector URL (`/mcp/<key>`); REST uses `Authorization: Bearer <key>` |
| Limits | Per-customer daily caps on preview sessions and generation calls (config) |
| Language | Per simulation (`language`, ISO code from HeyGen `GET /v1/languages`, default `en`). Avatar speaks only that language (HeyGen session `language` + a line in the persona prompt; default avatar voice kept). Opening line, learner overview, name, generated skills, preparation notes and scoring feedback are generated in it; `persona_prompt` and `avatar_goal` stay English for the author. Learner app UI chrome stays English |
| Preparation notes | Same shape and limits as Simulate's `PreparationNotes` (PLAT-16601 / PLAT-17341): title (120), role (256), situation (512), objectives and key facts (lists, at least one, 256 each). Generated from the persona prompt; shown beside the avatar for the whole conversation in place of the old live coaching tips; "Preparation Notes are not available for this simulation." when missing. Key facts are appended to the HeyGen context so the avatar stays consistent with them |
| HeyGen context | Cached per sim by hash of (persona_prompt, opening_line, key facts) so edits always reach the avatar |

## Tools (MCP and REST)

| Tool | Notes |
|---|---|
| `list_avatars(industry?)` | JSON + thumbnail images + gallery URL |
| `list_backgrounds()` | JSON + thumbnails; only visible on green-screen avatars |
| `generate_simulation(topic, industry, learner_role, language?, …overrides)` | Full draft; counts 1 generation call |
| `regenerate(simulation_id, part, context_hint?, goal_hint?)` | part ∈ skills, avatar, briefing, overview, name, preparation_notes |
| `update_simulation(simulation_id, …fields)` | Direct edits; returns warnings when other parts go stale |
| `get_simulation(simulation_id)` | |
| `list_simulations(include_archived?)` | |
| `publish_simulation(simulation_id)` | Returns share link |
| `assign_learners(simulation_id, emails?, groups?)` | Mocked (stored only) |
| `get_results(simulation_id, include_test_runs?, include_transcripts?)` | Aggregates + attempts |
| `archive_simulation(simulation_id)` | No hard delete |

## Simulation JSON

Existing `st.session_state.simulation` field names, plus:
`id, customer_id, status (draft|published|archived), created_at, updated_at,
preview_token, background_id/background_image_path, learner_overview,
assigned_learners, assigned_groups, heygen_context {hash, id}`.
`preview_url` / `share_url` are derived at read time from config.

## Result JSON

`data/results/<sim_id>/<result_id>.json`: `id, simulation_id, customer_id,
is_test, completed_at, heygen_session_id, transcript, analysis (score, skills,
feedback, moments), passed, simulation_snapshot`.

## Acceptance demo (Claude Desktop and ChatGPT, same connector URL)

1. "Train hotel front-desk staff on an angry guest" → AI asks a few questions → `generate_simulation`.
2. "Show me the avatars" → thumbnails inline + gallery link; author switches avatar.
3. "Make the guest more sarcastic" → update/regenerate → preview link → the *new* persona answers.
4. `publish_simulation` → share link → learner completes it.
5. "How did learners do?" → `get_results` returns score/feedback.
6. Exceeding a cap gives a clear error; a second key cannot see the first key's sims.

## Out of scope

Versioning, real LMS/learner assignment, translated learner-app UI, OAuth, MCP Apps in-chat
picker (stretch), production DB.
