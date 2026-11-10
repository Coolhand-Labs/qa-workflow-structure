-- Coordination database: the source of truth for who is working a ticket.
-- Jira custom fields only mirror this for visibility. See "Triggering and
-- recovery" in qa_workflow_plan.md.

-- One row per ticket: the lock. Claiming is a single conditional
-- INSERT ... ON CONFLICT ... WHERE (released or expired), so exactly one of
-- any number of concurrent claimers wins.
CREATE TABLE claims (
    ticket_id   text PRIMARY KEY,          -- Jira issue ID (stable even if the key changes)
    ticket_key  text NOT NULL,             -- e.g. QA-1, for people reading the table
    run_id      uuid NOT NULL,
    claimed_by  text NOT NULL,             -- listener instance that won the claim
    claimed_at  timestamptz NOT NULL,
    expires_at  timestamptz NOT NULL,
    released_at timestamptz                -- NULL while the claim is live
);

-- One row per agent run, kept forever. claims only holds the latest run per
-- ticket; this is the history the success metrics are computed from
-- (pickup time, run duration, duplicate concurrent runs).
CREATE TABLE runs (
    run_id           uuid PRIMARY KEY,
    ticket_id        text NOT NULL,
    ticket_key       text NOT NULL,
    mode             text NOT NULL CHECK (mode IN ('generate', 'revise')),
    trigger          text NOT NULL CHECK (trigger IN ('webhook', 'poller')),
    status_entered_at timestamptz NOT NULL, -- when the ticket entered its status (from Jira history)
    claimed_by       text NOT NULL,
    claimed_at       timestamptz NOT NULL,
    finished_at      timestamptz,
    outcome          text CHECK (outcome IN ('posted', 'posted_with_blockers', 'asked_for_feedback',
                                             'late_finish', 'expired', 'error'))
);
CREATE INDEX runs_ticket ON runs (ticket_id, claimed_at);

-- Late finishes and expired claims. Only failures after the ticket entered
-- its current status count toward the cutoff (the "status window").
CREATE TABLE failed_attempts (
    id          bigserial PRIMARY KEY,
    ticket_id   text NOT NULL,
    ticket_key  text NOT NULL,
    run_id      uuid NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('late_finish', 'expired_claim')),
    occurred_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX failed_attempts_ticket ON failed_attempts (ticket_id, occurred_at);

-- Every plan version posted to Jira, linked to the run that produced it, so a
-- review outcome arriving hours later reaches the right Coolhand trace.
CREATE TABLE plan_versions (
    ticket_id         text NOT NULL,
    ticket_key        text NOT NULL,
    version           integer NOT NULL,
    run_id            uuid NOT NULL REFERENCES runs (run_id),
    attachment_id     text NOT NULL,
    coolhand_trace_id text,                -- set once the Coolhand integration exists (stage 8)
    created_at        timestamptz NOT NULL DEFAULT now(),
    review_outcome    text CHECK (review_outcome IN ('pass', 'fail')),
    reviewed_at       timestamptz,
    PRIMARY KEY (ticket_id, version)
);
