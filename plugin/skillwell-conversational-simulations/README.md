# Skillwell Conversational Simulations: Claude plugin

Create voice roleplay training simulations, in which learners talk to a lifelike AI avatar and get scored feedback, just by describing them to Claude.

## What's inside

| Part | What it does |
|---|---|
| MCP connection (`.mcp.json`) | Connects to the Skillwell Conversational Simulations server using your personal connector URL, which you enter at install. It's stored as a secret. |
| Skill `skillwell-conversational-simulations` | Guides Claude through the authoring flow: a few questions, a draft, a preview, changes, publishing, then results. |
| Skill reference `references/components.md` | Every authored part of a simulation, the server prompt that generates it, what it depends on and how to change it. |
| Skill reference `references/scoring.md` | How the learner app scores attempts after the conversation (not part of authoring), and which authored fields affect it. |
| `/skillwell-conversational-simulations:new-simulation [idea]` | Start a new simulation. |
| `/skillwell-conversational-simulations:simulation-results [name]` | See how learners did and get improvement ideas. |

## Install

You need a personal connector URL from Skillwell (`https://<host>/mcp/<key>`).

```bash
claude plugin marketplace add <path-or-git-repo-of-heygen_agentic>
claude plugin install skillwell-conversational-simulations@skillwell-agentic
```

Claude asks for the connector URL during install. To change it later, run
`claude plugin configure skillwell-conversational-simulations@skillwell-agentic`.

Then try: `/skillwell-conversational-simulations:new-simulation hotel front-desk staff handling a guest whose room was given away`

## Privacy

The plugin sends what you tell Claude about the simulation (topic, industry, learner role, edits) to the Skillwell server you connect to. Learner transcripts and scores stay on that server and are only returned to your account.
