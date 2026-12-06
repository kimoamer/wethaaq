"""Isolated lifecycle checks executing the actual controller methods."""
import ast
import hashlib
import json
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import MagicMock, Mock
from datetime import date

ROOT = Path(__file__).resolve().parents[1]
path = ROOT / "wethaaq/doctype/wethaaq_contract/wethaaq_contract.py"
tree = ast.parse(path.read_text())
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
names = {"before_submit", "before_cancel", "activate_paper_contract", "mark_as_active", "validate_dates"}
methods = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in names]
for n in methods:
    n.decorator_list = []
env = {"frappe": MagicMock(), "_": lambda s: s, "hashlib": hashlib,
       "today": lambda: "2026-12-06", "now_datetime": lambda: "NOW",
       "getdate": lambda s: date.fromisoformat(str(s)[:10]),
       "build_snapshot": Mock(return_value='{"contract":{"name":"C"}}'),
       "verified_snapshot": Mock(return_value={"contract": {"name": "C"}})}
exec(compile(ast.Module(body=methods, type_ignores=[]), str(path), "exec"), env)


class Checks(TestCase):
    def setUp(self):
        self.f = env["frappe"] = MagicMock()
        self.f.throw.side_effect = lambda msg: (_ for _ in ()).throw(ValueError(msg))
        self.doc = MagicMock(status="Active", employee_signature="forged", end_date=None)
        self.doc.name = "C"
        self.doc.doctype = "Wethaaq Contract"
        self.doc._saved_contract_for_action.return_value = self.doc
        self.doc.get.side_effect = lambda field: getattr(self.doc, field, None)
        self.doc.contract_file = "/private/files/signed.pdf"
        self.f.db.get_value.return_value = "FILE"
        self.f.get_doc.return_value.get_content.return_value = b"paper evidence"
        env["verified_snapshot"].return_value = {"contract": {"name": "C"}}

    def test_submit_records_review_not_active_and_resets_inherited_evidence(self):
        env["before_submit"](self.doc)
        self.assertEqual(self.doc.status, "Review")
        self.assertIsNone(self.doc.employee_signature)
        self.assertIsNone(self.doc.paper_evidence_hash)
        self.assertEqual(self.doc.signing_snapshot_hash,
                         hashlib.sha256(self.doc.signing_snapshot.encode()).hexdigest())
        self.doc.db_set.assert_not_called()

    def test_cancel_revokes_pending_link(self):
        env["before_cancel"](self.doc)
        self.assertEqual(self.doc.status, "Terminated")
        self.assertIsNone(self.doc.signing_token_digest)
        self.assertIsNone(self.doc.signing_expires_at)

    def test_paper_activation_requires_private_attached_file(self):
        self.doc.status = "Review"
        self.doc.employee_signature = None
        with self.assertRaisesRegex(ValueError, "private file"):
            env["activate_paper_contract"](self.doc, "/files/public.pdf")
        self.doc.db_set.assert_not_called()
        self.f.db.get_value.return_value = None
        with self.assertRaisesRegex(ValueError, "attached to this contract"):
            env["activate_paper_contract"](self.doc)
        self.doc.db_set.assert_not_called()

    def test_paper_activation_records_evidence_and_revokes_token(self):
        self.doc.status = "Review"
        self.doc.employee_signature = None
        env["activate_paper_contract"](self.doc)
        self.doc.check_permission.assert_called_once_with("submit")
        values = self.doc.db_set.call_args.args[0]
        self.assertEqual(values["status"], "Active")
        self.assertEqual(values["paper_evidence_hash"], hashlib.sha256(b"paper evidence").hexdigest())
        self.assertIsNone(values["signing_token_digest"])
        self.assertEqual(self.f.db.get_value.call_args.args[1]["attached_to_name"], "C")

    def test_electronic_activation_requires_frozen_terms(self):
        self.doc.status = "Signed"
        env["verified_snapshot"].return_value = None
        with self.assertRaisesRegex(ValueError, "verified frozen terms"):
            env["mark_as_active"](self.doc)
        self.doc.db_set.assert_not_called()

    def test_renewal_cannot_overlap_predecessor(self):
        self.doc.renewed_from = "OLD"
        self.doc.employee, self.doc.company = "EMP", "A"
        self.doc.start_date, self.doc.end_date = "2026-12-01", "2027-12-01"
        old = self.f.get_doc.return_value
        old.employee, old.company, old.docstatus, old.status = "EMP", "A", 1, "Active"
        old.end_date = "2026-12-31"
        with self.assertRaisesRegex(ValueError, "after the previous contract"):
            env["validate_dates"](self.doc)
        self.doc.start_date = "2027-01-01"
        env["validate_dates"](self.doc)

if __name__ == "__main__":
    main(verbosity=2)
