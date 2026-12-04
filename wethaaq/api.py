import frappe
from frappe import _
from wethaaq.access import require_employee_access


@frappe.whitelist()
def get_contract_summary(employee: str) -> dict:
	"""Returns active contracts for a given employee.

	GET /api/method/wethaaq.api.get_contract_summary?employee=HR-EMP-001
	"""
	require_employee_access(employee)

	contracts = frappe.get_list(
		"Wethaaq Contract",
		filters={"employee": employee, "status": "Active"},
		fields=["name", "contract_type", "start_date", "end_date", "basic_salary"],
		order_by="start_date desc",
		limit_page_length=0,
	)

	return {
		"status": "success",
		"employee": employee,
		"active_contracts": contracts,
	}


@frappe.whitelist(methods=["POST"])
def generate_contract_hash(contract_name: str) -> dict:
	"""Manually regenerates the content hash for a contract (audit / integrity check).

	POST /api/method/wethaaq.api.generate_contract_hash
	Body: { "contract_name": "CONT-0001" }
	"""
	# has_permission raises PermissionError automatically if denied
	frappe.has_permission("Wethaaq Contract", ptype="write", doc=contract_name, throw=True)

	doc = frappe.get_doc("Wethaaq Contract", contract_name, for_update=True)
	doc.check_permission("write")
	require_employee_access(doc.employee)
	if doc.docstatus != 0:
		frappe.throw(_("Only draft contracts can regenerate their content hash."))
	doc.freeze_contract_version()
	doc.save()  # respects normal permissions — no ignore_permissions bypass

	return {
		"status": "success",
		"contract": contract_name,
		"hash": doc.content_hash,
	}


@frappe.whitelist()
def get_templates_for_type(contract_type: str) -> list:
	"""Returns available templates filtered by contract type.

	Used by client scripts for safe, server-authorised template dropdowns.
	GET /api/method/wethaaq.api.get_templates_for_type?contract_type=Fixed
	"""
	return frappe.get_list(
		"Wethaaq Contract Template",
		filters={"contract_type": contract_type},
		fields=["name", "template_name"],
		order_by="template_name asc",
		limit_page_length=0,
	)


@frappe.whitelist()
def get_employee_contracts(employee: str, status: str = None) -> dict:
	"""Comprehensive contract list for an employee with optional status filter.

	GET /api/method/wethaaq.api.get_employee_contracts?employee=HR-EMP-001&status=Active
	"""
	require_employee_access(employee)

	filters = {"employee": employee}
	if status:
		filters["status"] = status

	contracts = frappe.get_list(
		"Wethaaq Contract",
		filters=filters,
		fields=[
			"name", "contract_type", "status",
			"start_date", "end_date", "basic_salary",
			"template", "template_name",
		],
		order_by="start_date desc",
		limit_page_length=0,
	)

	return {
		"status": "success",
		"employee": employee,
		"contracts": contracts,
		"total": len(contracts),
	}
