# Test plan: {{ticket_key}} {{story_title}}

<!--
Template for every test plan the agent writes. The agent fills the sections
in dependency order (Scope, Scenarios, Preconditions, Actors and data,
Teardown) and outputs them in the order below. Guidance lines in italics are
for the agent and are replaced, not kept.
-->

**Story:** {{ticket_key}} · **Plan version:** {{version}} · **Generated:** {{generated_at}}

{{unresolved_critic_blockers}}

## 1. Scope

*State what this story changes and what the plan therefore tests. List what is explicitly out of scope, so a reviewer can see what was left out on purpose. Name the compliance areas the scope touches (consent, provider licensing by state, e-prescribing, data handling), or say "none".*

- **In scope:**
- **Out of scope:**
- **Compliance areas touched:**

## 2. Preconditions

*Everything that must be true before the first scenario runs. Name the environment and every DemoCare subsystem the scenarios need (for example scheduling, video visit, e-prescribing, billing, ops queues), plus feature flags and configuration. If a needed subsystem is missing, the test fails for the wrong reason.*

- **Environment:**
- **Subsystems required:**
- **Configuration and flags:**
- **Starting state:**

## 3. Test actors and data

*Only the actors the scenarios use, each with only the attributes the scenarios rely on. Follow `test-actors.md`. Every actor is created for this plan and removed in Teardown.*

| Actor | Role | Attributes the scenarios rely on |
| --- | --- | --- |

## 4. Test scenarios

*One scenario per behavior. Cover every acceptance criterion (when the story has them) and every in-scope compliance area, with at least one negative or edge path for each risky behavior. Steps must be concrete enough that someone else could run them without asking.*

### S1. {{scenario title}}

- **Covers:** *acceptance criterion or compliance area*
- **Actors:**
- **Steps:**
  1.
- **Expected result:**

## 5. Teardown

*Remove every actor and every record the scenarios created, in an order that respects dependencies (for example cancel visits before deleting the patient). Confirm nothing is left behind.*

1.

## Reviewer notes

*Minor issues the critic flagged but didn't block on, for the reviewer to weigh. Write "None" if there are none.*
