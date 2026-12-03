"""Reproducible scenario evaluation, with no model-graded or invented results."""

import json
import statistics
from pathlib import Path

from regqa.config import get_settings
from regqa.db import connection
from regqa.embeddings import MODEL_NAME, MODEL_REVISION, index_status
from regqa.ingest import normalized
from regqa.search import Question, answer


def _metrics(results: list[dict]) -> dict:
    n = len(results)
    answered = [r for r in results if r["status"] == "answered"]
    supported = sum(r["citation_supported"] for r in answered)
    should_abstain = [r for r in results if r["expected_status"] != "answered"]
    return {
        "cases": n,
        "correct_status_and_rule": sum(r["correct"] for r in results),
        "accuracy": round(sum(r["correct"] for r in results) / n, 4),
        "answers": len(answered),
        "citation_supported_answers": supported,
        "temporal_violations": sum(r["temporal_violation"] for r in answered),
        "cohort_or_program_violations": sum(r["scope_violation"] for r in answered),
        "correct_abstentions": sum(r["status"] != "answered" for r in should_abstain),
        "expected_abstentions": len(should_abstain),
        "latency_p50_ms": round(statistics.median(r["duration_ms"] for r in results), 2),
        "latency_p95_ms": round(
            sorted(r["duration_ms"] for r in results)[max(0, int(n * 0.95 + 0.9999) - 1)], 2
        ),
    }


def evaluate(cases_path: Path, output: Path | None = None, *, retrieval: str = "lexical") -> dict:
    suite = json.loads(cases_path.read_text())
    modes = {"scoped": [], "baseline": []}
    for case in suite["cases"]:
        question = Question.model_validate({**case["input"], "retrieval": retrieval})
        for mode in modes:
            result = answer(question, baseline=mode == "baseline")
            chosen = result["answers"][0] if result["answers"] else None
            citation_supported = False
            if chosen:
                with connection() as conn:
                    page = conn.execute(
                        "SELECT text FROM document_page WHERE source_id=%s AND page_number=%s",
                        (chosen["source_id"], chosen["page"]),
                    ).fetchone()
                citation_supported = bool(
                    page and normalized(chosen["quote"]) in normalized(page["text"])
                )
            correct = result["status"] == case["expected_status"]
            if case.get("expected_rule"):
                correct = correct and bool(chosen and chosen["id"] == case["expected_rule"])
            temporal = bool(
                chosen
                and chosen["precision"] == "exact"
                and (
                    chosen["effective_from"] > question.as_of
                    or chosen["effective_to_exclusive"]
                    and question.as_of >= chosen["effective_to_exclusive"]
                )
            )
            scope = bool(
                chosen
                and (
                    chosen["program"] not in ("ALL", question.program)
                    or not chosen["cohort_from"]
                    <= question.admission_year
                    < chosen["cohort_to_exclusive"]
                )
            )
            modes[mode].append(
                {
                    "case_id": case["id"],
                    "category": case["category"],
                    "expected_status": case["expected_status"],
                    "expected_rule": case.get("expected_rule"),
                    "status": result["status"],
                    "selected_rule": chosen["id"] if chosen else None,
                    "correct": correct,
                    "citation_supported": citation_supported,
                    "temporal_violation": temporal,
                    "scope_violation": scope,
                    "duration_ms": result["duration_ms"],
                    "retrieval_used": result.get("retrieval", {}).get("used", "none"),
                    "retrieval_fallback": result.get("retrieval", {}).get("fallback_reason"),
                    "selected_channels": result.get("retrieval", {}).get("selected_channels", []),
                }
            )
    if not suite["cases"]:
        raise ValueError("Evaluation suite is empty")
    report = {
        "suite": suite["name"],
        "limitations": suite["limitations"],
        "retrieval": retrieval,
        "embedding_model": None
        if retrieval == "lexical"
        else {
            "name": MODEL_NAME,
            "revision": MODEL_REVISION,
            "min_similarity": get_settings().semantic_min_similarity,
            "min_margin": get_settings().semantic_min_margin,
        },
        "indexes": {
            corpus: index_status(corpus)
            for corpus in sorted({case["input"]["corpus"] for case in suite["cases"]})
        },
        "method": f"Same {retrieval} ranking and quotes in both modes. Baseline disables "
        "date/cohort filtering, review checks and amendment resolution. "
        "Latency measures local lookup, including pool checkout, excluding HTTP.",
        "metrics": {mode: _metrics(rows) for mode, rows in modes.items()},
        "results": modes,
    }
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n")
    return report
