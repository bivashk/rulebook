"""Atomic placement catalog refreshes and eligibility-aware candidate matching."""

import hashlib
from datetime import date
from pathlib import Path
from typing import Annotated

from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    model_validator,
)

from regqa.db import connection
from regqa.embeddings import MODEL_ID, encode_documents, encode_query

Slug = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,100}$")]
Skill = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, min_length=1, max_length=64),
]
Program = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9._-]{0,30}$")]


class Job(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Slug
    title: str = Field(min_length=1, max_length=150)
    description: str = Field(min_length=10, max_length=2000)
    skills: list[Skill] = Field(max_length=50)
    programs: list[Program] = Field(min_length=1)
    opens: date
    closes: date | None
    url: HttpUrl | None = None


class Catalog(BaseModel):
    catalog: Slug
    jobs: list[Job]

    @model_validator(mode="after")
    def valid_catalog(self):
        if len({j.id for j in self.jobs}) != len(self.jobs):
            raise ValueError("Duplicate job IDs")
        if any(j.closes and j.closes < j.opens for j in self.jobs):
            raise ValueError("Closing date precedes opening date")
        return self


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    catalog: Slug
    program: Program
    as_of: date
    interests: str = Field(min_length=3, max_length=500)
    skills: list[Skill] = Field(max_length=50)


def refresh_jobs(path: Path):
    catalog = Catalog.model_validate_json(path.read_text())
    return replace_catalog(catalog)


def replace_catalog(catalog: Catalog, *, preserve_first_seen: bool = False):
    with connection() as conn:
        register_vector(conn)
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,17))", (catalog.catalog,))
        existing = {
            r["id"]: r
            for r in conn.execute(
                "SELECT id,content_hash,model_id,programs,opens,closes,url FROM placement_job "
                "WHERE catalog=%s",
                (catalog.catalog,),
            )
        }
        pending = []
        for job in catalog.jobs:
            doc = f"{job.title}\n{job.description}\n{', '.join(job.skills)}"
            digest = hashlib.sha256(doc.encode()).hexdigest()
            old = existing.get(job.id)
            if preserve_first_seen and old:
                job = job.model_copy(update={"opens": old["opens"]})
            url = str(job.url) if job.url else None
            if old and old["model_id"] == MODEL_ID and old["content_hash"] == digest:
                if (old["programs"], old["opens"], old["closes"], old["url"]) != (
                    job.programs,
                    job.opens,
                    job.closes,
                    url,
                ):
                    conn.execute(
                        "UPDATE placement_job SET programs=%s,opens=%s,closes=%s,url=%s "
                        "WHERE catalog=%s AND id=%s",
                        (job.programs, job.opens, job.closes, url, catalog.catalog, job.id),
                    )
                continue
            pending.append((job, doc, digest))
        conn.execute(
            "DELETE FROM placement_job WHERE catalog=%s AND NOT (id=ANY(%s::text[]))",
            (catalog.catalog, [j.id for j in catalog.jobs]),
        )
        for start in range(0, len(pending), 32):
            batch = pending[start : start + 32]
            vectors = encode_documents([doc for _, doc, _ in batch])
            for (job, _, digest), vector in zip(batch, vectors, strict=True):
                conn.execute(
                    """INSERT INTO placement_job VALUES
                    (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(catalog,id) DO UPDATE SET title=excluded.title,
                    description=excluded.description,skills=excluded.skills,programs=excluded.programs,
                    opens=excluded.opens,closes=excluded.closes,url=excluded.url,
                    content_hash=excluded.content_hash,model_id=excluded.model_id,
                    embedding=excluded.embedding""",
                    (
                        catalog.catalog,
                        job.id,
                        job.title,
                        job.description,
                        job.skills,
                        job.programs,
                        job.opens,
                        job.closes,
                        str(job.url) if job.url else None,
                        MODEL_ID,
                        digest,
                        Vector(vector),
                    ),
                )
    return {
        "catalog": catalog.catalog,
        "jobs": len(catalog.jobs),
        "new_vectors": len(pending),
    }


def match_jobs(candidate: Candidate):
    vector = Vector(encode_query(candidate.interests + "\n" + ", ".join(candidate.skills)))
    with connection() as conn:
        register_vector(conn)
        conn.execute("SET LOCAL hnsw.iterative_scan = 'strict_order'")
        rows = conn.execute(
            """WITH eligible AS NOT MATERIALIZED (
                SELECT * FROM placement_job WHERE catalog=%(catalog)s AND model_id=%(model)s
                AND (%(program)s=ANY(programs) OR 'ALL'=ANY(programs))
                AND opens<=%(as_of)s AND (closes IS NULL OR closes>=%(as_of)s)
            ), semantic AS (
                SELECT id FROM eligible ORDER BY embedding <=> %(vector)s LIMIT 100
            ), skill_hits AS (
                SELECT id FROM eligible WHERE skills && %(skills)s::text[]
                ORDER BY (SELECT count(DISTINCT s) FROM unnest(skills) s
                          WHERE s=ANY(%(skills)s::text[])) DESC,id LIMIT 100
            ), scored AS (
                SELECT id,title,description,url,closes,skills,
                    ARRAY(SELECT DISTINCT s FROM unnest(skills) s
                        WHERE s=ANY(%(skills)s::text[]) ORDER BY s) AS matched_skills,
                    1-(embedding <=> %(vector)s) AS similarity
                FROM eligible WHERE id IN (SELECT id FROM semantic UNION SELECT id FROM skill_hits)
            ) SELECT *,0.65*similarity + 0.35*COALESCE(cardinality(matched_skills)::float /
                NULLIF((SELECT count(DISTINCT s) FROM unnest(skills) s),0),0) AS score
                FROM scored ORDER BY score DESC,closes NULLS LAST,id LIMIT 10""",
            {
                "catalog": candidate.catalog,
                "model": MODEL_ID,
                "program": candidate.program,
                "as_of": candidate.as_of,
                "skills": candidate.skills,
                "vector": vector,
            },
        ).fetchall()
    return {"jobs": rows}


def evaluate_matches(path: Path) -> dict:
    import json
    from time import perf_counter

    suite = json.loads(path.read_text())
    results = []
    for case in suite["cases"]:
        profile = Candidate.model_validate(case["profile"])
        start = perf_counter()
        rows = match_jobs(profile)["jobs"]
        ranked = [row["id"] for row in rows]
        expected = case["first"]
        rank = ranked.index(expected) + 1 if expected in ranked else None
        results.append(
            {
                "case": case["id"],
                "ranked": ranked,
                "expected_first": expected,
                "passed": (ranked[0] if ranked else None) == expected,
                "reciprocal_rank": 1 / rank if rank else 0,
                "duration_ms": round((perf_counter() - start) * 1000, 2),
            }
        )
    positives = [r for r in results if r["expected_first"] is not None]
    if not positives:
        raise ValueError("Include a positive placement matching case")
    return {
        "suite": suite["name"],
        "embedding_model_id": MODEL_ID,
        "cases": len(results),
        "passed": sum(r["passed"] for r in results),
        "mrr_at_10": sum(r["reciprocal_rank"] for r in positives) / len(positives),
        "results": results,
    }
