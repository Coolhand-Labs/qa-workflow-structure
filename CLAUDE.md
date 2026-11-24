# CLAUDE.md

## Current phase: built; follow-ups only

The Jira demo's nine build stages in `qa_workflow_plan.md` were done Oct 21, 2026. Stage 10, which split the repository into two demos and added the Azure DevOps + Java demo, was done Nov 10, 2026. Stage 11 added the Jira + C# demo and coolhand-csharp on Nov 12, 2026. Stage 12, the Jira Cloud + AKS + Foundry demo, was added on Nov 13, 2026. Stage 13 added the Linear + Python demo on Nov 24, 2026. Remaining work is in the plan's "Open questions".

When a change reveals that the plan is wrong or incomplete, update the plan in the same change, so code and plan don't drift apart.

Before committing:

- Run `make test` in each demo you touched, or at the top level for all of them.
- For anything touching runs, claims or the poller, also run `make drills` (free, stub model) in that demo.
- The Azure DevOps demo's smoke tests and drills need its `.env` (an org URL and a token) and `make demo` running.
- The Jira Cloud demo's smoke tests and drills need its `.env`, an Azure login (`make login`) and `make demo` running. They run in AKS and cost money while the cluster runs; `make down` stops it.
- The Linear demo's smoke tests and drills need its `.env` (an admin API key and the agent app's client credentials) and `make demo` running.

## What this project is

Five self-contained demos of generating QA test plans automatically and reliably from user stories. The point is reliability: every story gets a plan, nothing is lost or duplicated, and failures recover. Showing off a ticketing system's own automation features isn't the point.

Moving a story into test planning sends a webhook to our listener, which starts an agent that writes a test plan. A reviewer passes or fails it, and failures trigger a revision using the review comments. Coolhand Labs (third-party, coolhandlabs.com) observes traces, feedback and outcomes and proposes generator improvements as PRs. `qa_workflow_plan.md` is the source of truth for the design.

- **`jira-python/`**: Jira Data Center in Docker (timebomb license), with a Python listener, poller and agent.
- **`azuredevops-java/`**: Azure DevOps Services (the user's own cloud organization), with a Java 25 (Corretto) listener, poller and agent. Coolhand's SDK is built from github.com/Coolhand-Labs/coolhand-java at the commit pinned in its `docker-compose.yml`. A cloudflared quick tunnel carries the service hooks to the local listener.
- **`jira-csharp/`**: its own Jira Data Center in Docker, with a C# (.NET 10) listener, poller and agent; the Jira setup, smoke tests and drills are copies of jira-python's Python tools. Coolhand's SDK is built from github.com/Coolhand-Labs/coolhand-csharp at the commit pinned in its `docker-compose.yml` (`COOLHAND_CSHARP_SOURCE`, which can point at a local checkout while changing the SDK). No .NET is needed on the host: it builds and tests in Docker.
- **`jiracloud-python/`**: Jira Cloud (the user's site), with jira-python's agent changed for Cloud (`app/jira_client/cloud.py`, accountIds, an Atlassian service account) and for an OpenAI model in Azure AI Foundry (`app/agent/llm.py`, the Responses API with strict JSON schema). It runs in AKS, which Terraform creates (`infra/terraform/`), with Key Vault; the coordination database is Postgres in the cluster (`deploy/k8s/postgres.yaml`), with a generated password in Key Vault. Azure access is managed identity only (workload identity); API keys are disabled on Foundry. Terraform, kubectl and the Azure CLI run in a tools container (`tools/Dockerfile`), using the host's `az login`. `shared/` and `generator/` are baked into the image, so changes need `make deploy`.
- **`linear-python/`**: Linear (the user's workspace), with jira-python's listener, poller and agent changed for Linear (`app/linear_client/client.py`: GraphQL, the verbs as allowed state moves, fields mirrored into one attachment's metadata). The agent is an OAuth app acting as itself (client credentials, `app:assignable`), shown as the issue's delegate because Linear won't make an app the assignee. Status history comes from the issue's `stateHistory`, not its history feed, which merges and drops quick changes. A cloudflared quick tunnel carries the webhook to the local listener.

Each demo has its own Makefile, compose project, `.env` and `.state/`, and is run from its own directory. They use different ports and names so all can run at once. Duplication between them (drills, smoke tests, story reader) is accepted.

## Ground rules from the plan

- **Writes plans only.** The system never executes test plans.
- **No PHI or PII**, ever, in stories, comments, actors or examples.
  - All data is fictional and follows the fake-data conventions in the plan's "Demo content" section (`example.com` emails, 555-01xx phones, `TEST-` IDs).
  - This binds the content we write. At runtime the system never polices what people enter: values they give, like a carrier or member ID, reach the plan unchanged.
- **Dummy content only.** We write our own concise best-practice templates, compliance rules and examples. No client materials, skills library or existing agents. `generator/` and each demo's agent code are the sample agent areas.
- **The model never touches the ticketing system directly.** Our code does all Jira, Azure DevOps and Linear I/O; the model (Claude, or the Foundry model in `jiracloud-python/`) receives context and returns text.
- **One command per demo.**
  - `jira-python/` and `jira-csharp/`: a fresh clone, `.env` keys and `make demo` must give a running Jira and the full system.
  - `azuredevops-java/`: the same, plus `ADO_ORG_URL` and `ADO_PAT`. `make demo` creates or resumes the project; `make down` pauses it; `make reset` deletes it.
  - `jiracloud-python/`: `make login`, then `make demo` with the Azure subscription and Jira Cloud values in `.env`. `make demo` creates or resumes Azure and the Jira project; `make down` stops the cluster (the database runs in it); `make reset` deletes everything.
  - `linear-python/`: `make demo` with the Linear admin key, the agent app's client ID and secret, and `ANTHROPIC_API_KEY` in `.env`. `make demo` creates or resumes the team; `make down` pauses the webhook; `make reset` deletes the team.
- **Postgres is the coordination source of truth** (claims, failed attempts, plan versions). Ticket fields are visibility mirrors only.
- **Shared material lives once, at the top level, and every demo reads it live**:
  - `shared/agent/`: prompts, schemas, request label, Coolhand workload, critic severities
  - `shared/db/migrations/`
  - `generator/` and `stories/`

  A behaviour change to the agent lands in every demo in the same change. After an intended change, run `make parity-cases` in `jira-python/` to rebuild `shared/parity/cases.json`. The Java agent's `ParityTest`, the C# agent's `ParityTests` and `jiracloud-python`'s and `linear-python`'s `test_parity` (all but the cases about Jira itself, such as webhook bodies) must match it.

## Vocabulary

- **Statuses (4):** Ready for Test Planning, Generating, In Review, Revising. Backlog (New in Azure DevOps) and Ready for Development sit outside the workflow.
- **Transitions (verbs, Title Case):** Start Test Planning, Begin Generation, Submit for Review, Pass Review, Fail Review, Resubmit for Review. In Azure DevOps each verb is a change of State (table in the plan and in `AzureDevOps.TRANSITIONS`).
- **Generate run / revise run:** one stateless agent execution, triggered by entering Generating or Revising.
- **Claim:** a row in the `claims` table that gives one run exclusive ownership of a ticket; expires after 5 minutes.
- **Failed attempt:** a late finish or an expired claim. Hitting the self-check cap is not a failed attempt.
- **Generator source material:** everything in `generator/` (templates, compliance rules, criteria, examples, memory). Coolhand PRs change only this.

## Repository layout

See "Repository layout" in `qa_workflow_plan.md`:

- Top level: `shared/`, `generator/`, `stories/`.
- `jira-python/`: `jira/`, `app/`, `tests/`, `drills/`, `scripts/`, `deploy/`.
- `azuredevops-java/`: `ado/` (setup tooling), `app/` (Maven), `tests/smoke/`, `drills/`, `scripts/`, `deploy/`.
- `jira-csharp/`: `jira/`, `app/` (`QaDemo/`, `QaDemo.Tests/`), `tests/smoke/`, `drills/`, `scripts/`, `deploy/`.
- `jiracloud-python/`: `infra/terraform/`, `deploy/k8s/`, `tools/`, `jira/` (Cloud setup), `app/`, `tests/`, `drills/`, `scripts/`.
- `linear-python/`: `linear/` (setup tooling), `app/`, `tests/`, `drills/`, `scripts/`, `deploy/`.

## Writing style for the plan

Keep transition names as Title Case verbs. When a decision is made, write it into the plan (not just chat), and record unresolved items under "Open questions".
