# QA Test Plan Generation — Jira Workflow Plan

Oct 13, 2026 · @Keith Weinberg · Updated Nov 24, 2026

QA user stories in Jira drive automated test plan creation, with a human review checkpoint and a continuous-improvement layer on top. The same system also runs on Azure DevOps with a Java agent, on Jira with a C# agent, on Jira Cloud in Azure, and on Linear (see Demos).

## Overview

The system has three layers that work together:

1. **Generation** — an agent picks up a QA user story and creates the test plan.
2. **Per-ticket revision loop** — when a review fails, the agent revises the plan using the Jira comments left during review as its feedback.
3. **Improvement layer** — Coolhand Labs passively observes review comments and pass/fail rates across tickets over time, and suggests changes to how the generator itself works. It tunes the generator; it does not edit individual plans.

## Demos

Decided Nov 10, 2026: the repository is a master directory holding demos of the same system. A third, `jira-csharp/`, was added Nov 12, 2026, a fourth, `jiracloud-python/`, on Nov 13, 2026, and a fifth, `linear-python/`, on Nov 24, 2026.

| Demo | Ticketing system | Listener, poller and agent | Ports |
| --- | --- | --- | --- |
| `jira-python/` | Jira Data Center, local in Docker | Python | 8080, 8090, 8025 |
| `azuredevops-java/` | Azure DevOps Services, in the cloud | Java 25 (Corretto), Coolhand's coolhand-java SDK | 8190, 8125 |
| `jira-csharp/` | Jira Data Center, local in Docker (its own instance) | C# (.NET 10), Coolhand's coolhand-csharp SDK | 8280, 8290, 8225 |
| `jiracloud-python/` | Jira Cloud (the user's site) | Python in Azure Kubernetes Service, an OpenAI model in Azure AI Foundry | 8325 (mail, port-forwarded) |
| `linear-python/` | Linear (the user's workspace) | Python, local in Docker | 8490, 8425 |

Most of this plan describes the Jira demo, which was built first. The Azure DevOps demo has the same workflow, guarantees and drills; how it maps onto Azure DevOps is in "Azure DevOps + Java demo" below. The C# demo is the Jira demo with its runtime in C#; see "Jira + C# demo". The Jira Cloud demo runs the Python agent in Azure against Jira Cloud and a Foundry model; see "Jira Cloud + AKS + Foundry demo". The Linear demo runs the Python agent locally against Linear; see "Linear + Python demo".

- **Each demo runs on its own.** Each has its own Makefile, compose project (`qa-demo`, `qa-demo-ado`, `qa-demo-cs`, `qa-demo-jc`, `qa-demo-lin`), `.env` and `.state/`, and its commands are run from its directory. Their ports and container names differ, so they can all run at once. Some files are duplicated between the demos, such as the drills and the story reader; that is accepted to keep them independent.
- **Shared material is read live by every demo.** These live once at the top level and are mounted read-only into each demo's containers, so an edit changes them all:
  - `shared/agent/`: system prompts, output schemas, the request label, the Coolhand workload, the critic severities.
  - `shared/db/migrations/`: the coordination schema.
  - `generator/` and `stories/`; the seed stories moved from `stories/seed/` to `stories/seed/`.
  - The prompts say "user story", not "Jira user story".
- **Parity cases keep the agents the same.** `make parity-cases` in `jira-python/` rebuilds `shared/parity/cases.json` from the Python agent. The cases cover everything that reaches Claude (every request in full stub-model runs), plan assembly and parsing, review rounds, poller alerts and Coolhand feedback. The Java agent's `ParityTest` must match them. Cases about Jira itself (webhook bodies, Jira time formats, the JQL query) don't apply to the Java side. The announcement comment is compared with its markup removed, because Jira markup and Markdown differ. The C# agent's `ParityTests` must match every case exactly, Jira ones included, since that demo also uses Jira.

## Scope and assumptions

- **Demonstration system.** This build demonstrates using Jira to generate test plans automatically and reliably: every story moved into test planning gets a plan, none are lost or done twice, and failures recover on their own. It is not a production deployment. Where production would differ (for example a managed database), the plan says so.
- **Self-contained, one command.** Someone clones this repository and runs one command to get a running Jira and the full system, with three stories ready to go (see Demo deployment).
- **Writes plans only.** The system generates and revises test plans. It does not run them: creating test actors, executing scenarios and tearing down are described *in* the plan for whoever runs it later, and nothing in this system performs them.
- **No PHI or PII.** By rule, demo tickets, comments, test actors and data contain no protected health information or personally identifiable information. Every actor is fictional. Telemedicine compliance rules serve only as a source of test scenarios.
- **People keep PHI and PII out; the system doesn't police it.** Decided by the product owner (Oct 22, 2026). The no-PHI rule is an operating rule for the people writing stories and comments. The agent never flags, rewrites or removes values they give, such as an insurance carrier (for example Aetna) or a member ID, and these go into the plan as written. The fake-data conventions apply only to values the agent makes up and to the demo content we write.
- **All content is dummy content we create.** Templates, compliance rules, examples and stories are written for this repository (see Demo content). No client materials, skills library or existing agents are used; the repository's own `generator/`, `jira-python/app/agent/`, `azuredevops-java/app/.../agent/` and `jira-csharp/app/QaDemo/Agent/` directories are the sample agent areas.
- **Coolhand Labs is a third-party product** ([coolhandlabs.com](https://coolhandlabs.com)). We integrate with it and do not build it. It is optional in the demo: without a Coolhand API key, everything else runs and the improvement layer is simply off.

## Jira statuses

Four workflow statuses carry a story through test planning:

- **Ready for Test Planning**: the story is ready. Entering this status starts test planning.
- **Generating**: the agent is creating the test plan.
- **In Review**: the test plan is waiting for review.
- **Revising**: the review failed, and the agent is regenerating the plan from the review comments.

Two statuses sit at either end and are not part of this workflow: **Backlog** (before) and **Ready for Development** (after). The demo's Jira includes them so the full path can be shown.

**Pass Review and Fail Review are transitions, not statuses.** The reviewer uses **Pass Review** to move the ticket from In Review to Ready for Development, or **Fail Review** to move it to Revising. The reviewer is a human at first. Later it could be a separate review agent with its own Jira account and the Reviewer role, using the same transitions, with no change to the workflow.

## Transitions and triggers

Each status change fires the next step:

- Entering **Ready for Test Planning** sends a webhook to the listener. The listener claims the ticket, runs Begin Generation to move it to **Generating**, and starts a generate run (see Triggering and recovery). This takes about 3 seconds. We don't use Jira Automation for this move: in the spike it took about 30 seconds, and it is one more Jira feature to configure without making generation any more reliable.
- When generation completes, the agent moves the story to **In Review**.
- The reviewer picks a transition: **Pass Review** moves the story to **Ready for Development**; **Fail Review** moves it to **Revising**.
- Entering **Revising** re-triggers the agent — this time with the review comments as input — and it sends the story back to **In Review**.
- The In Review → Revising → In Review loop repeats until the plan passes.

### People and the agent as different users

People and the agent coexist on the board, so they act as different Jira users and the assignee shows who is working on a ticket (decided Oct 22, 2026):

- **The agent is its own user,** `qa-agent` ("QA Test Plan Agent"). Every Jira write it makes uses that user's personal access token.
- **Tickets start unassigned.** The QA project's default assignee is Unassigned, so new tickets, including the three seed stories, start with nobody assigned.
- **Entering Ready for Test Planning or Revising unassigns the ticket.** A post-function on Start Test Planning and on Fail Review clears the assignee, so the agent can pick the ticket up. A reviewer assigned while reviewing is cleared by Fail Review.
- **The agent assigns itself while it works, only if the ticket is unassigned.** A ticket left assigned to `qa-agent` by a crashed run counts as its own. When the run is done, the agent unassigns the ticket just before moving it to In Review. It reads the assignee fresh first, so a person who took the ticket mid-run keeps it.
- **A person assigned to a Revising ticket means to work on it.** The agent doesn't start a revise run on it, from either the webhook or the poller. When the person unassigns it, the agent picks it up at once: an assignee change made by a person is a trigger, while the agent's own assign and unassign are ignored. `make metrics` counts these entries as "taken by a person", not stranded.
- **Assignment is visibility, not coordination.** The Postgres claim still decides who may write. A failed assign or unassign is logged and never stops a run.
- **Re-checked after claiming.** A run re-reads the ticket after winning the claim and lets the claim go if the ticket has moved on in the meantime. This came out of testing: the agent's own unassign once let a second copy read a ticket that was still in Generating, then claim it the moment the first run released its claim.

&#91;embedded content: test planning workflow · 4 states, 1 review loop\]

### Jira transition rules

Each row is one transition: the statuses it connects, what fires it, any condition that must hold, and what happens next. Jira's own job on every automated step is to fire a webhook. The actions in the last column are done by the listener or the agent run when the webhook arrives, not by Jira post-functions. The one exception is unassigning the ticket on entering Ready for Test Planning or Revising (see People and the agent as different users).

| Transition | From → To | Trigger | Condition | What happens next |
| --- | --- | --- | --- | --- |
| Start Test Planning | Backlog → Ready for Test Planning | Manual, by QA or automation when story is refined | None. Missing acceptance criteria are flagged by the agent, not blocked (see Gather context) | Post-function unassigns the ticket. Webhook to the listener, which claims the ticket and runs Begin Generation |
| Begin Generation | Ready for Test Planning → Generating | Auto, made by the listener right after claiming the ticket | The listener holds the claim | The listener starts a generate run under the same claim. The webhook for entering Generating arrives too, but the live claim means it is ignored |
| Submit for Review | Generating → In Review | Auto, made by the agent when it posts the plan | Plan version 1 attached | Agent sets `test_plan_version` and the generated timestamp; reviewer is notified |
| Pass Review | In Review → Ready for Development | Manual, reviewer approves | Reviewer role | Webhook to the listener, which records the pass in `plan_versions` and reports it to Coolhand |
| Fail Review | In Review → Revising | Manual, reviewer rejects | Reviewer role. A transition screen asks for a comment (Jira drops comments on transitions without a screen) | Post-function unassigns the ticket. Webhook to the listener, which records the fail in `plan_versions`, reports the fail and the review comments to Coolhand, then claims the ticket and starts a revise run |
| Resubmit for Review | Revising → In Review | Auto, made by the agent when it posts the revised plan (or, with no feedback, after asking the reviewer for comments) | A new plan version attached, or a request-for-feedback comment posted | Agent sets `test_plan_version` and the generated timestamp; reviewer is notified |

## Plan storage and versions

Every plan the agent posts is a new, numbered version. Old versions are never overwritten.

- **Stored as Jira attachments.** Each version is a Markdown file attached to the ticket, named `test-plan-<TICKET>-v<N>.md` (for example `test-plan-QA-123-v2.md`). Jira attachments can't be edited in place, so the version history is kept for free, and the reviewer can open any version without leaving the ticket. Confluence would give nicer rendering, but it adds a second system to set up and permission, which this demo doesn't need.
- **Current version field.** A Jira custom field, `test_plan_version`, holds the number of the latest version so the reviewer always knows which file to read.
- **Announcement comment.** With each version the agent posts a short comment linking the attachment. For a revision, the comment lists each review comment and how the new version addresses it, or why it doesn't.
- **Recorded in Postgres.** A `plan_versions` table (`ticket_id`, `version`, `run_id`, `attachment_id`, `created_at`, `review_outcome`) links each version to the run that produced it. This is how a review outcome and its comments, arriving hours later, get attached to the right Coolhand trace. `review_outcome` is filled in when the reviewer uses Pass Review or Fail Review. The latest review wins: after a Fail Review with no comments the same version goes back to review, and the next outcome replaces the first. Stage 8 reports every review to Coolhand as it happens, so no history is lost.

## Feedback source

The revision feedback comes from the Jira comments left on the ticket during review. When a review fails and the ticket enters **Revising**, the agent reads those comments and uses them to revise the plan. The comments are the single source of truth for what needs to change on that ticket.

**Which comments count.** A comment counts as review feedback if:

- it was created during the **latest In Review window**, between the ticket entering In Review (from the Jira status history) and the Fail Review transition, and
- it was **not written by the agent**. The agent posts through a dedicated Jira service account, so its own comments (missing acceptance criteria flags, timeout notices, version announcements) are filtered out by author.

Any human's comment in that window counts, not only the reviewer's, so a developer who weighs in during review is heard too. A comment typed on the Fail Review screen is saved with the transition and can be timestamped a moment after it, so the window ends 10 seconds after Fail Review.

**What a revise run receives.**

- **The current plan version.** The agent revises it instead of starting over, so parts the reviewer didn't object to stay stable.
- **The latest round's comments.** These are the changes it must make.
- **Earlier rounds' comments and the agent's responses**, as history only. This stops a revision from undoing a fix made in an earlier round. If an old comment conflicts with a newer one, the newer one wins.
- **The story, acceptance criteria and compliance rules**, as in a generate run.

**No feedback.** Fail Review should require a comment: the transition screen asks for one. If a ticket still reaches Revising with no human comments in the window (for example, someone moved it by hand), the revise run doesn't guess. It posts a comment asking the reviewer what to change, creates no new version, and moves the ticket back to In Review. This doesn't count as a failed attempt. A ticket moved to Revising by hand before it ever had a plan gets a first plan, written as a generate run would, and then Resubmit for Review.

**Sent to Coolhand.** The same set of comments is reported to Coolhand as human feedback on the plan version that was reviewed, together with the fail outcome.

## Improvement layer (Coolhand Labs)

Coolhand Labs ([coolhandlabs.com](https://coolhandlabs.com)) is a third-party platform that monitors AI agents in production, analyzes their LLM calls along with human feedback and outcome signals, and delivers suggested fixes as pull requests. It sits on top of the live loop and works passively over time. It does not edit individual test plans.

**What we send it.** Coolhand learns from data we push to it, not by reading Jira itself:

- **LLM traces.** Every Claude call (generate, revise, fix, critic) is captured by Coolhand's Python SDK (`coolhand`, pinned to 0.13.1; 0.10.0 was the first release that hooks `httpx2`, which the Anthropic SDK uses). It is imported once when the listener starts and records calls from the HTTP layer, with no changes at the call sites. This is the SDK's global monitoring: the bare import creates the process-wide client from `COOLHAND_API_KEY` (the Java and C# demos use `Coolhand.global()` / `Coolhand.Global` and the SDK's Anthropic integration the same way), and `COOLHAND_SILENT=false` in `.env` turns on its verbose logging in every demo. Each call is labelled with a workload (`qa-test-plan-agent`) and a template per call type (`qa-test-plan-agent/generate`, `/revise`, `/fix`, `/critic`), so Coolhand can tell the agent's steps apart. Coolhand matches calls by their content, so every call also carries the same fixed XML label at the top of its system prompt (`<request_metadata>` with company `DemoCare`, category `QA` and agent `QA test plan agent`), with an instruction that it is for logging only. Every output schema starts with a matching `request_metadata` field whose values are fixed by the schema, so each answer returns the label too; the agent drops it before using the answer. The label is the same on every call, so it doesn't break the prompt cache (`app/agent/llm.py`). The Anthropic API key header is masked before anything is sent, and only Claude API traffic is captured: Jira, Postgres and email don't go through that HTTP client.
- **Human feedback.** On Fail Review, the review comments of that round (see Feedback source for which ones count) are sent as a "dislike" with the comments as the explanation. They are matched to the Claude call that last changed the reviewed plan version's sections, through its Anthropic request ID, stored in `plan_versions.coolhand_trace_id`.
- **Outcome signals.** Pass Review is sent the same way as a "like", which gives pass/fail rates across tickets and versions.

Feedback is sent by the listener in the background when the webhook arrives, so a slow or unavailable Coolhand never holds up the review flow, and errors are logged rather than raised. Without `COOLHAND_API_KEY` in `.env`, nothing is loaded or sent. Code: `app/listener/main.py` (the import), `app/agent/improvement.py` (labels and feedback), `app/listener/dispatch.py` (reporting each review).

From these it spots recurring patterns, not one-offs, in what reviewers flag and what fails. It then proposes changes to the generator's source material as pull requests. The PR is the human gate: nothing touches the generator until a developer merges it, and every change can be reviewed and reverted.

**What it changes.** It targets four artifacts, all files in this repository's `generator/` directory (see Repository layout): the test plan and test actor templates, the generator's memory, its example sets, and its critic criteria. The agent loads these files on every run, so a merged PR takes effect on the next run with no other change. For Coolhand to open PRs, the person running the demo pushes their copy of this repository to GitHub and connects Coolhand to it.

**Open questions:**

- **Answered:** the SDK accepts feedback after the fact (`create_feedback`), matched on the provider's request ID, which we store per plan version.
- **Feedback matching unconfirmed.** In the first real run (QA-16, Oct 21, 2026) all three reviews were accepted, but the response's `llm_request_log_id` was empty, so the link to the traced call couldn't be confirmed from here; reading logs back needs a non-public key. Check in the Coolhand dashboard that feedback appears on the right calls. If it doesn't, add `original_output` (the call's raw text) as a second matching field.
- **Pull requests.** Coolhand needs access to the GitHub repository to open PRs against `generator/`. The demo's repository is `Coolhand-Labs/qa-workflow-structure` (private); the commits are pushed to it (Oct 22, 2026) and we have write access. What remains is for an admin of that repository to connect it in Coolhand.
- Plan tier. Free allows 5 suggestions/week and charges $2 per PR, which is likely enough for a demo.

## Test plan template

The agent fills this template for every QA user story. The template lives at `generator/templates/test-plan.md`. Sections:

1. **Scope** — what this story covers and what is explicitly out of scope.
2. **Preconditions** — the environment, the telemedicine subsystems that must be present, and the system state and configuration required before the test runs.
3. **Test actors and data** — the fake users this plan needs (see below). Each plan creates its own throwaway set and tears it down at the end; no shared fixtures across plans.
4. **Test scenarios** — the cases to run, each with steps and expected results.
5. **Teardown** — removing the throwaway actors and any data they created.

### Test actors and data

Telemedicine tests need realistic actors across roles. Per plan, the agent specifies which roles it needs, how many of each, and the attributes that matter for the story. The actor templates live at `generator/templates/test-actors.md`:

- **Patients** — demographics, insurance status, medical history flags, consent state.
- **Providers** — specialty, licensing and state coverage, availability, credentialing status.
- **Ops personnel** — role and permission level, queues or regions handled.

Every actor is fake, scoped to this plan, and removed at teardown.

## Agent design

The agent turns a user story into a filled template in three stages, with a self-check before it posts.

&#91;embedded content: test plan agent · 3 stages, 1 self-check loop\]

### 1. Gather context

The agent works from a deliberately narrow set of inputs, so plans stay specific rather than generic:

- **The user story** — always.
- **Acceptance criteria already in the ticket** — used when present, but the agent does not assume they exist and never invents them.
- **Telemedicine compliance rules** — the one standing reference, always in context (`generator/compliance/`).
- **In revise mode only:** the current plan version and the review comments, current round and history (see Feedback source).

Alongside these inputs, the agent loads the generator's source material from `generator/`: templates, memory, examples and critic criteria. This is where Coolhand's merged suggestions take effect. When a ticket has no acceptance criteria, the agent still generates from the story and compliance rules, but posts a comment flagging the thin input. The plan is never blocked; the gap is just made visible, which also nudges people toward better-specified tickets over time. This flag comment is the agent talking to humans, and is separate from the review comments that feed the revision loop.

#### Generator memory

Generator memory is what an experienced tester knows that isn't in the ticket, the templates or the compliance rules. It lives in `generator/memory/` as two Markdown files:

- **`system-knowledge.md`: how the product works.** The demo needs a product to write plans against, so this describes a fictional telemedicine platform: its subsystems (scheduling, video visit, e-prescribing, billing, ops queues), how they depend on each other, the roles and permissions that exist, and the quirks a tester learns from experience (for example, "a video visit can't start until the provider's state license is verified for the patient's location"). This is what the critic checks *Actor realism* and *Required subsystems* against: "the real system" means this file. It also answers a question from the original plan, whether human plan writers do better because they know the system's interfaces: this file is where that knowledge is written down for the agent.
- **`lessons.md`: what reviewers keep asking for.** Short, actionable rules learned from recurring review feedback, for example "Scheduling scenarios always include a patient and provider in different time zones." These are rules about how to write plans, not facts about the product.

**Note format.** Each note is a few lines: the rule or fact, why it exists, which areas it applies to (tags such as `scheduling` or `consent`), and where it came from (seed content, a human edit, or a Coolhand PR). Keeping each note small and sourced makes Coolhand's PRs easy to review: a PR adds, changes or removes specific notes.

**How the agent uses it.** Both files are loaded on every generate and revise run, in full. Memory is deliberately small: a test fails if the two files together go over a size budget (about 3,000 words), so it never crowds out the story. When it gets close, a person or a Coolhand PR consolidates notes instead of adding more.

**How it changes.** Memory is changed only through pull requests, by Coolhand or by a person. The agent never writes to it during a run. That keeps runs stateless and keeps the PR as the single human gate on everything that shapes the generator.

**Seed content.** We write `system-knowledge.md` in full as part of the demo content, and `lessons.md` with a handful of starter notes. Both follow the fake-data conventions.

#### How the generator learns

The agent doesn't learn across tickets by itself. Every run is stateless, and the Claude API keeps nothing between calls. Learning happens at two speeds:

- **Within one ticket: immediately.** A revise run gets that ticket's current plan, the latest review comments and the earlier rounds' history (see Feedback source), so each version responds to what the reviewer asked for.
- **Across tickets: only through merged PRs.** A lesson from one ticket reaches other tickets only once it is written into `generator/` (memory, templates, examples or criteria). Coolhand proposes these changes after it sees a pattern across tickets, and a developer merges them. Realistically this takes days, not minutes. Until then, a later ticket can repeat a mistake a reviewer already flagged on an earlier one.

This is deliberate. Every behavior the generator learns is a reviewable, revertible change, and a single unusual review comment can't spread to every future plan. Two faster options were considered and set aside for the demo: pulling recent passed plans and review comments from other tickets into each run (immediate, but ungated and harder to test), and having the agent open its own PRs with draft `lessons.md` notes after failed reviews (gated, but overlaps with Coolhand and adds noise from one-off comments).

### 2. Generate the plan

The agent fills the template section by section, in an order where each section feeds the next:

1. **Scope** first — this gates everything else.
2. **Scenarios** — driven by the scope and acceptance criteria.
3. **Preconditions** — the environment, required telemedicine subsystems and starting system state that the scenarios need in order to run.
4. **Test actors and data** — derived from what the scenarios actually need.
5. **Teardown** — derived from the actors and data created.

This ordering keeps the sections consistent: preconditions, actors and teardown fall out of the scenarios rather than being guessed separately. The generation order differs from the template's reading order (Scope, Preconditions, Actors, Scenarios, Teardown). The agent generates in dependency order and assembles the output in template order. Compliance rules act as a scenario source — consent, provider licensing by state, and data handling each imply test cases — but only where the scope touches them. A story that does not go near those areas gets no compliance scenarios padded in; scope decides.

### 3. Self-validate

Self-validation is two passes, run inside the Generating or Revising status — no new Jira status. The structural checks run first; a separate critic step, not the generator grading its own draft, then looks at the finished plan with the acceptance criteria in hand:

- **Structural checks** — objective and cheap: every section filled, every acceptance criterion maps to at least one scenario, every actor referenced is defined and torn down.
- **Substantive critic pass** — a fresh-eyes review of quality: are the scenarios meaningful, do they cover edge cases and negative paths, is the test data realistic for the story.

In a revise run, the critic and the fix rounds get every review comment so far along with the story. Reviewers add requirements in comments (for example "one patient has Aetna insurance"), and a plan that follows them must not be judged against the story alone. (Before Oct 22, 2026 the critic saw only the story and kept stripping out reviewer-requested details as unsupported.)

If either pass finds gaps, the agent loops back and revises before posting. A clean plan posts to the ticket and moves it to In Review, where the reviewer (human, or later a review agent) is the second level of review.

#### Bounding the loop

The self-check loop is bounded so a run always finishes and never strands a ticket:

- **Iteration cap.** At most 3 iterations per run (configurable): the initial draft plus up to 2 fix rounds. Each fix round changes only the sections the checks flagged, using the critic's findings as input, instead of regenerating the whole plan.
- **Time budget.** The run doesn't start another iteration if doing so risks going past the claim expiry. The default budget is 4 minutes of the 5-minute expiry (configurable, and always less than the expiry). Live Sonnet runs take about 90 to 110 seconds. This keeps the self-check from turning a slow run into a late finisher.
- **When the cap or budget is hit with blockers remaining**, the agent posts its best draft anyway and moves the ticket to In Review:
  - An **Unresolved critic blockers** section at the top of the plan lists each remaining blocker and what the critic found.
  - A custom field (`critic_blockers_unresolved`, true/false) is set so these plans can be counted and filtered.
  - The reviewer decides: Pass Review if the blockers are acceptable, or Fail Review with comments, which starts a normal revise run.
- **This is not a failed attempt.** It doesn't count toward the failed-attempt cutoff, because the run finished and produced a plan. Failed attempts are reserved for runs that crash, hang or finish late.
- **Same rules in revise mode.** Revise runs use the same cap, budget and fallback.

#### Company policy conflicts

The compliance rules in `generator/compliance/` are DemoCare company policy (for example: DemoCare never prescribes narcotics, RX-4; a patient may only see a provider licensed in their current location state, LIC-1). Sometimes a story or review comment asks for something policy forbids, or a plan treats a violation as allowed. That plan may be invalid, and the reviewer must notice it at once (decided Oct 22, 2026):

- **Two independent sources.** The writer lists every conflict it sees in a `policy_conflicts` field on each generate, revise and fix call. The critic has a check for the same thing, CR-6, with its own severity, **Flag**. A scenario that checks DemoCare *refuses* the forbidden thing is good testing, not a conflict.
- **Shown first, never fixed away.** Conflicts go in a **WARNING: possible company policy conflicts** section at the very top of the plan, above Unresolved critic blockers. The Jira announcement comment also opens with the warning. Flags never trigger a fix round, because the story itself may ask for the conflict and only a person can settle that.
- **Follows the final plan.** The warning lists the writer's conflicts from the call that produced the posted sections, and the critic's flags from its review of those same sections.
- **Covered by a drill.** `make drill-policy-warning` runs `stories/13-narcotic-prescription.md`, a story asking for narcotic prescriptions.

Plans posted with unresolved blockers are also a strong signal for Coolhand. Repeated blockers of the same kind point to a gap in the templates, examples or criteria, which is exactly what its PRs target.

#### Critic checklist

The critic runs after the structural checks pass, so it judges quality rather than re-checking completeness. A small set of pointed checks, each with a severity. The checklist lives at `generator/criteria/`, so Coolhand can propose changes to it:

| Check | What it asks | Severity |
| --- | --- | --- |
| Coverage | Every acceptance criterion (where present) and every in-scope compliance area has a scenario that genuinely exercises it, not just names it | Blocker |
| Required subsystems | The plan specifies the environment and which telemedicine subsystems must be present (scheduling, video visit, e-prescribing, billing, etc.) for the scenarios to run | Blocker |
| Actor realism | Test actors have the attributes the scenarios rely on, and nothing that doesn't exist in the real system (as described in `generator/memory/system-knowledge.md`) | Blocker |
| Negative and edge paths | Failure cases are covered, not just happy paths (unlicensed provider, expired consent, dropped connection mid-visit) | Minor |
| Specificity | Scenarios are concrete enough to execute, not vague gestures | Minor |

**Severity model.** Blockers trigger a fix round before the plan can post, up to the iteration cap (see Bounding the loop). Minor issues don't block. They are noted inline and carried into the plan as flagged caveats for the reviewer to weigh. This keeps a cosmetic nit from triggering a fix round, and gives the reviewer the critic's own reservations alongside the plan.

The required-subsystems check pairs with the template: the environment and required subsystems are specified in the **Preconditions** section, since the test environment must bring up the right modules or the test fails for the wrong reason.

## Runtime architecture

The agent is not a persistent process that watches Jira. It is a function that runs on a trigger. Only two small components are always on: the listener, which can run on several servers for redundancy, and a shared Postgres database for coordination.

&#91;embedded content: runtime architecture · listener, stateless run, batch improvement job\]

- **Listener service (always on, deliberately thin)** — receives Jira webhooks, backed by a slower poller that catches anything the webhooks miss (see Triggering and recovery below). It does three things: notices that a ticket needs the agent and starts a run on the server that won the claim; records review outcomes in `plan_versions` when Pass Review or Fail Review happens; and reports those outcomes and comments to Coolhand. Whether a review just happened is read from the ticket's status history (the latest change is In Review to Ready for Development or to Revising), not from the webhook body. So any delivery for the ticket, or the poller, records it, and a lost Fail Review webhook no longer loses the outcome. Each review is recorded once: `plan_versions.review_window_at` holds the status window that recorded it, and a later sighting of the same window, even after the next version exists, changes nothing and sends Coolhand nothing more (decided Nov 10, 2026, migration 003).
- **Postgres (shared coordination state)** — holds ticket claims and failed-attempt records so that every listener server agrees on who is working a ticket (see Triggering and recovery), plus the index of plan versions (see Plan storage and versions). The plan files themselves live in Jira.
- **Agent run (stateless, per transition)** — assembles the context (story, acceptance criteria, compliance rules, and in revise mode the current plan and review comments), loads the generator's source material from `generator/`, and calls the Claude API. It then writes the plan and any comments back to the ticket and transitions the status. When the run ends, nothing stays resident.
- **Division of labor** — your software owns everything stateful and side-effecting: Jira I/O, credentials, reading and writing tickets, moving statuses, retries. Claude owns the reasoning: turning inputs into a plan and judging it. Claude never touches Jira directly — it receives context and returns text — so the component with credentials and mutation rights stays firmly in your control.
- **One Jira boundary, two implementations** — all Jira reads and writes go through a single interface in `app/jira_client/`: read a ticket, its comments and status history; add a comment or attachment; set a field; run a transition; parse and verify an incoming webhook. Nothing else in the system knows which Jira it is talking to. The first build implements Jira Data Center (the self-contained demo). A Jira Cloud implementation can be added later without touching the listener, claims, poller or agent (see Jira Cloud below).
- **Coolhand Labs** — an external service, not a component we run. The agent run sends traces to it through the SDK. When a review passes or fails, the listener reports the comments and outcome for that plan version. Coolhand does its analysis on its own schedule and opens PRs against the `generator/` directory.

**Implementation language.** In the Jira demo everything is written in Python: the listener service, the poller and the stateless agent runs. (The Azure DevOps demo's are Java; see Azure DevOps + Java demo.) Python covers the web endpoint, the Jira client, scheduling, Postgres access, the Claude API calls and the Coolhand SDK.

**Model.** The agent uses Claude Sonnet 5.5 (`claude-sonnet-5-5`) with adaptive thinking at `high` effort for every call (generate, revise, fix and critic). It is cheaper and faster than Opus, which matters because every story costs at least a generate call and a critic call. `AGENT_MODEL` in `.env` switches it, for example to `claude-opus-5-5` for comparison.

### Triggering and recovery

Belt and suspenders: webhooks give speed, polling guarantees no ticket is stranded, and a claim with an expiry keeps agents from clashing. The listener and poller can run on several servers for redundancy, so every coordination decision goes through a shared Postgres database rather than local memory or Jira fields.

- **Webhooks (primary)** — a status change into Ready for Test Planning, Generating or Revising fires a webhook. If the ticket has no live claim, the listener claims it and starts work right away: from Ready for Test Planning it first runs Begin Generation, then a generate run; from Generating (for example, a ticket someone moved there by hand) it starts a generate run; from Revising it starts a revise run. Pass Review and Fail Review also fire webhooks so the listener can record outcomes. Jira may deliver the same webhook more than once, and with several servers behind a load balancer the copies can land on different servers. The claim (below) makes this harmless.
- **Claim on start, release on stop** — before starting a run, a server claims the ticket in Postgres. When the run finishes, it releases the claim. A ticket with a live claim is skipped by every other server, so no duplicate work.
- **Claim expiry** — configurable, 5 minutes by default. A claim that is older than the expiry and was never released is treated as abandoned: the previous run is assumed to have crashed or hung, and a new run may take over.
- **Poller (safety net)** — runs on a slower schedule with two independent, configurable settings, each 5 minutes by default (15 until Nov 10, 2026; shortened so recovery shows within a few minutes while people watch). State age: how long a ticket must sit unclaimed in Ready for Test Planning, Generating or Revising before the poller works it, using the same steps as the webhook path. Claim expiry: as above. Keeping these separate lets polling be the only mechanism in a deployment that can't or won't use webhooks, by lowering the state age.
- **One poller at a time** — every server runs the poller schedule, but each poll first takes a Postgres advisory lock. A server that can't get the lock skips that cycle. This prevents duplicate sweeps and duplicate TechOps alerts.
- **TechOps alert** — each poll that finds stuck tickets sends a monitoring email to a TechOps contact with the count of tickets found stuck because of agent slowness or failure, and why each was stuck (an expired claim, or no run started). A ticket over the failed-attempt cutoff is reported once per status window, not on every poll (the `cutoff_alerts` table).

**Atomic claim.** Claiming is a single conditional statement against a `claims` table (one row per ticket: `ticket_id` unique, `run_id`, `claimed_at`, `expires_at`, `released_at`). The statement inserts a row for the ticket, or takes over the existing row only if that claim was released or has expired, and returns whether this server won. Postgres guarantees that only one of any number of concurrent attempts succeeds, whether they come from duplicate webhooks, multiple servers, or a webhook and the poller at the same time. A server that loses the claim does nothing.

**Verified webhooks.** Any listener reachable from outside the Docker network (for example, behind a tunnel for Jira Cloud) must verify each webhook's signature before acting on it. Jira signs webhooks with a shared secret (an HMAC in the `X-Hub-Signature` header), and the listener rejects any request whose signature doesn't match. Without this, anyone who finds the URL could send fake status changes. The listener ignores the webhook body's claims about status anyway and re-reads the ticket from Jira before acting, so even a valid but stale webhook can't trigger the wrong work. In the self-contained demo the listener isn't reachable from outside, but it verifies signatures there too, so the same code path is tested. Build stage 1 confirmed that Jira 11 signs deliveries when the webhook's `configuration.SECRET` is set (a top-level `secret` field is silently ignored); the signature is `sha256=<hex>` in `X-Hub-Signature`.

**Mirrored to Jira for visibility.** After winning a claim, the run writes its run ID and start time to Jira custom fields, and the finish time when it releases. These fields are for people looking at the ticket. Postgres is the only source of truth for who holds a claim.

**Late finishers.** A run that goes past the claim expiry may finish after a replacement has started. Just before writing anything back to Jira, every run checks in Postgres that its `run_id` still holds the claim. If it doesn't, it:

- discards its output,
- writes a comment to the ticket saying it timed out, with the timestamp,
- notifies an ops user by email that a late finish occurred, and
- records a late-finish failure (see below).

There is a small remaining gap: a claim could expire between the check and the Jira write. Closing it fully would need Jira to support conditional writes, which it doesn't. For this demo we accept the gap. The time budget in Bounding the loop keeps runs well under the expiry, which makes it rare.

**Failed-attempt cutoff.** Two kinds of failure count toward the same limit: late finishes (reported by the run itself) and expired claims (a run that crashed or hung and never released, recorded by whichever server takes the ticket over). Once the current status window has more than 3 failed attempts (configurable), no further runs are started on that ticket in that status, from either webhooks or the poller. **One failed attempt per run:** a run that hangs past its expiry is recorded as an expired claim by the server that takes over, and if it then finishes late, the same record becomes a late finish rather than a second failure. A run that passes its expiry while nobody has taken over still holds its claim and may post; only a replacement makes it a late finisher. The poller lists these tickets in its TechOps alert as needing manual attention instead of retrying them.

**Counting only the current status window.** A ticket can bounce between In Review and Revising many times, and each entry into a status starts a new window. Failures from earlier windows never count:

- Every failed attempt is recorded in a Postgres `failed_attempts` table (`ticket_id`, `run_id`, `kind` (late finish or expired claim), `occurred_at`). The count is mirrored to a Jira custom field for visibility.
- Before deciding whether to start a run, the webhook path and the poller look up when the ticket entered its current status (from the Jira status history) and count only failures after that moment.
- Because the window is read from status history rather than reset by a run, it stays correct even when someone moves the ticket by hand.

**Where state lives.**

- **Postgres** holds the source of truth: claims, failed attempts and plan versions. In the demo it is a container of its own, separate from Jira's database, so the Postgres-outage drill can stop it without taking Jira down. In production it would be a managed instance with automatic failover. If it is unavailable, no new claims are made and no runs start. Tickets wait in Generating or Revising, and the poller picks them up once the database is back. Nothing is corrupted or duplicated.
- **Jira custom fields** hold only visibility mirrors: run ID, started at, finished at, failed-attempt count. These are fields, not statuses, so the four-status workflow is unchanged.

## Demo deployment

The ideal deployment is a self-contained demo: clone the repository, run one command, and get a running Jira plus the full system.

### What one command gives you

`make demo` (a thin wrapper around Docker Compose) does the following:

1. Checks `.env` for the required keys and stops with a clear message if one is missing. `ANTHROPIC_API_KEY` is required, unless `LLM_MODE=stub` is set for placeholder plans. `COOLHAND_API_KEY` is optional; without it the improvement layer is off.
2. Starts every container (see Containers below).
3. Waits for Jira to finish starting. A first start takes about 3 minutes; the command shows progress instead of looking hung.
4. On first start, runs the setup wizard over HTTP with the timebomb license, then configures Jira: the project, the statuses, the workflow (imported from `jira/workflow/`) and its scheme, the custom fields, the webhooks pointing at the listener, the agent's service account with its personal access token, a reviewer account, and the project board's columns (one per status, so the whole flow can be watched on the board). This step is idempotent, so running it again changes nothing. See Bootstrap spike results for how each step works.
5. Creates **three stories** in **Backlog**, with acceptance criteria and fictional content: the sample story QA-1 (booking with a provider licensed in the patient's state), QA-2 (prescribing only from the approved formulary, which never includes narcotics) and QA-3 (an on-demand consult gets the next free provider slot immediately). They are deliberately not moved into test planning, so the person running the demo can use Start Test Planning themselves and watch the trigger fire. Each has its own label, so a rerun finds it instead of creating it again, and an existing install gains any that are missing (added Oct 22, 2026).
6. Prints the URLs and demo logins: the Jira board, the mail viewer, and the listener's health page.

Other commands:

- `make open` opens the Jira board in the browser and prints the logins (`reviewer` for every transition a person uses, `admin` for administration). `make agent-logs` follows the listener copies and agent runs.
- `make story FILE=stories/<name>.md` creates a new story in Backlog from a Markdown file. Stories can also be written directly in the Jira UI. Either way, using Start Test Planning moves them into generation.
- `make down` stops everything and keeps the data. `make reset` wipes it back to a fresh first start.
- `make restart-jira` restarts Jira only, which also gives the timebomb license a fresh 3 hours.
- `make drill-<name>` runs one of the scripted failure drills (see Build stages).

### Containers

| Container | Purpose |
| --- | --- |
| Jira | Jira Software Data Center, from Atlassian's official `atlassian/jira-software` image |
| Jira database | Postgres, used only by Jira |
| Coordination database | Postgres for `claims`, `runs`, `failed_attempts` and `plan_versions`, kept separate from Jira's database |
| Listener (×2) | Two copies of the listener and poller, to demonstrate redundancy |
| Load balancer | nginx (1.27.3 or later, for upstream `resolve`), round-robining Jira's webhooks across the listener copies. Each copy is listed by its own container name, so a stopped copy only removes itself (see Build stages, stage 6). Host port 8090 by default, since 8000 is often taken |
| Mail catcher | Captures the ops and TechOps emails so they can be viewed in a browser instead of being sent |

Jira and the listeners share a Docker network, so webhooks go straight from Jira to the load balancer. No public URL or tunnel is needed.

### Running Jira locally

- **Data Center is the only option that runs locally.** Jira Cloud can't be self-hosted. Atlassian stopped selling new Data Center licenses, including trials, on March 30, 2026, and Data Center reaches end of life on March 28, 2029.
- **Version.** Jira Software Data Center 11.3 (the current LTS), from the official `atlassian/jira-software:11.3` image, with Postgres 16 for Jira's database.
- **Licensing uses Atlassian's developer "timebomb" license.** Atlassian publishes a 10-user Jira Software Data Center key for development and testing. Its expiry is stored as a duration (3 hours), not a date, and the 3 hours count from each Jira start. A restart gives a fresh 3 hours, so the demo has no hard session limit as long as Jira is restarted every few hours.
- **The key is not committed to the repository.** The key's own text says "not for production use… do not distribute this to customers." The bootstrap step fetches it from Atlassian's developer page when it runs, or the person running the demo pastes it into `.env`.
- **Demo-only security settings.** Jira 11 enforces two-step verification on password logins, disables basic auth, and asks admins to re-enter their password (WebSudo) for admin APIs. The demo starts Jira with two documented JVM flags, `-Datlassian.authentication.legacy.mode=true` and `-Djira.websudo.is.disabled=true`, so that bootstrap can log in once and create a personal access token. After that, the listener and agent use only that token (bearer auth). The README states that these settings are for a local demo only.
- **Memory.** Jira needs about 2 GB on its own. The spike ran comfortably with Docker Desktop set to 8 GB.
- **Fallback if local Jira stops working:** Jira Cloud (see Jira Cloud below). The spike showed it isn't needed now, so it isn't part of the first build.

### Jira Cloud

Jira Cloud is the fallback if local Data Center stops working, and the likely target for any real deployment. The core design carries over unchanged: listener, poller, claims, failed attempts, plan versions, agent, self-check loop, `generator/` and Coolhand. The four statuses, six transitions and the listener-driven Begin Generation work the same way. What changes is contained in a Cloud implementation of `app/jira_client/` and a Cloud version of the bootstrap.

**Reaching the listener.**

- Cloud can only send webhooks to a public HTTPS URL with a certificate from a trusted authority. Self-signed certificates are rejected. A laptop needs a real tunnel or a hosted listener. Without one, the listener runs in poller-only mode, which the design already supports (the poller sweeps Ready for Test Planning, Generating and Revising).
- Cloud retries failed deliveries with back-off, reportedly for up to 30 minutes, so duplicate and late deliveries are normal. The atomic claim already makes them harmless.

**What the Cloud implementation changes.**

| Area | Data Center (demo) | Cloud |
| --- | --- | --- |
| Bootstrap | Setup wizard, timebomb license, admin forms for statuses and workflow | No wizard or license. Statuses and workflows created over REST (the bulk workflow create endpoint), in a company-managed project |
| Auth | Personal access token (bearer) | Account email and API token, or an Atlassian service account |
| Identity | Usernames and user keys | Account IDs only. The agent's own comments are filtered out by its account ID |
| Text format | Plain or wiki text | API v3 uses Atlassian Document Format (structured JSON) for comments and descriptions, so reading review comments and posting ours needs conversion |
| Search | Classic JQL search | The newer JQL search endpoint with token-based paging. Cloud rate limits apply, so the poller keeps its queries small |
| Webhook registration | `/rest/jira-webhook/1.0/webhooks` | Cloud admin webhook API or admin UI, with a secret set |

**Plan tier.** On the Free plan, project permissions and roles can't be configured, and everyone with access acts as a project admin. The Reviewer role condition on Pass Review and Fail Review therefore can't be enforced on Free. A Cloud deployment that needs to control who reviews requires **Standard or above**. See also the open question on Free-plan validators.

### Bootstrap spike results (Oct 21, 2026)

A throwaway spike, run outside the repository, proved that every piece of Jira setup can be scripted against a fresh Jira 11.3 container. No database snapshot and no manual steps are needed.

| Setup step | Result | How |
| --- | --- | --- |
| Start Jira | Works. About 1 minute to first run on a cold start, about 1 minute per restart, and another minute before the admin APIs stop returning 503 | Official image; database settings through `ATL_JDBC_*` variables |
| Setup wizard (app properties, license, admin, mail) | Works with no browser | Plain HTTP form posts, 4 steps. The image has no variables for the license or admin account, so the wizard can't be skipped any other way. It must start by loading `/`, which goes through Jira's database step and loads Jira's default data; jumping straight to the first form leaves Jira without users or a dashboard |
| Timebomb license | Accepted and valid. Expiry was 3 hours after each restart | Wizard license step; checked through the license REST endpoint |
| API authentication | Works after the two demo-only JVM flags above | One session login, then a personal access token |
| Project | Works | REST (`gh-kanban-template`) |
| Custom fields | Works | REST. A field must also be on the project's screens before the REST API will set it; bootstrap adds it (screens listed with `GET /rest/api/2/screens`, no paging parameters) |
| Statuses | Works. Data Center has no REST endpoint for this | Admin form (`AddStatus`) |
| Workflow with the six transitions | Works. No REST endpoint for this either | Admin form that imports workflow XML (`ImportWorkflowFromXml`). The XML lives in `jira/workflow/`, so the README points at a readable file |
| Workflow scheme | Works | Created over REST; attached to the project with the 2-step admin form |
| Webhooks | Works. Delivered to a listener stub on the Docker network within about 3 seconds, with the status change (from and to) in the payload, and signed | REST at `/rest/jira-webhook/1.0/webhooks`, with the secret in `configuration.SECRET`. The older `/rest/webhooks/1.0/webhook` path returns 404 on Jira 11 |
| Fail Review comment screen | Works. Needed because Jira drops a comment sent with a transition that has no screen, and the UI shows no comment box | Admin form (`AddFieldScreen`), then the workflow XML points Fail Review at it |
| Reviewers role condition | Works. The agent can't use Pass Review or Fail Review; the reviewer can | `InProjectRoleCondition` in the workflow XML; role created and filled over REST |
| Automation rule | Works, but **not used** (see below) | REST import at `/rest/cb-automation/latest/project/GLOBAL/rule/import`, then enabled with a PUT to `…/rule/{id}` |

**Why the demo doesn't use Jira Automation.** The spike tested an Automation rule for Begin Generation. It worked, but imported rules start disabled and need a second call, statuses must be matched by ID (matching by name was accepted but never fired), and the rule ran from an asynchronous queue that took 32–33 seconds every time. The listener makes the same move in about 3 seconds, with nothing extra to configure in Jira.

**Webhooks are not retried, and Jira backs off from a failing listener.** When the listener is unreachable, Jira Data Center logs the failed delivery and drops it; it does not retry. After five failures in a row it also skips the webhook entirely for about 10 seconds ("Webhook failed too many times. Skipping this webhook for the next 9986ms"), so events during that window are lost too. This confirms that the poller is required, not optional: any listener restart or outage loses webhooks, and the poller is what picks those tickets up. It also means `make demo` must start the listener before anything changes tickets.

**Other things stage 1 ran into:** finishing the wizard restarts parts of Jira and drops existing sessions, so bootstrap logs in again afterwards; the license endpoint returns 406 unless the `Accept` header allows its own media type; and Jira can't replace an active workflow in place, so a changed workflow template needs `make reset`.

**License expiry, seen in stage 4 (Oct 21, 2026):** when the 3 hours run out, Jira refuses to create issues (REST returns 403: "You will not be able to create new issues until you renew your license"). `make restart-jira` restarts Jira for a fresh 3 hours. Whether transitions, comments and webhooks also stop wasn't checked. Planned mitigation: the listener checks the license expiry through REST and warns 15 minutes before it.

### Repository layout

The top-level README is an index of the demos; each demo's README explains its commands and where its triggers and agent code live.

```
README.md                  index of the demos and what they share
Makefile                   make test: every demo's tests
qa_workflow_plan.md        this plan

shared/                    read by every demo (mounted read-only)
  agent/                   system prompts, output schemas, request label, Coolhand workload, critic severities
  db/migrations/           coordination database schema
  parity/cases.json        the Python agent's outputs; the Java and C# agents must match them
generator/                 the generator's source material: what Coolhand PRs change (shared)
  templates/               test plan template, test actor templates
  compliance/              telemedicine compliance rules
  criteria/                critic checklist and severities
  examples/                example plans
  memory/                  system-knowledge.md (the fictional product), lessons.md
stories/                   example stories for `make story`; seed/ holds the three startup stories

jira-python/               the Jira + Python demo
  Makefile, docker-compose.yml, .env.example, README.md
  jira/                    everything that lives in Jira: workflow, webhooks, fields, bootstrap
  app/                     listener/, agent/, jira_client/, db/ (Python)
  deploy/load-balancer/    nginx config for the listener copies
  tests/                   unit, integration, smoke, parity (build_cases.py)
  drills/, scripts/        failure drills; metrics.py

azuredevops-java/          the Azure DevOps + Java demo
  Makefile, docker-compose.yml, .env.example, README.md
  ado/                     Azure DevOps setup and teardown (Python): process.json, bootstrap, pause, destroy
  app/                     Maven project: listener/, agent/, tickets/ (the interface), ado/ (Azure DevOps)
  deploy/load-balancer/    nginx config for the listener copies
  tests/smoke/, drills/, scripts/

jira-csharp/               the Jira + C# demo
  Makefile, docker-compose.yml, .env.example, README.md
  jira/                    as in jira-python/ (a copy): workflow, webhooks, fields, bootstrap (Python)
  app/                     .NET solution: QaDemo/ (Listener/, Agent/, Jira/), QaDemo.Tests/, Dockerfile
  deploy/load-balancer/    nginx config for the listener copies
  tests/smoke/, drills/, scripts/   copies of jira-python's, pointed at this demo's ports

jiracloud-python/          the Jira Cloud + AKS + Foundry demo
  Makefile, docker-compose.yml (tools container, local test database), .env.example, README.md
  infra/terraform/         resource group, AKS, Foundry, Key Vault, registry, identity, cert-manager
  deploy/k8s/              namespace, Postgres, listener deployment, Key Vault mount, ingress and TLS, mailpit
  tools/Dockerfile         Azure CLI, Terraform, kubectl, kubelogin
  jira/                    cloud.json and bootstrap/ (Jira Cloud setup, pause, destroy, stories)
  app/                     jira-python's app, with jira_client/cloud.py and the Foundry client in agent/llm.py
  tests/                   unit, integration, parity, smoke (kit.py: Jira Cloud, kubectl, queries in a pod)
  drills/, scripts/        failure drills against the cluster; metrics.py; cloud.sh (what make runs)

linear-python/             the Linear + Python demo
  Makefile, docker-compose.yml, .env.example, README.md
  linear/                  linear.json and Linear setup, pause, destroy, stories, tunnel (Python, your API key)
  app/                     jira-python's app, with linear_client/ in place of jira_client/
  deploy/load-balancer/    nginx config for the listener copies
  tests/                   unit, integration, parity, smoke (kit.py: Linear as each user, docker, psql)
  drills/, scripts/        failure drills; metrics.py
```

**The README must cover:**

- prerequisites, and the one command to run
- what to click: open the sample story, use Start Test Planning, watch it move through Generating to In Review, then use Pass Review or Fail Review
- where the Jira triggers are defined (`jira/workflow/`, `jira/webhooks/`) and where they are handled in code (`app/listener/`)
- where the generating agent lives (`app/agent/`) and the templates it fills (`generator/templates/`)
- how to write and submit a new story
- how to connect Coolhand, which is optional
- the 3-hour license limit and how to restart

## Azure DevOps + Java demo

Added Nov 10, 2026. `azuredevops-java/` has the same workflow, guarantees and failure drills as the Jira demo, with Azure DevOps Services as the ticketing system and the listener, poller and agent in Java.

### Hosting

- **Azure DevOps Services runs in the cloud, in an organization the user already has.** The Server edition wasn't chosen.
  - Organizations can't be created by API. The user supplies `ADO_ORG_URL` and a personal access token (`ADO_PAT`, full access, short expiry).
  - `make demo` creates two things in that organization, unless they exist:
    - an inherited process, "QA Test Planning Demo", from Agile
    - a project on that process (`ADO_PROJECT`, default `QA-Test-Planning-Demo`)
  - It records everything it created in `.state/ado.json`, including the board URL that `make open` opens.
- **The rest runs in local Docker**: listener copies, nginx, Postgres and Mailpit.
- **A cloudflared quick tunnel** (free, no account) gives the service hooks a public HTTPS address. Its address changes on every start, so `make demo` re-points the hooks each time.
- **Lifecycle:**
  - **Resuming.** An Azure DevOps Services project can't be stopped. "Bringing the instance up" therefore means `make demo` re-enabling the service hooks at the new tunnel address.
  - **`make down`** pauses the hooks (`disabledByUser`) and stops the containers. The project and data stay.
  - **`make reset`** deletes, in order: the hooks, the project, the process and the six custom fields (fields are organization-wide). It then clears the local data. Azure DevOps keeps a deleted project in its recycle bin for 28 days.

### Mapping the workflow

- **Statuses.** The User Story type gets these states:
  - Ready for Test Planning (category Proposed)
  - Generating, In Review, Revising (In Progress)
  - Ready for Development (Resolved)

  Backlog is the built-in New state. Agile's Active and Resolved are hidden. Closed stays, because Azure DevOps needs a Completed state. The board's columns follow the states. Bugs are kept off the board (`bugsBehavior: asTasks`).
- **Transitions.** Azure DevOps has no named transitions. Each verb is a change of State, kept as a table in `AzureDevOps.TRANSITIONS`; for example, Fail Review is In Review → Revising.
  - The agent's moves check the current state first and use a `test /rev` patch, so a move fails if the item changed since it was read.
  - People can change State freely. The listener re-reads the item and acts only on the states it knows, as in the Jira demo when someone moves a ticket by hand.
- **Fields.** The six visibility fields become `Custom.*` fields (TestPlanVersion, CriticBlockersUnresolved, AgentRunId, AgentStartedAt, AgentFinishedAt, FailedAttemptCount). They are shown in a "Test planning agent" group on the story form.
- **Fail Review unassigns.** A process rule replaces Jira's post-function: when State is Revising and State changed, clear Assigned To. The REST API has no "state changed to" condition, so the rule uses the two conditions `when` and `whenChanged`.
- **Story text.** Descriptions are HTML. Bootstrap writes a story one `<div>` per line, and the agent turns HTML back into the same text, so acceptance criteria parse as they do in Jira. If a person uses the Acceptance Criteria field instead, it is appended.
- **Comments and attachments.** The agent's comments are Markdown (the comments API's `format=markdown`). Plans are work item attachments (`AttachedFile` relations), and the announcement links to the plan.

### Identity

Azure DevOps Services accounts are real Microsoft accounts, so the agent can't have a demo account of its own: it acts as the token's owner, who is also the reviewer.

- **Comments.** Every agent comment starts with a marker line, "🤖 **QA test plan agent**". `review_rounds` uses it in place of comparing usernames. Azure DevOps stores the emoji as an HTML entity, so the marker is matched after unescaping.
- **Assignment.** The agent never assigns itself; Agent Run Id and the state show which run is working. So any assignee on a Revising story is a person who took it over, and the "assigned to a person" rule and the poller's query carry over.
- **Assignee changes as webhooks.** Every assignee change counts as a possible hand-back. In the Jira demo, the agent's own assignment changes are filtered out; here there are none.

### Webhooks and the poller

- **Service hooks.** Two subscriptions, `workitem.created` and `workitem.updated`, for User Stories, with all resource details.
  - Azure DevOps can't sign deliveries, so each subscription sends a custom header, `X-QA-Demo-Secret`, holding the shared secret. The tunnel carries it over HTTPS, and the listener compares it in constant time.
  - The body is only a hint, as in the Jira demo: the listener re-reads the work item.
- **The poller** queries with WIQL (`AzureDevOps.WORKING_WIQL`): working states, leaving out Revising stories with an assignee.
- **Out-of-order deliveries.** Azure DevOps delivers service hooks a few seconds late, and not always in order. The first live revision test found two races, both fixed in both demos by recording reviews from history, once per status window (see Runtime architecture):
  - An earlier event (an assignee change) was handled after the story had entered Revising. It started the revise run without recording the Fail Review, and with a fast run the Fail Review event then found the story back in In Review.
  - A late Fail Review delivery, after the revise run had attached v2, recorded the fail on v2 as well.
- **Pickup time.** Webhook pickups take about 7 to 8 seconds, against about 0.2 seconds for local Jira. Almost all of that is Azure DevOps' own delivery delay. Smoke tests allow 15 seconds from the state change to Generating; `make metrics` keeps the 10-second p95 target, which held at 8.2 seconds.

### Java runtime

- **Ported from the Java runtime written earlier on the `JAVA-module` branch** (not merged):
  - config, claims (`Coord`), migrations, generation and self-check, plans, review feedback, Claude client, stub model, Coolhand reporting, listener, dispatch, poller
  - the claim tests and the parity tests

  Jira was built into that code. Here every ticketing call goes through a `TicketSystem` interface (`tickets/`), with an Azure DevOps implementation (`ado/AzureDevOps.java`).
- **Coolhand's SDK comes from GitHub, not a vendored copy.** The Dockerfile's build stage fetches github.com/Coolhand-Labs/coolhand-java at a pinned commit (`COOLHAND_JAVA_REF` in `docker-compose.yml`) and installs it into the local Maven repository. The app depends on `com.coolhandlabs:coolhand-java:0.1.0`. Taking a new SDK means bumping the commit.
- **Feedback wording.** Coolhand feedback says "human review in Azure DevOps" where the Jira demo says "in Jira"; otherwise it matches the parity cases.
- **Every crash is logged (Nov 10, 2026).** A run catches `Throwable`, not just `Exception`, so it logs `run crashed` and records outcome `error` in `runs` even when it dies with a Java `Error`. As with any crash, the claim stays until it expires. Runs are submitted to an executor, which keeps anything thrown in a `Future` nobody reads. Before this fix, an `Error` ended the run with nothing logged, no outcome recorded and the ticket left in Generating until the claim expired. Python needs no change, because its errors are `Exception`s. `CoordTest.runThatDiesWithAnErrorIsRecordedAndKeepsItsClaim` checks this.
- **Shared material loads at startup (Nov 10, 2026).** The listener reads `shared/agent/` (prompts, schemas, `agent.json`) as it starts, as the Python listener does on import, and exits with a clear error if it can't. Before, the first run read these files. The case that found this was the `shared/` folder being replaced on the host (a checkout or move) while the containers ran: Docker Desktop's bind mount kept pointing at the old, deleted folder, so it showed up empty. The prompt class then failed to load, and every run in that JVM failed silently until a restart. Now a running listener keeps what it loaded, and `generator/` is still read on every run. If the host folder is replaced, `docker compose up -d --force-recreate listener-app` remounts it.

### Setup findings (Nov 10, 2026)

What the Azure DevOps REST API needed, found during the first live setup:

- `connectionData` needs `api-version=7.1-preview`.
- New states must be added without an explicit order. Azure DevOps orders them by category and rejects an order that breaks it.
- Form layout page IDs contain spaces and must be URL-encoded. Not every section accepts a new group, so bootstrap tries each section in turn.
- Rule conditions need an explicit `field`.

Verified on a new organization:

- `make demo`, `make smoke-ado` and `make metrics`.
- `make smoke-happy` with Sonnet 5.5: Generating 7 seconds after the state change, v1 in review at 87 seconds.
- `make smoke-revise` with Sonnet 5.5: v2 answered both review comments; Fail Review with no comments got a question.
- Both demos running side by side, including both full drill suites at once.
- `make drills` (all nine pass).
- The lifecycle:
  - `make down` paused both hooks and removed every container.
  - `make demo` then resumed the same project, with the hooks enabled at the new tunnel address.
  - `make reset` deleted the hooks, project, process and fields.
  - A fresh `make demo` recreated them under the same name. A project in the recycle bin doesn't block reusing its name.

## Jira + C# demo

Added Nov 12, 2026. `jira-csharp/` is the Jira demo with the listener, poller and agent written in C# (.NET 10, the current long-term support release) instead of Python. It has the same workflow, guarantees and drills.

- **It is a separate instance.** It has its own compose project (`qa-demo-cs`) and its own Jira, databases, `.env` and `.state/`. Its ports are 8280 for Jira, 8290 for the listener and 8225 for mail, so it runs alongside `jira-python/` and `azuredevops-java/`. Two local Jiras need about 12 GB for Docker.
- **The runtime is C#; the tooling is Python.** The listener, poller and agent are C#: `app/QaDemo/`, with `Listener/`, `Agent/` and `Jira/`. The tools around them are copies of `jira-python/`'s, pointed at this demo's ports and container names, as the Azure DevOps demo does: `jira/` (the workflow files and the bootstrap), the smoke tests, the drills and `metrics.py`.
- **Ported from the Python runtime, file for file.** The SQL, the log messages and fields, the comments and the Jira calls are the same, so the copied drills and smoke tests work unchanged.
  - `Py.cs` holds Python's string rules where the output depends on them: whitespace, `splitlines`, code-point slicing and `repr`.
  - `ParityTests` checks every case in `shared/parity/cases.json` exactly, the Jira-specific ones included.
- **Claude through Anthropic's C# SDK.** The request body is built as JSON, field for field what the Python runtime sends, and handed to the SDK raw (`MessageCreateParams.FromRawUnchecked`). A test runs it through the real SDK against a fake HTTP server and checks the body, the beta header and how the streamed answer is read.
- **Coolhand's C# SDK comes from GitHub, not a vendored copy.** coolhand-csharp was written for this demo as a port of coolhand-node 0.18.0 and lives at github.com/Coolhand-Labs/coolhand-csharp.
  - The Dockerfile takes it as a build context (`COOLHAND_CSHARP_SOURCE` in `docker-compose.yml`, a git URL with a pinned commit). It packs it into a local NuGet feed, and the app depends on its packages by version (`CoolhandLabs.Coolhand`, `CoolhandLabs.Coolhand.Anthropic`).
  - Taking a new SDK means bumping the commit. Pointing `COOLHAND_CSHARP_SOURCE` at a local checkout tries SDK changes before they're pushed.
  - The agent's Anthropic client is built through the SDK's Anthropic integration, a `DelegatingHandler` in the Anthropic SDK's handler chain. .NET can't patch every HTTP client in a process the way the Python SDK does, so only that client is monitored, and Jira traffic never is.
- **Tests run on the new .NET test platform.** The .NET 10 SDK runs xUnit v3 through Microsoft.Testing.Platform (`app/global.json`). `make test` builds the image's SDK stage and runs the tests there, against `coord-db`, so the host needs no .NET.
- **Every crash is logged.** As in the Java runtime, a run catches every exception, so a crash is logged and recorded as outcome `error`, and its claim stays until it expires. Background work is wrapped so nothing it throws goes unlogged.
- **Npgsql's GSS probe is off.** By default Npgsql tries to load the Kerberos library to negotiate GSS encryption, and in the .NET runtime image that writes non-JSON error lines into the listener's logs. The connection string turns it off (`GssEncryptionMode=Disable`).

Verified Nov 12, 2026, with the SDK built from GitHub at the pinned commit:

- `make test`: 144 tests, the parity cases and the claim and poller tests included. coolhand-csharp's own suite has 367 tests on .NET 8 and 10.
- `make smoke-stack`, `make smoke-happy` and `make smoke-revise` with the stub model, and all nine drills.
- `make smoke-happy` with Sonnet 5.5:
  - Generating 1.1 seconds after the click, and v1 in review after 86 seconds.
  - Both Claude calls were captured with their request IDs, and the SDK reported no submission errors.
  - The Pass Review feedback was accepted with an empty `llm_request_log_id`, the same as the Python demo's first run. Feedback matching still has to be checked in the Coolhand dashboard (see Improvement layer).


## Jira Cloud + AKS + Foundry demo

Added Nov 13, 2026 (stage 12, on the JCLOUD-FOUNDRY branch). `jiracloud-python/` runs jira-python's agent in Azure against Jira Cloud, with an OpenAI model in Azure AI Foundry instead of Claude. It has the same workflow, guarantees and drills. The make targets follow the Azure DevOps demo's, since both use a cloud ticketing system: `make demo` creates or resumes, `make down` pauses and keeps everything, `make reset` deletes everything.

### Hosting

- **Everything runs in Azure,** in one resource group that Terraform creates (`infra/terraform/`, state in `.state/terraform/`):
  - **AKS:** one node, Free tier, Entra-only (local accounts off, Azure RBAC). Add-ons: workload identity, the application routing add-on (managed nginx), the Key Vault secrets driver, and Cilium network policy.
  - **Registry:** Azure Container Registry, with the image built there by `az acr build`, so the host needs no Docker build for the cluster.
  - **Secrets:** Key Vault, in RBAC mode.
  - **Model:** the Foundry account, a project, and the model deployment.
  - **TLS:** cert-manager, installed by Terraform's Helm provider.
- **No Log Analytics,** to keep cost down; `make logs` reads pod logs.
- **The node is `Standard_D2as_v6`** (2 vCPUs, 8 GB), with a 64 GB OS disk instead of AKS's default 128 GB. The first cluster used a 4-vCPU `Standard_D4s_v6`, sized on the guess that two vCPUs wouldn't fit the add-ons. The workload turned out to be tiny, so it was cut to two on Nov 13, 2026, which halves the bill. The size has to be one AKS offers in the region and one the subscription has vCPU quota for. On the first subscription, DSv5 had no quota, and AKS refused v4 sizes in centralus. The size is `AKS_NODE_SIZE` in `.env`.
- **The add-on's default ingress controller is off** (`default_nginx_controller = "None"`). It held a second public IP that nothing used; the demo has its own controller with the DNS label. On a cluster that already had it, the setting doesn't remove it, so `make deploy` deletes it.
- **The 2-vCPU node's CPU is mostly reserved by AKS.** System pods request about 1.3 of the node's 1.9 allocatable vCPU: two each of coredns, metrics-server and the workload identity webhook, plus the CSI drivers, Cilium and the rest. Each nginx replica requests 500m, and the add-on's default is at least two.
  - So the demo's ingress controller runs one replica (`scaling` in `ingress.yaml`).
  - The listener copies and the database request 25m of CPU each, and mailpit 20m. Requests are reservations, not limits: the pods idle near zero and use the node's spare CPU when busy.
  - With those, everything fits with a little room. A larger workload would need `AKS_NODE_SIZE` raised.
- **The coordination database is Postgres in the cluster** (`deploy/k8s/postgres.yaml`): a StatefulSet on a 4 GB Standard SSD volume, which survives pod restarts and `make down`. It started as Azure Database for PostgreSQL Flexible Server (B1ms) with Entra-only sign-in as the agent's identity, and moved into the cluster on Nov 13, 2026. That saves about $18 a month, and Azure no longer restarts a stopped server after 7 days of `make down`. Managed identity matters for Foundry, not for the database. The data was copied across, so history and metrics carried over.
- **The default region is centralus.** The first subscription couldn't create a Burstable PostgreSQL server in eastus2 (`SkuNotAvailable` in every zone) or eastus (the location is restricted), though the capability API listed it, which no longer matters now that the database runs in the cluster. The region must offer the model as Global Standard. It's set by `AZURE_LOCATION`.
- **The tools run in a container** (`tools/Dockerfile`: the Azure CLI, Terraform, kubectl, kubelogin). The one exception is signing in: `make login` runs `az login` on the host, and the container mounts `~/.azure`. The user's tenant blocks the device-code sign-in a container would otherwise need (AADSTS 530035).
- **Ingress:** the add-on's nginx controller, with an Azure DNS label, gives `https://qa-demo-<suffix>.<region>.cloudapp.azure.com`. It carries a Let's Encrypt certificate (cert-manager, HTTP-01), and only `/jira/webhook` and `/health` are routed. Jira Cloud needs a public, trusted HTTPS endpoint (see Jira Cloud above). No email address is sent to Let's Encrypt.
- **Two listener copies** run as one Deployment behind a Service, which takes the place of the local demos' nginx. Readiness is a TCP check, not `/health`, so a database outage doesn't take the copies out of the Service. Jira's deliveries are still accepted, and the poller recovers them (the db-down drill).
- **`shared/` and `generator/` are baked into the image.** In the cluster, a change to them, including a merged Coolhand PR, takes effect at the next `make deploy`, not live. See Open questions.
- **Costs** about $117 a month while running, at centralus list prices: the node $75, the load balancer $18, the OS disk $10, two public IPs $7, the registry $5 and the database volume about $0.30, plus tokens (about $0.15 to $0.30 per plan with gpt-5). With 4 vCPUs, AKS's default disk and Azure PostgreSQL it was about $240. `make down` stops the node, and the database with it, leaving roughly $30 a month.

### Identity: managed identity, no keys

- **One user-assigned identity, `qa-agent`,** federated with the pods' service account (`system:serviceaccount:qa-demo:qa-agent`). Its roles:
  - *Cognitive Services OpenAI User* on the Foundry account. The account has local auth disabled, so API keys don't exist.
  - *Key Vault Secrets User* on the vault. The secrets are mounted as files under `/run/secrets/qa`: the service account's token and email, the webhook secret, the database password and the Coolhand key. The database pod mounts the same secrets to read its password, and `app/coord.py` reads it on each connect (`COORD_DB_PASSWORD_FILE`). `make demo` writes them with `az keyvault secret set`, so they never land in Terraform state.
- **People:** the person running the demo needs Contributor plus Role Based Access Control Administrator (or Owner), because Terraform creates role assignments. The kubelet gets AcrPull, and the person gets AKS RBAC Cluster Admin.
- **Jira:** the agent is an **Atlassian service account** (app role Jira → User) with a scoped API token (`read:jira-work`, `write:jira-work`, `read:jira-user`). Scoped tokens only work through the API gateway (`https://api.atlassian.com/ex/jira/<cloudId>`), and the cloud ID comes from `<site>/_edge/tenant_info`. Setup and the reviewer use the person's classic API token on the site URL. Setup puts the service account in the project's Administrators role.

### The Foundry call

`app/agent/llm.py` has `FoundryLLM` in place of `ClaudeLLM`, behind the same `complete(Request)` interface, with the same stub model for drills.

- **Client:** the OpenAI SDK (3.x) against `<endpoint>/openai/v1/`. Its `api_key` is a bearer-token provider from `DefaultAzureCredential`, so each request carries a fresh managed-identity token.
- **Request:** the Responses API.
  - **Input:** three developer messages (the request label, the generator reference material, the system prompt), then the user task. Stable content comes first, because OpenAI's prompt caching is automatic and works on prefixes.
  - **Caching:** `prompt_cache_key` is `<workload>/<purpose>`.
  - **Output:** `text.format` is a strict `json_schema` (the shared schemas already follow strict mode's rules).
  - **Options:** `reasoning.effort` is `AGENT_EFFORT` (high by default), and `store=false`.
- **Request ID:** the `x-request-id` response header. It is stored in `plan_versions.coolhand_trace_id`, because Coolhand matches feedback on `llm_provider_unique_id`.
- **Errors:** a refusal, an incomplete response or empty text raises `LLMError`, as do rate limits, API errors and connection errors.
- **Coolhand:** coolhand-python 0.13.1 captures the SDK's traffic (it patches `httpx2`, which openai 3.x uses) and redacts auth headers.

### Jira Cloud

- **The client** is `app/jira_client/cloud.py` (`CloudJira`), in place of `DataCenterJira`:
  - **People:** they are account IDs: `myself`, assignees and comment authors.
  - **Endpoints:**
    - Issues and comments stay on REST v2, which still accepts wiki-markup strings, so the announcement and parity cases are unchanged.
    - Search uses `/rest/api/3/search/jql` with `nextPageToken`.
    - Status history comes from the paginated `/rest/api/3/issue/{key}/changelog`.
  - **Attachments:** downloads are redirected to Atlassian's media service and fetched without our credentials.
- **The poller's JQL** names the project (`JIRA_PROJECT_KEY`, default `QATP`), since a Cloud site holds other projects.
- **Webhook:** an admin webhook (`/rest/webhooks/1.0/webhook`) with a `secret`. Jira signs deliveries with `X-Hub-Signature`, which the listener already checks.
  - **It has no JQL filter.** Jira Cloud checks a webhook's JQL against its search index, which lags behind writes. With `project = QATP` as the filter, only 1 of 7 changes to a new issue was delivered (Nov 13, 2026); without it, all 7 arrived within seconds.
  - The whole site's issue events therefore reach the listener, which drops other projects' on arrival.
- **Setup** (`jira/bootstrap/bootstrap.py`, from `jira/cloud.json`) creates these, recording each in `.state/jira.json` so that `make reset` deletes exactly what it made:
  - a company-managed project, made from schemes rather than a template. On the demo site, every software project template failed through `POST /rest/api/3/project`: the asynchronous task ended FAILED with no reason and left half-made schemes behind. A business template worked, and so did a software project that names its schemes. The project uses the default issue type scheme and its own issue screen, screen scheme and issue type screen scheme, so the demo's fields stay off the site's shared Default Screen;
  - a Kanban board, made from a saved filter, since there's no template to make one. A new board gets Jira's default columns (To Do, In Progress, Done), which lump the statuses together by category. Setup gives it one column per status through the endpoint the board settings page uses (`/rest/greenhopper/1.0/rapidviewconfig/columns`), as on Data Center: Cloud has no public API for board columns;
  - statuses and their categories;
  - the workflow through the bulk workflow API, validated first;
  - a workflow scheme, the Fail Review screen and the Reviewers role;
  - the agent's custom fields on the project's screens;
  - role members, the webhook and the seed stories.
- **Parity:** `test_parity` runs every case in `shared/parity/cases.json` except the Data Center webhook bodies, which carry usernames. Its own webhook tests use account IDs.

### Smoke tests and drills

They run in the tools container (`cloud.sh run`). `tests/smoke/kit.py` holds what they share:

- **Jira:** the app's `CloudJira` client, as the reviewer and as the service account. Transitions are used by name.
- **Database queries:** run inside a listener pod, as the agent's identity, since the database has no other login.
- **Mailpit:** reached through `kubectl port-forward`.

What changes from the local demos:

- **Drill settings:** the drills patch the listener ConfigMap (stub model, short timings) and roll the copies, then put the old settings back.
- **kill-run:** force-deletes the pod that holds the claim.
- **db-down:** applies a NetworkPolicy that denies every connection into the database pod. While the database was Azure PostgreSQL, it blocked egress to the server's IP instead. Cilium applies CIDR rules only to traffic leaving the cluster, so in-cluster traffic such as DNS had to be allowed separately.
- **Redundancy:** "one copy down" scales the Deployment to one copy, and duplicate deliveries go straight to each pod through port-forwards.
- **smoke-jira:** has no stub listener. It scales the listener to zero while it walks a story through the workflow, and checks the webhook's configuration instead of its deliveries. smoke-stack checks real deliveries.

### Verified (Nov 13, 2026)

The system ran against a pay-as-you-go subscription (centralus) and the coolhandlabs Jira Cloud site.

- **Tests:** `make test` passes, 144 tests, including the shared parity cases and a fake Foundry endpoint driven by the real OpenAI SDK.
- **Setup:** `make demo` builds everything from nothing in about 20 minutes, once the region and node size suit the subscription (see Hosting). `smoke-jira` and `smoke-stack` pass.
- **No keys:** the Foundry account reports `disableLocalAuth=true`, Azure refuses to list its keys, and a call with a made-up key gets 401. The pods call it with their managed identity.
- **`smoke-happy` with gpt-5** (reasoning effort high):
  - Generating 3.6 seconds after the click, and v1 in review after 158 seconds.
  - The generate call used about 8,000 input and 6,900 output tokens, the critic call about 8,800 and 5,100. Their prompt-cache reads were 0: each call type has its own `prompt_cache_key`, so caching only helps a second call of the same type.
  - Foundry's `x-request-id` was stored, and Coolhand accepted the review feedback, with an empty `llm_request_log_id` as in the other demos' first runs.
- **`smoke-revise` with gpt-5:**
  - v2 arrived 178 seconds after Fail Review and answered both review comments.
  - Fail Review with no comments got a question back.
  - That run showed the reviewer named by account ID in the announcement. Comment authors now use the display name in the prompt and the announcement; Data Center comments have none, so they keep the username.
- **Drills:** all nine pass in the cluster, on the first run.
  - The duplicate drill: one run from 11 deliveries, and with one copy scaled away, the survivor took the webhook within 3.4 seconds.
  - kill-run: a force-deleted pod's claim expired, and the poller's run on the replacement pod posted.
  - webhooks-off: the poller picked the story up 9 seconds after the click.
  - db-down: the poller recovered the story 12 seconds after the database block was lifted.
- **Metrics:** every must-pass criterion is met.
  - 12 of 12 entries got a run, after leaving out smoke-jira's hand-walked story.
  - Webhook pickup p95 was 1.9 seconds.
  - No duplicate work.
  - Run p95 was 156 seconds.
- **Pause and resume:** `make down` paused the webhook and stopped the cluster and the database. `make demo` started them, found nothing to change in Terraform, redeployed and turned the webhook back on, and `smoke-stack` passed again.

## Linear + Python demo

Added Nov 24, 2026 (stage 13). `linear-python/` runs jira-python's listener, poller and agent locally in Docker against the user's own Linear workspace. It has the same workflow, guarantees and drills. The make targets follow the Azure DevOps demo's, since both use a hosted ticketing system: `make demo` creates or resumes, `make down` pauses the webhook and stops the containers, and `make reset` deletes the demo's team.

### Hosting and webhooks

- **Linear is hosted;** everything else runs locally: two listener copies behind nginx, the coordination database and mailpit, as in jira-python.
- **A cloudflared quick tunnel** gives the listener a public HTTPS address with no account, as in the Azure DevOps demo. Its address changes on every start, so `make demo` (and `make bootstrap`) points the webhook at the current one. Bootstrap waits until the new address answers before registering the webhook. Right after the first `make demo` (Nov 24, 2026), Linear had switched the webhook off: the seed stories are created straight after it, and their deliveries probably failed while the new hostname didn't resolve yet. Bootstrap now also checks the webhook is still on at the end, and turns it back on if not.
- **The webhook** covers the team's Issue events only. Linear signs each delivery with `Linear-Signature`, a hex HMAC-SHA256 of the body using the webhook's secret. The listener also rejects a delivery whose `webhookTimestamp` is more than a minute from its clock, as a replay.
- **Linear waits only 5 seconds for an answer,** so the listener answers 200 at once and handles the delivery in the background. Handling is idempotent (the claim), and the poller covers a delivery whose handling fails.

### Mapping the workflow

- **States:** setup gives the team exactly the workflow's states, from `linear/linear.json`. It renames Linear's defaults (Todo, In Progress, Done) and adds the rest. Linear won't delete its reserved Canceled and Duplicate states, so they stay; the demo never uses them.
- **Verbs are state moves.** Linear has no transitions and doesn't limit who moves an issue where. Each verb is a move allowed from listed states (`TRANSITIONS` in `app/linear_client/client.py`), and the agent's code refuses a verb from any other state. Pass Review and Fail Review are the reviewer's by convention, not enforced. That is acceptable for a demo, because the listener reads the issue's actual state each time and does what that state calls for.
- **No custom fields.** The values jira-python mirrors onto custom fields (plan version, unresolved blockers, failed attempts, run IDs and times) go in the metadata of one "Test planning agent" attachment per issue. It is created at a fixed URL, so `attachmentCreate` updates it, and its subtitle summarizes the important ones ("Plan v2 · 1 failed attempt"). As everywhere, these are mirrors; Postgres is the source of truth.
- **Plans are uploaded files:** `fileUpload` gives a signed upload URL, then `attachmentCreate` attaches the asset to the issue. Downloads need the agent's token.
- **Fail Review has no comment screen.** The reviewer comments while the issue is in In Review, then moves it to Revising. The feedback window is unchanged (In Review entry to Fail Review, plus 10 seconds of slack), and Fail Review with no comments gets the request-for-feedback comment, as elsewhere.
- **Fail Review unassigns the issue.** Jira's workflow does this as a post function. Linear has no such rule, so the listener does it, once per review.

### Status history: stateHistory, not the history feed

The agent reads status history to detect Pass Review and Fail Review, to find review windows and to time claims. Linear's issue history feed can't be used for this. Measured on Nov 24, 2026:

- **It merges one actor's changes made close together.** The agent's Begin Generation and Submit for Review four seconds apart became one entry, "Ready for Test Planning → In Review", with the first move's time.
- **It leaves out the creator's changes in the first minutes after creating an issue.** Three moves the creator made within 70 seconds of creating an issue had no entries, even with other people's changes in between; a move after 200 seconds had one. Moves that end where they started disappear entirely.

In real use, the agent's own moves are usually minutes apart and a reviewer's moves follow minutes of reading, but a story created and moved straight away, or a quick Fail Review, would lose the very change the agent looks for. The issue's `stateHistory` field has one span per state, with start and end to the millisecond, and it kept every move in the same tests. `status_history` reads it. It doesn't say who made each move, which the agent doesn't need. `make metrics` still reads the feed to see who assigned an issue, so "taken by a person" can be undercounted there.

### Identity

- **People:** setup runs as the person running the demo, with a personal API key (full access, all teams), sent as it is in the `Authorization` header (Linear rejects it with a `Bearer` prefix). Creating webhooks and deleting teams needs a workspace admin. The same person is the reviewer in the smoke tests and drills.
- **The agent is an OAuth app acting as itself** (`actor=app`), with the client-credentials grant enabled on the app. Its tokens last 30 days and are renewed a day early, or at once on a 401. Its comments, uploads and moves show under the app's name.
- **The agent is the issue's delegate, not its assignee.** Linear refuses an app as assignee ("App user not valid", found by `smoke-linear`). With the `app:assignable` scope, which the client-credentials grant accepts, the app can be the issue's *delegate*, Linear's way of showing an agent working on an issue. The client sets `delegateId` when the agent assigns itself, and clears both fields when it hands the issue back. A ticket's assignee, as the rest of the system sees it, is the person assigned, or else the delegate. So "a person assigned to a Revising ticket keeps the agent off" works as in Jira. The delegate change arrives in the webhook as `delegateId`, not `assigneeId`, so the agent's own assigning doesn't trigger anything.
- **Comments the app makes as itself** come back with a `botActor` and may have no `user`; the client credits them to the app user.

### Smoke tests and drills

They run on the host with python3 and the docker CLI, like jira-python's. `tests/smoke/kit.py` holds what they share:

- **Linear:** the app's `LinearClient` as the agent, and as the reviewer through a small subclass that sends the personal key. Verbs are made with the same `TRANSITIONS` table. Status checks poll as the reviewer, so they don't spend the agent app's rate limit.
- **Database and mail:** psql in the database container, and mailpit on its local port.

What differs from jira-python:

- **smoke-linear** pauses the webhook and stops the listener copies while it walks a story through every verb, so the agent doesn't act on it, and brings both back afterwards. It checks the delegate assignment, the field mirror, an upload read back, and who each comment is credited to. Webhook deliveries are smoke-stack's job.
- **smoke-stack** also sends a correctly signed delivery five minutes old, which must be rejected as a replay, and checks that the webhook is still on after real deliveries.
- **Duplicate deliveries** are stamped with a fresh `webhookTimestamp` just before sending, since the listener rejects stale ones.
- **Drill markers are escaped.** Linear stores descriptions as Markdown and escapes square brackets, so `[drill:slow 30s]` reaches the agent as `\[drill:slow 30s\]`. The stub model and the drills accept both forms. On the first drill run the stub model missed the escaped markers, so late-finish, cutoff and policy-warning failed.
- **late-finish** removes the slow marker only once the story is in Generating, because the listener reads the story again right after Begin Generation and the run works from that copy.
- **webhooks-off** turns the Linear webhook off through the API.

### Verified (Nov 24, 2026)

The system ran against a free Linear workspace, with Claude Sonnet 5.5 for the end-to-end runs.

- **Tests:** `make test` passes, 137 tests, including the shared parity cases.
- **Setup:** `make demo` set up the team, states, webhook and seed stories in about a minute. `smoke-linear` and `smoke-stack` pass. Real deliveries arrived through the tunnel, signed, and were spread across both copies.
- **`smoke-happy`:** Generating 2.8 seconds after the move, and v1 in review after 92 seconds.
- **`smoke-revise`:** v2 arrived 75 seconds after Fail Review and answered both review comments. Fail Review with no new comment got a question back.
- **Drills:** all nine pass in one run.
  - The duplicate drill gave one run from 11 deliveries, and with one copy stopped the webhook still got through in 2.4 seconds.
  - webhooks-off: the poller picked the story up 6 seconds after the move.
  - db-down: the poller recovered the story 9 seconds after the database came back.
- **Metrics:** every must-pass criterion is met.
  - 31 of 31 entries got a run.
  - Webhook pickup p95 was 1.3 seconds.
  - No duplicate work.
  - Run p95 was 81 seconds.
- **Not yet checked:** `make down` then `make demo`, and `make reset`, which deletes the team.

## Build stages

Build the skeleton first, then hang the automation off it. Each stage must work before the next starts.

1. **Jira bootstrap.** Done. `jira/bootstrap/bootstrap.py` configures a fresh Jira in one pass and changes nothing when run again, with the workflow XML, statuses, fields, webhook and sample story as readable files in `jira/`. Its smoke test walks a story through every transition as the right users and checks the comment, the role condition and that every webhook arrives signed.
2. **Compose skeleton.** Done. All containers, with the listener started before Jira; two listener copies behind nginx that verify signed webhooks and serve `/health`; the coordination schema applied on startup under an advisory lock. The schema adds a `runs` table, one row per agent run kept forever, because `claims` holds only the latest run per ticket and the success metrics need the history. `make smoke-stack` checks it end to end.
3. **Demo content and seed stories.** Done. Templates, compliance rules (`generator/compliance/telemedicine-rules.md`), critic checklist, two hand-written example plans, and generator memory describing the fictional product DemoCare (about 1,300 of the 3,000-word budget). Thirteen seed stories in `stories/` with `make story` to load them; the three startup stories in `stories/seed/` are loaded by bootstrap. `12-pharmacist-review.md` is the story built to hit the self-check cap, and `13-narcotic-prescription.md` the one built to trip the policy warning. `make test` enforces the memory budget and the fake-data conventions on all the content we write. (The agent had a matching runtime check, ST-6, on its plans; it was removed on Oct 22, 2026, because policing what people enter isn't the system's job. See Scope and assumptions.)
4. **Happy path.** Done. Webhooks, claims, generation, self-check and posting version 1, with a human reviewer using Pass Review. Built with both listener copies from the start, since the claim makes that safe; the logs show the second copy skipping the Generating webhook as already claimed. A stub model (`LLM_MODE=stub`) makes the flow testable without the Claude API. `make smoke-happy` checks it end to end. A crashed run leaves its claim in place on purpose, so expiry records the failure; the poller that then picks the ticket up comes in stage 7.
5. **Revision loop.** Done. Fail Review records the fail on the version reviewed and starts a revise run under the same claim rules. The run reads the plan version back from its Jira attachment, revises it from the latest round's comments (earlier rounds as history), runs the same self-check, attaches the next version and answers each comment in its announcement. Fail Review with no comments gets a question and no new version. The `generator/` material goes first in the prompt and is cached. The output schema is part of the cached prefix, so each call type (generate and fix, revise, critic) has its own cache entry. Within 5 minutes, a second call of the same type reads it (seen on Sonnet: the second critic call read about 10,300 cached tokens). `make smoke-revise` checks it end to end.
6. **Redundancy.** Done. Both listener copies behind the load balancer. `make smoke-redundancy` sends one webhook 11 times across both copies (exactly one run), then stops a copy and checks the next webhook still produces a plan. The first run of that test lost a webhook: when a copy stopped, Docker's DNS briefly failed the shared `listener-app` name, nginx emptied its whole upstream, answered Jira with a 502, and Jira doesn't retry. nginx now lists each copy by its own name, with a 2-second connect timeout and a retry on the other copy. A webhook can still be lost when both copies are down, which is what the stage 7 poller is for.
7. **Failure drills.** Done. The poller runs in every listener copy every 60 seconds (configurable), and a Postgres advisory lock lets one copy sweep at a time. `drills/run.py` runs each drill against the live stack with the stub model and short timings (15-second claim expiry, 5-second poll interval and state age), then restores the normal settings. A `[drill:slow Ns]` marker in a story's description makes the stub model stall, which is how runs are made to hang or finish late. `make drills` runs all of them in about 10 minutes, and all pass. One `make drill-<name>` per recovery path:
   - Duplicate webhook delivery, including copies sent to different listener copies: one run only.
   - Kill a run mid-flight: the claim expires, the next pickup records an expired-claim failure, and a new run takes over.
   - Late finisher (a run artificially slowed past the expiry): output discarded, timeout comment, ops email, failure recorded.
   - More than 3 failures in a status window: no further runs, and the ticket appears in the TechOps alert.
   - Webhooks disabled: the poller alone picks up tickets, with a lowered state age.
   - Coordination database stopped: no runs start, tickets wait, and the poller recovers them once the database is back.
   - Fail Review with no comments, or a ticket moved to Revising by hand: request-for-feedback comment, no new version.
   - Self-check cap reached (a story built to trigger a blocker): plan posted with an Unresolved critic blockers section.
   - Policy warning (a story asking for narcotic prescriptions): plan posted without a fix round, with the warning above its first section and at the start of the announcement comment (added Oct 22, 2026).
8. **Coolhand.** Code done: traces, call labels, review feedback and outcomes (see Improvement layer). Verified with a real revision cycle: traces delivered with no failures, and all three reviews accepted. Still to do: confirm feedback matching in the dashboard, connect the repository for PRs, and run enough reviews for patterns to emerge. Seed reviews with a recurring piece of feedback (the same kind of gap flagged on several tickets) so there is a pattern for Coolhand to find within the demo's timeframe.
9. **README and dry run.** Done. The README has prerequisites, a 10-minute demo script and every command; `make metrics` checks the must-pass success criteria from Jira history and the coordination database. Dry run (Oct 21, 2026), from a fresh clone of the repository into an empty directory on the development machine, following only the README with just `ANTHROPIC_API_KEY` set: `make demo` took 206 seconds with no manual Jira steps and left `QA-1` in Backlog; the demo script on `QA-1` with Sonnet 5.5 moved it to Generating within 5 seconds, posted v1 after 111 seconds and v2 75 seconds after Fail Review (answering the comment with three new scenarios), then Pass Review; `make test` (90), `make smoke-stack` and all eight drills passed; `make metrics` met all must-pass criteria (12 of 12 entries got a run, webhook pickup p95 0.2 seconds, no duplicate work, run p95 110 seconds). Not yet done: the dry run on a separate clean machine, and a first-time reader following the README without help.

10. **Two demos and the Azure DevOps + Java demo.** Done Nov 10, 2026. The Jira demo moved to `jira-python/` with no change in behaviour; its tests and all nine drills pass from there. Shared material moved to the top level. `azuredevops-java/` was added (see Azure DevOps + Java demo).
11. **The Jira + C# demo and coolhand-csharp.** Done Nov 12, 2026. `jira-csharp/` was added (see Jira + C# demo), together with coolhand-csharp, Coolhand's C# SDK, ported from coolhand-node and published to Coolhand-Labs/coolhand-csharp.
12. **The Jira Cloud + AKS + Foundry demo.** In progress since Nov 13, 2026, on the JCLOUD-FOUNDRY branch. `jiracloud-python/` was added (see Jira Cloud + AKS + Foundry demo). `make test` passes (143 tests). Against Azure and the coolhandlabs Jira Cloud site: the smoke tests (including gpt-5 runs), all nine drills and the metrics pass (see Verified). `make down` then `make demo` resumes it. Still to check: `make reset`, which deletes the resource group and the Jira project (not run, because the demo is in use).

13. **The Linear + Python demo.** Done Nov 24, 2026. `linear-python/` was added (see Linear + Python demo). Running it against a real workspace found and fixed three Linear behaviours the first version didn't handle: an app can't be an assignee (the agent is the delegate now); the history feed merges and drops quick changes (status history comes from `stateHistory` now); and descriptions escape square brackets (the drill markers). The smoke tests, all nine drills and the metrics pass (see Verified).

## Success criteria

This demo shows that Jira can drive test plan generation reliably, so success means it is easy to run, every ticket gets exactly one run at a time, and recovery behaves correctly and visibly. Plan quality and the improvement loop are supporting evidence. Every metric can be computed from the coordination database (`claims`, `failed_attempts`, `plan_versions`) and Jira status history. No separate analytics system is needed.

**Runs from a fresh clone (must pass).**

| Metric | Target |
| --- | --- |
| Steps from fresh clone to a running demo | Set two keys in `.env`, then one command; no manual Jira setup |
| Startup stories present on first start | QA-1 to QA-3 in Backlog, not yet in test planning |
| README alone is enough | Someone new to the repo can run the demo and find the triggers, agent code and templates without help |

**Triggering and recovery (must pass).** These are the core of the demo.

| Metric | Target | Source |
| --- | --- | --- |
| Tickets entering Ready for Test Planning or Revising that get a run | 100%, none stranded | Jira status history vs. `claims` |
| Time from Start Test Planning or Fail Review to run start, via webhook | p95 under 10 seconds | Jira status history vs. `claims.claimed_at` |
| Time to pickup with webhooks off (poller only) | Within state age plus one poll interval | Same |
| Duplicate concurrent runs on one ticket | 0 | `claims` history |
| Runs finishing within the time budget | p95 under 4 minutes | `claims` (claimed to released) |
| Every failure drill (see Build stages) produces the documented behavior | All pass | `make drill-*` results |

**Plan quality (tracked and reported, not pass/fail).** These show whether the plans are useful. With a small demo dataset they are directional, not statistically meaningful.

| Metric | What it shows | Source |
| --- | --- | --- |
| First-pass review rate | Share of tickets whose version 1 gets Pass Review | `plan_versions` |
| Review rounds to pass | Average number of versions before Pass Review | `plan_versions` |
| Plans posted with unresolved blockers | How often the self-check loop hits its cap | `critic_blockers_unresolved` field |
| Tickets flagged for missing acceptance criteria | How often input is thin | Agent flag comments |
| Comparison with hand-written plans | Whether generated plans hold up against the hand-written example plans in `generator/examples/` (see Demo content) | Reviewer judgment on a sample |

**Improvement loop (demonstrated at least once).** Coolhand receives traces, feedback and outcomes for every run and review, and at least one Coolhand PR against `generator/` is reviewed and merged. Measuring the PR's effect on pass rates would need more volume than a demo has, so the demo shows the loop working end to end rather than claiming an improvement.

## Open questions

- **Jira Cloud Free-plan validators.** A third-party source says the Free plan doesn't allow workflow conditions or validators. This is unconfirmed. If it's true, the comment-required validator on Fail Review won't work on Free. The no-feedback fallback in Feedback source covers it either way.
- **Timebomb license terms.** Whether using Atlassian's developer timebomb key for a public demo fits Atlassian's terms. The repository won't contain the key either way.
- **Required comment on Fail Review.** Fail Review now has a comment screen, but the comment is optional. Whether Jira Data Center can natively *require* it, or needs a Marketplace app, is still unchecked. The revise run's no-feedback fallback covers us either way.
- **Coolhand.** See the open questions under Improvement layer.
- **Switching model providers.** The agent should be able to move between frontier model providers (Anthropic, OpenAI, Google Gemini, xAI Grok and others) without losing the metadata Coolhand relies on. The label itself is portable: the `<request_metadata>` block is plain system-prompt text, and the pinned `request_metadata` answer field is standard JSON schema (string `enum`s, every property required, `additionalProperties: false`), which the other providers' structured output accepts, including OpenAI's strict mode. Our output schemas already follow those strict rules. A fixed label at the front also keeps the prefix stable for the other providers' automatic prompt caching. The Jira Cloud demo's `FoundryLLM` is the first second provider: an OpenAI client behind the same interface, reusing `METADATA_BLOCK` and `with_metadata()`, with the request ID taken from `x-request-id`; coolhand-python 0.13.1 also captures the OpenAI SDK. Still open for the other demos and providers:
  - **Client per provider.** `app/agent/llm.py` only works with Anthropic (beta streaming, `output_config`, `cache_control`, `fallbacks`, adaptive thinking). Each provider needs its own client behind the same `complete(Request)` interface, reusing `METADATA_BLOCK` and `with_metadata()`, with the provider chosen by configuration.
  - **Trace capture.** Unchecked whether the Coolhand SDK (pinned to 0.13.1, which hooks the Anthropic SDK's `httpx2`) captures OpenAI, Gemini and xAI SDK traffic, and whether `coolhand.with_context` workload and template labels attach to those calls.
  - **Feedback matching.** Feedback is matched on the Anthropic request ID stored in `plan_versions.coolhand_trace_id`. Confirm which ID each provider exposes and whether Coolhand's `create_feedback` matches on it.
  - **Label behaviour.** Confirm each provider's models return the pinned label and leave the answer unaffected by it. Gemini may reorder answer keys unless an explicit property order is set; the agent doesn't care, but check whether Coolhand expects the label first. Drills use the stub model, so this needs a real call per provider.
- **A separate agent account in Azure DevOps.** The agent acts as the token's owner, so in the Azure DevOps demo the agent and the reviewer are one account, told apart by the comment marker. An optional `ADO_AGENT_PAT` for a second account, such as a free extra user, would let the agent assign itself and comment under its own name, as in Jira. Is it worth the extra setup?
- **A stable tunnel address.** The quick tunnel's address changes on every `make demo`, which is why the hooks are re-pointed each time. A named Cloudflare tunnel or ngrok with a reserved domain would give a fixed address but needs an account. While the tunnel is down, deliveries fail; Azure DevOps retries for a while and may then put a subscription on probation. The poller covers anything missed.
- **Deleting the process on `make reset`.** Reset deletes the process and the six organization-wide custom fields. If another project in the organization has been moved onto the demo's process, the delete fails and reset keeps them, with a note. Should reset ever remove them more forcefully?
- **Live generator changes in the cloud.** The Jira Cloud demo bakes `shared/` and `generator/` into its image, so a merged Coolhand PR reaches the cluster only at `make deploy`. Options: mount them from an Azure Files share synced from the repository, or have the image pull the repository at startup. Is a redeploy acceptable for a demo?
- **Model choice and quality.** Plans from gpt-5 (reasoning effort high) haven't yet been compared with Claude's on the same stories: first-pass review rate, critic rounds, cost and latency. Is gpt-5-mini good enough for the critic calls?
- **Enforcing who moves a Linear issue.** Linear lets anyone move an issue to any state, so Pass Review and Fail Review are the reviewer's only by convention, and a person can make the agent's moves by hand. The listener copes, since it acts on the actual state. Is that enough, or should the listener undo moves the wrong user makes (it can tell from the webhook's actor)?
- **Linear's history feed in metrics.** `make metrics` still reads Linear's history feed to see who assigned an issue, and the feed can merge one person's quick changes. A Revising ticket a person took could then be reported as stranded. `stateHistory` doesn't record assignees.
- **Diagrams.** The embedded diagrams need updating to match this plan: four statuses, the coordination database, two listener copies, and Coolhand as an external service instead of a batch job.

## Demo content

Everything the agent works from is dummy content written for this repository. No client templates, skills library or existing agents are needed. The repository's own `generator/` directory (source material) and `app/agent/` (agent code) are the sample agent areas the README points to.

**Content to create:**

- **Test plan template** (`generator/templates/test-plan.md`): a concise, best-practices template for testing telemedicine software, with the five sections above and a short line of guidance under each.
- **Test actor templates** (`generator/templates/test-actors.md`): concise best practices for test users in telemedicine, covering patients, providers and ops personnel, with the attributes listed under Test actors and data and the fake-data conventions below.
- **Compliance rules** (`generator/compliance/`): a short, simplified set of telemedicine rules covering consent, provider licensing by state, e-prescribing and data handling. They are clearly labeled as illustrative and not legal guidance.
- **Critic criteria** (`generator/criteria/`): the critic checklist and severities from this plan.
- **Example plans** (`generator/examples/`): one or two hand-written plans that show what good looks like. These double as the baseline for the hand-written comparison in Success criteria.
- **Generator memory** (`generator/memory/`): `system-knowledge.md` written in full, describing the fictional telemedicine product, and `lessons.md` with a handful of starter notes (see Generator memory).
- **Stories** (`stories/seed/` and `stories/`): the three stories loaded on first start, plus the 10 to 15 seed stories from Build stages.

**Fake-data conventions.** Every template, example and story follows these, so nothing looks like real personal data:

- Names are obviously fictional (for example "Test Patient Alpha", "Dr. Test Provider One").
- Emails use the reserved `example.com` domain, and phone numbers use the fictional 555-0100 to 555-0199 range.
- Identifiers such as member IDs, license numbers and NPIs carry a `TEST-` prefix and are never shaped like real numbers.
- Dates of birth and visit dates are synthetic, and medical history uses generic flags (for example "chronic condition: yes") instead of real diagnoses tied to a person.
