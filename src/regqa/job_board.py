"""Refresh a public Greenhouse board using its complete published job listing."""

import html
import json
import re
from datetime import UTC, datetime
from html.parser import HTMLParser

import httpx

from regqa.db import connection, publication_transaction
from regqa.placements import Catalog, Job, replace_catalog
from regqa.updates import read_bounded

SKILLS = (
    "python",
    "sql",
    "postgresql",
    "typescript",
    "javascript",
    "css",
    "java",
    "docker",
    "go",
    "rust",
    "react",
    "fastapi",
    "pytorch",
    "embeddings",
    "kubernetes",
    "c++",
)


class Description(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data.strip())


def board_catalog(board, payload, observed):
    entries = payload["jobs"]
    if len(entries) != payload["meta"]["total"]:
        raise ValueError("Incomplete board response")
    jobs = []
    for entry in entries:
        parser = Description()
        parser.feed(html.unescape(entry["content"]))
        description = " ".join(" ".join(parser.parts).split())
        skills = [
            s for s in SKILLS if re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", description, re.I)
        ]
        jobs.append(
            Job(
                id=str(entry["id"]),
                title=entry["title"],
                description=description[:2000],
                skills=skills,
                programs=["ALL"],
                opens=observed,
                closes=None,
                url=entry["absolute_url"],
            )
        )
    return Catalog(catalog=f"gh-{board}", jobs=jobs)


def refresh_board(board):
    if not re.fullmatch(r"[a-z0-9-]{1,90}", board):
        raise ValueError("Invalid board token")
    url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
    with publication_transaction(), connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,17))", (f"gh-{board}",))
        with httpx.Client(timeout=30) as client:
            raw = read_bounded(client, url, 32 * 1024 * 1024)
        catalog = board_catalog(board, json.loads(raw), datetime.now(UTC).date())
        return replace_catalog(catalog, preserve_first_seen=True)
