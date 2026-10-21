Provider sets weekly availability
<!-- Seed story: scheduling, has acceptance criteria, no compliance areas. Time zones matter. -->

As a provider, I want to set my weekly working hours, so patients can only book me when I'm available.

Acceptance criteria:
* A provider can set working hours per weekday in their own time zone.
* Patients only see slots inside those hours, shown in the patient's time zone.
* Changing hours doesn't remove visits that are already booked; it flags them to the Rebooking queue if they fall outside the new hours.
