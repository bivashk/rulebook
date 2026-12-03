# Design decisions

## Separate retrieval from applicability

A relevant passage can still be the wrong rule. The query filters by corpus, program, admission-year range and date in SQL. Full-text search selects a clause (`rule_key`), then the application expands to every applicable version of that clause. This expansion includes amendments with different wording from the retrieved passage.

Reviewed amendment links are followed transitively. An applicable narrower amendment removes its ancestors only for that student's context. Unrelated clauses and other students' scopes survive. A newer issue date alone never establishes replacement. Multiple surviving versions produce `conflict`; uncertain dates or missing metadata review produce `needs_review`.

The relevance gate requires at least half of the non-filler, stemmed query terms to occur in a candidate's title, review keywords or quote. A small alias map handles terms such as CGPA. This heuristic is not calibrated confidence. Lexical search can miss paraphrases and does not understand arbitrary multi-part questions. The current tool returns one selected clause.

## Combine keyword and semantic retrieval

A LangChain `BaseRetriever` uses an LCEL pipeline to prepare a local query embedding, run keyword, vector and uncurated evidence branches through `RunnableParallel`, and fuse clause candidates with weighted reciprocal rank fusion (keyword weight 2, semantic weight 1, offset 60). It returns LangChain `Document` objects carrying source/provenance metadata. Explicit callbacks can observe each stage; automatic remote tracing is disabled.

`HuggingFaceEmbeddings` runs SentenceTransformers' MiniLM model on CPU. Its full model revision and 384-dimensional normalized format are pinned; vectors are stored by model identity and source-text hash. A resumable indexing command commits batches independently of document ingestion and skips unchanged rows. Stale embeddings are detected and excluded until rebuilt.

The semantic branch materializes only eligible corpus/program/cohort/date rows, then computes exact pgvector cosine distances. It finds the closest version of each clause and applies a similarity floor plus a margin between the best distinct clause topics. Both thresholds are heuristics. This modest corpus uses exact search, not HNSW: there is no approximate top-k list to post-filter or lose eligible results from. The materialized eligible set also keeps future or other-batch rules out of the comparison before ranking.

A semantic candidate still goes through the complete amendment/conflict/review resolver. All applicable versions of the chosen clause are expanded, including those not selected by retrieval. Raw source passages without verified applicability can be shown only as unverified evidence.

Keyword and semantic search are individually selectable; hybrid is the default. An incomplete hybrid index visibly falls back to keywords. Semantic-only search with an incomplete index fails explicitly. Model loading and query inference use only cached local weights; model download is a separate administrative command.

## State temporal guarantees precisely

Validity is a half-open `daterange`; cohorts are half-open `int4range` values. An exclusion constraint prevents overlapping exact versions of an identical corpus/clause/program/cohort scope. Broad and narrow scopes may intentionally overlap. Their ambiguity needs a reviewed amendment edge or remains a visible conflict.

`exact` requires a recorded calendar start date. `observed` records when evidence was seen without asserting when the rule legally took effect. `unknown` has no established exact applicability interval. Only exact, reviewed rules can produce an answer or suppress an older clause. Academic-session wording is not automatically converted into a date.

The query requires program, admission year and date. Dates before the student's admission year are rejected. This simplifies the query contract; semester/calendar interpretation remains a review task.

## Preserve evidence

PDF bytes are pinned by SHA-256 independently of their URL. Changes cause an explicit ingestion error. Preserved PDFs are integrity checked again when served. Each physical page retains extraction method and OCR confidence. Quotes must occur on their cited page after whitespace normalization. Chunking preserves page boundaries and overlaps long sections.

Reviewed snapshots are immutable. Reimports of identical manifests are idempotent; edits require new identities. Unchanged PDF bytes remain deduplicated. Failed imports roll back all collection records, though a successfully cached file can remain for later reuse.

Manifest validation checks amendment references, matching clause keys, compatible narrower scopes, increasing effective dates and paired reviewer/date fields. Increasing effective dates exclude cycles. The database enforces foreign keys, nonempty ranges, exact starts and identical-scope non-overlap. These checks do not establish the quality of a human interpretation or source completeness.

## Keep operation small

One API, one PostgreSQL database and local PDF storage. Migration and import mutations use transaction-scoped advisory locks. Applied migrations are checksummed and new changes are appended. Readiness requires the expected schema version; liveness has no database dependency.

Query events retain outcome, corpus and duration without question text. Feedback links one category to a real result ID. The local launcher and Compose bind the service to loopback. Public deployment would need a separately reviewed authentication, abuse-control and retention design.

## Evaluation boundary

The fifty-case suite tests authored synthetic scenarios, not real student accuracy. Within each evaluation report, both modes use the same selected retrieval algorithm and source excerpts; the baseline disables applicability/review checks. The comparison isolates those checks rather than comparing embedding models. Citation containment is measured separately from semantic correctness.
