"""Env-backed runtime settings for the LLM Flask service."""

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

_LLM_SERVICE_DIR = Path(__file__).parent.resolve()

_RAW_CORPUS_VERSION = os.getenv("CORPUS_VERSION", "v1")
if ".." in Path(_RAW_CORPUS_VERSION).parts or Path(_RAW_CORPUS_VERSION).is_absolute():
    logger.error("Invalid CORPUS_VERSION=%r; using v1", _RAW_CORPUS_VERSION)
    _CORPUS_VERSION = "v1"
else:
    _CORPUS_VERSION = _RAW_CORPUS_VERSION

_CORPUS_ROOT = _LLM_SERVICE_DIR / "corpus" / _CORPUS_VERSION
CORPUS_VERSION = _CORPUS_VERSION


def _env_int(name, default):
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Invalid %s=%r; using default %s", name, raw, default)
        return default


MODEL_PATH = os.getenv("MODEL_PATH", str(_LLM_SERVICE_DIR / "models" / "sentence-transformers"))
EMBEDDING_MODEL_NAME = os.getenv("EMBEDDING_MODEL_NAME", "all-mpnet-base-v2")
DATA_PATH = os.getenv("DATA_PATH", str(_CORPUS_ROOT / "venues.csv"))
MANIFEST_PATH = os.getenv("MANIFEST_PATH", str(_CORPUS_ROOT / "manifest.json"))
EMBEDDINGS_PATH = os.getenv(
    "EMBEDDINGS_PATH",
    str(_LLM_SERVICE_DIR / "data" / "location_embeddings.npy"),
)
INDEX_PATH = os.getenv("INDEX_PATH", str(_CORPUS_ROOT / "index"))


def parse_allowed_origins():
    configured = os.getenv(
        "FLASK_CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://localhost:3000",
    )
    return [origin.strip() for origin in configured.split(",") if origin.strip()]


# Chosen over Llama-3.1-8B-Instruct on 2026-12-19: on the same 96 questions it
# invented far fewer details at a similar speed. See reports/ragas-v3-*.json.
DEFAULT_HF_CHAT_MODEL = "google/gemma-4-31B-it"
HF_CHAT_MODEL = os.getenv("HF_CHAT_MODEL", DEFAULT_HF_CHAT_MODEL)
CHAT_API_URL = "https://router.huggingface.co/v1/chat/completions"

SEARCH_CACHE_TTL_SECONDS = _env_int("SEARCH_CACHE_TTL_SECONDS", 300)
SEARCH_CACHE_MAX_ENTRIES = _env_int("SEARCH_CACHE_MAX_ENTRIES", 512)
SEARCH_OVERFETCH_MULTIPLIER = _env_int("SEARCH_OVERFETCH_MULTIPLIER", 3)

BUSYNESS_SERVICE_URL = os.getenv("BUSYNESS_SERVICE_URL", "http://busyness-service:5000")
# The busyness service runs every DNN + LSTM on the cold path (~6 s). A 5 s
# timeout silently discarded that first answer, so chat reported busyness as
# unavailable until the service's own cache was warm. 15 s covers the cold
# compute; connect is capped separately in `fetch_busyness_report`.
BUSYNESS_FETCH_TIMEOUT_SECONDS = _env_int("BUSYNESS_FETCH_TIMEOUT_SECONDS", 15)

# --- Hybrid search (BM25 + Dense) ---
HYBRID_SEARCH_ENABLED = os.getenv(
    "HYBRID_SEARCH_ENABLED", "true"
).lower() in {"1", "true", "yes"}
RRF_K = _env_int("RRF_K", 60)
BM25_INDEX_PATH = os.getenv("BM25_INDEX_PATH", str(_CORPUS_ROOT / "index" / "bm25"))

# --- Cross-encoder re-ranking ---
CROSS_ENCODER_ENABLED = os.getenv(
    "CROSS_ENCODER_ENABLED", "true"
).lower() in {"1", "true", "yes"}
CROSS_ENCODER_MODEL_NAME = os.getenv(
    "CROSS_ENCODER_MODEL_NAME", "cross-encoder/ms-marco-MiniLM-L6-v2"
)
CROSS_ENCODER_OVERFETCH_MULTIPLIER = _env_int("CROSS_ENCODER_OVERFETCH_MULTIPLIER", 6)

# --- Query expansion ---
QUERY_EXPANSION_ENABLED = os.getenv(
    "QUERY_EXPANSION_ENABLED", "true"
).lower() in {"1", "true", "yes"}

# --- TypeSafe System One / Jev ---
# Jev makes fast, typed, calibrated decisions. Used to replace brittle regex
# routing/verification in the chat path. Disabled by default; the existing
# regex/LLM behaviour is the fallback whenever Jev is off or unavailable.
JEV_ENABLED = os.getenv("JEV_ENABLED", "false").lower() in {"1", "true", "yes"}
# Jev runtime query analysis (general-chat gate, location, categories,
# answerability, rerank). The faithfulness guardrail is controlled separately
# by JEV_GUARDRAIL_ENABLED and does not depend on this flag. Set false to keep
# the regex gate/location extraction while still running the guardrail
# ("option 1").
JEV_QUERY_ANALYSIS_ENABLED = os.getenv(
    "JEV_QUERY_ANALYSIS_ENABLED", "true"
).lower() in {"1", "true", "yes"}
# HF ``rewrite_query`` call. The jev branch found it hurts retrieval
# (Recall@5 0.495 -> 0.414) and costs ~1 s, so it is skipped whenever a Jev
# analysis is present. This flag decouples the rewrite from Jev so the regex
# path can skip it too. Default true preserves the legacy no-analysis
# behaviour; set false for the option-1 prototype.
HF_QUERY_REWRITE_ENABLED = os.getenv(
    "HF_QUERY_REWRITE_ENABLED", "true"
).lower() in {"1", "true", "yes"}
TYPESAFE_API_KEY = os.getenv("TYPESAFE_API_KEY", "")
TYPESAFE_API_URL = os.getenv(
    "TYPESAFE_API_URL", "https://api.typesafe.ai/v1/systemone"
)
JEV_MODEL = os.getenv("JEV_MODEL", "jev-latest")
# Measured in September: median 0.66 s, 95th percentile 0.9 s. The answer is already on screen
# while the guardrail runs, so give up early rather than hold it.
JEV_TIMEOUT_SECONDS = _env_int("JEV_TIMEOUT_SECONDS", 3)
JEV_MAX_RETRIES = _env_int("JEV_MAX_RETRIES", 1)
# Ceiling for one decision, retries and waits included.
JEV_BUDGET_SECONDS = float(os.getenv("JEV_BUDGET_SECONDS", "4"))
# After this many failures in a row, skip Jev for the cooldown period.
JEV_BREAKER_FAILURES = _env_int("JEV_BREAKER_FAILURES", 3)
JEV_BREAKER_COOLDOWN_SECONDS = float(os.getenv("JEV_BREAKER_COOLDOWN_SECONDS", "30"))
# Runtime faithfulness guardrail: verify generated venue claims against the
# retrieved context before returning, replacing ungrounded answers with the
# citation-backed fallback. Only active when JEV_ENABLED is also true.
JEV_GUARDRAIL_ENABLED = os.getenv(
    "JEV_GUARDRAIL_ENABLED", "true"
).lower() in {"1", "true", "yes"}
# Calibrated abstention: decide whether the retrieved candidates can plausibly
# answer the query before generating. Only active when JEV_ENABLED is also true.
# Off by default: it adds a network call before the first word and measured no better
# than a similarity cutoff. The scope gate handles refusals instead.
JEV_ABSTENTION_ENABLED = os.getenv(
    "JEV_ABSTENTION_ENABLED", "false"
).lower() in {"1", "true", "yes"}
# Abstain when P(answerable) < threshold or P(out_of_scope) >= threshold.
JEV_ABSTENTION_THRESHOLD = float(os.getenv("JEV_ABSTENTION_THRESHOLD", "0.5"))

# --- Out-of-scope / abuse cap (pre-retrieval Jev gate) ---
# Classifies the message as in-catalog, off-topic, or harmful and returns a
# scoped refusal before retrieval/generation. Off by default: the local gate
# below does this in ~22 ms with no network call. Jev's is somewhat more accurate.
CHAT_SCOPE_GATE_ENABLED = os.getenv(
    "CHAT_SCOPE_GATE_ENABLED", "false"
).lower() in {"1", "true", "yes"}
# Local scope gate (scope_gate.py). Needs no API key. Used whenever the Jev gate
# gives no decision: switched off, no key, or an outage.
LOCAL_SCOPE_GATE_ENABLED = os.getenv(
    "LOCAL_SCOPE_GATE_ENABLED", "true"
).lower() in {"1", "true", "yes"}
# Decline as off-topic only when the gate is confident the message is not a
# Manhattan-venue request (conservative: avoid over-declining legitimate asks).
CHAT_SCOPE_OFFTOPIC_THRESHOLD = float(os.getenv("CHAT_SCOPE_OFFTOPIC_THRESHOLD", "0.4"))
# Decline as harmful at/above this probability.
CHAT_SCOPE_HARMFUL_THRESHOLD = float(os.getenv("CHAT_SCOPE_HARMFUL_THRESHOLD", "0.5"))

# Guardrail tiers. A fabricated venue replaces the answer with the grounded
# venue list. Otherwise each sentence is checked, and any at or above the
# sentence threshold is quoted in a note under the answer. The replace threshold
# covers an answer judged badly unsupported when no single sentence stands out.
JEV_GUARDRAIL_REPLACE_THRESHOLD = float(
    os.getenv("JEV_GUARDRAIL_REPLACE_THRESHOLD", "0.8")
)
JEV_GUARDRAIL_SENTENCE_THRESHOLD = float(
    os.getenv("JEV_GUARDRAIL_SENTENCE_THRESHOLD", "0.7")
)

# Search-query composition. When the route supplies a Jev QueryAnalysis, the
# HF rewrite_query call is skipped (it measured worse than plain expansion and
# cost ~1 s). Set this to true to instead append the analysis's typed
# location/price/category terms — measured roughly neutral, so off by default.
JEV_SEARCH_COMPOSE_ENABLED = os.getenv(
    "JEV_SEARCH_COMPOSE_ENABLED", "false"
).lower() in {"1", "true", "yes"}

# --- Jev re-ranking (cross-encoder replacement) ---
# Scores (query, candidate) relevance with calibrated probabilities in a single
# parallel call, avoiding the per-pair CPU forward passes that made the
# cross-encoder too slow for interactive use. Disabled by default.
JEV_RERANK_ENABLED = os.getenv(
    "JEV_RERANK_ENABLED", "false"
).lower() in {"1", "true", "yes"}
JEV_RERANK_OVERFETCH_MULTIPLIER = _env_int("JEV_RERANK_OVERFETCH_MULTIPLIER", 5)
JEV_RERANK_MAX_CANDIDATES = _env_int("JEV_RERANK_MAX_CANDIDATES", 50)
# Below this confidence, a Jev classification is treated as "no signal" and
# the caller falls back to the regex path. See docs.typesafe.ai/confidence.
JEV_CONFIDENCE_THRESHOLD = float(os.getenv("JEV_CONFIDENCE_THRESHOLD", "0.5"))
