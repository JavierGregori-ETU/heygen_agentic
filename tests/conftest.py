import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config import Customer, Settings  # noqa: E402
from service import SimulationService  # noqa: E402
from store import Store  # noqa: E402

ACME = Customer(id="acme", name="Acme", key="k_acme")
GLOBEX = Customer(id="globex", name="Globex", key="k_globex")


class FakeBuilder:
    """Stands in for SimulationBuilder (Bedrock). Records calls."""

    calls: list[str] = []
    languages: list[str] = []
    fail_briefing = False
    fail_notes = False

    def suggest_skills(self, topic, industry, learner_role, language="en"):
        self.calls.append("skills")
        self.languages.append(language)
        return ["Empathy", "De-escalation"]

    def suggest_avatar(self, topic, industry, learner_role, avatars):
        self.calls.append("avatar")
        return "09919247-f4b2-45d8-a75e-86fc2fceaebf"  # Katya

    def generate_avatar_briefing(
        self, topic, industry, learner_role, skills, avatar_name, context_hint="", goal_hint="", language="en"
    ):
        self.calls.append("briefing")
        self.languages.append(language)
        if FakeBuilder.fail_briefing:
            return None
        return {
            "persona_prompt": f"You are {avatar_name}. {context_hint}".strip(),
            "opening_line": "I need to talk to someone.",
            "avatar_goal": goal_hint or "Wants to feel heard.",
        }

    def generate_learner_overview(self, topic, industry, learner_role, skills, avatar_name, language="en"):
        self.calls.append("overview")
        self.languages.append(language)
        return f"You are a {learner_role}. {avatar_name} is upset."

    def generate_preparation_notes(self, topic, industry, learner_role, skills, avatar_name, persona_prompt, language="en"):
        self.calls.append("preparation_notes")
        self.languages.append(language)
        if FakeBuilder.fail_notes:
            return None
        return {
            "title": f"Conversation with {avatar_name}",
            "role": learner_role,
            "situation": topic,
            "objectives": ["Calm the guest"],
            "key_facts": ["Room 214 was double-booked"],
        }

    def suggest_simulation_name(self, topic, skills, language="en"):
        self.calls.append("name")
        self.languages.append(language)
        return "Calming an angry guest"


def make_settings(tmp_path, **overrides) -> Settings:
    base = dict(
        heygen_api_key=None,
        heygen_default_avatar_id="avatar_default",
        aws_region="us-east-1",
        public_api_url="https://api.test",
        learner_app_url="https://learn.test",
        data_dir=tmp_path,
        preview_sessions_per_day=3,
        generation_calls_per_day=5,
        customers=(ACME, GLOBEX),
    )
    base.update(overrides)
    return Settings(**base)


@pytest.fixture
def settings(tmp_path):
    return make_settings(tmp_path)


@pytest.fixture
def service(settings):
    FakeBuilder.calls = []
    FakeBuilder.languages = []
    FakeBuilder.fail_briefing = False
    FakeBuilder.fail_notes = False
    return SimulationService(store=Store(settings.data_dir), settings=settings, builder_factory=FakeBuilder)


@pytest.fixture
def draft(service):
    return service.generate_simulation(ACME, topic="Angry hotel guest", industry="Hospitality", learner_role="Front desk agent")
