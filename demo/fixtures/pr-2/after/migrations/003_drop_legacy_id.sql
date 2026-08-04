-- 003: drop the legacy import identifier (cleanup, SHOP-102)
ALTER TABLE users DROP COLUMN legacy_id;
