# LangChain, pgvector and SentenceTransformers

These are active components, not just dependencies. The local application has been tested with actual model weights and a PostgreSQL pgvector extension.

## Runtime path

1. The API receives a question plus corpus, program, admission year, as-of date and retrieval mode.
2. A custom LangChain `BaseRetriever` runs an LCEL chain. `RunnableLambda` prepares the query; `RunnableParallel` runs keyword, vector-clause and source-evidence branches; another runnable fuses clause rankings.
3. LangChain's `HuggingFaceEmbeddings` adapter runs `sentence-transformers/all-MiniLM-L6-v2` on CPU. The pinned revision is `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`. Output vectors have 384 dimensions and unit norm. Model weights are cached under `data/models`; inference uses only local files.
4. PostgreSQL materializes the eligible corpus/program/batch/date set before calculating pgvector cosine distances. It selects the nearest version per distinct clause topic. A similarity floor (default 0.5) and topic-margin heuristic (default 0.05) reject weak or ambiguous semantic matches.
5. Hybrid mode combines keyword and semantic candidates using reciprocal rank fusion: keyword weight 2, semantic weight 1, rank offset 60. The complete applicable version set of the chosen clause is then expanded and passed through amendment, review and conflict checks.
6. The answer remains a verbatim source passage. Raw source chunks without reviewed applicability can appear only as unverified evidence. No generative LLM is configured or claimed.

The custom retriever is necessary because the application uses PostgreSQL range types and explicit amendment relationships in its existing schema. It implements LangChain's retriever/document/callback contracts without moving policy metadata into a generic vector-store JSON table. Automatic remote LangSmith tracing is disabled, including at the public retriever entry point.

## Why exact search

The current corpus is small. Exact cosine search over a materialized eligible set is straightforward and avoids approximate HNSW top-k post-filter candidate loss. There is no HNSW index in this release. Do not describe this implementation as “temporal filtering inside an approximate vector index scan.” The SQL applies eligibility before vector ranking.

The baseline explicitly disables eligibility and amendment/review checks for evaluation only. The public API cannot enable that baseline flag.

## Setup and maintenance

Native PostgreSQL needs the pgvector extension installed for the matching server version. The official [pgvector installation guide](https://github.com/pgvector/pgvector#installation) includes compilation and package instructions. For Homebrew PostgreSQL 15, the generic current Homebrew pgvector formula may target other server versions; compile against the intended `pg_config` or use the supplied pgvector/Postgres Docker image.

After installing Python dependencies and setting `DATABASE_URL`:

```sh
PYTHONPATH=src .venv/bin/python -m regqa.cli migrate
PYTHONPATH=src .venv/bin/python -m regqa.cli download-model
PYTHONPATH=src .venv/bin/python -m regqa.cli demo
PYTHONPATH=src .venv/bin/python -m regqa.cli ingest examples/nit-rourkela.json
```

Ingestion commits documents atomically, then the CLI indexes embeddings in batches. A failed embedding stage leaves the documents available and resumes with:

```sh
PYTHONPATH=src .venv/bin/python -m regqa.cli embed --corpus demo --batch-size 32
```

Embeddings are keyed by model identity and source-text SHA-256. Unchanged rows are skipped; stale vectors are excluded from retrieval and rebuilt. The model identity pins revision, dimension and normalization, so other model revisions are never mixed into a query. Changing the model requires an explicit code/schema decision, not silently setting a new environment model name.

Use `--skip-embeddings` for keyword-only ingestion. An incomplete hybrid index returns an explicit keyword fallback in response metadata and the UI. Semantic-only mode returns HTTP 503 with an indexing instruction. A fully indexed corpus with missing model files also returns a setup error rather than silently pretending to run semantic retrieval.

Index progress is exposed at `/api/retrieval-status?corpus=demo` and by `rulebook status`. The first installation downloads PyTorch and model weights; subsequent model startup can use the local cache offline.

## Measured development results

| Retrieval | Correct applicability scenarios / 50 | Correct paraphrases / 8 |
|---|---:|---:|
| Keyword | 50 | 0 |
| Semantic | 48 | 3 |
| Hybrid | 50 | 3 |

The hybrid unfiltered baseline resolves 30/50 applicability scenarios correctly and returns five answers outside recorded date validity. These numbers differ from the earlier keyword-only baseline because the retrieval method changed. Each JSON report records the mode, thresholds, model revision, index state and fallback information.

All data in these suites is synthetic. The eight paraphrases were inspected during development and are not held-out evaluation. Five still fail/abstain; those failures are retained. For example, hybrid can retrieve the attendance clause for “How many lectures am I permitted to miss?” when keyword search cannot, while several indirect questions still need better retrieval or clarification. Similarity is not a calibrated confidence score.

The fifty applicability cases were written to check date/scope/amendment behavior, not to compare the semantic quality of retrieval models. The eight-case smoke set only demonstrates a concrete semantic contribution and current weaknesses. Independent real questions and a reviewed amendment corpus are still required for real-world accuracy claims.

## Verification

```sh
TEST_DATABASE_URL="$DATABASE_URL" RUN_MODEL_TESTS=1 HF_HUB_OFFLINE=1 \
  .venv/bin/python -m pytest -q
PYTHONPATH=src .venv/bin/python -m regqa.cli evaluate --retrieval hybrid
PYTHONPATH=src .venv/bin/python -m regqa.cli evaluate --retrieval semantic \
  --cases evaluation/paraphrases.json --output evaluation/paraphrases-semantic-results.json
```

Controlled-vector tests validate SQL eligibility before top-k, cohort isolation, amendment expansion, weak/ambiguous-match abstention, stale-vector rebuilding, interrupted indexing resumption and real LangChain callbacks/Documents. The opt-in model test uses actual MiniLM embeddings and pgvector end to end, including a paraphrase that keyword retrieval misses. CI is configured to download/cache the pinned model and run that test; Docker/remote CI have not been executed on this local machine.
