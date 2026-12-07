---
name: skillwell-live-simulations
description: Create, preview, publish and review Skillwell live roleplay simulations, where learners practise a conversation by voice with an AI avatar and get scored feedback. Use when someone wants to build soft-skills or roleplay training, a "simulation" or "practice conversation" for staff, change an existing simulation's avatar or behaviour, or see how learners did. Requires the Skillwell Live Simulations connector (MCP tools such as generate_simulation, list_avatars).
---

# Skillwell live simulations

The connector's own instructions describe the full authoring flow. Follow them. This skill
adds the Claude-specific parts.

## Before starting

- If the `generate_simulation` / `list_avatars` tools are not available, tell the author to add the
  connector: Settings → Connectors → Add custom connector, using the personal URL Skillwell gave them
  (`https://…/mcp/<key>`). Don't try to call the API another way.
- If the author has just an idea, use the `author_simulation` prompt's flow: ask at most 1–3 short
  questions (situation, industry, who the learner plays).
- Before calling `generate_simulation`, show a short summary of what you're about to create (topic,
  industry, learner role, plus any skills, avatar, goal, tone or pass mark the author gave; everything
  else will be generated) and wait for the author to confirm. Update the summary if they change anything.

## While authoring

- After `generate_simulation`, reply with a compact summary: name, skills, avatar (show its thumbnail_url
  as an image if you can render it), the avatar's goal, the opening line, and the preview link.
  Keep the persona prompt folded away unless asked.
- When the author asks about avatars, call `list_avatars`. The images come back with the result, so
  describe the options briefly and share `gallery_url` for a bigger view.
- Treat the preview link as the real review step: encourage the author to talk to the avatar for a
  minute before publishing.
- Behaviour tweaks ("ruder", "more confused", "keeps changing the subject") → `regenerate` with
  part `briefing` and a `context_hint`. Exact wording fixes → `update_simulation`.
  Always act on the `warnings` in the response.
- Only publish when the author says so. Only archive after an explicit confirmation.

## After publishing

- Give the share link as a ready-to-paste line.
- For "how is it going?", call `get_results` and summarise average score, weakest skill and one
  concrete change to the simulation that might help. Offer to make that change.
