"""Independent pair/triplet residual observations published by the one Store owner."""

from contextlib import ExitStack
from pathlib import Path
import shutil
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts
from msplatform.inputs.oa_connector_residual import OaConnectorResidualPairRequest, OaConnectorResidualTripletRequest
from msplatform.analysis.oa_connector_residual import (
    compare_connector_residuals,
    compare_connector_residual_triplet,
    DEFAULT_ROLE_UPPER_BOUNDS,
)
from msplatform.results.oa_recorded_connector_source import read_recorded_connector_source
from msplatform.results.oa_recorded_working_point import PROJECT, MODE
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.execution.owner import store_growth_accountant
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record


def _publish(store, budget, report, records):
    run_id, work = store.begin_run()
    with store.run_writer(run_id):
        try:
            with store.reserve(budget) as reservation:
                store.mark_running(run_id)
                account = store_growth_accountant(store, reservation, budget, work)
                frozen = {}
                for name, record in records.items():
                    path = work / "inputs" / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(record["path"], path)
                    verify_record("frozen connector residual input", dict(record, path=str(path)))
                    frozen[name] = file_record(path, recorded_path=Path("inputs") / name)
                    account(work)
                report = dict(report, status="analysis_complete", frozen_inputs=frozen, research_authorization=False)
                result = work / "results"
                result.mkdir()
                write_json_atomic(result / "connector_residual_metrics.json", report, allow_nan=False)
                write_json_atomic(
                    work / "summary.json",
                    dict(
                        schema_version=1,
                        role="oa_connector_residual_publication",
                        status="success",
                        report=file_record(
                            result / "connector_residual_metrics.json",
                            recorded_path=Path("results/connector_residual_metrics.json"),
                        ),
                    ),
                    allow_nan=False,
                )
                account(work)
                _, published = store.publish_run(work, run_id=run_id)
            return dict(
                store_run_id=run_id,
                store_run_path=str(published),
                report_path=str(published / "results/connector_residual_metrics.json"),
                scientific_checks_passed=report.get("scientific_checks_passed"),
                research_authorization=False,
            )
        except BaseException as error:
            if store.run_status(run_id)["execution_status"] == "running":
                store.finish_run(
                    run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed", reason=str(error)
                )
            error.add_note("Store run_id: " + run_id)
            raise


def _compare(request, *, artifact_store, budget_bytes):
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError("budget_bytes must be positive")
    triplet = type(request) is OaConnectorResidualTripletRequest
    declarations = request.arms if triplet else (request.first, request.second)
    references = tuple(dict(arm.manifest) for arm in declarations)
    modules = (
        "msplatform.inputs.oa_connector_residual",
        "msplatform.applications.oa_connector_residual",
        "msplatform.analysis.oa_connector_residual",
        "msplatform.results.oa_recorded_connector_source",
        "msplatform.results.oa_pre_pulse_source",
        "msplatform.results.oa_recorded_aperture",
        "msplatform.results.oa_recorded_working_point",
        "msplatform.components.single_reflection_oa_tof.source_cohorts",
    )
    code = {
        name: file_record(path, "required_evidence") for name, path in resolve_python_module_sources(modules).items()
    }
    with ExitStack() as held:
        held.enter_context(guarded_input_records(code.values()))
        loaded = []
        failures = []
        records = {"implementation/" + name + ".py": record for name, record in code.items()}
        sources = []
        for index, arm in enumerate(declarations):
            try:
                if triplet and arm.checkpoint_kind != request.required_checkpoint_kind:
                    raise ValueError("triplet arms must use the required uniform checkpoint kind")
                source = held.enter_context(
                    guard_historical_run(references[index], expected_project=PROJECT, expected_mode=MODE)
                )
                facts = read_recorded_connector_source(source, arm)
                loaded.append((arm.gap_mm, facts["source"], facts["proof"]))
                sources.append((arm, facts))
                records[f"source_{index}/run_manifest.json"] = references[index]
                for name, record in facts["records"].items():
                    records[f"source_{index}/" + name + Path(record["path"]).suffix] = record
            except ValueError as error:
                if not triplet:
                    raise
                failures.append(f"arm{index + 1}: {error}")
        bounds = request.role_upper_bounds or DEFAULT_ROLE_UPPER_BOUNDS
        roles_by_arm = [{item.particle_id: item.role for item in assign_detector_blind_cohorts(
            source.particle_ids, salt=request.cohort_salt, role_upper_bounds=bounds
        )} for _, source, _ in loaded]
        if triplet:
            report = compare_connector_residual_triplet(
                loaded,
                required_checkpoint_kind=request.required_checkpoint_kind,
                cohort_salt=request.cohort_salt,
                roles_by_gap={item[0]: roles for item, roles in zip(loaded, roles_by_arm, strict=True)},
                bootstrap_replicates=request.bootstrap_replicates,
                bootstrap_seed=request.bootstrap_seed,
                role_upper_bounds=bounds,
                failures=failures,
            )
        else:
            if sources[0][1]["mother"]["sha256"] != sources[1][1]["mother"]["sha256"]:
                raise ValueError("pair requires the same immutable complete mother source")
            report = compare_connector_residuals(
                first=loaded[0][1],
                second=loaded[1][1],
                cohort_salt=request.cohort_salt,
                first_roles=roles_by_arm[0],
                second_roles=roles_by_arm[1],
                bootstrap_replicates=request.bootstrap_replicates,
                bootstrap_seed=request.bootstrap_seed,
                role_upper_bounds=bounds,
            )
            for observed, declared in zip(report["arms"], declarations, strict=True):
                observed["gap_mm"] = declared.gap_mm
            report.update(scientific_checks_passed=True)
        report["analysis_policy"] = dict(
            cohort_salt=request.cohort_salt,
            bootstrap_replicates=request.bootstrap_replicates,
            bootstrap_seed=request.bootstrap_seed,
            role_upper_bounds=dict(bounds),
        )
        report["source_references"] = list(references)
        report["capability_tickets"] = [facts["capability_ticket"] for _, facts in sources]
        return _publish(artifact_store, budget_bytes, report, records)


def compare_recorded_connector_pair(request, *, artifact_store, budget_bytes):
    if type(request) is not OaConnectorResidualPairRequest:
        raise TypeError("expected OaConnectorResidualPairRequest")
    return _compare(request, artifact_store=artifact_store, budget_bytes=budget_bytes)


def compare_recorded_connector_triplet(request, *, artifact_store, budget_bytes):
    if type(request) is not OaConnectorResidualTripletRequest:
        raise TypeError("expected OaConnectorResidualTripletRequest")
    return _compare(request, artifact_store=artifact_store, budget_bytes=budget_bytes)
