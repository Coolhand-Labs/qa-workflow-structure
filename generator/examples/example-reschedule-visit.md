# Test plan: EX-1 Patient reschedules a booked video visit

<!-- Hand-written example of a good plan. Story: "As a patient, I want to
move my booked video visit to another open slot with the same provider, so
I don't have to cancel and rebook." Acceptance criteria: (1) the patient
can pick any open slot of the same provider in the next 14 days; (2) the
old slot is released; (3) the confirmation shows the new time in the
patient's time zone; (4) rescheduling is blocked within 2 hours of the
visit. -->

**Story:** EX-1 · **Plan version:** 1

## 1. Scope

- **In scope:** moving a booked visit to another open slot of the same provider; releasing the old slot; the confirmation time; the 2-hour cut-off.
- **Out of scope:** changing provider, cancelling, billing changes (eligibility isn't re-run on reschedule), notification channels other than email.
- **Compliance areas touched:** provider licensing by state (the new slot must still be bookable for the patient's location). No consent, e-prescribing or data-handling changes.

## 2. Preconditions

- **Environment:** ephemeral DemoCare test environment.
- **Subsystems required:** Accounts, Provider Directory, Scheduling (Billing is on because booking needs it, but isn't tested).
- **Configuration and flags:** reschedule window 14 days; reschedule cut-off 2 hours (defaults).
- **Starting state:** clock set to Monday 08:00 UTC with the clock hook; Test Patient Alpha has one booked visit with Dr. Test Provider One on Wednesday 15:00 UTC.

## 3. Test actors and data

| Actor | Role | Attributes the scenarios rely on |
| --- | --- | --- |
| Test Patient Alpha | Patient | Resides in and located in TX; time zone America/Chicago; telehealth consent current; insured (TEST-MBR-0101) |
| Test Patient Bravo | Patient | Resides in and located in TX; time zone America/Chicago; consent current; self-pay |
| Dr. Test Provider One | Provider | Primary care; licensed TX (active); credentialed; available Mon–Fri 09:00–17:00 America/New_York |

## 4. Test scenarios

### S1. Reschedule to another open slot
- **Covers:** AC1
- **Actors:** Test Patient Alpha, Dr. Test Provider One
- **Steps:**
  1. As Test Patient Alpha, open the Wednesday visit and choose **Reschedule**.
  2. Pick Thursday 14:00 America/New_York (13:00 America/Chicago, 18:00 UTC) and confirm.
- **Expected result:** the visit now shows Thursday 13:00 America/Chicago for the patient and 14:00 America/New_York for the provider; there is still exactly one booking.

### S2. Old slot is offered again
- **Covers:** AC2
- **Actors:** Test Patient Bravo, Dr. Test Provider One
- **Steps:**
  1. After S1, as Test Patient Bravo, search Dr. Test Provider One's availability for Wednesday.
- **Expected result:** Wednesday 15:00 UTC (10:00 America/Chicago) is offered and can be booked.

### S3. Confirmation uses the patient's time zone
- **Covers:** AC3
- **Actors:** Test Patient Alpha
- **Steps:**
  1. Open the confirmation email for S1 in the mail catcher.
- **Expected result:** it states Thursday 13:00 America/Chicago and names the time zone.

### S4. Blocked inside the 2-hour cut-off
- **Covers:** AC4 (negative path)
- **Actors:** Test Patient Alpha
- **Steps:**
  1. Advance the clock to Thursday 16:30 UTC with the clock hook (1 h 30 min before the visit).
  2. Try to reschedule.
- **Expected result:** **Reschedule** is unavailable with the message that visits can't be moved within 2 hours; the booking is unchanged.

### S5. Slot outside the 14-day window isn't offered
- **Covers:** AC1 (edge)
- **Actors:** Test Patient Alpha
- **Steps:**
  1. With the clock back at Monday 08:00 UTC, open **Reschedule** and look 15 days ahead.
- **Expected result:** no slots are offered beyond day 14.

### S6. Licensing still applies to the new slot
- **Covers:** LIC-1
- **Actors:** Test Patient Alpha, Dr. Test Provider One
- **Steps:**
  1. Set Test Patient Alpha's current location to OK, where Dr. Test Provider One isn't licensed.
  2. Try to reschedule.
- **Expected result:** no slots are offered, with the message that the provider isn't licensed for the patient's current location; the booking is unchanged.

## 5. Teardown

1. Cancel all of Test Patient Alpha's and Test Patient Bravo's bookings.
2. Delete both patients.
3. Delete Dr. Test Provider One's availability, then the provider.
4. Reset the clock hook.

## Reviewer notes

None.
