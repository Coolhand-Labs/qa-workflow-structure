# QA test plan generation from Jira

A self-contained demo of using Jira to generate test plans automatically and reliably. Moving a QA user story into test planning starts an agent that writes a test plan. A reviewer passes or fails the plan in Jira, and a failed review starts a revision based on the reviewer's comments.

The design is in [`qa_workflow_plan.md`](qa_workflow_plan.md).

> **Status: Build stage 7 of 9 (poller and failure drills).** Use **Start Test Planning** on a story and, within seconds, the listener claims it and moves it to Generating. The agent writes a test plan, checks it, attaches it as version 1 and moves the story to In Review. **Pass Review** is recorded. **Fail Review** starts a revise run: the agent reads the review comments, attaches version 2 (then 3, and so on), and answers each comment in its announcement. Fail Review with no comments gets a question back instead of a guess. Two listener copies share the work, and stopping one loses nothing. A poller recovers anything the webhooks miss (a lost webhook, a crashed or hung run, the database coming back), and `make drills` shows each recovery path working.

## Run it

You need Docker with at least 8 GB of memory available to it.

```sh
cp .env.example .env     # then set ANTHROPIC_API_KEY
make demo
```

The first start takes a few minutes while Jira starts and is configured. When it finishes it prints the board URL, the sample story and the logins. Then run `make open` to open the board in your browser (see [Use Jira during the demo](#use-jira-during-the-demo)).

- Jira: <http://localhost:8080>, board at <http://localhost:8080/projects/QA>
- Listener health: <http://localhost:8090/health> (which listener copy answered, database and schema status)
- Mail catcher: <http://localhost:8025> (the ops and TechOps emails land here instead of being sent)
- Logins: `reviewer` / `reviewer-demo` and `admin` / `admin-demo` (local demo defaults, set in `.env`). `qa-agent` is the agent's service account.
- Sample story: `QA-1`, in **Backlog**. Use **Start Test Planning** on it to start test planning.

Other commands:

| Command | What it does |
| --- | --- |
| `make demo` | Start everything and configure Jira. Safe to run again. |
| `make open` | Open the Jira board in your browser and print the logins |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls with token counts, posted plans |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in Backlog from a file (or write one in the Jira UI) |
| `make bootstrap` | Re-run the Jira configuration only |
| `make restart-jira` | Restart Jira. This also renews the 3-hour license (see below). |
| `make down` | Stop everything and keep the data |
| `make reset` | Stop everything and delete all data, back to a fresh first start |
| `make test` | Unit tests, plus claim tests against the coordination database (20 concurrent claimers, exactly one winner) |
| `make smoke-stack` | Check the running stack: both listener copies, the database schema, rejection of unsigned webhooks, and real Jira deliveries spread across both copies. Needs `python3` on the host. |
| `make smoke-happy` | End to end: creates a story, uses Start Test Planning, waits for plan version 1 in In Review, checks it, then uses Pass Review. Set `LLM_MODE=stub` to run it without the Claude API. |
| `make smoke-revise` | End to end: plan version 1, then Fail Review with comments (expects version 2 answering each comment), Fail Review with none (expects a question and no new version), then Pass Review. |
| `make smoke-redundancy` | Sends one webhook 11 times across both listener copies (expects exactly one run), then stops one copy and checks the next webhook still gets a plan. Use `LLM_MODE=stub` unless you want to pay for two plans. |
| `make drills` | Run every failure drill (about 10 minutes, free: stub model and short timings, restored afterwards). `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`. See [`drills/run.py`](drills/run.py) for what each one checks. |
| `make smoke-jira` | Check the Jira configuration end to end: walks a throwaway story through every transition and checks permissions, comments and signed webhooks. Needs `python3` on the host. Run it only while the listener is stopped (`docker compose stop listener listener-app`), because it briefly takes the listener's place. |

## Use Jira during the demo

Run `make open`. It opens the **QA board** and prints the logins. Log in as **`reviewer`** / **`reviewer-demo`**. The reviewer can use every transition a person uses: Start Test Planning, Pass Review and Fail Review. `admin` / `admin-demo` is the Jira administrator.

The board has one column per status: **Backlog**, **Ready for Test Planning**, **Generating**, **In Review**, **Revising** and **Ready for Development**. Each column refreshes when you reload the page.

**Start generation on a story.** Do either of these:

- Drag the card from **Backlog** to **Ready for Test Planning**.
- Open the story and use **Backlog ▸ Start Test Planning**.

Within a few seconds the listener moves it to **Generating**. About a minute later the agent attaches `test-plan-QA-n-v1.md`, comments, and moves it to **In Review**. `QA-1` is waiting in Backlog for this. Run `make agent-logs` in a terminal to watch it happen.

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
| The sample story | [`jira/seed/sample-story.md`](jira/seed/sample-story.md) |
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

[`stories/`](stories/) has 12 fictional seed stories: some with acceptance criteria and some without, some touching compliance areas and some not. The first line of a file is the story's title and the rest is its description; `<!-- comments -->` are notes for people and are stripped before the story reaches Jira. `12-pharmacist-review.md` is built to fail the critic (DemoCare has no pharmacist role) and is used by a failure drill.

To write your own, copy one of these files, then `make story FILE=stories/<your-file>.md`. Or create a story in the Jira UI.

### The code

| What | Where |
| --- | --- |
| Webhook endpoint: verifies the signature, re-reads the ticket from Jira, and decides what to do | [`app/listener/main.py`](app/listener/main.py), [`app/listener/webhook.py`](app/listener/webhook.py), [`app/listener/dispatch.py`](app/listener/dispatch.py) |
| The claim: one conditional SQL statement, so only one run per ticket on any number of listener copies | [`app/coord.py`](app/coord.py) |
| The poller: every 60 seconds one copy (an advisory lock decides which) restarts tickets left unclaimed for 15 minutes or held by an expired claim, and emails TechOps | [`app/listener/poller.py`](app/listener/poller.py) |
| Claims, failed attempts and plan versions in the coordination database | [`app/coord.py`](app/coord.py), [`app/db/migrations/`](app/db/migrations/) |
| One agent run: generate or revise, check the claim is still held, attach, comment, set fields, Submit for Review or Resubmit for Review | [`app/agent/run.py`](app/agent/run.py) |
| Which Jira comments count as review feedback (the latest In Review window, not written by the agent) | [`app/agent/feedback.py`](app/agent/feedback.py) |
| Generating, revising and self-checking the plan: dependency-ordered generation, revision from review comments, structural checks, critic, bounded fix rounds | [`app/agent/generate.py`](app/agent/generate.py), [`app/agent/plan.py`](app/agent/plan.py) |
| The model call (Claude Sonnet 5.5, or a stub for tests) | [`app/agent/llm.py`](app/agent/llm.py) |
| Every Jira read and write | [`app/jira_client/`](app/jira_client/) |
| Coordination database schema: claims, runs, failed attempts, plan versions | [`app/db/migrations/`](app/db/migrations/) |
| Load balancer in front of the two listener copies | [`deploy/load-balancer/nginx.conf`](deploy/load-balancer/nginx.conf) |

### The containers

| Container | Purpose |
| --- | --- |
| `jira`, `jira-db` | Jira Software Data Center and its own Postgres |
| `listener-app` (×2) | Two copies of the listener. Every coordination decision goes through `coord-db`, so they never double-run work. |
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

## The agent and the Claude API

- **Model:** Claude Sonnet 5.5 (`claude-sonnet-5-5`) with adaptive thinking at `high` effort, set by `AGENT_MODEL` and `AGENT_EFFORT` in `.env`.
- **Calls per plan:** one generation call, then one critic call, plus one fix call and one more critic call per fix round. There are at most 3 iterations.
- **Caching:** everything in `generator/` is sent as a cached prefix. Each call type (generate and fix, revise, critic) keeps its own cache entry, so a second call of the same type within 5 minutes reads it at the cache-read rate.
- **Refusals:** requests opt into the API's default server-side refusal fallback (`fallbacks: "default"`), so a safety decline is retried on Anthropic's recommended fallback model instead of failing the run.
- **No API key?** Set `LLM_MODE=stub` in `.env`. The agent then posts a canned placeholder plan, which is enough to see the Jira flow work.

## Coolhand Labs (the improvement layer)

[Coolhand Labs](https://coolhandlabs.com) watches the agent and proposes improvements to [`generator/`](generator/) as pull requests. It's on when `COOLHAND_API_KEY` is set in `.env`, and off otherwise.

- **Traces:** every Claude call the agent makes is recorded, labelled by call type (generate, revise, fix, critic). Coolhand's SDK is imported once at startup in [`app/listener/main.py`](app/listener/main.py) and hooks the HTTP client the Anthropic SDK uses. The API key header is masked, and nothing else (Jira, Postgres, email) is captured.
- **Review feedback:** Pass Review is sent as a "like" on the call that wrote that plan version. Fail Review is sent as a "dislike", with the review comments as the explanation. See [`app/agent/improvement.py`](app/agent/improvement.py).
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
