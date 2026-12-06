"""HRIS canonical national ID, with legacy Wethaaq compatibility.

No write to Employee and no historical contract rewrite. ID differences are
reviewed by HR; an ID used in a frozen contract is not silently replaced.
"""
import unicodedata

import frappe
from frappe import _
from wethaaq.access import require_employee_access, require_company_access


def normalize_id(value):
    parts = []
    for ch in str(value or "").strip():
        if ch.isspace() or ch == "-":
            continue
        try:
            parts.append(str(unicodedata.decimal(ch)))
        except (ValueError, TypeError):
            parts.append(ch.upper())
    return "".join(parts)


def identity_values(employee):
    company = require_employee_access(employee)
    require_company_access(company)
    meta = frappe.get_meta("Employee")
    fields = ["name", "employee_name", "company", "department", "passport_number", "current_address"]
    fields += [field for field in ("national_id", "custom_national_id", "custom_governorate")
               if meta.has_field(field)]
    # Frappe's list API applies document and field permissions.
    rows = frappe.get_list("Employee", filters={"name": employee}, fields=fields, limit_page_length=1)
    if not rows:
        frappe.throw(_("Employee identity is unavailable with your permissions."), frappe.PermissionError)
    return rows[0]


def resolve_id(values):
    primary = normalize_id(values.get("national_id"))
    legacy = normalize_id(values.get("custom_national_id"))
    if primary and legacy and primary != legacy:
        frappe.throw(_("Employee national ID fields disagree. HR must reconcile the Employee record before issuing a new contract."))
    return primary or legacy


def validate_draft_identity(contract):
    values = identity_values(contract.employee)
    canonical = resolve_id(values)
    entered = normalize_id(contract.national_id)
    if canonical and entered and entered != canonical:
        frappe.throw(_("Contract national ID differs from Employee identity. Review the draft before approval."))
    if canonical:
        contract.national_id = canonical


@frappe.whitelist()
def employee_contract_details(employee):
    frappe.has_permission("Wethaaq Contract", "write", throw=True)
    values = identity_values(employee)
    return {field: values.get(field) for field in
            ("employee_name", "company", "department", "passport_number", "current_address")} | {
        "national_id": resolve_id(values), "governorate": values.get("custom_governorate") or "",
    }


def audit_identity():
    """Read-only Bench audit; list names and reasons, never the ID numbers."""
    frappe.has_permission("Wethaaq Contract", "read", throw=True)
    frappe.has_permission("Employee", "read", throw=True)
    meta = frappe.get_meta("Employee")
    id_fields = [field for field in ("national_id", "custom_national_id") if meta.has_field(field)]
    rows = frappe.get_list("Employee", fields=["name", *id_fields], limit_page_length=0)
    values = {row.name: row for row in rows}
    issues = []
    canonical = {}
    for row in rows:
        primary, legacy = normalize_id(row.get("national_id")), normalize_id(row.get("custom_national_id"))
        if primary and legacy and primary != legacy:
            issues.append({"employee": row.name, "issue": "employee_identity_conflict"})
        else:
            canonical[row.name] = primary or legacy
            if not primary and legacy and "national_id" in id_fields:
                issues.append({"employee": row.name, "issue": "legacy_only"})
    for row in frappe.get_list("Wethaaq Contract", fields=["name", "employee", "national_id", "docstatus"],
                               limit_page_length=0):
        current = canonical.get(row.employee)
        if row.employee in values and current and normalize_id(row.national_id) != current:
            issues.append({"contract": row.name, "employee": row.employee,
                           "issue": "draft_identity_difference" if row.docstatus == 0 else "historical_identity_difference"})
    return {"employees_checked": len(rows), "issues": issues}
