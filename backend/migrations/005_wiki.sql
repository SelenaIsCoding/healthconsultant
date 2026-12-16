CREATE TABLE wiki_revisions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 version_id uuid NOT NULL REFERENCES source_versions(id) ON DELETE CASCADE,
 topic text NOT NULL, digest text NOT NULL,
 state text NOT NULL DEFAULT 'pending_review' CHECK(state IN ('pending_review','published','invalid')),
 reviewer text, reviewed_at timestamptz,
 UNIQUE(version_id,topic), UNIQUE(id,version_id)
);
CREATE TABLE wiki_claims (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 revision_id uuid NOT NULL, version_id uuid NOT NULL, chunk_id varchar(64) NOT NULL,
 start_pos integer NOT NULL CHECK(start_pos>=0), end_pos integer NOT NULL CHECK(end_pos>start_pos),
 quote text NOT NULL, FOREIGN KEY(revision_id,version_id) REFERENCES wiki_revisions(id,version_id) ON DELETE CASCADE,
 FOREIGN KEY(chunk_id,version_id) REFERENCES chunks(id,source_version_id) ON DELETE CASCADE
);
CREATE INDEX claims_revision ON wiki_claims(revision_id);
CREATE FUNCTION invalidate_wiki() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 UPDATE wiki_revisions SET state='invalid' WHERE version_id=OLD.id;
 RETURN NEW;
END $$;
CREATE TRIGGER retire_wiki AFTER UPDATE OF status ON source_versions
 FOR EACH ROW WHEN (OLD.status='active' AND NEW.status<>'active') EXECUTE FUNCTION invalidate_wiki();
