# OPEN PRODUCT ISSUE — date-of-birth "not in the future" check uses UTC (India boundary)

**Status: UNRESOLVED. Needs a product-owner decision. Not fixed by the QA-BUG-001 change.**

## Behaviour today

`DataAccess.create_patient` refuses a date of birth later than *today on the UTC clock* (no tolerance; QA-BUG-001's approved rule is
"reject `dob > today`"). The service has no organisation timezone setting.

## Limitation

India is UTC+5:30. Between 00:00 and 05:30 IST a baby born "today" in India has a local date that is one day ahead of the UTC date, so
registering that birth with its correct local DOB returns **HTTP 400 "Date of birth cannot be in the future"** until UTC reaches that date
(up to 5.5 hours). The same applies to any deployment east of UTC. Staff would have to wait, or enter the previous day, which records a wrong DOB.
This is pinned by `clinical/tests/test_qa_bug_001_date_of_birth_bounds.py::…KNOWN_BOUNDARY…` so any change to it is deliberate.

## Why it is not fixed here

Any fix is a product decision, not a bug fix: (a) a per-organisation timezone setting (schema and settings change, possibly migration);
(b) a fixed tolerance (rejected earlier: no clinical justification); (c) accept the limitation and document a workflow. Option (b) was tried
in an earlier draft of this change and removed on review.

## Decision needed

Which option, and who owns the organisation timezone. Until then the strict UTC rule stays; it is safe (it can only refuse, never accept a
future date) but can wrongly refuse a same-day Indian birth in the first 5.5 hours of the local day.
