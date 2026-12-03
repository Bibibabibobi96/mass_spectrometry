"""Admit selected recorded IP sources and write a separate comparison report."""
from __future__ import annotations
import csv
import copy
import json
from pathlib import Path
from contextlib import ExitStack
from msplatform.execution.retention import file_record, classify_file
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.results.ip_recorded_case import read_recorded_case, read_recorded_spatial_samples
from msplatform.analysis.ip_extraction_comparison import prepare_recorded_states, prepare_statistics, factorial_effects, prepare_velocity_changes
from msplatform.analysis.ip_spatial_crossings import prepare_spatial_crossings_from_samples
from msplatform.contracts.particle_events import PROJECT_PHASE_SPACE_COLUMNS as VALUES
from msplatform.analysis.plane_crossings import METHOD as CROSSING_METHOD, SCHEMA_VERSION as CROSSING_SCHEMA_VERSION
from msplatform.components.ion_processor.observation_contracts import derive_numerical_boundaries
from msplatform.components.ion_processor.native_geometry import recorded_native_projection
from msplatform.analysis.ip_extraction_figures import build_comparison_figures, build_spatial_figures
from matplotlib import pyplot as plt
PROJECT = "ion_processor"
PRESENTATION_SOURCE = Path(build_comparison_figures.__code__.co_filename)
PHYSICAL_AUTHORITY_SOURCE = Path(recorded_native_projection.__code__.co_filename)

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))

def _write_csv(path: Path, rows: list[dict], fields: list[str] | None = None) -> None:
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def load_recorded_case(run, label, *, include_samples=False, allow_failed=False,
                       include_raw_event_evidence=False, record_guard=None):
    decoded = read_recorded_case(run, label, include_samples=include_samples,
        allow_failed=allow_failed, include_raw_event_evidence=include_raw_event_evidence,
        record_guard=record_guard, retention_classifier=classify_file)
    config = decoded["config"]
    states = prepare_recorded_states(label, config, decoded["sources"], decoded["exits"],
        decoded["terminals"], decoded.pop("snapshots"), decoded["stages"])
    decoded.update(states=states, stages=["birth", *decoded["stages"], "exit_z0"],
        lp_length_mm=config["baseline"]["geometry"]["lp_length_mm"], lift_v=config["baseline"]["electric"]["lift_v"])
    return decoded


def prepare_spatial_crossings(case, planes):
    return prepare_spatial_crossings_from_samples(case, planes, read_recorded_spatial_samples(case))

def validate_controlled_cases(cases: list[dict], contract: dict) -> None:
    """Reject undeclared scientific/numerical changes before comparing responses."""
    invariant = None
    cells = set()
    for case in cases:
        config = case["config"]
        a, b = case["lp_length_mm"], case["lift_v"]
        if a not in contract["factor_A"]["levels"] or b not in contract["factor_B"]["levels"]:
            raise ValueError("actual factor value is outside registered levels")
        if config["native_operating_point"]["lift_v"] != b:
            raise ValueError("lift authority/projection mismatch")
        if len(case["sources"]) != contract["execution"]["particle_count"]:
            raise ValueError("source count differs from registered cohort")
        if case["stages"] != contract["stages"]:
            raise ValueError("observation stages differ from registered stages")
        if (a,b) in cells:
            raise ValueError("duplicate factorial cell")
        cells.add((a,b))
        recorded_selection = config.get("physical_design_selection")
        expected_projection = recorded_native_projection(config)
        if config["native_projection"] != expected_projection:
            raise ValueError("native projection differs from authority compilation")
        if config["numerical_boundaries"] != derive_numerical_boundaries(config["native_projection"]):
            raise ValueError("numerical boundaries differ from native geometry derivation")
        normalized = copy.deepcopy({key:config[key] for key in ("baseline", "native_operating_point", "source", "numerics", "coordinate_transform", "native_timing", "diagnostics", "field_diagnostics", "acceptance", "source_profile")})
        normalized["physical_design_selection"] = None if recorded_selection is None else copy.deepcopy(recorded_selection["selection"])
        del normalized["baseline"]["geometry"]["lp_length_mm"]
        del normalized["baseline"]["electric"]["lift_v"]
        del normalized["native_operating_point"]["lift_v"]
        if invariant is not None and normalized != invariant:
            raise ValueError("undeclared scientific or numerical configuration change")
        invariant = normalized
    expected = {(a,b) for a in contract["factor_A"]["levels"] for b in contract["factor_B"]["levels"]}
    if cells != expected:
        raise ValueError("registered factorial cells are incomplete")

def _export_recorded_cases(cases: list[dict], output_directory: Path, study_contract: dict) -> dict:
    """Publish diagnostics into a new parent analysis run's results directory."""
    if study_contract.get("schema_version") != 1 or study_contract.get("role") != "ion_processor_extraction_control_study":
        raise ValueError("unsupported extraction study contract")
    out = Path(output_directory)
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError("fresh comparison output directory required")
    planes = study_contract["analysis"].get("extraction_planes_z_mm")
    registered = {cell["run_id"]: cell for cell in study_contract["cells"]}
    for case in cases:
        cell = registered.get(Path(case["run"]).name)
        if cell is None or (cell["lp_length_mm"], cell["lift_v"]) != (case["lp_length_mm"], case["lift_v"]):
            raise ValueError("actual source factors differ from registered cell")
    cases.sort(key=lambda c: (-c["lp_length_mm"], c["lift_v"]))
    validate_controlled_cases(cases, study_contract)
    if len({tuple(c["stages"]) for c in cases}) != 1 or len({tuple(sorted(c["sources"])) for c in cases}) != 1:
        raise ValueError("stage/source identities differ across factorial cells")
    # Birth state equality is stronger than a shared seed or a shared source name.
    baseline_birth = {r["particle_id"]: r for r in cases[0]["states"] if r["stage"] == "birth"}
    for case in cases[1:]:
        for row in (r for r in case["states"] if r["stage"] == "birth"):
            if any(row[k] != baseline_birth[row["particle_id"]][k] for k in ("t_us", *VALUES)):
                raise ValueError("factorial cells do not share actual birth states")
    stats, intervals, common = prepare_statistics(cases)
    effects = factorial_effects(stats, cases)
    changes, decompositions, correlations = prepare_velocity_changes(cases, common)
    particles = [r for case in cases for r in case["states"]]
    _write_csv(out / "stage_particles.csv", particles)
    _write_csv(out / "stage_statistics.csv", stats)
    _write_csv(out / "stage_variance_budget.csv", intervals)
    _write_csv(out / "factorial_effects.csv", effects)
    _write_csv(out / "stage_particle_velocity_changes.csv", changes)
    _write_csv(out / "pre_exit_velocity_variance_decomposition.csv", decompositions)
    _write_csv(out / "pre_exit_angle_correlations.csv", correlations)
    baseline = {(r["stage"], r["particle_id"]): r for r in cases[0]["states"]}
    differences = []
    for case in cases[1:]:
        for row in case["states"]:
            before = baseline.get((row["stage"], row["particle_id"]))
            if before is None:
                continue
            record = dict(case=case["label"], reference_case=cases[0]["label"], stage=row["stage"], particle_id=row["particle_id"], reference_status=before["status"], status=row["status"], common_exit_id=row["particle_id"] in common)
            valid = row["status"] == before["status"] == ("extracted" if row["stage"] == "exit_z0" else "alive")
            for key in ("t_us", *VALUES, "Ex_eV", "Ez_eV", "total_energy_eV", "theta_x_deg", "theta_y_deg"):
                record["delta_" + key] = row[key]-before[key] if valid and row[key] is not None and before[key] is not None else None
            differences.append(record)
    _write_csv(out / "particle_differences.csv", differences)
    losses = []
    for case in cases:
        for pid, row in case["terminals"].items():
            if pid not in case["exits"]:
                losses.append(dict(case=case["label"], particle_id=pid, reason=row["reason"], **{key: row[key] for key in ("t_us", *VALUES)}, source_events=case["event_source_path"]))
    _write_csv(out / "loss_comparison.csv", losses, ["case", "particle_id", "reason", "t_us", *VALUES, "source_events"])
    with plt.rc_context({"font.family":"DejaVu Sans", "font.size":9, "svg.fonttype":"none"}):
        figures = build_comparison_figures(cases, stats)
        if planes is not None:
            spatial_cases = [{**case, "states":prepare_spatial_crossings(case, planes), "stages":[f"z_{z:g}_mm" for z in planes]} for case in cases]
            spatial_stats, _, _ = prepare_statistics(spatial_cases)
            _write_csv(out / "spatial_plane_particles.csv", [r for case in spatial_cases for r in case["states"]])
            _write_csv(out / "spatial_plane_statistics.csv", spatial_stats)
            figures.update(build_spatial_figures(spatial_cases, spatial_stats, planes))
        for role, fig in figures.items():
            for extension in ("png", "svg"):
                fig.savefig(out / f"{role}.{extension}", format=extension, dpi=210, facecolor="white")
            plt.close(fig)
    from msplatform.analysis.ip_field_diagnostics import source_context

    context = source_context(out.parent)
    git = dict(sha=context["git_sha"], worktree_porcelain=context.get("worktree_porcelain", "unavailable"))
    metadata = dict(schema_version=1, role="ion_processor_extraction_factorial_comparison", study_contract=study_contract, git=git,
                    producer=file_record(Path(__file__)), implementation_sources=_implementation_sources(), cases=[{k:c[k] for k in ("label", "run", "lp_length_mm", "lift_v", "source_records")} for c in cases],
                    common_extracted_ids=common, frame_id=cases[0]["config"]["coordinate_transform"]["to_frame_id"],
                    units=dict(position="mm", velocity="mm/us in particle CSV; m/s in statistics", angle="degree", time="absolute instrument us"),
                    metrics="Population SD; centered covariance; RMS emittance=sqrt(var(x)*var(vx)-cov(x,vx)^2), or replace vx by theta_x in mrad. Ex includes mean drift. Theta=atan2(vtrans,abs(vz)); only after pulse with vz<0. x-theta moments use exactly the angle-defined subset.",
                    cohorts="all_available_alive uses currently alive snapshot states, own_extracted_ids and common_extracted_ids track exit-selected IDs backward; census retains losses/unknown/notborn/extracted separately. Exit ensemble uses individual crossing times.",
                    transformations="Existing bounded snapshot interpolation unchanged; birth and exit are actual recorded events. No smoothing, fitting, subsampling, outlier exclusion or extrapolation.",
                    crossing_reconstruction=dict(schema_version=CROSSING_SCHEMA_VERSION, method=CROSSING_METHOD,
                                                 occurrence=1, observation="adjacent_native_sample_reconstruction",
                                                 exit_rule="Recorded exit only at z=0; sample-to-exit interpolation must lie within both actual positions"),
                    spatial_sections="First -z crossing after actual pulse from bounded adjacent sample records; z=0 uses recorded exit. Near pulse and near small vz, theta describes direction only and is not an established paraxial beam. Missing crossings stay unknown with terminal reason. Each plane ensemble has different arrival times.",
                    effects="Equal weights: length=short-minus-long, lift=high-minus-low; interaction=(short_high-long_high)-(short_low-long_low).",
                    inference="Single seed N100 per cell; descriptive functional causal evidence at fixed numerics; no confidence interval, statistical or numerical convergence qualification. Paired ID differences are trajectory sensitivity, not identical collision histories.",
                    figures=[dict(role=k, width_inches=f.get_figwidth(), height_inches=f.get_figheight(), png_dpi=210, formats=["png","svg"]) for k,f in figures.items()])
    (out / "figure_manifest.json").write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    summary = dict(role=metadata["role"], source_counts={c["label"]:len(c["sources"]) for c in cases}, extracted_counts={c["label"]:len(c["exits"]) for c in cases}, common_extracted_ids=common,
                   exit_statistics=[r for r in stats if r["stage"] == "exit_z0"], factorial_exit_effects=[r for r in effects if r["stage"] == "exit_z0"],
                   pre_exit_velocity_variance_decomposition=decompositions, pre_exit_angle_correlations=correlations, qualification=metadata["inference"])
    (out / "comparison_summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return summary


def compare_recorded_extraction(source_analysis_manifest, *, source_manifests, output_directory):
    """Cold-read an exact sealed comparison contract; never author a new study.

    Source manifests are independently selected complete FileRecords keyed by the
    recorded cell. The output's parent is the new report owner, separate from all
    immutable source runs. Existing historical guards hold every consumed input.
    """
    output = Path(output_directory).resolve()
    with ExitStack() as held:
        source = held.enter_context(guard_historical_run(source_analysis_manifest,
            expected_project=PROJECT, expected_mode="extraction_controlled_phase_space"))
        contract_record = source.input("study_contract")
        study = _json(Path(contract_record["path"]))
        if type(study.get("schema_version")) is not int or study["schema_version"] != 1 or study.get("role") != "ion_processor_extraction_control_study":
            raise ValueError("unsupported recorded extraction contract")
        if (study["factor_A"]["field"] != "baseline.geometry.lp_length_mm" or
                study["factor_B"]["authority"] != "baseline.electric.lift_v" or
                study["factor_B"]["derived_projection"] != "native_operating_point.lift_v"):
            raise ValueError("recorded factor identities differ from LP length and lift voltage")
        cells = study["cells"]
        planned = source.config["parameters"]["planned_runs"]
        keys = {cell["cell"] for cell in cells}
        if len(cells) != 4 or len(keys) != 4 or set(planned) != keys or set(source_manifests) != keys:
            raise ValueError("recorded comparison requires four unique selected source cells")
        sources, roots = [], [source.root]
        for cell in cells:
            selected = held.enter_context(guard_historical_run(source_manifests[cell["cell"]],
                expected_project=PROJECT, expected_mode="native_electrode_functional"))
            if selected.root != Path(planned[cell["cell"]]).resolve() or selected.root.name != cell["run_id"]:
                raise ValueError("selected source differs from registered run identity")
            roots.append(selected.root)
            label = f"LP {cell['lp_length_mm']:g} mm / {cell['lift_v']:.3f} V"
            sources.append(load_recorded_case(selected.root, label,
                include_samples=study["analysis"].get("extraction_planes_z_mm") is not None,
                record_guard=selected._hold))
        owner = output.parent
        if any(owner.is_relative_to(root) or root.is_relative_to(owner) for root in roots):
            raise ValueError("recorded comparison requires a distinct nonnested report owner")
        if (owner/"summary.json").exists():
            raise FileExistsError("fresh comparison summary required")
        result = _export_recorded_cases(sources, output, study)
        result.update(schema_version=1, status="success")
        (owner/"summary.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf-8")
        return result


def _implementation_sources():
    from msplatform.analysis import ip_extraction_comparison, ip_spatial_crossings
    from msplatform.contracts import particle_events
    from msplatform.results import ip_recorded_case
    records = {name: file_record(Path(module.__file__)) for name, module in (
        ("analysis", ip_extraction_comparison), ("crossings", ip_spatial_crossings),
        ("decoder", ip_recorded_case), ("columns", particle_events))}
    records["presentation"] = file_record(PRESENTATION_SOURCE)
    records["physical_authority"] = file_record(PHYSICAL_AUTHORITY_SOURCE)
    return records
