from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from accounting_agent.bank_reconciliation import BankReconciliationPipeline
from accounting_agent.agentic import agentic_platform_summary
from accounting_agent.db import LocalQueue
from accounting_agent.fake_client_dry_run import (
    DEFAULT_FAKE_CLIENT_OUTPUT,
    DEFAULT_FAKE_CLIENT_REPORT,
    FakeClientDryRunError,
    run_fake_client_dry_run,
)
from accounting_agent.intake import IntakeSourceType, LocalIntakeProcessor, SQLiteIntakeStore
from accounting_agent.erp import erp_registry_summary
from accounting_agent.jurisdictions import jurisdiction_registry_summary
from accounting_agent.local_demo import (
    DEFAULT_DEMO_OUTPUT,
    DEMO_EVALUATION_DATE,
    LocalDemoError,
    run_supplier_invoice_autopilot_demo,
)
from accounting_agent.operations_cockpit import (
    DEFAULT_OUTPUT_PATH as DEFAULT_OPERATIONS_COCKPIT_OUTPUT,
    DEFAULT_PUBLIC_PREVIEW_DIR,
    build_operations_cockpit,
    build_public_preview,
)
from accounting_agent.supplier_invoice import SupplierInvoicePipeline
from accounting_agent.v1 import build_v1_platform_summary, run_v1_synthetic_system_check


DEFAULT_FIXTURES = Path("fixtures/supplier_invoices")
DEFAULT_BANK_FIXTURES = Path("fixtures/bank_reconciliation")
DEFAULT_M365_FIXTURES = Path("fixtures/microsoft365_intake")
DEFAULT_DB = Path(".local/accounting_agent.sqlite")
DEFAULT_OUTPUT = Path(".local/approval_packets")
DEFAULT_BANK_OUTPUT = Path(".local/bank_reconciliation_packets")
DEFAULT_INTAKE_STORAGE = Path(".local/intake_documents")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Accounting Agent local operator CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    process = subparsers.add_parser(
        "process-fixtures",
        help="Process supplier invoice sample fixtures into approval packets.",
    )
    process.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    process.add_argument("--db", type=Path, default=DEFAULT_DB)
    process.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    process.add_argument(
        "--client-id",
        default="fixture_client",
        help="Exact synthetic tenant/client scope for this fixture run.",
    )
    process.add_argument(
        "--entity-id",
        default="fixture_entity",
        help="Exact synthetic legal-entity scope for this fixture run.",
    )
    process.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=DEMO_EVALUATION_DATE,
        help="Evaluation date for deterministic fixture risk review (YYYY-MM-DD).",
    )

    reconcile = subparsers.add_parser(
        "reconcile-bank-fixtures",
        help="Process sample bank transactions into reconciliation proposals.",
    )
    reconcile.add_argument("--fixtures", type=Path, default=DEFAULT_BANK_FIXTURES)
    reconcile.add_argument("--output", type=Path, default=DEFAULT_BANK_OUTPUT)

    intake = subparsers.add_parser(
        "scan-intake-folder",
        help="Scan a local/mock Microsoft 365 folder into normalized intake cases.",
    )
    intake.add_argument("--folder", type=Path, default=DEFAULT_M365_FIXTURES)
    intake.add_argument("--db", type=Path, default=DEFAULT_DB)
    intake.add_argument("--storage", type=Path, default=DEFAULT_INTAKE_STORAGE)
    intake.add_argument(
        "--source-type",
        choices=[source_type.value for source_type in IntakeSourceType],
        default=IntakeSourceType.ONEDRIVE_FOLDER_FILE.value,
    )

    demo = subparsers.add_parser(
        "demo-supplier-invoice-autopilot",
        help="Run the complete local Supplier Invoice Autopilot demo.",
    )
    demo.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    demo.add_argument("--output", type=Path, default=DEFAULT_DEMO_OUTPUT)
    demo.add_argument(
        "--as-of",
        type=date.fromisoformat,
        default=DEMO_EVALUATION_DATE,
        help="Evaluation date for deterministic fixture risk review (YYYY-MM-DD).",
    )

    fake_client = subparsers.add_parser(
        "fake-client-dry-run",
        help="Run a full synthetic Swedish fake-client month through the local MVP.",
    )
    fake_client.add_argument("--output", type=Path, default=DEFAULT_FAKE_CLIENT_OUTPUT)
    fake_client.add_argument("--report", type=Path, default=DEFAULT_FAKE_CLIENT_REPORT)

    cockpit = subparsers.add_parser(
        "build-operations-cockpit",
        help="Build a read-only static local operations cockpit from repo artifacts.",
    )
    cockpit.add_argument("--output", type=Path, default=DEFAULT_OPERATIONS_COCKPIT_OUTPUT)

    public_preview = subparsers.add_parser(
        "build-public-preview",
        help="Build a deployable cockpit from built-in synthetic examples only.",
    )
    public_preview.add_argument("--output", type=Path, default=DEFAULT_PUBLIC_PREVIEW_DIR)

    platform_status = subparsers.add_parser(
        "platform-status",
        help="Show jurisdiction, ERP capability, computer-use, role, and specialist boundaries.",
    )
    platform_status.add_argument(
        "--json",
        action="store_true",
        help="Emit the complete machine-readable platform declaration.",
    )

    v1_check = subparsers.add_parser(
        "v1-system-check",
        help="Exercise every v1 control-plane seam with deterministic synthetic data.",
    )
    v1_check.add_argument(
        "--json",
        action="store_true",
        help="Emit the complete machine-readable system-check result.",
    )

    serve = subparsers.add_parser(
        "serve", help="Run the persistent local synthetic accounting workspace.",
    )
    serve.add_argument("--data-dir", type=Path, default=Path(".local/system"))
    serve.add_argument("--port", type=int, default=8767)

    backup = subparsers.add_parser("backup-workspace", help="Create a verified synthetic workspace backup.")
    backup.add_argument("--data-dir", type=Path, default=Path(".local/system"))
    backup.add_argument("--output", type=Path, required=True)
    restore = subparsers.add_parser("restore-workspace", help="Restore a verified backup to a new data directory.")
    restore.add_argument("--backup", type=Path, required=True)
    restore.add_argument("--data-dir", type=Path, required=True)
    health = subparsers.add_parser("check-workspace", help="Check local workspace storage readiness.")
    health.add_argument("--data-dir", type=Path, default=Path(".local/system"))

    for command, description in (
        ("validate-bundle", "Check synthetic input without creating a run."),
        ("verify-evidence", "Verify a downloaded evidence package without opening a workspace."),
    ):
        check = subparsers.add_parser(command, help=description)
        check.add_argument("--input", type=Path, required=True, help="Local synthetic JSON file.")

    args = parser.parse_args(argv)
    if args.command in {"validate-bundle", "verify-evidence"}:
        from accounting_agent.local_evidence import verify_evidence
        from accounting_agent.local_intake import inspect_bundle
        from accounting_agent.local_json import read_json_object

        try:
            payload = read_json_object(args.input.read_bytes())
            result = inspect_bundle(payload) if args.command == "validate-bundle" else verify_evidence(payload)
        except (OSError, ValueError) as exc:
            parser.exit(2, f"{args.command} failed: {exc}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("valid", result.get("integrity_verified")) else 2
    if args.command in {"backup-workspace", "restore-workspace", "check-workspace"}:
        from accounting_agent.local_maintenance import create_backup, restore_backup
        from accounting_agent.local_system import LocalAccountingSystem
        import sqlite3
        import zipfile

        try:
            if args.command == "backup-workspace":
                result = create_backup(args.data_dir, args.output)
            elif args.command == "restore-workspace":
                result = restore_backup(args.backup, args.data_dir)
            else:
                if not (args.data_dir / "local_accounting_system.sqlite").is_file():
                    raise ValueError("An existing workspace database is required")
                result = LocalAccountingSystem(args.data_dir).health()
        except (OSError, ValueError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
            parser.exit(2, f"Workspace operation failed: {exc}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "serve":
        from accounting_agent.local_app import serve_local_system

        serve_local_system(args.data_dir, port=args.port)
        return 0
    if args.command == "process-fixtures":
        pipeline = SupplierInvoicePipeline(
            db_path=args.db,
            output_dir=args.output,
            client_id=args.client_id,
            entity_id=args.entity_id,
            evaluation_date=args.as_of,
        )
        packets = pipeline.process_fixture_dir(args.fixtures)
        queue = LocalQueue(args.db)
        print(f"Processed {len(packets)} supplier invoice fixtures")
        print(f"Approval packets: {args.output}")
        print(f"SQLite queue: {args.db}")
        print(f"Stored approval packets: {queue.count('approval_packets')}")
        print(f"Evaluation date: {args.as_of.isoformat()}")
        for packet in packets:
            print(
                f"- {packet['case']['fixture_name']}: "
                f"{packet['policy_decision']['mode']} / "
                f"{packet['risk']['level']} risk -> {packet['packet_path']}"
            )
        return 0

    if args.command == "reconcile-bank-fixtures":
        pipeline = BankReconciliationPipeline(output_dir=args.output)
        proposals = pipeline.process_fixture_dir(args.fixtures)
        packet_count = sum(1 for proposal in proposals if proposal.get("approval_packet_path"))
        print(f"Processed {len(proposals)} bank transaction fixtures")
        print(f"Approval packets: {args.output}")
        print(f"Approval packets generated: {packet_count}")
        for proposal in proposals:
            selected = proposal["selected_candidate"]
            target = selected["target_id"] if selected else "unmatched"
            packet_path = proposal.get("approval_packet_path", "")
            suffix = f" -> {packet_path}" if packet_path else ""
            print(
                f"- {proposal['transaction']['transaction_id']}: "
                f"{target} / {proposal['policy_decision']['mode']} / "
                f"{proposal['confidence']:.2f} confidence{suffix}"
            )
        return 0

    if args.command == "scan-intake-folder":
        store = SQLiteIntakeStore(args.db)
        processor = LocalIntakeProcessor(store=store, storage_root=args.storage)
        cases = processor.scan_folder(
            args.folder,
            source_type=IntakeSourceType(args.source_type),
        )
        tasks = store.list_extraction_tasks()
        print(f"Scanned {len(cases)} local intake files")
        print(f"SQLite queue: {args.db}")
        print(f"Stored documents: {args.storage}")
        print(f"Extraction tasks queued: {len(tasks)}")
        for case in cases:
            duplicate = (
                f" duplicate_of={case.duplicate_of_case_id} reasons={','.join(case.duplicate_reasons)}"
                if case.duplicate_reasons
                else ""
            )
            print(f"- {case.file_name}: {case.case_id} client={case.client_id}{duplicate}")
        return 0

    if args.command == "demo-supplier-invoice-autopilot":
        try:
            manifest = run_supplier_invoice_autopilot_demo(
                supplier_fixture_dir=args.fixtures,
                output_dir=args.output,
                evaluation_date=args.as_of,
            )
        except LocalDemoError as exc:
            print(f"Demo failed: {exc}", file=sys.stderr)
            return 1
        summary = manifest["summary"]
        print("Supplier Invoice Autopilot local demo complete")
        print(f"Output folder: {summary['output_dir']}")
        print(f"Normalized intake cases: {summary['normalized_intake_cases']}")
        print(f"Approval packets: {summary['approval_packets']}")
        print(f"Execution permits issued: {summary['execution_permits_issued']}")
        print(f"Evaluation date: {summary['evaluation_date']}")
        print("Live Fortnox calls: 0")
        print("Live Microsoft 365 calls: 0")
        print("Emails/payments/filings: 0")
        print(f"Summary: {args.output / 'summary.json'}")
        print(f"Manifest: {args.output / 'manifest.json'}")
        return 0

    if args.command == "fake-client-dry-run":
        try:
            manifest = run_fake_client_dry_run(
                output_dir=args.output,
                report_path=args.report,
            )
        except (FakeClientDryRunError, LocalDemoError) as exc:
            print(f"Fake-client dry run failed: {exc}", file=sys.stderr)
            return 1
        metrics = manifest["metrics"]
        print("Fake-client accounting MVP dry run complete")
        print(f"Output folder: {manifest['run']['output_dir']}")
        print(f"Report: {manifest['run']['report_path']}")
        print(
            "Sample data: "
            f"{metrics['sample_counts']['supplier_invoices_or_receipts']} supplier invoices/receipts, "
            f"{metrics['sample_counts']['customer_invoices']} customer invoices, "
            f"{metrics['sample_counts']['bank_transactions']} bank transactions"
        )
        print(f"Primary policy decisions: {metrics['primary_case_decision_counts']}")
        print(f"Observed policy decisions: {metrics['observed_policy_decision_counts']}")
        print(f"False positives: {len(metrics['false_positives'])}")
        print(f"Unsafe misses: {len(metrics['unsafe_misses'])}")
        print(f"Unclear outputs: {len(metrics['unclear_outputs'])}")
        print(f"Policy alignment warnings: {len(metrics['policy_alignment_warnings'])}")
        print("Live Fortnox calls: 0")
        print("Live Microsoft 365 calls: 0")
        print("Emails/payments/filings/final postings: 0")
        return 0

    if args.command == "build-operations-cockpit":
        try:
            result = build_operations_cockpit(output_path=args.output)
        except (OSError, ValueError) as exc:
            print(f"Operations cockpit build failed: {exc}", file=sys.stderr)
            return 1
        print("Operations cockpit built")
        print(f"Output: {result.output_path}")
        print(f"Links checked: {result.link_targets_checked}")
        print(f"Broken links: {len(result.broken_links)}")
        print("Live Fortnox calls: 0")
        print("Live Microsoft 365 calls: 0")
        print("Emails/payments/filings/final postings: 0")
        if result.broken_links:
            for path in result.broken_links:
                print(f"- broken link target: {path}")
            return 1
        return 0

    if args.command == "build-public-preview":
        try:
            result = build_public_preview(output_dir=args.output)
        except (OSError, ValueError) as exc:
            print(f"Public preview build failed: {exc}", file=sys.stderr)
            return 1
        print("Synthetic public preview built")
        print(f"Output: {result.output_path}")
        print(f"Manifest: {result.output_path.parent / 'preview-manifest.json'}")
        print(f"Links checked: {result.link_targets_checked}")
        print(f"Broken links: {len(result.broken_links)}")
        print(
            "Source artifact links: 0; builder network/hosted-model/ERP-write "
            "capabilities: unavailable"
        )
        if result.broken_links:
            for path in result.broken_links:
                print(f"- broken link target: {path}")
            return 1
        return 0

    if args.command == "platform-status":
        payload = {
            "v1": build_v1_platform_summary(),
            "jurisdictions": jurisdiction_registry_summary(),
            "erp": erp_registry_summary(),
            "agentic": agentic_platform_summary(),
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
            return 0
        print("Accounting Agent v1 platform boundary")
        print("Default jurisdiction: se-2026 (foundation only, no filing claim)")
        print("ERP profiles:")
        for profile in payload["erp"]["profiles"]:
            print(f"- {profile['display_name']}: {profile['connection_status']}")
        print("External post/approve/send/pay/file/delete/settings: forbidden")
        print("Computer use: supervised observation and evidence only")
        print(
            "Bounded specialists: "
            f"{len(payload['agentic']['specialists'])}; human decision gate required"
        )
        return 0

    if args.command == "v1-system-check":
        result = run_v1_synthetic_system_check()
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
        else:
            print("Accounting Agent v1 synthetic system check")
            for check, passed in result["checks"].items():
                print(f"- {check}: {'pass' if passed else 'fail'}")
            print(f"Autonomy terminal: {result['autonomy_terminal']}")
            print(f"Close terminal: {result['close_terminal']}")
            print("External calls / hosted model calls / ERP writes: 0 / 0 / 0")
        return 0 if result["passed"] else 1

    parser.error(f"Unsupported command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
