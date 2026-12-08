import json

import boto3

from catalog import language_name
from config import get_settings

MODEL_ID = "global.anthropic.claude-haiku-4-5-20251001-v1:0"


def _write_in(language: str, what: str) -> str:
    """Prompt line asking for `what` in the simulation's language ("" for English)."""
    if (language or "en") == "en":
        return ""
    return f"\nWrite {what} in {language_name(language)}."


def speak_rule(language: str) -> str:
    """Appended to every persona prompt so the avatar never drifts into another language."""
    if (language or "en") == "en":
        return ""
    name = language_name(language)
    return f" Always speak only {name}, even if the learner uses another language."


# Same limits as Simulate's preparation_notes tables (title 120, role 256,
# situation 512, each objective / key fact 256).
PREPARATION_NOTES_LIMITS = {"title": 120, "role": 256, "situation": 512, "item": 256}


def normalize_preparation_notes(data) -> dict:
    """Validates and trims Preparation Notes. Raises ValueError when a field is
    missing or blank, or a list is empty — Simulate refuses those too."""
    if not isinstance(data, dict):
        raise ValueError("preparation_notes must be an object")
    notes = {}
    for key in ("title", "role", "situation"):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"preparation_notes.{key} must be non-empty text")
        if len(value.strip()) > PREPARATION_NOTES_LIMITS[key]:
            raise ValueError(f"preparation_notes.{key} must be at most {PREPARATION_NOTES_LIMITS[key]} characters")
        notes[key] = value.strip()
    for key in ("objectives", "key_facts"):
        items = data.get(key)
        if not isinstance(items, list) or not items or not all(isinstance(i, str) and i.strip() for i in items):
            raise ValueError(f"preparation_notes.{key} must be a non-empty list of non-empty text")
        if any(len(i.strip()) > PREPARATION_NOTES_LIMITS["item"] for i in items):
            raise ValueError(f"each of preparation_notes.{key} must be at most {PREPARATION_NOTES_LIMITS['item']} characters")
        notes[key] = [i.strip() for i in items]
    return notes


class SimulationBuilder:
    """
    Generates authoring-time content for the simulation-creation flow
    (skill suggestions, avatar briefing, simulation name) via Bedrock.
    Mirrors BedrockAnalyzer's client-init/mock-fallback pattern in
    analysis.py, kept separate since it generates authoring-time content
    rather than scoring a finished conversation.
    """

    def __init__(self):
        try:
            region = get_settings().aws_region
            self.client = boto3.client("bedrock-runtime", region_name=region)
        except Exception as e:
            print(f"Bedrock Init Error: {e}")
            self.client = None

    def _invoke(self, prompt: str, max_tokens: int, temperature: float) -> str:
        body = json.dumps(
            {
                "anthropic_version": "bedrock-2023-05-31",
                "max_tokens": max_tokens,
                "temperature": temperature,
                "messages": [{"role": "user", "content": prompt}],
            }
        )
        response = self.client.invoke_model(
            modelId=MODEL_ID,
            accept="application/json",
            contentType="application/json",
            body=body,
        )
        body_text = json.loads(response["body"].read())
        return body_text.get("content", [{}])[0].get("text", "")

    def suggest_skills(self, topic: str, industry: str, learner_role: str, language: str = "en") -> list[str]:
        fallback = ["Active listening", "De-escalation"]
        if not self.client:
            return fallback

        prompt = f"""
You are helping an author design a soft-skills roleplay simulation.

Topic: "{topic}"
Industry: "{industry}"
Learner role: "{learner_role}"

Suggest exactly 2 soft skills the learner should demonstrate in this specific scenario —
tailored to the topic, industry, and learner role above, not generic defaults.
Return ONLY a JSON array of 2 short skill name strings, e.g. ["Active listening", "Objection handling"].{_write_in(language, "the skill names")}
"""
        try:
            completion = self._invoke(prompt, max_tokens=150, temperature=0.8)
            start = completion.find("[")
            end = completion.rfind("]") + 1
            skills = [str(s) for s in json.loads(completion[start:end])][:2]
            while len(skills) < 2:
                skills.append(fallback[len(skills)])
            return skills
        except Exception as e:
            print(f"Error suggesting skills: {e}")
            return fallback

    def suggest_avatar(self, topic: str, industry: str, learner_role: str, avatars: list[dict]) -> str:
        """
        Returns the id of the avatar in `avatars` best suited to this topic/
        industry/role. Falls back to a keyword match against each avatar's
        "industry" tag (or the first "any"-tagged avatar) when Bedrock is
        unavailable, fails, or picks an id that isn't among the candidates.
        """
        fallback_id = self._fallback_avatar_id(industry, avatars)
        if not self.client:
            return fallback_id

        candidates = "\n".join(
            f'- id: "{a["id"]}", name: "{a["name"]}", industry: "{a["industry"]}"'
            for a in avatars
        )
        prompt = f"""
You are helping an author pick an AI avatar persona for a soft-skills roleplay simulation.

Topic: "{topic}"
Industry: "{industry}"
Learner role: "{learner_role}"

Candidate avatars (an avatar tagged "any" suits every industry):
{candidates}

Pick the single best-suited avatar id for this scenario.
Return ONLY a JSON object with exactly this key: "avatar_id".
"""
        try:
            completion = self._invoke(prompt, max_tokens=100, temperature=0.3)
            start = completion.find("{")
            end = completion.rfind("}") + 1
            data = json.loads(completion[start:end])
            avatar_id = data.get("avatar_id")
            if any(a["id"] == avatar_id for a in avatars):
                return avatar_id
            return fallback_id
        except Exception as e:
            print(f"Error suggesting avatar: {e}")
            return fallback_id

    @staticmethod
    def _fallback_avatar_id(industry: str, avatars: list[dict]) -> str:
        industry_lower = industry.lower()
        specific = [a for a in avatars if a["industry"] != "any" and a["industry"] in industry_lower]
        if specific:
            return specific[0]["id"]
        generic = [a for a in avatars if a["industry"] == "any"]
        return (generic[0] if generic else avatars[0])["id"]

    def generate_avatar_briefing(
        self,
        topic: str,
        industry: str,
        learner_role: str,
        skills: list[str],
        avatar_name: str,
        context_hint: str = "",
        goal_hint: str = "",
        language: str = "en",
    ) -> dict | None:
        """
        Returns {"persona_prompt": ..., "opening_line": ..., "avatar_goal": ...}.

        avatar_goal is a short author-facing summary of what the avatar wants
        out of the conversation — framed as a surface request plus the
        underlying emotional need behind it, so the avatar doesn't resolve
        the moment the learner offers a literal fix. The same framing is
        baked into persona_prompt itself, which is what's actually sent to
        the avatar. goal_hint lets the author pin the goal explicitly;
        otherwise Bedrock infers one from the topic/industry.

        Returns None on a live-call failure (as opposed to the "no
        credentials" case below, which returns simple templated text) so
        the caller can show a plain-language failure message with a retry
        action instead of silently falling back.
        """
        if not self.client:
            avatar_goal = goal_hint.strip() or (
                f"Wants their {topic.lower()} concern resolved, and — more than that — "
                "to feel genuinely heard rather than just placated."
            )
            return {
                "persona_prompt": (
                    f"You are {avatar_name}, a character in a roleplay about: {topic}. "
                    f"Industry context: {industry}. You are speaking with a {learner_role}. "
                    f"What you want out of this conversation: {avatar_goal} "
                    "Don't calm down or resolve the situation just because the learner offers "
                    "a fix — only ease up once you feel they've also acknowledged how you feel. "
                    "Stay in character, keep responses to 2-3 sentences, and never reveal "
                    "you are an AI or comment on whether the learner's responses are correct."
                    + speak_rule(language)
                ),
                "opening_line": f"Hi, I need to talk to you about {topic.lower()}.",
                "avatar_goal": avatar_goal,
            }

        hint_line = f'\nAdditional author guidance: "{context_hint}"' if context_hint else ""
        _lang_briefing = ""
        if (language or "en") != "en":
            name = language_name(language)
            _lang_briefing = (
                f"\nThe conversation happens in {name}. Write persona_prompt in English, but state in it that the "
                f"avatar speaks only {name}. Write opening_line in natural, spoken {name} that fits the "
                f"workplace culture. Write avatar_goal in English (it is for the author)."
            )
        goal_line = (
            f'\nThe avatar\'s goal for this conversation (author-specified — use this): "{goal_hint}"'
            if goal_hint
            else "\nNo goal was specified by the author — infer one that fits the topic and industry."
        )
        prompt = f"""
You are helping an author brief an AI avatar for a Conversational Simulation: a roleplay training simulation the learner takes by voice.

Topic: "{topic}"
Industry: "{industry}"
Learner role: "{learner_role}"
Target skills the learner should demonstrate: {", ".join(skills)}
Avatar persona name: "{avatar_name}"{hint_line}{goal_line}

Write:
1. A system prompt ("persona_prompt") that briefs the avatar on who they are, their
   emotional state, what they want out of this conversation, and how to behave.
   Frame the goal as both a surface request (e.g. a refund, a fix, an answer) and the
   underlying emotional need behind it (e.g. wanting to feel heard, respected, or taken
   seriously) — never just the literal ask. Explicitly instruct the avatar not to calm
   down or resolve the situation the moment the learner offers a solution; it should
   only ease up once the learner has also addressed the underlying need. Keep the avatar
   staying in character, responses to 2-3 sentences, never revealing it's an AI, and
   never telling the learner whether their responses are correct or incorrect.
2. A short opening line ("opening_line") the avatar says first to open the conversation.
3. A one-sentence summary ("avatar_goal") of what the avatar wants out of this
   conversation — surface request plus underlying need — for the author's reference.

Return ONLY a JSON object with exactly these keys: "persona_prompt", "opening_line", "avatar_goal".{_lang_briefing}
"""
        try:
            completion = self._invoke(prompt, max_tokens=450, temperature=0.7)
            start = completion.find("{")
            end = completion.rfind("}") + 1
            data = json.loads(completion[start:end])
            if not all(k in data for k in ("persona_prompt", "opening_line", "avatar_goal")):
                raise ValueError("missing keys in generation response")
            data["persona_prompt"] = data["persona_prompt"].rstrip() + speak_rule(language)
            return data
        except Exception as e:
            print(f"Error generating avatar briefing: {e}")
            return None

    def generate_learner_overview(
        self,
        topic: str,
        industry: str,
        learner_role: str,
        skills: list[str],
        avatar_name: str,
        language: str = "en",
    ) -> str:
        """
        Returns a short (2-4 sentence) briefing shown to the learner on the
        Intro page: sets up who they are, who they're about to speak with,
        and what they should aim to demonstrate — without giving away how
        the conversation should go.
        """
        fallback = (
            f"You are a **{learner_role}** in the **{industry}** industry. "
            f"**{avatar_name}** approaches you about the following situation: {topic}. "
            f"Your goal is to demonstrate: {', '.join(skills)}."
        )
        if not self.client:
            return fallback

        prompt = f"""
You are writing a short briefing shown to a learner right before they start a Conversational
Simulation: a roleplay training conversation they take by voice with an AI avatar.

Topic: "{topic}"
Industry: "{industry}"
Learner role: "{learner_role}"
Skills the learner should demonstrate: {", ".join(skills)}
Avatar persona name: "{avatar_name}"

Write 2-4 sentences, in second person, that:
1. Set the scene and tell the learner who they are and who they're about to speak with.
2. State what {avatar_name} wants or is upset about, without telling the learner how to respond.
3. Name the skills the learner should aim to demonstrate.

Return ONLY the briefing text, no preamble, no markdown headers.{_write_in(language, "the briefing")}
"""
        try:
            overview = self._invoke(prompt, max_tokens=250, temperature=0.6).strip()
            return overview or fallback
        except Exception as e:
            print(f"Error generating learner overview: {e}")
            return fallback

    def generate_preparation_notes(
        self,
        topic: str,
        industry: str,
        learner_role: str,
        skills: list[str],
        avatar_name: str,
        persona_prompt: str,
        language: str = "en",
    ) -> dict | None:
        """
        Returns the Preparation Notes shown beside the live avatar for the whole
        conversation — the same shape as Simulate's PreparationNotes (PLAT-16601,
        PLAT-17341): {"title", "role", "situation", "objectives": [...], "key_facts": [...]}.

        Generated from the persona prompt so the facts match what the avatar
        believes. Returns None on a live-call failure, like the briefing.
        """
        if not self.client:
            return {
                "title": f"Conversation with {avatar_name}"[:120],
                "role": f"{learner_role} in {industry}."[:256],
                "situation": topic[:512],
                "objectives": [f"Demonstrate {skill.lower()}" for skill in skills][:4] or ["Resolve the situation"],
                "key_facts": [f"{avatar_name} has asked to talk to you about this."],
            }

        prompt = f"""
You are writing the Preparation Notes a learner reads, beside a live AI avatar, while they practise a
roleplay conversation. They glance at them mid-conversation, so every line must be short and scannable.

Topic: "{topic}"
Industry: "{industry}"
Learner role: "{learner_role}"
Skills the learner should demonstrate: {", ".join(skills)}
Avatar persona name: "{avatar_name}"
The avatar's briefing (what the avatar believes and wants):
\"\"\"{persona_prompt}\"\"\"

Write, in second person where natural:
- "title": what the conversation is, one line (max 80 characters), e.g. "Performance one-to-one with Marcus Teel".
- "role": who the learner is in this conversation, one sentence (max 200 characters).
- "situation": what has happened before the conversation starts, 1-2 sentences (max 400 characters).
- "objectives": 2-4 things the learner sets out to achieve, in order, each a short phrase (max 120 characters).
- "key_facts": 2-4 checkable facts the learner would have on file going in: numbers, dates, events, history
  (e.g. "Close rate dropped from 24% to 9%"). Each a short phrase (max 120 characters). Never feelings,
  motives or what the avatar really wants. They must agree with the avatar's briefing; add concrete
  details (figures, dates) that fit it.

The learner must discover the avatar's feelings and hidden need in the conversation: never state them
anywhere in the notes, and don't tell the learner how to handle the conversation.
Return ONLY a JSON object with exactly these keys: "title", "role", "situation", "objectives", "key_facts".{_write_in(language, "every value")}
"""
        try:
            completion = self._invoke(prompt, max_tokens=600, temperature=0.6)
            start = completion.find("{")
            end = completion.rfind("}") + 1
            data = json.loads(completion[start:end])
            return normalize_preparation_notes(data)
        except Exception as e:
            print(f"Error generating preparation notes: {e}")
            return None

    def suggest_simulation_name(self, topic: str, skills: list[str], language: str = "en") -> str:
        fallback = f"{topic[:40]} — {' & '.join(skills)}"
        if not self.client:
            return fallback

        prompt = f"""
Suggest a short, plain-language name (max 8 words) for a soft-skills training simulation about:
Topic: "{topic}"
Skills practiced: {", ".join(skills)}

Return ONLY the name as plain text, no quotes, no preamble.{_write_in(language, "the name")}
"""
        try:
            name = self._invoke(prompt, max_tokens=40, temperature=0.7).strip().strip('"')
            return name or fallback
        except Exception as e:
            print(f"Error suggesting simulation name: {e}")
            return fallback
