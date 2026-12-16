ALTER TABLE conversations ADD UNIQUE (user_id,conversation_id);
CREATE TABLE skill_runs (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(), user_id text NOT NULL, conversation_id text NOT NULL,
 status text NOT NULL CHECK(status IN ('running','waiting_input','waiting_confirmation','waiting_review','paused','completed','cancelled','failed','escalated')),
 revision bigint NOT NULL DEFAULT 0, graph_json jsonb NOT NULL DEFAULT '{}', pending_json jsonb NOT NULL DEFAULT '{}',
 lease_until timestamptz, last_request_id text, updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(user_id,conversation_id) REFERENCES conversations(user_id,conversation_id) ON DELETE CASCADE,
 UNIQUE(conversation_id,id)
);
CREATE UNIQUE INDEX skill_foreground ON skill_runs(conversation_id) WHERE status IN ('running','waiting_input','waiting_confirmation','waiting_review');
CREATE TABLE skill_run_steps (
 run_id uuid REFERENCES skill_runs ON DELETE CASCADE, step_id text, skill_id text NOT NULL, version text NOT NULL,
 digest text NOT NULL, depends_on text[] NOT NULL, status text NOT NULL, result_refs jsonb DEFAULT '[]',
 PRIMARY KEY(run_id,step_id)
);
CREATE TABLE skill_dependencies (
 run_id uuid NOT NULL,step_id text NOT NULL,file_id text REFERENCES files ON DELETE CASCADE,file_revision bigint,
 source_version_id uuid REFERENCES source_versions ON DELETE CASCADE,
 FOREIGN KEY(run_id,step_id) REFERENCES skill_run_steps ON DELETE CASCADE,
 CHECK(num_nonnulls(file_id,source_version_id)=1)
);
CREATE INDEX skill_files ON skill_dependencies(file_id);
CREATE INDEX skill_sources ON skill_dependencies(source_version_id);
CREATE TABLE skill_requests (
 conversation_id text,request_id text,fingerprint text NOT NULL,run_id uuid NOT NULL,lease_until timestamptz,
 status text NOT NULL,response_message_ids text[] DEFAULT '{}',PRIMARY KEY(conversation_id,request_id),
 FOREIGN KEY(conversation_id,run_id) REFERENCES skill_runs(conversation_id,id) ON DELETE CASCADE
);
ALTER FUNCTION forget_context(text,bigint) RENAME TO forget_messages;
CREATE FUNCTION forget_context(cid text,first_id bigint) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 DELETE FROM skill_runs WHERE conversation_id=cid;
 PERFORM forget_messages(cid,first_id);
END $$;
CREATE FUNCTION revoke_skill_reports() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 PERFORM forget_context(cid,first_id) FROM (SELECT conversation_id cid,min(id) first_id FROM messages
 WHERE user_id=OLD.user_id AND jsonb_array_length(coalesce(metadata::jsonb->'file_ids','[]'))>0 GROUP BY conversation_id) s;
 UPDATE skill_runs SET status='cancelled',revision=revision+1,pending_json='{}',updated_at=now()
 WHERE user_id=OLD.user_id AND status IN ('running','waiting_input','waiting_confirmation','paused','waiting_review');
 RETURN NEW;
END $$;
CREATE TRIGGER skill_revoke AFTER UPDATE OF cloud_reports ON users FOR EACH ROW WHEN (OLD.cloud_reports AND NOT NEW.cloud_reports) EXECUTE FUNCTION revoke_skill_reports();
