-- Idempotency key for restamp-group withdrawal.  A client that retries the same
-- withdrawal after a dropped connection sends the same key; the unique index
-- makes the retry a replay rather than a second withdrawal.
CREATE TABLE reading_group_withdrawals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    group_id bigint NOT NULL REFERENCES reading_groups(id),
    run_code text NOT NULL,
    request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 100),
    actor_id bigint NOT NULL REFERENCES users(id),
    withdrawn_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (run_code, request_key)
);
CREATE INDEX reading_group_withdrawals_group ON reading_group_withdrawals(group_id);
