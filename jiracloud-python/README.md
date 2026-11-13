# QA test plan generation: Jira Cloud + Python on AKS + Azure AI Foundry

This is one of four demos in this repository; see the [top-level README](../README.md). It works the same way as [`jira-python/`](../jira-python/), with three differences:

- **Ticketing:** Jira Cloud (your own site), instead of a local Jira Data Center.
- **Where it runs:** the listener, poller and agent run in **Azure Kubernetes Service**, which Terraform sets up.
- **The model:** an OpenAI model in **Azure AI Foundry**, instead of Claude.

**No Azure keys anywhere.** The agent signs in to Foundry and Key Vault as a **managed identity** (AKS workload identity). API keys are turned off on the Foundry account. The coordination database runs in the cluster, with a generated password kept in Key Vault. The agent reports to Coolhand Labs through coolhand-python, which captures the Foundry calls. Run every command below from this directory.

**What it shows:** use **Start Test Planning** on a story. Within seconds a listener copy in AKS claims it and uses **Begin Generation**. The agent then writes a test plan with the Foundry model, checks it, attaches it as version 1 and uses **Submit for Review**. Then you either:

- use **Pass Review**, which records the pass, or
- use **Fail Review**, and the agent reads your review comments, attaches version 2 and answers each comment.

The point is reliability:

- Two listener copies share the work without ever running a story twice.
- A poller recovers anything the webhooks miss.
- `make drills` shows each recovery path working, in the cluster.

The design is in [`qa_workflow_plan.md`](../qa_workflow_plan.md), under "Jira Cloud + AKS + Foundry demo".

## Run it

You need:

- **Tools:** Docker with Compose v2, plus `make`, `git` and the **Azure CLI** (`brew install azure-cli`). The CLI is only for signing in; Terraform, kubectl and the rest run in a tools container.
- **An Azure subscription** where you have **Contributor** plus **Role Based Access Control Administrator** (or Owner). Terraform creates role assignments, for example letting the agent's identity call Foundry.
  - The region (`AZURE_LOCATION`, default `centralus`) must offer the model as a Global Standard deployment.
  - The region needs vCPU quota for `AKS_NODE_SIZE` (default `Standard_D2as_v6`, 2 vCPUs and 8 GB): 2 vCPUs, or 4 counting an upgrade's surge node. Changing the size rotates the node pool, which briefly needs the old size's quota too. Check with `az vm list-usage -l <region>`.
- **A Jira Cloud site** where you are a site admin. You'll also be the reviewer.
- **An Atlassian service account** for the agent (below).

### The Jira accounts

1. **The agent's service account.**
   - Go to **admin.atlassian.com → Directory → Service accounts → Create service account**.
   - For the app role, pick **Jira → User**, and give it no other apps. Setup adds it to the demo project's Administrators role, which covers everything the agent does there.
   - On the account's page, choose **Create credentials → API token**. Pick **Jira** with the scopes `read:jira-work`, `write:jira-work` and `read:jira-user` (Classic tab), and copy the token.
   - The account's email (something `@serviceaccount.atlassian.com`) is `JIRA_AGENT_EMAIL`. The token is `JIRA_AGENT_TOKEN`.
2. **Your own token.**
   - At <https://id.atlassian.com/manage-profile/security/api-tokens>, create an API token (the classic kind, without scopes). This is `JIRA_ADMIN_TOKEN`, and your Atlassian email is `JIRA_ADMIN_EMAIL`.
   - Setup runs as you: the project, workflow, fields and webhook. You also play the reviewer.
3. **`JIRA_SITE`** is your site's URL, like `https://your-site.atlassian.net`.

### Start

```sh
cd qa-workflow-structure/jiracloud-python
make .env          # creates .env; fill in the Azure and Jira values (and COOLHAND_API_KEY, optional)
make login         # signs in to Azure in your browser; prints your subscription id for AZURE_SUBSCRIPTION_ID
make demo
```

**First run** (about 20 minutes). `make demo` does these steps:

1. **Terraform** creates one resource group (`rg-qa-demo-<suffix>`) holding:
   - the AKS cluster, with one node and these add-ons: workload identity, the managed nginx ingress, the Key Vault secrets driver, and Cilium network policy;
   - the Foundry account, with keys off, a project and the model deployment;
   - Key Vault, the container registry, and the agent's managed identity with its roles;
   - cert-manager, installed in the cluster.
2. **Secrets:** it writes the service account's token, the Coolhand key, a generated webhook secret and a generated database password to Key Vault. They never go into Terraform state or the image.
3. **Image:** it builds the agent's image in the registry. `shared/` and `generator/` are baked in.
4. **Deploy:** it deploys the coordination database (Postgres, on a 4 GB volume), two listener copies and mailpit, then waits for the Let's Encrypt certificate on `qa-demo-<suffix>.<region>.cloudapp.azure.com`.
5. **Jira:** it sets up Jira Cloud:
   - a company-managed project (`JIRA_PROJECT_KEY`, default `QATP`);
   - the workflow, its statuses, the Fail Review screen, the agent's fields and the Reviewers role;
   - a Kanban board with one column per status;
   - three seed stories;
   - a webhook to the cluster, signed with the secret.

It prints the board URL; `make open` opens it. What it created in Jira is recorded in `.state/jira.json`, and the Terraform state is in `.state/terraform/`.

**Later runs** start the cluster if `make down` stopped it, apply any Terraform changes, and turn the webhook back on.

**Cost while running:**

Approximate centralus list prices, per month of running all the time (Azure bills by the hour):

| Component | Per month |
| --- | --- |
| AKS node: one `Standard_D2as_v6` ($0.103 an hour) | ~$75 |
| Load balancer (the cluster's Standard LB) | ~$18 |
| Node OS disk: 64 GB Premium SSD (AKS's default is 128 GB) | ~$10 |
| Two public IPs: the cluster's outbound IP and the ingress | ~$7 |
| Container registry (Basic) | ~$5 |
| The database's 4 GB Standard SSD volume (Postgres runs on the node) | ~$0.30 |
| AKS control plane (Free tier), Key Vault, the idle Foundry account | ~$0 |
| **Total** | **~$117** |

- **Fixed:** the table above.
- **Per use:** model tokens, a few cents per plan with gpt-5.
- **When stopped:** `make down` stops the node, and the database with it. The load balancer, IPs, the database's volume and the registry keep costing roughly $30 a month. Nothing restarts by itself.

## Commands

| Command | What it does |
| --- | --- |
| `make login` | Sign in to Azure in your browser (the tools container reuses this login) |
| `make demo` | Create or resume everything: Azure, the agent in AKS, Jira Cloud. Safe to run again. |
| `make plan` | Show what `make demo`'s Terraform step would create or change in Azure, without changing anything. Before the first `make demo` it lists everything; afterwards, only differences. |
| `make deploy` | Rebuild the agent's image and roll it out. Needed after changing `app/`, `../shared/` or `../generator/`, because they're baked into the image. |
| `make open` | Open the Jira board in your browser |
| `make mail` | Show the ops and TechOps emails at <http://localhost:8325>, forwarded from mailpit in the cluster |
| `make down` | Pause: turn the Jira webhook off and stop the cluster, with the database in it. Everything is kept, the database's data included; `make demo` resumes. |
| `make reset` | Delete what the demo created in Jira Cloud and Azure (the whole resource group), then local state |
| `make agent-logs` | Follow the listener copies and agent runs: claims, skipped duplicates, model calls, posted plans |
| `make logs` | Follow every listener copy's logs |
| `make story FILE=stories/01-cancel-visit.md` | Create a story in Backlog from a file in [`../stories/`](../stories/), or write one in Jira |
| `make bootstrap` | Re-run the Jira Cloud setup only |
| `make test` | Unit tests (including the shared parity cases and a fake Foundry endpoint) and claim tests against a local database. Free; no Azure or Jira needed. |
| `make smoke-jira` | Check the Jira setup: logins, seed stories, every transition as the right user, the reviewer-only transitions, the webhook. Scales the listener to zero while it runs. |
| `make smoke-stack` | Check the cluster: two ready copies, `/health` over HTTPS, the schema, rejection of unsigned webhooks, and real Jira deliveries through the ingress, spread across both copies |
| `make smoke-happy` | End to end: story, Start Test Planning, plan v1 in In Review, Pass Review |
| `make smoke-revise` | End to end: v1; Fail Review with comments (expects v2 answering each one); Fail Review with none (expects a question and no new version); then Pass Review |
| `make smoke-redundancy` | One webhook delivered 11 times across both pods (expects one run), then the deployment scaled to one copy (nothing lost) |
| `make drills` | Every failure drill in the cluster, free: stub model and short timings, put back afterwards. `make drill-<name>` runs one: `duplicate`, `kill-run`, `late-finish`, `cutoff`, `webhooks-off`, `db-down`, `no-feedback`, `self-check-cap`, `policy-warning`. |
| `make metrics` | The success criteria, from Jira's history and the coordination database |

The smoke tests use the model the cluster runs. For free runs, set `LLM_MODE=stub` in `.env`, then `make deploy`.

## Using Jira during the demo

**Transitions and who uses them:**

- **You** use Start Test Planning, Pass Review and Fail Review. Only the Reviewers role, which setup puts you in, can use the last two.
- **The agent** uses Begin Generation, Submit for Review and Resubmit for Review.
- **Fail Review comments:** add them before Fail Review, or on its screen.
- **Taking a story back:** Fail Review unassigns the story. If you assign yourself a story in Revising, the agent leaves it alone; unassign it to hand it back.

**The agent's identity** is the service account, so its comments, attachments and transitions show under that account's name. It tells its own comments from yours by account ID.

## Identity and secrets

| Who | Signs in to | How |
| --- | --- | --- |
| The agent's pods | Foundry (OpenAI) | Managed identity `qa-agent` (workload identity), role *Cognitive Services OpenAI User*. API keys are disabled on the account. |
| The agent's pods | The coordination database | A generated password from Key Vault (mounted as a file). The database runs in the cluster and isn't reachable from outside it. |
| The agent's pods | Key Vault | The same identity, role *Key Vault Secrets User*. The secrets are mounted as files. |
| The agent's pods | Jira Cloud | The service account's scoped token, through `api.atlassian.com` |
| You (`make` targets) | Azure | Your Azure CLI login (`make login`) |
| You | Jira Cloud | Your classic API token (setup, and the reviewer in smoke tests) |
| Jira | The listener | Webhook signed with HMAC-SHA256 (`X-Hub-Signature`); only `/jira/webhook` and `/health` are exposed |

## Where things live

| What | Where |
| --- | --- |
| Azure: cluster, Foundry, Key Vault, registry, identity, roles, cert-manager | [`infra/terraform/`](infra/terraform/) |
| Kubernetes: the coordination database, the listener deployment, ingress and TLS, Key Vault mount, mailpit | [`deploy/k8s/`](deploy/k8s/) |
| What `make` runs in the tools container | [`scripts/cloud.sh`](scripts/cloud.sh), [`tools/Dockerfile`](tools/Dockerfile) |
| The Jira Cloud setup: project, statuses, workflow, screens, fields, roles, webhook, seed stories | [`jira/cloud.json`](jira/cloud.json), [`jira/bootstrap/bootstrap.py`](jira/bootstrap/bootstrap.py) |
| Pause and delete (`make down`, `make reset`) | [`jira/bootstrap/pause.py`](jira/bootstrap/pause.py), [`jira/bootstrap/destroy.py`](jira/bootstrap/destroy.py) |
| Every Jira read and write | [`app/jira_client/cloud.py`](app/jira_client/cloud.py) |
| The Foundry call: Responses API, strict JSON schema, managed-identity token | [`app/agent/llm.py`](app/agent/llm.py) |
| Claims, runs, failed attempts, plan versions | [`app/coord.py`](app/coord.py), [`../shared/db/migrations/`](../shared/db/migrations/) |
| Prompts, schemas, request label (shared with the other demos) | [`../shared/agent/`](../shared/agent/) |
| Generator material: templates, compliance rules, examples, memory (shared) | [`../generator/`](../generator/) |
| Smoke tests, drills, metrics | [`tests/smoke/`](tests/smoke/), [`drills/run.py`](drills/run.py), [`scripts/metrics.py`](scripts/metrics.py) |

Editing anything in `../shared/` or `../generator/` changes every demo. For this one it takes effect at the next `make deploy`. After changing a prompt or schema, run `make parity-cases` in `../jira-python/`, then `make test` here.
