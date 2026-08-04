-- 002: carry over identifiers from the pre-2022 import system
ALTER TABLE users ADD COLUMN legacy_id TEXT;
