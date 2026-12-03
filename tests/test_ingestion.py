import json
from pathlib import Path

import psycopg
import pytest
from pydantic import ValidationError

from regqa.db import connection
from regqa.ingest import ingest
from regqa.manifest import Manifest
from regqa.migrate import LATEST_VERSION, migrate

ROOT = Path(__file__).resolve().parents[1]


def fixture_manifest():
    return json.loads((ROOT / "examples/demo.json").read_text())


def write_manifest(tmp_path, data):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data))
    return path


def test_reingestion_does_not_duplicate_sources_or_rules(database):
    assert ingest(ROOT / "examples/demo.json")["unchanged"]
    with connection() as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM policy_rule WHERE corpus_id='demo'").fetchone()[
                "n"
            ]
            == 13
        )
        assert (
            conn.execute(
                "SELECT count(*) AS n FROM source_document WHERE corpus_id='demo'"
            ).fetchone()["n"]
            == 4
        )


def test_migrations_are_repeatable(database):
    migrate()
    with connection() as conn:
        assert (
            conn.execute("SELECT count(*) AS n FROM schema_migration").fetchone()["n"]
            == LATEST_VERSION
        )


def test_citation_must_exist_on_cited_page(database, tmp_path):
    data = fixture_manifest()
    data["rules"][0]["quote"] = "A completely invented threshold with no supporting evidence."
    with pytest.raises(ValueError, match="not present"):
        ingest(write_manifest(tmp_path, data))


def test_changed_reviewed_snapshot_requires_new_identity(database, tmp_path):
    data = fixture_manifest()
    data["rules"][0]["keywords"] += " changed"
    with pytest.raises(ValueError, match="different content"):
        ingest(write_manifest(tmp_path, data))


def test_failed_import_rolls_back_corpus_and_sources(database, tmp_path):
    data = fixture_manifest()
    data["corpus"]["id"] = "invalid-duplicate-source"
    with pytest.raises(psycopg.errors.UniqueViolation):
        ingest(write_manifest(tmp_path, data))
    with connection() as conn:
        assert not conn.execute(
            "SELECT 1 FROM corpus WHERE id='invalid-duplicate-source'"
        ).fetchone()


def test_same_scope_overlap_is_rejected_by_postgres(database):
    with pytest.raises(psycopg.errors.ExclusionViolation), connection() as conn:
        conn.execute("""INSERT INTO policy_rule
            (id,corpus_id,rule_key,title,source_id,page_number,quote,keywords,program,
             cohorts,validity,precision,reviewed_by,reviewed_on,effective_evidence)
            SELECT 'illegal-overlap',corpus_id,rule_key,title,source_id,page_number,quote,
                keywords,program,cohorts,validity,precision,reviewed_by,reviewed_on,
                effective_evidence FROM policy_rule WHERE id='demo-attendance-2020'""")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["rules"][0].update(cohort_to=1900),
        lambda d: d["rules"][0].update(effective_to="2019-01-01"),
        lambda d: d["rules"][0].update(effective_from=None),
        lambda d: d["rules"][1].update(supersedes=["demo-grading-2020"]),
        lambda d: d["rules"][1].update(supersedes=["demo-attendance-2023"]),
        lambda d: d["rules"][1].update(effective_from="2019-01-01"),
        lambda d: d["rules"][1].update(reviewed_by=None, reviewed_on=None),
        lambda d: d["rules"][0].update(reviewed_on=None),
        lambda d: d["sources"][0].update(url="javascript:alert(1)"),
        lambda d: d["corpus"].update(is_demo=False),
    ],
)
def test_invalid_scopes_and_unreviewed_edges_are_rejected(mutate):
    data = fixture_manifest()
    mutate(data)
    with pytest.raises(ValidationError):
        Manifest.model_validate(data)
