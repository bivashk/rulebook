"""Poll the institute listing; retain content-addressed observations for human review."""

import hashlib
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

import httpx

from regqa.db import connection
from regqa.ingest import _store

LISTING = "https://www.nitrkl.ac.in/FacultyStaff/CircularNotices/"


class CircularLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = set()

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href")
        if tag != "a" or not href:
            return
        url = urldefrag(urljoin(LISTING, href)).url
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.netloc == urlsplit(LISTING).netloc
            and parts.path.lower().startswith("/docs/circulars/")
            and parts.path.lower().endswith(".pdf")
        ):
            self.urls.add(url)


def read_bounded(client, url, limit):
    with client.stream("GET", url) as response:
        response.raise_for_status()
        content = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            content.extend(chunk)
            if len(content) > limit:
                raise ValueError(f"Download size limit exceeded for {url}")
    return bytes(content)


def scan_circulars():
    added = []
    failed = []
    with httpx.Client(timeout=20, headers={"User-Agent": "Rulebook circular monitor"}) as client:
        links = CircularLinks()
        links.feed(read_bounded(client, LISTING, 4_000_000).decode("utf-8", errors="replace"))
        if not links.urls:
            raise ValueError("No institute circular PDFs found. Check the listing layout.")
        for url in sorted(links.urls):
            try:
                payload = read_bounded(client, url, 25 * 1024 * 1024)
                if not payload.startswith(b"%PDF-"):
                    raise ValueError("Expected a PDF")
                digest = hashlib.sha256(payload).hexdigest()
                path = _store(payload, digest)
                with connection() as conn:
                    row = conn.execute(
                        """INSERT INTO circular_observation(url,sha256,stored_path)
                        VALUES (%s,%s,%s) ON CONFLICT DO NOTHING RETURNING url,sha256""",
                        (url, digest, str(path.resolve())),
                    ).fetchone()
                if row:
                    added.append(row)
            except (httpx.HTTPError, ValueError) as exc:
                failed.append({"url": url, "error": str(exc)})
    return {"observed": len(links.urls), "new_for_review": added, "failed": failed}
