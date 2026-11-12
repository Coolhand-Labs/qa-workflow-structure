# QA test plan generation: Jira + C#

One of three demos in this repository (see the [top-level README](../README.md)). It is [`jira-python/`](../jira-python/) with the listener, poller and agent written in C# (.NET 10) instead of Python, and Coolhand's C# SDK, [coolhand-csharp](https://github.com/Coolhand-Labs/coolhand-csharp), instead of the Python one. The Jira setup, the workflow, the stories, the prompts and the generator material are the same, and it runs alongside the other demos on its own ports. Run every command below from this directory.

Moving a QA user story into test planning starts an agent that writes a test plan. A reviewer passes or fails the plan in Jira, and a failed review starts a revision based on the reviewer's comments. The design is in [`qa_workflow_plan.md`](../qa_workflow_plan.md).

**What it shows:** use **Start Test Planning** on a story and, within seconds, a listener claims it and moves it to Generating. The agent writes a test plan, checks it, attaches it as version 1 and moves the story to In Review. **Pass Review** finishes it. **Fail Review** starts a revision: the agent reads the review comments, attaches version 2 (then 3, and so on), and answers each comment. The point is reliability: two listener copies share the work without ever running a story twice, and a poller recovers anything the webhooks miss (a lost webhook, a crashed or hung run, a database outage). `make drills` shows each recovery path working.

## Run it

You need:

- Docker (Docker Desktop or Docker Engine with Compose v2), with at least 8 GB of memory available to it (12 GB to run this demo and `jira-python/` at once: each has its own Jira)
- `make`, `git` and `python3` (for `make open`, the smoke tests, drills and metrics). No .NET SDK is needed on the host: the app is built and tested in Docker.
- ports 8280 (Jira), 8290 (listener) and 8225 (mail) free, or other ports set in `.env`
- an Anthropic API key, or `LLM_MODE=stub` in `.env` for free placeholder plans

```sh
git clone <this repository> && cd qa-workflow-structure/jira-csharp
cp .env.example .env     # then set ANTHROPIC_API_KEY (and COOLHAND_API_KEY, optional)
make demo
```

The first start takes a few minutes while Jira starts and is configured, and the first build downloads the .NET SDK image and fetches coolhand-csharp from GitHub. When it finishes it prints the board URL, the three startup stories and the logins. Then run `make open` to open the board.

- Jira: <http://localhost:8280>, board at <http://localhost:8280/projects/QA>
- Listener health: <http://localhost:8290/health> (which listener copy answered, database and schema status, `"runtime": "csharp"`)
- Mail catcher: <http://localhost:8225> (the ops and TechOps emails land here instead of being sent)
- Logins: `reviewer` / `reviewer-demo` and `admin` / `admin-demo` (local demo defaults, set in `.env`). `qa-agent` is the agent's service account.
- Three stories waiting in **Backlog**, created at startup: `QA-1` (booking with a provider licensed in the patient's state), `QA-2` (prescribing only from the approved formulary) and `QA-3` (an on-demand consult gets the next free provider slot).

Commands:

| Command | What it does |
| --- | --- |
| `make demo` | Start everything and configure Jira. Safe to run again. |
| `make open` | Open the Jira board in your browser and print the logins |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls with token counts, posted plans |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in Backlog from a file (or write one in the Jira UI) |
| `make bootstrap` | Re-run the Jira configuration only |
| `make restart-jira` | Restart Jira. This also renews the 3-hour license. |
| `make down` | Stop everything and keep the data |
| `make reset` | Stop everything and delete all data, back to a fresh first start |
| `make test` | The C# tests: unit tests, the parity cases, and claim and poller tests against the coordination database (20 concurrent claimers, exactly one winner). Free; no Jira needed. |
| `make smoke-stack`, `smoke-happy`, `smoke-revise`, `smoke-redundancy`, `smoke-jira` | The same end-to-end checks as `jira-python/`, against this demo's ports and containers. See its README for what each does. |
| `make drills` | Every failure drill (about 10 minutes, free: stub model and short timings, restored afterwards). `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`, `policy-warning`. |
| `make metrics` | Check the success criteria against what has happened so far |

The demo script, how to use Jira during the demo, and the Jira triggers are exactly as in [`jira-python/README.md`](../jira-python/README.md), with this demo's ports.

## What's in C# and what isn't

The listener, poller and agent, everything that runs while the demo runs, are C#. The tools around them are the same Python scripts as in `jira-python/`, copied and pointed at this demo's ports and container names, as the Azure DevOps demo keeps its setup tooling, smoke tests and drills in Python:

- [`jira/`](jira/): the workflow, statuses, fields and webhook, and the bootstrap that configures a fresh Jira (runs in a `python:3.12-slim` container)
- [`tests/smoke/`](tests/smoke/), [`drills/`](drills/), [`scripts/metrics.py`](scripts/metrics.py): run on the host with `python3`, against the running stack

## The code

| What | Where |
| --- | --- |
| Webhook endpoint and health check, the startup (migrations, poller) | [`app/QaDemo/Program.cs`](app/QaDemo/Program.cs) |
| Verifying and parsing Jira's signed webhooks | [`app/QaDemo/Listener/Webhook.cs`](app/QaDemo/Listener/Webhook.cs) |
| Deciding what a change means: re-read the ticket, record reviews from its history, claim, start a run | [`app/QaDemo/Listener/Dispatch.cs`](app/QaDemo/Listener/Dispatch.cs) |
| The poller, one copy at a time under an advisory lock | [`app/QaDemo/Listener/Poller.cs`](app/QaDemo/Listener/Poller.cs) |
| The claim and everything else in the coordination database | [`app/QaDemo/Coord.cs`](app/QaDemo/Coord.cs), [`app/QaDemo/Migrate.cs`](app/QaDemo/Migrate.cs), [`shared/db/migrations/`](../shared/db/migrations/) |
| One agent run: generate or revise, check the claim, attach, comment, set fields, move on | [`app/QaDemo/Agent/Run.cs`](app/QaDemo/Agent/Run.cs) |
| Generating, revising and self-checking the plan | [`app/QaDemo/Agent/Generate.cs`](app/QaDemo/Agent/Generate.cs), [`app/QaDemo/Agent/Plan.cs`](app/QaDemo/Agent/Plan.cs) |
| Which Jira comments count as review feedback | [`app/QaDemo/Agent/Feedback.cs`](app/QaDemo/Agent/Feedback.cs) |
| The model call: Claude through Anthropic's C# SDK, or the stub | [`app/QaDemo/Agent/ClaudeLlm.cs`](app/QaDemo/Agent/ClaudeLlm.cs), [`app/QaDemo/Agent/StubLlm.cs`](app/QaDemo/Agent/StubLlm.cs), [`app/QaDemo/Agent/Llm.cs`](app/QaDemo/Agent/Llm.cs) |
| Every Jira read and write (Data Center REST API v2, the agent's personal access token) | [`app/QaDemo/Jira/`](app/QaDemo/Jira/) |
| Python's string rules where the output depends on them (whitespace, line splitting, `repr`) | [`app/QaDemo/Py.cs`](app/QaDemo/Py.cs) |
| The tests | [`app/QaDemo.Tests/`](app/QaDemo.Tests/) |

**Parity with the Python agent.** [`shared/parity/cases.json`](../shared/parity/cases.json) is built from the Python agent (`make parity-cases` in `jira-python/`). [`ParityTests`](app/QaDemo.Tests/ParityTests.cs) checks that the C# agent sends Claude the same requests (every prompt, schema and label, through full stub-model runs), writes the same plans and Jira comments, parses webhooks and Jira times the same way, builds the same poller query and alerts, and sends Coolhand the same feedback. Because this demo also talks to Jira, it checks every case exactly, including the ones the Java demo skips.

## Coolhand Labs (the improvement layer)

[Coolhand Labs](https://coolhandlabs.com) watches the agent and proposes improvements to [`generator/`](../generator/) as pull requests. It's on when `COOLHAND_API_KEY` is set in `.env`, and off otherwise.

- **The SDK comes from GitHub.** The Docker build fetches [coolhand-csharp](https://github.com/Coolhand-Labs/coolhand-csharp) at the commit pinned in [`docker-compose.yml`](docker-compose.yml) (`COOLHAND_CSHARP_SOURCE`), packs it into a local NuGet feed and builds the app against those packages. Nothing of it is vendored here. Taking a new SDK means bumping the commit. To try SDK changes before they're pushed, set `COOLHAND_CSHARP_SOURCE` in `.env` to a local checkout (for example `../../coolhand-csharp`).
- **Traces:** the Anthropic client is built through coolhand-csharp's Anthropic integration, a `DelegatingHandler` on the SDK's HTTP pipeline, so every Claude call is recorded with its request ID ([`CoolhandSdk.cs`](app/QaDemo/Agent/CoolhandSdk.cs)). Each call is labelled with the agent's workload and its call type (generate, revise, fix, critic). Only the Anthropic client is monitored: Jira, Postgres and email are never captured.
- **Review feedback:** Pass Review is sent as a "like" on the call that wrote that plan version, Fail Review as a "dislike" with the review comments as the explanation ([`Improvement.cs`](app/QaDemo/Agent/Improvement.cs)).

All content sent is fictional demo data (see the no-PHI/PII rule in [`CLAUDE.md`](../CLAUDE.md)).

## About the local Jira

The same as in [`jira-python/`](../jira-python/README.md#about-the-local-jira): Jira Software Data Center 11.3 with Atlassian's developer ("timebomb") license, which lasts 3 hours from each Jira start (`make restart-jira` renews it), two demo-only JVM security flags, and generated secrets in `.state/`. This demo's Jira is a separate instance with its own data (compose project `qa-demo-cs`).

All names and data in this demo are fictional. Never put real patient or personal data in it. `make test` enforces the fake-data conventions on everything in `generator/` and `stories/`.
