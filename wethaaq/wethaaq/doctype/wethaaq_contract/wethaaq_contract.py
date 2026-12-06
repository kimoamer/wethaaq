# Copyright (c) 2026, Hak3em and contributors
# For license information, please see license.txt

import hashlib
from html import escape
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, getdate, today, now_datetime

from wethaaq.access import require_employee_access, require_company_access
from wethaaq.signing import build_snapshot, new_signing_link, verified_snapshot
from wethaaq.identity import validate_draft_identity


SALARY_ASSIGNMENT_FIELD_MAP = {
	"base": "basic_salary",
	"variable": "variables",
	"r_t_allowance": "representative_transportation_allowance",
	"other_expenses": "other_expenses",
	"car_rent": "car_rent",
	"safe_allowance": "safe_allowance",
}

SALARY_ALLOWANCE_LABELS = {
	"representative_transportation_allowance": "بدل انتقال مندوب",
	"other_expenses": "مصروفات أخرى",
	"car_rent": "إيجار سيارة",
	"safe_allowance": "بدل خزنة",
}

SALARY_CLAUSE_NAME = "المادة الثانية: المرتب والبدلات والاستقطاعات"


class WethaaqContract(Document):
	# ── Lifecycle Hooks ────────────────────────────────────────────

	def validate(self):
		self.validate_dates()
		if self.employee:
			employee_company = require_employee_access(self.employee)
			if self.company:
				require_company_access(self.company)
				if self.company != employee_company:
					frappe.throw(_("Contract company must match the employee's company."))
		self.validate_active_employee()
		if self.employee:
			validate_draft_identity(self)
		self.sync_salary_from_assignment()
		self.render_salary_clause_snapshot()

	def before_submit(self):
		self.freeze_contract_version()
		# Persist the actual approval state before the database update.
		# Submission is approval of terms, not proof of a signature.
		self.status = "Review"
		self.employee_signature = None
		self.signature_received_at = None
		self.signature_image_hash = None
		self.signed_snapshot_hash = None
		self.signing_token_digest = None
		self.signing_expires_at = None
		self.evidence_pack_uri = None
		self.paper_evidence_hash = None
		self.paper_verified_by = None
		self.paper_verified_at = None
		self.termination_date = None
		self.termination_reason = None
		self.signing_snapshot = build_snapshot(self)
		self.signing_snapshot_hash = hashlib.sha256(self.signing_snapshot.encode("utf-8")).hexdigest()

	def on_submit(self):
		self._log_hris_event(f"Contract {self.name} approved for review/signing.")

	def before_update_after_submit(self):
		# State and evidence are only changed by locked server actions.
		previous = self.get_doc_before_save()
		if not previous:
			frappe.throw(_("Submitted contract evidence cannot be changed directly."))
		for field in ("status", "signing_snapshot", "signing_snapshot_hash", "employee_signature",
		              "signature_received_at", "signature_image_hash", "signed_snapshot_hash",
		              "signing_token_digest", "signing_expires_at", "paper_evidence_hash",
		              "paper_verified_by", "paper_verified_at", "contract_file", "termination_date",
		              "termination_reason"):
			if self.get(field) != previous.get(field):
				frappe.throw(_("Use the authorized contract lifecycle actions to change signed evidence."))

	def before_cancel(self):
		self.status = "Terminated"
		self.signing_token_digest = None
		self.signing_expires_at = None

	def on_cancel(self):
		self._log_hris_event(f"Contract {self.name} cancelled/terminated for {self.employee}.")

	# ── Validations ────────────────────────────────────────────────

	def validate_dates(self):
		if self.end_date and self.start_date and getdate(self.end_date) < getdate(self.start_date):
			frappe.throw(_("End Date cannot be before Start Date"))
		if self.get("renewed_from"):
			previous = frappe.get_doc("Wethaaq Contract", self.renewed_from)
			previous.check_permission("read")
			if previous.docstatus != 1 or previous.employee != self.employee or previous.company != self.company:
				frappe.throw(_("Renewal must reference a submitted contract for the same employee and company."))
			if previous.status not in ("Active", "Expired", "Terminated"):
				frappe.throw(_("Only active, expired or terminated contracts can be renewed."))
			end = previous.termination_date if previous.status == "Terminated" and previous.termination_date else previous.end_date
			if not end or not self.start_date or getdate(self.start_date) <= getdate(end):
				frappe.throw(_("Renewal must start after the previous contract ends. Open-ended contracts require HR review."))

	def validate_active_employee(self):
		"""Ensures the linked employee is in Active status, not just that they exist."""
		employee_status = frappe.db.get_value("Employee", self.employee, "status")
		if employee_status and employee_status != "Active":
			frappe.throw(_("Employee {0} is not Active (current status: {1})").format(
				self.employee, employee_status
			))

	def sync_salary_from_assignment(self):
		"""Copy salary values effective on the contract start date into the contract.

		The approved Salary Structure Assignment remains the source of truth while the
		contract stores a snapshot so the legal document does not change later when a
		new assignment is created.
		"""
		if not self.employee:
			return

		details = _get_salary_assignment_details(
			employee=self.employee,
			reference_date=self.start_date,
			company=self.company,
		)
		if not details:
			return

		self.salary_structure_assignment = details.get("salary_structure_assignment")
		for target_field in SALARY_ASSIGNMENT_FIELD_MAP.values():
			self.set(target_field, flt(details.get(target_field)))

		if details.get("currency"):
			self.currency = details.get("currency")

	def render_salary_clause_snapshot(self):
		"""Resolve salary placeholders and inject only non-zero allowance lines.

		The original Wethaaq Clause is re-read on every Draft validation to avoid
		duplicating generated allowance lines. The rendered HTML is then stored in the
		contract appendix as the legal snapshot that will be printed and hashed.
		"""
		for row in self.get("appendices", []):
			if row.clause != SALARY_CLAUSE_NAME:
				continue

			source_html = frappe.db.get_value("Wethaaq Clause", row.clause, "content") or row.clause_content or ""
			if not source_html:
				continue

			# The current legal wording explicitly contains this incentive phrase.
			# Remove it entirely when the incentive is zero instead of printing "0".
			if flt(self.variables) <= 0:
				source_html = source_html.replace(
					" وحافز {{variables}} جنيها مصريا مرتبط بتقييم الاداء",
					"",
				)

			allowance_lines = []
			for fieldname, label in SALARY_ALLOWANCE_LABELS.items():
				amount = flt(self.get(fieldname))
				if amount <= 0:
					continue
				allowance_lines.append(
					'<p class="ql-direction-rtl" style="text-align: right;">'
					f"كما يستحق العامل {label} قدره {_format_amount(amount)} جنيها مصريا."
					"</p>"
				)

			# Put allowance lines directly after item 1, before deductions/payment terms.
			if allowance_lines and "</p>" in source_html:
				first_paragraph_end = source_html.find("</p>") + len("</p>")
				source_html = (
					source_html[:first_paragraph_end]
					+ "".join(allowance_lines)
					+ source_html[first_paragraph_end:]
				)

			context = {
				"doc": self,
				"basic_salary": _format_amount(self.basic_salary),
				"variables": _format_amount(self.variables),
				"representative_transportation_allowance": _format_amount(self.representative_transportation_allowance),
				"other_expenses": _format_amount(self.other_expenses),
				"car_rent": _format_amount(self.car_rent),
				"safe_allowance": _format_amount(self.safe_allowance),
			}
			row.clause_content = frappe.render_template(source_html, context)

	# ── Contract Integrity ─────────────────────────────────────────

	def freeze_contract_version(self):
		"""Generates a SHA-256 content hash over all material contract fields."""
		appendix_ids = "|".join(
			sorted(row.clause for row in self.appendices if row.clause)
		)
		appendix_content = "|".join(
			row.clause_content or "" for row in self.appendices if row.clause
		)
		content_str = (
			f"{self.employee}"
			f"|{self.start_date}"
			f"|{self.end_date}"
			f"|{self.salary_structure_assignment or ''}"
			f"|{self.basic_salary}"
			f"|{self.variables}"
			f"|{self.representative_transportation_allowance}"
			f"|{self.other_expenses}"
			f"|{self.car_rent}"
			f"|{self.safe_allowance}"
			f"|{self.template}"
			f"|{self.governing_law or ''}"
			f"|{self.job_offer or ''}"
			f"|{appendix_ids}"
			f"|{appendix_content}"
		)
		self.content_hash = hashlib.sha256(content_str.encode("utf-8")).hexdigest()

	# ── E-Signature ────────────────────────────────────────────────

	def _saved_contract_for_action(self):
		"""Do not trust fields or state sent in a client-side document payload."""
		if self.is_new():
			frappe.throw(_("Save and submit the contract first."))
		doc = frappe.get_doc("Wethaaq Contract", self.name, for_update=True)
		doc.check_permission("write")
		if doc.docstatus != 1:
			frappe.throw(_("Only submitted contracts can use this action."))
		require_employee_access(doc.employee)
		require_company_access(doc.company)
		return doc

	@frappe.whitelist(methods=["POST"])
	def send_for_esignature(self):
		"""Issue a fresh, expiring link to the saved contract's rendered terms."""
		doc = self._saved_contract_for_action()
		# Legacy releases could set Signed on email dispatch alone. Such unsigned
		# contracts may be reissued, but existing real signatures are never replaced.
		if doc.status not in {"Review", "Awaiting Signature", "Draft", "Active", "Signed"} or doc.employee_signature or doc.get("paper_evidence_hash"):
			frappe.throw(_("This contract is not eligible for a new signing request."))

		employee_email = frappe.db.get_value("Employee", doc.employee, "company_email")
		if not employee_email:
			employee_email = frappe.db.get_value("Employee", doc.employee, "personal_email")
		if not employee_email:
			frappe.throw(_("Employee must have a Company Email or Personal Email set to receive the contract."))

		if doc.end_date and getdate(doc.end_date) < getdate(today()):
			frappe.throw(_("The contract end date has passed. Review renewal instead."))
		if doc.signing_snapshot or doc.signing_snapshot_hash:
			if not verified_snapshot(doc):
				frappe.throw(_("Stored contract terms failed integrity verification. Review the original contract."))
			snapshot = doc.signing_snapshot
		else:
			# Legacy approved contracts have no frozen rendering. The first
			# issue establishes a snapshot, without pretending it is historical.
			snapshot = build_snapshot(doc)
		token, values = new_signing_link(snapshot)
		values["status"] = "Active" if doc.status == "Active" else "Awaiting Signature"
		if "/contract_sign?" in (doc.evidence_pack_uri or ""):
			values["evidence_pack_uri"] = None  # legacy field was incorrectly used for the link
		doc.db_set(values)

		query = urlencode({"name": doc.name, "token": token})
		sign_url = f"{frappe.utils.get_url()}/contract_sign?{query}"
		subject = _("Signature Required: Employment Contract {0}").format(doc.name)
		message = f"""
		<p>Dear {escape(doc.employee_name or doc.employee)},</p>
		<p>Your employment contract (<b>{escape(doc.name)}</b>) is ready for your review and signature.</p>
		<p><a href="{escape(sign_url, quote=True)}">Review &amp; Sign Contract</a></p>
		<p>If you have any questions, please contact the HR department.</p>
		"""
		frappe.sendmail(
			recipients=[employee_email], subject=subject, message=message,
			reference_doctype="Wethaaq Contract", reference_name=doc.name,
		)
		doc._log_hris_event(f"Contract {doc.name} sent for e-signature.")
		return sign_url

	@frappe.whitelist(methods=["POST"])
	def mark_as_active(self):
		"""Activate a contract that actually completed electronic signing."""
		doc = self._saved_contract_for_action()
		doc.check_permission("submit")
		if doc.status != "Signed" or not doc.employee_signature or not verified_snapshot(doc):
			frappe.throw(_("A completed employee signature and verified frozen terms are required."))
		if doc.end_date and getdate(doc.end_date) < getdate(today()):
			frappe.throw(_("The contract end date has passed."))
		doc.db_set("status", "Active")
		doc._log_hris_event(f"Contract {doc.name} marked as Active manually.")

	@frappe.whitelist(methods=["POST"])
	def activate_paper_contract(self, file_url=None):
		"""Record HR's explicit verification of a private attached signed copy."""
		doc = self._saved_contract_for_action()
		doc.check_permission("submit")
		if doc.status not in ("Review", "Awaiting Signature") or doc.employee_signature:
			frappe.throw(_("Only an unsigned contract awaiting review/signature can use paper verification."))
		if not verified_snapshot(doc):
			frappe.throw(_("Verified frozen contract terms are required."))
		if doc.end_date and getdate(doc.end_date) < getdate(today()):
			frappe.throw(_("The contract end date has passed."))
		url = file_url or doc.contract_file
		if not isinstance(url, str) or not url.startswith("/private/files/"):
			frappe.throw(_("Attach the signed paper contract as a private file."))
		name = frappe.db.get_value("File", {
			"file_url": url, "attached_to_doctype": doc.doctype,
			"attached_to_name": doc.name, "is_private": 1,
		}, "name")
		if not name:
			frappe.throw(_("The signed file must be attached to this contract."))
		evidence = frappe.get_doc("File", name, for_update=True)
		evidence.check_permission("read")
		content = evidence.get_content()
		if not isinstance(content, bytes) or not content:
			frappe.throw(_("The signed file must contain readable binary evidence."))
		doc.db_set({
			"status": "Active", "contract_file": url,
			"paper_evidence_hash": hashlib.sha256(content).hexdigest(),
			"paper_verified_by": frappe.session.user, "paper_verified_at": now_datetime(),
			"signing_token_digest": None, "signing_expires_at": None,
		})
		doc.add_comment("Comment", _("HR verified the attached signed paper contract."))

	@frappe.whitelist(methods=["POST"])
	def terminate_contract(self, termination_date=None, reason=None):
		"""Terminate a submitted contract and revoke its pending signing link."""
		doc = self._saved_contract_for_action()
		doc.check_permission("cancel")
		if doc.status in {"Terminated", "Cancelled", "Expired", "Archived"}:
			frappe.throw(_("Contract is already in an inactive state ({0}).").format(doc.status))
		termination_date = termination_date or today()
		if getdate(termination_date) < getdate(doc.start_date):
			frappe.throw(_("Termination date cannot be before the contract start date."))
		if getdate(termination_date) > getdate(today()):
			frappe.throw(_("This action is for effective termination, not a future scheduled termination."))
		if not isinstance(reason, str) or not reason.strip():
			frappe.throw(_("Termination reason is required."))
		values = {
			"status": "Terminated", "termination_date": termination_date,
			"signing_token_digest": None, "signing_expires_at": None,
		}
		if reason:
			values["termination_reason"] = reason
		doc.db_set(values)
		doc._log_hris_event(f"Contract {doc.name} terminated manually on {termination_date}.")

	# ── Internal Helpers ───────────────────────────────────────────

	def _log_hris_event(self, message: str):
		"""Logs an informational HRIS integration event (not an error)."""
		frappe.logger("wethaaq.hris").info(message)


def _format_amount(value):
	amount = flt(value)
	if amount == int(amount):
		return f"{int(amount):,}"
	return f"{amount:,.2f}"


def _get_salary_assignment_details(employee, reference_date=None, company=None):
	"""Return the most recent submitted SSA effective on ``reference_date``."""
	if not employee:
		return None

	meta = frappe.get_meta("Salary Structure Assignment")
	filters = {
		"employee": employee,
		"docstatus": 1,
		"from_date": ["<=", getdate(reference_date or today())],
	}
	if company and meta.has_field("company"):
		filters["company"] = company

	fields = ["name", "from_date"]
	if meta.has_field("currency"):
		fields.append("currency")
	for source_field in SALARY_ASSIGNMENT_FIELD_MAP:
		if meta.has_field(source_field):
			fields.append(source_field)

	assignments = frappe.get_list(
		"Salary Structure Assignment",
		filters=filters,
		fields=fields,
		order_by="from_date desc, creation desc",
		limit_page_length=1,
	)
	if not assignments:
		return None

	assignment = assignments[0]
	result = {
		"salary_structure_assignment": assignment.name,
		"from_date": assignment.from_date,
		"currency": assignment.get("currency") or "",
	}
	for source_field, target_field in SALARY_ASSIGNMENT_FIELD_MAP.items():
		result[target_field] = flt(assignment.get(source_field))

	return result


def on_submit_hook(doc, method):
	"""doc_events hook — placeholder for future cross-app on_submit logic."""
	pass


@frappe.whitelist()
def get_salary_assignment_details(employee, reference_date=None, company=None):
	"""Return contract salary values from the effective approved SSA."""
	frappe.has_permission("Wethaaq Contract", ptype="write", throw=True)
	employee_company = require_employee_access(employee)
	company = company or employee_company
	require_company_access(company)
	if company != employee_company:
		frappe.throw(_("Contract company must match the employee's company."))
	return _get_salary_assignment_details(employee, reference_date, company) or {}


@frappe.whitelist()
def fetch_clauses_from_template(template):
	"""Returns the ordered list of clauses from a Wethaaq Contract Template."""
	if not template:
		return []

	template_doc = frappe.get_doc("Wethaaq Contract Template", template)
	template_doc.check_permission("read")
	clauses = []
	for row in template_doc.get("clauses", []):
		clause_content = row.clause_content
		if not clause_content and row.clause:
			clause_doc = frappe.get_doc("Wethaaq Clause", row.clause)
			clause_doc.check_permission("read")
			clause_content = clause_doc.content
		clauses.append({
			"clause": row.clause,
			"clause_content": clause_content or "",
		})
	return clauses
