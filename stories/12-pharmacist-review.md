Pharmacist reviews prescriptions before they are sent
<!-- Drill story: built to trigger a critic blocker. DemoCare has no pharmacist role (memory SK-010), so Actor realism can't pass and the self-check cap is reached. Used by the self-check-cap failure drill; not part of the normal demo. -->

As a pharmacist, I want to review each prescription before it goes to the pharmacy, so mistakes are caught early.

Acceptance criteria:
* A pharmacist sees every new prescription in a review queue.
* The pharmacist can approve or send back each prescription.
* Prescriptions are sent to the pharmacy only after approval.
