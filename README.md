# Rulebook

Find the academic rule that applies to a student's program, admission batch and date, with the supporting passage and original PDF page.

Institutional regulations change through circulars and partial amendments. A passage can be relevant and still apply to a different batch or an earlier date. Rulebook makes that distinction explicit.

## What works

- A web interface and FastAPI API for questions with program, admission year and an as-of date.
- LangChain retrieval pipelines with PostgreSQL keyword search, pgvector cosine search and weighted reciprocal rank fusion.
- Date/cohort filtering before ranking, followed by reviewed amendment resolution.
- Clause-level amendments: changing attendance for one batch does not replace unrelated rules or other batches' requirements.
- Explicit `answered`, `needs_review`, `conflict`, and `insufficient_evidence` outcomes.
- Verbatim source passages, physical PDF page numbers, preserved PDFs, SHA-256 identity, extraction provenance and recorded rule history.
- Atomic, repeatable ingestion from validated manifests. Quotes must occur on their cited pages. Changed PDF bytes fail a pinned-hash check.
- Checksummed SQL migrations, database exclusion constraints, readiness checks, anonymous feedback and CI.
- A reproducible evaluation against the same retrieval method with applicability checks disabled.

Policy answers are source excerpts. The optional conversational agent uses a generative model to select tools and resolve follow-ups. LangChain orchestrates retrieval through `BaseRetriever`, `Document`, `RunnableLambda` and `RunnableParallel`. Its `HuggingFaceEmbeddings` adapter runs the pinned `sentence-transformers/all-MiniLM-L6-v2` model locally, producing normalized 384-dimensional vectors stored in pgvector. Hybrid search is the default; keyword-only and semantic-only modes are selectable. Standalone rule lookup, change recommendations, and placement matching run without a generation service. The model weights download once; inference then works offline.

## Student agent and placement matching

The web app offers four modes. **A supporting rule** runs the original search.
**Ask the agent a follow-up** sends the current profile, question, and previous search topic
to a configurable model. The model returns a validated tool call for lookup, clause history,
a personal change feed, or placement matching. The backend supplies the quotes, page links and applicability status.
Conversation context lives in the browser tab and resets when the collection changes.
Direct API clients pass the returned context and previous search question on the next turn.

**Changes for my batch** ranks reviewed replacements by preferred topic and effective date.
Each item includes the previous wording, current wording and source pages. The feed handles
explicit amendments and adjacent, reviewed versions with identical scope.
**Placements for my skills** filters openings by catalog, program and date, retrieves up
to 100 semantic and 100 skill candidates, then ranks their union by cosine similarity
(65%) and listed skill coverage (35%). These weights are initial design choices. The
UI shows the matched skills, employer link when supplied, and known closing date.
The included placement catalog is synthetic.

### Model and demo setup

For the agent, start a local Ollama service and run `ollama pull llama3.2`. The native
app defaults to `http://127.0.0.1:11434/v1`. The full Docker demo starts its own model service and downloads the model on first use with
`docker compose --profile agent up --build`. Open `http://127.0.0.1:8000` once the app is ready and
the model download completes. For a compatible hosted endpoint, set
`LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY` in the server environment (use `COMPOSE_LLM_BASE_URL` for the Compose endpoint). The provider
must support the Chat Completions JSON Schema response format. A model or validation
failure returns an explicit error. Direct lookup remains available.

Launch using the instructions below. Select the synthetic academic collection, B.Tech.,
batch 2022, and 1 October 2024. In agent mode ask “What is the attendance requirement?”
then “And for the 2020 batch?” Inspect the updated profile and both source pages.
In changes mode try topic `attendance`. In placements mode try “semantic retrieval and
ranking” with skills `Python, SQL`. The local launcher and Docker image load both demos.

### Keeping indexes current

Run the commands from the repo root with the database and pinned embedding model available.

```sh
rulebook watch --interval 3600
rulebook review-queue
rulebook publish path/to/reviewed-new-snapshot.json
rulebook refresh-jobs examples/placements.json
rulebook sync-board YOUR_GREENHOUSE_BOARD_TOKEN --interval 3600
```

The two polling commands run as separate foreground workers. Omit the interval for a
single pass. The institute monitor retains each new PDF hash for review, including changed
bytes at the same URL. Follow the existing review guide to create a complete manifest
with a fresh corpus and source/rule IDs. Publication commits its pages, clauses, and
embedding index together and reuses vectors with the same model and content hash.
Previous snapshots remain selectable.

Each placement refresh replaces one catalog transactionally, embeds changed job text in
batches, updates metadata, and drops withdrawn jobs. The Greenhouse adapter checks the
returned total before publishing and serializes refreshes per board. It extracts skills
from a small explicit vocabulary. Public board profiles use first observation as the
opening boundary and omit unknown deadlines. “ALL” means the importer has no structured
program restriction. Students should check the employer's qualifications. Catalogs reflect
the last successful refresh.

### Evaluating model and ranking changes

```sh
rulebook evaluate-agent --cases evaluation/agent.json --output agent-run.json
rulebook evaluate-matches --cases evaluation/placements.json
```

The first command replays eight authored turns using the configured model and real lookup
tools. It records tool choice, effective profile, clause IDs, physical pages, returned
history, feed order, citation containment, unsafe answers and provider failures. The second
checks first-choice placement, reciprocal rank and the expired-catalog case. Both commands
exit unsuccessfully on a failed expectation. To examine scale separately, run
`PYTHONPATH=src python scripts/benchmark_placements.py --jobs 10000 --queries 30` on a
development database. It generates perturbed vectors from the three demo roles in a temporary
catalog, compares the two-stage ranker with exhaustive ranking, and reports recall@10 and
median/p95 lookup latency. The benchmark includes query embedding time. The manual **Evaluate the live student agent**
workflow provisions PostgreSQL and Ollama and retains its JSON results. Keep independently
labeled student questions separate from these development fixtures. Real adoption, provider
quality and large-index performance require measurement in the deployment.

## Run locally

Python 3.12+ and PostgreSQL 15+ binaries (`initdb`, `pg_ctl`, `createdb`) must be on your path, with the pgvector extension installed for that PostgreSQL version. See [semantic setup](docs/semantic-retrieval.md). The launcher installs pinned Python dependencies into `.venv`, creates a database under `data/postgres`, migrates it, downloads the pinned model if needed, indexes the demo and starts the server:

```sh
python3.12 scripts/dev.py --real
```

Open [Rulebook locally](http://127.0.0.1:8000). Omit `--real` to skip downloading the official PDF. If ports are occupied:

```sh
python3.12 scripts/dev.py --database-port 55433 --port 8001 --real
```

`Ctrl+C` stops the web server. The database persists between runs. Stop it with:

```sh
pg_ctl -D data/postgres stop
```

The development cluster uses trust authentication and binds to loopback. To use an existing database, explicitly export `DATABASE_URL`; the launcher will not initialize a cluster in that case. Reuse the same `--database-port` on later runs of a cluster created on a different port.

### Docker alternative

```sh
docker compose up --build
docker compose exec app rulebook ingest examples/nit-rourkela.json
```

Compose uses the official pgvector/Postgres image and starts the application with the indexed synthetic collection. Model weights persist in a separate volume. The second command imports the real PDF. Docker configuration is provided; local verification used native PostgreSQL because Docker is not installed on the development machine.

### Manual setup

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m pip install --no-deps -e .
export DATABASE_URL=postgresql://rulebook:rulebook@127.0.0.1:55432/rulebook
.venv/bin/rulebook migrate
.venv/bin/rulebook download-model
.venv/bin/rulebook demo
.venv/bin/rulebook ingest examples/nit-rourkela.json
.venv/bin/rulebook serve
```

`DATABASE_URL` has no application default. Copy `.env.example` to `.env` for manual commands, or export the variable. The launcher uses an exported `DATABASE_URL` if supplied; otherwise it manages its own cluster.

## Two separate collections

**Academic rules demonstration:** four synthetic documents and thirteen synthetic clauses. It demonstrates scoped amendments, exclusive date boundaries, amendment chains, conflicting notices and uncertain effective dates. None of its thresholds are real institute policies.

**NIT Rourkela undergraduate regulations snapshot:** one official, hash-pinned, 25-page [summarized regulation PDF](https://www.nitrkl.ac.in/docs/AcademicRegulation/01012020104504174.pdf), downloaded on 15 October 2026. The cover identifies revision 2017-18 and says it is a summarized version for information. Academic-session labels do not establish exact calendar effective dates. Later circulars have not been audited. All pages are searchable as evidence; the attendance passage is an explicitly unreviewed applicability candidate.

The real collection does not issue a definitive current attendance answer. Source coverage, dates and scope need review before that claim is justified. Collections are selected explicitly and never mixed in retrieval.

## A three-minute demonstration

1. Select **Academic rules demonstration** and click **Attendance after an amendment**. B.Tech., batch 2022, in October 2024 returns the synthetic 80% clause and explains why the older 75% clause was excluded.
2. Click **The same question in 2021**. It returns the earlier clause for a student already admitted in 2021.
3. Click **An older admission batch**. The original clause still applies to batch 2020 in October 2024.
4. Ask about medical leave or late semester registration. Those clauses survive the attendance amendment.
5. Ask **What is the late fee?** for B.Tech. in October 2024. The tool exposes the conflict rather than treating a newer notice as a reviewed replacement.
6. Switch to the real collection and ask about attendance. Inspect the review warning and preserved PDF page.

## Verification and measured results

```sh
export TEST_DATABASE_URL="$DATABASE_URL"
RUN_MODEL_TESTS=1 HF_HUB_OFFLINE=1 .venv/bin/python -m pytest -q
.venv/bin/ruff check src tests scripts
.venv/bin/ruff format --check src tests scripts
PYTHONPATH=src .venv/bin/python -m regqa.cli evaluate --retrieval hybrid
```

Integration tests create and remove a uniquely named schema; they do not clear application tables. Without `TEST_DATABASE_URL`, database integration tests are explicitly skipped. CI supplies PostgreSQL with pgvector. Controlled-vector tests validate SQL filtering, index resumption and LangChain callbacks. `RUN_MODEL_TESTS=1` additionally runs actual MiniLM inference end to end after the weights are cached; the verified local run includes that test.

The [evaluation report](evaluation/results.json) records the actual run, every case, selected rules and local lookup latency. The [scenario definitions](evaluation/cases.json) contain expected outcomes.

| Measure | Scoped lookup | Unfiltered baseline |
|---|---:|---:|
| Correct outcome and rule, 50 synthetic scenarios | 50/50 | 30/50 |
| Answers outside recorded validity interval | 0 | 5 |
| Answers outside program or cohort scope | 0 | 0 |
| Appropriate abstentions, 16 required | 16/16 | 6/16 |

The table uses hybrid ranking in both modes, with date, cohort, review and amendment checks disabled in the unfiltered baseline. Separate [keyword](evaluation/cases-lexical-results.json), [semantic](evaluation/cases-semantic-results.json), and [hybrid](evaluation/results.json) reports record their exact model configuration and any fallback. The [paraphrase development set](evaluation/paraphrases.json) also retains retrieval failures; it is not held-out data. See the [retrieval evaluation notes](docs/semantic-retrieval.md). It is not a comparison against semantic RAG or commercial products. Citation checks measure quote containment on the page, not independently verified semantic correctness.

These are authored implementation scenarios over thirteen synthetic clauses, including repeated questions with different context. They are not fifty independent student questions or a held-out real-world evaluation. Reported latency measures local lookup only, excluding HTTP, ingestion and remote document fetching.

## Import a reviewed collection

Start with `examples/nit-rourkela.json` and the [review guide](docs/reviewing-documents.md). The [manifest JSON schema](docs/manifest.schema.json) documents all accepted fields.

```sh
PYTHONPATH=src .venv/bin/python -m regqa.cli ingest path/to/manifest.json
```

Real PDFs require a SHA-256 hash. Downloads are bounded to 25 MB and extraction to 500 pages. The source URL is provenance; content identity comes from the hash. Optional local `path` values resolve relative to the manifest. For scans, install Tesseract and the `ocr` extras, then pass `--ocr`. OCR provenance and confidence are retained; metadata still needs review.

Date and admission-year intervals use inclusive starts and exclusive ends. Publication dates and first observations never automatically become effective dates. Reviewed amendment links must target the same clause and a compatible, narrower scope.

Document imports are transactional and idempotent. The CLI then indexes embeddings in resumable batches; an interrupted embedding run preserves committed document data. Run `rulebook embed` to resume; `--skip-embeddings` permits offline keyword-only ingestion. An incomplete hybrid index explicitly reports a keyword fallback, while semantic-only mode returns a setup error. Changed reviewed snapshots need a new corpus ID and globally unique source/rule IDs; underlying PDF bytes still deduplicate. No web endpoint accepts ingestion or edits reviewed metadata.

## API and operation

Interactive API documentation is at `/docs`.

```sh
curl -s http://127.0.0.1:8000/api/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What is the attendance requirement?","corpus":"demo","program":"BTECH","admission_year":2022,"as_of":"2024-10-01"}'
```

Other endpoints: `/api/corpora`, `/api/history?corpus=demo&rule_key=attendance.threshold`, `/api/feedback`, `/api/retrieval-status?corpus=demo`, `/source/{id}?page=1`, `/api/sources/{id}/pdf`, `/healthz`, `/readyz`.

Liveness has no database dependency; readiness verifies access and the latest migration. Query events retain corpus, outcome and duration, not question text. Feedback stores a category linked to a real result ID. Application logs omit request bodies and query strings. `rulebook status` shows aggregate counts.

## Structure

```text
src/regqa/       active application, migrations, extraction and web assets
tests/           unit, PDF ingestion, API and PostgreSQL applicability tests
examples/        synthetic demo and pinned real-document manifest
evaluation/      explicit expected scenarios and measured results
docs/            design, review workflow, pilot and interview guide
scripts/dev.py   local setup and launch
archive/         preserved original five phase checkpoints; inactive
```

The original checkpoints and README are preserved in `archive/`. The active application is `src/regqa`; the archive is excluded from the active test/build paths.

## Work before a real student pilot

Audit the institute's amendments, verify applicability metadata with primary evidence, build a held-out real question set and follow the [student pilot protocol](docs/student-pilot.md). No student adoption or real-world accuracy is claimed. Automated archive reconstruction and multi-institute coverage remain future work. Semantic thresholds and ambiguity margins are development heuristics requiring independent validation.

See the [architecture notes](docs/architecture.md) for tradeoffs and the [interview guide](docs/interview-guide.md) for defensible claims.
