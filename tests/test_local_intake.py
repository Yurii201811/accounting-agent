from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from pathlib import Path

from accounting_agent.bank_reconciliation import BankReconciliationPipeline, BankTransaction, MatchTarget
from accounting_agent.cli import main
from accounting_agent.local_intake import inspect_bundle
from accounting_agent.local_json import read_json_object
from accounting_agent.local_system import LocalAccountingSystem, sample_bundle
from accounting_agent.supplier_invoice.extraction import extract_invoice_fields
from tests.test_local_app_http import _request, _running_server


def small_bundle():
    bundle = sample_bundle()
    for key in ("supplier_invoices", "bank_transactions", "open_items"):
        bundle[key] = bundle[key][:1]
    return bundle


class LocalIntakeTests(unittest.TestCase):
    def test_preview_is_read_only_and_reopens_only_exact_completed_matches(self):
        with tempfile.TemporaryDirectory() as temp:
            system = LocalAccountingSystem(temp)
            bundle = sample_bundle()
            before = copy.deepcopy(bundle)
            report = system.preview_bundle(bundle)
            self.assertTrue(report["valid"])
            self.assertEqual(before, bundle)
            self.assertEqual([], system.list_runs())
            self.assertIsNone(report["matching_run"])
            self.assertEqual(["-91,389.00 SEK"], report["bank_net"])
            run = system.create_run(bundle, "save-after-preview")
            self.assertEqual(report["bundle_hash"], run["bundle_hash"])
            same = system.preview_bundle(dict(reversed(list(bundle.items()))))
            self.assertEqual(run["run_id"], same["matching_run"]["run_id"])
            self.assertIsNone(system.preview_bundle({**bundle, "name": "Different"})["matching_run"])
            self.assertEqual(1, len(system.list_runs()))

    def test_reports_multiple_rows_and_does_not_output_partial_totals(self):
        bundle = small_bundle()
        bundle["schema_version"] = True
        bundle["client_id"] += " "
        bundle["evaluation_date"] = "20260531"
        bundle["supplier_invoices"][0]["mock_extraction"]["amounts"]["net"] = "1.003"
        bundle["bank_transactions"][0]["date"] = "2026-02-30"
        bundle["open_items"][0]["target_type"] = "invalid"
        report = inspect_bundle(bundle)
        self.assertFalse(report["valid"])
        self.assertEqual(
            ["schema_version", "client_id", "evaluation_date", "supplier_invoices[0]",
             "bank_transactions[0]", "open_items[0]"],
            [item["path"] for item in report["issues"]],
        )
        self.assertNotIn("bank_net", report)
        self.assertNotIn("bundle_hash", report)
        with tempfile.TemporaryDirectory() as temp:
            system = LocalAccountingSystem(temp)
            self.assertEqual(report, system.preview_bundle(bundle))
            self.assertEqual([], system.list_runs())
            with self.assertRaisesRegex(ValueError, "schema_version"):
                system.create_run(bundle, "direct")
            self.assertEqual("failed", system.list_runs()[0]["status"])
            self.assertEqual(0, system.list_runs()[0]["case_count"])

    def test_duplicate_packet_names_open_items_and_identical_inputs_are_identified(self):
        bundle = small_bundle()
        for key in ("supplier_invoices", "bank_transactions", "open_items"):
            bundle[key].append(copy.deepcopy(bundle[key][0]))
        bundle["bank_transactions"][1]["transaction_id"] = "fc-bank-001"
        report = inspect_bundle(bundle)
        self.assertEqual(3, len(report["issues"]))
        for item in report["issues"]:
            self.assertTrue(item["path"].endswith("[1]"))
            self.assertIn("[0]", item["message"])

    def test_money_is_kept_separate_by_currency_and_exact_beyond_js_integer_range(self):
        bundle = small_bundle()
        row = bundle["bank_transactions"][0]
        bundle["bank_transactions"] = [
            {**row, "transaction_id": str(i), "currency": code, "amount_minor": amount}
            for i, (code, amount) in enumerate([
                ("JPY", -2), ("KWD", -1), ("sek", 9_007_199_254_740_993), ("JPY", 5),
            ])
        ]
        self.assertEqual(["3 JPY", "-0.001 KWD", "90,071,992,547,409.93 SEK"],
                         inspect_bundle(bundle)["bank_net"])

    def test_invoice_precision_and_field_shapes(self):
        bundle = small_bundle()
        invoice = bundle["supplier_invoices"][0]
        fields = invoice["mock_extraction"]
        for code, amount, expected in (
            ("KWD", "1.123", "1.123"), ("JPY", "3.00", "3"),
            ("SEK", "3,10", "3.10"), ("SEK", "1.239", None), ("JPY", "2.01", None),
        ):
            with self.subTest(code=code, amount=amount):
                fields.update(currency=code, amounts={"gross": amount})
                self.assertEqual(expected, extract_invoice_fields(invoice)["amounts"]["gross"])
                self.assertEqual(expected is not None, inspect_bundle(bundle)["valid"])
        fields.update(currency="SEK", amounts={"gross": None})
        self.assertTrue(inspect_bundle(bundle)["valid"])  # Missing evidence stays reviewable.
        for key, invalid in (
            ("amounts", []), ("amounts", {"gross": 2.01}), ("amounts", {"gross": True}),
            ("amounts", {"gross": "-1.00"}), ("extraction_confidence", "NaN"),
            ("extraction_confidence", 1.1), ("supplier_org_number", 42),
            ("period_locked", "false"), ("vat_rate", "1e999999"),
            ("due_date", "2026-02-31"), ("invoice_date", "20260501"), ("field_confidence", []),
        ):
            with self.subTest(key=key, invalid=invalid):
                invoice["mock_extraction"] = {**fields, key: invalid}
                self.assertFalse(inspect_bundle(bundle)["valid"])

    def test_bank_inputs_cannot_be_coerced_to_matches(self):
        bundle = small_bundle()
        row, target = bundle["bank_transactions"][0], bundle["open_items"][0]
        for bad in (True, False, 1.9, "1", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    BankTransaction.from_dict({**row, "amount_minor": bad})
                with self.assertRaises(ValueError):
                    replace(BankTransaction.from_dict(row), amount_minor=bad)
                with self.assertRaises(ValueError):
                    MatchTarget.from_dict({**target, "amount_minor": bad})
                if bad is not None:
                    with self.assertRaises(ValueError):
                        MatchTarget.from_dict({**target, "remaining_amount_minor": bad})
        for updates in ({"counterparty_known": "false"}, {"counterparty_known": 1},
                        {"metadata": {"bank_details_changed": 0}},
                        {"metadata": {"alternate_references": "REF"}},
                        {"target_id": None}, {"target_id": " abc "}, {"reference": 111}):
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                MatchTarget.from_dict({**target, **updates})
        target.pop("counterparty_known")
        target["amount_minor"] = target["remaining_amount_minor"] = row["amount_minor"] = 1000
        match = MatchTarget.from_dict(target)
        self.assertFalse(match.counterparty_known)
        packet = BankReconciliationPipeline(output_dir=None).process([BankTransaction.from_dict(row)], [match])[0]
        self.assertNotEqual("draft_only", packet["policy_decision"]["mode"])

    def test_ambiguous_json_and_broken_unicode_are_refused(self):
        for raw in (b'{"x": {"amount": 1, "amount": 2}}', b'{"x": 1e9999}', b'{"x": NaN}',
                    br'{"x":"\ud800"}', b'[]', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                read_json_object(raw)

    def test_cli_reports_validation_without_starting_a_workspace(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.json"
            for bundle, code in ((small_bundle(), 0), ({}, 2)):
                path.write_text(json.dumps(bundle))
                with redirect_stdout(io.StringIO()) as output:
                    self.assertEqual(code, main(["validate-bundle", "--input", str(path)]))
                self.assertEqual(code == 0, json.loads(output.getvalue())["valid"])
            self.assertEqual([path], list(Path(temp).iterdir()))

    def test_http_preview_and_direct_errors_use_the_same_validation(self):
        with tempfile.TemporaryDirectory() as temp, _running_server(Path(temp)) as url:
            _, session, _ = _request(url, "/api/session")
            post = {"method": "POST", "token": session["csrf_token"]}
            bundle = small_bundle()
            preview = "/api/intake/preview"
            self.assertEqual(403, _request(url, preview, method="POST", payload={"bundle": bundle})[0])
            status, report, _ = _request(url, preview, payload={"bundle": bundle}, **post)
            self.assertEqual(200, status)
            self.assertTrue(report["valid"])
            del bundle["bank_transactions"][0]["transaction_id"]
            _, report, _ = _request(url, preview, payload={"bundle": bundle}, **post)
            self.assertFalse(report["valid"])
            self.assertEqual("bank_transactions[0]", report["issues"][0]["path"])
            for raw in (b'{"bundle":{}, "bundle":{}}', b'{"bundle":{}, "extra":1}'):
                self.assertEqual(400, _request(url, preview, raw_body=raw, **post)[0])
            self.assertEqual([], _request(url, "/api/runs")[1]["runs"])
            status, error, _ = _request(url, "/api/runs", **post,
                                        payload={"bundle": bundle, "request_key": "bad-id"})
            self.assertEqual(400, status)
            self.assertIn("bank_transactions[0]", error["error"])
            self.assertEqual(0, _request(url, "/api/runs")[1]["runs"][0]["case_count"])
