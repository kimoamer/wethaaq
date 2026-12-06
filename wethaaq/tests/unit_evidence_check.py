"""Real HTML renderer / identity regression checks, with Frappe I/O mocked."""
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock
import json
from jinja2 import Environment, FileSystemLoader, select_autoescape

# Reuse the minimal Frappe stubs and the actual signing implementation.
from wethaaq.tests.run_security_checks import frappe, signing, Contract, SigningTests
from wethaaq.identity import normalize_id, resolve_id

ROOT = Path(__file__).resolve().parents[2]


class Checks(TestCase):
    def setUp(self):
        frappe.throw = Mock(side_effect=lambda msg, *args: (_ for _ in ()).throw(ValueError(msg)))

    def test_arabic_digits_and_no_conflict_overwrite(self):
        self.assertEqual(normalize_id(" ١٢٣-٤٥٦ "), "123456")
        self.assertEqual(resolve_id({"national_id": "١٢٣", "custom_national_id": "123"}), "123")
        self.assertEqual(resolve_id({"custom_national_id": "123"}), "123")
        with self.assertRaisesRegex(ValueError, "fields disagree"):
            resolve_id({"national_id": "123", "custom_national_id": "124"})

    def test_static_markup_preserves_text_and_blocks_active_content(self):
        self.assertIn("العقد", signing.static_terms('<p style="direction:rtl;">العقد</p>'))
        self.assertNotIn('href=', signing.static_terms('<a href="https://example.test">terms</a>'))
        for markup in ('<script>alert(1)</script>', '<img src="https://example.test/a">',
                       '<p onclick="alert(1)">x</p>', '<p style="background:url(https://example.test/a)">x</p>'):
            with self.assertRaises(ValueError):
                signing.static_terms(markup)

    def test_frozen_print_and_guest_use_shared_terms_and_escape_values(self):
        snapshot = {"version": 2, "contract": {"name": "C-1", "employee_name": "<employee>",
                                              "basic_salary": 9000, "currency": "EGP"},
                    "template_html": "<p>Frozen terms</p>",
                    "appendices": [{"clause": "Clause A", "html": "<p>Frozen appendix</p>"}]}
        env = Environment(loader=FileSystemLoader(ROOT), autoescape=select_autoescape(["html"]))
        env.globals["_"] = lambda x: x
        shared = env.get_template("wethaaq/templates/includes/contract_terms.html")
        args = {"contract": snapshot["contract"], "template_html": snapshot["template_html"],
                "appendices_html_list": snapshot["appendices"]}
        terms = shared.render(**args)
        self.assertIn("&lt;employee&gt;", terms)
        self.assertIn("Frozen appendix", terms)
        self.assertIn("9000", terms)
        env.globals["get_print_evidence"] = lambda doc: {"kind": "frozen", "snapshot": snapshot,
                   "status": "Signed", "snapshot_hash": "HASH", "signature_kind": "none"}
        template = env.get_template("wethaaq/wethaaq/print_format/wethaaq_contract_default_form/wethaaq_contract_default_form.html")
        output = template.render(doc=SimpleNamespace(docstatus=1))
        self.assertIn(terms, output)
        guest = (ROOT / "wethaaq/www/contract_sign.html").read_text()
        self.assertIn('include "wethaaq/templates/includes/contract_terms.html"', guest)
        self.assertNotIn("frappe.db.get_value", output)

    def test_unavailable_snapshot_does_not_render_live_template(self):
        env = Environment(loader=FileSystemLoader(ROOT), autoescape=select_autoescape(["html"]))
        env.globals.update(_=lambda x: x, get_print_evidence=lambda doc: {"kind": "unavailable", "snapshot": None})
        template = env.get_template("wethaaq/wethaaq/print_format/wethaaq_contract_default_form/wethaaq_contract_default_form.html")
        output = template.render(doc=SimpleNamespace(docstatus=1, template="MUTABLE"))
        self.assertIn("Frozen terms unavailable", output)
        self.assertNotIn("MUTABLE", output)


if __name__ == "__main__":
    main(verbosity=2)
