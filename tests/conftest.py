import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from regqa.config import get_settings
from regqa.db import close_pool
from regqa.ingest import ingest
from regqa.migrate import migrate

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database(tmp_path_factory):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to run PostgreSQL integration tests")
    schema = "test_" + uuid4().hex
    old_url = os.environ.get("DATABASE_URL")
    old_raw = os.environ.get("RAW_DATA_DIR")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
    close_pool()
    os.environ["DATABASE_URL"] = make_conninfo(url, options=f"-csearch_path={schema},public")
    os.environ["RAW_DATA_DIR"] = str(tmp_path_factory.mktemp("raw"))
    get_settings.cache_clear()
    try:
        migrate()
        ingest(ROOT / "examples/demo.json")
        yield
    finally:
        close_pool()
        get_settings.cache_clear()
        if old_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old_url
        if old_raw is None:
            os.environ.pop("RAW_DATA_DIR", None)
        else:
            os.environ["RAW_DATA_DIR"] = old_raw
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
