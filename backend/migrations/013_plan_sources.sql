ALTER TABLE health_plans ADD COLUMN needs_review boolean NOT NULL DEFAULT false;
CREATE INDEX plan_decision_sources ON plan_decisions USING gin(source_refs jsonb_path_ops);
CREATE INDEX skill_plan_runs ON skill_runs ((graph_json->>'plan_id'));

CREATE FUNCTION interrupt_plan_runs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE skill_runs SET status='cancelled', revision=revision+1, lease_until=NULL,
        pending_json='{}', updated_at=now()
    WHERE user_id=OLD.user_id AND graph_json->>'plan_id'=OLD.id::text
        AND status IN ('running','waiting_input','waiting_confirmation','waiting_review','paused');
    RETURN OLD;
END $$;
CREATE TRIGGER stop_deleted_plan BEFORE DELETE ON health_plans
    FOR EACH ROW EXECUTE FUNCTION interrupt_plan_runs();
CREATE TRIGGER stop_stale_plan AFTER UPDATE OF revision ON health_plans
    FOR EACH ROW WHEN (NEW.revision <> OLD.revision) EXECUTE FUNCTION interrupt_plan_runs();

CREATE FUNCTION invalidate_plan_source(ref jsonb) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    WITH invalidated AS (
        DELETE FROM plan_decisions WHERE source_refs @> jsonb_build_array(ref)
        RETURNING plan_id
    )
    UPDATE health_plans SET needs_review=true, cloud=false, status='paused',
        revision=revision+1, updated_at=now()
    WHERE id IN (SELECT plan_id FROM invalidated);
END $$;

CREATE FUNCTION check_plan_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME='source_versions' THEN
        PERFORM invalidate_plan_source(jsonb_build_object('source_version_id',OLD.id));
    ELSIF TG_TABLE_NAME='report_corrections' THEN
        PERFORM invalidate_plan_source(jsonb_build_object('file_id',NEW.file_id));
    ELSIF TG_TABLE_NAME='users' THEN
        PERFORM invalidate_plan_source(jsonb_build_object('report_owner',OLD.user_id));
    ELSE
        PERFORM invalidate_plan_source(jsonb_build_object('file_id',OLD.file_id));
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER plan_correction AFTER INSERT ON report_corrections
    FOR EACH ROW EXECUTE FUNCTION check_plan_source();
CREATE TRIGGER plan_file_removed AFTER DELETE ON files
    FOR EACH ROW EXECUTE FUNCTION check_plan_source();
CREATE TRIGGER plan_source_removed AFTER DELETE ON source_versions
    FOR EACH ROW EXECUTE FUNCTION check_plan_source();
CREATE TRIGGER plan_source_retired AFTER UPDATE OF status ON source_versions
    FOR EACH ROW WHEN (OLD.status='active' AND NEW.status<>'active') EXECUTE FUNCTION check_plan_source();
CREATE TRIGGER plan_reports_revoked AFTER UPDATE OF cloud_reports ON users
    FOR EACH ROW WHEN (OLD.cloud_reports AND NOT NEW.cloud_reports) EXECUTE FUNCTION check_plan_source();
