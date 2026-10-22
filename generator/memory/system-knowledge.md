# System knowledge: DemoCare

DemoCare is the **fictional** telemedicine platform this demo writes test
plans for. This file is what an experienced DemoCare tester knows: the
subsystems, how they depend on each other, the roles that exist, and the
quirks you only learn by testing it. The critic checks *Actor realism* and
*Required subsystems* against this file: if it isn't here, it doesn't exist
in DemoCare.

Each note: the fact, why it matters, tags, and where it came from. Change
this file only through a pull request (see "Generator memory" in the plan).

## Subsystems

### SK-001 The seven subsystems
- **Fact:** DemoCare has seven subsystems: **Accounts** (patients, guardians, consent), **Provider Directory** (specialties, licenses, credentialing), **Scheduling** (availability, scheduled and on-demand consultations, rebooking), **Video Visit** (waiting room, call, recording), **E-Prescribing** (prescriptions, pharmacies), **Billing** (insurance carriers and eligibility, self-pay, claims) and **Ops Console** (queues, access log, admin).
- **Why:** Preconditions must name the subsystems a plan needs; anything else isn't real.
- **Tags:** all
- **Source:** seed

### SK-002 Dependencies between subsystems
- **Fact:** Scheduling reads licenses and credentialing from Provider Directory and consent from Accounts. Video Visit needs a booking from Scheduling. E-Prescribing needs a completed visit from Video Visit. Billing runs an eligibility check at booking time and creates a claim when a visit completes.
- **Why:** A plan that tests e-prescribing must bring up Scheduling and Video Visit too, or there is no visit to prescribe from.
- **Tags:** scheduling, video-visit, e-prescribing, billing
- **Source:** seed

### SK-003 Test environments
- **Fact:** Plans run in an ephemeral **DemoCare test environment** created per plan, with subsystems switched on individually. Two shared environments also exist, `staging` and `demo`, but plans must not use them.
- **Why:** Preconditions should say "ephemeral test environment with <subsystems>", not "staging".
- **Tags:** environment
- **Source:** seed

## Roles and permissions

### SK-010 Roles that exist
- **Fact:** Patient, Guardian, Provider, and four ops roles: **Scheduler** (books and rebooks), **Support Agent** (patient support, no clinical access), **Compliance Reviewer** (reads the access log and visit records) and **Admin**. There is no "nurse" or "pharmacist" role in DemoCare.
- **Why:** Actors with roles outside this list fail Actor realism.
- **Tags:** roles
- **Source:** seed

### SK-011 Clinical access
- **Fact:** Only treating providers, Compliance Reviewers and Admins can open visit notes. Support Agents see bookings and billing but not notes.
- **Why:** Data-handling scenarios should include a Support Agent trying to open notes and being refused.
- **Tags:** data-handling, roles, ops
- **Source:** seed

## Scheduling

### SK-020 Times are stored in UTC and shown in the viewer's time zone
- **Fact:** Bookings are stored in UTC. The patient sees their own time zone; the provider sees theirs. Confirmation emails use the patient's time zone.
- **Why:** Time-zone mistakes are the most common scheduling defect.
- **Tags:** scheduling
- **Source:** seed

### SK-021 Slots are held for 5 minutes during booking
- **Fact:** Choosing a slot holds it for 5 minutes. If the patient doesn't confirm, the hold expires and the slot is offered again.
- **Why:** Concurrency scenarios need two patients and the hold window.
- **Tags:** scheduling
- **Source:** seed

### SK-022 Provider search filters by location state
- **Fact:** The provider search shows only providers licensed in the patient's *current location* state, which the patient confirms at booking. It defaults to the state of residence.
- **Why:** Licensing scenarios must set location and residence separately.
- **Tags:** scheduling, licensing
- **Source:** seed

### SK-023 Two kinds of consultation
- **Fact:** DemoCare has two kinds of consultation. A **scheduled consultation** books a set time slot with a provider. An **on-demand consult** doesn't book a time: the patient waits for the next available free consultation slot.
- **Why:** Each scenario must say which kind it uses. Slot, hold and time-zone checks belong to scheduled consultations; on-demand consults need waiting and next-free-slot checks.
- **Tags:** scheduling, video-visit
- **Source:** product owner, Oct 22, 2026

## Video Visit

### SK-030 Start-of-visit checks
- **Fact:** When a visit starts, Video Visit re-checks three things: telehealth consent is current, the provider is licensed in the patient's current location state, and the provider is credentialed. Any failure keeps both parties in the waiting room with a reason code.
- **Why:** A booking that was valid yesterday can be blocked today; test the start, not just the booking.
- **Tags:** video-visit, consent, licensing
- **Source:** seed

### SK-031 Dropped connections
- **Fact:** If either side drops, the visit stays open for 10 minutes for rejoining. After that it ends as "incomplete", and E-Prescribing treats it as not completed.
- **Why:** Edge-path scenarios for prescribing after a dropped call.
- **Tags:** video-visit, e-prescribing
- **Source:** seed

## E-Prescribing

### SK-035 The approved formulary
- **Fact:** E-Prescribing offers only medications on DemoCare's approved formulary. By company policy DemoCare never prescribes narcotics, so the formulary never includes them and no provider can prescribe one, whatever their prescribing rights. The formulary does include non-narcotic controlled substances (for example for behavioral health), which only providers with controlled-substance rights can prescribe (RX-2).
- **Why:** "Controlled substance" and "narcotic" are not the same thing here: a provider with controlled-substance rights can prescribe a non-narcotic controlled substance but never a narcotic. Prescribing scenarios need formulary and non-formulary medications, and a narcotic as a negative case, including for a provider with controlled-substance rights. Use generic test names (for example "Test Medication A (formulary)").
- **Tags:** e-prescribing
- **Source:** product owner, Oct 22, 2026

## Provider Directory

### SK-040 License records
- **Fact:** Each provider has one license record per state, with a status (active, expired, suspended) and an expiry date. A nightly job expires licenses past their date at 00:00 UTC.
- **Why:** "License expired today" scenarios need the nightly job, or a test hook that runs it.
- **Tags:** licensing
- **Source:** seed

### SK-041 Test hooks
- **Fact:** The test environment has hooks to run the nightly license job, advance the clock, and drop a video connection on demand.
- **Why:** Plans should use these hooks instead of waiting for real time to pass.
- **Tags:** environment, licensing, video-visit
- **Source:** seed

## Billing

### SK-050 Eligibility at booking
- **Fact:** Booking runs an insurance eligibility check. Lapsed coverage doesn't block booking; it switches the visit to self-pay and tells the patient.
- **Why:** A common wrong assumption is that lapsed insurance blocks booking.
- **Tags:** billing, scheduling
- **Source:** seed

### SK-051 Insurance carriers
- **Fact:** An insured patient's coverage names a **carrier** (the insurance company, for example Aetna), a plan type and a member ID. The carrier is part of specifying a patient, and carriers can be handled differently.
- **Why:** When a story or reviewer names a carrier, or says carriers are handled differently, the actors need the carrier as an attribute and the scenarios need a patient per carrier. If what differs isn't described, ask in Reviewer notes rather than guess.
- **Tags:** billing, scheduling
- **Source:** product owner, Oct 22, 2026

## Ops Console

### SK-060 Queues
- **Fact:** Ops Console has three queues: **Rebooking** (visits needing a new provider or time), **Consent issues** and **Access review**. Each queue is handled by a role: Scheduler, Support Agent and Compliance Reviewer respectively.
- **Why:** Scenarios that "flag to ops" must name the queue and check that the item lands there.
- **Tags:** ops, licensing, consent, data-handling
- **Source:** seed

### SK-061 Access log
- **Fact:** Every staff view of a visit record writes an access-log entry with user, time and reason. Patients viewing their own records are logged too, marked "self".
- **Why:** Data-handling scenarios should check the log entry, not only that access worked.
- **Tags:** data-handling, ops
- **Source:** seed
