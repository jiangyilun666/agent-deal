-- agent-deal evidence index, schema version 2.
--
-- The evidence *bytes* live in the content-addressed store (cas/<ab>/<digest>),
-- managed by EvidenceStore.  This table only indexes what the EvidenceStore has
-- seen, keyed by digest, so a digest never occupies two rows and the byte blob
-- stays out of the event database.

CREATE TABLE IF NOT EXISTS evidence_index (
    sha256      TEXT    PRIMARY KEY,
    kind        TEXT    NOT NULL,
    size_bytes  INTEGER NOT NULL,
    created_at  TEXT    NOT NULL,
    ref_count   INTEGER NOT NULL DEFAULT 1
);
