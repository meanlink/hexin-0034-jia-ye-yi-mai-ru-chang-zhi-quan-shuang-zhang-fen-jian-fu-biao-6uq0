-- Supervisor-confirmed re-read groups.  A group records that several feeder
-- passages are the same physical stack read again after a paper-jam reset.
-- Membership is historical: withdrawing a confirmation marks the group and its
-- members rather than deleting them, so the original readings stay traceable.
CREATE TABLE reading_groups (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_code text NOT NULL REFERENCES feeder_runs(code),
    confirmed_by bigint NOT NULL REFERENCES users(id),
    confirmed_at timestamptz NOT NULL DEFAULT now(),
    withdrawn_by bigint REFERENCES users(id),
    withdrawn_at timestamptz,
    CHECK ((withdrawn_at IS NULL) = (withdrawn_by IS NULL)),
    UNIQUE (id, run_code)
);
CREATE INDEX reading_groups_run ON reading_groups(run_code, id);

CREATE TABLE reading_group_members (
    group_id bigint NOT NULL,
    run_code text NOT NULL,
    feed_index smallint NOT NULL,
    added_at timestamptz NOT NULL DEFAULT now(),
    removed_at timestamptz,
    PRIMARY KEY (group_id, feed_index),
    FOREIGN KEY (group_id, run_code) REFERENCES reading_groups(id, run_code),
    FOREIGN KEY (run_code, feed_index) REFERENCES feeder_passages(run_code, feed_index)
);
-- A passage can belong to at most one active group.  Withdrawn memberships stay
-- in the table (with removed_at) and therefore do not block a later regroup.
CREATE UNIQUE INDEX reading_group_members_active
    ON reading_group_members(run_code, feed_index) WHERE removed_at IS NULL;
CREATE INDEX reading_group_members_run ON reading_group_members(run_code, feed_index);

-- A restamp belongs to the whole group, not to a single reading.  Voided rows
-- are kept as history; the partial unique index allows one current restamp.
CREATE TABLE group_restamps (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    group_id bigint NOT NULL,
    run_code text NOT NULL,
    verifier_id bigint NOT NULL REFERENCES users(id),
    physical_count smallint NOT NULL CHECK (physical_count BETWEEN 0 AND 2),
    verified_at timestamptz NOT NULL DEFAULT now(),
    voided_at timestamptz,
    voided_by bigint REFERENCES users(id),
    CHECK ((voided_at IS NULL) = (voided_by IS NULL)),
    FOREIGN KEY (group_id, run_code) REFERENCES reading_groups(id, run_code)
);
CREATE UNIQUE INDEX group_restamps_current ON group_restamps(group_id) WHERE voided_at IS NULL;
CREATE INDEX group_restamps_run ON group_restamps(run_code, group_id);

CREATE TABLE group_witnessed_stubs (
    restamp_id bigint NOT NULL REFERENCES group_restamps(id) ON DELETE CASCADE,
    stub_serial integer NOT NULL CHECK (stub_serial BETWEEN 1 AND 1000199),
    PRIMARY KEY (restamp_id, stub_serial)
);
