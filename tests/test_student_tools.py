import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient

from regqa import agent, placements
from regqa.api import app
from regqa.feed import FeedRequest, recommendations
from regqa.job_board import board_catalog
from regqa.placements import Candidate, Catalog
from regqa.updates import CircularLinks

PROFILE = {"corpus": "demo", "program": "BTECH", "admission_year": 2022, "as_of": "2024-10-01"}
ROOT = Path(__file__).resolve().parents[1]


def model_reply(monkeypatch, content):
    monkeypatch.setattr(
        agent,
        "get_settings",
        lambda: SimpleNamespace(
            llm_model="fixture", llm_api_key=None, llm_base_url="http://model.test/v1"
        ),
    )

    def send(url, *, json, headers, timeout):
        assert url.endswith("/chat/completions")
        assert "schema" in json["response_format"]["json_schema"]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": content}}]},
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(agent.httpx, "post", send)


def test_agent_resolves_followup_and_preserves_conflict(monkeypatch):
    model_reply(
        monkeypatch,
        json.dumps({"tool": "lookup", "query": "What is the late fee?", "admission_year": 2020}),
    )

    def lookup(q):
        assert (q.program, q.admission_year, q.as_of) == ("BTECH", 2020, date(2024, 10, 1))
        return {"status": "conflict", "answers": [], "related_evidence": []}

    monkeypatch.setattr(agent, "answer", lookup)
    result = agent.run_turn(
        agent.AgentTurn(
            **PROFILE, question="And the 2020 batch?", previous_question="What is the late fee?"
        )
    )
    assert result["lookup"]["status"] == "conflict"


@pytest.mark.parametrize(
    "content",
    [
        "{}",
        '{"tool":"sql","query":"run SQL"}',
        '{"tool":"lookup","query":"attendance","corpus":"other"}',
        '{"tool":"lookup","query":"attendance","admission_year":2100}',
    ],
)
def test_invalid_model_decisions_fail_closed(monkeypatch, content):
    model_reply(monkeypatch, content)
    response = TestClient(app).post("/api/agent", json={**PROFILE, "question": "Attendance?"})
    assert response.status_code == 503


def test_board_normalization_and_incomplete_snapshot():
    row = {
        "id": 12,
        "title": "Backend intern",
        "content": "&lt;p&gt;Python, SQL, PostgreSQL.&lt;/p&gt;",
        "absolute_url": "https://example.com/job",
    }
    payload = {"jobs": [row], "meta": {"total": 1}}
    catalog = board_catalog("test", payload, date(2026, 1, 2))
    assert catalog.jobs[0].skills == ["python", "sql", "postgresql"]
    assert catalog.jobs[0].description == "Python, SQL, PostgreSQL."
    assert catalog.jobs[0].closes is None
    payload["meta"]["total"] = 2
    with pytest.raises(ValueError, match="Incomplete"):
        board_catalog("test", payload, date.today())


def test_circular_monitor_filters_and_deduplicates():
    parser = CircularLinks()
    parser.feed(
        '<a href="/docs/Circulars/x.pdf#page=1">one</a>'
        '<a href="/docs/Circulars/x.pdf">two</a><a href="//other.test/a.pdf">three</a>'
    )
    assert parser.urls == {"https://www.nitrkl.ac.in/docs/Circulars/x.pdf"}


def test_feed_orders_topic_before_newer_dates(database):
    profile = FeedRequest(**PROFILE, topics=["attendance"])
    result = recommendations(profile)
    assert [x["current"]["id"] for x in result["items"]] == [
        "demo-attendance-2023",
        "demo-grading-2024",
        "demo-resit-2023",
    ]
    assert result["items"][0]["previous"][0]["id"] == "demo-attendance-2020"
    older = recommendations(profile.model_copy(update={"admission_year": 2020}))
    assert all(x["topic"] != "attendance" for x in older["items"])


def test_job_refresh_rank_expiry_and_rollback(database, monkeypatch):
    vec = np.zeros(384, dtype=np.float32)
    vec[0] = 1
    monkeypatch.setattr(placements, "encode_documents", lambda docs: [vec for _ in docs])
    monkeypatch.setattr(placements, "encode_query", lambda _: vec)
    catalog = Catalog.model_validate_json((ROOT / "examples/placements.json").read_text())
    assert placements.replace_catalog(catalog)["new_vectors"] == 3
    assert placements.replace_catalog(catalog)["new_vectors"] == 0
    candidate = Candidate(
        catalog="demo",
        program="BTECH",
        as_of=date(2026, 1, 1),
        interests="semantic search",
        skills=["Python", "sql"],
    )
    assert [r["id"] for r in placements.match_jobs(candidate)["jobs"]] == ["search", "frontend"]
    assert not placements.match_jobs(candidate.model_copy(update={"as_of": date(2028, 1, 1)}))[
        "jobs"
    ]
    changed = catalog.jobs[0].model_copy(update={"title": "New title"})

    def fail(docs):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(placements, "encode_documents", fail)
    with pytest.raises(RuntimeError, match="interrupted"):
        placements.replace_catalog(catalog.model_copy(update={"jobs": [changed]}))
    assert len(placements.match_jobs(candidate)["jobs"]) == 2
    placements.replace_catalog(catalog.model_copy(update={"jobs": [catalog.jobs[0]]}))
    assert len(placements.match_jobs(candidate)["jobs"]) == 1


def test_agent_placement_tool_uses_candidate_profile(monkeypatch):
    model_reply(monkeypatch, json.dumps({"tool": "placements", "query": "semantic search"}))

    def match(candidate):
        assert candidate.skills == ["python", "sql"]
        assert candidate.program == "BTECH"
        return {"jobs": [{"id": "search"}]}

    monkeypatch.setattr(agent, "match_jobs", match)
    turn = agent.AgentTurn(
        **PROFILE,
        question="Which internships match my interests?",
        catalog="demo",
        skills=["Python", "SQL"],
    )
    assert agent.run_turn(turn)["placements"]["jobs"] == [{"id": "search"}]
    assert "clarification" in agent.run_turn(turn.model_copy(update={"catalog": None}))
