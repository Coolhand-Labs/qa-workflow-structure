-- Build stage 7: the poller and failure drills.

-- One failed attempt per run. A run that hangs past its claim expiry is
-- recorded as an expired claim by the server that takes the ticket over;
-- if it then finishes late, the same row becomes a late finish instead of
-- a second failure, so one slow run never counts twice.
CREATE UNIQUE INDEX failed_attempts_run ON failed_attempts (run_id);

-- TechOps alerts already sent for tickets that hit the failed-attempt
-- cutoff, so each poll doesn't email about them again. One alert per
-- ticket per status window.
CREATE TABLE cutoff_alerts (
    ticket_id    text NOT NULL,
    ticket_key   text NOT NULL,
    window_start timestamptz NOT NULL,   -- when the ticket entered the status it is stuck in
    sent_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ticket_id, window_start)
);
