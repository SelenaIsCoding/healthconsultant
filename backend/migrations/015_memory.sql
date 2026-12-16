CREATE TABLE memory_facts (
 owner_id text REFERENCES users(user_id) ON DELETE CASCADE,
 fact_id text DEFAULT gen_random_uuid()::text,
 subject text NOT NULL DEFAULT 'self', predicate text NOT NULL, kind text NOT NULL,
 cardinality text NOT NULL, generation bigint NOT NULL DEFAULT 0,
 PRIMARY KEY(owner_id,fact_id), UNIQUE(owner_id,subject,predicate,kind)
);
CREATE TABLE memory_versions (
 owner_id text, fact_id text NOT NULL, version_id text DEFAULT gen_random_uuid()::text,
 value text NOT NULL, unit text, observed_at timestamptz, valid_from timestamptz,
 valid_to timestamptz, recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 superseded_at timestamptz, status text NOT NULL CHECK(status IN ('confirmed','pending')),
 confidence real, previous_id text,
 PRIMARY KEY(owner_id,version_id),
 FOREIGN KEY(owner_id,fact_id) REFERENCES memory_facts ON DELETE CASCADE,
 CHECK(valid_to IS NULL OR valid_from IS NULL OR valid_to>valid_from)
);
CREATE INDEX memory_by_fact ON memory_versions(owner_id,fact_id);
CREATE TABLE memory_sources (
 owner_id text, version_id text, source_type text NOT NULL, source_id text NOT NULL,
 source_version text NOT NULL, locator text, cloud boolean NOT NULL,
 PRIMARY KEY(owner_id,version_id),
 FOREIGN KEY(owner_id,version_id) REFERENCES memory_versions ON DELETE CASCADE
);
CREATE INDEX memory_by_source ON memory_sources(owner_id,source_type,source_id);
CREATE TABLE memory_operations (
 owner_id text REFERENCES users(user_id) ON DELETE CASCADE, request_id text, operation_id text,
 fingerprint text NOT NULL, expected_generation bigint NOT NULL, action text NOT NULL, outcome jsonb NOT NULL,
 PRIMARY KEY(owner_id,request_id,operation_id)
);
CREATE TABLE memory_index (
 owner_id text, version_id text, embedding_model text, embedding vector, keywords tsvector, generation bigint NOT NULL,
 PRIMARY KEY(owner_id,version_id), FOREIGN KEY(owner_id,version_id) REFERENCES memory_versions ON DELETE CASCADE
);
CREATE TABLE memory_cleanup (
 owner_id text, fact_id text, generation bigint, lease_until timestamptz, attempts integer DEFAULT 0, error_code text,
 PRIMARY KEY(owner_id,fact_id,generation), FOREIGN KEY(owner_id,fact_id) REFERENCES memory_facts ON DELETE CASCADE
);

CREATE FUNCTION erase_memory_source(uid text, typ text, sid text) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
 WITH removed AS (
 DELETE FROM memory_versions v USING memory_sources s
 WHERE v.owner_id=uid AND s.owner_id=uid AND s.version_id=v.version_id
 AND s.source_type=typ AND s.source_id=sid RETURNING v.fact_id
 ), changed AS (
 UPDATE memory_facts SET generation=generation+1 WHERE owner_id=uid AND fact_id IN (SELECT fact_id FROM removed)
 RETURNING owner_id,fact_id,generation)
 INSERT INTO memory_cleanup(owner_id,fact_id,generation) SELECT * FROM changed;
 GET DIAGNOSTICS n = ROW_COUNT;
 RETURN n;
END $$;
CREATE FUNCTION erase_linked_facts() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF TG_TABLE_NAME='files' THEN
 PERFORM erase_memory_source(OLD.user_id,'file',OLD.file_id);
 ELSE
 PERFORM erase_memory_source(OLD.user_id,'conversation',OLD.conversation_id);
 END IF;
 RETURN OLD;
END $$;
CREATE TRIGGER erase_file_memory AFTER DELETE ON files FOR EACH ROW EXECUTE FUNCTION erase_linked_facts();
CREATE TRIGGER erase_chat_memory AFTER DELETE ON conversations FOR EACH ROW EXECUTE FUNCTION erase_linked_facts();
