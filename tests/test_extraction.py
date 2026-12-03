import hashlib
import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from regqa.api import app
from regqa.chunking import chunks
from regqa.db import connection
from regqa.extract.text import extract_pages
from regqa.ingest import ingest


def pdf(path):
    with pymupdf.open() as doc:
        for text in (
            "Attendance requirement: attend all scheduled classes.",
            "Registration deadline: seven calendar days after commencement.",
        ):
            page = doc.new_page()
            page.insert_text((50, 70), text)
        doc.save(path)
    return path


def test_pdf_page_provenance_is_preserved(tmp_path):
    pages = extract_pages(pdf(tmp_path / "source.pdf"))
    assert [p.page_number for p in pages] == [1, 2]
    assert all(p.source == "text_layer" for p in pages)
    assert "seven calendar days" in pages[1].text


def test_blank_page_is_explicitly_empty(tmp_path):
    path = tmp_path / "blank.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path)
    assert extract_pages(path)[0].source == "empty"


def test_corrupt_pdf_is_not_silently_indexed(tmp_path):
    path = tmp_path / "corrupt.pdf"
    path.write_text("%PDF-corrupt")
    with pytest.raises(pymupdf.FileDataError):
        extract_pages(path)


def test_chunks_preserve_clauses_and_bound_lengths():
    text = (
        "6.1 Attendance\nAttend every class.\n6.2 Medical leave\n"
        + "Medical leave requires approval. " * 200
    )
    parts = list(chunks(text))
    assert parts[0][0].startswith("6.1")
    assert parts[1][0].startswith("6.2")
    assert all(len(body) <= 1600 for _, body in parts)
    assert "Medical leave" in parts[-1][1]
    assert list(chunks("   ")) == []


def test_pdf_ingestion_checks_hash_and_preserves_original(database, tmp_path):
    path = pdf(tmp_path / "official-test.pdf")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    data = {
        "corpus": {
            "id": "pdf-test",
            "title": "PDF integration test",
            "is_demo": False,
            "coverage_note": "Generated test PDF, not a real institute document.",
        },
        "sources": [
            {
                "id": "pdf-test-source",
                "title": "Generated PDF integration test",
                "url": "https://example.org/test.pdf",
                "path": str(path),
                "sha256": digest,
            }
        ],
        "rules": [],
    }
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps(data))
    assert not ingest(manifest)["unchanged"]
    assert ingest(manifest)["unchanged"]
    with connection() as conn:
        row = conn.execute("SELECT * FROM raw_document WHERE sha256=%s", (digest,)).fetchone()
        assert Path(row["stored_path"]).read_bytes() == path.read_bytes()
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM document_page WHERE source_id='pdf-test-source'"
            ).fetchone()["n"]
            == 2
        )
    client = TestClient(app)
    response = client.get("/api/sources/pdf-test-source/pdf")
    assert response.status_code == 200
    assert response.content == path.read_bytes()
    stored = Path(row["stored_path"])
    original = stored.read_bytes()
    try:
        stored.write_bytes(b"corrupt")
        assert client.get("/api/sources/pdf-test-source/pdf").status_code == 409
    finally:
        stored.write_bytes(original)


def test_hash_mismatch_aborts_before_database_write(database, tmp_path):
    path = pdf(tmp_path / "wrong-hash.pdf")
    data = {
        "corpus": {
            "id": "bad-hash",
            "title": "Bad hash",
            "is_demo": False,
            "coverage_note": "Generated test PDF with deliberately invalid checksum.",
        },
        "sources": [
            {
                "id": "bad-hash-source",
                "title": "Hash test",
                "url": "https://example.org/test.pdf",
                "path": str(path),
                "sha256": "0" * 64,
            }
        ],
    }
    manifest = tmp_path / "bad.json"
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="hash changed"):
        ingest(manifest)
