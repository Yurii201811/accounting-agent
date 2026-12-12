"""Check saved synthetic evidence using the same rules on disk and in SQLite."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from accounting_agent.local_intake import SCHEMA_VERSION, SYNTHETIC_CLIENT_ID, SYNTHETIC_ENTITY_ID
from accounting_agent.local_json import hash_payload

REVIEW_OUTCOMES = frozenset({"reviewed", "needs_changes", "rejected"})
_PACKAGE_KEYS = {
    "schema_version", "synthetic", "bundle", "run", "cases", "reviews", "audit",
    "integrity_verified", "integrity_errors", "content_hash",
}


def verify_evidence(package: dict[str, Any]) -> dict[str, Any]:
    """Check a downloaded package without relying on its saved success flag."""
    if (set(package) != _PACKAGE_KEYS or package["synthetic"] is not True
            or type(package["schema_version"]) is not int or package["schema_version"] != SCHEMA_VERSION):
        raise ValueError("Expected a version 1 synthetic evidence package")
    computed = hash_payload({key: value for key, value in package.items() if key != "content_hash"})
    if computed != package["content_hash"]:
        raise ValueError("Evidence package content hash mismatch")
    if package["integrity_verified"] is not True or package["integrity_errors"] != []:
        raise ValueError("The package records failed evidence checks")
    errors = integrity_errors(package)
    if errors:
        raise ValueError("Evidence check failed: " + errors[0])
    return {
        "integrity_verified": True,
        "run_id": package["run"]["run_id"],
        "status": package["run"]["status"],
        "cases": len(package["cases"]),
        "reviews": len(package["reviews"]),
        "audit_events": len(package["audit"]),
        "content_hash": computed,
    }


def integrity_errors(package: dict[str, Any]) -> list[str]:
    """Check hashes and projections from one snapshot, independent of the source."""
    try:
        if not all(isinstance(package[key], list) for key in ("cases", "reviews", "audit")):
            return ["invalid_evidence_collections"]
        if not isinstance(package["bundle"], dict):
            return ["invalid_bundle"]
        return _check_records(
            package["run"], package["bundle"], package["cases"], package["reviews"], package["audit"]
        )
    except (AttributeError, KeyError, TypeError, ValueError, IndexError):
        return ["malformed_evidence_record"]


def _check_records(
    run: dict[str, Any],
    bundle: dict[str, Any],
    cases: list[dict[str, Any]],
    reviews: list[dict[str, Any]],
    audit: list[dict[str, Any]],
) -> list[str]:
    errors: list[str] = []
    run_id, status = run["run_id"], run["status"]
    if not isinstance(run_id, str) or not run_id:
        errors.append("invalid_run_id")
    if hash_payload(bundle) != run["bundle_hash"]:
        errors.append("bundle_hash_mismatch")
    if status == "completed":
        if (bundle.get("synthetic") is not True or run["name"] != bundle["name"].strip()
                or run["client_id"] != bundle["client_id"].strip() or run["client_id"] != SYNTHETIC_CLIENT_ID
                or run["entity_id"] != bundle["entity_id"].strip() or run["entity_id"] != SYNTHETIC_ENTITY_ID
                or run["error"] is not None):
            errors.append("run_bundle_mismatch")
        expected_counts = Counter(supplier_invoice=len(bundle["supplier_invoices"]),
                                  bank_reconciliation=len(bundle["bank_transactions"]))
        if Counter(case["kind"] for case in cases) != expected_counts or not cases:
            errors.append("completed_case_count_mismatch")

    by_case = {case["case_id"]: case for case in cases}
    if len(by_case) != len(cases):
        errors.append("duplicate_case_identity")
    histories: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for review in reviews:
        case_id = review["case_id"]
        histories[case_id].append(review)
        case = by_case.get(case_id)
        if (case is None or review["run_id"] != run_id
                or review["evidence_hash"] != case["evidence_hash"]
                or review["policy_mode"] != case["policy_mode"]):
            errors.append(f"review_evidence_binding_mismatch:{case_id}:{review['revision']}")
        if (type(review["revision"]) is not int or review["outcome"] not in REVIEW_OUTCOMES
                or review["actor"] != "local_operator" or not isinstance(review["note"], str)
                or not review["note"].strip() or len(review["note"]) > 2000):
            errors.append(f"invalid_review:{case_id}")
        material = {key: value for key, value in review.items() if key != "decision_hash"}
        if hash_payload(material) != review["decision_hash"]:
            errors.append(f"review_decision_hash_mismatch:{case_id}:{review['revision']}")

    for case in cases:
        case_id = case["case_id"]
        packet = case["packet"]
        expected = hash_payload({"kind": case["kind"], "case_id": case_id, "packet": packet})
        if expected != case["evidence_hash"]:
            errors.append(f"case_evidence_hash_mismatch:{case_id}")
        if packet.get("policy_decision", {}).get("mode") != case["policy_mode"]:
            errors.append(f"case_policy_mismatch:{case_id}")
        if packet.get("case", {}).get("case_id") != case_id:
            errors.append(f"case_identity_mismatch:{case_id}")
        history = sorted(histories[case_id], key=lambda r: r["revision"])
        if [r["revision"] for r in history] != list(range(1, len(history) + 1)):
            errors.append(f"review_revision_gap:{case_id}")
        expected_status = history[-1]["outcome"] if history else (
            "not_required" if case["policy_mode"] == "draft_only" else "unreviewed")
        if (type(case["review_revision"]) is not int or case["review_revision"] != len(history)
                or case["review_status"] != expected_status):
            errors.append(f"case_review_state_mismatch:{case_id}")
        if case["policy_mode"] == "forbidden" and any(r["outcome"] == "reviewed" for r in history):
            errors.append(f"forbidden_case_reviewed:{case_id}")
        latest = history[-1]["decided_at"] if history else case["created_at"]
        if case["created_at"] != run["updated_at"] or case["updated_at"] != latest:
            errors.append(f"case_timestamp_mismatch:{case_id}")

    # Sequence is authoritative even when several revisions share the same second.
    if len({event["event_id"] for event in audit}) != len(audit):
        errors.append("duplicate_audit_identity")
    for position, event in enumerate(audit, 1):
        if type(event["sequence"]) is not int or event["sequence"] != position:
            errors.append("audit_sequence_gap")
        material = {key: value for key, value in event.items() if key != "event_hash"}
        if hash_payload({**material, "run_id": run_id}) != event["event_hash"]:
            errors.append(f"audit_event_hash_mismatch:{event['event_id']}")
    if (not audit or audit[0]["event_type"] != "run_created" or audit[0]["case_id"] is not None
            or audit[0]["created_at"] != run["created_at"]
            or audit[0]["payload"].get("bundle_hash") != run["bundle_hash"]):
        errors.append("run_creation_audit_mismatch")
    if status == "processing":
        if len(audit) != 1 or cases or reviews:
            errors.append("processing_run_state_mismatch")
    elif (status not in {"completed", "failed", "interrupted"} or len(audit) < 2
          or audit[1]["event_type"] != f"run_{status}" or audit[1]["case_id"] is not None
          or audit[1]["created_at"] != run["updated_at"]):
        errors.append("run_terminal_audit_mismatch")
    elif status == "completed":
        if audit[1]["payload"].get("case_count") != len(cases):
            errors.append("completed_case_count_mismatch")
    elif cases or reviews:
        errors.append("failed_run_has_cases")
    elif audit[1]["payload"].get("error") != run["error"]:
        errors.append("run_error_mismatch")

    # Index by decision, avoiding a scan of the whole audit log for each review.
    decisions = {r["decision_hash"]: r for r in reviews}
    revisions: Counter[str] = Counter()
    for event in audit[2:]:
        payload = event["payload"]
        review = decisions.pop(payload.get("decision_hash"), None)
        if event["event_type"] != "review_recorded" or not review:
            errors.append(f"orphan_review_audit:{event['event_id']}")
            continue
        case_id = review["case_id"]
        revisions[case_id] += 1
        if (event["case_id"] != case_id or event["created_at"] != review["decided_at"]
                or review["revision"] != revisions[case_id]
                or payload.get("policy_mode_unchanged") != review["policy_mode"]
                or any(payload.get(key) != review[key] for key in ("revision", "outcome", "actor", "evidence_hash"))):
            errors.append(f"review_audit_mismatch:{case_id}:{review['revision']}")
    for review in decisions.values():
        errors.append(f"review_audit_mismatch:{review['case_id']}:{review['revision']}")
    return list(dict.fromkeys(errors))
