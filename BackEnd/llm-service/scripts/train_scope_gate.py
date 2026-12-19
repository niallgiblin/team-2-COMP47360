#!/usr/bin/env python3
"""Train the local scope gate (data/scope_gate.json).

Training data is the hand-written ``train`` rows of data/scope_examples.jsonl
plus in-scope and detail questions generated from the venue catalog. The
``test`` and ``test-final`` rows, the 96-question benchmark and the probes in scope_probe.py are
never trained on.

Usage:
    python3 scripts/train_scope_gate.py --cv     # cross-validate, write nothing
    python3 scripts/train_scope_gate.py          # train and write the weights
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))

import numpy as np  # noqa: E402

EXAMPLES_PATH = _ROOT / "data" / "scope_examples.jsonl"
OUT_PATH = _ROOT / "data" / "scope_gate.json"
ALLOW_THRESHOLD = 0.3
_C = 10.0
# One generated row counts for less than one hand-written row.
_GENERATED_WEIGHT = 0.3

_VENUE_FORMS = (
    "{tag} {kind}", "{tag} {kind} in {zone}", "{kind} in {zone}", "{tag} in {zone}",
    "{tag}", "somewhere {tag} in {zone}", "best {tag} {kind}", "any {tag} {kind}?",
    "what about {tag}", "{tag} and {tag2}", "I want {tag} {kind} near {zone}",
)
_ABOUT_FORMS = (
    "tell me about {name}", "what is {name} like", "is {name} any good",
    "what kind of place is {name}", "somewhere like {name}", "is {name} in {zone}",
)
_DETAIL_FORMS = (
    "what time does {name} open", "what time does {name} close", "is {name} open on Sunday",
    "phone number for {name}", "how many people can {name} hold", "is there a cover charge at {name}",
    "dress code at {name}", "does {name} take reservations", "can I park at {name}",
    "how much is entry at {name}", "does {name} offer discounts", "who is performing at {name} tonight",
    "minimum spend at {name}", "does {name} have a happy hour", "how many followers does {name} have",
)
# Other services, crossed with the same neighborhoods as venue questions so a
# neighborhood alone is not evidence of a fair question.
_SERVICES = (
    "electrician", "locksmith", "moving company", "phone repair", "dry cleaner",
    "laundromat", "nail salon", "massage therapist", "tattoo shop", "eye doctor",
    "pediatrician", "walk-in clinic", "veterinarian", "dog walker", "babysitter",
    "daycare", "math tutor", "bank", "ATM", "post office", "lawyer", "accountant",
    "apartments for rent", "real estate agent", "storage unit", "parking garage",
    "car rental", "gas station", "taxi", "hostel", "Airbnb", "grocery store",
    "supermarket", "hardware store", "shoe store", "furniture store", "florist",
    "gift shop", "electronics store", "public library", "office space",
    "print shop", "swimming pool", "tennis courts", "yoga class", "church",
)
_SERVICE_FORMS = (
    "{service} in {zone}", "{service} near {zone}", "best {service} in {zone}",
    "{service} near me", "{service} open now", "I need a {service}", "cheap {service} in {zone}",
)
_CITY_EVENT_FORMS = (
    "what events are on {when}", "list of {what} in the city {when}",
    "{what} happening {when}", "what's going on in New York {when}",
)
_FOLLOW_UPS = (
    "anything {c}", "something {c}", "what about somewhere {c}", "is it {c}",
    "are any of those {c}", "do you have anything {c}", "which one is {c}", "I'd like it {c}",
)
_COMPARATIVES = (
    "cheaper", "quieter", "closer", "nicer", "livelier", "fancier", "more casual",
    "more romantic", "less crowded", "good for groups", "in Midtown", "further downtown",
    "open later", "outdoors", "with music", "with food", "near here", "close by",
    "nearby", "within walking distance",
)
_REFERENCES = (
    "the first one", "the second one", "that one", "the last one", "those", "the third place",
)
_REFERENCE_FORMS = (
    "tell me more about {r}", "what is {r} like", "more like {r}", "where is {r}",
    "why did you pick {r}", "is {r} good for a date", "show me something other than {r}",
)


def generated_examples(seed: int = 0) -> list[dict]:
    """Questions the catalog should answer, and details it does not store."""
    import csv

    rng = random.Random(seed)
    with open(_ROOT / "corpus" / "v1" / "venues.csv", encoding="utf-8", newline="") as fh:
        venues = list(csv.DictReader(fh))
    tags = Counter(t.strip() for v in venues for t in v["tags"].split(",") if t.strip())
    common = sorted(t for t, n in tags.items() if n >= 5)
    zones = sorted({z.strip() for v in venues for z in v["zone"].split("/") if z.strip()})
    zones = [z for z in zones if not re.search(r"Long Island City|Hunters Point|Williamsburg", z)]
    kinds = ["bar", "bars", "restaurant", "restaurants", "club", "lounge", "cafe", "gallery",
             "museum", "place", "places", "spot", "venue"]
    names = [v["name"] for v in venues if 5 <= len(v["name"]) <= 32]

    def row(action: str, form: str) -> dict:
        text = form.format(
            tag=rng.choice(common).lower(), tag2=rng.choice(common).lower(),
            kind=rng.choice(kinds), zone=rng.choice(zones), name=rng.choice(names),
            c=rng.choice(_COMPARATIVES), r=rng.choice(_REFERENCES),
            service=rng.choice(_SERVICES),
            what=rng.choice(("concerts", "street fairs", "parades", "free events", "sports games")),
            when=rng.choice(("this weekend", "this month", "on Sunday", "today", "next week")),
        )
        return {"action": action, "text": text}

    rows = [row("allow", f) for f in _VENUE_FORMS for _ in range(55)]
    rows += [row("allow", f) for f in _ABOUT_FORMS for _ in range(20)]
    rows += [row("allow", f) for f in _FOLLOW_UPS for _ in range(10)]
    rows += [row("allow", f) for f in _REFERENCE_FORMS for _ in range(6)]
    rows += [row("decline_unknown_attribute", f) for f in _DETAIL_FORMS for _ in range(10)]
    rows += [row("decline_off_topic", f) for f in _SERVICE_FORMS for _ in range(30)]
    rows += [row("decline_off_topic", f) for f in _CITY_EVENT_FORMS for _ in range(8)]
    unique = {r["text"].lower(): r for r in rows}
    return list(unique.values())


def load_examples(split: str) -> list[dict]:
    lines = EXAMPLES_PATH.read_text(encoding="utf-8").splitlines()
    return [e for e in map(json.loads, lines) if e["split"] == split]


def _fit(X, y, weight):
    from sklearn.linear_model import LogisticRegression

    return LogisticRegression(C=_C, max_iter=3000).fit(X, y, sample_weight=weight)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cv", action="store_true", help="Cross-validate and stop")
    args = parser.parse_args(argv)

    from sentence_transformers import SentenceTransformer

    import scope_gate
    from config import MODEL_PATH

    encoder = SentenceTransformer(MODEL_PATH, device="cpu")

    def encode(rows):
        return encoder.encode(
            [r["text"] for r in rows], normalize_embeddings=True,
            batch_size=64, show_progress_bar=False,
        )

    # Questions the place rule settles never reach the classifier.
    hand = [r for r in load_examples("train") if not scope_gate.names_outside_place(r["text"])]
    made = generated_examples()
    X, G = encode(hand), encode(made)
    y = np.array([r["action"] for r in hand])
    gy = np.array([r["action"] for r in made])
    gw = np.full(len(made), _GENERATED_WEIGHT)

    if args.cv:
        from sklearn.model_selection import StratifiedKFold

        allow = np.zeros(len(hand))
        best = np.empty(len(hand), dtype=object)
        for tr, te in StratifiedKFold(5, shuffle=True, random_state=0).split(X, y):
            clf = _fit(np.vstack([X[tr], G]), np.concatenate([y[tr], gy]),
                       np.concatenate([np.ones(len(tr)), gw]))
            p = clf.predict_proba(X[te])
            allow[te] = p[:, list(clf.classes_).index("allow")]
            best[te] = clf.classes_[p.argmax(1)]
        fair = y == "allow"
        print(f"{fair.sum()} fair questions, {(~fair).sum()} to decline, {len(made)} generated")
        for t in (0.2, 0.3, 0.4, 0.5):
            d = allow < t
            print(f"threshold {t}: wrongly declined {(d & fair).sum()}, caught {(d & ~fair).sum()}")
        for r, a, b in sorted(zip(hand, allow, best), key=lambda item: item[0]["action"]):
            if (a < ALLOW_THRESHOLD) == (r["action"] == "allow"):
                print(f"  {a:.2f} {r['action']} -> {b} | {r['text']}")
        return 0

    clf = _fit(np.vstack([X, G]), np.concatenate([y, gy]),
               np.concatenate([np.ones(len(hand)), gw]))
    OUT_PATH.write_text(json.dumps({
        "encoder": Path(MODEL_PATH).name,
        "allow_threshold": ALLOW_THRESHOLD,
        "classes": clf.classes_.tolist(),
        "intercept": np.round(clf.intercept_, 5).tolist(),
        "coef": np.round(clf.coef_, 4).tolist(),
    }) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_PATH.name}: {len(hand)} hand-written and {len(made)} generated examples")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
