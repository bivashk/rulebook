"""Pinned local SentenceTransformer through LangChain's Embeddings interface."""

import hashlib
from functools import lru_cache
from threading import Lock

import numpy as np
from langchain_huggingface import HuggingFaceEmbeddings
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg import sql

from regqa.config import get_settings
from regqa.db import connection

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
DIMENSIONS = 384
MODEL_ID = hashlib.sha256(f"{MODEL_NAME}@{MODEL_REVISION}:384:normalized".encode()).hexdigest()
_model_lock = Lock()
_encode_lock = Lock()


class SemanticUnavailable(RuntimeError):
    pass


def download_model() -> str:
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    required = [
        "config.json",
        "config_sentence_transformers.json",
        "modules.json",
        "sentence_bert_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "special_tokens_map.json",
        "vocab.txt",
        "model.safetensors",
        "1_Pooling/config.json",
    ]
    kwargs = dict(
        repo_id=MODEL_NAME,
        revision=MODEL_REVISION,
        cache_dir=str(get_settings().model_cache_dir),
        allow_patterns=required,
    )
    try:
        cached = snapshot_download(**kwargs, local_files_only=True)
        from pathlib import Path

        if all((Path(cached) / name).is_file() for name in required):
            return cached
    except LocalEntryNotFoundError:
        pass
    return snapshot_download(
        **kwargs,
    )


@lru_cache(maxsize=1)
def _load_embeddings() -> HuggingFaceEmbeddings:
    import torch

    torch.set_num_threads(2)
    try:
        return HuggingFaceEmbeddings(
            model_name=MODEL_NAME,
            cache_folder=str(get_settings().model_cache_dir),
            model_kwargs={
                "revision": MODEL_REVISION,
                "local_files_only": True,
                "trust_remote_code": False,
                "device": "cpu",
                "model_kwargs": {"use_safetensors": True},
            },
            encode_kwargs={"normalize_embeddings": True, "batch_size": 32},
            show_progress=False,
        )
    except (OSError, ValueError) as exc:
        raise SemanticUnavailable(
            "Local embedding model unavailable. Run 'rulebook download-model' first."
        ) from exc


def get_embeddings() -> HuggingFaceEmbeddings:
    with _model_lock:
        return _load_embeddings()


def checked_vectors(values, expected_count: int) -> np.ndarray:
    array = np.asarray(values, dtype=np.float32)
    if array.shape != (expected_count, DIMENSIONS) or not np.isfinite(array).all():
        raise ValueError("Embedding output has invalid dimensions or non-finite values")
    if not np.allclose(np.linalg.norm(array, axis=1), 1, atol=1e-3):
        raise ValueError("Embedding vectors must be normalized")
    return array


def encode_documents(texts: list[str]) -> np.ndarray:
    with _encode_lock:
        return checked_vectors(get_embeddings().embed_documents(texts), len(texts))


def encode_query(text: str) -> np.ndarray:
    with _encode_lock:
        return checked_vectors([get_embeddings().embed_query(text)], 1)[0]


def index_status(corpus: str | None = None) -> dict:
    counts = {}
    with connection() as conn:
        for kind, table, key, parent, expr in (
            (
                "rules",
                "rule_embedding",
                "rule_id",
                "policy_rule",
                "p.title || E'\\n' || p.quote",
            ),
            ("passages", "passage_embedding", "passage_id", "passage", "p.text"),
        ):
            join = "" if parent == "policy_rule" else "JOIN source_document d ON d.id=p.source_id"
            scope = "p.corpus_id" if parent == "policy_rule" else "d.corpus_id"
            row = conn.execute(
                sql.SQL("""SELECT count(*) AS total, count(e.{key}) FILTER (
                    WHERE e.content_hash=encode(sha256(convert_to({expr},'UTF8')),'hex')
                    ) AS indexed FROM {parent} p {join}
                    LEFT JOIN {table} e ON e.{key}=p.id AND e.model_id=%s
                    WHERE (%s::text IS NULL OR {scope}=%s)""").format(
                    key=sql.Identifier(key),
                    expr=sql.SQL(expr),
                    parent=sql.Identifier(parent),
                    join=sql.SQL(join),
                    table=sql.Identifier(table),
                    scope=sql.SQL(scope),
                ),
                (MODEL_ID, corpus, corpus),
            ).fetchone()
            counts[kind] = row
    counts["complete"] = all(row["total"] == row["indexed"] for row in counts.values())
    counts["model"] = MODEL_NAME
    counts["revision"] = MODEL_REVISION
    return counts


def embed_pending(corpus: str | None = None, *, batch_size: int = 32, reuse: bool = False) -> dict:
    if not 1 <= batch_size <= 128:
        raise ValueError("Batch size must be between 1 and 128")
    counts = {"rules": 0, "passages": 0}
    with connection() as conn:
        if corpus and not conn.execute("SELECT 1 FROM corpus WHERE id=%s", (corpus,)).fetchone():
            raise LookupError("Unknown corpus")
        conn.execute(
            """INSERT INTO embedding_model VALUES (%s,%s,%s,%s,true)
            ON CONFLICT (id) DO NOTHING""",
            (MODEL_ID, MODEL_NAME, MODEL_REVISION, DIMENSIONS),
        )
    for kind, table, key, parent, expr in (
        (
            "rules",
            "rule_embedding",
            "rule_id",
            "policy_rule",
            "p.title || E'\\n' || p.quote",
        ),
        ("passages", "passage_embedding", "passage_id", "passage", "p.text"),
    ):
        join = "" if parent == "policy_rule" else "JOIN source_document d ON d.id=p.source_id"
        scope = "p.corpus_id" if parent == "policy_rule" else "d.corpus_id"
        while True:
            with connection() as conn:
                rows = conn.execute(
                    sql.SQL("""SELECT p.id,{expr} AS text,
                    encode(sha256(convert_to({expr},'UTF8')),'hex') AS content_hash
                    FROM {parent} p {join} LEFT JOIN {table} e
                    ON e.{key}=p.id AND e.model_id=%s
                    WHERE (%s::text IS NULL OR {scope}=%s)
                    AND e.content_hash IS DISTINCT FROM
                        encode(sha256(convert_to({expr},'UTF8')),'hex')
                    ORDER BY p.id LIMIT %s""").format(
                        expr=sql.SQL(expr),
                        parent=sql.Identifier(parent),
                        join=sql.SQL(join),
                        table=sql.Identifier(table),
                        key=sql.Identifier(key),
                        scope=sql.SQL(scope),
                    ),
                    (MODEL_ID, corpus, corpus, batch_size),
                ).fetchall()
            if not rows:
                break
            # No database connection or transaction is held during model inference.
            if reuse:
                with connection() as conn:
                    register_vector(conn)
                    cached = conn.execute(
                        sql.SQL(
                            "SELECT DISTINCT ON (content_hash) content_hash,embedding FROM {} "
                            "WHERE model_id=%s AND content_hash=ANY(%s)"
                        ).format(sql.Identifier(table)),
                        (MODEL_ID, [r["content_hash"] for r in rows]),
                    )
                    by_hash = {r["content_hash"]: r["embedding"] for r in cached}
                missing = {
                    r["content_hash"]: r["text"] for r in rows if r["content_hash"] not in by_hash
                }
                if missing:
                    by_hash.update(
                        zip(
                            missing,
                            encode_documents(list(missing.values())),
                            strict=True,
                        )
                    )
                vectors = [by_hash[r["content_hash"]] for r in rows]
            else:
                vectors = encode_documents([r["text"] for r in rows])
            with connection() as conn:
                register_vector(conn)
                for row, vector in zip(rows, vectors, strict=True):
                    conn.execute(
                        sql.SQL("""INSERT INTO {table}
                        (model_id,{key},content_hash,embedding) VALUES (%s,%s,%s,%s)
                        ON CONFLICT (model_id,{key}) DO UPDATE SET
                        content_hash=EXCLUDED.content_hash,embedding=EXCLUDED.embedding,
                        embedded_at=now()""").format(
                            table=sql.Identifier(table), key=sql.Identifier(key)
                        ),
                        (MODEL_ID, row["id"], row["content_hash"], Vector(vector)),
                    )
            counts[kind] += len(rows)
    return {"embedded": counts, "index": index_status(corpus)}
