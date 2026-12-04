"""Shared server-side scope checks for Wethaaq's HR-facing actions."""
import frappe
from frappe import _


def require_employee_access(employee):
	if not employee:
		frappe.throw(_("Employee is required."))
	frappe.has_permission("Employee", "read", doc=employee, throw=True)
	company = frappe.db.get_value("Employee", employee, "company")
	if not company:
		frappe.throw(_("Employee company is required."))
	return company


def require_company_access(company):
	if not company:
		frappe.throw(_("Company is required."))
	# Desk users may legitimately have Select instead of Read on Company.
	frappe.has_permission("Company", "select", doc=company, throw=True)
