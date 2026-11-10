Patient waiting for an on-demand consult gets the next free provider slot immediately
<!-- Seed story loaded at startup: on-demand consults (SK-023), licensing (LIC-1). Needs Scheduling, Provider Directory and Video Visit. -->

As a patient, I want to request an on-demand consult and be connected as soon as a provider slot frees up, so that I'm seen without booking a set time.

Acceptance criteria:
* A patient can request an on-demand consult without choosing a provider or a time.
* As soon as a free consultation slot opens with a provider licensed in the patient's current location state, the waiting patient is offered it immediately.
* When several patients are waiting, free slots go to them in the order they asked.
* A slot that opens with a provider who isn't licensed in the patient's current location state is not offered to that patient.
* A slot given to a waiting on-demand patient is no longer offered for scheduled consultations.

All names and data in this story are fictional.
