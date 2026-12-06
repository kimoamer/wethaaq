"""One-time emailed signing links and the exact rendered signing-page snapshot.

This is a bearer-link acknowledgement, not a qualified digital signature or a
certificate-backed verification of the signer's identity.
"""
import base64
import binascii
import hashlib
import hmac
import io
import json
import re
import secrets
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import get_datetime, getdate, now_datetime
from html.parser import HTMLParser
import bleach
from bleach.css_sanitizer import CSSSanitizer
from PIL import Image, UnidentifiedImageError

LINK_DAYS = 7
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
MAX_PNG_BYTES = 1024 * 1024
MAX_DIMENSION = 2048


def _digest(value):
	return hashlib.sha256(value.encode("utf-8")).hexdigest()


# Contract terms are static documents, not an executable page. Reject
# unsupported active/media tags rather than silently dropping legal content.
TERM_TAGS = {"p", "div", "span", "br", "hr", "b", "strong", "i", "em", "u", "s", "strike",
             "sub", "sup", "blockquote", "pre", "code", "h1", "h2", "h3", "h4", "h5", "h6",
             "ol", "ul", "li", "table", "thead", "tbody", "tfoot", "tr", "td", "th",
             "caption", "colgroup", "col", "center", "small", "big", "font", "a"}
TERM_STYLES = {"color", "background-color", "direction", "text-align", "font-weight",
               "font-style", "font-size", "font-family", "text-decoration", "line-height",
               "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
               "padding", "padding-top", "padding-bottom", "padding-left", "padding-right",
               "border", "border-width", "border-style", "border-color", "width",
               "max-width", "vertical-align", "list-style-type", "white-space"}


class StaticTerms(HTMLParser):
	def handle_starttag(self, tag, attrs):
		if tag not in TERM_TAGS:
			raise ValueError("Unsupported contract markup: " + tag)
		for name, value in attrs:
			if name.startswith("on") or name in ("src", "srcset", "action", "formaction", "background"):
				raise ValueError("Contract terms cannot contain active content or external assets")
			if name == "style" and re.search(r"url\s*\(|@import|expression\s*\(", value or "", re.I):
				raise ValueError("Contract terms cannot contain external styles")

	def handle_startendtag(self, tag, attrs):
		self.handle_starttag(tag, attrs)


def static_terms(value):
	value = value or ""
	StaticTerms().feed(value)
	# Bleach applies the final HTML/CSS allowlist. Links are displayed as text,
	# never as external requests on the signing page.
	return bleach.clean(value, tags=TERM_TAGS,
		attributes={"*": ["class", "dir", "lang", "style", "align", "colspan", "rowspan", "width", "color", "face", "size"]},
		css_sanitizer=CSSSanitizer(allowed_css_properties=TERM_STYLES),
		strip=False, strip_comments=True)


def build_snapshot(doc):
	# Freeze only what the signing page presents, rather than rereading a mutable
	# template or clause after the employee has received a link.
	fields = ("name", "employee", "employee_name", "national_id", "passport_number", "governorate",
	          "current_address", "company", "department", "legal_representative", "legal_representative_title",
	          "designation", "work_nature", "working_hours_per_day", "working_days_per_week",
	          "work_start_time", "work_end_time", "start_date", "end_date", "contract_type", "governing_law",
	          "basic_salary", "currency", "hourly_rate", "variables", "representative_transportation_allowance",
	          "other_expenses", "car_rent", "safe_allowance", "salary_structure_assignment")
	details = {key: doc.get(key) for key in fields}
	template_html = ""
	if doc.template:
		template = frappe.get_doc("Wethaaq Contract Template", doc.template)
		template.check_permission("read")
		if template.content:
			template_html = static_terms(frappe.render_template(template.content, {"doc": doc}))

	appendices = []
	for row in doc.appendices or []:
		if not row.clause:
			continue
		content = row.clause_content
		if not content:
			clause = frappe.get_doc("Wethaaq Clause", row.clause)
			clause.check_permission("read")
			content = clause.content
		appendices.append({
			"clause": row.clause,
			"html": static_terms(frappe.render_template(content, {"doc": doc})) if content else "",
		})
	if not template_html.strip() and not any(row["html"].strip() for row in appendices):
		frappe.throw(_("A contract must contain terms before it can be sent for signature."))
	return json.dumps({"version": 2, "contract": details, "template_html": template_html,
	                   "appendices": appendices}, default=str, ensure_ascii=False,
	                  sort_keys=True, separators=(",", ":"))


def new_signing_link(snapshot, now=None):
	token = secrets.token_urlsafe(32)
	return token, {
		"signing_token_digest": _digest(token),
		"signing_expires_at": (now or now_datetime()) + timedelta(days=LINK_DAYS),
		"signing_snapshot": snapshot,
		"signing_snapshot_hash": _digest(snapshot),
	}


def verified_snapshot(doc):
	"""Return validated frozen terms without accepting a signing token."""
	snapshot = doc.get("signing_snapshot")
	checksum = doc.get("signing_snapshot_hash")
	if not snapshot or not checksum or not hmac.compare_digest(checksum, _digest(snapshot)):
		return None
	try:
		data = json.loads(snapshot)
		if not isinstance(data.get("contract"), dict) or data["contract"].get("name") != doc.name:
			return None
		if not isinstance(data.get("template_html"), str) or not isinstance(data.get("appendices"), list):
			return None
		if any(not isinstance(row, dict) or not isinstance(row.get("clause"), str)
		       or not isinstance(row.get("html"), str) for row in data["appendices"]):
			return None
		# Do not re-render legacy terms from mutable sources. Validate even a
		# previously frozen payload before exposing it to a signing browser.
		data["template_html"] = static_terms(data["template_html"])
		for row in data["appendices"]:
			row["html"] = static_terms(row["html"])
		return data
	except (ValueError, TypeError, AttributeError):
		return None


def pending_snapshot(doc, token, now=None):
	"""Return the frozen payload only for an unconsumed, current signing link."""
	if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
		return None
	if doc.docstatus != 1 or doc.status not in {"Review", "Awaiting Signature", "Active"} or doc.employee_signature or doc.get("paper_evidence_hash"):
		return None
	if doc.get("end_date") and getdate(doc.get("end_date")) < getdate(now or now_datetime()):
		return None
	stored = doc.get("signing_token_digest")
	expires = doc.get("signing_expires_at")
	snapshot = doc.get("signing_snapshot")
	checksum = doc.get("signing_snapshot_hash")
	if not all((stored, expires, snapshot, checksum)):
		return None
	if not hmac.compare_digest(stored, _digest(token)):
		return None
	if get_datetime(expires) <= (now or now_datetime()):
		return None
	return verified_snapshot(doc)


def validated_signature(value):
	"""Accept bounded PNG images only; strip metadata and reject blank images."""
	prefix = "data:image/png;base64,"
	if not isinstance(value, str) or not value.startswith(prefix):
		raise ValueError("PNG signature required")
	encoded = value[len(prefix):]
	if not encoded or len(encoded) > 4 * ((MAX_PNG_BYTES + 2) // 3):
		raise ValueError("Signature exceeds the allowed size")
	try:
		raw = base64.b64decode(encoded, validate=True)
		if len(raw) > MAX_PNG_BYTES:
			raise ValueError("Signature exceeds the allowed size")
		with Image.open(io.BytesIO(raw)) as source:
			if source.format != "PNG" or min(source.size) < 1 or max(source.size) > MAX_DIMENSION:
				raise ValueError("Invalid signature image dimensions or format")
			source.verify()
		with Image.open(io.BytesIO(raw)) as source:
			image = source.convert("RGBA")
		if not image.getchannel("A").getbbox() or all(lo == hi for lo, hi in image.getextrema()):
			raise ValueError("Blank signature")
		output = io.BytesIO()
		image.save(output, format="PNG", optimize=True)
		result = output.getvalue()
		if len(result) > MAX_PNG_BYTES:
			raise ValueError("Signature exceeds the allowed size")
		return prefix + base64.b64encode(result).decode("ascii")
	except (binascii.Error, OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
		raise ValueError("Invalid signature image") from exc


def get_print_evidence(doc):
	"""Permission-checked print projection; never reconstruct signed terms."""
	from wethaaq.access import require_employee_access, require_company_access
	saved = frappe.get_doc("Wethaaq Contract", doc.name)
	saved.check_permission("read")
	saved.check_permission("print")
	require_employee_access(saved.employee)
	require_company_access(saved.company)
	if saved.docstatus == 0:
		return {"kind": "draft", "snapshot": json.loads(build_snapshot(saved))}
	snapshot = verified_snapshot(saved)
	if not snapshot:
		return {"kind": "unavailable", "snapshot": None}
	result = {"kind": "frozen", "snapshot": snapshot,
	          "snapshot_hash": saved.signing_snapshot_hash, "status": saved.status,
	          "signature_kind": "none", "signature": None}
	if saved.get("employee_signature"):
		image = saved.employee_signature
		try:
			safe_image = validated_signature(image)
		except ValueError:
			result["signature_kind"] = "invalid"
		else:
			received = saved.get("signature_received_at")
			image_hash = saved.get("signature_image_hash")
			signed_hash = saved.get("signed_snapshot_hash")
			if received and image_hash and signed_hash:
				if hmac.compare_digest(image_hash, _digest(image)) and hmac.compare_digest(signed_hash, saved.signing_snapshot_hash):
					result.update(signature_kind="verified", signature=safe_image, received_at=received,
					              signature_hash=image_hash)
				else:
					result["signature_kind"] = "invalid"
			elif any((received, image_hash, signed_hash)):
				result["signature_kind"] = "invalid"
			else:
				result.update(signature_kind="legacy", signature=safe_image)
	elif saved.get("paper_evidence_hash"):
		result.update(signature_kind="paper", paper_hash=saved.paper_evidence_hash,
		              paper_verified_at=saved.get("paper_verified_at"))
	return result
