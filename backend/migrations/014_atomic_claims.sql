CREATE TABLE atomic_claims (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id uuid NOT NULL,
    chunk_id varchar(64) NOT NULL,
    start_pos integer NOT NULL CHECK (start_pos >= 0),
    end_pos integer NOT NULL CHECK (end_pos > start_pos),
    quote text NOT NULL CHECK (char_length(quote) = end_pos - start_pos),
    subject text NOT NULL,
    predicate text NOT NULL,
    value text NOT NULL,
    unit text,
    qualifiers jsonb NOT NULL,
    polarity text NOT NULL CHECK (polarity IN ('positive','negative')),
    extractor_version text NOT NULL,
    FOREIGN KEY (chunk_id, version_id) REFERENCES chunks(id, source_version_id) ON DELETE CASCADE,
    UNIQUE (version_id, chunk_id, start_pos, end_pos, subject, extractor_version)
);
