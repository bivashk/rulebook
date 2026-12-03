"""Rank reviewed changes for a student and retain both sides of each amendment."""

from collections import defaultdict
from datetime import date
from typing import Annotated

from pydantic import Field

from regqa.db import connection
from regqa.search import Question, resolve, serialize_rule


class FeedRequest(Question):
    question: str = "What changed for me?"
    topics: list[Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,40}$")]] = Field(
        default_factory=list, max_length=12
    )
    since: date | None = None


def recommendations(profile: FeedRequest) -> dict:
    with connection() as conn:
        corpus = conn.execute("SELECT * FROM corpus WHERE id=%s", (profile.corpus,)).fetchone()
        if not corpus:
            raise LookupError("Unknown corpus")
        rows = conn.execute(
            """SELECT r.*,d.title AS source_title,d.url,d.sha256,d.issued_on,
               p.text_source,p.ocr_confidence,
               ((r.program='ALL' OR r.program=%s) AND r.cohorts @> %s::int
                AND (r.precision<>'exact' OR r.validity @> %s::date)) AS eligible
               FROM policy_rule r JOIN source_document d ON d.id=r.source_id
               JOIN document_page p ON p.source_id=r.source_id AND p.page_number=r.page_number
               WHERE r.corpus_id=%s""",
            (profile.program, profile.admission_year, profile.as_of, profile.corpus),
        ).fetchall()
        edges = conn.execute(
            """SELECT a.* FROM amendment a JOIN policy_rule r ON r.id=a.newer_id
               WHERE r.corpus_id=%s""",
            (profile.corpus,),
        ).fetchall()
    by_id = {r["id"]: r for r in rows}
    by_key = defaultdict(list)
    for row in rows:
        if row["eligible"]:
            by_key[row["rule_key"]].append(row)
    ended = defaultdict(list)
    for row in rows:
        if row["validity"].upper and row["reviewed_by"] and row["precision"] == "exact":
            ended[(row["rule_key"], row["program"], row["cohorts"], row["validity"].upper)].append(
                row["id"]
            )
    parents = defaultdict(list)
    for edge in edges:
        parents[edge["newer_id"]].append(edge["older_id"])
    items = []
    for key, candidates in by_key.items():
        active, _ = resolve(candidates, edges)
        if len(active) != 1:
            continue
        rule = active[0]
        start = rule["validity"].lower
        previous = parents[rule["id"]] or ended[(key, rule["program"], rule["cohorts"], start)]
        if not previous or rule["precision"] != "exact" or not rule["reviewed_by"]:
            continue
        if profile.since and (start is None or start < profile.since):
            continue
        topic = key.split(".")[0]
        items.append(
            {
                "current": serialize_rule(rule),
                "previous": [serialize_rule(by_id[i]) for i in sorted(previous)],
                "topic": topic,
                "topic_match": topic in profile.topics,
                "reason": f"Applies to {profile.program}, batch {profile.admission_year}.",
            }
        )
    items.sort(
        key=lambda x: (
            not x["topic_match"],
            -(x["current"]["effective_from"] or date.min).toordinal(),
            x["current"]["id"],
        )
    )
    return {
        "corpus": corpus,
        "items": items[:20],
        "total": len(items),
        "topics": sorted({r["rule_key"].split(".")[0] for r in rows}),
    }
