import pytest

from conftest import ACME, GLOBEX, FakeBuilder
from service import ServiceError
from store import context_hash


# ── generate ────────────────────────────────────────────────────────────────

def test_generate_creates_complete_draft_with_preview_link(draft):
    assert draft["status"] == "draft"
    assert draft["skills"] == ["Empathy", "De-escalation"]
    assert draft["avatar_name"] == "Katya"
    assert draft["persona_prompt"].startswith("You are Katya")
    assert draft["learner_overview"]
    assert draft["simulation_name"] == "Calming an angry guest"
    assert draft["preview_url"].startswith(f"https://learn.test/?sim={draft['id']}&preview=")
    assert draft["share_url"] is None
    assert "customer_id" not in draft and "preview_token" not in draft


def test_generate_respects_caller_overrides(service):
    sim = service.generate_simulation(
        ACME, topic="t", industry="Legal", learner_role="Paralegal",
        skills=["Clarity"], avatar_id="6e32f90a-f566-45be-9ec7-a5f6999ee606", avatar_name="Judith",
        simulation_name="My sim", pass_threshold=70,
    )
    assert sim["skills"] == ["Clarity"]
    assert sim["avatar_id"] == "6e32f90a-f566-45be-9ec7-a5f6999ee606"
    assert sim["avatar_name"] == "Judith"
    assert sim["simulation_name"] == "My sim"
    assert sim["pass_fail"] is True and sim["pass_threshold"] == 70
    assert "skills" not in FakeBuilder.calls and "avatar" not in FakeBuilder.calls and "name" not in FakeBuilder.calls


@pytest.mark.parametrize(
    "kwargs, message",
    [
        (dict(topic="", industry="x", learner_role="y"), "topic"),
        (dict(topic="t", industry="x", learner_role="y", avatar_id="nope"), "avatar_id"),
        (dict(topic="t", industry="x", learner_role="y", background_id="moon"), "background_id"),
        (dict(topic="t", industry="x", learner_role="y", pass_threshold=150), "pass_threshold"),
        (dict(topic="t", industry="x", learner_role="y", skills=[]), "skills"),
    ],
)
def test_generate_rejects_invalid_input(service, kwargs, message):
    with pytest.raises(ServiceError) as e:
        service.generate_simulation(ACME, **kwargs)
    assert e.value.code == "invalid" and message in e.value.message


def test_generate_reports_briefing_failure(service):
    FakeBuilder.fail_briefing = True
    with pytest.raises(ServiceError) as e:
        service.generate_simulation(ACME, topic="t", industry="x", learner_role="y")
    assert e.value.code == "generation_failed"


# ── update / regenerate ─────────────────────────────────────────────────────

def test_update_changes_fields_and_warns_when_briefing_goes_stale(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"skills": ["Empathy", "Clarity"]})
    assert out["simulation"]["skills"] == ["Empathy", "Clarity"]
    assert any("briefing" in w for w in out["warnings"])


def test_update_persona_prompt_directly_has_no_stale_briefing_warning(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"persona_prompt": "You are sarcastic Katya."})
    assert out["simulation"]["persona_prompt"] == "You are sarcastic Katya."
    assert not any("briefing" in w for w in out["warnings"])


def test_switching_avatar_follows_its_name_and_warns(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"avatar_id": "03f8332d-9046-42a1-bff3-3b2309f77b58"})
    assert out["simulation"]["avatar_name"] == "Graham"
    assert any("briefing" in w for w in out["warnings"])


def test_switching_avatar_keeps_custom_name(service, draft):
    service.update_simulation(ACME, draft["id"], {"avatar_name": "Mrs Patel"})
    out = service.update_simulation(ACME, draft["id"], {"avatar_id": "03f8332d-9046-42a1-bff3-3b2309f77b58"})
    assert out["simulation"]["avatar_name"] == "Mrs Patel"


def test_background_on_non_green_screen_avatar_warns(service, draft):
    service.update_simulation(ACME, draft["id"], {"avatar_id": "513fd1b7-7ef9-466d-9af2-344e51eeb833"})  # Ann
    out = service.update_simulation(ACME, draft["id"], {"background_id": "office"})
    assert any("won't be visible" in w for w in out["warnings"])


def test_pass_threshold_none_disables_pass_fail(service, draft):
    service.update_simulation(ACME, draft["id"], {"pass_threshold": 80})
    out = service.update_simulation(ACME, draft["id"], {"pass_threshold": None})
    assert out["simulation"]["pass_fail"] is False


def test_update_rejects_unknown_and_wrongly_typed_fields(service, draft):
    with pytest.raises(ServiceError, match="Can't edit"):
        service.update_simulation(ACME, draft["id"], {"status": "published"})
    with pytest.raises(ServiceError, match="Wrong type"):
        service.update_simulation(ACME, draft["id"], {"skills": "Empathy"})


def test_regenerate_briefing_uses_hint(service, draft):
    out = service.regenerate(ACME, draft["id"], "briefing", context_hint="More sarcastic.")
    assert "More sarcastic." in out["simulation"]["persona_prompt"]
    assert out["simulation"]["context_hint"] == "More sarcastic."


def test_regenerate_rejects_unknown_part(service, draft):
    with pytest.raises(ServiceError, match="part must be"):
        service.regenerate(ACME, draft["id"], "everything")


# ── lifecycle ───────────────────────────────────────────────────────────────

def test_publish_returns_share_url_and_published_stays_editable(service, draft):
    pub = service.publish_simulation(ACME, draft["id"])
    assert pub["status"] == "published"
    assert pub["share_url"] == f"https://learn.test/?sim={draft['id']}"
    out = service.update_simulation(ACME, draft["id"], {"opening_line": "Finally, someone!"})
    assert out["simulation"]["status"] == "published"


def test_archived_simulation_cannot_be_edited_or_opened(service, draft):
    service.archive_simulation(ACME, draft["id"])
    with pytest.raises(ServiceError) as e:
        service.update_simulation(ACME, draft["id"], {"opening_line": "x"})
    assert e.value.code == "conflict"
    with pytest.raises(ServiceError):
        service.open_for_learner(draft["id"], None)
    assert service.list_simulations(ACME)["simulations"] == []
    assert len(service.list_simulations(ACME, include_archived=True)["simulations"]) == 1


def test_assign_learners_validates(service, draft):
    out = service.assign_learners(ACME, draft["id"], ["a@b.com", "a@b.com"], ["Team Leads"])
    assert out["assigned_learners"] == ["a@b.com"]
    with pytest.raises(ServiceError):
        service.assign_learners(ACME, draft["id"], ["not-an-email"])
    with pytest.raises(ServiceError):
        service.assign_learners(ACME, draft["id"], groups=["Astronauts"])


# ── isolation & caps ────────────────────────────────────────────────────────

def test_other_customer_cannot_see_or_touch_simulation(service, draft):
    for call in (
        lambda: service.get_simulation(GLOBEX, draft["id"]),
        lambda: service.update_simulation(GLOBEX, draft["id"], {"opening_line": "x"}),
        lambda: service.publish_simulation(GLOBEX, draft["id"]),
        lambda: service.get_results(GLOBEX, draft["id"]),
        lambda: service.archive_simulation(GLOBEX, draft["id"]),
    ):
        with pytest.raises(ServiceError) as e:
            call()
        assert e.value.code == "not_found"
    assert service.list_simulations(GLOBEX)["simulations"] == []


def test_generation_cap_per_customer(service):
    for _ in range(5):
        service.generate_simulation(ACME, topic="t", industry="x", learner_role="y")
    with pytest.raises(ServiceError) as e:
        service.generate_simulation(ACME, topic="t", industry="x", learner_role="y")
    assert e.value.code == "limit_exceeded" and "5" in e.value.message
    # Another customer has its own budget.
    service.generate_simulation(GLOBEX, topic="t", industry="x", learner_role="y")


def test_preview_session_cap(service, draft):
    sim, _ = service.open_for_learner(draft["id"], service.store.load_simulation(draft["id"])["preview_token"])
    for _ in range(3):
        service.consume_preview_session(sim)
    with pytest.raises(ServiceError) as e:
        service.consume_preview_session(sim)
    assert e.value.code == "limit_exceeded"


# ── learner side ────────────────────────────────────────────────────────────

def test_open_for_learner_rules(service, draft):
    token = service.store.load_simulation(draft["id"])["preview_token"]
    with pytest.raises(ServiceError, match="hasn't been published"):
        service.open_for_learner(draft["id"], None)
    with pytest.raises(ServiceError, match="preview link isn't valid"):
        service.open_for_learner(draft["id"], "wrong")
    _, is_test = service.open_for_learner(draft["id"], token)
    assert is_test is True
    service.publish_simulation(ACME, draft["id"])
    _, is_test = service.open_for_learner(draft["id"], None)
    assert is_test is False
    with pytest.raises(ServiceError):
        service.open_for_learner("../../etc/passwd", None)


class FakeHeyGen:
    def __init__(self):
        self.created = []

    def create_context(self, name, prompt, opening_text):
        self.created.append((name, prompt))
        return f"ctx-{len(self.created)}"


def test_heygen_context_is_reused_until_persona_changes(service, draft):
    heygen = FakeHeyGen()
    sim = service.store.load_simulation(draft["id"])
    assert service.ensure_heygen_context(sim, heygen) == "ctx-1"
    sim = service.store.load_simulation(draft["id"])
    assert service.ensure_heygen_context(sim, heygen) == "ctx-1"  # cached
    service.update_simulation(ACME, draft["id"], {"persona_prompt": "You are a much angrier Katya."})
    sim = service.store.load_simulation(draft["id"])
    assert service.ensure_heygen_context(sim, heygen) == "ctx-2"  # edit reaches the avatar
    assert heygen.created[-1][1].startswith("You are a much angrier Katya.")
    assert "Room 214 was double-booked" in heygen.created[-1][1]  # key facts reach the avatar
    assert context_hash(sim) in heygen.created[-1][0]


# ── results ─────────────────────────────────────────────────────────────────

def _analysis(score):
    return {"score": score, "feedback": "ok", "skills": {"Empathy": score, "De-escalation": score - 10}, "moments": []}


def test_results_aggregate_and_exclude_test_runs(service, draft):
    service.update_simulation(ACME, draft["id"], {"pass_threshold": 70})
    service.publish_simulation(ACME, draft["id"])
    sim = service.store.load_simulation(draft["id"])
    assert service.record_attempt(sim, "a1", False, "Katya: hi\nYou: hello", _analysis(80))
    assert not service.record_attempt(sim, "a1", False, "dup", _analysis(10))  # rerun-safe
    service.record_attempt(sim, "a2", False, "t", _analysis(60))
    service.record_attempt(sim, "p1", True, "t", _analysis(0))

    res = service.get_results(ACME, draft["id"])
    assert res["attempts_count"] == 2
    assert res["average_score"] == 70.0
    assert res["pass_rate"] == 50.0
    assert res["average_skill_scores"] == {"Empathy": 70.0, "De-escalation": 60.0}
    assert "transcript" not in res["attempts"][0]
    assert service.get_results(ACME, draft["id"], include_test_runs=True)["attempts_count"] == 3
    assert service.get_results(ACME, draft["id"], include_transcripts=True)["attempts"][0]["transcript"]
    assert service.list_simulations(ACME)["simulations"][0]["attempts"] == 2


# ── language ────────────────────────────────────────────────────────────────

def test_generate_defaults_to_english(draft):
    assert draft["language"] == "en"
    assert set(FakeBuilder.languages) == {"en"}


def test_generate_in_japanese_passes_language_to_every_generation(service):
    sim = service.generate_simulation(ACME, topic="t", industry="B2B sales", learner_role="VP of Sales", language="JA")
    assert sim["language"] == "ja"
    assert FakeBuilder.languages and set(FakeBuilder.languages) == {"ja"}


def test_generate_rejects_unsupported_language(service):
    with pytest.raises(ServiceError) as e:
        service.generate_simulation(ACME, topic="t", industry="x", learner_role="y", language="klingon")
    assert e.value.code == "invalid" and "language" in e.value.message
    assert FakeBuilder.calls == []


def test_regenerate_uses_the_simulation_language(service):
    sim = service.generate_simulation(ACME, topic="t", industry="x", learner_role="y", language="ja")
    FakeBuilder.languages = []
    service.regenerate(ACME, sim["id"], "briefing")
    assert FakeBuilder.languages == ["ja"]


def test_changing_language_warns_about_stale_content(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"language": "ja"})
    assert out["simulation"]["language"] == "ja"
    text = " ".join(out["warnings"])
    for part in ("briefing", "overview", "name", "skills"):
        assert part in text


def test_old_simulations_without_language_read_as_english(service, draft):
    stored = service.store.load_simulation(draft["id"])
    stored.pop("language")
    service.store.save_simulation(stored)
    assert service.get_simulation(ACME, draft["id"])["language"] == "en"
    out = service.update_simulation(ACME, draft["id"], {"language": "en"})
    assert out["warnings"] == []


def test_language_prompt_helpers():
    from simulation_builder import _write_in, speak_rule

    assert speak_rule("en") == "" and _write_in("en", "x") == ""
    assert "only Japanese" in speak_rule("ja")
    assert "in Japanese" in _write_in("ja", "the name")


# ── preparation notes ───────────────────────────────────────────────────────

NOTES = {
    "title": "Territory change with Shawn",
    "role": "VP of Sales",
    "situation": "Shawn's territory was reassigned last week.",
    "objectives": ["Hear Shawn out", "Explain the decision"],
    "key_facts": ["Pipeline fell from $2.1M to $0.9M"],
}


def test_generate_includes_preparation_notes(draft):
    notes = draft["preparation_notes"]
    assert notes["title"] == "Conversation with Katya"
    assert notes["objectives"] and notes["key_facts"]


def test_generate_keeps_going_when_notes_fail(service):
    FakeBuilder.fail_notes = True
    sim = service.generate_simulation(ACME, topic="t", industry="x", learner_role="y")
    assert sim["preparation_notes"] is None


def test_regenerate_preparation_notes(service, draft):
    service.update_simulation(ACME, draft["id"], {"preparation_notes": NOTES})
    out = service.regenerate(ACME, draft["id"], "preparation_notes")
    assert out["simulation"]["preparation_notes"]["title"] == "Conversation with Katya"


def test_regenerate_notes_failure_is_reported(service, draft):
    FakeBuilder.fail_notes = True
    with pytest.raises(ServiceError) as e:
        service.regenerate(ACME, draft["id"], "preparation_notes")
    assert e.value.code == "generation_failed"


def test_update_preparation_notes_replaces_them(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"preparation_notes": NOTES})
    assert out["simulation"]["preparation_notes"] == NOTES
    assert out["warnings"] == []


@pytest.mark.parametrize(
    "bad, message",
    [
        ({**NOTES, "title": " "}, "title"),
        ({**NOTES, "title": "x" * 121}, "title"),
        ({**NOTES, "situation": "x" * 513}, "situation"),
        ({**NOTES, "objectives": []}, "objectives"),
        ({k: v for k, v in NOTES.items() if k != "key_facts"}, "key_facts"),
        ({**NOTES, "key_facts": ["ok", ""]}, "key_facts"),
        ({**NOTES, "key_facts": ["x" * 257]}, "key_facts"),
    ],
)
def test_update_rejects_invalid_preparation_notes(service, draft, bad, message):
    with pytest.raises(ServiceError) as e:
        service.update_simulation(ACME, draft["id"], {"preparation_notes": bad})
    assert e.value.code == "invalid" and message in e.value.message


def test_changing_the_briefing_warns_notes_are_stale(service, draft):
    out = service.update_simulation(ACME, draft["id"], {"persona_prompt": "You are Katya, furious."})
    assert any("preparation notes" in w for w in out["warnings"])
    out = service.regenerate(ACME, draft["id"], "briefing")
    assert any("preparation_notes" in w for w in out["warnings"])


def test_avatar_is_told_the_key_facts(service, draft):
    from service import heygen_prompt

    service.update_simulation(ACME, draft["id"], {"preparation_notes": NOTES})
    sim = service.store.load_simulation(draft["id"])
    prompt = heygen_prompt(sim)
    assert prompt.startswith(sim["persona_prompt"]) and "Pipeline fell from $2.1M to $0.9M" in prompt


def test_new_key_facts_give_the_avatar_a_new_context(service, draft):
    sim = service.store.load_simulation(draft["id"])
    before = context_hash(sim)
    service.update_simulation(ACME, draft["id"], {"preparation_notes": NOTES})
    assert context_hash(service.store.load_simulation(draft["id"])) != before


def test_old_simulations_without_notes_read_as_none(service, draft):
    stored = service.store.load_simulation(draft["id"])
    stored.pop("preparation_notes")
    service.store.save_simulation(stored)
    assert service.get_simulation(ACME, draft["id"])["preparation_notes"] is None
