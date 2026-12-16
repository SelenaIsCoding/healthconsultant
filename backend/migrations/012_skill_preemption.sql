-- Revocation triggers and emergency routing may interrupt an active request
-- without passing through the normal message completion transaction.
CREATE FUNCTION interrupt_skill_request() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE skill_requests SET status='cancelled', lease_until=NULL
    WHERE run_id=NEW.id AND status='running';
    UPDATE skill_run_steps SET status=NEW.status
    WHERE run_id=NEW.id AND status NOT IN ('completed','failed','cancelled','escalated');
    RETURN NEW;
END $$;

CREATE TRIGGER interrupt_skill_run AFTER UPDATE OF status ON skill_runs
FOR EACH ROW WHEN (NEW.status IN ('cancelled','escalated','paused')
                   AND OLD.status IS DISTINCT FROM NEW.status)
EXECUTE FUNCTION interrupt_skill_request();

UPDATE skill_requests q SET status='cancelled', lease_until=NULL
FROM skill_runs r WHERE q.run_id=r.id AND q.status='running'
AND r.status IN ('cancelled','escalated','paused');
