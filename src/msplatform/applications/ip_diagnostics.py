"""Publish IP diagnostics from authenticated recorded observations."""
from __future__ import annotations
from contextlib import ExitStack, contextmanager
import json
import csv
import math
from pathlib import Path
from typing import Any
import numpy as np
from matplotlib import pyplot as plt
from msplatform.analysis.ip_diagnostics import (CLASSIFICATION_SEMANTICS, analyze_observations, census, cooling_statistics, pulse_timing_context, build_figures, coordinate_axes)
from msplatform.analysis.ip_section_diagnostics import render_sections
from msplatform.applications.ip_post_extraction_diagnostics import export_post_extraction
from msplatform.components.ion_processor import observation_contracts, section_geometry
from msplatform.components.ion_processor.diagnostic_geometry import project_geometry, display_bounds
from msplatform.contracts.particle_state import load_component_particle_state_csv
from msplatform.io.file_identity import file_sha256
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.results.ip_continuation import native_data_directory, analysis_source_record
from msplatform.results.ip_particle_state import particle_state_path, read_particle_state, project_event_rows
from msplatform.results.ip_diagnostics import KIND, write_diagnostic_tables

PRODUCER_SOURCE_PATH = Path(__file__).resolve()
PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)

def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _csv(path: Path, required: set[str]) -> list[dict]:
    rows = list(iter_csv_rows(path, required))
    if not rows:
        raise ValueError(f"empty diagnostic input {path.name}")
    return rows


def export_sections(run: Path, output_directory: Path, snapshot_table: Path | None = None,
                    *, canonical_state: Path | None = None) -> None:
    """Admit typed current snapshots or an explicit read-only historical CSV."""
    from msplatform.io.manifest_records import file_record, guarded_input_records
    from msplatform.results.ip_diagnostics import open_ip_diagnostic_table
    run = Path(run).resolve()
    output = Path(output_directory).resolve()
    canonical = particle_state_path(run) if canonical_state is None else Path(canonical_state).resolve()
    snapshot = Path(snapshot_table).resolve() if snapshot_table is not None else run / 'results/diagnostics_summary.json'
    sources = [run/'inputs/resolved_model.json', run/'inputs/diagnostics.json', canonical]
    records = [file_record(path) for path in [*sources, snapshot]]
    targets = [output/f'{role}.{extension}'
               for role in ('structure_sections', 'timed_clouds_sections', 'extraction_clouds_sections')
               for extension in ('png', 'svg', 'metadata.json')]
    with ExitStack() as stack:
        stack.enter_context(guarded_input_records(records, output_paths=targets))
        for target in targets:
            if target.exists() or target.is_symlink():
                raise FileExistsError(str(target))
        config = _json(sources[0])
        states = read_particle_state(canonical, config=config)
        retained = {int(row['particle_id']) for row in states
                    if row['event'] == 'terminal' and row['terminal_reason'] != 'acceptance_surface'}
        if snapshot.name == 'diagnostics_summary.json':
            _, batches = stack.enter_context(open_ip_diagnostic_table(records[-1], 'snapshots', batch_size=65536))
            snapshots = [row for batch in batches for row in batch.to_pylist()]
            table = snapshot.parent/'diagnostic_snapshots.parquet'
            snapshot_hash = file_sha256(table).lower()
        elif snapshot_table is not None and snapshot.suffix == '.csv':
            snapshots = list(iter_csv_rows(snapshot, {'particle_id', 'snapshot', 'status'}))
            for row in snapshots:
                row['particle_id'] = int(row['particle_id'])
            table = snapshot
            snapshot_hash = records[-1]['sha256'].lower()
        else:
            raise ValueError('section diagnostics require typed summary or explicit historical CSV')
        render_sections(output, geometry=section_geometry, source_run=run, config=config, snapshots=snapshots, retained_ids=retained,
            source_records=[dict(path=record['path'], sha256=record['sha256'].lower()) for record in records[:-1]],
            snapshot_record=dict(path=str(table), sha256=snapshot_hash))


def _population_samples(run: Path, *, sample_record=None, historical_sample_record=None):
    """Select the supplied current or historical format before doing any rendering."""
    from msplatform.io.ip_sample_table import read_samples, require_sample_record

    if sample_record is not None and historical_sample_record is not None:
        raise ValueError("IP diagnostic sample authority must be unique")
    if sample_record is not None:
        record = require_sample_record(run, sample_record)
        return record, read_samples(record)
    if historical_sample_record is None:
        raise ValueError("IP diagnostics require a selected typed or explicit historical sample record")
    from msplatform.io.ip_sample_table import read_recorded_samples_csv
    from msplatform.io.manifest_records import record_path, validate_file_record

    path = (native_data_directory(run) / "samples.csv").resolve(strict=True)
    record = validate_file_record(historical_sample_record, "IP historical diagnostic samples")
    if record_path(record, base_dir=run) != path:
        raise ValueError("IP historical diagnostic sample authority is not the selected recording")
    record = {**record, "path": str(path)}
    return record, read_recorded_samples_csv(record)


def prepare_data(run: Path, *, canonical_state: Path | None = None, observation=None,
                 sample_record=None, historical_sample_record=None) -> dict[str, Any]:
    """Resolve frozen observations and pass their validated data to the IP kernel."""
    if observation is None:
        observation = _population_samples(run, sample_record=sample_record, historical_sample_record=historical_sample_record)
    elif sample_record is not None or historical_sample_record is not None:
        raise ValueError("IP diagnostic sample authority must be unique")
    c = _json(run / "inputs/resolved_model.json")
    contract = _json(run / "inputs/diagnostics.json")
    observation_contracts.validate_diagnostics_config(contract)
    state_path = particle_state_path(run) if canonical_state is None else Path(canonical_state)
    canonical = read_particle_state(state_path, config=c)
    events = project_event_rows(canonical, c)
    _, samples = observation
    admitted = None
    mothers = None
    paths = []
    if "injected_source" in c:
        weight_path = run / "inputs/injected_states.csv"
        mother_path = run / "inputs/upstream_mother_census.json"
        admitted = load_component_particle_state_csv(weight_path).rows
        mothers = _json(mother_path)["mother_particle_ids"]
        paths = [weight_path, mother_path]
    return analyze_observations(c, contract, canonical, events, samples, admitted=admitted,
                                upstream_mother_ids=mothers, census_source_paths=paths)


def export_recorded_diagnostics(run: Path, output_directory: Path | None = None, *,
                                canonical_state: Path | None = None, historical_sample_record: dict) -> dict:
    """Read the explicit manifest-bound historical wire, without a current fallback."""
    return export_diagnostics(run, output_directory, canonical_state=canonical_state,
                              historical_sample_record=historical_sample_record)


def export_diagnostics(run: Path, output_directory: Path | None = None, *,
                       canonical_state: Path | None = None, sample_record: dict | None = None,
                       historical_sample_record: dict | None = None) -> dict:
    """Render one selected observation source using the common population calculation."""
    run = run.resolve()
    observation = _population_samples(run, sample_record=sample_record, historical_sample_record=historical_sample_record)
    data = prepare_data(run, canonical_state=canonical_state, observation=observation)
    results = run / "results" if output_directory is None else Path(output_directory).resolve()
    roles = ("structure_sections", "timed_clouds_sections", "extraction_clouds_sections",
             "stage_phase_space", "cooling_stage_energy", "population_evolution", "post_extraction_packet")
    # Check the whole publication before the first typed table is written.
    # Later section/packet writers must not discover a collision after partial output.
    from msplatform.io.manifest_records import file_record
    from msplatform.results.ip_diagnostics import TABLES as diagnostic_tables
    from msplatform.results.ip_post_extraction import TABLES as packet_tables
    names = {f"{role}.{extension}" for role in roles
             for extension in ("png", "svg", "metadata.json", "png.tmp", "svg.tmp")}
    names.update(("diagnostics_summary.json", "cooling_distributions.json", "post_extraction_statistics.json"))
    names.update(f"diagnostic_{name}.{extension}" for name in (*diagnostic_tables, "losses")
                 for extension in ("parquet", "csv"))
    names.update(f"post_extraction_{name}.{extension}" for name in packet_tables
                 for extension in ("parquet", "csv"))
    if any((results/name).exists() or (results/name).is_symlink() for name in names):
        raise FileExistsError("diagnostics require a fresh run output; refusing evidence overwrite")
    results.mkdir(parents=True, exist_ok=True)
    snapshots, census_rows = [], []
    maximum_used_gap = 0.0
    for label, time in data["snapshots"]:
        _, rows = census(data,time)
        snapshots.extend(dict(snapshot=label,**row) for row in rows)
    interval = data["contract"]["evolution_interval_us"]
    last = data["config"]["baseline"]["schedule"]["terminal_us"]
    times = sorted({*(float(t) for t in np.arange(0,last,interval)), last, *(time for _,time in data["snapshots"])})
    for time in times:
        counts,states = census(data,time)
        maximum_used_gap = max(maximum_used_gap, max((row["bracket_gap_us"] or 0 for row in states if row["status"] == "alive"), default=0))
        census_rows.append(counts)
    losses = [dict(particle_id=particle,**row) for particle,row in sorted(data["terminals"].items()) if row["reason"] != "acceptance_surface"]
    tables, table_context = write_diagnostic_tables(results,
        dict(snapshots=snapshots, census=census_rows), data)
    summary = dict(schema_version=2, kind=KIND, role="ion_processor_diagnostics_summary",
        source_particle_count=len(data["sources"]), tables=tables, table_context=table_context)
    summary_path = results/"diagnostics_summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    (results / "cooling_distributions.json").write_text(json.dumps(cooling_statistics(data,snapshots),indent=2,allow_nan=False)+"\n",encoding="utf-8")
    context_path=run/"inputs/source_context.json"
    if context_path.is_file():
        context=_json(context_path)
        git=dict(sha=context.get("git_sha",context.get("sha","unavailable")),worktree=context.get("worktree_porcelain",context.get("worktree","unavailable")),source="frozen inputs/source_context.json",source_sha256=file_sha256(context_path))
    else:
        git = dict(sha="unavailable", worktree="unavailable", source="frozen source context absent")
    source_paths = [run/relative for relative in ("inputs/resolved_model.json","inputs/diagnostics.json")]
    source_paths.append(particle_state_path(run) if canonical_state is None else Path(canonical_state))
    source_paths.extend(data["census_source_paths"])
    if context_path.is_file():
        source_paths.append(context_path)
    canonical_record = analysis_source_record(run, source_paths[2])
    displayed_cohort = dict(particle_state=canonical_record, event="source", order="ascending_particle_id")
    bounds = display_bounds(data)
    bounds["display_axes"] = coordinate_axes(data)
    metadata = dict(schema_version=2, role="ion_processor_diagnostic_figure", source_run=str(run), source_profile=data["config"].get("source_profile"), source_particle_count=len(data["sources"]), displayed_cohort=displayed_cohort, source_records=[*[analysis_source_record(run,path) for path in source_paths[:2]], canonical_record, observation[0],
        *[analysis_source_record(run,path) for path in source_paths[3:]]], git=git, code_sha256=PRODUCER_SOURCE_SHA256, code_source_path=str(PRODUCER_SOURCE_PATH), frame_id=data["config"].get("coordinate_transform", {}).get("to_frame_id",data["config"]["baseline"]["clock"]["frame_id"]), coordinate_transform=data["config"].get("coordinate_transform"), sigma_csv_compatibility="new frames use sigma_slow_mm/lp_sigma_slow_mm with explicit sigma_axis; sigma_x aliases exist only for legacy local-axis runs", units=dict(position="mm",velocity="mm/us in CSV; m/s phase-space display",time="instrument absolute us",energy="eV"), selection="full-range views preserve all source IDs; explicitly conditional LP zoom and per-stage alive energy details accompany full-cohort views; no KDE, smoothing, fitting or subsampling", display_bounds=bounds, interpolation="display only; linear between adjacent recorded positions/velocities within frozen bracket limit; energy recomputed from interpolated velocity", maximum_used_interpolation_gap_us=maximum_used_gap, pulse_timing=pulse_timing_context(data), snapshot_census=[dict(label=label,**census(data,time)[0]) for label,time in data["snapshots"]], lp_conditioning="alive with guide_length+hp_length < slow_coordinate < guide_length+hp_length+lp_length; slow=project y for transformed runs, local x for legacy; no detector-outcome selection; global sigma includes HP-retained ions", geometry_provenance="statistical panels contain no projected electrode boxes; separate section panels consume frozen CSG solids/cutouts and declare any projected E9 footprints explicitly", geometry_sha256=file_sha256(run/"inputs/resolved_model.json"), display_claim="all recorded trajectories and bounded display interpolation, not every integration step; lost/extracted points are last positions, never alive clouds", uncertainty="none; N10 exploration or N100 functional only", numerical_or_GUI_qualification=False)
    if sample_record is not None:
        metadata["units"]["velocity"] = "mm/us in sampled trajectory; m/s phase-space display"
    metadata.update(classification_semantics=CLASSIFICATION_SEMANTICS,
                    census_weighting="relative" if data["census_weights"] is not None else "unit",
                    moment_weighting="unit; relative weights currently affect census and efficiency only")
    if "injected_source" in data["config"]:
        metadata.update(initial_state_semantics="actual IP admission, not original particle birth",
            population_scope="IP-admitted cohort; original upstream mother fates remain in frozen inputs and component export",
            upstream_mother_particle_count=data["config"]["injected_source"]["mother_particle_count"],
            uncertainty="single upstream cohort; no statistical or numerical qualification")
    figures = build_figures(data,snapshots,census_rows,projection=project_geometry(data["config"]),bounds=bounds,include_projected_geometry=False)
    output_roles = []
    figure_records = []
    for role,figure in figures.items():
        outputs = []
        for extension in ("png","svg"):
            path = results / f"{role}.{extension}"
            if path.exists():
                raise FileExistsError("refuse to overwrite published diagnostic figure")
            temporary = path.with_suffix(path.suffix+".tmp")
            figure.savefig(temporary,format=extension,dpi=data["contract"]["png_dpi"],facecolor="white")
            temporary.replace(path)
            outputs.append(dict(path=str(path),sha256=file_sha256(path),format=extension))
        figure_records.append(dict(figure_role=role, size_inches=list(figure.get_size_inches()),
                                   dpi=data["contract"]["png_dpi"], outputs=outputs))
        plt.close(figure)
        output_roles.append(role)
    # Mandatory default panels consume the just-written common snapshot table
    # and this run's actual events/samples. No task wrapper or fixed timestamp.
    export_sections(run, results, snapshot_table=summary_path, canonical_state=canonical_state)
    sample_options = {}
    if sample_record is not None:
        sample_options["sample_record"] = observation[0]
    elif historical_sample_record is not None:
        sample_options["historical_sample_record"] = observation[0]
    packet_statistics = export_post_extraction(run, results, canonical_state=canonical_state,
        mother_particle_ids=data["exit_efficiencies"]["full_chain"]["mother_particle_ids"], **sample_options)
    for role in ("structure_sections", "timed_clouds_sections", "extraction_clouds_sections", "post_extraction_packet"):
        for extension in ("png", "svg", "metadata.json"):
            if not (results / f"{role}.{extension}").is_file():
                raise ValueError(f"mandatory default diagnostic output missing: {role}.{extension}")
        output_roles.append(role)
    packet_status = packet_statistics.get("packet_status", packet_statistics.get("status"))
    if not isinstance(packet_status, str) or not packet_status:
        raise ValueError("post-extraction diagnostics must declare meaningful availability status")
    for filename in ("post_extraction_plane_states.parquet", "post_extraction_common_time_states.parquet"):
        if not (results / filename).is_file():
            raise ValueError(f"required post-extraction table missing: {filename}")
    summary.update(post_extraction_status=packet_status,figure_roles=output_roles,all_recorded_particle_ids=True,snapshot_count=len(data["snapshots"]),census_rows=len(census_rows),loss_count=len(losses),qualification="diagnostic_only_no_physics_or_GUI_pass",maximum_used_interpolation_gap_us=metadata["maximum_used_interpolation_gap_us"])
    summary.update(classification_semantics=CLASSIFICATION_SEMANTICS, exit_efficiencies=data["exit_efficiencies"])
    summary_path.write_text(json.dumps(summary, indent=2)+"\n", encoding="utf-8")
    efficiency_summary = file_record(summary_path, "required_evidence", recorded_path=summary_path.name)
    for figure_record in figure_records:
        role = figure_record["figure_role"]
        figure_metadata = {**metadata, **figure_record, "efficiency_summary": efficiency_summary}
        (results/f"{role}.metadata.json").write_text(
            json.dumps(figure_metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return summary


def _force_table(path: Path, fields: tuple[str, ...] | None = None):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if fields is not None and tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"unsupported force audit columns: {path.name}")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"malformed CSV row: {path.name}")
            yield row


def prepare_recorded_force_budget(run: Path) -> dict:
    """Admit exact native force audit observations before pure computation."""
    from msplatform.analysis.ip_extraction_force_budget import prepare_force_budget
    from msplatform.components.ion_processor.force_geometry import extraction_surfaces
    from msplatform.contracts.ip_force_protocol import STEP_COLUMNS, IMPULSE_COLUMNS
    from msplatform.io.manifest_records import file_record, guarded_input_records
    run = Path(run).resolve()
    native = native_data_directory(run)
    paths = [run/'inputs/resolved_model.json', *(native/name for name in
        ('events.csv', 'extraction_steps.csv', 'extraction_impulses.csv'))]
    for path in paths:
        if not path.is_file():
            raise FileNotFoundError(f'required extraction force audit input missing: {path}')
    with guarded_input_records([file_record(path) for path in paths]):
        config = _json(paths[0])
        return prepare_force_budget(list(_force_table(paths[1])), list(_force_table(paths[2], STEP_COLUMNS)),
            list(_force_table(paths[3], IMPULSE_COLUMNS)), source_count=config["source"]["particle_count"],
            surfaces=extraction_surfaces(config), window_start_us=config["native_timing"]["primary_quench_us"],
            mass_amu=config["source"]["species"]["mass_amu"], charge_state=config["source"]["species"]["charge_state"],
            frame_id=config["coordinate_transform"]["to_frame_id"],
            source_records=[analysis_source_record(run, path) for path in paths])


def prepare_current_force_budget(run: Path, *, config_record: dict, event_record: dict,
                                 step_record: dict, impulse_record: dict) -> dict:
    """Compute from explicit current typed authorities; never select a legacy file."""
    from msplatform.analysis.ip_extraction_force_budget import prepare_force_budget
    from msplatform.components.ion_processor.force_geometry import extraction_surfaces
    from msplatform.io.ip_force_observations import read_force_observations, require_force_observation_record
    from msplatform.io.manifest_records import guarded_input_records, validate_file_record
    from msplatform.results.ip_particle_state import FORMAT

    run = Path(run).resolve(strict=True)

    def bind(record, relative, label):
        record = validate_file_record(record, label)
        supplied = Path(record["path"])
        if not supplied.is_absolute():
            supplied = run / supplied
        expected = run / relative
        if supplied != expected or supplied.resolve() != expected:
            raise ValueError(f"{label} must be its own run's declared input")
        return {**record, "path": str(expected)}

    config_ref = bind(config_record, "inputs/resolved_model.json", "IP force model")
    event_ref = bind(event_record, "results/particle_state.parquet", "IP force events")
    step_ref = require_force_observation_record(run, "steps", step_record)
    impulse_ref = require_force_observation_record(run, "impulses", impulse_record)
    refs = (config_ref, event_ref, step_ref, impulse_ref)
    if event_ref.get("format") != FORMAT:
        raise ValueError("IP force events require the canonical typed format")
    with guarded_input_records(refs):
        config = _json(Path(config_ref["path"]))
        if config.get("particle_state_format") != FORMAT:
            raise ValueError("IP force model must declare typed events")
        # A force audit requires the frozen project transform. The canonical
        # table already holds project velocities in m/s; do not round-trip units.
        frame_id = config["coordinate_transform"]["to_frame_id"]
        states = read_particle_state(Path(event_ref["path"]), config=config)
        events = (dict(particle_id=row["particle_id"], event=row["event"], reason=row["terminal_reason"],
                       t_us=row["time_us"], x_mm=row["transverse_x_mm"], y_mm=row["transverse_y_mm"],
                       z_mm=row["axial_z_mm"], vx_m_s=row["velocity_x_m_s"], vy_m_s=row["velocity_y_m_s"],
                       vz_m_s=row["velocity_axial_m_s"]) for row in states)
        return prepare_force_budget(
            events, read_force_observations(run, "steps", step_ref),
            read_force_observations(run, "impulses", impulse_ref),
            source_count=config["source"]["particle_count"], surfaces=extraction_surfaces(config),
            window_start_us=config["native_timing"]["primary_quench_us"],
            mass_amu=config["source"]["species"]["mass_amu"], charge_state=config["source"]["species"]["charge_state"],
            frame_id=frame_id, source_records=[{**ref, "path": Path(ref["path"]).relative_to(run).as_posix()}
                                               for ref in refs], canonical_events=True,
        )


def export_force_budget(run: Path, *, output_directory: Path | None = None) -> dict:
    """Write a fresh force-budget directory; missing inputs and existing evidence fail closed.

    No old-run auto-discovery, solver call, velocity update or residual normalization.
    Caller owns terminal publication and must include these outputs in its run manifest.
    A separate analysis run may explicitly own output_directory while the source
    run remains immutable; source consumption verification belongs to that caller.
    """
    return _export_force_budget(run, output_directory, prepare_recorded_force_budget, current=False)


def export_current_force_budget(run: Path, *, config_record: dict, event_record: dict, step_record: dict,
                                impulse_record: dict, output_directory: Path | None = None) -> dict:
    """Write a fresh v3 report from explicitly admitted typed observation records."""
    return _export_force_budget(
        run, output_directory,
        lambda source: prepare_current_force_budget(
            source, config_record=config_record, event_record=event_record,
            step_record=step_record, impulse_record=impulse_record,
        ),
        current=True,
    )


def _export_force_budget(run, output_directory, prepare, *, current):
    from msplatform.analysis.ip_extraction_force_budget import PRODUCER_SHA256, PRODUCER_SOURCE_PATH
    from msplatform.results.ip_force_budget import (
        EVENT_ORDINAL_POLICY, ROLE, write_current_force_budget_tables, write_force_budget_tables,
    )
    from msplatform.visualization.ip_extraction_force_budget import build_force_budget_figure
    run = Path(run).resolve()
    output = Path(output_directory).resolve() if output_directory is not None else run/"results/extraction_force_budget"
    if output.exists():
        raise FileExistsError("force audit requires fresh evidence output")
    data = prepare(run)
    output.mkdir(parents=True)
    if current:
        tables = write_current_force_budget_tables(output, data)
        source_provenance = dict(event_ordinal_policy=EVENT_ORDINAL_POLICY)
        producer_path = "msplatform/analysis/ip_extraction_force_budget.py"
    else:
        tables = write_force_budget_tables(output, data)
        source_provenance = dict(source_run=str(run))
        producer_path = str(PRODUCER_SOURCE_PATH)
    metadata = dict(schema_version=3 if current else 2, tables=tables, role=ROLE, **source_provenance,
                    source_particle_count=data["source_count"], available_particle_count=data["covariance"]["count"],
                    audit_window_start_us=data["audit_window_start_us"],
                    frame_id=data["frame_id"], source_records=data["source_records"], producer_sha256=PRODUCER_SHA256, producer_source_path=producer_path,
                    surfaces=data["surfaces"], covariance=data["covariance"], spatial_covariance=data["spatial_covariance"],
                    phase_space=data["phase_space"],
                    units=dict(velocity="m/s", position="mm", time="absolute instrument us", covariance="m2/s2"),
                    electric_conversion="charge_to_mass_c_per_kg * 1e-3 * integral[E(V/mm)*dt(us)] -> m/s",
                    electric_identity="actual=end_pre-start_post; collision=end_post-end_pre; field_residual=actual-sum15; no normalization",
                    spatial_approximation="Electric impulses and residuals split uniformly by recorded chord/time fraction across derived slab planes. Collision jumps belong to endpoint slab. No intra-step force localization claim; whole-window sums unchanged.",
                    endpoint_policy="Audit last post-HS1 callback is actual, including the terminal callback. extraction_exit is an interpolated event at a different time; its delta is reported, never forced to match.",
                    window_scope="The final accepted integrator step may extend beyond the interpolated exit plane/time. Entire raw accepted steps are audited; no claim that every final-step impulse occurred upstream of the exit plane. A zero-duration first anchor retains its actual HS1 jump; its start_post/end_pre fields both denote pre-HS1 velocity.",
                    quadrature="Signed five-node minus three-node Simpson difference is an error indicator, not a proven bound; direct reconstruction errors are node-wise max component errors.",
                    response="Unweighted basis integrals give fixed-realized-path d(delta_v)/dV only; no voltage division, trajectory feedback or counterfactual flight.",
                    statistical_scope="All source IDs retained; covariance uses all audit-available IDs (including later losses), ddof=0. No outlier removal, fitting, smoothing or rescaling.",
                    variance_growth="The variance_terms table sums diagonal variance plus twice each unordered cross covariance; excluding initial-initial yields Var(actual_last)-Var(audit_start). Cross terms can be negative; electrode sigma alone is not a causal ranking.",
                    claim="Attribution along realized trajectories; not an independent field-integrator or counterfactual geometry qualification.")
    (output/"budget.json").write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    figure = build_force_budget_figure(data)
    for extension in ("png", "svg"):
        figure.savefig(output/f"impulse_phase_space.{extension}", format=extension, dpi=180, facecolor="white")
    figure.clear()
    return metadata


def source_context(run: Path) -> dict[str, Any]:
    """Read frozen repository context, or explicitly report it unavailable."""
    path = run/"inputs/source_context.json"
    if path.exists():
        value = json.loads(path.read_text(encoding="utf-8"))
        if "git_sha" not in value or "worktree_dirty" not in value:
            raise ValueError("frozen source_context lacks Git identity fields")
        if value["git_sha"] == "unavailable" or value.get("worktree_porcelain") == "unavailable":
            return {**value, "frozen_worktree_dirty": value["worktree_dirty"], "worktree_dirty": None,
                    "origin": "frozen_inputs_source_context",
                    "available": bool(value["git_sha"]) and value["git_sha"] != "unavailable"}
        return {**value, "origin": "frozen_inputs_source_context", "available": bool(value["git_sha"])}
    return {"origin": "frozen_context_unavailable", "available": False, "git_sha": None,
            "worktree_dirty": None, "unavailable_reason": "no frozen source context"}


@contextmanager
def _hold_verified_field_renderer(package):
    """Admit one normal renderer import under a closed, already selected package."""
    import sys

    from msplatform.execution.inputs import guard_frozen_python_package
    from msplatform import visualization

    name = "msplatform.visualization.ip_field_diagnostics"
    if not sys.dont_write_bytecode or name in sys.modules:
        raise ValueError("IP field renderer requires its fresh no-bytecode worker")
    relative = Path("msplatform/visualization/ip_field_diagnostics.py")
    with guard_frozen_python_package(package) as (roots, records):
        paths = {Path(root) / relative for root in roots}
        candidates = [record for record in records if Path(record["path"]) in paths]
        if len(candidates) != 1:
            raise ValueError("IP field renderer is not unique in the verified Python package")
        record, = candidates
        declared = Path(record["path"])
        if tuple(Path(root).resolve(strict=True) for root in visualization.__path__) != (declared.parent,):
            raise ValueError("IP field renderer import escaped its verified Python package")
        from msplatform.visualization import ip_field_diagnostics as renderer
        if (renderer.__spec__ is None or renderer.__spec__.origin is None
                or Path(renderer.__spec__.origin).resolve(strict=True) != declared):
            raise ValueError("IP field renderer actual origin differs")
        yield renderer, dict(actual_source_path=str(declared), actual_source_sha256=record["sha256"],
                             actual_source_capture="frozen_verified_import")


def producer_identity(run: Path, *, verified_renderer=None) -> dict[str, Any]:
    """Separate actually imported producer identity from its frozen run copy."""
    from msplatform.analysis.ip_field_diagnostics import PRODUCER_SOURCE_PATH as science_path, PRODUCER_SOURCE_SHA256 as science_sha
    relative = Path("inputs/code/src/msplatform/analysis/ip_field_diagnostics.py")
    frozen = run/relative
    frozen_hash = file_sha256(frozen) if frozen.is_file() else None
    available = None
    if verified_renderer is None:
        from msplatform.visualization import ip_field_diagnostics as visualization
        available = Path(visualization.__file__).resolve(strict=True)
        verified_renderer = dict(actual_source_path=None, actual_source_sha256=None,
                                 actual_source_capture="not_verified")
    visual_relative=Path('inputs/code/src/msplatform/visualization/ip_field_diagnostics.py')
    visual_frozen=run/visual_relative
    visual_hash=file_sha256(visual_frozen) if visual_frozen.is_file() else None
    visual_identity = dict(
        verified_renderer, frozen_source_path=visual_relative.as_posix(),
        frozen_source_sha256=visual_hash,
        matches_frozen=(visual_hash == verified_renderer["actual_source_sha256"]
                        if visual_hash is not None and available is None else None),
    )
    if available is not None:
        digest = file_sha256(available)
        visual_identity.update(available_source_path=str(available), available_source_sha256=digest,
                               available_matches_frozen=visual_hash == digest if visual_hash is not None else None)
    projection_relative=Path('inputs/code/src/msplatform/applications/ip_diagnostics.py')
    projection_frozen=run/projection_relative
    projection_hash=file_sha256(projection_frozen) if projection_frozen.is_file() else None
    return {"actual_source_path": str(science_path), "actual_source_sha256": science_sha,
            "actual_source_capture": "module_import", "frozen_source_path": relative.as_posix(),
            "frozen_source_sha256": frozen_hash,
            "matches_frozen": frozen_hash == science_sha if frozen_hash is not None else None,
            "visualization": visual_identity,
            "projection": dict(actual_source_path=str(PRODUCER_SOURCE_PATH),actual_source_sha256=PRODUCER_SOURCE_SHA256,
                actual_source_capture='module_import',frozen_source_path=projection_relative.as_posix(),
                frozen_source_sha256=projection_hash,matches_frozen=projection_hash == PRODUCER_SOURCE_SHA256 if projection_hash is not None else None)}



def read_field_samples(path: Path, config: dict) -> list[dict]:
    """Read exact native wire columns, then apply the pure scientific admission."""
    from msplatform.analysis.ip_field_diagnostics import NUMERIC_COLUMNS, parse_field_samples
    with path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        expected = {'stage_id', 'section_id', 'sample_kind', 'electrode', *NUMERIC_COLUMNS}
        if set(reader.fieldnames or []) != expected:
            raise ValueError('native field sample columns differ')
        raw = list(reader)
    return parse_field_samples(raw, config)



def project_field_rows(rows: list[dict], config: dict) -> list[dict]:
    """Rotate native sample positions and E vectors; potential/time/mask are scalars."""
    from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector
    transformed = []
    for row in rows:
        xyz = to_project_position(config, [row[key] for key in ("x_mm", "y_mm", "z_mm")])
        field = to_project_vector(config, [row[key] for key in ("ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")])
        transformed.append({**row, **dict(zip(("x_mm", "y_mm", "z_mm"), xyz)),
                            **dict(zip(("ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm"), field))})
    return transformed


def _field_section_parts(electrode: dict, x_mm: float) -> list[tuple[str, tuple]]:
    """Return shared CSG sections in local (y,z), preserving actual polygons."""
    from msplatform.components.ion_processor.section_geometry import parts
    result = []
    for kind,p in parts(electrode,"cross",x_mm,0):
        if kind == "rect":
            result.append((kind,(-p[3],-p[2],-p[1],-p[0])))
        elif kind == "circle":
            result.append((kind,(-p[1],-p[0],p[2])))
        else:
            result.append((kind,tuple((-v,-h) for h,v in p)))
    return result



def resolve_field_outlines(projection: dict, x_mm: float, transform_config: dict | None = None) -> list[dict]:
    """Resolve existing Component CSG/coordinate facts before rendering."""
    from msplatform.components.ion_processor.coordinates import to_project_position
    from msplatform.components.ion_processor.section_geometry import section_centroid
    outlines=[]
    for electrode in projection['electrodes']:
        for kind,p in _field_section_parts(electrode,x_mm):
            if kind == 'rect':
                y0,z0,y1,z1=p
                if transform_config is not None:
                    corners=[to_project_position(transform_config,(x_mm,y,z)) for y,z in ((y0,z0),(y1,z1))]
                    y0,y1=sorted(point[2] for point in corners)
                    z0,z1=sorted(point[0] for point in corners)
                p=(y0,z0,y1,z1)
                center=((y0+y1)/2,(z0+z1)/2)
            elif kind == 'circle':
                center=p[:2]
                if transform_config is not None:
                    position=to_project_position(transform_config,(x_mm,*center))
                    center=(position[2],position[0])
                p=(*center,p[2])
            else:
                vertices=p
                if transform_config is not None:
                    vertices=[to_project_position(transform_config,(x_mm,y,z)) for y,z in vertices]
                    vertices=[(point[2],point[0]) for point in vertices]
                p=vertices
                center=section_centroid('polygon',vertices)
            outlines.append(dict(kind=kind,points=p,center=center,electrode_id=electrode['electrode_id']))
    return outlines

def _field_diagnostic_output(run: Path, output_directory: Path | None) -> Path:
    output = run/"results" if output_directory is None else Path(output_directory).resolve()
    if (output/"field_diagnostics.json").exists() or (output/"field_diagnostics.json").is_symlink():
        raise FileExistsError("native field diagnostics already exported; use a new run")
    return output


def export_field_diagnostics(run: Path, output_directory: Path | None = None) -> dict[str, Any]:
    """Read an explicit historical CSV observation and retain the v1 derivative."""
    from msplatform.results.ip_continuation import native_field_sample_path

    c = json.loads((run/"inputs/resolved_model.json").read_text(encoding="utf-8"))
    config = c["field_diagnostics"]
    observation_contracts.validate_field_diagnostics_config(config)
    output = _field_diagnostic_output(run, output_directory)
    source = native_field_sample_path(run)
    rows = read_field_samples(source, config)
    return _render_field_diagnostics(run, output, c, rows, {
        "schema_version": 1,
        "raw_samples_sha256": analysis_source_record(run, source)["sha256"],
        "resolved_config_sha256": file_sha256(run/"inputs/resolved_model.json"),
    })


def export_current_field_diagnostics(run: Path, *, observation_receipt, resolved_model,
                                     output_directory: Path | None = None,
                                     observation_owner: Path | None = None, owner_manifest=None,
                                     analysis_code_inventory=None) -> dict[str, Any]:
    """Render the canonical local field evidence already admitted by the caller."""
    from msplatform.io.manifest_records import validate_file_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.ip_field_diagnostics import (
        LOCAL, OBSERVATION_NAME, open_native_field_observations, open_published_native_field_observations,
    )

    run = Path(run).resolve(strict=True)
    output = _field_diagnostic_output(run, output_directory)
    owner = run if observation_owner is None else Path(observation_owner).resolve(strict=True)
    receipt = dict(validate_file_record(observation_receipt, "IP bound field observation receipt"))
    model = dict(validate_file_record(resolved_model, "IP bound resolved field model"))
    if (Path(receipt["path"]) != owner/"results"/OBSERVATION_NAME
            or Path(model["path"]) != owner/"inputs/resolved_model.json"):
        raise ValueError("IP field observations and model must belong to their exact declared owner")

    portable = owner == run and output.is_relative_to(run)
    links = {"record_base": "owning_run" if portable else "explicit_owner_manifest",
             **{key: dict(record, path=Path(record["path"]).relative_to(owner).as_posix()) if portable else record
                for key, record in (("receipt", receipt), ("resolved_model", model))}}
    with ExitStack() as held:
        if portable:
            _, batches = held.enter_context(
                open_native_field_observations(receipt, resolved_model=model, table=LOCAL, batch_size=32768))
        else:
            if owner_manifest is None:
                raise ValueError("external IP field derivatives require their exact published owner manifest")
            manifest = dict(validate_file_record(owner_manifest, "IP field observation owner manifest"))
            if Path(manifest["path"]) != owner / "run_manifest.json":
                raise ValueError("IP field observation owner must be its exact published run")
            selection, _, _, batches = held.enter_context(open_published_native_field_observations(
                manifest, observation_receipt=receipt, resolved_model=model))
            links["owner_manifest"] = selection["owner_manifest"]
        c = load_json_object(Path(model["path"]))
        observation_contracts.validate_field_diagnostics_config(c["field_diagnostics"])
        observed = load_json_object(Path(receipt["path"]))
        rows = [row for batch in batches for row in batch.to_pylist()]
    provenance = {
        "schema_version": 2, "native_observations": links,
        "local_samples_sha256": observed["tables"][LOCAL]["file"]["sha256"],
        "resolved_config_sha256": model["sha256"],
    }
    if analysis_code_inventory is None:
        return _render_field_diagnostics(run, output, c, rows, provenance)
    with _hold_verified_field_renderer(analysis_code_inventory) as (renderer, identity):
        return _render_field_diagnostics(run, output, c, rows, provenance, renderer=renderer,
                                         verified_renderer=identity)


def _render_field_diagnostics(run, output, c, rows, provenance, *, renderer=None, verified_renderer=None):
    from msplatform.analysis.ip_field_diagnostics import fit_transverse_quadratic
    if renderer is None:
        from msplatform.visualization import ip_field_diagnostics as renderer
    build_line_figure = renderer.build_line_figure
    build_transfer_line_figure = renderer.build_transfer_line_figure
    build_section_figure = renderer.build_section_figure
    from msplatform.components.ion_processor.coordinates import transform_from_config, to_project_vector

    config = c["field_diagnostics"]
    historical = provenance["schema_version"] == 1
    metadata_path = output/"field_diagnostics.json"
    output.mkdir(parents=True, exist_ok=True)
    fits = []
    rf_stages = {r["stage_id"] for r in config["stages"] if r["component"] == "rf_only_peak"}
    components = {stage["stage_id"]: stage["component"] for stage in config["stages"]}
    component_limits, arrow_scales = {}, {}
    for component in set(components.values()):
        subset = [r for r in rows if r["sample_kind"] == "cross_section" and not r["electrode"] and components[r["stage_id"]] == component]
        maximum = max((abs(r["potential_v"]) for r in subset), default=0)
        component_limits[component] = maximum if maximum > 0 else 1.0
        field_max = max((math.hypot(r["ey_v_per_mm"], r["ez_v_per_mm"]) for r in subset), default=0)
        arrow_scales[component] = field_max if field_max > 0 else 1.0
    outputs = []
    plot_rows, plot_config = rows, config
    if "coordinate_transform" in c:
        plot_rows = project_field_rows(rows, c)
        plot_config = {**config, "_project_coordinates": True}
        if historical:
            from msplatform.results.ip_field_diagnostics import write_project_field_samples
            project_samples = write_project_field_samples(output, plot_rows, transform_from_config(c).to_frame_id)
            outputs.append({'path': str((output/project_samples['file']['path']).relative_to(run))
                            if output.is_relative_to(run) else str(output/project_samples['file']['path']),
                            'sha256': project_samples['file']['sha256']})

    def save(figure: Any, name: str) -> None:
        from matplotlib import pyplot as plt
        for extension in ("png", "svg"):
            path = output/(name+"."+extension)
            figure.savefig(path, format=extension, dpi=config["dpi"], facecolor="white")
            outputs.append({"path": str(path.relative_to(run)) if path.is_relative_to(run) else str(path), "sha256": file_sha256(path)})
        plt.close(figure)

    transfer_lower=c["baseline"]["geometry"]["guide_length_mm"]
    transfer_upper=transfer_lower+c["baseline"]["geometry"]["hp_length_mm"]+15
    for kind in ("axial", "orthogonal"):
        figure, _ = build_line_figure(plot_rows, plot_config, kind)
        save(figure, "native-field__"+kind)
    if {"capture_dc", "transfer_dc"} <= {stage["stage_id"] for stage in config["stages"]}:
        figure, _ = build_transfer_line_figure(plot_rows, plot_config, (transfer_lower,transfer_upper))
        save(figure, "native-field__axial-transfer")
    scales = {}
    for stage in config["stages"]:
        stage_id = stage["stage_id"]
        group = [r for r in rows if r["stage_id"] == stage_id and r["sample_kind"] == "cross_section"]
        limit = component_limits[stage["component"]]
        scales[stage_id] = [-limit, limit]
        outlines={}
        for section in config['sections']:
            local_rows=[row for row in group if row['section_id']==section['section_id']]
            if not local_rows:
                raise ValueError('missing native cross section')
            local=local_rows[0]
            outlines[section['section_id']]=resolve_field_outlines(c['native_projection'],local['x_mm'],c if 'coordinate_transform' in c else None)
        figure, _ = build_section_figure(plot_rows, plot_config, outlines, stage_id, limit, arrow_scales[stage["component"]])
        save(figure, "native-field__"+stage_id)
        if stage_id in rf_stages:
            for section in config["sections"]:
                subset = [r for r in group if r["section_id"] == section["section_id"]]
                fits.append({"stage_id": stage_id, "section_id": section["section_id"],
                             **fit_transverse_quadratic(subset, config["fit_radius_scale"]*c["baseline"]["geometry"]["r0_mm"])})
    context = source_context(run)
    face_y = c["baseline"]["geometry"]["extraction_end_y_mm"]
    face_samples = [{key: row[key] for key in ("t_us","x_mm","y_mm","z_mm","potential_v","ey_v_per_mm","electrode")}
                    for row in rows if row["stage_id"] == "pulse_total" and row["sample_kind"] == "orthogonal"
                    and abs(row["y_mm"]-face_y) <= 1e-9]
    metadata = {**provenance, "role": "native_field_diagnostics", "run_id": run.name,
                "qualification": "native_PA_sampling_and_local_fit_not_convergence_or_performance",
                "git_sha": context["git_sha"], "worktree_dirty": context["worktree_dirty"],
                "source_context": context, "producer": producer_identity(run, verified_renderer=verified_renderer),
                "frame_id": transform_from_config(c).to_frame_id,
                "local_frame_id": c["baseline"]["clock"]["frame_id"],
                "raw_sample_frame_id": c["baseline"]["clock"]["frame_id"],
                "project_transform": c.get("coordinate_transform"),
                "plot_frame_id": transform_from_config(c).to_frame_id,
                "fit_coordinate_system": {"frame_id": c["baseline"]["clock"]["frame_id"],
                                          "variables": ["local_y_mm", "local_z_mm"],
                                          "project_basis_mapping": {"local_y": list(to_project_vector(c,(0,1,0))),
                                                                    "local_z": list(to_project_vector(c,(0,0,1)))},
                                          "coefficient_axis_mapping": {"linear_y_v_per_mm": "local_y",
                                                                       "linear_z_v_per_mm": "local_z",
                                                                       "curvature_yy_v_per_mm2": "local_y,local_y",
                                                                       "mixed_yz_v_per_mm2": "local_y,local_z",
                                                                       "curvature_zz_v_per_mm2": "local_z,local_z"},
                                          "coefficient_names_use_local_axes": True},
                "units": {"position": "mm", "time": "us", "potential": "V", "electric_field": "V/mm"},
                "sample_count": len(rows), "electrode_samples_masked": sum(r["electrode"] for r in rows),
                "native_field_identity": c["native_field"], "sampling_and_plot_config": config,
                "native_timing": c.get("native_timing", {"policy":"legacy_requested_quench", "scope":"historical frozen native query; no zero alignment retroactively applied"}),
                "field_units_conversion": "field_vc negative gradient V/GU divided by grid_mm; sign retained",
                "transformations": "nearest-node electrode mask; cross-section crop to configured radius scale; declared rigid position/vector transform for project plots/CSV; no smoothing/interpolation/extrapolation; unweighted quadratic vacuum fit in local_y-local_z circle",
                "color_comparison_groups": "shared limits across all stages with the same native field component: dc, rf_only_peak, total",
                "quiver_scales_v_per_mm": arrow_scales,
                "postpulse_measurement_face": {"frame_id": c["baseline"]["clock"]["frame_id"], "requested_local_y_mm": face_y, "requested_y_mm": face_y,
                                               "status": "exact_raw_samples" if face_samples else "not_sampled_no_interpolation",
                                               "samples": face_samples},
                "transfer_viewport": {"axis": "project_y" if "coordinate_transform" in c else "local_x", "stages": ["capture_dc","transfer_dc"],
                                      "x_min_mm": transfer_lower,
                                      "x_max_mm": transfer_upper,
                                      "display_only": True, "potential_rebased": False},
                "fits": fits, "symmetric_color_limits_v": scales, "outputs": outputs}
    if historical and 'coordinate_transform' in c:
        metadata['project_samples'] = project_samples
    metadata_path.write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return metadata
