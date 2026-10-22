# Telemedicine compliance rules (illustrative)

> **Not legal guidance.** These are simplified, illustrative rules written for
> this demo. They give the agent realistic compliance areas to test against.
> They don't describe any real jurisdiction's law.

Within the demo, these rules are **DemoCare company policy**. A plan that
treats a violation as allowed (rather than testing that DemoCare refuses
it) is flagged at the top as possibly invalid (critic check CR-6).

Each rule is a source of test scenarios, but only when a story's scope
touches its area. A story that doesn't go near an area gets no scenarios
for it.

## Consent (CON)

- **CON-1** A patient must have current telehealth consent before a video visit can start. Consent expires 12 months after it is given.
- **CON-2** Recording a visit needs separate recording consent, given before the visit starts. Without it, recording stays off.
- **CON-3** A minor's consent comes from a guardian linked to the minor's account; the minor can't consent alone.
- **CON-4** Withdrawn consent takes effect immediately: visits that haven't started can't start.

## Provider licensing by state (LIC)

- **LIC-1** A provider may see a patient only if licensed in the state where the patient is located at the time of the visit (not where the patient lives).
- **LIC-2** An expired or suspended license blocks new bookings and blocks starting already-booked visits in that state.
- **LIC-3** When a license lapses, affected future visits are flagged to ops for rebooking; they are not silently cancelled.

## E-prescribing (RX)

- **RX-1** Only providers with prescribing rights can send prescriptions, and only to patients they've had a visit with.
- **RX-2** Controlled substances (non-narcotic only, see RX-4; for example for behavioral health) need a provider with a controlled-substance registration and a completed video visit (not a phone or chat visit).
- **RX-3** Every prescription is sent electronically to the patient's chosen pharmacy and recorded in the visit record.
- **RX-4** Providers can prescribe only medications on the approved formulary. By company policy DemoCare never prescribes narcotics, so the formulary never includes them. It does include non-narcotic controlled substances, which still follow RX-2.

## Data handling (DATA)

- **DATA-1** Visit notes, recordings and prescriptions are visible only to the patient, their treating providers and ops roles with clinical access.
- **DATA-2** Every view of a visit record by staff is written to the access log, with who, when and why.
- **DATA-3** Exports and support tickets must not include visit notes; they reference the visit by ID only.
- **DATA-4** A patient can download their own records; the download is logged.
