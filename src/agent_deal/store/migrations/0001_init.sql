-- agent-deal event store, schema version 1.
--
-- `events` is append-only: the append path INSERTs and never UPDATEs/DELETEs.
-- Tampering is not prevented by the database (single file, no second witness);
-- it is *detected* by machine.verify_chain.

CREATE TABLE IF NOT EXISTS trades (
    trade_id        TEXT    PRIMARY KEY,
    created_at      TEXT    NOT NULL,
    current_version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    seq               INTEGER NOT NULL,
    global_seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id          TEXT    NOT NULL,
    event_id          TEXT    NOT NULL UNIQUE,
    event_type        TEXT    NOT NULL,
    schema_version    INTEGER NOT NULL,
    prev_hash         TEXT    NOT NULL,
    hash              TEXT    NOT NULL,
    canonical_payload BLOB    NOT NULL,
    created_at        TEXT    NOT NULL,
    command_id        TEXT    NOT NULL,
    UNIQUE (trade_id, seq),
    FOREIGN KEY (trade_id) REFERENCES trades(trade_id)
);

CREATE INDEX IF NOT EXISTS idx_events_trade_seq ON events (trade_id, seq);

CREATE TABLE IF NOT EXISTS commands (
    trade_id        TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    fingerprint     TEXT NOT NULL,
    command_id      TEXT NOT NULL,
    event_ids_json  TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (trade_id, idempotency_key)
);
