"""Measure indexed candidate matching against exhaustive ranking on a synthetic catalog."""

import argparse
import json
import math
import statistics
import time
from datetime import date
from pathlib import Path
from uuid import uuid4

import numpy as np
from pgvector import Vector
from pgvector.psycopg import register_vector

from regqa.db import close_pool, connection
from regqa.embeddings import MODEL_ID, encode_documents, encode_query
from regqa.placements import Candidate, Catalog, match_jobs


def benchmark(size: int, queries: int):
    catalog = "benchmark-" + uuid4().hex
    jobs = Catalog.model_validate_json(Path("examples/placements.json").read_text()).jobs
    vectors = encode_documents([f"{j.title}\n{j.description}\n{', '.join(j.skills)}" for j in jobs])
    rng = np.random.default_rng(42)
    timings, recalls = [], []
    try:
        with connection() as conn:
            register_vector(conn)
            with conn.cursor().copy("COPY placement_job FROM STDIN") as copy:
                for index in range(size):
                    template = index % len(jobs)
                    job = jobs[template]
                    perturbed = vectors[template] + rng.normal(0, 0.015, len(vectors[template]))
                    vector = Vector(perturbed / np.linalg.norm(perturbed))
                    copy.write_row(
                        (
                            catalog,
                            str(index),
                            job.title,
                            job.description,
                            job.skills,
                            job.programs,
                            job.opens,
                            job.closes,
                            None,
                            MODEL_ID,
                            str(index),
                            vector,
                        )
                    )
        for index in range(queries):
            job = jobs[index % len(jobs)]
            candidate = Candidate(
                catalog=catalog,
                program=job.programs[0] if job.programs[0] != "ALL" else "BTECH",
                as_of=date(2026, 1, 1),
                interests=job.title,
                skills=job.skills,
            )
            start = time.perf_counter()
            found = {r["id"] for r in match_jobs(candidate)["jobs"]}
            timings.append((time.perf_counter() - start) * 1000)
            query = Vector(encode_query(candidate.interests + "\n" + ", ".join(candidate.skills)))
            with connection() as conn:
                register_vector(conn)
                exact = conn.execute(
                    """SELECT id FROM placement_job WHERE catalog=%s
                    AND model_id=%s AND (%s=ANY(programs) OR 'ALL'=ANY(programs))
                    AND opens<=%s AND (closes IS NULL OR closes>=%s)
                    ORDER BY 0.65*(1-(embedding <=> %s)) + 0.35*
                    (SELECT count(DISTINCT s) FROM unnest(skills) s WHERE s=ANY(%s))::float /
                    cardinality(skills) DESC,closes,id LIMIT 10""",
                    (
                        catalog,
                        MODEL_ID,
                        candidate.program,
                        candidate.as_of,
                        candidate.as_of,
                        query,
                        candidate.skills,
                    ),
                ).fetchall()
            reference = {r["id"] for r in exact}
            recalls.append(len(found & reference) / len(reference))
        return {
            "synthetic_jobs": size,
            "queries": queries,
            "recall_at_10": statistics.mean(recalls),
            "p50_ms": statistics.median(timings),
            "p95_ms": sorted(timings)[math.ceil(0.95 * len(timings)) - 1],
            "scope": "Sequential model inference plus SQL lookup; three perturbed job templates",
        }
    finally:
        with connection() as conn:
            conn.execute("DELETE FROM placement_job WHERE catalog=%s", (catalog,))
        close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=int, default=10000)
    parser.add_argument("--queries", type=int, default=30)
    args = parser.parse_args()
    if args.jobs < 3 or args.queries < 1:
        parser.error("Provide at least three jobs and one query")
    print(json.dumps(benchmark(args.jobs, args.queries), indent=2))
