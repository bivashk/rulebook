CREATE INDEX policy_corpus_key_idx ON policy_rule(corpus_id, rule_key);
CREATE INDEX source_corpus_idx ON source_document(corpus_id);
ALTER TABLE policy_rule ADD CONSTRAINT exact_rule_has_start
    CHECK (precision <> 'exact' OR lower(validity) IS NOT NULL);
