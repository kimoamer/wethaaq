# Contract lifecycle and paper evidence

Submission now persists Review and freezes the rendered terms; it cannot
activate a contract or inherit signature evidence from an amendment. The
first email for new contracts reuses the frozen terms. Reissues reuse the
same verified snapshot and use Awaiting Signature. Legacy Active records
are not automatically demoted; legacy unsigned records without a snapshot
establish one at first issue, not retroactive evidence. Electronic activation
requires a signature and verified snapshot. Paper activation requires an
authorized submitter, a private File attached to this contract, explicit HR
verification, and stores SHA-256 of the file plus verifier/time. Cancellation
revokes links; termination requires cancel permission, effective date and
reason. Future termination scheduling is not silently simulated. Renewal is
a separate linked draft and cannot overlap the explicit predecessor.
Daily expiry is independent of notification settings. ToDo recipients must
have contract read access. No historical contract data rewritten.

Open acceptance: real print/PDF parity, original legacy identity conflicts,
secure attachment retention and email scoping, live Bench document permission
and signature flows. Paper verification is HR attestation, not automated
signature validation or a legal qualification claim. No HRIS dependency.
