-- Preserve all historical file IDs referenced in messages. Only one is canonical for reuse.
WITH ranked AS (
    SELECT file_id, row_number() OVER (
        PARTITION BY user_id,sha256 ORDER BY expires_at DESC, file_id
    ) AS pos FROM files WHERE sha256 <> ''
)
UPDATE files SET sha256='' FROM ranked WHERE files.file_id=ranked.file_id AND pos>1;
CREATE UNIQUE INDEX file_digest_per_owner ON files(user_id,sha256) WHERE sha256 <> '';

CREATE TABLE object_cleanup (
    uri text PRIMARY KEY,
    run_after timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    lease_token uuid
);
CREATE FUNCTION queue_file_cleanup() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.storage_uri <> '' THEN
        INSERT INTO object_cleanup(uri) VALUES (OLD.storage_uri) ON CONFLICT DO NOTHING;
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER cleanup_deleted_file AFTER DELETE ON files
    FOR EACH ROW EXECUTE FUNCTION queue_file_cleanup();
