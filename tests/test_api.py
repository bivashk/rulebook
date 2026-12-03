from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from regqa.api import app


@pytest.fixture
def client(database):
    # Session-scoped DB fixture owns pool cleanup; avoid a lifespan shutdown
    # between requests so this client also exercises pool reuse.
    return TestClient(app)


def question(**updates):
    return {
        "question": "Attendance requirement",
        "corpus": "demo",
        "program": "BTECH",
        "admission_year": 2022,
        "as_of": "2024-10-01",
        **updates,
    }


def test_health_is_independent_of_database():
    response = TestClient(app).get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_full_lookup_and_source_page(client):
    assert client.get("/readyz").status_code == 200
    response = client.post("/api/ask", json=question())
    assert response.status_code == 200
    body = response.json()
    assert body["answers"][0]["id"] == "demo-attendance-2023"
    assert response.headers["x-request-id"] == body["request_id"]
    assert client.get(body["answers"][0]["local_url"]).status_code == 200
    assert "80%" in client.get(body["answers"][0]["local_url"]).text


def test_history_includes_all_recorded_versions(client):
    body = client.get(
        "/api/history", params={"corpus": "demo", "rule_key": "attendance.threshold"}
    ).json()
    assert {r["id"] for r in body} == {
        "demo-attendance-2020",
        "demo-attendance-2023",
        "demo-attendance-2025",
    }


@pytest.mark.parametrize(
    "updates",
    [
        {"question": ""},
        {"question": "x" * 501},
        {"admission_year": 2030},
        {"admission_year": 1800},
        {"program": "ALL"},
        {"as_of": "not-a-date"},
        {"program": "';DROP TABLE corpus;--"},
        {"unexpected": True},
    ],
)
def test_invalid_requests_return_actionable_validation(client, updates):
    assert client.post("/api/ask", json=question(**updates)).status_code == 422


def test_unknown_collection_is_not_silently_substituted(client):
    assert client.post("/api/ask", json=question(corpus="nonexistent")).status_code == 404


def test_feedback_requires_real_result_and_is_idempotent(client):
    body = client.post("/api/ask", json=question()).json()
    feedback = {"request_id": body["request_id"], "category": "helpful"}
    assert client.post("/api/feedback", json=feedback).status_code == 201
    assert client.post("/api/feedback", json=feedback).status_code == 409
    assert (
        client.post("/api/feedback", json={**feedback, "request_id": str(uuid4())}).status_code
        == 404
    )


def test_source_pages_are_escaped(client):
    assert client.get("/source/missing?page=1").status_code == 404
    assert client.get("/source/demo-regulations-2020?page=0").status_code == 422
    assert client.get("/api/sources/demo-regulations-2020/pdf").status_code == 404


def test_frontend_and_static_assets_are_served(client):
    response = client.get("/")
    assert response.status_code == 200
    assert 'id="search-form"' in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200
    docs = client.get("/docs")
    assert docs.status_code == 200
    assert "content-security-policy" not in docs.headers
    assert client.get("/openapi.json").status_code == 200
