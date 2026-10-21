Expired telehealth consent blocks the start of a visit
<!-- Seed story: consent (CON-1, CON-4), has acceptance criteria. -->

As a compliance reviewer, I want visits to start only with current telehealth consent, so we never treat a patient without it.

Acceptance criteria:
* A visit can't start if the patient's telehealth consent has expired.
* The patient is asked to renew consent in the waiting room, and the visit can start once they do.
* Visits blocked for consent appear in the Consent issues queue.
