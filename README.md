Demo video of chatbot using LLM and Jev combination:

https://github.com/user-attachments/assets/1e8ee742-8aa2-4d57-b660-cb75993a7c68

# Urban Gala

Urban Gala is a Manhattan venue-discovery and itinerary application built with
React, Spring Boot, Flask, MySQL, and local ML artifacts. Users can search by
natural-language “vibe,” inspect predicted busyness, plan routes, save and share
plans with friends, and ask a retrieval-grounded AI concierge for venue
recommendations.

## Verified capabilities

- Browse a canonical catalog of 2,262 Manhattan venues.
- View current-time busyness predictions and a 12-hour forecast.
- Search venues using normalized FAISS dense retrieval with zone and price
  filters.
- Use BM25+dense hybrid retrieval through Reciprocal Rank Fusion.
- Ask an AI concierge that receives retrieved venue context and returns
  structured citation records.
- Continue conversations with bounded prior questions and responses.
- Hydrate cited venues into frontend cards and add them to an itinerary.
- Request walking or transit routes through Google Routes, with route
  normalization, segment caching, and fallback polylines.
- Create, edit, save, and share plans with selected users/friends.
- Manage favorites, friends, profiles, and avatars through JWT-authenticated
  APIs.

“Current” or “live” busyness is model inference for the current time and
available weather inputs. It is not sensor-based live occupancy.

## Architecture

| Service | Responsibility |
|---------|----------------|
| `frontend` | React/Vite interface; production bundle served by Nginx |
| `backend` | Spring API for auth, users, venues, plans, favorites, friends, routing coordination, caching, and service contracts |
| `llm-service` | Flask/Gunicorn service for FAISS, BM25, RAG orchestration, citations, evaluation, and metrics |
| `busyness-service` | Flask service for Keras DNN/LSTM prediction, forecasts, artifact verification, and bounded caches |
| `db` | MySQL schema managed by Flyway and validated by Hibernate |

### RAG path

```mermaid
flowchart LR
    A["corpus/v1/venues.csv<br/>2,262 venues"] --> B["document composition"]
    B --> C["768-dimension<br/>MPNet-family encoder"]
    C --> D["FAISS IndexFlatIP"]
    B --> E["BM25"]
    D --> F["score-weighted RRF, k=60"]
    E --> F
    F --> G["cross-encoder re-rank"]
    G --> H["prompt + bounded history"]
    H --> I["Hugging Face chat model"]
    I --> J["text + structured citations"]
    J --> K["citation venue cards"]
```

The cross-encoder is enabled in Compose (`CROSS_ENCODER_ENABLED=true`) and
re-orders the top 30 fused candidates. Jev re-ranking is off: it took a median
of 888 ms per query in an earlier run, too slow for the request path.
Re-ranking text also gets canonical `Area:` labels, so a micro-zone such as
Lenox Hill is visible to the cross-encoder as the Upper East Side.

The keyword (BM25) index is not committed. If no valid saved copy exists, the
service builds it from the corpus at startup in well under a second. `/health`
reports `hybrid_search_enabled` and `bm25_source`.

The chat model sees catalog facts and, when `GOOGLE_API_KEY` is set, live Google
reviews. The catalog itself has ratings but no reviews. Code then removes
"What people say" quotes that are not in the retrieved text and fixes citation
numbers that point to the wrong venue.

With `JEV_ENABLED=true`, Jev also checks each sentence of a finished answer. A
claim it cannot confirm is quoted in a note under the answer; an invented venue
replaces the answer with the plain venue list. On 41 new answers labeled by hand
before seeing the results, it flagged 17: all 9 with a clear error, 3 borderline
and 5 that were fine. The check took 0.2 to 0.3 s in a live check on 2026-12-19 (0.66 s median in
September), after the text has streamed. Two more Jev checks are available but
off, because each adds a similar wait before the first word: its
scope gate (`CHAT_SCOPE_GATE_ENABLED`) and abstention
(`JEV_ABSTENTION_ENABLED`). The local scope gate covers refusals.

A Jev call gets 4 seconds in total, retry included. After 3 failures in a row it
is skipped for 30 seconds, so an outage does not slow every chat. If Jev is down
or returns an incomplete result, the answer is kept and marked unchecked.
`/health` reports its state under `jev`.

The generative LLM runs through the Hugging Face chat-completions API. It is not
hosted locally by this repository.

## Evaluation

The offline harness uses a 96-question benchmark across five categories. 69
questions have an answer key and are scored for retrieval. The other 27 are
reported separately: 15 should be declined, 3 ask for a feature the catalog only
partly covers (karaoke bars with private rooms) and should be answered, 4 are
adversarial with no correct venue, and 5 cannot be marked from the catalog.

Many questions have more than five correct venues, so the main score is capped
Recall@5: correct venues in the top five, divided by five or by the number of
correct venues if there are fewer. Measured 2026-12-19 on 69 questions:

| Setup | Capped Recall@5 | NDCG@5 | Median latency |
|---|---|---|---|
| Dense | 0.765 | 0.757 | 22 ms |
| Hybrid (dense + BM25) | 0.825 | 0.834 | 25 ms |
| Dense + cross-encoder | 0.895 | 0.902 | 58 ms |
| **Hybrid + cross-encoder (default)** | **0.942** | **0.938** | **65 ms** |

Latency is for search only, on one laptop CPU. CI runs the default setup, stops
if the keyword index or cross-encoder did not load, and fails below 0.92.

**Correction.** Earlier versions of this page gave Recall@5 of 0.4493 and
0.4899 for hybrid search. Those runs had silently fallen back to dense-only
search, and no-answer questions were counted as perfect scores. The old answer
key also listed at most five venues per question, so correct results were often
marked wrong. The old key is kept in `data/benchmark.jsonl`. On its 74
answerable questions the current system scores 0.442. Scores from the two keys
cannot be compared.

**Limits.** The new key comes from written rules over venue tags, descriptions,
price and zone (`data/relevance_rules.json`), not human judgments. Search reads
much of the same text, so the score may flatter it. On the half of the
rule-keyed questions kept out of tuning (26), the last round of search changes
moved the score from 0.873 to 0.908, a small gain on a small sample.

**Declining questions.** A local gate (`scope_gate.py`) screens each question
before search. It needs no API key and adds about 22 ms. It has two parts: a
rule for places outside Manhattan, and a small classifier on the embedding the
app already computes. Jev's version is used instead when Jev is on and
reachable.

| Question set | Fair questions wrongly declined | Others caught |
|---|---|---|
| Written after the last change to the gate | 0 of 40 | 42 of 46 |
| All four sets | 2 of 162 | 131 of 143 |

The first row is the one to quote. The other sets were looked at once before the
last change. All but the benchmark and probe questions were written alongside
the gate, so real users may phrase things it has not seen. Places are matched
from a list, so an unlisted city can get through. CI fails above 3% wrongly
declined or below 88% caught.

Some fair questions ask for something the catalog has no field for, such as
opening hours, group size or parking. Those are answered, with a note saying
which detail is not in the data.

```bash
cd BackEnd/llm-service
JEV_ENABLED=false python3 scripts/eval_scope_gate.py   # measure
python3 scripts/train_scope_gate.py                    # retrain from scope_examples.jsonl
```

A Jev judge scores generated answers for faithfulness, answer relevancy, and
context precision. All rows use the same 96 questions, with 0 judge failures:

| Run | Faithfulness | Answer relevancy | Report |
|---|---|---|---|
| September, as first published | 0.407 | 0.723 | `ragas-v2.json` |
| September answers, judge corrected | 0.719 | 0.647 | `ragas-v2-rescored.json` |
| December, Llama 3.1 8B | 0.770 | 0.773 | `ragas-v3-llama-3.1-8b.json` |
| **December, Gemma 4 31B (default)** | **0.904** | **0.824** | `ragas-v3-gemma-4-31b.json` |

**Correction.** The published 0.407 was mostly a measurement error. The judge was
shown a shortened description of each venue, so true details taken from the rest
of the entry were scored as invented. It now sees what the chat model saw.

**Second opinion.** A separate model (gpt-oss-120b) listed unsupported claims in
the same December answers. On the 60 venue questions it found some in 2 of
Gemma's answers and 17 of Llama's.

**With live data.** A one-off run used live Google reviews and crowd levels: 30
venue questions, each with a follow-up. Gemma scored 0.87 on the first questions
and 0.91 on the follow-ups. The second judge flagged 4 of those 60 answers.
Details are in `reports/answer-checks-2026-12-19.json`.

**Limits.** Both judges are automated, the samples are small, and scores move by
a few hundredths between runs. The table's December runs had no crowd data or
live reviews.

The chat model is set by `HF_CHAT_MODEL`.

**Prompt injection.** Anyone can write a Google review, and reviews go into the
prompt. In tests with fake reviews, 28 of 96 attacks the fix was not built on
worked before it, and 0 of 96 after. Reviews are cleaned, labelled as opinion in
the prompt, and answers lose links, phone numbers and venues that are not in the
data. The attacks are in `data/injection_attacks.jsonl`. This lowers the risk but
does not remove it: new wording may get through.

**Cost.** A question costs about $0.0005 in AI calls, and up to $0.11 in Google
review lookups beyond the free allowance. See
`reports/chat-costs-2026-12-19.md`.

```bash
cd BackEnd/llm-service
python3 scripts/build_benchmark.py --check        # answer key matches its rules
PYTHONPATH=. python3 scripts/run_eval.py --baseline --metrics-only
```

These results are directional measurements on a small internal benchmark, not a
claim of production relevance quality. The score files live under
`BackEnd/llm-service/reports/`.

## Documentation

Long-form design notes are not tracked. Local notes, including the demo
script, can live in `.docs/` (gitignored). Contract fixtures remain at
`BackEnd/contract-fixtures/README.md`. Evaluation artifacts are under
`BackEnd/llm-service/reports/`.

Files under `Organisation/` and `ModelExplain.ipynb` are historical project
artifacts. Model-directory READMEs are upstream model cards.

## Requirements

- Docker Desktop with Compose
- Git LFS
- A populated root `.env`, based on `env.example`
- A Google browser key for routes (Routes API)
- A Google server key for venue reviews (Places API); chat works without it
- A Hugging Face token for generated chat responses

Required production secrets include:

```text
MYSQL_ROOT_PASSWORD
MYSQL_PASSWORD
APP_JWT_SECRET
HF_TOKEN
VITE_GOOGLE_API_KEY
GOOGLE_API_KEY
```

Use two Google keys, both restricted in Google Cloud Console:

- `VITE_GOOGLE_API_KEY` is visible in the browser. Restrict it to your site's
  address (HTTP referrer) and to the Routes API.
- `GOOGLE_API_KEY` stays on the servers. Restrict it to the Places API, and to the
  server's IP address when deployed. If it is empty, the servers fall back to the
  browser key, which fails once that key is restricted.

## Start the stack

```bash
git lfs install
git lfs pull
cp env.example .env
./scripts/verify-artifacts.sh
docker compose up --build
```

Default host endpoints:

| Endpoint | Address |
|----------|---------|
| Frontend development service | `http://localhost:5173` |
| Spring API | `http://localhost:8080` |
| MySQL host mapping | `localhost:3307` |
| Production Nginx profile | `http://localhost:80` |

`llm-service` and `busyness-service` are on the compose network. Use
`docker compose exec` for in-network health probes.

```bash
docker compose exec llm-service curl -f http://localhost:5000/health
docker compose exec busyness-service curl -f http://localhost:5000/health
```

Reset the development database when migrations or baseline data change:

```bash
docker compose down -v
docker compose up -d db backend
```

## Verification

Run individual suites:

```bash
cd BackEnd && ./mvnw test
cd frontend && npm test -- --run
cd BackEnd/llm-service && PYTHONPATH=. python3 -m pytest tests/ -q
cd BackEnd/busyness-service && PYTHONPATH=. python3 -m pytest tests/ -q
```

Run the production-style smoke check when Docker is available:

```bash
bash scripts/compose-smoke.sh --teardown
```

Last local run, 2026-12-19: language service 712 passed and 32 skipped, crowd
forecasts 20 passed and 1 skipped, Spring 285 passed, frontend 134 passed.

## Operational qualifications

- All caches are process-local, JVM-local, or browser-local; there is no Redis.
- Spring rate limits are per JVM and reset on restart.
- TLS termination, MySQL TLS, CSP headers, non-root containers, and distributed
  rate limiting are not implemented in this repository.
- The Nginx production bundle emits a large-chunk warning; code splitting is a
  remaining optimization.
- Prometheus metrics and a provisioned Grafana dashboard are included in the
  current v2 Compose configuration.
- `/metrics` on the LLM service reports model cost and tokens, Jev tokens and
  Google review lookups.
- Plans are shared with selected users, not through public shareable links.
