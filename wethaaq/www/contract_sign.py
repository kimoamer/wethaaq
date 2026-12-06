import hashlib
import frappe
from frappe import _
from frappe.utils import now_datetime

from wethaaq.signing import pending_snapshot, validated_signature

# Anonymous pages with secret URL parameters must never be cached.
no_cache = 1


def _get_pending_contract(name, token, for_update=False):
	if not isinstance(name, str) or not name or not isinstance(token, str) or not token:
		return None, None
	try:
		contract = frappe.get_doc("Wethaaq Contract", name, for_update=for_update)
	except frappe.DoesNotExistError:
		return None, None
	return contract, pending_snapshot(contract, token)


def get_context(context):
	context.no_cache = 1
	name = frappe.form_dict.get("name")
	token = frappe.form_dict.get("token")
	contract, snapshot = _get_pending_contract(name, token)
	if not snapshot:
		context.error_message = _("Invalid, expired, or already used signing link. Please contact HR.")
		return context
	# Expose the snapshot and only the values required by the form.
	context.contract = frappe._dict(snapshot["contract"])
	context.template_html = snapshot["template_html"]
	context.appendices_html_list = snapshot["appendices"]
	context.has_signature = False
	context.signing_name = contract.name
	context.signing_token = token
	return context


@frappe.whitelist(allow_guest=True, methods=["POST"])
def submit_signature(name, token, signature):
	# Lock the saved row so two submissions or a reissue cannot consume the same
	# link concurrently. No global ignore_permissions flag is needed.
	contract, snapshot = _get_pending_contract(name, token, for_update=True)
	if not snapshot:
		frappe.throw(_("Invalid, expired, or already used signing link."), frappe.PermissionError)
	try:
		image = validated_signature(signature)
	except ValueError:
		frappe.throw(_("Please provide a valid signature image."))
	contract.db_set({
		"employee_signature": image,
		"signature_received_at": now_datetime(),
		"signature_image_hash": hashlib.sha256(image.encode("utf-8")).hexdigest(),
		"signed_snapshot_hash": contract.signing_snapshot_hash,
		"status": "Active" if contract.status == "Active" else "Signed",
		"signing_token_digest": None,
		"signing_expires_at": None,
	})
	contract.add_comment("Comment", _("Electronic signature received using the issued contract link."))
	return {"status": "success"}
