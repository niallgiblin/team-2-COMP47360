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
    assert "Superb view" in ctx and "Rating: 4.2" not in ctx and "written by strangers" in ctx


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


def test_crowd_data_covers_the_venues_and_the_last_answer(monkeypatch):
    names = {"41": "Central Harlem", "42": "Central Harlem North", "79": "East Village",
             **{str(i): f"Filler {i}" for i in range(1, 12)}}
    scores = {"41": 0.65, "42": 0.5, "79": 0.55, **{str(i): 0.01 * i if i > 5 else 0.9 for i in range(1, 12)}}
    monkeypatch.setattr(cs, "fetch_busyness_report", lambda: {"predictions": scores})
    monkeypatch.setattr(cs, "_load_zone_names", lambda: names)
    north_only = cs._resolve_busyness_context(None, None, [{"zone": "Central Harlem North"}], [])
    assert "Central Harlem North: 0.50" in north_only
    assert "Central Harlem: 0.65" not in north_only and "East Village" not in north_only
    both = cs._resolve_busyness_context(
        None, None, [{"zone": "Central Harlem North"}], ["old: East Village", "Central Harlem is busy."])
    assert "Central Harlem: 0.65 (busy)" in both and "East Village" not in both


LAST_ANSWER = (
    "Try Shrine [4] or Bills Place [2].\n\n---\n**Sources:**\n"
    "[2] Bills Place — Night Club, Bar in Central Harlem North — 148 W 133rd St\n"
    "[4] Shrine — Restaurant, Bar in Central Harlem North — 2271 7th Ave"
)
CATALOG = [
    {"id": 1, "name": "Bills Place", "address": "9 Other St"},
    {"id": 2, "name": "Bills Place", "address": "148 W 133rd St"},
    {"id": 3, "name": "Shrine", "address": "2271 7th Ave"},
]


def _by_name(query, limit=5, location_filter=None):
    return [v for v in CATALOG if v["name"] == query]


def test_which_of_those_uses_the_venues_just_listed():
    listed = cs.find_listed_venues("which of those is the cheapest?", ["jazz"], [LAST_ANSWER], _by_name)
    assert [v["id"] for v in listed] == [3, 2]  # right branch, in the order mentioned
    assert cs.find_listed_venues("cocktail bars in SoHo", ["jazz"], [LAST_ANSWER], _by_name) == []
    assert cs.find_listed_venues("which of those is the cheapest?", ["jazz"], ["no list"], _by_name) == []


def test_follow_up_answer_is_built_from_the_listed_venues(monkeypatch):
    prompts = []

    def fake_model(messages, **kwargs):
        prompts.append(messages)
        return {"choices": [{"message": {"content": "Shrine [1] is cheapest."}}]}

    monkeypatch.setattr(cs, "resolve_scope_decision", lambda *a, **k: None)
    monkeypatch.setattr(cs, "resolve_answer_verification", lambda *a: None)
    result = cs.get_ai_response_with_metadata(
        "which of those is the cheapest?", ["jazz"], previous_responses=[LAST_ANSWER],
        search_helper=_by_name, hf_call=fake_model, busyness_context=cs.NO_BUSYNESS_MESSAGE)
    assert len(prompts) == 1  # no rewrite call needed
    assert "Shrine" in prompts[0][0]["content"] and "Shrine [1]" in result.text


@pytest.mark.parametrize("first, calls", [
    (cs.requests.exceptions.ConnectionError("dropped"), 2), (503, 2), (200, 1), (400, 1),
    (cs.requests.exceptions.ReadTimeout("slow"), 1), (cs.requests.exceptions.ConnectTimeout("slow"), 1),
])
def test_chat_request_is_retried_once_for_temporary_failures(monkeypatch, first, calls):
    from types import SimpleNamespace

    made = []

    def post(url, **kwargs):
        made.append(url)
        if len(made) == 1 and isinstance(first, Exception):
            raise first
        return SimpleNamespace(status_code=first if len(made) == 1 else 200)

    monkeypatch.setattr(cs.time, "sleep", lambda seconds: None)
    try:
        cs._post_chat_request(SimpleNamespace(post=post), timeout=1)
    except cs.requests.exceptions.Timeout:
        pass
    assert len(made) == calls


@pytest.mark.parametrize("text, listed", [
    ("**Attaboy [2]** is good.", [2]), ("**Attaboy** [2] is good.", [2]),
    ("es BAR [1, 2]: cozy.", [1, 2]), ("Attaboy [2].", [2]), ("Pier 57 [1] is open", [1]),
    ("Attaboy [9] and nothing else", []), ("see [2](http://x.test)", []),
])
def test_source_list_covers_bold_and_grouped_citations(text, listed):
    cites = [{"name": "One", "snippet": "a"}, {"name": "Two", "snippet": "b"}]
    sources = cs.parse_inline_citations(text, cites).partition("**Sources:**")[2]
    assert [n for n in (1, 2, 9) if f"[{n}] " in sources] == listed


def test_area_corrections_accept_sub_areas_and_grouped_citations():
    cites = [{"name": "One", "zone": "Lincoln Square East"}, {"name": "Two", "zone": "SoHo"}]
    fixed = cs.append_location_corrections("**One [1, 2]** is nice.", cites, "upper west side")
    assert "Two [2] is in SoHo" in fixed and "One [1] is in" not in fixed
