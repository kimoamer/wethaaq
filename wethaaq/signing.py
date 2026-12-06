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
from frappe.utils import get_datetime, now_datetime
from PIL import Image, UnidentifiedImageError

LINK_DAYS = 7
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
MAX_PNG_BYTES = 1024 * 1024
MAX_DIMENSION = 2048


def _digest(value):
	return hashlib.sha256(value.encode("utf-8")).hexdigest()


def build_snapshot(doc):
	# Freeze only what the signing page presents, rather than rereading a mutable
	# template or clause after the employee has received a link.
	fields = ("name", "employee", "employee_name", "department", "start_date",
	          "end_date", "contract_type", "governing_law")
	details = {key: doc.get(key) for key in fields}
	template_html = ""
	if doc.template:
		template = frappe.get_doc("Wethaaq Contract Template", doc.template)
		template.check_permission("read")
		if template.content:
			template_html = frappe.render_template(template.content, {"doc": doc})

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
			"html": frappe.render_template(content, {"doc": doc}) if content else "",
		})
	if not template_html.strip() and not any(row["html"].strip() for row in appendices):
		frappe.throw(_("A contract must contain terms before it can be sent for signature."))
	return json.dumps({"contract": details, "template_html": template_html,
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
		return data
	except (ValueError, TypeError, AttributeError):
		return None


def pending_snapshot(doc, token, now=None):
	"""Return the frozen payload only for an unconsumed, current signing link."""
	if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
		return None
	if doc.docstatus != 1 or doc.status not in {"Review", "Awaiting Signature", "Active"} or doc.employee_signature or doc.get("paper_evidence_hash"):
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
