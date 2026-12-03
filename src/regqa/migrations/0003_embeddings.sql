CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE TABLE embedding_model (
    id text PRIMARY KEY,
    model_name text NOT NULL,
    revision text NOT NULL,
    dimensions integer NOT NULL CHECK (dimensions = 384),
    normalized boolean NOT NULL CHECK (normalized),
    UNIQUE (model_name, revision, dimensions, normalized)
);

CREATE TABLE rule_embedding (
    model_id text NOT NULL REFERENCES embedding_model(id),
    rule_id text NOT NULL REFERENCES policy_rule(id) ON DELETE CASCADE,
    content_hash text NOT NULL,
    embedding vector(384) NOT NULL,
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (model_id, rule_id)
);
CREATE INDEX rule_embedding_rule_idx ON rule_embedding(rule_id);

CREATE TABLE passage_embedding (
    model_id text NOT NULL REFERENCES embedding_model(id),
    passage_id bigint NOT NULL REFERENCES passage(id) ON DELETE CASCADE,
    content_hash text NOT NULL,
    embedding vector(384) NOT NULL,
    embedded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (model_id, passage_id)
);
CREATE INDEX passage_embedding_passage_idx ON passage_embedding(passage_id);

-- Deliberately use exact cosine search over a materialized eligible set.
-- The corpus is small; approximate HNSW post-filtering can lose valid rows.
