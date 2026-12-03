"""LangChain retrieval pipeline: lexical + filtered pgvector search + rank fusion."""

from datetime import date
from typing import Literal

from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableLambda, RunnableParallel
from langsmith import tracing_context
from pgvector import Vector
from pgvector.psycopg import register_vector
from pydantic import PrivateAttr

from regqa.config import get_settings
from regqa.db import connection
from regqa.embeddings import MODEL_ID, SemanticUnavailable, encode_query, index_status
from regqa.lexical import query_lexemes

_SELECT = """r.*,d.title AS source_title,d.url,d.sha256,d.issued_on,
    p.text_source,p.ocr_confidence"""
_JOINS = """JOIN source_document d ON d.id=r.source_id JOIN document_page p
    ON p.source_id=r.source_id AND p.page_number=r.page_number"""


class RulebookRetriever(BaseRetriever):
    """Context-bound retriever; applicability is SQL input, never a later top-k filter."""

    corpus: str
    program: str
    admission_year: int
    as_of: date
    mode: Literal["lexical", "semantic", "hybrid"] = "hybrid"
    baseline: bool = False
    _diagnostics: dict = PrivateAttr(default_factory=dict)

    @property
    def diagnostics(self) -> dict:
        return dict(self._diagnostics)

    def invoke(self, input: str, config=None, **kwargs) -> list[Document]:
        with tracing_context(enabled=False):
            return super().invoke(input, config=config, **kwargs)

    async def ainvoke(self, input: str, config=None, **kwargs) -> list[Document]:
        with tracing_context(enabled=False):
            return await super().ainvoke(input, config=config, **kwargs)

    def scope(self) -> tuple[str, list]:
        if self.baseline:
            return "", []
        return (
            """AND (r.program='ALL' OR r.program=%s) AND r.cohorts @> %s::integer
            AND (r.precision <> 'exact' OR r.validity @> %s::date)""",
            [self.program, self.admission_year, self.as_of],
        )

    def _prepare(self, query: str) -> dict:
        used = self.mode
        self._diagnostics = {"requested": self.mode, "used": used}
        vector = None
        if self.mode != "lexical":
            status = index_status(self.corpus)
            self._diagnostics["index"] = status
            if not status["complete"]:
                if self.mode == "semantic":
                    raise SemanticUnavailable(
                        "Semantic index incomplete. Run 'rulebook embed --corpus "
                        + self.corpus
                        + "' first."
                    )
                used = "lexical"
                self._diagnostics.update(
                    used=used, fallback_reason="Embeddings incomplete; lexical retrieval used."
                )
            else:
                vector = encode_query(query)
        return {"query": query, "vector": vector, "used": used}

    def _lexical(self, prepared: dict) -> list[Document]:
        if prepared["used"] == "semantic":
            return []
        filters, scope_params = self.scope()
        with connection() as conn:
            terms = query_lexemes(conn, prepared["query"])
            if not terms:
                return []
            tsquery = " | ".join("'" + term.replace("'", "''") + "'" for term in terms)
            rows = conn.execute(
                f"""SELECT {_SELECT},tsvector_to_array(r.search) AS lexemes,
                ts_rank_cd(r.search,to_tsquery('english',%s)) AS rank FROM policy_rule r {_JOINS}
                WHERE r.corpus_id=%s {filters} AND r.search @@ to_tsquery('english',%s)
                ORDER BY rank DESC,r.id""",
                [tsquery, self.corpus, *scope_params, tsquery],
            ).fetchall()
        for row in rows:
            row["coverage"] = len(set(terms) & set(row["lexemes"])) / len(terms)
        rows = [r for r in rows if r["coverage"] >= 0.5]
        rows.sort(key=lambda r: (-r["coverage"], -r["rank"], r["id"]))
        return [
            Document(page_content=r["quote"], metadata={"kind": "rule", "row": r}) for r in rows
        ]

    def _semantic(self, prepared: dict) -> list[Document]:
        if prepared["vector"] is None:
            return []
        filters, scope_params = self.scope()
        with connection() as conn:
            register_vector(conn)
            rows = conn.execute(
                f"""WITH eligible AS MATERIALIZED (
                    SELECT {_SELECT},e.embedding FROM policy_rule r {_JOINS}
                    JOIN rule_embedding e ON e.rule_id=r.id AND e.model_id=%s
                    WHERE r.corpus_id=%s {filters}
                    AND e.content_hash=encode(sha256(convert_to(
                        r.title || E'\\n' || r.quote,'UTF8')),'hex')
                ), scored AS (
                    SELECT *,1-(embedding <=> %s) AS similarity,
                    row_number() OVER (PARTITION BY rule_key
                        ORDER BY embedding <=> %s,id) AS clause_rank FROM eligible
                ) SELECT * FROM scored WHERE clause_rank=1
                ORDER BY similarity DESC,id LIMIT %s""",
                [
                    MODEL_ID,
                    self.corpus,
                    *scope_params,
                    Vector(prepared["vector"]),
                    Vector(prepared["vector"]),
                    get_settings().retrieval_k + 1,
                ],
            ).fetchall()
        # Compare distinct clauses, not two versions of the same clause. A weak
        # or ambiguous semantic hit cannot create an authoritative answer.
        if len(rows) > 1 and rows[0]["similarity"] - rows[1]["similarity"] < (
            get_settings().semantic_min_margin
        ):
            return []
        documents = []
        for row in rows[: get_settings().retrieval_k]:
            row.pop("embedding")
            if row["similarity"] >= get_settings().semantic_min_similarity:
                documents.append(
                    Document(page_content=row["quote"], metadata={"kind": "rule", "row": row})
                )
        return documents

    def _passages(self, prepared: dict) -> list[Document]:
        if prepared["vector"] is None:
            return []
        with connection() as conn:
            register_vector(conn)
            rows = conn.execute(
                """WITH eligible AS MATERIALIZED (
                    SELECT p.id,p.text AS quote,p.page_number AS page,p.source_id,
                    d.title AS source_title,d.url AS source_url,dp.text_source,e.embedding
                    FROM passage p JOIN source_document d ON d.id=p.source_id
                    JOIN document_page dp ON dp.source_id=p.source_id
                        AND dp.page_number=p.page_number
                    JOIN passage_embedding e ON e.passage_id=p.id AND e.model_id=%s
                    WHERE d.corpus_id=%s AND e.content_hash=
                        encode(sha256(convert_to(p.text,'UTF8')),'hex')
                ) SELECT *,1-(embedding <=> %s) AS similarity FROM eligible
                ORDER BY embedding <=> %s,id LIMIT 3""",
                (MODEL_ID, self.corpus, Vector(prepared["vector"]), Vector(prepared["vector"])),
            ).fetchall()
        documents = []
        for row in rows:
            row.pop("embedding")
            if row["similarity"] < 0.35:
                continue
            row["local_url"] = f"/source/{row['source_id']}?page={row['page']}"
            row["source_url"] += f"#page={row['page']}"
            documents.append(
                Document(page_content=row["quote"], metadata={"kind": "passage", "row": row})
            )
        return documents

    def _fuse(self, branches: dict) -> list[Document]:
        # Weighted reciprocal rank fusion. Lexical matching is retained for
        # reference numbers and exact wording; semantic-only hits can add recall.
        scores, found = {}, {}
        for channel, weight in (("lexical", 2.0), ("semantic", 1.0)):
            for rank, doc in enumerate(branches[channel], 1):
                identity = doc.metadata["row"]["id"]
                scores[identity] = scores.get(identity, 0) + weight / (60 + rank)
                if identity in found:
                    found[identity].metadata["row"].update(doc.metadata["row"])
                    found[identity].metadata["channels"].append(channel)
                else:
                    doc.metadata["channels"] = [channel]
                    found[identity] = doc
        ordered = sorted(found, key=lambda identity: (-scores[identity], identity))
        self._diagnostics["candidate_count"] = len(ordered)
        self._diagnostics["semantic_candidate_count"] = len(branches["semantic"])
        for identity in ordered:
            found[identity].metadata["fusion_score"] = scores[identity]
        return [found[i] for i in ordered] + branches["passages"]

    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> list[Document]:
        chain = (
            RunnableLambda(self._prepare, name="prepare_local_embedding")
            | RunnableParallel(
                lexical=RunnableLambda(self._lexical, name="scoped_lexical_retrieval"),
                semantic=RunnableLambda(self._semantic, name="scoped_pgvector_retrieval"),
                passages=RunnableLambda(self._passages, name="source_evidence_retrieval"),
            )
            | RunnableLambda(self._fuse, name="reciprocal_rank_fusion")
        )
        # Keep question text and source passages local even if tracing is enabled
        # in the calling environment. Explicit in-process callbacks still work.
        with tracing_context(enabled=False):
            return chain.invoke(query, config={"callbacks": run_manager.get_child()})
