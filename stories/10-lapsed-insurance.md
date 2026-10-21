Lapsed insurance switches a booking to self-pay
<!-- Seed story: billing, has acceptance criteria, no compliance areas. A common wrong assumption is that lapsed coverage blocks booking. -->

As a patient whose insurance has lapsed, I want to still book a visit as self-pay, so I can get care while I sort out coverage.

Acceptance criteria:
* Booking with lapsed coverage succeeds and marks the visit self-pay.
* The patient sees the self-pay price before confirming.
* If coverage is restored before the visit, the visit switches back to insured.
