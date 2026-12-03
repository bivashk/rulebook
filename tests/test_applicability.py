import json
from pathlib import Path

import pytest

from regqa.evaluate import evaluate
from regqa.ingest import ingest
from regqa.search import Question, answer

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "evaluation/cases.json").read_text())["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
def test_authored_applicability_scenarios(database, case):
    result = answer(Question.model_validate(case["input"]))
    assert result["status"] == case["expected_status"]
    if case.get("expected_rule"):
        assert [r["id"] for r in result["answers"]] == [case["expected_rule"]]


def test_amendment_chain_excludes_original_through_expired_intermediate(database):
    result = answer(
        Question(
            question="Attendance requirement",
            corpus="demo",
            program="BTECH",
            admission_year=2022,
            as_of="2026-10-01",
        )
    )
    assert result["answers"][0]["id"] == "demo-attendance-2025"
    assert "demo-attendance-2020" in {r["id"] for r in result["superseded"]}


def test_partial_keyword_match_does_not_answer_unrelated_question(database):
    result = answer(
        Question(
            question="Attendance scholarship refund",
            corpus="demo",
            program="BTECH",
            admission_year=2022,
            as_of="2024-10-01",
        )
    )
    assert result["status"] == "insufficient_evidence"
    assert not result["answers"]


def test_empty_content_query_abstains(database):
    result = answer(
        Question(
            question="What is the rule?",
            corpus="demo",
            program="BTECH",
            admission_year=2022,
            as_of="2024-10-01",
        )
    )
    assert result["status"] == "insufficient_evidence"


def test_evaluation_reports_measured_results_and_limitations(database, tmp_path):
    output = tmp_path / "results.json"
    report = evaluate(ROOT / "evaluation/cases.json", output)
    assert report["metrics"]["scoped"]["cases"] == 50
    assert report["metrics"]["scoped"]["accuracy"] == 1
    assert report["metrics"]["scoped"]["temporal_violations"] == 0
    assert report["metrics"]["baseline"]["accuracy"] < 1
    assert "synthetic" in report["limitations"].lower()
    assert json.loads(output.read_text())["metrics"] == report["metrics"]


def test_reworded_amendment_is_expanded_even_without_query_keywords(database, tmp_path):
    data = json.loads((ROOT / "examples/demo.json").read_text())
    data["corpus"]["id"] = "reworded"
    data["sources"] = [data["sources"][0], data["sources"][1]]
    data["rules"] = data["rules"][:2]
    for source in data["sources"]:
        source["id"] = "reworded-" + source["id"]
    for rule in data["rules"]:
        rule["id"] = "reworded-" + rule["id"]
        rule["source_id"] = "reworded-" + rule["source_id"]
        rule["supersedes"] = ["reworded-" + r for r in rule.get("supersedes", [])]
    new = data["rules"][1]
    new["title"] = "Presence in teaching sessions"
    new["keywords"] = "presence teaching sessions"
    new["quote"] = (
        "Learners in this cohort must be present for eighty percent of teaching sessions."
    )
    data["sources"][1]["pages"][0]["text"] = new["quote"]
    path = tmp_path / "reworded.json"
    path.write_text(json.dumps(data))
    ingest(path)
    result = answer(
        Question(
            question="Attendance requirement",
            corpus="reworded",
            program="BTECH",
            admission_year=2022,
            as_of="2024-10-01",
        )
    )
    assert result["answers"][0]["id"] == new["id"]
    assert result["superseded"][0]["id"] == data["rules"][0]["id"]
