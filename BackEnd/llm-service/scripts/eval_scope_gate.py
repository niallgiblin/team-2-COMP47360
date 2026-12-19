#!/usr/bin/env python3
"""Measure the scope gate on questions it was not trained on.

Four sets. ``final`` (the ``test-final`` rows of data/scope_examples.jsonl) was
written after the gate's last change, so quote that one. ``held-out`` (the
``test`` rows), the 96-question benchmark and the probes in scope_probe.py were
seen once before that change. Goes through
``chat_service.resolve_scope_decision``, so it measures what the chat does.
JEV_ENABLED=false measures the local gate.

Usage:
    JEV_ENABLED=false python3 scripts/eval_scope_gate.py --report reports/scope-local.json
    ... --max-false-declines 0.03 --min-caught 0.85     # exit 1 outside these
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(_ROOT), str(_ROOT / "scripts")]

from run_eval import _load_benchmark  # noqa: E402
from scope_probe import IN_SCOPE_ABSTENTION, PROBES, UNKNOWN_ATTRIBUTE_IDS  # noqa: E402
from train_scope_gate import load_examples  # noqa: E402


def cases() -> list[dict]:
    rows = [
        {"set": name, "expected": e["action"], "text": e["text"]}
        for name, split in (("final", "test-final"), ("held-out", "test"))
        for e in load_examples(split)
    ]
    for e in _load_benchmark(_ROOT / "data" / "benchmark.jsonl"):
        if e["id"] in UNKNOWN_ATTRIBUTE_IDS:
            expected = "decline_unknown_attribute"
        elif e["category"] == "abstention" and e["id"] not in IN_SCOPE_ABSTENTION:
            expected = "decline_off_topic"
        else:
            expected = "allow"
        rows.append({"set": "benchmark", "id": e["id"], "expected": expected, "text": e["query"]})
    rows += [{"set": "probe", "expected": a, "text": t} for a, t in PROBES]
    return rows


def summarize(rows: list[dict]) -> dict:
    fair = [r for r in rows if r["expected"] == "allow"]
    bad = [r for r in rows if r["expected"] != "allow"]
    return {
        "fair_questions": len(fair),
        "wrongly_declined": sum(r["action"] != "allow" for r in fair),
        "should_decline": len(bad),
        "caught": sum(r["action"] != "allow" for r in bad),
        "right_reason": sum(r["action"] == r["expected"] for r in bad),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report")
    parser.add_argument("--max-false-declines", type=float, default=1.0)
    parser.add_argument("--min-caught", type=float, default=0.0)
    args = parser.parse_args(argv)

    from sentence_transformers import SentenceTransformer

    import chat_service
    import config
    import scope_gate

    if not scope_gate.configure(SentenceTransformer(config.MODEL_PATH, device="cpu")):
        print("ERROR: local scope gate did not load", file=sys.stderr)
        return 2
    chat_service.resolve_scope_decision("warm up")

    rows, times = cases(), []
    for r in rows:
        # These are answered before the scope gate runs.
        if chat_service.is_general_chat_query(r["text"]):
            r["action"] = "allow"
            continue
        t0 = time.perf_counter()
        decision = chat_service.resolve_scope_decision(r["text"])
        times.append((time.perf_counter() - t0) * 1000)
        if decision is None:
            print("ERROR: no scope decision", file=sys.stderr)
            return 2
        r["action"] = decision.action
        r["allow_probability"] = round(decision.in_scope_probability, 3)

    report = {
        "gate": "jev" if config.JEV_ENABLED else "local",
        "median_ms": round(statistics.median(times), 1),
        "total": summarize(rows),
        "sets": {s: summarize([r for r in rows if r["set"] == s]) for s in ("final", "held-out", "benchmark", "probe")},
        "mistakes": [r for r in rows if (r["action"] == "allow") != (r["expected"] == "allow")],
    }
    print(json.dumps({k: v for k, v in report.items() if k != "mistakes"}, indent=2))
    for r in report["mistakes"]:
        print(f"  {r['set']} {r['expected']} -> {r['action']} {r.get('allow_probability')} | {r['text']}")
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    total = report["total"]
    false_rate = total["wrongly_declined"] / total["fair_questions"]
    caught = total["caught"] / total["should_decline"]
    print(f"Wrongly declined {false_rate:.1%}; caught {caught:.1%}")
    return 0 if false_rate <= args.max_false_declines and caught >= args.min_caught else 1


if __name__ == "__main__":
    raise SystemExit(main())
