CREATE TABLE knowledge_jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    kb_id varchar(64) NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    version_id uuid NOT NULL REFERENCES source_versions(id) ON DELETE CASCADE,
    job_type text NOT NULL,
    state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','running','retry_wait','failed','succeeded','cancelled')),
    attempts integer NOT NULL DEFAULT 0,
    max_attempts integer NOT NULL DEFAULT 3,
    lease_token uuid,
    lease_until timestamptz,
    run_after timestamptz NOT NULL DEFAULT now(),
    error_code text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(version_id,job_type)
);
CREATE INDEX jobs_due ON knowledge_jobs(state,run_after);
CREATE TABLE source_ingestions (
    kb_id varchar(64) NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
    request_key text NOT NULL,
    digest text NOT NULL,
    job_id uuid NOT NULL REFERENCES knowledge_jobs(id) ON DELETE CASCADE,
    PRIMARY KEY(kb_id,request_key)
);
CREATE FUNCTION cleanup_source_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.object_key LIKE 'minio://%' THEN
        INSERT INTO object_cleanup(uri) VALUES(OLD.object_key) ON CONFLICT DO NOTHING;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER removed_snapshot AFTER DELETE ON source_versions
    FOR EACH ROW EXECUTE FUNCTION cleanup_source_snapshot();
