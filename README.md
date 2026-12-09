# heygen_agentic

Author Skillwell Conversational Simulations (HeyGen avatar roleplays) **from any AI assistant**.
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
pytest -q                                      # no external calls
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
public **https** URLs, and so does the learner app (browsers only allow the microphone over https).
For laptop demos, use an ngrok tunnel. Its free static domain stays the same across restarts, so
connector URLs keep working.

The free plan has one domain, so a local Caddy proxy (`tunnel/Caddyfile`) puts both apps behind one port:
`/learn` goes to the learner app and everything else to the API server.

One-time setup:

```bash
brew install ngrok caddy
ngrok config add-authtoken <token>          # from dashboard.ngrok.com
```

Find your static domain under Domains in the ngrok dashboard (one per account, e.g. `<name>.ngrok-free.app`),
and put it in `[server]`:

```toml
[server]
public_api_url = "https://<your-domain>"
learner_app_url = "https://<your-domain>/learn"
```

Then run four processes (each in its own terminal):

```bash
uvicorn server:app --port 8000
streamlit run app.py --server.port 8501 --server.baseUrlPath learn \
  --server.enableCORS=false --server.enableXsrfProtection=false
caddy run --config tunnel/Caddyfile         # listens on :8080; LEARNER_APP_PORT=… if the app isn't on 8501
ngrok http 8080 --url https://<your-domain>
```

Free-plan limits to know about:

- The first time a browser opens the learner app or the gallery, ngrok shows a warning page; the learner
  clicks Visit, and that browser won't see it again for 7 days. MCP clients and REST calls never see it.
- 1 GB of traffic and 20,000 requests a month. The avatar's video comes from HeyGen directly, not
  through the tunnel.
- A paid ngrok plan removes the warning page and allows your own domain. Production replaces the tunnel
  altogether (see "Production deployment").

Restart both processes after changing `secrets.toml`.

- **Claude (claude.ai / Desktop):** Settings → Connectors → Add custom connector → paste the URL.
  Optionally upload `plugin/skillwell-conversational-simulations/skills/skillwell-conversational-simulations/` as a skill (zip the folder).
- **ChatGPT:** enable Developer mode (Settings → Apps & Connectors → Advanced), then create a connector with the URL and no auth. Menu names change often; look for "custom connector".
- **Claude Code:** `claude plugin marketplace add <this repo>` then `claude plugin install skillwell-conversational-simulations@skillwell-agentic` (asks for the connector URL). See `plugin/skillwell-conversational-simulations/README.md`.
- **REST:** `curl -H "Authorization: Bearer <key>" <public_api_url>/api/v1/simulations` (OpenAPI at `/docs`)

The avatar gallery is at `<public_api_url>/gallery`.

## Production deployment

The target is a single EC2 server running both processes, as in `SPEC.md`. The code needs no changes:
only where the credentials and settings come from.

### 1. Bedrock access with an IAM role, not an AWS key

boto3 uses the default AWS credential chain, so on EC2 it picks up the instance role by itself. Don't put
an access key in `secrets.toml` or in environment variables on the server. Keep keys and `aws sso login` for
laptops.

Attach an instance profile whose role allows only Bedrock calls to the model in use. The code calls the
global cross-region inference profile `global.anthropic.claude-haiku-4-5-20251001-v1:0`
(`simulation_builder.py`, `analysis.py`), so the policy must cover both the inference profile and the
model it routes to:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeHaikuForSimulations",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:<region>:<account-id>:inference-profile/global.anthropic.claude-haiku-4-5-20251001-v1:0",
        "arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0",
        "arn:aws:bedrock:::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0"
      ]
    }
  ]
}
```

`<region>` is `[aws] region_name`. Model access for Claude Haiku 4.5 must also be enabled in the account. If
calls fail with `AccessDeniedException`, check AWS's current documentation on IAM for global cross-region
inference for the exact resource ARNs it needs. Changing the model ID in code means updating
this policy too.

### 2. Secrets

Both processes read one TOML file (the format under "Run locally"). Its path can be set with
`HEYGEN_AGENTIC_SECRETS`. On the server:

- Keep the file's contents (HeyGen key, customer keys) in AWS Secrets Manager or SSM Parameter Store, not
  in the repo or the AMI. Let the same instance role read that one secret.
- At boot, write it to a file outside the repo, readable only by the service user (`chmod 600`), and point
  `HEYGEN_AGENTIC_SECRETS` at it.
- Set `[server] public_api_url` and `learner_app_url` to the production https URLs.
- To rotate a customer key, update the secret and restart both processes. Customers then reconfigure their
  connector (Claude Code: `claude plugin configure skillwell-conversational-simulations@skillwell-agentic`).

### 3. Data

Simulations, results and usage counters are JSON files. Set `HEYGEN_AGENTIC_DATA` to a directory on a
persistent EBS volume, back it up (EBS snapshots), and run exactly one instance: the files and their locks
are local to the machine.

### 4. HTTPS and processes

- Put both apps behind HTTPS (an ALB with an ACM certificate, or Caddy/nginx on the server).
  claude.ai and ChatGPT only connect to https URLs, and browsers only give the learner app the microphone
  over https. The proxy must pass WebSockets for Streamlit.
- Run `uvicorn server:app --port 8000` and `streamlit run app.py --server.port 8501` as services
  (for example systemd) that restart on failure, with the two environment variables above.
- Only the proxy should be reachable from the internet; keep ports 8000 and 8501 closed in the security group.

### 5. Cost and monitoring

- Every Bedrock call is billed to Skillwell's AWS account. The `[limits]` caps apply per customer per day,
  so total spend grows with the number of customers. Set an AWS Budgets alert on Bedrock and size the caps
  to match.
- If Bedrock fails during scoring, the learner sees "Scoring failed, so this attempt wasn't saved." and the
  attempt is lost. The app doesn't log this yet. Add a log line there (`app.py`, where results are recorded)
  before relying on a log-based alarm such as a CloudWatch Logs metric filter.

### 6. Moving customers from the tunnel

Connector URLs keep the same shape, `<public_api_url>/mcp/<key>`; only the host changes. Send each customer
their new URL and have them update the connector in Claude or ChatGPT, or reconfigure the plugin.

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
- A key in the URL is the only auth. Treat connector URLs as secrets and rotate them by editing the secrets file (see "Production deployment").
- The HeyGen session-end redirect reloads the page, so the attempt state needed for results
  is carried in the URL (`sid`).
- Fragility notes inherited from heygen_POC still apply: the HeyGen SDK is unpinned on esm.sh,
  transcript polling blocks for up to ~16s, and Bedrock JSON is extracted with find/rfind.
