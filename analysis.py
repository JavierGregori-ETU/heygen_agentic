import boto3
import json

from catalog import language_name
from config import get_settings


def _reply_in(language: str, what: str) -> str:
    if (language or "en") == "en":
        return ""
    return f"\nThe conversation is in {language_name(language)}. Write {what} in {language_name(language)}."


class BedrockAnalyzer:
    def __init__(self):
        try:
            region = get_settings().aws_region
            self.client = boto3.client("bedrock-runtime", region_name=region)
        except Exception as e:
            print(f"Bedrock Init Error: {e}")
            self.client = None

    def analyze_performance(self, transcript, skills=None, persona_name="the character", situation="", language="en"):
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
Keep the "skills" keys and each moment's "skill" exactly as listed above.{_reply_in(language, '"feedback" and every "remark"')}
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
