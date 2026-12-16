CREATE TABLE health_facts (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id text NOT NULL REFERENCES users ON DELETE CASCADE,
 field text NOT NULL CHECK(field IN ('allergy','history','preference','constraint')),value_json jsonb NOT NULL,
 source_ref text NOT NULL CHECK(source_ref='self'), confirmed_at timestamptz NOT NULL DEFAULT now(),
 revision bigint NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE health_plans (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),user_id text NOT NULL REFERENCES users ON DELETE CASCADE,
 goal text NOT NULL,status text NOT NULL CHECK(status IN ('active','paused','completed')),questions jsonb NOT NULL,
 cloud boolean NOT NULL DEFAULT false,revision bigint NOT NULL DEFAULT 1,updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE plan_items (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),plan_id uuid NOT NULL REFERENCES health_plans ON DELETE CASCADE,
 title text NOT NULL,status text NOT NULL CHECK(status IN ('pending','completed')),depends_on int[] NOT NULL,
 position int NOT NULL CHECK(position>=0), UNIQUE(plan_id,position), CHECK (position>ALL(depends_on) AND 0<=ALL(depends_on))
);
CREATE TABLE plan_decisions (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),plan_id uuid NOT NULL REFERENCES health_plans ON DELETE CASCADE,
 item_id uuid REFERENCES plan_items ON DELETE SET NULL,decision jsonb NOT NULL,source_refs jsonb NOT NULL DEFAULT '[]',
 confirmed_at timestamptz NOT NULL DEFAULT now(),request_id text NOT NULL,change_index int NOT NULL,
 UNIQUE(plan_id,request_id,change_index)
);
CREATE TABLE skill_mutations (
 user_id text REFERENCES users ON DELETE CASCADE,request_key text,fingerprint text NOT NULL,object_id uuid NOT NULL,revision bigint NOT NULL,
 PRIMARY KEY(user_id,request_key)
);
