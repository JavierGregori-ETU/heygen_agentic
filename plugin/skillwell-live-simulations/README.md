# Skillwell Live Simulations: Claude plugin

Create voice roleplay training simulations, in which learners talk to a lifelike AI avatar and get scored feedback, just by describing them to Claude.

## What's inside

| Part | What it does |
|---|---|
| MCP connection (`.mcp.json`) | Connects to the Skillwell Live Simulations server using your personal connector URL, which you enter at install. It's stored as a secret. |
| Skill `skillwell-live-simulations` | Guides Claude through the authoring flow: a few questions, a draft, a preview, changes, publishing, then results. |
| `/skillwell-live-simulations:new-simulation [idea]` | Start a new simulation. |
| `/skillwell-live-simulations:simulation-results [name]` | See how learners did and get improvement ideas. |

## Install

You need a personal connector URL from Skillwell (`https://<host>/mcp/<key>`).

```bash
claude plugin marketplace add <path-or-git-repo-of-heygen_agentic>
claude plugin install skillwell-live-simulations@skillwell-agentic
```

Claude asks for the connector URL during install. To change it later, run
`claude plugin configure skillwell-live-simulations@skillwell-agentic`.

Then try: `/skillwell-live-simulations:new-simulation hotel front-desk staff handling a guest whose room was given away`

## Privacy

The plugin sends what you tell Claude about the simulation (topic, industry, learner role, edits) to the Skillwell server you connect to. Learner transcripts and scores stay on that server and are only returned to your account.
