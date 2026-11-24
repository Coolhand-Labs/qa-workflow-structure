# QA test plan generation: Linear + Python

One of the demos in this repository (see the [top-level README](../README.md)). It runs jira-python's listener, poller and agent against **your Linear workspace** instead of Jira. Run every command below from this directory.

Moving a story into test planning starts an agent that writes a test plan. You pass or fail the plan in Linear, and a failed review starts a revision based on your comments. The design is in [`qa_workflow_plan.md`](../qa_workflow_plan.md). How it maps onto Linear is in its "Linear + Python demo" section.

**What it shows:** move a story to **Ready for Test Planning** and, within seconds, a listener claims it and moves it to **Generating**. The agent writes a test plan, checks it, attaches it as version 1 and moves the story to **In Review**. Moving it to **Ready for Development** (Pass Review) finishes it. Moving it to **Revising** (Fail Review) starts a revision: the agent reads your review comments, attaches version 2 (then 3, and so on), and answers each comment.

The point is reliability. Two listener copies share the work without ever running a story twice, and a poller recovers anything the webhooks miss: a lost webhook, a crashed or hung run, a database outage. `make drills` shows each recovery path working.

## Run it

You need:

- Docker (Docker Desktop, or Docker Engine with Compose v2)
- `make` and `python3` (for `make open`, the smoke tests, drills and metrics)
- ports 8490 (listener) and 8425 (mail) free, or other ports set in `.env`
- a Linear workspace where you're an **admin** (a free workspace works)
- an Anthropic API key, or `LLM_MODE=stub` in `.env` for free placeholder plans

```sh
cd qa-workflow-structure/linear-python
cp .env.example .env     # then fill it in: see the next two sections
make demo
```

`make demo` takes about a minute:

1. It starts the listener copies, the coordination database, the mail catcher and a [cloudflared quick tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/). The tunnel gives the listener a public HTTPS address, with no account needed.
2. It sets up the demo's team in your workspace and points a webhook at the tunnel.
3. It prints the team's URL and three seed stories waiting in **Backlog**.

Run it again any time. It changes only what's missing, and points the webhook at the tunnel's current address, which changes on each start.

### Your Linear workspace: `LINEAR_ADMIN_API_KEY`

Setup runs as you, and you are also the reviewer in the smoke tests and drills. Only an admin can create webhooks and delete teams.

1. In Linear, open **Settings → Account → Security & access → Personal API keys → New API key**.
2. Give it **full access**, and access to **all teams**. The demo's team doesn't exist yet, so a key limited to certain teams wouldn't see it.
3. Copy the key (`lin_api_...`) into `LINEAR_ADMIN_API_KEY`. Linear shows it only once.

The demo creates its own team, `LINEAR_TEAM_KEY` (default `QATP`), and never touches your other teams. If a team with that key already exists, setup stops and asks you to choose another key.

### The agent's Linear app: `LINEAR_AGENT_CLIENT_ID` and `LINEAR_AGENT_CLIENT_SECRET`

The agent is its own identity in Linear, an OAuth app acting as itself, so its comments, uploads and state changes show under the app's name. It logs in with the client-credentials grant, with the scopes `read`, `write` and `app:assignable`.

1. Open **Settings → API → OAuth applications → New application** (workspace settings).
2. Name it, for example *QA Test Planner*. That's the name its comments show. Developer name and URL can be anything (for example `https://example.com`).
3. **Callback URL:** required by the form, but never used. `https://example.com/callback` is fine.
4. Turn on **Client credentials**. Without it, setup stops with "the agent app's client-credentials login failed".
5. Leave the app's own webhooks off. Setup creates the webhook it needs with your key.
6. Save, and copy the **Client ID** and **Client secret** into `.env`.

An app made in your workspace gets tokens for that workspace, so there's no separate install step. `make smoke-linear` checks that both logins work.

### The other keys

- `ANTHROPIC_API_KEY`: the agent calls the Claude API, about 15 cents per plan on Sonnet. Alternatively, leave it empty and set `LLM_MODE=stub` for free placeholder plans, which is enough to see the Linear flow work.
- `COOLHAND_API_KEY` (optional): turns on the [Coolhand Labs](https://coolhandlabs.com) improvement layer.

## Commands

| Command | What it does |
| --- | --- |
| `make demo` | Start everything and set up the demo's team in Linear. Safe to run again. |
| `make open` | Open the team in Linear |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls, posted plans |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in Backlog from a file (or write one in Linear) |
| `make bootstrap` | Re-run the Linear setup only, and point the webhook at the tunnel's current address |
| `make tunnel-url` | Print the tunnel's public address |
| `make down` | Pause: turn the Linear webhook off and stop everything. All data is kept; `make demo` resumes. |
| `make reset` | Delete the demo's Linear team (with its issues) and webhook, and all local data |
| `make test` | Unit tests, the shared parity cases, and claim and poller tests against the coordination database. Free; no Linear needed. |
| `make smoke-linear` | Check the Linear setup: both logins, the team's states, seed stories, the webhook, and a story walked through every step as the right user. It pauses the webhook and stops the listener copies while it walks, and brings them back afterwards. |
| `make smoke-stack` | Check the running stack: both listener copies, the schema, rejection of unsigned, wrongly signed and replayed webhooks, and real Linear deliveries through the tunnel, spread across both copies |
| `make smoke-happy` | End to end: a story, Start Test Planning, plan version 1 in In Review, then Pass Review. Uses whatever model the listener runs. |
| `make smoke-revise` | End to end: version 1, two review comments and Fail Review (expects version 2 answering both), Fail Review with no new comment (expects a question and no new version), then Pass Review |
| `make smoke-redundancy` | One webhook sent 11 times across both listener copies (expects exactly one run), then one copy stopped (the next story must still get a plan). Generates two plans; `make drill-duplicate` runs the same checks for free. |
| `make drills` | Every failure drill, in about 10 minutes, for free: stub model and short timings, restored afterwards. `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`, `policy-warning`. See [`drills/run.py`](drills/run.py). |
| `make metrics` | Check the success criteria against what has happened so far, from Linear's state history and the coordination database |

## A 10-minute demo script

1. **Start.** Run `make demo` (skip it if the demo is already running), then `make open`. In a terminal, run `make agent-logs`.
2. **The trigger.** Drag the first seed story from **Backlog** to **Ready for Test Planning**. Within a few seconds it moves to **Generating** on its own: the webhook reached a listener, which claimed the story and moved it. The agent app shows as the story's agent while it works.
3. **The plan.** A minute or two later the story lands in **In Review**, with `test-plan-QATP-n-v1.md` attached and a comment announcing it. The plan follows [`generator/templates/test-plan.md`](../generator/templates/test-plan.md): scope, preconditions, fake test users, scenarios covering each acceptance criterion, teardown.
4. **A failed review.** Add a comment saying what's missing, for example "Add a scenario where the provider's license expired the day before the visit." Then move the story to **Revising**. A minute or two later it's back in **In Review** with version 2 and a comment answering yours.
5. **Pass.** Move it to **Ready for Development**.
6. **Reliability.** Run `make drill-kill-run`. It kills the listener copy that's writing a plan, and the poller recovers the story on the other copy. The TechOps alert lands in the mail catcher (<http://localhost:8425>). `make drill-webhooks-off` shows the poller picking a story up with the webhook switched off.
7. **Proof.** `make metrics` shows the success criteria: every story got a run, how fast, and that nothing was ever done twice.

## Using Linear during the demo

The team's board has one column per state: **Backlog**, **Ready for Test Planning**, **Generating**, **In Review**, **Revising** and **Ready for Development**, plus Linear's own **Canceled** and **Duplicate**, which it won't let a team delete.

**The verbs are moves between states.** Linear has no transitions and doesn't limit who moves an issue where, so the workflow's verbs are moves:

| Verb | Move | Who |
| --- | --- | --- |
| Start Test Planning | Backlog → Ready for Test Planning | you |
| Begin Generation | Ready for Test Planning → Generating | the listener, within seconds |
| Submit for Review | Generating → In Review | the agent |
| Pass Review | In Review → Ready for Development | you |
| Fail Review | In Review → Revising | you |
| Resubmit for Review | Revising → In Review | the agent |

The agent's code makes only its own moves, and only from the states in this table. You make yours by dragging cards. Nothing stops you making the agent's moves by hand; the listener reads the story's actual state each time and does what that state calls for.

**Review comments.** Linear has no comment box on a state change, so comment first, then move the story to Revising. Every comment you leave while the story is in In Review counts as feedback for that review. Moving to Revising with no new comments gets a question back and no new version.

**Who is working on a story.** Linear won't make an app an issue's assignee, so the agent shows as the issue's **agent** (Linear's *delegate*) while it writes or revises, and clears that when it moves the story to In Review. Assignees are people:

- To work on a Revising story yourself, assign it to yourself. The agent leaves it alone.
- Unassign it to hand it back. The agent starts revising within seconds.
- Fail Review unassigns the story (the listener does it), so the agent can take it.

**The agent's fields.** Linear has no custom fields. The values jira-python keeps in custom fields (plan version, unresolved critic blockers, failed attempts, run times) are in the metadata of a **Test planning agent** link on each story, with a one-line summary such as "Plan v2 · 1 failed attempt".

**Add a story.** Either run `make story FILE=stories/05-license-lapse.md`, or create an issue in the team. Put the acceptance criteria under a line that says `Acceptance criteria:`, one bullet each. Use made-up data only.

## Where things live

| What | Where |
| --- | --- |
| The team's states and the seed stories it gets | [`linear/linear.json`](linear/linear.json) |
| Setup, pause and teardown (your API key) | [`linear/bootstrap.py`](linear/bootstrap.py), [`linear/pause.py`](linear/pause.py), [`linear/destroy.py`](linear/destroy.py) |
| Every Linear read and write the agent makes: GraphQL, the verbs table, the field mirror, uploads | [`app/linear_client/client.py`](app/linear_client/client.py) |
| The listener: signed webhooks (`Linear-Signature`, plus a one-minute freshness check), handled in the background because Linear waits only 5 seconds | [`app/listener/main.py`](app/listener/main.py), [`app/listener/webhook.py`](app/listener/webhook.py) |
| What a change means, claims, starting runs | [`app/listener/dispatch.py`](app/listener/dispatch.py), [`app/coord.py`](app/coord.py) |
| The poller | [`app/listener/poller.py`](app/listener/poller.py) |
| The agent: one run, plan generation and self-check, which comments are review feedback | [`app/agent/`](app/agent/) |
| The load balancer and tunnel | [`deploy/load-balancer/nginx.conf`](deploy/load-balancer/nginx.conf), [`docker-compose.yml`](docker-compose.yml) |
| Smoke tests, drills, metrics | [`tests/smoke/`](tests/smoke/), [`drills/run.py`](drills/run.py), [`scripts/metrics.py`](scripts/metrics.py) |

Everything the agent reads lives in the top-level [`generator/`](../generator/), with its system prompts and output schemas in [`shared/agent/`](../shared/agent/). Both are shared with the other demos and mounted read-only, so an edit, including a merged Coolhand pull request, takes effect without a rebuild.

## Tearing down

- `make down` pauses the demo: the webhook is turned off and the containers stop, and everything is kept.
- `make reset` deletes the demo's team, which takes its issues, states and labels with it, plus its webhook and all local data. Linear keeps a deleted team archived for 30 days.
- `make reset` doesn't touch what you made yourself. To remove those, revoke the API key under **Settings → Account → Security & access**, and delete the OAuth app under **Settings → API → OAuth applications**.
