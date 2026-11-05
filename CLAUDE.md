# CLAUDE.md

## Current phase: built; follow-ups only

All nine build stages in `qa_workflow_plan.md` are done (Oct 21, 2026), with a fresh-clone dry run passing. Remaining work is in the plan's "Open questions" (Coolhand feedback matching and repository access, among others). When a change reveals that the plan is wrong or incomplete, update the plan in the same change rather than letting code and plan drift apart. Before committing, run `make test` (both runtimes and the parity cases); for anything touching runs, claims or the poller, also `make drills` (free, stub model), under each runtime the change touches (`make runtime RUNTIME=java`).

## What this project is

A self-contained demo of using Jira to generate test plans automatically and reliably. The point is reliability (every story gets a plan, nothing is lost or duplicated, failures recover), not showing off Jira's own Automation feature, which we don't use. Moving a QA user story into test planning sends a webhook to our listener, which starts an agent that writes a test plan; a reviewer passes or fails it in Jira, and failures trigger a revision using the review comments. Coolhand Labs (third-party, coolhandlabs.com) observes traces, feedback and outcomes and proposes generator improvements as PRs. `qa_workflow_plan.md` is the source of truth for the design.

## Ground rules from the plan

- **Writes plans only.** The system never executes test plans.
- **No PHI or PII**, ever, in stories, comments, actors or examples. All data is fictional and follows the fake-data conventions in the plan's "Demo content" section (`example.com` emails, 555-01xx phones, `TEST-` IDs). This binds the content we write; at runtime the system never polices what people enter (values they give, like a carrier or member ID, reach the plan unchanged).
- **Dummy content only.** We write our own concise best-practice templates, compliance rules and examples. No client materials, skills library or existing agents; `generator/` and `app/agent/` (and its Java twin in `app-java/`) are the sample agent areas.
- **Claude never touches Jira directly.** Our code (either runtime) does all Jira I/O; Claude receives context and returns text.
- **One command to run.** A fresh clone plus `.env` keys and `make demo` must give a running Jira (Data Center in Docker, timebomb license) and the full system.
- **Postgres is the coordination source of truth** (claims, failed attempts, plan versions). Jira custom fields are visibility mirrors only.
- **Two feature-identical runtimes.** The listener, poller and agent exist in Python (`app/`) and Java (`app-java/`, Java 25 on Amazon Corretto), picked by `APP_RUNTIME`. A behaviour change lands in both in the same change. Prompts, schemas, the request label and migrations live once in `shared/`; the generator material in `generator/`. After an intended change, `make parity-cases` rebuilds `tests/parity/cases.json` from Python and Java must match it. Jira setup, the load balancer, smoke tests, drills and metrics exist once, in Python.
- **`coolhand-java/` is Coolhand Labs' module.** Coolhand's Java SDK, modelled on coolhand-node, kept standalone (no imports from or mentions of the demo) as the contents of github.com/Coolhand-Labs/coolhand-java, where we contribute it.

## Vocabulary

- **Statuses (4):** Ready for Test Planning, Generating, In Review, Revising. Backlog and Ready for Development sit outside the workflow.
- **Transitions (verbs, Title Case):** Start Test Planning, Begin Generation, Submit for Review, Pass Review, Fail Review, Resubmit for Review.
- **Generate run / revise run:** one stateless agent execution, triggered by entering Generating or Revising.
- **Claim:** a row in the `claims` table that gives one run exclusive ownership of a ticket; expires after 15 minutes.
- **Failed attempt:** a late finish or an expired claim. Hitting the self-check cap is not a failed attempt.
- **Generator source material:** everything in `generator/` (templates, compliance rules, criteria, examples, memory). Coolhand PRs change only this.

## Planned repository layout

See "Repository layout" in `qa_workflow_plan.md`: `jira/` (triggers and Jira config), `generator/` (templates and source material), `shared/` (what both runtimes read), `app/` (Python listener and agent), `app-java/` (the Java runtime), `coolhand-java/` (Coolhand's Java SDK), `stories/`, `drills/`, `tests/`.

## Writing style for the plan

Keep transition names as Title Case verbs. When a decision is made, write it into the plan (not just chat), and record unresolved items under "Open questions".
