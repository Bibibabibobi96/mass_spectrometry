"""Compare a frozen locked prediction against three authenticated recorded flights."""
from __future__ import annotations
from contextlib import ExitStack

from msplatform.applications.oa_recorded_c3 import compare_recorded_c3_sources
from msplatform.components.single_reflection_oa_tof.locked_prediction import locked_run_metrics, compare_locked_prediction
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import validate_file_record, record_path
from msplatform.results.oa_locked_prediction import DIRECTIONS, read_object, read_locked_case, read_locked_flight


def _hold(stack, reference, label):
    record = validate_file_record(reference, label)
    path = record_path(record)
    if not path.is_absolute():
        raise ValueError(label + " path must be absolute")
    stack.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return record


def _require_c3_pass(record):
    report = read_object(record)
    if report.get("stage_id") != "C3_J3" or report.get("conclusion") != "PASS_CONTINUE":
        raise ValueError("C4_J3 requires a published C3_J3 PASS_CONTINUE stage report")
    if type(report.get("schema_version")) is not int or report["schema_version"] != 2 or report.get("role") != "oa_tof_recorded_c3_derivative_comparison":
        raise ValueError("unbound archived C3 published claim lacks original byte binding; current report2 required")
    try:
        keys = {f"{scale:+.0f}h": scale for scale in (-2., -1., 0., 1., 2.)}
        def sources(value):
            if set(value) != set(keys):
                raise ValueError("C3 source selection differs")
            return {keys[key]: reference for key, reference in value.items()}
        inputs = report["inputs"]
        axes = sources(report["axis_sources"]) if "axis_sources" in report else None
        actual = compare_recorded_c3_sources(
            flight_manifests=sources(report["sources"]), axis_manifests=axes,
            bootstrap_seed=inputs["bootstrap_seed"], bootstrap_replicates=inputs["bootstrap_replicates"],
            axis_reference_derivative_ns_per_h=None if axes is not None else inputs["axis_reference_derivative_ns_per_h"],
            dt_us_values=report["axis_reference"]["dt_us_values"] if axes is not None else (1e-4, 5e-5, 2.5e-5))
    except (KeyError, TypeError) as error:
        raise ValueError("C3 report lacks exact source/selection evidence") from error
    if actual != report or actual["conclusion"] != "PASS_CONTINUE":
        raise ValueError("C3 report differs from reverified original source/selection")
    return report


def compare_recorded_locked_prediction(*, c3_report, case, flight_manifests):
    """Recorded reads only; C3 passes before any case or C4 detector result is read."""
    with ExitStack() as held:
        c3_record = _hold(held, c3_report, "C3 report")
        c3 = _require_c3_pass(c3_record)
        case_record = _hold(held, case, "C4 case")
        declaration = read_locked_case(case_record)
        if set(flight_manifests) != set(DIRECTIONS):
            raise ValueError("C4 requires exactly three explicit flight manifests")
        observations = {}
        for direction in DIRECTIONS:
            source = held.enter_context(guard_historical_run(flight_manifests[direction],
                expected_project="rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer",
                expected_mode="rf_to_oatof_simion_single_flight"))
            if source.root.name != declaration["runs"][direction]:
                raise ValueError("C4 manifest run ID differs from frozen case")
            observations[direction] = locked_run_metrics(read_locked_flight(source),
                cohort_salt=str(declaration["cohort_salt"]), expected_mother_count=int(declaration["mother_cohort_count"]))
            observations[direction]["run_directory"] = str(source.root)
        result = compare_locked_prediction(declaration, observations)
        result.update(schema_version=2, role="oa_tof_recorded_locked_prediction_comparison")
        result["inputs"] = {"c3_report": dict(c3_record), "c3_conclusion": c3["conclusion"], "case": dict(case_record)}
        result["c3_sources"] = {"flight": c3["sources"]}
        if "axis_sources" in c3:
            result["c3_sources"]["axis"] = c3["axis_sources"]
        result["source_manifests"] = {name: dict(record) for name, record in flight_manifests.items()}
        return result
