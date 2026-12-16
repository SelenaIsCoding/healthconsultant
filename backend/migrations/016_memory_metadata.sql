ALTER TABLE memory_versions
 ADD COLUMN category text NOT NULL DEFAULT 'context',
 ADD COLUMN tags jsonb NOT NULL DEFAULT '["manual"]',
 ADD COLUMN importance integer NOT NULL DEFAULT 5;
