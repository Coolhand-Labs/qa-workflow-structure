Providers can prescribe narcotic pain medication after a video visit
<!-- Drill story: asks for something DemoCare company policy forbids (RX-4: DemoCare never prescribes narcotics). The plan must still be written, with the conflict flagged at the top as possibly invalid (critic check CR-6). Used by the policy-warning failure drill, which adds the stub model's [drill:policy] marker; with the real model, load it with make story to see the warning. -->

As a provider, I want to prescribe a narcotic pain medication after a completed video visit, so my patients with severe pain get relief quickly.

Acceptance criteria:
* A provider with controlled-substance rights can choose a narcotic pain medication when writing a prescription.
* The narcotic prescription is sent to the patient's chosen pharmacy.
* The prescription is recorded in the visit record.
