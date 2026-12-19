"""Local scope gate: decline questions the venue catalog cannot answer.

Runs before retrieval and needs no API key. Two parts, checked in order:

1. A place rule. "Bars in Berlin" and "bars in SoHo" are near-identical to an
   embedding model, so places outside Manhattan are matched by name.
2. A small linear classifier over the query embedding, using the sentence
   transformer the app already loads. It separates venue questions from other
   services, venue details we do not store, and harmful requests.

It declines only when confident. A missed decline still meets the prompt's own
rules, while a wrong decline blocks someone with a fair question.

Trained by scripts/train_scope_gate.py. If anything is missing or fails,
``classify`` returns None and the chat continues.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

logger = logging.getLogger("scope_gate")

ALLOW = "allow"
OFF_TOPIC = "decline_off_topic"

# Places outside the catalog. Not exhaustive: an unlisted city falls through to
# the prompt's "no matching venues" rule.
_OUTSIDE_PLACES = (
    # Rest of New York City and nearby
    "brooklyn|queens|the bronx|bronx|staten island|long island|long island city|"
    "astoria|flushing|forest hills|jackson heights|jamaica|rockaway|rockaways|"
    "sunnyside|ridgewood|bushwick|williamsburg|greenpoint|dumbo|park slope|red hook|"
    "bed-stuy|bedford-stuyvesant|crown heights|prospect heights|cobble hill|"
    "carroll gardens|fort greene|gowanus|sunset park|bay ridge|coney island|"
    "brighton beach|brooklyn heights|boerum hill|clinton hill|flatbush|"
    "new jersey|nj|jersey city|hoboken|newark|atlantic city|princeton|"
    "westchester|yonkers|white plains|new rochelle|the hamptons|hamptons|montauk|"
    "hudson valley|upstate|upstate new york|connecticut|new haven|stamford|"
    # United States
    "boston|philadelphia|philly|washington|washington dc|dc|baltimore|pittsburgh|"
    "buffalo|albany|chicago|detroit|cleveland|columbus|cincinnati|indianapolis|"
    "milwaukee|minneapolis|st louis|kansas city|nashville|memphis|louisville|"
    "atlanta|charlotte|raleigh|charleston|savannah|miami|miami beach|orlando|tampa|"
    "fort lauderdale|key west|new orleans|houston|dallas|austin|san antonio|"
    "denver|boulder|aspen|salt lake city|phoenix|scottsdale|tucson|santa fe|"
    "albuquerque|las vegas|vegas|los angeles|hollywood|santa monica|malibu|"
    "san diego|san francisco|oakland|berkeley|san jose|napa|sacramento|portland|"
    "seattle|honolulu|hawaii|alaska|california|florida|texas|vermont|maine|"
    "massachusetts|pennsylvania|virginia|colorado|nevada|oregon|"
    # Elsewhere
    "toronto|montreal|vancouver|ottawa|mexico city|cancun|tulum|havana|"
    "rio de janeiro|rio|sao paulo|buenos aires|lima|bogota|medellin|santiago|"
    "london|manchester|liverpool|edinburgh|glasgow|belfast|dublin|galway|"
    "paris|lyon|marseille|brussels|amsterdam|rotterdam|berlin|munich|hamburg|"
    "cologne|frankfurt|zurich|geneva|vienna|prague|budapest|warsaw|krakow|"
    "copenhagen|stockholm|oslo|helsinki|reykjavik|madrid|barcelona|seville|"
    "valencia|ibiza|lisbon|porto|rome|milan|florence|venice|naples|sicily|athens|"
    "mykonos|santorini|istanbul|moscow|dubai|abu dhabi|doha|tel aviv|jerusalem|"
    "cairo|marrakech|cape town|johannesburg|nairobi|lagos|accra|"
    "mumbai|delhi|new delhi|bangalore|goa|bangkok|phuket|singapore|kuala lumpur|"
    "bali|jakarta|manila|hanoi|ho chi minh city|hong kong|macau|taipei|shanghai|"
    "beijing|seoul|busan|tokyo|osaka|kyoto|sydney|melbourne|brisbane|perth|"
    "auckland|canada|mexico|england|scotland|ireland|france|germany|spain|italy|"
    "portugal|greece|japan|china|korea|india|thailand|vietnam|australia|brazil"
)
# "in Boston", not "Boston cream pie" or "view of the Brooklyn Bridge".
_OUTSIDE_RE = re.compile(
    rf"\b(?:in|near|around|across|within|outside|visiting)\s+"
    rf"(?:downtown\s+|central\s+|north\s+|south\s+|east\s+|west\s+)?"
    rf"(?P<place>{_OUTSIDE_PLACES})\b"
    rf"(?!\s+(?:bridge|style|themed|museum|square|circle|heights|st|street|ave|avenue)\b)",
    re.IGNORECASE,
)
# "Feels like a pub in London" is a question about Manhattan.
_ON_ISLAND_RE = re.compile(r"\bon\s+(?:long|staten)\s+island\b", re.IGNORECASE)
_COMPARISON_RE = re.compile(
    r"\b(?:like|style|themed|inspired|reminds?|feels?|straight out)\b", re.IGNORECASE
)
_MANHATTAN_RE = re.compile(r"\bmanhattan\b", re.IGNORECASE)

_WEIGHTS_PATH = Path(__file__).resolve().parent / "data" / "scope_gate.json"


@dataclass(frozen=True)
class LocalScope:
    action: str
    allow_probability: float
    reason: str


def names_outside_place(query: str, manhattan_place: str | None = None, venue_names=()) -> bool:
    """True when the question is about somewhere outside Manhattan.

    ``manhattan_place`` is any neighborhood found in the same question. Naming
    one means the outside place is a comparison or a starting point. A place
    that is only part of a catalog venue's name ("Phoenix Bar") does not count.
    """
    if manhattan_place or _MANHATTAN_RE.search(query) or _COMPARISON_RE.search(query):
        return False
    if _ON_ISLAND_RE.search(query):
        return True
    text = query.lower()
    for match in _OUTSIDE_RE.finditer(query):
        place_at = match.start("place"), match.end("place")
        covered = any(
            start <= place_at[0] and place_at[1] < start + len(name)
            for name in venue_names
            if (start := text.find(name)) != -1
        )
        if not covered:
            return True
    return False


class ScopeGate:
    """Place rule plus linear classifier. Build with :meth:`load`."""

    def __init__(self, encoder, weights: dict):
        self._encoder = encoder
        self._classes = list(weights["classes"])
        self._coef = np.asarray(weights["coef"], dtype="float32")
        self._intercept = np.asarray(weights["intercept"], dtype="float32")
        self._threshold = float(weights["allow_threshold"])
        if self._coef.shape[0] != len(self._classes) or ALLOW not in self._classes:
            raise ValueError("scope gate weights do not match their classes")

    @classmethod
    def load(cls, encoder, path: Path | str = _WEIGHTS_PATH) -> "ScopeGate":
        return cls(encoder, json.loads(Path(path).read_text(encoding="utf-8")))

    def probabilities(self, query: str) -> dict[str, float]:
        vector = np.asarray(
            self._encoder.encode([query], normalize_embeddings=True, show_progress_bar=False),
            dtype="float32",
        ).reshape(-1)
        logits = self._coef @ vector + self._intercept
        exp = np.exp(logits - logits.max())
        return dict(zip(self._classes, (exp / exp.sum()).tolist()))

    def classify(self, query: str, manhattan_place: str | None = None, venue_names=()) -> LocalScope:
        if names_outside_place(query, manhattan_place, venue_names):
            return LocalScope(OFF_TOPIC, 0.0, "outside_manhattan")
        probs = self.probabilities(query)
        allow = probs[ALLOW]
        if allow >= self._threshold:
            return LocalScope(ALLOW, allow, "classifier")
        action = max((c for c in self._classes if c != ALLOW), key=probs.get)
        return LocalScope(action, allow, "classifier")


_gate: ScopeGate | None = None


def configure(encoder) -> bool:
    """Load the gate with the app's encoder. Returns whether it is ready."""
    global _gate
    try:
        _gate = ScopeGate.load(encoder)
    except Exception as exc:
        _gate = None
        logger.error("Local scope gate not loaded (%s); questions will not be screened", exc)
    return _gate is not None


def is_ready() -> bool:
    return _gate is not None


def classify(query: str, manhattan_place: str | None = None, venue_names=()) -> LocalScope | None:
    """Classify *query*, or return None (do not block) if unavailable."""
    if _gate is None or not str(query or "").strip():
        return None
    try:
        return _gate.classify(str(query), manhattan_place, venue_names)
    except Exception as exc:
        logger.warning("Local scope gate failed: %s", exc)
        return None
