# QA test plan generation demos

Five self-contained demos of generating QA test plans automatically and reliably from user stories. Moving a story into test planning starts an agent that writes a test plan with a frontier model: Claude, or an OpenAI model in Azure AI Foundry. A reviewer passes or fails it, and a failed review starts a revision based on the review comments. The point is reliability:

- every story gets a plan
- nothing is lost or duplicated
- failures recover on their own

[Coolhand Labs](https://coolhandlabs.com) observes the agent and proposes improvements to its source material.

| Demo | Ticketing system | Agent | Ports |
| --- | --- | --- | --- |
| [`jira-python/`](jira-python/) | Jira Data Center, local in Docker | Python | 8080 (Jira), 8090 (listener), 8025 (mail) |
| [`azuredevops-java/`](azuredevops-java/) | Azure DevOps Services, in the cloud (your organization) | Java 25, with [coolhand-java](https://github.com/Coolhand-Labs/coolhand-java) | 8190 (listener), 8125 (mail) |
| [`jira-csharp/`](jira-csharp/) | Jira Data Center, local in Docker (its own instance) | C# (.NET 10), with [coolhand-csharp](https://github.com/Coolhand-Labs/coolhand-csharp) | 8280 (Jira), 8290 (listener), 8225 (mail) |
| [`jiracloud-python/`](jiracloud-python/) | Jira Cloud (your site) | Python in Azure Kubernetes Service (Terraform), with an OpenAI model in Azure AI Foundry and managed identity instead of keys | 8325 (mail, forwarded from the cluster) |
| [`linear-python/`](linear-python/) | Linear (your workspace) | Python, local in Docker, with webhooks through a cloudflared quick tunnel | 8490 (listener), 8425 (mail) |

Each demo runs on its own. Change into its directory and use its commands (`make demo`, `make open`, `make down`, `make reset`, ...); its README explains them. They use different ports and container names, so they can all run at once.

## What they share

Every demo reads the same material, so changing it here changes them all:

| What | Where |
| --- | --- |
| System prompts, output schemas, the request label, Coolhand workload, critic severities | [`shared/agent/`](shared/agent/) |
| Coordination database schema (claims, runs, failed attempts, plan versions) | [`shared/db/migrations/`](shared/db/migrations/) |
| Generator source material: templates, compliance rules, critic checklist, examples, memory | [`generator/`](generator/) |
| Demo stories, and the seed stories each demo creates at startup | [`stories/`](stories/), [`stories/seed/`](stories/seed/) |
| Parity cases: the Python agent's outputs, which the Java and C# agents, and the Jira Cloud and Linear demos' Python agents, must match | [`shared/parity/cases.json`](shared/parity/cases.json) |

After changing a prompt or schema, run `make parity-cases` in `jira-python/` to rebuild the parity cases. Then `make test` here runs every demo's tests. The Jira Cloud demo bakes `shared/` and `generator/` into its image, so in the cluster a change takes effect at its next `make deploy`.

The design and its decisions are in [`qa_workflow_plan.md`](qa_workflow_plan.md).
