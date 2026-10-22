# Test actors: best practices for telemedicine test users

How to specify the test users a test plan needs. Short on purpose: each rule
exists because getting it wrong makes a test fail for the wrong reason.

## Rules for every actor

1. **Create only what the scenarios use.** Every actor in the plan appears in at least one scenario.
2. **Specify only the attributes the scenarios rely on.** If a scenario depends on the patient's state of residence, say so; don't list a full profile.
3. **Scoped to one plan.** Actors are created for this plan and removed in Teardown. Never reuse shared fixtures across plans.
4. **Use what the story and reviewers give, exactly.** If the story or a review comment names a value (an insurance carrier, a member ID, a state), the plan uses it as written: never swap it for a made-up one or drop it. Keeping personal data out of tickets is the people's job; the plan doesn't police it.
5. **Make up the rest with the conventions below.** Attributes must exist in DemoCare (see `memory/system-knowledge.md`) or be named by the story or a reviewer.

## Fake-data conventions (for values you make up)

| Kind of data | Convention | Example |
| --- | --- | --- |
| Names | Role plus a phonetic letter or number | Test Patient Alpha, Dr. Test Provider One, Ops Test User Bravo |
| Email | Reserved `example.com` domain | test.patient.alpha@example.com |
| Phone | Fictional 555-0100 to 555-0199 range | 555-0142 |
| IDs (member, license, NPI, prescription) | `TEST-` prefix, never shaped like a real number | TEST-MBR-0001, TEST-LIC-TX-0001 |
| Dates of birth, visit dates | Synthetic and relative where possible | "age 34", "tomorrow 10:00 patient-local time" |
| Medical history | Generic flags, never a real diagnosis tied to a person | chronic condition: yes; controlled-substance history: no |
| Addresses | State only, unless a scenario needs more; then "100 Test Street, Testville" | resides in: TX |

## Patients

Attributes that commonly matter:

- **State of residence** and **current location state** (they can differ; licensing follows the location at visit time).
- **Age band** (adult or minor; minors need a guardian actor and guardian consent).
- **Insurance:** insured, self-pay, or coverage lapsed. An insured patient has a **carrier** (the insurance company), a plan type and a member ID; name the carrier whenever a scenario depends on it or the story or a reviewer names one.
- **Consent state:** telehealth consent current, expired, or never given; recording consent separately.
- **Time zone**, whenever a scenario involves scheduling.
- **Medical history flags**, only when a scenario branches on them (for example controlled-substance history for e-prescribing).

## Providers

- **Specialty**, and whether it is offered by video.
- **Licensed states**, each with an expiry: active, expiring soon, or expired.
- **Credentialing status:** credentialed, pending or suspended.
- **Prescribing rights:** none, standard, controlled substances (non-narcotic only; needs a TEST- DEA registration). No provider can prescribe narcotics.
- **Availability:** working hours in the provider's own time zone.

## Ops personnel

- **Role and permission level:** scheduler, support agent, compliance reviewer or admin.
- **Queues or regions handled**, when a scenario routes work to them.

## Writing an actor row

| Actor | Role | Attributes the scenarios rely on |
| --- | --- | --- |
| Test Patient Alpha | Patient | Resides in TX, located in TX at visit time; time zone America/Chicago; telehealth consent current; insured (TEST-MBR-0001) |
| Dr. Test Provider One | Provider | Primary care; licensed TX (active), OK (expired); credentialed; available 09:00–17:00 America/New_York |
