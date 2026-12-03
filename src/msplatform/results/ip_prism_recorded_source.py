"""Read exact historical sealed IP–prism observation sources, including proven native completion."""
from __future__ import annotations
from pathlib import Path
from msplatform.io.strict_json import load_json_object as read_json
from msplatform.io.manifest_records import file_record
from msplatform.results.mr_reference import verified_reference

def read_completed_local_observations(source_run: Path):
    """Load one local producer's qualified observations, preserving failed status.

    Both recorded analysis and private GUI delivery consume this same narrow
    qualification. The returned reference reader verifies additional exact
    manifest records without changing the shared success-only verifier.
    """
    from msplatform.results import ip_prism_focus_sources as focus_sources
    source_run=source_run.resolve()
    consumed={}
    manifest=read_json(source_run/"run_manifest.json")
    failed_native=manifest.get("status")=="failed"

    def reference(relative: str) -> Path:
        if not failed_native:
            return verified_reference(source_run, relative)
        from msplatform.io.manifest_records import record_path
        from msplatform.execution.retention import verify_record
        desired=(source_run/relative).resolve()
        desired.relative_to(source_run)
        records=[*manifest.get("inputs",{}).values(), *manifest.get("outputs",[])]
        matches=[r for r in records if record_path(r,base_dir=source_run)==desired]
        if not matches:
            raise ValueError("Failed native producer does not bind "+relative)
        for record in matches:
            verify_record("completed native stage observation",record,base_dir=source_run)
        return desired

    stage_receipt=None
    if failed_native:
        from msplatform.io.manifest_records import record_path
        from msplatform.execution.retention import verify_record
        project="multi_reflection_tof"
        if manifest.get("project")!=project or record_path(manifest["run_config"],base_dir=source_run)!=(source_run/"run_config.json"):
            raise ValueError("Failed native producer project/config binding mismatch")
        verify_record("failed native producer config",manifest["run_config"],base_dir=source_run)
        producer_config=read_json(source_run/"run_config.json")
        if (producer_config.get("project")!=project or producer_config.get("run_id")!=source_run.name
                or manifest.get("run_id")!=source_run.name):
            raise ValueError("Failed native producer run identity mismatch")
        summary_path=reference("summary.json")
        summary=read_json(summary_path)
        if (summary.get("status")!="failed" or summary.get("stage")!="automatic_local_diagnostics"
                or summary.get("role")!="ip_prism_distance_study_summary"):
            raise ValueError("Failed native producer did not complete the native stage")
        consumed[str(summary_path)]=file_record(summary_path)
    source=reference("inputs/resolved_study.json")
    resolved=read_json(source)
    if resolved["role"] not in {"resolved_ip_prism_distance_study", "resolved_ip_prism_contour_focus_study"}:
        raise ValueError("unsupported recorded local study role")
    contour=resolved["role"]=="resolved_ip_prism_contour_focus_study"
    rebound=False
    for case in resolved["cases"]:
        for key in ("directory", "source_csv", "source_census_csv"):
            if key in case and not Path(case[key]).is_absolute():
                case[key]=str((source_run/case[key]).resolve())
                rebound=True
    if failed_native:
        if not contour:
            raise ValueError("Failed native stage consumption requires a contour study")
        usage_path=reference("results/simion_batch_resource_usage.json")
        usage=read_json(usage_path)
        count=usage.get("execution_wave",{}).get("process_count",0)
        if (usage.get("role")!="multipole_resource_usage" or usage.get("status")!="completed"
                or "failure_class" not in usage or usage["failure_class"] is not None
                or not isinstance(count,int) or count<1):
            raise ValueError("Failed producer lacks completed native resource evidence")
        consumed[str(usage_path)]=file_record(usage_path)
        from msplatform.io.manifest_records import record_path
        logs=sorted({record_path(r,base_dir=source_run) for r in manifest.get("outputs",[])
                     if record_path(r,base_dir=source_run).parent==source_run/"logs"
                     and record_path(r,base_dir=source_run).name.startswith("fly_batch_")
                     and record_path(r,base_dir=source_run).suffix==".log"
                     and not record_path(r,base_dir=source_run).name.endswith(".stderr.log")})
        if len(logs)!=count:
            raise ValueError("Completed native process/log coverage mismatch")
        markers=[]
        for path in logs:
            reference(path.relative_to(source_run).as_posix())
            consumed[str(path)]=file_record(path)
            markers.extend(line.split()[1] for line in path.read_text(encoding="utf-8-sig").splitlines()
                           if line.startswith("IP_PRISM_CASE=PASS ") and line.endswith(" stage=fly"))
        expected=[case["case_id"] for case in resolved["cases"]]
        if len(set(expected))!=len(expected) or sorted(markers)!=sorted(expected):
            raise ValueError("Completed native case coverage mismatch")
        stage_receipt=dict(producer_status="failed",failed_stage="automatic_local_diagnostics",
                           native_completion_basis="bound completed resource receipt and unique fly PASS markers; no invented exit-code records",
                           declared_case_ids=expected,process_count=count,cohort_closure=[])
    if failed_native:
        for case in resolved["cases"]:
            for path in (Path(case["directory"])/"events.csv", Path(case["source_csv"]), Path(case["source_census_csv"])):
                reference(path.relative_to(source_run).as_posix())
                consumed[str(path)]=file_record(path)
            cohort=focus_sources._load_case_events(source_run,case,resolved["contract"]["observation_planes"])
            stage_receipt["cohort_closure"].append(dict(case_id=case["case_id"],
                source_count=len(cohort["births"]),terminal_count=len(cohort["terminals"]),
                mother_count=len(cohort["census"])))
    return resolved, consumed, stage_receipt, rebound, reference
