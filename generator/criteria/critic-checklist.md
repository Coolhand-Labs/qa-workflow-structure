# Critic checklist

The self-check runs two passes inside Generating or Revising. Structural
checks run first; the critic runs only once they pass, so it judges quality
rather than completeness. See "Self-validate" in `qa_workflow_plan.md`.

**Severity.** A **Blocker** sends the plan back for a fix round, up to the
iteration cap; if blockers remain at the cap, the plan posts with an
"Unresolved critic blockers" section. A **Minor** issue never blocks: it goes
into the plan's Reviewer notes for the reviewer to weigh. A **Flag** never
triggers a fix round either, because the story itself may ask for the
conflict; it goes in a warning at the very top of the plan and of the ticket
comment, so the reviewer sees at once that the plan may be invalid.

## Structural checks (deterministic)

| ID | Check |
| --- | --- |
| ST-1 | All five sections are present and filled. |
| ST-2 | Every acceptance criterion in the story maps to at least one scenario's **Covers** line. |
| ST-3 | Every actor a scenario uses is defined in Test actors and data. |
| ST-4 | Every actor defined is used by at least one scenario. |
| ST-5 | Every actor defined is removed in Teardown. |

## Critic checks (judgment)

| ID | Check | What it asks | Severity |
| --- | --- | --- | --- |
| CR-1 | Coverage | Every acceptance criterion (where present) and every in-scope compliance area has a scenario that genuinely exercises it, not just names it. | Blocker |
| CR-2 | Required subsystems | Preconditions name the environment and every DemoCare subsystem the scenarios need. | Blocker |
| CR-3 | Actor realism | Actors have the attributes the scenarios rely on, and nothing that doesn't exist in DemoCare (`memory/system-knowledge.md`, the story, or its review comments). Never a finding about a data value the story or a reviewer gave, such as a carrier name or member ID. | Blocker |
| CR-4 | Negative and edge paths | Failure cases are covered, not just happy paths (for example an unlicensed provider, expired consent, a dropped connection mid-visit). | Minor |
| CR-5 | Specificity | Steps and expected results are concrete enough to run without asking. | Minor |
| CR-6 | Company policy | Nothing in the plan, or in the story or review comments it follows, treats as allowed something the compliance rules (DemoCare company policy) forbid: for example a narcotic prescription, or a patient booked with a provider not licensed in their current location state. A scenario checking that DemoCare refuses it is not a conflict. | Flag |
