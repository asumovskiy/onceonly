CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    scenario TEXT NOT NULL,
    planned INTEGER NOT NULL CHECK (planned BETWEEN 1 AND 50),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    stock INTEGER NOT NULL CHECK (stock BETWEEN 1 AND 1000),
    remaining INTEGER NOT NULL CHECK (remaining BETWEEN 0 AND stock)
);

-- The response and the stock change belong to the same transaction.
CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL REFERENCES runs(id),
    request_key TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    status INTEGER NOT NULL CHECK (status IN (201, 409)),
    body TEXT NOT NULL,
    PRIMARY KEY (run_id, request_key)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS attempts (
    run_id TEXT NOT NULL,
    number INTEGER NOT NULL,
    request_key TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('created', 'replayed', 'conflict', 'unavailable')),
    arrived_at TEXT NOT NULL,
    elapsed_us INTEGER NOT NULL,
    remaining INTEGER NOT NULL CHECK (remaining >= 0),
    delay_ms INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, number),
    FOREIGN KEY (run_id, request_key) REFERENCES decisions(run_id, request_key)
) WITHOUT ROWID;
