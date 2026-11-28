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
)
from msplatform.workflows.oa_candidate.run_candidate import (
    execute_request,
    validate_candidate_runtime,
)
from msplatform.workflows.oa_candidate.store_execution import execution_context_from_record
from msplatform.storage import ArtifactStore


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", type=Path, required=True)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--status", action="store_true")
    action.add_argument("--receipt", metavar="CAMPAIGN_RUN_ID")
    action.add_argument("--experiment-id")
    action.add_argument("--all", action="store_true")
    parser.add_argument("--campaign-run-id")
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--science-root", type=Path, required=True)
    parser.add_argument("--store-root", type=Path,
                        help="Independent ArtifactStore for new Candidate children; required for execution")
    parser.add_argument("--host-context", type=Path,
                        help="Managed ExecutionContext JSON; required for execution")
    parser.add_argument("--simion-exe", type=Path)
    args = parser.parse_args()

    if args.status:
        if args.campaign_run_id:
            parser.error("--status is read-only and does not accept --campaign-run-id")
        print(json.dumps(campaign_status(
            args.campaign, artifact_root=args.artifact_root,
        ), ensure_ascii=False, indent=2))
        return
    if args.receipt:
        if args.campaign_run_id:
            parser.error("--receipt is read-only and does not accept --campaign-run-id")
        print(json.dumps(read_campaign_receipt(
            args.receipt, artifact_root=args.artifact_root,
        ), ensure_ascii=False, indent=2))
        return
    if not args.campaign_run_id:
        parser.error("execution requires --campaign-run-id")
    if args.simion_exe is None or args.store_root is None or args.host_context is None:
        parser.error("execution requires --simion-exe, --store-root and --host-context")

    # Machine/runtime evidence is intentionally outside CI artifacts. Validate it
    # before execute_campaign is allowed to allocate campaign or child evidence.
    validate_candidate_runtime(args.artifact_root, science_root=args.science_root)
    run_root, summary = execute_campaign(
        args.campaign,
        args.campaign_run_id,
        experiment_id=args.experiment_id,
        run_all=args.all,
        artifact_root=args.artifact_root,
        science_root=args.science_root,
        candidate_executor=partial(execute_request, simion_executable=args.simion_exe,
            artifact_store=ArtifactStore(args.store_root),
            context=execution_context_from_record(args.host_context)),
    )
    print(
        f"OATOF_CAMPAIGN={summary['status'].upper()} "
        f"RUN_ROOT={run_root} ROWS={len(summary['rows'])}"
    )
    if summary["status"] != "success":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
