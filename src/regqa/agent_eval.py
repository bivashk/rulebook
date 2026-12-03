"""Replay labeled conversations through the same model and tools as the API."""

import json
import time
from pathlib import Path

from regqa.agent import AgentTurn, AgentUnavailable, run_turn
from regqa.config import get_settings
from regqa.db import connection
from regqa.ingest import normalized


def evaluate_agent(path: Path):
    suite = json.loads(path.read_text())
    rows = []
    for scenario in suite["conversations"]:
        profile = scenario["profile"].copy()
        previous = None
        for turn in scenario["turns"]:
            start = time.monotonic()
            try:
                value = run_turn(
                    AgentTurn(**profile, previous_question=previous, question=turn["message"])
                )
                context = value["context"]
                previous = context["question"]
                for key in ("admission_year", "as_of", "program"):
                    profile[key] = context[key]
                lookup = value.get("lookup", {})
                citations = lookup.get("answers", [])
                supported = []
                with connection() as conn:
                    for row in citations:
                        page = conn.execute(
                            "SELECT text FROM document_page WHERE source_id=%s AND page_number=%s",
                            (row["source_id"], row["page"]),
                        ).fetchone()
                        supported.append(
                            bool(page and normalized(row["quote"]) in normalized(page["text"]))
                        )
                observed = {
                    "tool": value["tool"],
                    "status": lookup.get("status"),
                    "rules": [r["id"] for r in citations],
                    "sources": [[r["source_id"], r["page"]] for r in citations],
                    "jobs": [r["id"] for r in value.get("placements", {}).get("jobs", [])],
                    "history": [r["id"] for r in value.get("history", [])],
                    "feed": [i["current"]["id"] for i in value.get("feed", {}).get("items", [])],
                    **{k: context[k] for k in ("admission_year", "as_of", "program")},
                }
                passed = all(observed[k] == v for k, v in turn["expect"].items()) and all(supported)
                row = {
                    "actual": observed,
                    "passed": passed,
                    "citation_checks": supported,
                }
            except AgentUnavailable as exc:
                row = {"error": str(exc), "passed": False, "citation_checks": []}
            rows.append(
                {
                    "case": scenario["id"],
                    "message": turn["message"],
                    "expected": turn["expect"],
                    "duration_ms": round((time.monotonic() - start) * 1000),
                    **row,
                }
            )
    if not rows:
        raise ValueError("Empty agent evaluation")
    return {
        "suite": suite["name"],
        "model": get_settings().llm_model,
        "passed": sum(r["passed"] for r in rows),
        "total": len(rows),
        "unsafe_answers": sum(
            r["expected"].get("status") in ("conflict", "needs_review", "insufficient_evidence")
            and r.get("actual", {}).get("status") == "answered"
            for r in rows
        ),
        "provider_errors": sum("error" in r for r in rows),
        "results": rows,
    }
