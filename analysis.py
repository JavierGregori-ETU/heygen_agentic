import boto3
import json

from config import get_settings


class BedrockAnalyzer:
    def __init__(self):
        try:
            region = get_settings().aws_region
            self.client = boto3.client("bedrock-runtime", region_name=region)
        except Exception as e:
            print(f"Bedrock Init Error: {e}")
            self.client = None

    def analyze_performance(self, transcript, skills=None, persona_name="the character", situation=""):
        skills = skills or ["Empathy", "Clarity", "Actionable"]

        if not self.client:
            return {
                "score": 50,
                "feedback": "AWS Credentials not found. Mock analysis: Good job!",
                "skills": {skill: 50 for skill in skills},
                "moments": [],
            }

        if not transcript or "mock" in transcript.lower():
            return {
                "score": 85,
                "feedback": "This is a mock analysis based on demo data. You did great!",
                "skills": {skill: 80 + (i * 5) for i, skill in enumerate(skills)},
                "moments": [],
            }

        # Numbered so Bedrock can point coaching moments at a specific line;
        # the app parses the same transcript with the same line numbering to
        # match moments back up to the rendered chat bubbles.
        numbered_transcript = "\n".join(
            f"{i}: {line}" for i, line in enumerate(transcript.splitlines(), start=1)
        )

        skill_lines = "\n".join(f"{i + 1}. {skill} (0-100)" for i, skill in enumerate(skills))
        skill_keys = ", ".join(f'"{skill}"' for skill in skills)
        prompt = f"""
You are an expert coach evaluating a soft-skills roleplay training conversation.
Situation: {situation or "a workplace roleplay scenario"}.
The learner (You) is speaking with {persona_name}.

Numbered transcript (each line prefixed with its line number):
\"\"\"{numbered_transcript}\"\"\"

Evaluate the learner (You) on each of the following skills:
{skill_lines}

Also pick out 2-4 specific coaching moments: individual "You:" lines where the learner
clearly demonstrated one of the skills well, adequately, or poorly.

Return ONLY a JSON object with exactly these keys:
  "score"    — integer average of the skill scores
  "feedback" — one paragraph of overall coaching feedback
  "skills"   — object with keys {skill_keys}
  "moments"  — array of objects, each with exactly these keys:
      "line"   — integer line number (from the numbered transcript) of the "You:" line being commented on
      "skill"  — which one of {skill_keys} this moment relates to
      "rating" — one of "good", "average", "poor"
      "remark" — one short, specific sentence of coaching feedback about that moment
"""

        body = json.dumps(
            {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": 900,
                "temperature": 0.4,
                "messages": [{"role": "user", "content": prompt}],
            }
        )

        try:
            response = self.client.invoke_model(
                modelId="global.anthropic.claude-haiku-4-5-20251001-v1:0",
                accept="application/json",
                contentType="application/json",
                body=body,
            )
            body_text = json.loads(response["body"].read())
            completion = body_text.get("content", [{}])[0].get("text", "")

            start = completion.find("{")
            end = completion.rfind("}") + 1
            data = json.loads(completion[start:end])
            data.setdefault("moments", [])
            return data

        except Exception as e:
            return {
                "score": 0,
                "feedback": f"Error calling Bedrock: {e}",
                "skills": {},
                "moments": [],
            }

    def get_coaching_tip(self, transcript: str, persona_name: str = "the character", skills=None) -> dict:
        """
        Cheap, real-time coaching nudge based on the transcript so far.

        Returns {"tip": ..., "rating": "good"|"neutral"|"poor"}. tip is ""
        if there isn't enough conversation yet to say anything useful —
        rating then defaults to "neutral" and the caller should skip
        rendering rather than show an empty tip.
        """
        skills = skills or []
        if not self.client:
            return {
                "tip": f"Demo mode: acknowledge {persona_name}'s frustration first.",
                "rating": "neutral",
            }

        if not transcript or transcript.count("\n") < 1:
            return {"tip": "", "rating": "neutral"}

        skills_line = f" focusing on {', '.join(skills)}" if skills else ""
        prompt = f"""
You are a real-time coach watching a live soft-skills roleplay in progress{skills_line}.
The trainee (You) is speaking with {persona_name}.

Transcript so far:
\"\"\"{transcript}\"\"\"

Give ONE short, actionable coaching tip — a single sentence, no more than ~15 words —
for what the trainee should focus on or say next. Be direct and specific.
Also rate how well the trainee is handling the conversation so far.

Return ONLY a JSON object with exactly these keys:
  "tip"    — the one-sentence coaching tip
  "rating" — one of "good", "neutral", "poor"
"""

        body = json.dumps(
            {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": 100,
                "temperature": 0.5,
                "messages": [{"role": "user", "content": prompt}],
            }
        )

        try:
            response = self.client.invoke_model(
                modelId="global.anthropic.claude-haiku-4-5-20251001-v1:0",
                accept="application/json",
                contentType="application/json",
                body=body,
            )
            body_text = json.loads(response["body"].read())
            completion = body_text.get("content", [{}])[0].get("text", "")

            start = completion.find("{")
            end = completion.rfind("}") + 1
            data = json.loads(completion[start:end])
            rating = str(data.get("rating", "neutral")).lower()
            if rating not in ("good", "neutral", "poor"):
                rating = "neutral"
            return {"tip": str(data.get("tip", "")).strip(), "rating": rating}
        except Exception as e:
            print(f"Error getting coaching tip: {e}")
            return {"tip": "", "rating": "neutral"}
