# QA test plan generation demos

Two self-contained demos of generating QA test plans automatically and reliably from user stories. Moving a story into test planning starts an agent that writes a test plan with Claude. A reviewer passes or fails it, and a failed review starts a revision based on the review comments. The point is reliability:

- every story gets a plan
- nothing is lost or duplicated
- failures recover on their own

[Coolhand Labs](https://coolhandlabs.com) observes the agent and proposes improvements to its source material.

| Demo | Ticketing system | Agent | Ports |
| --- | --- | --- | --- |
| [`jira-python/`](jira-python/) | Jira Data Center, local in Docker | Python | 8080 (Jira), 8090 (listener), 8025 (mail) |
| [`azuredevops-java/`](azuredevops-java/) | Azure DevOps Services, in the cloud (your organization) | Java 25, with [coolhand-java](https://github.com/Coolhand-Labs/coolhand-java) | 8190 (listener), 8125 (mail) |

Each demo runs on its own. Change into its directory and use its commands (`make demo`, `make open`, `make down`, `make reset`, ...); its README explains them. The two use different ports and container names, so both can run at once.

## What they share

Both demos read the same material, so changing it here changes both:

| What | Where |
| --- | --- |
| System prompts, output schemas, the request label, Coolhand workload, critic severities | [`shared/agent/`](shared/agent/) |
| Coordination database schema (claims, runs, failed attempts, plan versions) | [`shared/db/migrations/`](shared/db/migrations/) |
| Generator source material: templates, compliance rules, critic checklist, examples, memory | [`generator/`](generator/) |
| Demo stories, and the seed stories each demo creates at startup | [`stories/`](stories/), [`stories/seed/`](stories/seed/) |
| Parity cases: the Python agent's outputs, which the Java agent must match | [`shared/parity/cases.json`](shared/parity/cases.json) |

After changing a prompt or schema, run `make parity-cases` in `jira-python/` to rebuild the parity cases. Then `make test` here runs both demos' tests.

The design and its decisions are in [`qa_workflow_plan.md`](qa_workflow_plan.md).
