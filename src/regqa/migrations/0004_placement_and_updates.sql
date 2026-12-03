CREATE TABLE circular_observation (
    url text NOT NULL, sha256 text NOT NULL, stored_path text NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(url,sha256)
);
CREATE TABLE placement_job (
    catalog text NOT NULL, id text NOT NULL, title text NOT NULL,
    description text NOT NULL, skills text[] NOT NULL, programs text[] NOT NULL,
    opens date NOT NULL, closes date CHECK (closes >= opens),
    url text, model_id text NOT NULL, content_hash text NOT NULL,
    embedding vector(384) NOT NULL, PRIMARY KEY(catalog,id)
);
CREATE INDEX placement_catalog_dates ON placement_job(catalog,opens,closes);
CREATE INDEX rule_embedding_hash ON rule_embedding(model_id,content_hash);
CREATE INDEX passage_embedding_hash ON passage_embedding(model_id,content_hash);
CREATE INDEX placement_semantic_idx ON placement_job USING hnsw (embedding vector_cosine_ops);
CREATE INDEX placement_skills_idx ON placement_job USING gin(skills);
