-- agent-deal evidence index, schema version 3.
--
-- Add the media type of the blob.  NULL means "not declared"; an empty string
-- is a distinct, explicitly-unknown value, so the two are kept apart.

ALTER TABLE evidence_index ADD COLUMN media_type TEXT;
