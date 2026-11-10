-- Each Pass Review or Fail Review is recorded once (Nov 10, 2026).
--
-- The listener reads whether a review just happened from the ticket's own
-- status history, not from the webhook body, so any delivery for the ticket
-- (or the poller) records it, even when Azure DevOps delivers events late or
-- out of order. review_window_at is when the ticket entered the status that
-- recorded the outcome; a second sighting of the same window changes nothing
-- and sends Coolhand nothing more.
ALTER TABLE plan_versions ADD COLUMN review_window_at timestamptz;
