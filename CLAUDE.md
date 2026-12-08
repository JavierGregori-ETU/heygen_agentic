# CLAUDE.md

Read `README.md` (how to run, file roles) and `SPEC.md` (agreed decisions) first.

- All behaviour lives in `service.py`. `server.py` (MCP + REST) and `app.py` (Streamlit learner flow) are thin; add a tool by adding a service method, then an MCP tool and a REST route that call it.
- MCP SDK is **v2** (`mcp.server.mcpserver.MCPServer`, not FastMCP). In tools, the HTTP request is `ctx.request_context.request`; the customer key arrives in the `x-skillwell-customer-key` header set by `CustomerKeyPath`.
- Every author-facing service method takes a `Customer` and must go through `_owned` / `_editable` so customers stay isolated.
- The authoring guidance AIs follow is `INSTRUCTIONS` in `server.py`; keep `plugin/skillwell-conversational-simulations/` (skill + commands) consistent with it.
- The skill's `references/components.md` copies the authoring prompts (`simulation_builder.py`, `heygen_prompt` in `service.py`) and `references/scoring.md` copies the scoring prompt (`analysis.py`). When you change a prompt, a part or the staleness rules, update that file too; `tests/test_plugin_prompts.py` fails when the prompt copies drift (if you move or rename a prompt, update its `PROMPT_SOURCES`).
- `pytest -q` runs everything offline (Bedrock replaced by `tests/conftest.py::FakeBuilder`). `tests/test_server.py` drives the real HTTP app with the official MCP client.
- Don't commit `.streamlit/secrets.toml` or `data/`.
