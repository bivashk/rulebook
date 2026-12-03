CREATE EXTENSION IF NOT EXISTS btree_gist;

CREATE TABLE corpus (
    id text PRIMARY KEY,
    title text NOT NULL,
    is_demo boolean NOT NULL,
    coverage_note text NOT NULL
);

CREATE TABLE raw_document (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    byte_size bigint NOT NULL CHECK (byte_size > 0),
    stored_path text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE source_document (
    id text PRIMARY KEY,
    corpus_id text NOT NULL REFERENCES corpus(id),
    title text NOT NULL,
    url text NOT NULL,
    sha256 text REFERENCES raw_document(sha256),
    issued_on date,
    fetched_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (corpus_id, id)
);

CREATE TABLE document_page (
    source_id text NOT NULL REFERENCES source_document(id),
    page_number integer NOT NULL CHECK (page_number > 0),
    text text NOT NULL,
    text_source text NOT NULL CHECK (text_source IN ('text_layer', 'ocr', 'empty', 'fixture')),
    ocr_confidence real,
    PRIMARY KEY (source_id, page_number)
);

CREATE TABLE passage (
    id bigserial PRIMARY KEY,
    source_id text NOT NULL,
    page_number integer NOT NULL,
    ordinal integer NOT NULL,
    heading text,
    text text NOT NULL,
    search tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    FOREIGN KEY (source_id, page_number) REFERENCES document_page(source_id, page_number),
    UNIQUE (source_id, ordinal)
);
CREATE INDEX passage_search_idx ON passage USING gin(search);

CREATE TABLE policy_rule (
    id text PRIMARY KEY,
    corpus_id text NOT NULL REFERENCES corpus(id),
    rule_key text NOT NULL,
    title text NOT NULL,
    source_id text NOT NULL,
    page_number integer NOT NULL,
    quote text NOT NULL CHECK (length(quote) > 0),
    keywords text NOT NULL,
    program text NOT NULL,
    cohorts int4range NOT NULL CHECK (NOT isempty(cohorts)),
    validity daterange NOT NULL CHECK (NOT isempty(validity)),
    precision text NOT NULL CHECK (precision IN ('exact', 'observed', 'unknown')),
    reviewed_by text,
    reviewed_on date,
    effective_evidence text NOT NULL,
    search tsvector GENERATED ALWAYS AS (
        to_tsvector('english', title || ' ' || keywords || ' ' || quote)
    ) STORED,
    FOREIGN KEY (corpus_id, source_id) REFERENCES source_document(corpus_id, id),
    FOREIGN KEY (source_id, page_number) REFERENCES document_page(source_id, page_number),
    CHECK ((reviewed_by IS NULL) = (reviewed_on IS NULL)),
    -- Broad rules and narrower amendments may coexist. Two exact versions
    -- with the SAME scope must never both be active on a given date.
    EXCLUDE USING gist (
        corpus_id WITH =, rule_key WITH =, program WITH =,
        cohorts WITH =, validity WITH &&
    ) WHERE (precision = 'exact')
);
CREATE INDEX policy_search_idx ON policy_rule USING gin(search);
CREATE INDEX policy_validity_idx ON policy_rule USING gist(validity);

CREATE TABLE amendment (
    newer_id text NOT NULL REFERENCES policy_rule(id),
    older_id text NOT NULL REFERENCES policy_rule(id),
    PRIMARY KEY (newer_id, older_id),
    CHECK (newer_id <> older_id)
);

CREATE TABLE corpus_manifest (
    corpus_id text PRIMARY KEY REFERENCES corpus(id),
    digest text NOT NULL
);

CREATE TABLE query_event (
    id uuid PRIMARY KEY,
    corpus_id text NOT NULL REFERENCES corpus(id),
    status text NOT NULL,
    duration_ms real NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE feedback (
    id bigserial PRIMARY KEY,
    request_id uuid NOT NULL REFERENCES query_event(id),
    helpful boolean NOT NULL,
    category text NOT NULL CHECK (category IN ('helpful', 'wrong_source', 'missing_rule', 'unclear')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (request_id)
);
