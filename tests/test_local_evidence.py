from __future__ import annotations

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from urllib.request import urlopen

from accounting_agent.cli import main
from accounting_agent.local_evidence import verify_evidence
from accounting_agent.local_json import hash_payload, read_json_object
from accounting_agent.local_system import LocalAccountingSystem, LocalSystemConflict
from tests.test_local_app_http import _request, _running_server
from tests.test_local_intake import small_bundle


def repack(package):
    package["content_hash"] = hash_payload({k: v for k, v in package.items() if k != "content_hash"})
    return package


class LocalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.system = LocalAccountingSystem(self.temp.name)
        run = self.system.create_run(small_bundle(), "evidence")
        self.run_id = run["run_id"]
        self.case_id = run["cases"][0]["case_id"]
        for index, outcome in enumerate(("needs_changes", "reviewed")):
            self.system.record_review(self.run_id, self.case_id, outcome=outcome,
                                      note=f"Local review {index + 1}", expected_revision=index)
        self.package = self.system.export_run(self.run_id)

    def test_downloaded_evidence_verifies_after_server_stops(self):
        with _running_server(Path(self.temp.name)) as url:
            with urlopen(f"{url}/api/runs/{self.run_id}/export", timeout=5) as response:
                downloaded = response.read()
        package = read_json_object(downloaded)
        self.assertEqual(self.package, package)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "evidence.json"
            path.write_bytes(downloaded)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(0, main(["verify-evidence", "--input", str(path)]))
            report = json.loads(output.getvalue())
            self.assertTrue(report["integrity_verified"])
            self.assertEqual(self.package["content_hash"], report["content_hash"])
            self.assertEqual((2, 2, 4), (report["cases"], report["reviews"], report["audit_events"]))
            self.assertNotIn("Local review", output.getvalue())

    def test_outer_hash_and_success_flags_are_checked_independently(self):
        self.package["reviews"][0]["note"] = "Edited"
        with self.assertRaisesRegex(ValueError, "content hash mismatch"):
            verify_evidence(self.package)
        with self.assertRaisesRegex(ValueError, "review_decision_hash_mismatch"):
            verify_evidence(repack(self.package))
        self.package["integrity_verified"] = False
        with self.assertRaisesRegex(ValueError, "records failed"):
            verify_evidence(repack(self.package))

    def test_rehashed_but_inconsistent_projections_are_rejected(self):
        for mutate in (
            lambda p: p["run"].update(name="Wrong name"),
            lambda p: p["run"].update(client_id="other"),
            lambda p: p["cases"][0].update(review_revision=True),
            lambda p: p["cases"][0].update(updated_at="2000-01-01"),
            lambda p: p["cases"].append(p["cases"][0]),
            lambda p: p["reviews"].clear(),
            lambda p: p["audit"].pop(),
            lambda p: p["audit"][0].update(payload=[]),
            lambda p: p["cases"][0].pop("evidence_hash"),
            lambda p: p.update(schema_version=True),
            lambda p: p.update(audit={}),
            lambda p: p.update(synthetic=False),
        ):
            changed = copy.deepcopy(self.package)
            mutate(changed)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                verify_evidence(repack(changed))

    def test_review_order_and_policy_must_match_even_if_event_hashes_are_recomputed(self):
        for change in ("policy", "order", "timestamp"):
            package = copy.deepcopy(self.package)
            audit = package["audit"]
            if change == "order":
                audit[2], audit[3] = audit[3], audit[2]
            elif change == "policy":
                audit[2]["payload"]["policy_mode_unchanged"] = "forbidden"
            else:
                audit[2]["created_at"] = "2000-01-01"
            for i, event in enumerate(audit, 1):
                event["sequence"] = i
                event.pop("event_hash")
                event["event_hash"] = hash_payload({**event, "run_id": self.run_id})
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "review_audit_mismatch"):
                verify_evidence(repack(package))

    def test_changed_run_identity_blocks_new_reviews_and_export(self):
        with self.system._session(immediate=True) as connection:
            connection.execute("UPDATE runs SET request_key = 'changed', name = 'wrong'")
        saved = self.system.get_run(self.run_id)
        self.assertFalse(saved["integrity_verified"])
        self.assertIn("request_key_mismatch", saved["integrity_errors"])
        self.assertIn("run_bundle_mismatch", saved["integrity_errors"])
        with self.assertRaises(LocalSystemConflict):
            self.system.record_review(self.run_id, self.case_id, outcome="rejected",
                                      note="Should not be recorded", expected_revision=2)

    def test_history_counts_and_explicit_conflict_response(self):
        with _running_server(Path(self.temp.name)) as url:
            _, session, _ = _request(url, "/api/session")
            _, listing, _ = _request(url, "/api/runs")
            saved = listing["runs"][0]
            self.assertEqual((2, 0, 0), (saved["case_count"], saved["pending_count"], saved["changes_count"]))
            path = f"/api/runs/{self.run_id}/cases/{self.case_id}/review"
            status, error, _ = _request(url, path, method="POST", token=session["csrf_token"],
                                        payload={"expected_revision": 0, "outcome": "reviewed", "note": "Stale"})
            self.assertEqual(409, status)
            self.assertEqual("stale_review", error["code"])
            self.assertEqual(self.package, self.system.export_run(self.run_id))
