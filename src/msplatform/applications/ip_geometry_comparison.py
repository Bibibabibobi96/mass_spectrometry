"""Compare independent, explicitly selected IP observations and publish one report."""
from __future__ import annotations
import copy
from contextlib import ExitStack
from dataclasses import asdict
import json
from pathlib import Path
from msplatform.inputs.ip_geometry_comparison import IonProcessorGeometryComparisonRequest
from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.io.file_identity import guarded_file_identity
from msplatform.execution.retention import file_record, verify_record, classify_file
from msplatform.execution.native_source_guard import guard_historical_run, guard_stopped_store_evidence, store_manifest_asset
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.results.historical_run import HistoricalRun, guard_historical_writer
from msplatform.results import ip_geometry_evidence as evidence
from msplatform.analysis import ip_geometry_comparison as science
from msplatform.analysis import ip_geometry_figures as figures
from msplatform.analysis import beam_focus_diagnostics
from msplatform.analysis import ip_aperture_acceptance as aperture_acceptance_diagnostics
from msplatform.analysis.ip_extraction_comparison import prepare_statistics
from msplatform.analysis.ip_extraction_figures import COLORS, MARKERS
from msplatform.analysis.ip_geometry_figures import LINESTYLES
from msplatform.applications.ip_recorded_comparison import load_recorded_case, prepare_spatial_crossings
from msplatform.components.ion_processor.observation_contracts import validate_numerical_boundaries
from msplatform.components.ion_processor.native_geometry import recorded_native_projection
from msplatform.components.ion_processor import section_geometry
from msplatform.io.figure_export import export_figures
from msplatform.results.ip_geometry_comparison import KIND, write_geometry_tables
from matplotlib import pyplot as plt

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))

def _comparison_facts(request):
    return dict(cells=[dict(case_id=case.case_id, label=case.label,
        run=str(record_path(case.source_manifest).parent), run_id=record_path(case.source_manifest).parent.name,
        contour_mode=case.contour_mode, configuration_changes=list(case.configuration_changes)) for case in request.cases],
        reference_case_id=request.reference_case_id, particle_count=request.particle_count,
        extraction_planes_z_mm=list(request.extraction_planes_z_mm),
        **({"time_focus_diagnostics": request.time_focus_diagnostics} if request.time_focus_diagnostics is not None else {}),
        **({"aperture_acceptance": request.aperture_acceptance} if request.aperture_acceptance is not None else {}))


def _validate_geometry_facts(cases, facts, *, contour_only=False):
    for case, cell in zip(cases, facts["cells"], strict=True):
        path = Path(case["run"]).resolve()
        if path != Path(cell["run"]).resolve() or path.name != cell["run_id"] or case["label"] != cell["label"]:
            raise ValueError("actual case differs from declared run identity")
        config = case["config"]
        if config["native_projection"] != recorded_native_projection(config):
            raise ValueError("native projection differs from geometry authority")
        validate_numerical_boundaries(config["numerical_boundaries"], config["native_projection"], recorded=True)
    modes = evidence.MODES | ({evidence.PARABOLIC_MODE} if len(facts["cells"]) == 4 else set())
    science.validate_geometry_case_facts(cases, facts, contour_only=contour_only, expected_legacy_modes=modes)


def validate_geometry_cases(cases, request):
    if not isinstance(request, IonProcessorGeometryComparisonRequest):
        raise TypeError("geometry comparison requires a typed request, not an archived declaration")
    _validate_geometry_facts(cases, _comparison_facts(request))


def inspect_recorded_geometry_cases(cases, declaration):
    """Forensic validation only; the recorded wire is never a current request."""
    if not isinstance(declaration, evidence.RecordedGeometryDeclaration):
        raise TypeError("an explicitly decoded recorded declaration is required")
    _validate_geometry_facts(cases, declaration.document, contour_only=declaration.document["schema_version"] == 1)


def read_archived_geometry_comparison(source_manifest, *, expected_mode):
    """Select an exact sealed old v1/v2 input, without creating any output."""
    with guard_historical_run(source_manifest, expected_project="ion_processor", expected_mode=expected_mode) as source:
        return evidence.decode_recorded_geometry_declaration(source.input("study_contract"))


def prepare_geometry_sections(cases):
    """Ask the existing component owner for the exact bounds, cuts and centroids."""
    result = []
    for case in cases:
        config = case["config"]
        origin = config["coordinate_transform"]["translation_mm"][2]
        center = config["baseline"]["geometry"]["lp_center_mm"]
        selected = {"bounds": [], "cross": [], "top": []}
        for electrode in config["native_projection"]["electrodes"]:
            eid = electrode["electrode_id"]
            if eid not in (5, 6, 7, 8, 10, 11, 14):
                continue
            selected["bounds"].append((eid, [section_geometry.world_bounds(shape, origin) for shape in electrode["solids"]]))
            for view, value in (("cross", center), ("top", origin)):
                for kind, part in section_geometry.parts(electrode, view, value, origin):
                    selected[view].append((eid, kind, part, section_geometry.section_centroid(kind, part)))
        result.append(selected)
    return result


def _source_view(held, record, artifact_store):
    """Reuse actual successful/stopped authority, never infer writer death."""
    record = validate_file_record(record, "geometry source manifest")
    path = record_path(record)
    held.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    manifest = _json(path)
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
        config = _json(config_path)
        if any(config.get(name) != manifest.get(name) for name in ("run_id", "project", "mode")):
            raise ValueError("failed geometry source configuration identity differs")
        return HistoricalRun(path.parent, manifest, config, held)
    return held.enter_context(guard_historical_writer(record, project="ion_processor",
        mode="native_electrode_functional", writer_validator=validate_writer_completion))


def compare_ion_processor_geometry(request, *, artifact_store, budget_bytes: int):
    """Publish one independently owned recorded comparison; no native replay."""
    from msplatform.storage import ArtifactStore
    from msplatform.execution.owner import store_growth_accountant
    if not isinstance(request, IonProcessorGeometryComparisonRequest):
        raise TypeError("geometry comparison requires a typed request, not an archived declaration")
    if not isinstance(artifact_store, ArtifactStore):
        raise TypeError("geometry comparison requires an explicit ArtifactStore")
    if type(budget_bytes) is not int or not 0 < budget_bytes <= 2**63-1:
        raise ValueError("budget_bytes must be a positive integer")
    request = copy.deepcopy(request)
    facts = _comparison_facts(request)
    with ExitStack() as held:
        sources, cases, assets = {}, [], set()
        for case in request.cases:
            path = record_path(case.source_manifest).resolve(strict=True)
            asset = (store_manifest_asset(artifact_store, path)
                     if path.is_relative_to(artifact_store.root/"assets/native_stage") else None)
            if asset is not None and artifact_store.asset_status(asset)["state"] == "ready":
                held.enter_context(artifact_store.claim_verified(asset))
                assets.add(asset)
            source = _source_view(held, case.source_manifest, artifact_store)
            if any(destination.is_relative_to(source.root) or source.root.is_relative_to(destination)
                   for destination in ((artifact_store.root/"work").resolve(), (artifact_store.root/"runs").resolve())):
                raise ValueError("geometry comparison requires a distinct nonnested Store publication owner")
            sources[source.root] = source
            cases.append(load_recorded_case(source.root, case.label, include_samples=True,
                allow_failed=True, include_raw_event_evidence=True, record_guard=source._hold))
        validate_geometry_cases(cases, request)
        def hold_record(case, record):
            return sources[Path(case["run"]).resolve()]._hold(record)
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    summary = _write_geometry_report(cases, facts, work, asdict(request), hold_record)
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id,
                        required_assets=tuple(sorted(assets)))
                return dict(summary, store_run_id=run_id, store_run_path=str(published),
                    summary=file_record(published/"summary.json", "required_evidence"))
            except BaseException as failure:
                status = artifact_store.run_status(run_id)["execution_status"]
                if status == "running":
                    artifact_store.finish_run(run_id, "failed", reason=str(failure))
                elif status == "queued":
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note("Store run_id: " + run_id)
                raise


def export_recorded_force_budgets(cases, output, *, record_guard=None):
    from msplatform.applications.ip_diagnostics import export_force_budget
    records = []
    for index, case in enumerate(cases):
        if "extraction_force_audit" not in case["config"]:
            records.append(dict(case=case["label"], status="not_declared"))
            continue
        existing, bound = evidence.select_force_budget_records(case)
        for record in bound:
            if record_guard is None:
                verify_record("geometry force evidence", record)
            else:
                record_guard(case, record)
        if existing:
            records.append(dict(case=case["label"], status="native_audit_retained", records=bound))
        else:
            destination = output/f"recovered_force_budget_{index:02d}"
            metadata = export_force_budget(Path(case["run"]), output_directory=destination)
            records.append(dict(case=case["label"], status="recovered_in_new_analysis_run", records=bound,
                output=str(destination), available_particle_count=metadata["available_particle_count"]))
    return records

def _write_geometry_report(cases, comparison, run, request_document, record_guard):
    execution_evidence = evidence.comparison_execution_evidence(cases, record_guard=record_guard, retention_classifier=classify_file)
    stats, intervals, common = prepare_statistics(cases, allow_empty_common=True)
    science.extend_statistics(cases, stats, common)
    planes = comparison["extraction_planes_z_mm"]
    spatial = [{**case, "states": prepare_spatial_crossings(case, planes), "stages": [f"z_{z:g}_mm" for z in planes]} for case in cases]
    plane_stats, _, _ = prepare_statistics(spatial, allow_empty_common=True)
    science.extend_statistics(spatial, plane_stats, common)
    focus = beam_focus_diagnostics.prepare_focus_diagnostics(spatial, planes, common)
    time_focus = (beam_focus_diagnostics.prepare_time_focus_diagnostics(spatial, planes, common, comparison["time_focus_diagnostics"])
                  if "time_focus_diagnostics" in comparison else None)
    aperture = (aperture_acceptance_diagnostics.prepare_aperture_diagnostics(spatial, comparison["aperture_acceptance"])
                if "aperture_acceptance" in comparison else None)
    census, losses = evidence.loss_evidence(cases)
    output = run/"results/geometry_comparison"
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("geometry comparison requires fresh outputs")
    force_audits=export_recorded_force_budgets(cases,output,record_guard=record_guard)
    for audit in force_audits:
        if audit["status"] == "recovered_in_new_analysis_run":
            audit["output"] = Path(audit["output"]).relative_to(run).as_posix()
    table_context = dict(cases=[dict(case_id=cell["case_id"], label=case["label"],
        source_count=len(case["sources"]), source_manifest=file_record(Path(case["run"])/"run_manifest.json"))
        for case, cell in zip(cases, comparison["cells"], strict=True)],
        reference_case_id=comparison["reference_case_id"], mother_count=comparison["particle_count"],
        frame=cases[0]["config"]["coordinate_transform"], clock=cases[0]["config"]["baseline"]["clock"])
    tables = write_geometry_tables(run, dict(stage_particles=[r for c in cases for r in c["states"]],
        stage_statistics=stats, stage_variance_budget=intervals,
        plane_particles=[r for c in spatial for r in c["states"]], plane_statistics=plane_stats,
        mother_census=census, all_losses=losses), table_context)
    diagnostics = {}
    for role, prepared in (("beam_focus", focus), ("time_focus", time_focus), ("aperture_acceptance", aperture)):
        if prepared is not None:
            path = output/f"{role}_diagnostics.json"
            path.write_text(json.dumps(prepared, indent=2, allow_nan=False)+"\n", encoding="utf-8")
            diagnostics[role] = file_record(path, "required_evidence", recorded_path=path.relative_to(run))
    with plt.rc_context({"font.family": "DejaVu Sans", "font.size": 9, "svg.fonttype": "none"}):
        rendered, visual = figures.build_geometry_figures(cases, plane_stats, planes, common, prepare_geometry_sections(cases))
        rendered["beam_focus_diagnostics"] = beam_focus_diagnostics.build_focus_figure(focus)
        if time_focus is not None:
            rendered["time_focus_diagnostics"] = beam_focus_diagnostics.build_time_focus_figure(time_focus)
        if aperture is not None:
            rendered["aperture_acceptance_diagnostics"] = aperture_acceptance_diagnostics.build_aperture_figure(aperture)
        try:
            figure_exports = export_figures({output / role: figure for role,figure in rendered.items()},
                                            formats=("png","svg"),dpi=210,facecolor="white")
        finally:
            for figure in rendered.values():
                plt.close(figure)
    summary = dict(schema_version=3, kind=KIND, role="ion_processor_geometry_comparison", status="success", mother_count=comparison["particle_count"],
                   source_counts={c["label"]: len(c["sources"]) for c in cases}, extracted_counts={c["label"]: len(c["exits"]) for c in cases},
                   source_run_statuses={c["label"]: _json(Path(c["run"])/"run_manifest.json")["status"] for c in cases},
                   common_extracted_ids=common, loss_records=len(losses), all_mother_outcomes_retained=True,
                   reference_case_id=comparison["reference_case_id"], execution_evidence=execution_evidence,
                   force_audits=force_audits,
                   diagnostics=diagnostics,
                   tables=tables, table_context=table_context,
                   exit_statistics=dict(table="stage_statistics", selection={"stage": "exit_z0"}),
                   qualification=f"Single N={comparison['particle_count']} per declared design; descriptive population moments; own and common survivors are conditional ensembles. Runtime/boundary differences are recorded, not certified equivalent; no isolated causal, convergence or significance qualification")
    for row in figure_exports:
        row["path"] = Path(row["path"]).relative_to(run).as_posix()
    manifest = dict(schema_version=2, role="ion_processor_geometry_figure_sources", comparison_request=request_document, implementation_sources=_implementation_sources(),
                    producer=file_record(Path(__file__)), focus_producer=file_record(Path(beam_focus_diagnostics.__file__)),
                    focus_methods=focus["metadata"],
                    time_focus_methods=time_focus["metadata"] if time_focus is not None else None,
                    aperture_methods=aperture["metadata"] if aperture is not None else None,
                    aperture_producer=file_record(Path(aperture_acceptance_diagnostics.__file__)) if aperture is not None else None,
                    cases=[dict(label=c["label"], run=c["run"], source_manifest=file_record(Path(c["run"])/"run_manifest.json"), source_records=c["source_records"]) for c in cases],
                    execution_evidence=execution_evidence, reference_case_id=comparison["reference_case_id"],
                    frame=cases[0]["config"]["coordinate_transform"],
                    formats=list(dict.fromkeys(row["format"] for row in figure_exports)),
                    png_dpi=next(row["savefig_dpi"] for row in figure_exports if row["format"]=="png"),
                    figures=list(rendered), figure_exports=figure_exports, **visual,
                    units=dict(position="mm", velocity="mm/us", angle="degree", energy="eV", time="instrument us; centered time figure ns"),
                    metrics="Population SD (ddof=0); centered population covariance; RMS projected emittance; no Gaussian/FWHM inference",
                    category_styles=[dict(case=c["label"], color=COLORS[i], marker=MARKERS[i], linestyle=LINESTYLES[i]) for i, c in enumerate(cases)],
                    transformations="No particle smoothing, cropping, random selection, outlier removal or extrapolation. Geometry auxiliary views use explicitly declared shared close-up crops. Planes reuse existing bounded first -z crossings; z=0 uses measured events. Histograms use own exits; tables include all/own/common cohorts.",
                    missing_policy="Lost and unavailable crossing states retained with ID/reason; empty cohort metrics null")
    (output/"figure_manifest.json").write_text(json.dumps(manifest, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    (run/"summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return summary


def _implementation_sources():
    from msplatform.results import ip_recorded_case, ip_geometry_comparison as table_codec
    from msplatform.analysis import ip_spatial_crossings, ip_extraction_comparison
    from msplatform.components.ion_processor import native_geometry
    from msplatform.inputs import ip_geometry_comparison
    return {name: file_record(Path(module.__file__)) for name, module in (
        ("criteria", science), ("rendering", figures), ("evidence", evidence),
        ("record_decoder", ip_recorded_case), ("crossings", ip_spatial_crossings),
        ("population", ip_extraction_comparison), ("physical_authority", native_geometry),
        ("sections", section_geometry), ("request", ip_geometry_comparison),
        ("table_codec", table_codec))}
