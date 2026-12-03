# Discussing Rulebook in an interview

## Introduction

“I built an academic regulation lookup tool that checks a student's program, admission batch and question date before selecting a supporting clause. A new circular can amend one clause for one batch while leaving the original rule valid for everyone else. I modeled explicit amendment links and uncertain dates, with source-page evidence and conservative conflict handling.”

## Defensible claims now

- A runnable FastAPI/PostgreSQL application with a web interface and preserved PDF citations.
- A LangChain retriever/LCEL pipeline combining keyword search with pgvector cosine retrieval over pinned local SentenceTransformer embeddings.
- Date/cohort applicability and transitive clause-level amendment resolution.
- Transactional, hash-pinned ingestion and checksummed migrations.
- Fifty authored synthetic applicability scenarios, with reproducible keyword, semantic and hybrid comparisons with an unfiltered baseline.
- An imported official NIT PDF with its incomplete coverage and uncertain effective dates kept visible.

Example resume bullet:

> Built Rulebook using FastAPI, LangChain, PostgreSQL/pgvector and SentenceTransformers, combining semantic and keyword retrieval with cohort/date filtering, clause-level amendment resolution and verifiable PDF citations; evaluated applicability on 50 synthetic scenarios against an unfiltered baseline.

Label scenario results synthetic. Do not claim student adoption, administrative endorsement, real-world accuracy, deployment scale or time savings until measured.

## Demonstration

Follow the README's three-minute sequence. Keep the demo label visible. Show the newer batch, older batch and historical date, then a conflict and the real PDF's review warning.

## Elip interview walkthrough

Start with the synthetic academic collection. Ask the agent an attendance question for a B.Tech. student admitted in 2022 as of October 2024, then change just the admission batch to 2020. Show the two cited passages. Explain that the model chooses the tool and resolves the reference, while SQL and the amendment graph determine which evidence supports the answer.

Next select the demonstration placement catalog, enter Python and SQL, and ask for internships involving semantic search. Show why the search role ranks above the frontend role and why the graduate-only role is absent. Show the expired-catalog evaluation case to demonstrate what happens after the application window closes.

For backend depth, show a second identical catalog refresh and its new-vector count. Explain how a failed refresh rolls back withdrawals and additions together. Bring the JSON report from a live agent evaluation and discuss one actual failure. Report the model version, dataset size and measurement conditions alongside any results.

## Questions to prepare for

**Why not take the newest PDF?** Issue date, effective date and applicability scope differ. A partial amendment is not a complete replacement.

**What does the database guarantee?** No overlapping exact versions of an identical clause/program/cohort scope. Broader/narrower overlaps need explicit resolution and otherwise remain conflicts.

**How are answers supported?** Answers quote the source. Quotes must exist on their cited page. Exact dates and metadata review are required. These safeguards do not prove institutional source completeness or independently verify interpretations.

**How are the libraries actually used?** LangChain provides the retriever contract, document objects, concurrent retrieval branches and rank-fusion pipeline. Its HuggingFace adapter runs SentenceTransformers locally; pgvector stores normalized vectors and computes cosine distances over the SQL-filtered eligible set. Academic rule retrieval uses exact search over eligible rules. Placement matching has an HNSW cosine index and a skill-overlap index, then reranks the combined candidates.

**Does a cosine score establish correctness?** No. Similarity and topic-margin thresholds are retrieval heuristics; the selected clause still needs verified scope/dates and amendment resolution. The reports retain failures and distinguish authored development data from independent real-world evaluation.

**Does 50/50 establish accuracy?** It verifies authored scenarios and boundaries over synthetic clauses. Both comparison modes use the same ranking and excerpts. It is not a real-world accuracy estimate.

**What is next?** Audit amendments, review exact dates, build a held-out real question set and run a student pilot. Fix demonstrated failures before expanding coverage.
