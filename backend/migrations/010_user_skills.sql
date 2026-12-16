CREATE TABLE user_skills (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id text NOT NULL REFERENCES users ON DELETE CASCADE,slug text NOT NULL,
 active_version int NOT NULL,revision bigint NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(user_id,slug),UNIQUE(user_id,id)
);
CREATE TABLE user_skill_versions (
 skill_id uuid REFERENCES user_skills ON DELETE CASCADE,version int,definition_json jsonb NOT NULL,digest text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(skill_id,version)
);
ALTER TABLE user_skills ADD FOREIGN KEY(id,active_version) REFERENCES user_skill_versions DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE skill_drafts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id text NOT NULL REFERENCES users ON DELETE CASCADE,skill_id uuid,
 base_revision bigint NOT NULL,definition_json jsonb NOT NULL,expires_at timestamptz NOT NULL DEFAULT now()+interval '1 day',
 revision bigint NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(user_id,skill_id) REFERENCES user_skills(user_id,id) ON DELETE CASCADE
);
