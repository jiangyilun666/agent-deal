-- Trace context columns (V3). They are telemetry, not part of the hash chain,
-- so an existing ledger keeps verifying unchanged after this migration.

ALTER TABLE events ADD COLUMN trace_id TEXT NOT NULL DEFAULT '';
ALTER TABLE events ADD COLUMN span_id TEXT NOT NULL DEFAULT '';
