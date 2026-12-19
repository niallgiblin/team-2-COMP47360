"""The v2 answer key must match its rules, and scoring must treat it fairly."""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_SCRIPTS = str(Path(__file__).resolve().parent.parent / "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import build_benchmark  # noqa: E402
import run_eval  # noqa: E402


def test_committed_benchmark_matches_rules():
    assert build_benchmark.main(["--check"]) == 0


def test_questions_sharing_a_rule_share_a_split():
    import json

    rules = json.loads(build_benchmark.RULES_PATH.read_text())["rules"]
    splits = {}
    for entry in build_benchmark.build():
        if entry["split"]:
            key = json.dumps(rules[entry["id"]], sort_keys=True)
            assert splits.setdefault(key, entry["split"]) == entry["split"]


def test_phrase_matching_uses_whole_words():
    assert build_benchmark.has_phrase("two bars here", "bar")
    assert not build_benchmark.has_phrase("barbecue", "bar")


def test_capped_recall_can_reach_one_with_many_answers():
    expected = list(range(100))
    assert run_eval.compute_capped_recall_at_k(expected, [0, 1, 2, 3, 4]) == 1.0
    assert run_eval.compute_capped_recall_at_k(expected, [0, 1, 200, 201, 202]) == 0.4
    assert run_eval.compute_capped_recall_at_k([7, 8], [7, 1, 2, 3, 4]) == 0.5


def test_no_answer_questions_do_not_raise_the_average():
    class _Service:
        _cross_encoder = None

        def search(self, *args, **kwargs):
            return []

    base = {"category": "adversarial", "query": "q", "filters": None}
    entries = [
        {**base, "id": "A", "expected_venue_ids": [1]},
        {**base, "id": "B", "expected_venue_ids": []},
    ]
    args = SimpleNamespace(threshold_recall=0.5)
    _, categories = run_eval._run_all_questions(entries, _Service(), args)
    stats = categories["adversarial"]
    assert (stats["total"], stats["scored"], stats["capped_recall_sum"]) == (2, 1, 0.0)


@pytest.mark.parametrize("bm25,encoder", [(None, object()), (object(), None)])
def test_eval_exits_when_an_enabled_component_is_missing(monkeypatch, capsys, bm25, encoder):
    import config

    monkeypatch.setattr(config, "HYBRID_SEARCH_ENABLED", True)
    monkeypatch.setattr(config, "CROSS_ENCODER_ENABLED", True)
    with pytest.raises(SystemExit) as exc:
        run_eval.require_components(SimpleNamespace(_bm25_index=bm25, _cross_encoder=encoder))
    assert exc.value.code == 2
    assert "not loaded" in capsys.readouterr().err
