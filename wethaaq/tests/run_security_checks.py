"""Standalone checks for contract access and signing-link behavior.

Frappe is stubbed; Pillow and the real signing code are used. Live Frappe
authorization, mail delivery and concurrent transactions need Bench acceptance.
"""
import base64
import datetime
import importlib
import io
import json
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock

from PIL import Image, ImageDraw

frappe = types.ModuleType("frappe")
frappe._ = lambda value: value
frappe.whitelist = lambda **kwargs: lambda fn: fn
frappe.PermissionError = PermissionError
frappe.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
utils = types.ModuleType("frappe.utils")
NOW = datetime.datetime(2026, 12, 5, 8)
utils.now_datetime = lambda: NOW
utils.get_datetime = lambda value: value if isinstance(value, datetime.datetime) else datetime.datetime.fromisoformat(value)
utils.getdate = lambda value: value.date() if isinstance(value, datetime.datetime) else value if isinstance(value, datetime.date) else datetime.date.fromisoformat(str(value)[:10])
frappe.utils = utils
sys.modules.update({"frappe": frappe, "frappe.utils": utils})
api = importlib.import_module("wethaaq.api")
signing = importlib.import_module("wethaaq.signing")
page = importlib.import_module("wethaaq.www.contract_sign")


class Contract:
    def __init__(self, **fields):
        self.__dict__.update(fields)

    def get(self, key):
        return getattr(self, key, None)


class SigningTests(unittest.TestCase):
    def setUp(self):
        frappe.has_permission = Mock(return_value=True)
        frappe.db = Mock()
        frappe.db.get_value.return_value = "COMPANY"
        frappe.get_list = Mock(return_value=[])
        frappe.get_all = Mock(side_effect=AssertionError("Unscoped query"))
        frappe.get_doc = Mock()
        frappe.throw = Mock(side_effect=lambda message, exc=ValueError: (_ for _ in ()).throw(exc(message)))
        frappe._dict = lambda values: types.SimpleNamespace(**values)
        self.snapshot = json.dumps({"contract": {"name": "C-1", "employee_name": "Employee"},
                                    "template_html": "<p>Frozen terms</p>", "appendices": []})
        self.token, values = signing.new_signing_link(self.snapshot, NOW)
        self.doc = Contract(name="C-1", docstatus=1, status="Review",
                            employee_signature=None, **values)
        self.doc.db_set = Mock()
        self.doc.add_comment = Mock()
        frappe.get_doc.return_value = self.doc

    def test_contract_lists_require_employee_and_use_permission_aware_queries(self):
        for method in (api.get_contract_summary, api.get_employee_contracts):
            result = method("EMP")
            self.assertEqual(result["employee"], "EMP")
            frappe.has_permission.assert_any_call("Employee", "read", doc="EMP", throw=True)
            args, kwargs = frappe.get_list.call_args
            self.assertEqual(args[0], "Wethaaq Contract")
            self.assertNotIn("content_hash", kwargs["fields"])
            self.assertEqual(kwargs["filters"]["employee"], "EMP")
        frappe.has_permission.side_effect = PermissionError
        frappe.get_list.reset_mock()
        with self.assertRaises(PermissionError):
            api.get_employee_contracts("OTHER")
        frappe.get_list.assert_not_called()

    def test_token_is_random_not_contract_hash_and_snapshot_is_frozen(self):
        token2, values2 = signing.new_signing_link(self.snapshot, NOW)
        self.assertNotEqual(self.token, token2)
        self.assertNotEqual(self.doc.signing_token_digest, self.token)
        self.assertEqual(len(self.token), 43)
        self.assertEqual(signing.pending_snapshot(self.doc, self.token, NOW)["template_html"], "<p>Frozen terms</p>")
        self.assertIsNone(signing.pending_snapshot(self.doc, self.doc.signing_snapshot_hash[:10], NOW))
        self.assertIsNone(signing.pending_snapshot(self.doc, token2, NOW))
        self.assertIsNone(signing.pending_snapshot(self.doc, self.token, NOW + datetime.timedelta(days=7)))
        self.doc.signing_snapshot += " "
        self.assertIsNone(signing.pending_snapshot(self.doc, self.token, NOW))

    def test_cancelled_signed_or_inactive_cannot_use_link(self):
        for status in ("Signed", "Expired", "Terminated", "Archived", "Draft"):
            self.doc.status = status
            self.assertIsNone(signing.pending_snapshot(self.doc, self.token, NOW))
        self.doc.status = "Active"
        self.doc.docstatus = 2
        self.assertIsNone(signing.pending_snapshot(self.doc, self.token, NOW))
        self.doc.docstatus = 1
        self.doc.employee_signature = "existing"
        self.assertIsNone(signing.pending_snapshot(self.doc, self.token, NOW))

    @staticmethod
    def png(blank=False):
        image = Image.new("RGBA", (120, 40), (0, 0, 0, 0))
        if not blank:
            ImageDraw.Draw(image).line([(5, 20), (30, 8), (80, 26)], fill=(0, 0, 0, 255), width=3)
        output = io.BytesIO()
        image.save(output, format="PNG")
        return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")

    def test_image_validation(self):
        self.assertTrue(signing.validated_signature(self.png()).startswith("data:image/png;base64,"))
        for invalid in ("data:text/html;base64,abc", "data:image/png;base64,notbase64!", self.png(True)):
            with self.assertRaises(ValueError):
                signing.validated_signature(invalid)

    def test_guest_page_only_exposes_snapshot_and_disables_cache(self):
        frappe.form_dict = {"name": "C-1", "token": self.token}
        context = page.get_context(types.SimpleNamespace())
        self.assertEqual(context.no_cache, 1)
        self.assertEqual(context.contract.name, "C-1")
        self.assertFalse(hasattr(context.contract, "signing_token_digest"))
        self.assertEqual(context.template_html, "<p>Frozen terms</p>")
        frappe.form_dict["token"] = "legacyhash"
        bad = page.get_context(types.SimpleNamespace())
        self.assertTrue(bad.error_message)
        self.assertFalse(hasattr(bad, "contract"))

    def test_submit_locks_row_and_consumes_token_only_after_valid_image(self):
        with self.assertRaises(ValueError):
            page.submit_signature("C-1", self.token, self.png(True))
        self.doc.db_set.assert_not_called()
        self.assertEqual(page.submit_signature("C-1", self.token, self.png()), {"status": "success"})
        frappe.get_doc.assert_called_with("Wethaaq Contract", "C-1", for_update=True)
        values = self.doc.db_set.call_args.args[0]
        self.assertEqual(values["status"], "Signed")
        self.assertEqual(values["signature_received_at"], NOW)
        self.assertEqual(values["signed_snapshot_hash"], self.doc.signing_snapshot_hash)
        self.assertEqual(values["signature_image_hash"], signing._digest(values["employee_signature"]))
        self.assertIsNone(values["signing_token_digest"])
        self.assertIsNone(values["signing_expires_at"])
        self.doc.__dict__.update(values)
        with self.assertRaises(PermissionError):
            page.submit_signature("C-1", self.token, self.png())
        self.doc.db_set.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
