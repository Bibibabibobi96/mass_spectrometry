"""Publish pulse-relative working-point comparisons from two held archived runs."""

from contextlib import ExitStack
from pathlib import Path
import shutil
from msplatform.inputs.oa_working_point import OaWorkingPointComparisonRequest
from msplatform.results.oa_recorded_working_point import read_working_point_members, PROJECT, MODE
from msplatform.analysis.oa_working_point import compare_working_points
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.execution.owner import store_growth_accountant
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record


def compare_recorded_working_points(request: OaWorkingPointComparisonRequest, *, artifact_store, budget_bytes):
    if type(request) is not OaWorkingPointComparisonRequest:
        raise TypeError("expected OaWorkingPointComparisonRequest")
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError("budget_bytes must be positive")
    modules = (
        "msplatform.applications.oa_recorded_working_point",
        "msplatform.inputs.oa_working_point",
        "msplatform.results.oa_recorded_working_point",
        "msplatform.analysis.oa_working_point",
        "msplatform.analysis.peak_metrics",
    )
    code = {
        name: file_record(path, "required_evidence") for name, path in resolve_python_module_sources(modules).items()
    }
    with ExitStack() as held:
        held.enter_context(guarded_input_records(code.values()))
        sources = [
            held.enter_context(guard_historical_run(reference, expected_project=PROJECT, expected_mode=MODE))
            for reference in (request.inherited_manifest, request.adjusted_manifest)
        ]
        arms = [
            read_working_point_members(
                source, mother_count=request.mother_count, connector_gap_mm=request.connector_gap_mm
            )
            for source in sources
        ]
        if arms[0]["shared"] != arms[1]["shared"]:
            raise ValueError(
                "recorded arms do not share the frozen mother, initial state, pulse, numerics and connection"
            )
        comparison = compare_working_points(*arms, request.mother_count, request.seed, request.resamples)
        references = (request.inherited_manifest, request.adjusted_manifest)
        records = {**{"implementation/" + name + ".py": value for name, value in code.items()}}
        for i, arm in enumerate(arms):
            records[f"source_{i}/run_manifest.json"] = references[i]
            for name, record in arm["records"].items():
                records[f"source_{i}/" + name + Path(record["path"]).suffix] = record
        run_id, work = artifact_store.begin_run(scope="orthogonal-accelerator-single-reflection-tof", operation="recorded-working-point")
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    frozen = {}
                    for name, record in records.items():
                        target = work / "inputs" / name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(record["path"], target)
                        verify_record("frozen working-point input", dict(record, path=str(target)))
                        frozen[name] = file_record(target, recorded_path=Path("inputs") / name)
                        account(work)
                    report = dict(
                        schema_version=3,
                        role="oa_recorded_working_point_comparison",
                        status="analysis_complete",
                        connector_gap_mm=request.connector_gap_mm,
                        scope="Recorded collisionless independent-particle 100 Th RF-to-OA-TOF observations; no new native solve or source-generation qualification.",
                        resolution_time_basis="detector_time_minus_pulse_effective_time",
                        comparison=comparison,
                        source_references=dict(inherited=dict(references[0]), adjusted=dict(references[1])),
                        frozen_inputs=frozen,
                        capability_tickets={
                            label: arm["capability_ticket"]
                            for label, arm in zip(("inherited", "adjusted"), arms, strict=True)
                        },
                        ancestor_references={
                            label: arm["ancestor_references"]
                            for label, arm in zip(("inherited", "adjusted"), arms, strict=True)
                        },
                        bootstrap=dict(seed=request.seed, resamples=request.resamples),
                        research_authorization=False,
                    )
                    result = work / "results"
                    result.mkdir()
                    write_json_atomic(result / "working_point_metrics.json", report, allow_nan=False)
                    write_json_atomic(
                        work / "summary.json",
                        dict(
                            schema_version=1,
                            role="oa_recorded_working_point_publication",
                            status="success",
                            report=file_record(
                                result / "working_point_metrics.json",
                                recorded_path=Path("results/working_point_metrics.json"),
                            ),
                        ),
                        allow_nan=False,
                    )
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id)
                return dict(
                    store_run_id=run_id,
                    store_run_path=str(published),
                    report_path=str(published / "results/working_point_metrics.json"),
                    status="analysis_complete",
                    research_authorization=False,
                )
            except BaseException as error:
                if artifact_store.run_status(run_id)["execution_status"] == "running":
                    artifact_store.finish_run(
                        run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed", reason=str(error)
                    )
                error.add_note("Store run_id: " + run_id)
                raise
