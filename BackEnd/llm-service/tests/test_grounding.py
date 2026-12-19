"""The model is shown only real venue facts, and exact mistakes are corrected."""

import csv
from pathlib import Path

import pytest

import chat_service as cs
from jev_service import AnswerVerification

SERVICE = Path(__file__).resolve().parents[1]
DTO = {"id": 1, "name": "Le Bain", "zone": "Meatpacking", "type": "Bar", "price": "expensive",
       "description": "night club", "summary": "Rooftop club.", "tags": "rooftop"}


@pytest.fixture(autouse=True)
def no_google(monkeypatch):
    import google_places

    monkeypatch.setattr(google_places, "enrich_venue_with_google_reviews", lambda loc: "")


def test_catalog_holds_ratings_and_no_reviews():
    with open(SERVICE / "corpus/v1/venues.csv", encoding="utf-8") as handle:
        reviews = [row["reviews"] for row in csv.DictReader(handle)]
    assert [r for r in reviews if len(r) > len("Rating: 4.7")] == []


def test_catalog_review_text_never_reaches_the_model():
    ctx, _ = cs.format_retrieval_context(
        [{**DTO, "reviews": "Rating: 4.2 \u2014 Best sound system", "num_reviews": 9999}])
    assert "Rating: 4.2/5" in ctx
    assert "sound system" not in ctx and "9999" not in ctx and "What people say" not in ctx


def test_google_reviews_are_shown_with_one_rating(monkeypatch):
    import google_places

    monkeypatch.setattr(google_places, "enrich_venue_with_google_reviews",
                        lambda loc: "Google rating: 3.4/5 | What people say: [5/5] Superb view")
    ctx, _ = cs.format_retrieval_context([{**DTO, "reviews": "Rating: 4.2"}])
    assert "Superb view" in ctx and "Rating: 4.2" not in ctx and "real Google reviews" in ctx


def test_filler_blurb_and_tags_are_dropped():
    ctx, _ = cs.format_retrieval_context([{
        **DTO, "name": "Smalls", "tags": "Italian, fast-casual",
        "summary": "Smalls is a notable spot in Manhattan offering a unique experience and popular dishes."}])
    assert "notable spot" not in ctx and "Italian" not in ctx and "night club" in ctx


def _system(query, busyness):
    messages, _ = cs.build_chat_messages(
        query, [], retrieval_context="ctx", busyness_context=busyness)
    return messages[0]["content"].lower()


def test_prompt_is_silent_about_missing_crowd_data():
    assert "busyness" not in _system("jazz bars", cs.NO_BUSYNESS_MESSAGE)


def test_prompt_admits_missing_crowd_data_when_asked():
    assert "cannot tell how busy" in _system("is SoHo crowded now?", cs.NO_BUSYNESS_MESSAGE)


def test_prompt_includes_crowd_data_when_present():
    assert "east village: busy" in _system("jazz bars", "East Village: busy")


CITES = [{"name": "El Bar"}, {"name": "Bar"}, {"name": "Le Bain"}]


@pytest.mark.parametrize("text, expected", [
    ("Try **Le Bain [1]** tonight", "Try **Le Bain [3]** tonight"),
    ("Try **Le Bain** [2].", "Try **Le Bain** [3]."),
    ("El Bar [1] is fun", "El Bar [1] is fun"),
    ("Somewhere Else [2] is fun", "Somewhere Else [2] is fun"),
])
def test_citation_numbers_follow_the_name(text, expected):
    assert cs.correct_generated_answer(text, "ctx", CITES) == expected


def test_invented_guest_quote_is_removed_and_real_one_kept():
    ctx = "What people say: [5/5] Superb view, great staff"
    fake = 'Le Bain [3] is a rooftop. What people say: "Truly unforgettable evening." Go early.'
    real = 'Le Bain [3] is a rooftop. What people say: "Superb view, great staff"'
    assert cs.correct_generated_answer(fake, ctx, CITES) == "Le Bain [3] is a rooftop. Go early."
    assert cs.correct_generated_answer(real, ctx, CITES) == real


def test_note_names_the_claim():
    note = cs.unverified_note(AnswerVerification(
        action="caveat", unsupported_sentences=("- **Le Bain [1]** has mimosas.",)))
    assert "\u201cLe Bain has mimosas.\u201d" in note


def test_judge_sees_everything_the_model_saw():
    from eval_service import _build_context_strings_from_results

    results = [{**DTO, "reviews": "Rating: 4.2", "address": "444 W 13th St"}]
    shown, _ = cs.format_retrieval_context(results)
    (judged,) = _build_context_strings_from_results(results)
    assert shown in judged and "444 W 13th St" in judged


@pytest.mark.parametrize("busyness, included", [
    ("Central Harlem: 0.85 (packed)", True), (cs.NO_BUSYNESS_MESSAGE, False), (None, False),
])
def test_answer_check_sees_the_crowd_data(monkeypatch, busyness, included):
    import jev_service

    seen = {}
    monkeypatch.setattr(cs, "JEV_ENABLED", True)
    monkeypatch.setattr(cs, "JEV_GUARDRAIL_ENABLED", True)
    monkeypatch.setattr(jev_service, "verify_answer",
                        lambda answer, context, **kwargs: seen.update(context=context))
    cs.resolve_answer_verification("Harlem is packed.", "venues", CITES, busyness)
    assert ("busyness" not in seen["context"]) and (("0.85 (packed)" in seen["context"]) is included)


def test_chat_passes_fetched_crowd_data_to_the_check(monkeypatch):
    seen = []
    monkeypatch.setattr(cs, "build_busyness_context", lambda **kwargs: "SoHo: 0.2 (quiet)")
    monkeypatch.setattr(cs, "resolve_answer_verification", lambda *args: seen.append(args))
    cs.get_ai_response_with_metadata(
        "rooftop clubs", [], search_helper=lambda *a, **k: [DTO],
        hf_call=lambda messages: {"choices": [{"message": {"content": "Le Bain [1] is a club."}}]})
    assert seen and seen[0][3] == "SoHo: 0.2 (quiet)"


@pytest.mark.parametrize("query, history, reason, action, expected", [
    ("which of those is the cheapest?", ["jazz bars"], "classifier", "decline_off_topic", "allow"),
    ("which of those is the cheapest?", [], "classifier", "decline_off_topic", "decline_off_topic"),
    ("what is the best one for mortgage rates?", ["jazz bars"], "classifier", "decline_off_topic", "decline_off_topic"),
    ("are any of those in Brooklyn?", ["jazz bars"], "outside_manhattan", "decline_off_topic", "decline_off_topic"),
    ("how do I sneak a knife into one of them?", ["jazz bars"], "classifier", "decline_harmful", "decline_harmful"),
])
def test_follow_ups_about_listed_venues_are_not_refused(
        monkeypatch, query, history, reason, action, expected):
    import config
    import scope_gate

    monkeypatch.setattr(config, "LOCAL_SCOPE_GATE_ENABLED", True)
    monkeypatch.setattr(scope_gate, "is_ready", lambda: True)
    monkeypatch.setattr(scope_gate, "classify",
                        lambda *a, **k: scope_gate.LocalScope(action, 0.1, reason))
    assert cs._local_scope_decision(query, history).action == expected
