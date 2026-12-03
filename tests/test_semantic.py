"""Vector SQL tests use controlled vectors; opt-in tests use actual MiniLM weights."""

import hashlib
import json
import os
from datetime import date
from pathlib import Path
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.documents import Document

from regqa.api import app
from regqa.config import get_settings
from regqa.db import connection
from regqa.embeddings import (
    DIMENSIONS,
    MODEL_ID,
    SemanticUnavailable,
    checked_vectors,
    embed_pending,
    encode_documents,
    encode_query,
    index_status,
)
from regqa.ingest import ingest
from regqa.retrieval import RulebookRetriever
from regqa.search import Question, answer

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def vector_corpus(database, tmp_path):
    data = json.loads((ROOT / "examples/demo.json").read_text())
    prefix = "vector-" + uuid4().hex[:8] + "-"
    data["corpus"]["id"] = prefix + "corpus"
    data["sources"] = data["sources"][:2]
    data["rules"] = data["rules"][:2]
    for source in data["sources"]:
        source["id"] = prefix + source["id"]
    for rule in data["rules"]:
        rule["id"] = prefix + rule["id"]
        rule["source_id"] = prefix + rule["source_id"]
        rule["supersedes"] = [prefix + old for old in rule.get("supersedes", [])]
    path = tmp_path / "vector.json"
    path.write_text(json.dumps(data))
    ingest(path)
    return data


def unit_vector():
    vector = np.zeros(DIMENSIONS, dtype=np.float32)
    vector[0] = 1
    return vector


def controlled_vectors(texts):
    vectors = np.tile(unit_vector(), (len(texts), 1))
    for index, text in enumerate(texts):
        if "75%" in text:
            vectors[index, 0] = 0.8
            vectors[index, 1] = 0.6
    return vectors


@pytest.fixture
def controlled_index(vector_corpus, monkeypatch):
    monkeypatch.setattr("regqa.embeddings.encode_documents", controlled_vectors)
    monkeypatch.setattr("regqa.retrieval.encode_query", lambda text: unit_vector())
    embed_pending(vector_corpus["corpus"]["id"], batch_size=2)
    return vector_corpus


def question(data, **kwargs):
    return Question(
        question="Attendance requirement",
        corpus=data["corpus"]["id"],
        program="BTECH",
        admission_year=2022,
        as_of="2024-10-01",
        retrieval="semantic",
        **kwargs,
    )


@pytest.mark.parametrize(
    "bad",
    [
        [[1] * 10],
        [[float("nan")] * DIMENSIONS],
        [[0] * DIMENSIONS],
    ],
)
def test_embedding_dimensions_finiteness_and_normalization_are_enforced(bad):
    with pytest.raises(ValueError):
        checked_vectors(bad, 1)


def test_missing_vector_index_is_explicit(vector_corpus):
    corpus = vector_corpus["corpus"]["id"]
    with pytest.raises(SemanticUnavailable, match="index incomplete"):
        answer(question(vector_corpus))
    result = answer(question(vector_corpus).model_copy(update={"retrieval": "hybrid"}))
    assert result["retrieval"]["used"] == "lexical"
    assert result["retrieval"]["fallback_reason"]
    assert not index_status(corpus)["complete"]


def test_api_returns_503_for_unbuilt_semantic_index(vector_corpus):
    payload = question(vector_corpus).model_dump(mode="json")
    response = TestClient(app).post("/api/ask", json=payload)
    assert response.status_code == 503
    assert "index incomplete" in response.json()["detail"]


def test_indexing_is_incremental_and_records_actual_vector_dimensions(controlled_index):
    corpus = controlled_index["corpus"]["id"]
    status = index_status(corpus)
    assert status["complete"]
    assert status["rules"] == {"total": 2, "indexed": 2}
    assert embed_pending(corpus)["embedded"] == {"rules": 0, "passages": 0}
    with connection() as conn:
        row = conn.execute(
            """SELECT vector_dims(e.embedding) AS dimensions,e.content_hash
            FROM rule_embedding e JOIN policy_rule r ON r.id=e.rule_id
            WHERE r.corpus_id=%s LIMIT 1""",
            (corpus,),
        ).fetchone()
    assert row["dimensions"] == 384
    assert len(row["content_hash"]) == 64


def test_filtering_happens_before_vector_top_k(controlled_index, monkeypatch):
    # The future/amended rule has similarity 1.0; the old eligible rule has .8.
    # With top-k=1, post-filtering would lose the only correct historical hit.
    monkeypatch.setattr(get_settings(), "retrieval_k", 1)
    q = question(controlled_index).model_copy(
        update={"as_of": date(2021, 10, 1), "admission_year": 2020}
    )
    result = answer(q)
    assert result["status"] == "answered"
    assert result["answers"][0]["id"] == controlled_index["rules"][0]["id"]
    assert result["retrieval"]["used"] == "semantic"


def test_cohort_filtering_excludes_semantically_closest_amendment(controlled_index):
    result = answer(question(controlled_index).model_copy(update={"admission_year": 2020}))
    assert result["answers"][0]["id"] == controlled_index["rules"][0]["id"]


def test_semantic_hit_still_runs_amendment_resolution(controlled_index):
    result = answer(question(controlled_index))
    assert result["answers"][0]["id"] == controlled_index["rules"][1]["id"]
    assert result["superseded"][0]["id"] == controlled_index["rules"][0]["id"]
    assert result["retrieval"]["selected_channels"] == ["semantic"]


def test_weak_semantic_matches_do_not_produce_an_answer(controlled_index, monkeypatch):
    vector = np.zeros(DIMENSIONS, dtype=np.float32)
    vector[2] = 1
    monkeypatch.setattr("regqa.retrieval.encode_query", lambda text: vector)
    result = answer(question(controlled_index))
    assert result["status"] == "insufficient_evidence"
    assert not result["answers"]


def test_ambiguous_semantic_topics_abstain(controlled_index):
    new_id = controlled_index["rules"][1]["id"]
    with connection() as conn:
        conn.execute(
            """INSERT INTO policy_rule
            (id,corpus_id,rule_key,title,source_id,page_number,quote,keywords,program,
             cohorts,validity,precision,reviewed_by,reviewed_on,effective_evidence)
            SELECT id || '-other',corpus_id,rule_key || '.other',title,source_id,page_number,
                quote,keywords,program,cohorts,validity,precision,reviewed_by,reviewed_on,
                effective_evidence FROM policy_rule WHERE id=%s""",
            (new_id,),
        )
    embed_pending(controlled_index["corpus"]["id"])
    result = answer(question(controlled_index))
    assert result["status"] == "insufficient_evidence"
    assert not result["answers"]


def test_langchain_documents_and_pipeline_callbacks_are_real(controlled_index):
    class Recorder(BaseCallbackHandler):
        def __init__(self):
            self.names = []

        def on_chain_start(self, serialized, inputs, **kwargs):
            self.names.append(kwargs.get("name"))

    recorder = Recorder()
    q = question(controlled_index)
    retriever = RulebookRetriever(
        **{k: getattr(q, k) for k in ("corpus", "program", "admission_year", "as_of")},
        mode="hybrid",
    )
    docs = retriever.invoke(q.question, config={"callbacks": [recorder]})
    assert all(isinstance(doc, Document) for doc in docs)
    assert "scoped_pgvector_retrieval" in recorder.names
    assert "reciprocal_rank_fusion" in recorder.names
    assert set(docs[0].metadata["channels"]) == {"lexical", "semantic"}


def test_stale_embeddings_are_detected_and_rebuilt(controlled_index):
    corpus = controlled_index["corpus"]["id"]
    rule = controlled_index["rules"][0]
    with connection() as conn:
        conn.execute("UPDATE policy_rule SET title=title || ' revised' WHERE id=%s", (rule["id"],))
    assert not index_status(corpus)["complete"]
    result = embed_pending(corpus)
    assert result["embedded"] == {"rules": 1, "passages": 0}
    assert result["index"]["complete"]
    with connection() as conn:
        row = conn.execute(
            "SELECT content_hash FROM rule_embedding WHERE rule_id=%s AND model_id=%s",
            (rule["id"], MODEL_ID),
        ).fetchone()
    expected = hashlib.sha256((rule["title"] + " revised\n" + rule["quote"]).encode()).hexdigest()
    assert row["content_hash"] == expected


def test_interrupted_embedding_run_resumes_without_duplicate_vectors(vector_corpus, monkeypatch):
    corpus = vector_corpus["corpus"]["id"]
    calls = 0

    def interrupt(texts):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("simulated interruption")
        return controlled_vectors(texts)

    monkeypatch.setattr("regqa.embeddings.encode_documents", interrupt)
    with pytest.raises(RuntimeError, match="interruption"):
        embed_pending(corpus, batch_size=1)
    assert index_status(corpus)["rules"]["indexed"] == 1
    monkeypatch.setattr("regqa.embeddings.encode_documents", controlled_vectors)
    result = embed_pending(corpus, batch_size=1)
    assert result["embedded"]["rules"] == 1
    assert result["index"]["complete"]


@pytest.mark.skipif(os.environ.get("RUN_MODEL_TESTS") != "1", reason="Set RUN_MODEL_TESTS=1")
def test_actual_sentence_transformer_and_pgvector_end_to_end(vector_corpus):
    vectors = encode_documents(["Attendance requirement", "Campus bus timetable"])
    assert vectors.shape == (2, 384)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-3)
    query = encode_query("How often must I attend class?")
    assert float(query @ vectors[0]) > float(query @ vectors[1])
    status = embed_pending(vector_corpus["corpus"]["id"])
    assert status["index"]["complete"]
    result = answer(question(vector_corpus).model_copy(update={"retrieval": "hybrid"}))
    assert result["answers"][0]["id"] == vector_corpus["rules"][1]["id"]
    assert result["retrieval"]["used"] == "hybrid"
    assert result["retrieval"]["semantic_candidate_count"] > 0
    paraphrase = question(vector_corpus).model_copy(
        update={
            "question": "How many lectures am I permitted to miss?",
            "retrieval": "hybrid",
        }
    )
    result = answer(paraphrase)
    assert result["answers"][0]["id"] == vector_corpus["rules"][1]["id"]
    assert result["retrieval"]["selected_channels"] == ["semantic"]
    lexical = answer(paraphrase.model_copy(update={"retrieval": "lexical"}))
    assert lexical["status"] == "insufficient_evidence"
