"""Inspect or run the project-authoritative oa-TOF experiment campaign."""

from __future__ import annotations

import argparse
from functools import partial
import json
from pathlib import Path

from msplatform.workflows.oa_tof_design.experiment_campaign import (
    campaign_status,
    execute_campaign,
    read_campaign_receipt,
    read_selection_receipt,
)
from msplatform.workflows.oa_tof_design.experiment_campaign import execute_request
from msplatform.workflows.oa_tof_design.design_inputs import validate_candidate_runtime
from msplatform.execution.context import execution_context_from_record
from msplatform.storage import ArtifactStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true")
    action.add_argument("--receipt", metavar="HISTORICAL_CAMPAIGN_RUN_ID")
    action.add_argument("--selection-receipt", type=Path, help="Cold-read one explicit current receipt file")
    action.add_argument("--experiment-id")
    action.add_argument("--all", action="store_true")
    parser.add_argument("--selection-id", help="Unique ordinary receipt label; not a new Run")
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--science-root", type=Path)
    parser.add_argument("--store-root", type=Path,
                        help="ArtifactStore for independent calculation products; required for submission")
    parser.add_argument("--host-context", type=Path,
                        help="Managed ExecutionContext JSON; required for execution")
    parser.add_argument("--simion-exe", type=Path)
    args = parser.parse_args()

    if args.selection_receipt:
        if args.selection_id:
            parser.error("--selection-receipt rejects new selection labels")
        print(json.dumps(read_selection_receipt(args.selection_receipt),ensure_ascii=False,indent=2))
        return
    if args.artifact_root is None:
        parser.error("this action requires --artifact-root")
    if args.status:
        if args.campaign is None:
            parser.error("--status requires --campaign")
        if args.selection_id:
            parser.error("--status is read-only and does not accept --selection-id")
        print(json.dumps(campaign_status(
            args.campaign, artifact_root=args.artifact_root,
        ), ensure_ascii=False, indent=2))
        return
    if args.receipt:
        if args.selection_id:
            parser.error("--receipt is read-only and does not accept --selection-id")
        print(json.dumps(read_campaign_receipt(
            args.receipt, artifact_root=args.artifact_root,
        ), ensure_ascii=False, indent=2))
        return
    if args.campaign is None or args.science_root is None:
        parser.error("submission requires --campaign and --science-root")
    if not args.selection_id:
        parser.error("execution requires --selection-id")
    if args.simion_exe is None or args.store_root is None or args.host_context is None:
        parser.error("execution requires --simion-exe, --store-root and --host-context")

    # Machine/runtime evidence is intentionally outside CI artifacts. Validate it
    # before submitting any independent calculation.
    validate_candidate_runtime(args.artifact_root, science_root=args.science_root)
    receipt_path, summary = execute_campaign(
        args.campaign,
        args.selection_id,
        experiment_id=args.experiment_id,
        run_all=args.all,
        artifact_root=args.artifact_root,
        science_root=args.science_root,
        candidate_executor=partial(execute_request, simion_executable=args.simion_exe,
            artifact_store=ArtifactStore(args.store_root),
            context=execution_context_from_record(args.host_context)),
    )
    print(
        f"OATOF_SELECTION={summary['status'].upper()} "
        f"RECEIPT={receipt_path} ROWS={len(summary['rows'])}"
    )
    if summary["status"] != "success":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
