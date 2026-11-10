# QA test plan generation: Azure DevOps + Java

This is one of two demos in this repository; see the [top-level README](../README.md). It works the same way as [`jira-python/`](../jira-python/), but Azure DevOps Services is the ticketing system and the listener, poller and agent are written in Java. The agent reports to Coolhand Labs through [coolhand-java](https://github.com/Coolhand-Labs/coolhand-java), Coolhand's Java SDK, built straight from its GitHub repository. Run every command below from this directory.

**What it shows:** move a user story to **Ready for Test Planning**. Within seconds a listener claims it and moves it to **Generating**. The agent then writes a test plan, checks it, attaches it as version 1 and moves the story to **In Review**.

- Moving the story to **Ready for Development** passes the review.
- Moving it to **Revising** fails the review. The agent reads the review comments, attaches version 2 and answers each comment.

The point is reliability:

- Two listener copies share the work without ever running a story twice.
- A poller recovers anything the webhooks miss.
- `make drills` shows each recovery path working.

The design, including how the Jira workflow maps onto Azure DevOps, is in [`qa_workflow_plan.md`](../qa_workflow_plan.md) under "Azure DevOps + Java demo".

## Run it

You need:

- Docker with Compose v2.
- `make`, `git` and `python3`, for `make open`, the smoke tests, drills and metrics.
- Ports 8190 (listener) and 8125 (mail) free. They differ from the Jira demo's ports, so both demos can run at once.
- An Anthropic API key, or `LLM_MODE=stub` in `.env` for free placeholder plans.
- An **Azure DevOps organization you own**, and a **personal access token** for it.

### Getting the organization and token

1. Go to <https://aex.dev.azure.com>, which lists your organizations.
   - If there are none, click **Create new organization**. It's free; no Azure subscription is needed.
   - Your org URL is `https://dev.azure.com/<name>`.
   - You don't need to create a project: `make demo` makes its own.
2. In Azure DevOps, click the user settings icon (top right), then **Personal access tokens**, then **New Token**.
   - Pick that organization.
   - Under **Scopes**, choose **Full access**, with a short expiry.
   - Copy the token; it's shown only once.

### Start

```sh
cd qa-workflow-structure/azuredevops-java
cp .env.example .env     # set ADO_ORG_URL, ADO_PAT, ANTHROPIC_API_KEY (and COOLHAND_API_KEY, optional)
make demo
```

**First run** (a few minutes). In your organization, `make demo` creates:

- an inherited process, **QA Test Planning Demo**. Its User Story type gets the workflow's states, the agent's fields and the Fail Review rule.
- a project on that process, **QA-Test-Planning-Demo** (set `ADO_PROJECT` in `.env` to change the name), with board columns that follow the workflow.
- three seed stories in **New**.
- service hooks that send every story change to the listener, through a free cloudflared tunnel.

It prints the board URL; `make open` opens it. Everything it created is recorded in `.state/ado.json`.

**Later runs** find the project and resume it: the service hooks are pointed at the tunnel's new address and enabled again.

## Commands

| Command | What it does |
| --- | --- |
| `make demo` | Start everything. Creates the Azure DevOps project on the first run, or resumes it. Safe to run again. |
| `make open` | Open the Azure DevOps board in your browser |
| `make down` | Pause the service hooks and stop the local containers. The Azure DevOps project, its stories and the local data are kept; `make demo` brings everything back. |
| `make reset` | Delete the Azure DevOps project, the process and the agent's fields, and all local data. Back to a fresh first run. The deleted project stays in the organization's recycle bin for 28 days. |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls, posted plans |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in New from a file in [`../stories/`](../stories/), or write one in the Azure DevOps UI |
| `make bootstrap` | Re-run the Azure DevOps setup only (also re-points the service hooks at the current tunnel) |
| `make tunnel-url` | Print the tunnel's current public address |
| `make logs` | Follow the tunnel's and load balancer's logs |
| `make test` | Java unit tests, the shared parity cases, and claim tests against the coordination database. Free; no Azure DevOps needed. |
| `make smoke-ado` | Check the Azure DevOps setup: process, states, fields, rule, project, seed stories, service hooks |
| `make smoke-stack` | Check the running stack: both listener copies, the schema, rejection of webhooks without the secret, and real service hook deliveries through the tunnel, spread across both copies |
| `make smoke-happy` | End to end: story, then Ready for Test Planning, then plan v1 in In Review, then Ready for Development (Pass Review) |
| `make smoke-revise` | End to end: v1; Fail Review with comments (expects v2 answering each one); Fail Review with none (expects a question and no new version); then Pass Review |
| `make smoke-redundancy` | One webhook delivered 11 times across both copies (expects one run), then one copy stopped (nothing lost) |
| `make drills` | Every failure drill, free (stub model and short timings, restored afterwards). `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`, `policy-warning`. |
| `make metrics` | The success criteria, from Azure DevOps' history and the coordination database |

## Using Azure DevOps during the demo

Azure DevOps has no named transitions, so each workflow verb is a change of **State**. You can drag a card between board columns, or change State on the story.

| Verb (as in the Jira demo) | State change | Who |
| --- | --- | --- |
| Start Test Planning | New → Ready for Test Planning | you |
| Begin Generation | Ready for Test Planning → Generating | the listener |
| Submit for Review | Generating → In Review | the agent |
| Pass Review | In Review → Ready for Development | you |
| Fail Review | In Review → Revising (add your review comments first) | you |
| Resubmit for Review | Revising → In Review | the agent |

**The agent's identity.** Azure DevOps Services accounts are real Microsoft accounts, so the agent acts as the owner of `ADO_PAT`, which is you. Two things keep the agent and you apart:

- Its comments start with **🤖 QA test plan agent**. That's how it tells its own comments from your review comments.
- It never assigns stories to itself. The **Test planning agent** group on the story form shows which run is working.

Fail Review clears **Assigned To** (a process rule). If you assign yourself a story in Revising, the agent leaves it alone; unassign it to hand it back.

## Where things live

| What | Where |
| --- | --- |
| The Azure DevOps setup: process, states, fields, rule, board, seed stories, service hooks | [`ado/process.json`](ado/process.json), [`ado/bootstrap.py`](ado/bootstrap.py) |
| Pause and delete (`make down`, `make reset`) | [`ado/pause.py`](ado/pause.py), [`ado/destroy.py`](ado/destroy.py) |
| The listener: webhook endpoint (shared-secret header), dispatch, poller | [`app/src/main/java/com/example/qademo/listener/`](app/src/main/java/com/example/qademo/listener/) |
| Every Azure DevOps read and write, behind the `TicketSystem` interface | [`ado/AzureDevOps.java`](app/src/main/java/com/example/qademo/ado/AzureDevOps.java), [`tickets/TicketSystem.java`](app/src/main/java/com/example/qademo/tickets/TicketSystem.java) |
| One agent run, generation, self-check, review feedback, Coolhand | [`app/src/main/java/com/example/qademo/agent/`](app/src/main/java/com/example/qademo/agent/) |
| Claims, runs, failed attempts, plan versions | [`Coord.java`](app/src/main/java/com/example/qademo/Coord.java), [`../shared/db/migrations/`](../shared/db/migrations/) |
| Prompts, schemas, request label (shared with the Jira demo) | [`../shared/agent/`](../shared/agent/) |
| Generator material: templates, compliance rules, examples, memory (shared) | [`../generator/`](../generator/) |
| The coolhand-java version | `COOLHAND_JAVA_REF` in [`docker-compose.yml`](docker-compose.yml) |

**Containers** (compose project `qa-demo-ado`):

- `listener-app` ×2: the Java listener.
- `listener`: the nginx load balancer.
- `tunnel`: the cloudflared quick tunnel, Azure DevOps' way in.
- `coord-db`: Postgres.
- `mail`: Mailpit, catching the ops and TechOps emails.

Editing anything in `../shared/` or `../generator/` changes both demos. After changing a prompt or schema, run `make parity-cases` in `../jira-python/`, then `make test` here.
