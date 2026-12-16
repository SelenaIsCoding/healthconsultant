ALTER TABLE users ADD COLUMN role text NOT NULL DEFAULT 'user' CHECK(role IN ('user','admin'));
ALTER TABLE knowledge_bases
    ADD COLUMN visibility text NOT NULL DEFAULT 'quarantined',
    ADD COLUMN owner_user_id text REFERENCES users(user_id) ON DELETE CASCADE,
    ADD CONSTRAINT kb_ownership CHECK (
        (visibility IN ('public','quarantined') AND owner_user_id IS NULL)
        OR (visibility='private' AND owner_user_id IS NOT NULL));
CREATE INDEX kb_owner ON knowledge_bases(owner_user_id);
ALTER TABLE documents ADD UNIQUE (id, knowledge_base_id);

CREATE TABLE source_versions (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id varchar(64) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    version_no integer NOT NULL CHECK(version_no > 0),
    content_sha256 text,
    object_key text,
    source_url text,
    title text NOT NULL,
    source_type text NOT NULL,
    published_at timestamptz,
    retrieved_at timestamptz,
    jurisdiction text,
    population jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL CHECK(status IN ('processing','active','superseded','withdrawn','deleted','legacy_unverified')),
    parser_version text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(document_id, version_no),
    UNIQUE(id, document_id)
);
CREATE UNIQUE INDEX one_active_version ON source_versions(document_id) WHERE status='active';
INSERT INTO source_versions(document_id,version_no,title,source_type,status,parser_version)
SELECT id,1,filename,'legacy','legacy_unverified','unknown' FROM documents;

ALTER TABLE chunks ADD COLUMN source_version_id uuid, ADD COLUMN section_path text,
    ADD COLUMN char_start integer, ADD COLUMN char_end integer, ADD COLUMN content_sha256 text;
UPDATE chunks c SET source_version_id=v.id FROM source_versions v WHERE c.document_id=v.document_id;
ALTER TABLE chunks ALTER COLUMN source_version_id SET NOT NULL,
    ADD FOREIGN KEY (document_id,knowledge_base_id) REFERENCES documents(id,knowledge_base_id) ON DELETE CASCADE,
    ADD FOREIGN KEY (source_version_id,document_id) REFERENCES source_versions(id,document_id) ON DELETE CASCADE,
    ADD UNIQUE (source_version_id,chunk_index),
    ADD UNIQUE (id,source_version_id);
