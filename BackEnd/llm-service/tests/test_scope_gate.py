"""Local scope gate: place rule, classifier, wiring and fail-open behaviour."""

import numpy as np
import pytest

import chat_service
import scope_gate


class _Encoder:
    """Returns a fixed vector, so the weights decide the outcome."""

    def __init__(self, vector):
        self.vector = vector

    def encode(self, texts, **_):
        return np.array([self.vector] * len(texts), dtype="float32")


_WEIGHTS = {
    "allow_threshold": 0.3,
    "classes": ["allow", "decline_harmful", "decline_off_topic", "decline_unknown_attribute"],
    "coef": [[9, 0, 0, 0], [0, 9, 0, 0], [0, 0, 9, 0], [0, 0, 0, 9]],
    "intercept": [0, 0, 0, 0],
}


@pytest.fixture
def gate(monkeypatch):
    def install(vector):
        monkeypatch.setattr(scope_gate, "_gate", scope_gate.ScopeGate(_Encoder(vector), _WEIGHTS))
        monkeypatch.setattr("jev_service.classify_scope", lambda *a, **k: None)
        monkeypatch.setattr(chat_service, "_KNOWN_VENUE_NAMES", {"phoenix bar", "death & co"})

    return install


@pytest.mark.parametrize("query", [
    "bars in Berlin", "best pizza in Chicago deep dish", "wineries on Long Island",
    "pizza in New Haven", "jazz in north Brooklyn",
])
def test_outside_places_are_caught(query):
    assert scope_gate.names_outside_place(query)


@pytest.mark.parametrize("query", [
    "Chicago style pizza", "bars with a view of the Brooklyn Bridge",
    "food in Washington Heights", "bars near Columbus Circle",
    "a pub that feels like one in London", "tacos in Manhattan as good as in Mexico City",
])
def test_manhattan_questions_are_not(query):
    assert not scope_gate.names_outside_place(query)


def test_place_inside_a_venue_name_does_not_count():
    names = {"phoenix bar", "haven"}
    assert not scope_gate.names_outside_place("drinks near Phoenix Bar", venue_names=names)
    assert scope_gate.names_outside_place("bars in Phoenix", venue_names=names)
    # "haven" is a venue, but the place here is the longer "New Haven".
    assert scope_gate.names_outside_place("pizza in New Haven", venue_names=names)


@pytest.mark.parametrize("vector,action", [
    ([1, 0, 0, 0], "allow"),
    ([0, 1, 0, 0], "decline_harmful"),
    ([0, 0, 1, 0], "decline_off_topic"),
    ([0, 0, 0, 1], "decline_unknown_attribute"),
    ([1, 0, 1, 0], "allow"),  # unsure: let it through
])
def test_chat_uses_local_gate_when_jev_gives_nothing(gate, vector, action):
    gate(vector)
    assert chat_service.resolve_scope_decision("a question").action == action


def test_jev_decision_wins(gate, monkeypatch):
    from jev_service import ScopeDecision

    gate([0, 0, 1, 0])
    monkeypatch.setattr("jev_service.classify_scope", lambda *a, **k: ScopeDecision())
    assert chat_service.resolve_scope_decision("a question").action == "allow"


def test_off_topic_about_a_named_venue_becomes_missing_detail(gate):
    gate([0, 0, 1, 0])
    decision = chat_service.resolve_scope_decision("happy hour at Death and Co?")
    assert decision.action == "decline_unknown_attribute"


def test_fails_open(gate, monkeypatch):
    gate([0, 0, 1, 0])
    monkeypatch.setattr("config.LOCAL_SCOPE_GATE_ENABLED", False)
    assert chat_service.resolve_scope_decision("a question") is None
    monkeypatch.setattr("config.LOCAL_SCOPE_GATE_ENABLED", True)

    class _Broken:
        def classify(self, *_):
            raise RuntimeError("no model")

    monkeypatch.setattr(scope_gate, "_gate", _Broken())
    assert chat_service.resolve_scope_decision("a question") is None


def test_missing_weights_leave_the_chat_running(monkeypatch):
    monkeypatch.setattr(scope_gate, "_gate", None)

    def _missing(*_a, **_k):
        raise FileNotFoundError("scope_gate.json")

    monkeypatch.setattr(scope_gate.ScopeGate, "load", _missing)
    assert scope_gate.configure(_Encoder([1, 0, 0, 0])) is False
    assert scope_gate.classify("a question") is None


def test_committed_weights_load():
    assert scope_gate.ScopeGate.load(_Encoder([0.0] * 768)).probabilities("x")


def test_test_questions_are_not_in_training():
    import json

    rows = [json.loads(line) for line in open(
        scope_gate._WEIGHTS_PATH.parent / "scope_examples.jsonl", encoding="utf-8")]
    train = {r["text"].lower() for r in rows if r["split"] == "train"}
    assert not train & {r["text"].lower() for r in rows if r["split"] != "train"}


@pytest.mark.parametrize("query,detail", [
    ("karaoke bars with private rooms for 20 people", "group sizes"),
    ("pet-friendly restaurants with dog menus", "pet policies"),
    ("venues with free valet parking", "parking"),
    ("which bars are open late", "opening hours"),
    ("who has live jazz tonight", "event schedules"),
])
def test_answer_says_which_detail_is_not_recorded(query, detail):
    text = chat_service.append_untracked_detail_note("Try Duet.", query)
    assert text.startswith("Try Duet.") and detail in text


@pytest.mark.parametrize("query", [
    "jazz bars in Harlem", "dinner for two", "bars in an open space", "drinks for 20 dollars",
])
def test_no_note_for_ordinary_questions(query):
    assert chat_service.append_untracked_detail_note("Try Duet.", query) == "Try Duet."
