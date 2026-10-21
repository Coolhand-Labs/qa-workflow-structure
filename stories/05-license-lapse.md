Provider license lapse flags future visits for rebooking
<!-- Seed story: licensing (LIC-2, LIC-3), has acceptance criteria. Needs the nightly license job hook. -->

As a scheduler, I want visits with a provider whose license has lapsed to come to me for rebooking, so patients aren't left with a visit that can't start.

Acceptance criteria:
* When a provider's license for a state expires, their future visits with patients located in that state are flagged to the Rebooking queue.
* The visits are not cancelled automatically.
* The provider no longer appears in search for patients located in that state.
