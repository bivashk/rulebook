"""Checksummed SQL migrations, serialized across concurrent startups."""

import hashlib
from importlib.resources import files

from regqa.db import connection

LATEST_VERSION = 4


def migrate():
    package = files("regqa")
    migrations = [(1, package.joinpath("schema.sql"))]
    migrations.extend(
        (int(p.name.split("_")[0]), p)
        for p in package.joinpath("migrations").iterdir()
        if p.name.endswith(".sql")
    )
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(726553001)")
        conn.execute("""CREATE TABLE IF NOT EXISTS schema_migration (
            version integer PRIMARY KEY, checksum text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT now())""")
        for version, path in sorted(migrations):
            sql = path.read_text()
            digest = hashlib.sha256(sql.encode()).hexdigest()
            row = conn.execute(
                "SELECT checksum FROM schema_migration WHERE version=%s", (version,)
            ).fetchone()
            if row:
                if row["checksum"] != digest:
                    raise RuntimeError("Applied migration changed; add a new migration instead.")
                continue
            conn.execute(sql)
            conn.execute("INSERT INTO schema_migration VALUES (%s, %s, now())", (version, digest))


if __name__ == "__main__":
    migrate()
