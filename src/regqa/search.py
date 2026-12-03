"""Postgres lexical retrieval followed by explicit, conservative rule resolution."""

import time
from collections import defaultdict
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from regqa.db import connection
from regqa.lexical import query_lexemes
from regqa.retrieval import RulebookRetriever


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=500)
    corpus: str = Field(pattern=r"^[a-z0-9-]+$", max_length=100)
    program: str = Field(pattern=r"^[A-Z][A-Z0-9._-]{0,30}$")
    admission_year: int = Field(ge=1900, le=2200)
    as_of: date
    retrieval: Literal["lexical", "semantic", "hybrid"] = "hybrid"

    @model_validator(mode="after")
    def check_context(self):
        if self.admission_year > self.as_of.year:
            raise ValueError("Admission year cannot be later than the question date")
        if not self.question.strip():
            raise ValueError("Question cannot be blank")
        if self.program == "ALL":
            raise ValueError("Choose your specific program")
        return self


def serialize_rule(rule: dict) -> dict:
    validity = rule["validity"]
    cohorts = rule["cohorts"]
    return {
        "id": rule["id"],
        "rule_key": rule["rule_key"],
        "title": rule["title"],
        "quote": rule["quote"],
        "source_id": rule["source_id"],
        "source_title": rule["source_title"],
        "page": rule["page_number"],
        "source_url": rule["url"] + f"#page={rule['page_number']}",
        "local_url": f"/source/{rule['source_id']}?page={rule['page_number']}",
        "sha256": rule["sha256"],
        "issued_on": rule["issued_on"],
        "program": rule["program"],
        "cohort_from": cohorts.lower,
        "cohort_to_exclusive": cohorts.upper,
        "effective_from": validity.lower,
        "effective_to_exclusive": validity.upper,
        "precision": rule["precision"],
        "effective_evidence": rule["effective_evidence"],
        "reviewed_by": rule["reviewed_by"],
        "reviewed_on": rule["reviewed_on"],
        "text_source": rule["text_source"],
        "ocr_confidence": rule["ocr_confidence"],
    }


def resolve(rules: list[dict], edges: list[dict]) -> tuple[list[dict], list[dict]]:
    """Remove ancestors ONLY when their replacing rule is itself applicable.

    Traverse through intermediate versions even when those have expired: a
    third amendment can supersede an original through a second amendment.
    """
    graph = defaultdict(list)
    for edge in edges:
        graph[edge["newer_id"]].append(edge["older_id"])
    removed = set()
    for rule in rules:
        if rule["precision"] != "exact" or not rule["reviewed_by"]:
            continue
        pending = list(graph[rule["id"]])
        visited = set()
        while pending:
            old = pending.pop()
            if old in visited:
                continue
            visited.add(old)
            removed.add(old)
            pending.extend(graph[old])
    return ([r for r in rules if r["id"] not in removed], [r for r in rules if r["id"] in removed])


def answer(question: Question, *, baseline: bool = False) -> dict:
    started = time.perf_counter()
    with connection() as conn:
        corpus = conn.execute("SELECT * FROM corpus WHERE id=%s", (question.corpus,)).fetchone()
        if not corpus:
            raise LookupError("Unknown corpus")
        terms = query_lexemes(conn, question.question)
        base = {
            "status": "insufficient_evidence",
            "corpus": corpus,
            "context": question.model_dump(mode="json"),
            "answers": [],
            "superseded": [],
            "related_evidence": [],
            "message": "No sufficiently relevant reviewed rule was found in this collection.",
        }
        if not terms:
            return _finish(base, started)
        # tsquery lexemes originate from Postgres, but are still quoted as literals.
        tsquery = " | ".join("'" + t.replace("'", "''") + "'" for t in terms)
        # The LangChain retriever runs outside the current transaction so model
        # inference does not occupy a pooled database connection.
    retriever = RulebookRetriever(
        corpus=question.corpus,
        program=question.program,
        admission_year=question.admission_year,
        as_of=question.as_of,
        mode=question.retrieval,
        baseline=baseline,
    )
    documents = retriever.invoke(question.question)
    base["retrieval"] = retriever.diagnostics
    matched = [doc for doc in documents if doc.metadata["kind"] == "rule"]
    with connection() as conn:
        if not matched:
            base["related_evidence"] = [
                doc.metadata["row"] for doc in documents if doc.metadata["kind"] == "passage"
            ] or _passages(conn, question.corpus, tsquery)
            return _finish(base, started)
        winner = matched[0].metadata["row"]
        base["retrieval"]["selected_channels"] = matched[0].metadata["channels"]
        if "similarity" in winner:
            base["retrieval"]["selected_similarity"] = round(winner["similarity"], 4)
        filters, scope_params = retriever.scope()
        if baseline:
            # Same ranking/quotes, no temporal or cohort filtering or amendment logic.
            base.update(
                status="answered",
                answers=[serialize_rule(winner)],
                message="Baseline result without applicability checks.",
            )
            return _finish(base, started)
        # Expand the selected clause to ALL applicable versions. An amendment
        # can use completely different wording and still replace the lexical hit.
        applicable = conn.execute(
            f"""SELECT r.*,d.title AS source_title,d.url,d.sha256,d.issued_on,
                p.text_source,p.ocr_confidence FROM policy_rule r
                JOIN source_document d ON d.id=r.source_id
                JOIN document_page p ON p.source_id=r.source_id AND p.page_number=r.page_number
                WHERE r.corpus_id=%s AND r.rule_key=%s {filters} ORDER BY r.id""",
            [question.corpus, winner["rule_key"], *scope_params],
        ).fetchall()
        edges = conn.execute(
            """SELECT a.* FROM amendment a JOIN policy_rule r ON r.id=a.newer_id
            WHERE r.corpus_id=%s""",
            (question.corpus,),
        ).fetchall()
        active, removed = resolve(applicable, edges)
        base["superseded"] = [serialize_rule(r) for r in removed]
        uncertain = [r for r in active if r["precision"] != "exact" or not r["reviewed_by"]]
        if uncertain:
            base.update(
                status="needs_review",
                related_evidence=[serialize_rule(r) for r in active],
                message="Relevant evidence exists, but its effective date or review is "
                "incomplete. Applicability cannot be established.",
            )
        elif len(active) > 1:
            base.update(
                status="conflict",
                related_evidence=[serialize_rule(r) for r in active],
                message="Multiple applicable rules conflict without a reviewed amendment "
                "link. Check the source documents before relying on either.",
            )
        elif active:
            base.update(
                status="answered",
                answers=[serialize_rule(active[0])],
                message="Supporting passage for the selected program, batch and date. "
                "Coverage is limited to the documents in this collection.",
            )
        return _finish(base, started)


def _passages(conn, corpus: str, tsquery: str) -> list[dict]:
    rows = conn.execute(
        """SELECT p.text AS quote,p.page_number AS page,d.id AS source_id,
            d.title AS source_title,d.url AS source_url,dp.text_source
        FROM passage p JOIN source_document d ON d.id=p.source_id
        JOIN document_page dp ON dp.source_id=p.source_id AND dp.page_number=p.page_number
        WHERE d.corpus_id=%s AND p.search @@ to_tsquery('english',%s)
        ORDER BY ts_rank_cd(p.search,to_tsquery('english',%s)) DESC,p.id LIMIT 3""",
        (corpus, tsquery, tsquery),
    ).fetchall()
    for row in rows:
        row["local_url"] = f"/source/{row['source_id']}?page={row['page']}"
        row["source_url"] += f"#page={row['page']}"
    return rows


def _finish(result, started):
    result["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return result


def history(corpus: str, rule_key: str) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """SELECT r.*,d.title AS source_title,d.url,d.sha256,d.issued_on,
                p.text_source,p.ocr_confidence FROM policy_rule r
            JOIN source_document d ON d.id=r.source_id
            JOIN document_page p ON p.source_id=r.source_id AND p.page_number=r.page_number
            WHERE r.corpus_id=%s AND r.rule_key=%s
            ORDER BY lower(r.validity) NULLS FIRST,r.id""",
            (corpus, rule_key),
        ).fetchall()
    return [serialize_rule(r) for r in rows]
