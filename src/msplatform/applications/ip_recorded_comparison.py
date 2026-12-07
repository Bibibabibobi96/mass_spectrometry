"""Admit recorded IP populations and publish the explicit extraction response."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from contextlib import ExitStack
from dataclasses import asdict
from msplatform.execution.retention import file_record, classify_file
from msplatform.execution.native_source_guard import guard_historical_run, guard_stopped_store_evidence, store_manifest_asset
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.results.historical_run import HistoricalRun, guard_historical_writer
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


def hold_recorded_ip_source(held, record, artifact_store):
    """Reuse actual successful/stopped authority, never infer writer death."""
    record = validate_file_record(record, "geometry source manifest")
    path = record_path(record)
    held.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if manifest.get("status") == "success":
        return held.enter_context(guard_historical_run(record,
            expected_project="ion_processor", expected_mode="native_electrode_functional"))
    if manifest.get("status") != "failed":
        raise ValueError("geometry comparison requires completed recorded observations")
    if (artifact_store is not None and path.is_relative_to(artifact_store.root/"assets/native_stage")
            and store_manifest_asset(artifact_store, path) is not None):
        manifest, _ = held.enter_context(guard_stopped_store_evidence(artifact_store, record))
        if (manifest.get("role") != "simulation_run_manifest" or type(manifest.get("schema_version")) is not int
                or manifest["schema_version"] not in (1, 2)
                or manifest.get("project") != "ion_processor" or manifest.get("mode") != "native_electrode_functional"
                or manifest.get("run_id") != path.parent.name):
            raise ValueError("failed geometry source identity differs")
        config_record = validate_file_record(manifest["run_config"], "failed geometry source configuration")
        config_path = record_path(config_record, base_dir=path.parent)
        if config_path != path.parent/"run_config.json":
            raise ValueError("failed geometry source configuration path differs")
        held.enter_context(guarded_file_identity(config_path, expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]))
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if any(config.get(name) != manifest.get(name) for name in ("run_id", "project", "mode")):
            raise ValueError("failed geometry source configuration identity differs")
        return HistoricalRun(path.parent, manifest, config, held)
    return held.enter_context(guard_historical_writer(record, project="ion_processor",
        mode="native_electrode_functional", writer_validator=validate_writer_completion))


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

def validate_controlled_cases(cases: list[dict], request) -> None:
    """Reject undeclared scientific/numerical changes before comparing responses."""
    invariant = None
    cells = set()
    for case in cases:
        config = case["config"]
        a, b = case["lp_length_mm"], case["lift_v"]
        if a not in request.lp_lengths_mm or b not in request.lift_voltages_v:
            raise ValueError("actual factor value is outside registered levels")
        if config["native_operating_point"]["lift_v"] != b:
            raise ValueError("lift authority/projection mismatch")
        if len(case["sources"]) != request.particle_count:
            raise ValueError("source count differs from registered cohort")
        if "pre_extraction" not in case["stages"]:
            raise ValueError("recorded response requires the actual pre_extraction observation")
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
    expected = {(a,b) for a in request.lp_lengths_mm for b in request.lift_voltages_v}
    if cells != expected:
        raise ValueError("registered factorial cells are incomplete")
    if len({tuple(case["stages"]) for case in cases}) != 1 or len({tuple(sorted(case["sources"])) for case in cases}) != 1:
        raise ValueError("stage/source identities differ across factorial cells")
    reference = {row["particle_id"]: row for row in cases[0]["states"] if row["stage"] == "birth"}
    for case in cases[1:]:
        for row in (row for row in case["states"] if row["stage"] == "birth"):
            if any(row[key] != reference[row["particle_id"]][key] for key in ("t_us", *VALUES)):
                raise ValueError("factorial cells do not share actual birth states")

def _write_extraction_response(cases, run, request):
    """Publish the unique recorded response populations inside the Store run."""
    from msplatform.results.ip_extraction_response import KIND, write_extraction_response_tables
    out = run/"results/extraction_response"
    out.mkdir(parents=True, exist_ok=True)
    planes = None if request.extraction_planes_z_mm is None else list(request.extraction_planes_z_mm)
    cases.sort(key=lambda c: (-c["lp_length_mm"], c["lift_v"]))
    validate_controlled_cases(cases, request)
    stats, intervals, common = prepare_statistics(cases)
    effects = factorial_effects(stats, cases)
    changes, decompositions, correlations = prepare_velocity_changes(cases, common)
    particles = [r for case in cases for r in case["states"]]
    tables = dict(stage_particles=particles, stage_statistics=stats, stage_variance_budget=intervals,
        factorial_effects=effects, stage_particle_velocity_changes=changes,
        pre_exit_velocity_variance_decomposition=decompositions, pre_exit_angle_correlations=correlations)
    reference_label = next(case.label for case in request.cases if case.case_id == request.reference_case_id)
    reference = next(case for case in cases if case["label"] == reference_label)
    baseline = {(r["stage"], r["particle_id"]): r for r in reference["states"]}
    differences = []
    for case in cases:
        if case is reference:
            continue
        for row in case["states"]:
            before = baseline.get((row["stage"], row["particle_id"]))
            if before is None:
                continue
            record = dict(case=case["label"], reference_case=reference_label, stage=row["stage"], particle_id=row["particle_id"], reference_status=before["status"], status=row["status"], common_exit_id=row["particle_id"] in common)
            valid = row["status"] == before["status"] == ("extracted" if row["stage"] == "exit_z0" else "alive")
            for key in ("t_us", *VALUES, "Ex_eV", "Ez_eV", "total_energy_eV", "theta_x_deg", "theta_y_deg"):
                record["delta_" + key] = row[key]-before[key] if valid and row[key] is not None and before[key] is not None else None
            differences.append(record)
    tables["particle_differences"] = differences
    losses = []
    for case in cases:
        for pid, row in case["terminals"].items():
            if pid not in case["exits"]:
                losses.append(dict(case=case["label"], particle_id=pid, reason=row["reason"],
                    **{key: None if row[key] in ("", None) else float(row[key]) for key in ("t_us", *VALUES)},
                    source_events=case["event_source_path"]))
    tables["loss_comparison"] = losses
    tables.update(spatial_plane_particles=[], spatial_plane_statistics=[])
    with plt.rc_context({"font.family":"DejaVu Sans", "font.size":9, "svg.fonttype":"none"}):
        figures = build_comparison_figures(cases, stats)
        if planes is not None:
            spatial_cases = [{**case, "states":prepare_spatial_crossings(case, planes), "stages":[f"z_{z:g}_mm" for z in planes]} for case in cases]
            spatial_stats, _, _ = prepare_statistics(spatial_cases)
            tables["spatial_plane_particles"] = [r for case in spatial_cases for r in case["states"]]
            tables["spatial_plane_statistics"] = spatial_stats
            figures.update(build_spatial_figures(spatial_cases, spatial_stats, planes))
        for role, fig in figures.items():
            for extension in ("png", "svg"):
                fig.savefig(out / f"{role}.{extension}", format=extension, dpi=210, facecolor="white")
            plt.close(fig)
    metadata = dict(schema_version=1, role="ion_processor_extraction_factorial_comparison", request=asdict(request),
                    producer=file_record(Path(__file__)), implementation_sources=_implementation_sources(), cases=[{k:c[k] for k in ("label", "run", "lp_length_mm", "lift_v", "source_records")} for c in cases],
                    common_extracted_ids=common, frame_id=cases[0]["config"]["coordinate_transform"]["to_frame_id"],
                    units=dict(position="mm", velocity="mm/us in particle tables; m/s in statistics", angle="degree", time="absolute instrument us"),
                    metrics="Population SD; centered covariance; RMS emittance=sqrt(var(x)*var(vx)-cov(x,vx)^2), or replace vx by theta_x in mrad. Ex includes mean drift. Theta=atan2(vtrans,abs(vz)); only after pulse with vz<0. x-theta moments use exactly the angle-defined subset.",
                    cohorts="all_available_alive uses currently alive snapshot states, own_extracted_ids and common_extracted_ids track exit-selected IDs backward; census retains losses/unknown/notborn/extracted separately. Exit ensemble uses individual crossing times.",
                    transformations="Existing bounded snapshot interpolation unchanged; birth and exit are actual recorded events. No smoothing, fitting, subsampling, outlier exclusion or extrapolation.",
                    crossing_reconstruction=dict(schema_version=CROSSING_SCHEMA_VERSION, method=CROSSING_METHOD,
                                                 occurrence=1, observation="adjacent_native_sample_reconstruction",
                                                 sample_index_basis={case["label"]: case["sample_index_basis"] for case in cases}
                                                 if planes is not None else {},
                                                 exit_rule="Recorded exit only at z=0; sample-to-exit interpolation must lie within both actual positions"),
                    spatial_sections="First -z crossing after actual pulse from bounded adjacent sample records; z=0 uses recorded exit. Near pulse and near small vz, theta describes direction only and is not an established paraxial beam. Missing crossings stay unknown with terminal reason. Each plane ensemble has different arrival times.",
                    effects="Equal weights: length=short-minus-long, lift=high-minus-low; interaction=(short_high-long_high)-(short_low-long_low).",
                    inference=f"Single recorded cohort N={request.particle_count} per cell; descriptive functional causal evidence at fixed numerics; no confidence interval, statistical or numerical convergence qualification. Paired ID differences are trajectory sensitivity, not identical collision histories.",
                    figures=[dict(role=k, width_inches=f.get_figwidth(), height_inches=f.get_figheight(), png_dpi=210, formats=["png","svg"]) for k,f in figures.items()])
    (out / "figure_manifest.json").write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    context = dict(cases=[asdict(case) for case in request.cases], reference_case_id=request.reference_case_id,
        lp_lengths_mm=request.lp_lengths_mm, lift_voltages_v=request.lift_voltages_v,
        particle_count=request.particle_count, frame=cases[0]["config"]["coordinate_transform"],
        clock=cases[0]["config"]["baseline"]["clock"])
    refs = write_extraction_response_tables(run, tables, context)
    summary = dict(schema_version=1, kind=KIND, status="success", role=metadata["role"],
        source_counts={c["label"]:len(c["sources"]) for c in cases},
        source_run_statuses={c["label"]: json.loads((Path(c["run"])/"run_manifest.json").read_text(encoding="utf-8"))["status"] for c in cases},
        extracted_counts={c["label"]:len(c["exits"]) for c in cases}, common_extracted_ids=common,
        table_context=context, tables=refs, qualification=metadata["inference"])
    (run/"summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return summary


def calculate_extraction_response(request, *, artifact_store, budget_bytes):
    """Compare explicitly selected recorded conditions; never replay a solver."""
    from msplatform.inputs.ip_extraction_response import IonProcessorExtractionResponseRequest
    from msplatform.storage import ArtifactStore
    from msplatform.execution.owner import store_growth_accountant
    if not isinstance(request, IonProcessorExtractionResponseRequest):
        raise TypeError("extraction response requires a typed request, not an archived study")
    if not isinstance(artifact_store, ArtifactStore):
        raise TypeError("extraction response requires an explicit ArtifactStore")
    if type(budget_bytes) is not int or not 0 < budget_bytes <= 2**63-1:
        raise ValueError("budget_bytes must be a positive integer")
    request = copy.deepcopy(request)
    with ExitStack() as held:
        cases, assets = [], set()
        for selected in request.cases:
            source_path = Path(selected.source_manifest["path"]).resolve(strict=True)
            asset = (store_manifest_asset(artifact_store, source_path)
                     if source_path.is_relative_to(artifact_store.root/"assets/native_stage") else None)
            if asset is not None and artifact_store.asset_status(asset)["state"] == "ready":
                held.enter_context(artifact_store.claim_verified(asset))
                assets.add(asset)
            source = hold_recorded_ip_source(held, selected.source_manifest, artifact_store)
            if any(destination.is_relative_to(source.root) or source.root.is_relative_to(destination)
                   for destination in ((artifact_store.root/"work").resolve(), (artifact_store.root/"runs").resolve())):
                raise ValueError("extraction response requires a distinct nonnested Store publication owner")
            cases.append(load_recorded_case(source.root, selected.label,
                include_samples=request.extraction_planes_z_mm is not None, allow_failed=True,
                record_guard=source._hold))
        validate_controlled_cases(cases, request)
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    summary = _write_extraction_response(cases, work, request)
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id, required_assets=tuple(sorted(assets)))
                return dict(summary, store_run_id=run_id, store_run_path=str(published),
                            summary=file_record(published/"summary.json", "required_evidence"))
            except BaseException as failure:
                if artifact_store.run_status(run_id)["execution_status"] == "running":
                    artifact_store.finish_run(run_id, "failed", reason=str(failure))
                elif artifact_store.run_status(run_id)["execution_status"] == "queued":
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note("Store run_id: " + run_id)
                raise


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
