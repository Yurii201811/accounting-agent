from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from urllib.request import urlopen

from accounting_agent.local_app import _present_case, _present_run
from accounting_agent.local_evidence import verify_evidence
from accounting_agent.local_system import LocalAccountingSystem, sample_bundle
from tests.test_local_app_http import _request, _running_server
from tests.test_local_intake import small_bundle


class ReviewWorkspaceTests(unittest.TestCase):
    def test_journal_and_findings_are_presented_without_editing_the_packet(self):
        with tempfile.TemporaryDirectory() as temp:
            system = LocalAccountingSystem(temp)
            run = system.create_run(sample_bundle(), "presentation")
            original = copy.deepcopy(run)
            presented = _present_run(run)
            self.assertEqual(original, run)
            self.assertFalse(any("source_json" in case for case in presented["cases"]))
            blocked = next(case for case in presented["cases"] if case["policy_mode"] == "forbidden")
            view = blocked["presentation"]
            self.assertTrue(any("locked" in message for message in view["findings"]))
            self.assertEqual(["6110", "2641", "2440"], [line["account"] for line in view["journal"]])
            self.assertEqual("1,000.00 SEK", view["journal"][-1]["credit"])
            detail = _present_case(system.get_case(run["run_id"], blocked["case_id"]))
            self.assertEqual(blocked["packet"], json.loads(detail["source_json"]))
            exported = system.export_run(run["run_id"])
            self.assertTrue(verify_evidence(exported)["integrity_verified"])
            self.assertFalse(any("presentation" in case for case in exported["cases"]))

    def test_assets_load_and_http_preserves_large_minor_units(self):
        with tempfile.TemporaryDirectory() as temp, _running_server(Path(temp)) as url:
            with urlopen(url, timeout=5) as response:
                page = response.read().decode()
            self.assertLess(page.index("/assets/review_queue.js"), page.index("/assets/system.js"))
            for asset in ("review_queue.js", "system.js", "system.css", "tokens.css", "favicon.svg"):
                with self.subTest(asset=asset), urlopen(f"{url}/assets/{asset}", timeout=5) as response:
                    self.assertEqual(200, response.status)
                    self.assertTrue(response.read())
            _, session, _ = _request(url, "/api/session")
            bundle = small_bundle()
            bundle["bank_transactions"][0]["amount_minor"] = 9_007_199_254_740_993
            status, run, _ = _request(url, "/api/runs", method="POST", token=session["csrf_token"],
                                      payload={"bundle": bundle, "request_key": "large-amount"})
            self.assertEqual(201, status)
            case = next(c for c in run["cases"] if c["kind"] == "bank_reconciliation")
            self.assertEqual("90,071,992,547,409.93 SEK", case["presentation"]["amount"])
            path = f"/api/runs/{run['run_id']}"
            _, detail, _ = _request(url, f"{path}/cases/{case['case_id']}")
            self.assertIn("9007199254740993", detail["source_json"])
            _, package, _ = _request(url, path + "/export")
            self.assertTrue(verify_evidence(package)["integrity_verified"])
            self.assertEqual(bundle, package["bundle"])
