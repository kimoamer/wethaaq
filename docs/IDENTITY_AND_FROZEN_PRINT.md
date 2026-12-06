# Contract identity and frozen print evidence

New and draft contracts resolve Employee.national_id (when installed) first,
falling back to custom_national_id on standalone or legacy sites. Arabic
decimal digits and formatting normalize for comparison. Conflicts block new
approval without rewriting Employee or a historical contract. Read-only audit:
`bench --site SITE execute wethaaq.identity.audit_identity`. It lists record
names and issue types, not national ID values.

Version 2 snapshots include material header fields and static rendered terms.
Guest and authorized print views include the exact same frozen projection,
not current templates, clauses, salary or employee data. New signing
consumption stores server receipt time, exact signature data hash and the
signed terms hash. Print verifies these and marks legacy signatures as such.
Submitted records with no verified snapshot display an explicit evidence
warning, not reconstructed contract terms. Stored legacy snapshots are
preserved; their static display is sanitized. New templates containing active
markup or remote assets must be reviewed before approval. No claim of qualified
digital signature. Paper evidence remains the original private attachment;
the recorded hash attests to HR verification, not ongoing attachment retention.

Actual browser, Arabic print/PDF, email, file retention and permission
acceptance on a real Frappe site remain mandatory. No live data changed.
