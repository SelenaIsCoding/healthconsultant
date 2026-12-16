-- A resumed run may change its step list. Authorize replay against that request's snapshot.
ALTER TABLE skill_requests ADD COLUMN authorization_json jsonb;
CREATE INDEX skill_requests_by_run ON skill_requests(run_id);
CREATE INDEX skill_plans_by_user ON health_plans(user_id,updated_at DESC);
CREATE INDEX skill_facts_by_user ON health_facts(user_id,updated_at DESC);
