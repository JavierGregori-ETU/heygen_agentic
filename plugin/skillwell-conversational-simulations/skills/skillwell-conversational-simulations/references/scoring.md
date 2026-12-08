# How attempts are scored

Read this when the author asks about results, scores or feedback, or wants to change a simulation because
of them. Scoring is not part of authoring: no authoring tool runs it. The learner app runs it once per
attempt, after the conversation ends, and `get_results` returns what it produced.

The prompt runs in the learner app (`analysis.py` in the server repo, Claude Haiku 4.5 on Bedrock), not in
Claude. You can't edit it from here. This file is a copy for reference. `{name}` marks a value filled in
from the simulation or the attempt.

## What scoring reads, and what authors can change

| Scoring reads | Authored as | Effect |
|---|---|---|
| Skills | `skills` | One 0-100 score per skill; the overall score is their average. The main lever: make skill names specific and observable. |
| Topic | `topic` | Given to the coach as the situation. |
| Avatar name | `avatar_name` | Who the learner is speaking with. |
| Language | `language` | Feedback and remarks are written in it. |
| Pass mark | `pass_threshold` | Not in the prompt: an attempt passes when `score >= pass_threshold`. |
| Transcript | (the conversation) | Numbered, so coaching moments can point at learner lines. |

It does not read the persona prompt, the avatar's goal, the learner overview or the preparation notes, so
changing those doesn't change how attempts are scored, only how the conversation goes.

Preview runs are stored as tests and left out of `get_results` unless `include_test_runs=true`. If the model
call fails, the attempt isn't saved.

## The scoring prompt: `analyze_performance` (temperature 0.4)

Runs once per attempt on the transcript, after the conversation:

```
You are an expert coach evaluating a soft-skills roleplay training conversation.
Situation: {topic, or "a workplace roleplay scenario" if empty}.
The learner (You) is speaking with {avatar_name}.

Numbered transcript (each line prefixed with its line number):
"""{numbered transcript}"""

Evaluate the learner (You) on each of the following skills:
1. {skill} (0-100)
...

Also pick out 2-4 specific coaching moments: individual "You:" lines where the learner
clearly demonstrated one of the skills well, adequately, or poorly.

Return ONLY a JSON object with exactly these keys:
  "score"    — integer average of the skill scores
  "feedback" — one paragraph of overall coaching feedback
  "skills"   — object with keys {skills}
  "moments"  — array of objects, each with exactly these keys:
      "line"   — integer line number (from the numbered transcript) of the "You:" line being commented on
      "skill"  — which one of {skills} this moment relates to
      "rating" — one of "good", "average", "poor"
      "remark" — one short, specific sentence of coaching feedback about that moment
Keep the "skills" keys and each moment's "skill" exactly as listed above.
[non-English: The conversation is in {language}. Write "feedback" and every "remark" in {language}.]
```

