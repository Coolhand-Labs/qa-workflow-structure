# Test plan: EX-2 Support agent answers a billing question without seeing visit notes

<!-- Hand-written example of a good plan for a data-handling story. Story:
"As a support agent, I want to see a patient's visits and charges, so I can
answer billing questions." Acceptance criteria: (1) the support agent sees
each visit's date, provider and charge; (2) visit notes are never shown;
(3) every lookup is written to the access log. -->

**Story:** EX-2 · **Plan version:** 1

## 1. Scope

- **In scope:** the Support Agent's visit-and-charges view in Ops Console; hiding visit notes; access logging of the lookup.
- **Out of scope:** changing charges, refunds, the patient's own billing view.
- **Compliance areas touched:** data handling (DATA-1, DATA-2, DATA-3). No consent, licensing or e-prescribing changes.

## 2. Preconditions

- **Environment:** ephemeral DemoCare test environment.
- **Subsystems required:** Accounts, Provider Directory, Scheduling, Video Visit, Billing, Ops Console (completed visits need Scheduling and Video Visit to exist).
- **Configuration and flags:** none beyond defaults.
- **Starting state:** Test Patient Charlie has two completed visits with Dr. Test Provider Two, each with a visit note and a charge.

## 3. Test actors and data

| Actor | Role | Attributes the scenarios rely on |
| --- | --- | --- |
| Test Patient Charlie | Patient | Insured (TEST-MBR-0201); two completed visits with notes and charges |
| Dr. Test Provider Two | Provider | Treating provider for both visits |
| Ops Test User Delta | Support Agent | No clinical access |
| Ops Test User Echo | Compliance Reviewer | Reads the access log |

## 4. Test scenarios

### S1. Support agent sees visits and charges
- **Covers:** AC1
- **Actors:** Ops Test User Delta, Test Patient Charlie
- **Steps:**
  1. As Ops Test User Delta, open Test Patient Charlie in Ops Console and choose **Visits and charges**.
- **Expected result:** both visits are listed with date, Dr. Test Provider Two and the charge amount.

### S2. Visit notes are not shown
- **Covers:** AC2, DATA-1
- **Actors:** Ops Test User Delta
- **Steps:**
  1. From S1, open the first visit's detail view.
  2. Request the visit's note directly by its URL.
- **Expected result:** the detail view has no notes section; the direct request is refused with "no clinical access".

### S3. The lookup is logged
- **Covers:** AC3, DATA-2
- **Actors:** Ops Test User Echo
- **Steps:**
  1. As Ops Test User Echo, open the access log filtered to Test Patient Charlie.
- **Expected result:** one entry for the S1 lookup and one for the refused S2 request, each with Ops Test User Delta, the time and the reason.

### S4. A support ticket references the visit by ID only
- **Covers:** DATA-3
- **Actors:** Ops Test User Delta
- **Steps:**
  1. From S1, create a support ticket about the first visit's charge.
- **Expected result:** the ticket contains the visit ID and charge, and no note text.

## 5. Teardown

1. Delete the support ticket from S4.
2. Delete Test Patient Charlie's visits, charges and account.
3. Delete Dr. Test Provider Two, Ops Test User Delta and Ops Test User Echo.

## Reviewer notes

None.
