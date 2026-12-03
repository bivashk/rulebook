"""Atomic, repeatable ingestion of curated manifests and content-addressed PDFs."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

import httpx
from psycopg.types.range import Range

from regqa.chunking import chunks
from regqa.config import get_settings
from regqa.db import connection
from regqa.extract.text import Page, extract_pages
from regqa.manifest import Manifest


def normalized(text: str) -> str:
    return " ".join(text.split())


def _pdf_bytes(source, base: Path) -> bytes:
    if source.path:
        payload = (base / source.path).read_bytes()
    else:
        with httpx.Client(timeout=45, follow_redirects=True) as client:
            with client.stream("GET", source.url, headers={"User-Agent": "Rulebook/0.2"}) as res:
                res.raise_for_status()
                parts = []
                size = 0
                for part in res.iter_bytes():
                    size += len(part)
                    if size > 25 * 1024 * 1024:
                        raise ValueError("PDF exceeds the 25 MB download limit")
                    parts.append(part)
                payload = b"".join(parts)
    if len(payload) > 25 * 1024 * 1024 or not payload.startswith(b"%PDF-"):
        raise ValueError("Source is not a PDF or exceeds 25 MB")
    if hashlib.sha256(payload).hexdigest() != source.sha256:
        raise ValueError(f"PDF hash changed for {source.id}; review and pin the new version")
    return payload


def _store(payload: bytes, digest: str) -> Path:
    target = get_settings().raw_data_dir / digest[:2] / f"{digest}.pdf"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Stored PDF failed its integrity check: {digest}")
        return target
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            name = stream.name
            stream.write(payload)
        os.replace(name, target)
    finally:
        if name and os.path.exists(name):
            os.unlink(name)
    return target


def ingest(path: Path, *, allow_ocr: bool = False) -> dict:
    manifest = Manifest.model_validate_json(path.read_text())
    prepared = {}
    for source in manifest.sources:
        if manifest.corpus.is_demo:
            pages = [Page(p.page_number, p.text, "fixture") for p in source.pages]
            prepared[source.id] = (pages, None, None)
        else:
            target = get_settings().raw_data_dir / source.sha256[:2] / f"{source.sha256}.pdf"
            payload = target.read_bytes() if target.exists() else _pdf_bytes(source, path.parent)
            if hashlib.sha256(payload).hexdigest() != source.sha256:
                raise ValueError("Cached source failed its integrity check")
            target = _store(payload, source.sha256)
            prepared[source.id] = (extract_pages(target, allow_ocr=allow_ocr), target, len(payload))
    for rule in manifest.rules:
        pages = {p.page_number: p for p in prepared[rule.source_id][0]}
        if rule.page_number not in pages:
            raise ValueError(f"Rule {rule.id} cites a nonexistent page")
        if normalized(rule.quote) not in normalized(pages[rule.page_number].text):
            raise ValueError(f"Rule {rule.id} quote is not present on its cited page")

    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(726553002)")
        # A corpus is one atomic reviewed snapshot. Re-importing identical input
        # is free; edits require a new corpus id, preserving provenance/history.
        digest = hashlib.sha256(
            json.dumps(manifest.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()
        existing = conn.execute(
            "SELECT digest FROM corpus_manifest WHERE corpus_id=%s", (manifest.corpus.id,)
        ).fetchone()
        if existing:
            if existing["digest"] != digest:
                raise ValueError(
                    "Corpus already imported with different content; use a new corpus id"
                )
            return {"corpus": manifest.corpus.id, "unchanged": True}
        conn.execute(
            "INSERT INTO corpus VALUES (%s,%s,%s,%s)",
            (
                manifest.corpus.id,
                manifest.corpus.title,
                manifest.corpus.is_demo,
                manifest.corpus.coverage_note,
            ),
        )
        for source in manifest.sources:
            pages, target, size = prepared[source.id]
            if target:
                conn.execute(
                    """INSERT INTO raw_document (sha256,byte_size,stored_path) VALUES (%s,%s,%s)
                    ON CONFLICT (sha256) DO NOTHING""",
                    (source.sha256, size, str(target.resolve())),
                )
            conn.execute(
                """INSERT INTO source_document
                (id,corpus_id,title,url,sha256,issued_on) VALUES (%s,%s,%s,%s,%s,%s)""",
                (
                    source.id,
                    manifest.corpus.id,
                    source.title,
                    source.url,
                    source.sha256,
                    source.issued_on,
                ),
            )
            ordinal = 0
            for page in pages:
                conn.execute(
                    "INSERT INTO document_page VALUES (%s,%s,%s,%s,%s)",
                    (source.id, page.page_number, page.text, page.source, page.ocr_confidence),
                )
                for heading, text in chunks(page.text):
                    conn.execute(
                        """INSERT INTO passage (source_id,page_number,ordinal,heading,text)
                        VALUES (%s,%s,%s,%s,%s)""",
                        (source.id, page.page_number, ordinal, heading, text),
                    )
                    ordinal += 1
        for rule in manifest.rules:
            conn.execute(
                """INSERT INTO policy_rule
                (id,corpus_id,rule_key,title,source_id,page_number,quote,keywords,program,
                 cohorts,validity,precision,reviewed_by,reviewed_on,effective_evidence)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    rule.id,
                    manifest.corpus.id,
                    rule.rule_key,
                    rule.title,
                    rule.source_id,
                    rule.page_number,
                    normalized(rule.quote),
                    rule.keywords,
                    rule.program,
                    Range(rule.cohort_from, rule.cohort_to, "[)"),
                    Range(rule.effective_from, rule.effective_to, "[)"),
                    rule.precision,
                    rule.reviewed_by,
                    rule.reviewed_on,
                    rule.effective_evidence,
                ),
            )
        for rule in manifest.rules:
            for old in rule.supersedes:
                conn.execute("INSERT INTO amendment VALUES (%s,%s)", (rule.id, old))
        conn.execute("INSERT INTO corpus_manifest VALUES (%s,%s)", (manifest.corpus.id, digest))
    return {
        "corpus": manifest.corpus.id,
        "sources": len(manifest.sources),
        "rules": len(manifest.rules),
        "unchanged": False,
    }
