# QA test plan generation from Jira

A self-contained demo of using Jira to generate test plans automatically and reliably. Moving a QA user story into test planning starts an agent that writes a test plan. A reviewer passes or fails the plan in Jira, and a failed review starts a revision based on the reviewer's comments.

The design is in [`qa_workflow_plan.md`](qa_workflow_plan.md).

**What it shows:** use **Start Test Planning** on a story and, within seconds, a listener claims it and moves it to Generating. The agent writes a test plan, checks it, attaches it as version 1 and moves the story to In Review. **Pass Review** finishes it. **Fail Review** starts a revision: the agent reads the review comments, attaches version 2 (then 3, and so on), and answers each comment. The point is reliability: two listener copies share the work without ever running a story twice, and a poller recovers anything the webhooks miss (a lost webhook, a crashed or hung run, a database outage). `make drills` shows each recovery path working.

## Run it

You need:

- Docker (Docker Desktop or Docker Engine with Compose v2), with at least 8 GB of memory available to it
- `make`, `git` and `python3` (for `make open`, the tests, drills and metrics)
- ports 8080 (Jira), 8090 (listener) and 8025 (mail) free, or other ports set in `.env`
- an Anthropic API key, or `LLM_MODE=stub` in `.env` for free placeholder plans
- nothing else for the Java runtime: it builds inside Docker (Maven and Amazon Corretto 25)

```sh
git clone <this repository> && cd qa-workflow-structure
cp .env.example .env     # then set ANTHROPIC_API_KEY (and COOLHAND_API_KEY, optional)
make demo
```

The first start takes a few minutes while Jira starts and is configured. When it finishes it prints the board URL, the three startup stories and the logins. Then run `make open` to open the board in your browser (see [Use Jira during the demo](#use-jira-during-the-demo)).

- Jira: <http://localhost:8080>, board at <http://localhost:8080/projects/QA>
- Listener health: <http://localhost:8090/health> (which listener copy answered, database and schema status)
- Mail catcher: <http://localhost:8025> (the ops and TechOps emails land here instead of being sent)
- Logins: `reviewer` / `reviewer-demo` and `admin` / `admin-demo` (local demo defaults, set in `.env`). `qa-agent` is the agent's service account.
- Three stories waiting in **Backlog**, created at startup (use **Start Test Planning** on one to start test planning):
  - `QA-1`: booking a video visit with a provider licensed in the patient's state (the one the demo script uses)
  - `QA-2`: providers can prescribe only from the approved formulary, which never includes narcotics
  - `QA-3`: a patient waiting for an on-demand consult gets the next free provider slot immediately

  On an existing install, the next `make demo` adds any of these that are missing; it never duplicates one.

Other commands:

| Command | What it does |
| --- | --- |
| `make demo` | Start everything and configure Jira. Safe to run again. |
| `make runtime RUNTIME=java` | Switch the listener copies to the Java runtime (or `RUNTIME=python`). Jira, tickets and plans stay; see [Two runtimes](#two-runtimes-python-and-java). `make runtime` alone shows the current one. |
| `make open` | Open the Jira board in your browser and print the logins |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls with token counts, posted plans |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in Backlog from a file (or write one in the Jira UI) |
| `make bootstrap` | Re-run the Jira configuration only |
| `make restart-jira` | Restart Jira. This also renews the 3-hour license (see below). |
| `make down` | Stop everything and keep the data |
| `make reset` | Stop everything and delete all data, back to a fresh first start |
| `make test` | Both runtimes' tests: unit tests, the parity cases that keep them identical, and claim and poller tests against the coordination database (20 concurrent claimers, exactly one winner), plus `coolhand-java`'s tests. Free; no Jira needed. `make test-python` and `make test-java` run one side. |
| `make smoke-stack` | Check the running stack: both listener copies, the database schema, rejection of unsigned webhooks, and real Jira deliveries spread across both copies. Needs `python3` on the host. |
| `make smoke-happy` | End to end: creates a story, uses Start Test Planning, waits for plan version 1 in In Review, checks it, then uses Pass Review. Uses whatever model the listener runs (about 15 cents on Sonnet; free with `LLM_MODE=stub` in `.env` and `make demo` again). |
| `make smoke-revise` | End to end: plan version 1, then Fail Review with comments (expects version 2 answering each comment), Fail Review with none (expects a question and no new version), then Pass Review. |
| `make smoke-redundancy` | Sends one webhook 11 times across both listener copies (expects exactly one run), then stops one copy and checks the next webhook still gets a plan. Generates two plans with whatever model the listener runs; `make drill-duplicate` runs the same checks for free. |
| `make drills` | Run every failure drill (about 10 minutes, free: stub model and short timings, restored afterwards). `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`, `policy-warning`. See [`drills/run.py`](drills/run.py) for what each one checks. |
| `make metrics` | Check the success criteria against what has happened so far: every story got a run, webhook pickup time, no duplicate work, run times, and plan quality (from Jira's history and the coordination database) |
| `make smoke-jira` | Check the Jira configuration end to end: walks a throwaway story through every transition and checks permissions, comments and signed webhooks. Needs `python3` on the host. Run it only while the listener is stopped (`docker compose stop listener listener-app`), because it briefly takes the listener's place. |

## A 10-minute demo script

1. **Start.** `make demo` (already running? skip), then `make open` and log in as `reviewer` / `reviewer-demo`. In a terminal, run `make agent-logs`.
2. **The trigger.** On the board, drag `QA-1` from **Backlog** to **Ready for Test Planning**. Within a few seconds it moves to **Generating** on its own: the webhook reached a listener, which claimed the story and moved it. In the logs, one listener copy claims it; the other receives the follow-up webhook for the move to Generating and skips it as "already claimed".
3. **The plan.** A minute or two later `QA-1` lands in **In Review** (reload the board). Open it: `test-plan-QA-1-v1.md` is attached, with a comment announcing it. The plan follows [`generator/templates/test-plan.md`](generator/templates/test-plan.md): scope, preconditions, fake test users, scenarios covering each acceptance criterion, teardown.
4. **A failed review.** Use **Fail Review** and type what's missing, for example "Add a scenario where the provider's license expired the day before the visit." It moves to **Revising**, and a minute or two later back to **In Review** with `test-plan-QA-1-v2.md` and a comment answering your feedback.
5. **Pass.** Use **Pass Review**. The story moves to **Ready for Development**.
6. **Reliability.** Run `make drill-kill-run`. It starts a story, kills the listener copy that's writing its plan mid-run, and shows the poller recovering it on the other copy. The TechOps alert lands in the mail catcher (<http://localhost:8025>). `make drill-webhooks-off` shows the poller picking up a story with Jira's webhook switched off. Drills use a free placeholder model.
7. **Proof.** `make metrics` shows the success criteria: every story got a run, how fast, and that nothing was ever done twice.
8. **Improvement loop (optional).** With `COOLHAND_API_KEY` set, the Coolhand dashboard shows every Claude call, and your Pass Review and Fail Review as feedback on the call that wrote each plan.

## Use Jira during the demo

Run `make open`. It opens the **QA board** and prints the logins. Log in as **`reviewer`** / **`reviewer-demo`**. The reviewer can use every transition a person uses: Start Test Planning, Pass Review and Fail Review. `admin` / `admin-demo` is the Jira administrator.

The agent is its own Jira user, **QA Test Plan Agent** (`qa-agent`), and the assignee shows who is working on a ticket:

- Tickets start unassigned, and Start Test Planning and Fail Review unassign them, so the agent can take them.
- While the agent writes or revises a plan, it's the assignee. It hands the ticket back unassigned when it moves it to In Review.
- To work on a Revising ticket yourself, assign it to yourself; the agent leaves it alone. Unassign it to hand it to the agent, which starts revising within seconds.

The board has one column per status: **Backlog**, **Ready for Test Planning**, **Generating**, **In Review**, **Revising** and **Ready for Development**. Each column refreshes when you reload the page.

**Start generation on a story.** Do either of these:

- Drag the card from **Backlog** to **Ready for Test Planning**.
- Open the story and use **Backlog ▸ Start Test Planning**.

Within a few seconds the listener moves it to **Generating**. A minute or two later the agent attaches `test-plan-QA-n-v1.md`, comments, and moves it to **In Review**. `QA-1` is waiting in Backlog for this. Run `make agent-logs` in a terminal to watch it happen.

**Add a story.** Either load one of the seed stories, for example `make story FILE=stories/05-license-lapse.md`, or use **Create** in Jira (project *QA Test Planning*, type *Story*). Put the acceptance criteria in the description under a line that says `Acceptance criteria:`, one `*` bullet each. A story without them still gets a plan, plus a comment flagging the gap. Use made-up data only.

**Review a plan.** Open the attachment on the story. Then use one of these:

- **Pass Review** moves the story to Ready for Development.
- **Fail Review** asks for a comment saying what to change. The agent revises the plan into version 2, attaches it, and answers each review comment in its announcement. Comments left on the story during the review count too, not only the one on the Fail Review screen.
- **Fail Review** with no comment gets a question back and no new version.

**Good to know.**

- The first visit shows two Jira tips (dark theme and a time-zone notice). Dismiss them.
- The Jira license lasts 3 hours from each Jira start. If Jira starts refusing new stories, run `make restart-jira`.
- Every generation and revision calls the Claude API, costing roughly 15 cents on Sonnet. Set `LLM_MODE=stub` in `.env` and rerun `make demo` for free placeholder plans.

## Where things live

### The Jira triggers

| What | Where |
| --- | --- |
| The workflow: 4 statuses between Backlog and Ready for Development, 6 transitions, and who can use Pass Review and Fail Review | [`jira/workflow/qa-test-planning.xml`](jira/workflow/qa-test-planning.xml) |
| The statuses | [`jira/workflow/statuses.json`](jira/workflow/statuses.json) |
| The webhook that calls the listener on every change in the QA project, signed with a shared secret | [`jira/webhooks/webhooks.json`](jira/webhooks/webhooks.json) |
| Custom fields the agent writes, such as `test_plan_version` | [`jira/fields/fields.json`](jira/fields/fields.json) |
| The stories created at startup (QA-1 to QA-3) | [`jira/seed/`](jira/seed/) |
| The script that applies all of the above to a fresh Jira | [`jira/bootstrap/bootstrap.py`](jira/bootstrap/bootstrap.py) |

### What the agent works from

Everything the agent reads lives in [`generator/`](generator/). It's all fictional demo content, written for this repository, and it's what Coolhand's pull requests change.

| What | Where |
| --- | --- |
| Test plan template | [`generator/templates/test-plan.md`](generator/templates/test-plan.md) |
| Test user (actor) best practices and fake-data conventions | [`generator/templates/test-actors.md`](generator/templates/test-actors.md) |
| Telemedicine compliance rules (illustrative, not legal guidance) | [`generator/compliance/`](generator/compliance/) |
| Critic checklist and severities | [`generator/criteria/`](generator/criteria/) |
| Hand-written example plans | [`generator/examples/`](generator/examples/) |
| Generator memory: the fictional product **DemoCare**, and lessons from reviews | [`generator/memory/`](generator/memory/) |

### Stories

[`stories/`](stories/) has 13 fictional seed stories: some with acceptance criteria and some without, some touching compliance areas and some not. The first line of a file is the story's title and the rest is its description; `<!-- comments -->` are notes for people and are stripped before the story reaches Jira. `12-pharmacist-review.md` is built to fail the critic (DemoCare has no pharmacist role) and is used by a failure drill. `13-narcotic-prescription.md` asks for something company policy forbids (DemoCare never prescribes narcotics), so its plan opens with a WARNING section and the Jira comment does too.

To write your own, copy one of these files, then `make story FILE=stories/<your-file>.md`. Or create a story in the Jira UI.

### The code

Paths are for the Python runtime (`app/`); the Java runtime has a class of the same name for each in [`app-java/`](app-java/) (for example `app/listener/poller.py` and `app-java/.../listener/Poller.java`).

| What | Where |
| --- | --- |
| Webhook endpoint: verifies the signature, re-reads the ticket from Jira, and decides what to do | [`app/listener/main.py`](app/listener/main.py), [`app/listener/webhook.py`](app/listener/webhook.py), [`app/listener/dispatch.py`](app/listener/dispatch.py) |
| The claim: one conditional SQL statement, so only one run per ticket on any number of listener copies | [`app/coord.py`](app/coord.py) |
| The poller: every 60 seconds one copy (an advisory lock decides which) restarts tickets left unclaimed for 15 minutes or held by an expired claim, and emails TechOps | [`app/listener/poller.py`](app/listener/poller.py) |
| Claims, failed attempts and plan versions in the coordination database | [`app/coord.py`](app/coord.py), [`shared/db/migrations/`](shared/db/migrations/) |
| One agent run: generate or revise, check the claim is still held, attach, comment, set fields, Submit for Review or Resubmit for Review | [`app/agent/run.py`](app/agent/run.py) |
| Which Jira comments count as review feedback (the latest In Review window, not written by the agent) | [`app/agent/feedback.py`](app/agent/feedback.py) |
| Generating, revising and self-checking the plan: dependency-ordered generation, revision from review comments, structural checks, critic, bounded fix rounds | [`app/agent/generate.py`](app/agent/generate.py), [`app/agent/plan.py`](app/agent/plan.py) |
| The model call (Claude Sonnet 5.5, or a stub for tests) | [`app/agent/llm.py`](app/agent/llm.py) |
| Every Jira read and write | [`app/jira_client/`](app/jira_client/) |
| Coordination database schema: claims, runs, failed attempts, plan versions | [`shared/db/migrations/`](shared/db/migrations/) |
| System prompts, output schemas, the `request_metadata` label and the Coolhand workload, read by both runtimes | [`shared/agent/`](shared/agent/) |
| Load balancer in front of the two listener copies | [`deploy/load-balancer/nginx.conf`](deploy/load-balancer/nginx.conf) |

### The containers

| Container | Purpose |
| --- | --- |
| `jira`, `jira-db` | Jira Software Data Center and its own Postgres |
| `listener-app` (×2) | Two copies of the listener, in the runtime `APP_RUNTIME` picks. Every coordination decision goes through `coord-db`, so they never double-run work. |
| `listener` | nginx load balancer; Jira's webhook points at `http://listener:8000` |
| `coord-db` | Postgres for claims, runs, failed attempts and plan versions, separate from Jira's database |
| `mail` | Mailpit, catching the ops and TechOps emails |

`make demo` starts the listener before Jira, because Jira doesn't retry a webhook it can't deliver.

### The workflow

```
Backlog ──Start Test Planning──▶ Ready for Test Planning ──Begin Generation──▶ Generating
                                                                                  │
                                                                         Submit for Review
                                                                                  ▼
Ready for Development ◀──Pass Review── In Review ◀──Resubmit for Review── Revising
                                           │                                 ▲
                                           └──────────Fail Review────────────┘
```

People use Start Test Planning, Pass Review and Fail Review. Only members of the **Reviewers** project role (`reviewer` and `admin`) can use Pass Review and Fail Review, and Fail Review asks for a comment saying what to change. The listener and agent make the other three moves.

## Two runtimes: Python and Java

The listener, poller and agent exist in two feature-identical versions, and `APP_RUNTIME` in `.env` picks one:

- `python` (the default): [`app/`](app/), FastAPI, psycopg, the Anthropic and Coolhand Python SDKs.
- `java`: [`app-java/`](app-java/), Java 25 (the current long-term support release) on Amazon Corretto 25, the free, TCK-certified OpenJDK build with no Oracle license terms; the official Anthropic Java SDK and [`coolhand-java/`](coolhand-java/), Coolhand's Java SDK, modelled on their Node SDK and kept as a standalone module for [Coolhand-Labs/coolhand-java](https://github.com/Coolhand-Labs/coolhand-java).

Switch a running demo with `make runtime RUNTIME=java` (or `python`): it rebuilds the listener image if needed and replaces both copies, while Jira, the database, every ticket, claim and plan version stay as they are. Or set `APP_RUNTIME` in `.env` before `make demo`. `/health` and the `listener started` log line say which runtime answered.

Both read the same [`generator/`](generator/) material, prompts, schemas and label ([`shared/agent/`](shared/agent/)) and database migrations ([`shared/db/migrations/`](shared/db/migrations/)), so there is one copy of everything the agent knows. [`tests/parity/cases.json`](tests/parity/cases.json) records what the Python runtime sends Claude, Jira and Coolhand for a set of inputs (including full stub-model runs), and `make test` checks both runtimes against it. The smoke tests, drills and `make metrics` work against either runtime. Only the parts that set up Jira (bootstrap, story loading) and the load balancer exist once.

## The agent and the Claude API

- **Model:** Claude Sonnet 5.5 (`claude-sonnet-5-5`) with adaptive thinking at `high` effort, set by `AGENT_MODEL` and `AGENT_EFFORT` in `.env`.
- **Calls per plan:** one generation call, then one critic call, plus one fix call and one more critic call per fix round. There are at most 3 iterations.
- **Caching:** everything in `generator/` is sent as a cached prefix. Each call type (generate and fix, revise, critic) keeps its own cache entry, so a second call of the same type within 5 minutes reads it at the cache-read rate.
- **Refusals:** requests opt into the API's default server-side refusal fallback (`fallbacks: "default"`), so a safety decline is retried on Anthropic's recommended fallback model instead of failing the run.
- **No API key?** Set `LLM_MODE=stub` in `.env`. The agent then posts a canned placeholder plan, which is enough to see the Jira flow work.

## Coolhand Labs (the improvement layer)

[Coolhand Labs](https://coolhandlabs.com) watches the agent and proposes improvements to [`generator/`](generator/) as pull requests. It's on when `COOLHAND_API_KEY` is set in `.env`, and off otherwise.

- **Traces:** every Claude call the agent makes is recorded, labelled by call type (generate, revise, fix, critic). In the Python runtime, Coolhand's SDK is imported once at startup in [`app/listener/main.py`](app/listener/main.py) and hooks the HTTP client the Anthropic SDK uses. In the Java runtime, [`ClaudeLlm.java`](app-java/src/main/java/com/example/qademo/agent/ClaudeLlm.java) builds its Anthropic client through [`coolhand-java`](coolhand-java/), which wraps the SDK's HTTP client the same way. The API key header is masked, and nothing else (Jira, Postgres, email) is captured.
- **Review feedback:** Pass Review is sent as a "like" on the call that wrote that plan version. Fail Review is sent as a "dislike", with the review comments as the explanation. See [`app/agent/improvement.py`](app/agent/improvement.py) and [`Improvement.java`](app-java/src/main/java/com/example/qademo/agent/Improvement.java).
- **Pull requests:** Coolhand needs access to this repository on GitHub. An admin connects it in Coolhand, after pushing it to GitHub.

All content sent is fictional demo data (see the no-PHI/PII rule in [`CLAUDE.md`](CLAUDE.md)).

## About the local Jira

- **Jira Software Data Center 11.3**, from Atlassian's official Docker image. Atlassian stopped selling new Data Center licenses in March 2026, so the demo uses Atlassian's published **developer ("timebomb") license**.
- **The license lasts 3 hours from each Jira start.** Run `make restart-jira` for a fresh 3 hours. Bootstrap prints the current expiry time.
- **The license key is not in this repository.** Its text says not to distribute it, so bootstrap fetches it from [Atlassian's developer page](https://developer.atlassian.com/platform/marketplace/timebomb-licenses-for-testing-server-apps/) on first start. If that fails, copy the "10 user Jira Software Data Center license, expires in 3 hours" key into `JIRA_LICENSE_KEY` in `.env`.
- **Demo-only security settings.** `docker-compose.yml` starts Jira with two JVM flags: one turns off Jira 11's enforced two-step verification for password logins, and one turns off admin password re-prompts. Bootstrap needs them to configure Jira without a browser. **Never use these settings outside a local demo.** After setup, the listener uses a personal access token for the `qa-agent` account.
- **Generated secrets** (the agent's token, the webhook secret and the cached license key) are written to `.state/`, which git ignores. `make reset` deletes them.
- **Changing the workflow:** bootstrap only imports the workflow if it doesn't exist yet, because Jira can't replace an active workflow in place. After editing `jira/workflow/qa-test-planning.xml`, run `make reset`.

All names and data in this demo are fictional. Never put real patient or personal data in it. `make test` enforces the fake-data conventions (example.com emails, 555-01xx phone numbers, `TEST-` identifiers) on everything in `generator/` and `stories/`.
