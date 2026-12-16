ALTER TABLE conversations ADD COLUMN generation bigint NOT NULL DEFAULT 0;
ALTER TABLE users ADD COLUMN cloud_reports boolean NOT NULL DEFAULT false;
CREATE TABLE report_corrections (
 file_id text REFERENCES files ON DELETE CASCADE, metric integer NOT NULL,
 revision integer NOT NULL, value text NOT NULL, created_at timestamptz DEFAULT now(),
 PRIMARY KEY(file_id,metric,revision)
);
CREATE TABLE chat_requests (
 conversation_id text REFERENCES conversations ON DELETE CASCADE,
 request_id text, fingerprint text NOT NULL, answer text NOT NULL,
 PRIMARY KEY(conversation_id,request_id)
);
CREATE TABLE retrieval_runs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), conversation_id text REFERENCES conversations ON DELETE CASCADE,
 mode text NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE answer_citations (
 run_id uuid REFERENCES retrieval_runs ON DELETE CASCADE, chunk_id varchar(64),version_id uuid,
 PRIMARY KEY(run_id,chunk_id), FOREIGN KEY(chunk_id,version_id) REFERENCES chunks(id,source_version_id) ON DELETE CASCADE
);
CREATE FUNCTION forget_context(cid text, first_id bigint) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 UPDATE conversations SET generation=generation+1,title='新对话' WHERE conversation_id=cid;
 DELETE FROM agent_session_state WHERE conversation_id=cid;
 DELETE FROM chat_requests WHERE conversation_id=cid;
 DELETE FROM retrieval_runs WHERE conversation_id=cid AND id::text IN
 (SELECT metadata::jsonb->>'run_id' FROM messages WHERE conversation_id=cid AND id>=first_id);
 DELETE FROM messages WHERE conversation_id=cid AND id>=first_id;
END $$;
CREATE FUNCTION forget_attachment() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM forget_context(cid,first_id) FROM (SELECT conversation_id AS cid,min(id) first_id FROM messages
 WHERE user_id=OLD.user_id AND metadata::jsonb->'file_ids' ? OLD.file_id GROUP BY conversation_id) s;
 RETURN OLD;
END $$;
CREATE TRIGGER forget_file BEFORE DELETE ON files FOR EACH ROW EXECUTE FUNCTION forget_attachment();
CREATE FUNCTION forget_version() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM forget_context(cid,first_id) FROM (SELECT r.conversation_id cid,min(m.id) first_id FROM retrieval_runs r JOIN messages m ON m.conversation_id=r.conversation_id AND m.metadata::jsonb->>'run_id'=r.id::text
 JOIN answer_citations c ON c.run_id=r.id WHERE c.version_id=OLD.id GROUP BY r.conversation_id) t;
 RETURN OLD;
END $$;
CREATE TRIGGER forget_sources BEFORE DELETE ON source_versions FOR EACH ROW EXECUTE FUNCTION forget_version();
CREATE TRIGGER forget_retired AFTER UPDATE OF status ON source_versions FOR EACH ROW WHEN (OLD.status='active' AND NEW.status<>'active') EXECUTE FUNCTION forget_version();
-- PostgreSQL may cascade documents -> chunks before source_versions.
CREATE FUNCTION forget_chunk() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM forget_context(cid,first_id) FROM (SELECT r.conversation_id cid,min(m.id) first_id FROM retrieval_runs r JOIN messages m ON m.conversation_id=r.conversation_id AND m.metadata::jsonb->>'run_id'=r.id::text
 JOIN answer_citations c ON c.run_id=r.id WHERE c.chunk_id=OLD.id GROUP BY r.conversation_id) t;
 RETURN OLD;
END $$;
CREATE INDEX citations_by_chunk ON answer_citations(chunk_id);
CREATE INDEX citations_by_version ON answer_citations(version_id);
CREATE TRIGGER forget_chunk_refs BEFORE DELETE ON chunks FOR EACH ROW EXECUTE FUNCTION forget_chunk();
