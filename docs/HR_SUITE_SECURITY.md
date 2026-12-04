# HR Suite — Wethaaq security foundation

- HR-facing lists use Frappe permission-aware queries; employee, company, template,
  and effective salary-assignment access is enforced. List APIs no longer return
  content_hash (a legacy signing credential), and hash regeneration is draft-only.
- A submitted contract's email dispatch freezes the rendered signing page and
  creates a random 256-bit bearer token. Only its digest, seven-day expiry and
  the snapshot are stored on the contract. Sending an email no longer claims a
  completed signature. A submitted active paper contract stays Active.
- Legacy hash-prefix links are deliberately invalid. HR can reissue unsigned
  Review/Active or legacy incorrectly Signed contracts; actual existing signatures
  are not overwritten. No historical contracts are changed by a migration patch.
- Signature submission requires POST, validates bounded nonblank PNG data,
  locks the saved contract, consumes the token, and preserves the accepted
  snapshot. Termination revokes pending links. A previously signed contract
  cannot be activated electronically without a signature.
- The guest page disables caching, uses only the frozen view, escapes its form
  arguments and no longer loads a third-party signing JavaScript CDN.
- New fields are hidden, read-only and no_copy; signature and content/evidence
  fields are no_copy. Apply the normal schema migration before testing the flow.

Limits: emailed bearer-link acknowledgement is not a certificate-backed digital
signature or proof of legal identity. Template authoring security, complete legal
evidence-pack/contract-version lifecycle, standalone installation of the salary
custom fields, paper contract activation policy, Arabic rendering, and live
concurrent/expiry/email tests remain release gates. The snapshot represents the
actual rendered signing-page terms, not a new authoritative payroll record.
Static checks run with stubbed Frappe and real Pillow; no real mail is sent.
