# Lessons: what reviewers keep asking for

Rules about *how to write* test plans, learned from recurring review
feedback. Facts about DemoCare itself go in `system-knowledge.md`.

Each note: the rule, why it exists, tags, and where it came from. Notes are
added, changed or removed only through pull requests, by a person or by
Coolhand. The agent never edits this file during a run.

### LS-001 Put the time zone on every scheduling step
- **Rule:** Any scenario that books, moves or shows a visit time names the patient's and provider's time zones and states the expected time in each.
- **Why:** Reviewers repeatedly send back plans that check "the time is shown" without saying which time zone.
- **Tags:** scheduling
- **Source:** seed

### LS-002 Test the start of the visit, not just the booking
- **Rule:** When a story touches consent or licensing, include a scenario where the booking was valid but the check fails at visit start.
- **Why:** DemoCare re-checks consent and licensing when the visit starts (see SK-030), and that's where real defects show up.
- **Tags:** consent, licensing, video-visit
- **Source:** seed

### LS-003 "Flagged to ops" means a named queue and an owner
- **Rule:** Expected results that say something is flagged must name the Ops Console queue and check the item appears there.
- **Why:** "Ops is notified" can't be checked by whoever runs the plan.
- **Tags:** ops
- **Source:** seed

### LS-004 Use test hooks instead of waiting
- **Rule:** Scenarios involving expiry or elapsed time use the test environment's hooks (see SK-041), never "wait until tomorrow".
- **Why:** Plans with real waits can't run in one session.
- **Tags:** environment, licensing
- **Source:** seed

### LS-005 One behavior per scenario
- **Rule:** Split a scenario that checks several unrelated outcomes, so a failure points at one behavior.
- **Why:** Reviewers can't tell which acceptance criterion a combined scenario covers.
- **Tags:** all
- **Source:** seed
