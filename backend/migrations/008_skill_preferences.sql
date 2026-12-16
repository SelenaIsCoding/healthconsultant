CREATE TABLE skill_preferences (
 user_id text REFERENCES users ON DELETE CASCADE, skill_id text,enabled boolean NOT NULL,allow_auto boolean NOT NULL,
 revision bigint NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(user_id,skill_id)
);
