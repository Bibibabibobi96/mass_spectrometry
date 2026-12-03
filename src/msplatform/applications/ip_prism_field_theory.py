"""Independent read-only IP–prism field diagnostics in an explicit new output directory.

No native job, source mutation, trajectory integration or whole-MR qualification.
"""
from __future__ import annotations

from dataclasses import asdict
import json
import math
from pathlib import Path

from msplatform.analysis import beam_linear_optics, ip_prism_phase_space as phase_space
from msplatform.analysis import ip_prism_field_figures as figures, population_moments
from msplatform.adapters.simion import pa_field_diagnostics, standalone_pa_composition
from msplatform.results import ip_prism_records
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS
from msplatform.contracts import particle_physics
from msplatform.io.manifest_records import file_record, guarded_input_records


def sample_drift_path_fields(states, planes, header, raw, box, mass, charge):
    probes = []
    for source in states:
        pid = source["particle_id"]
        birth = pa_field_diagnostics.probe_pa(raw, header, box, [source[f"{a}_mm"] for a in "xyz"])
        targets = [("birth", dict(source, propagation_time_us=0.))]
        for plane in planes:
            result = phase_space.project_field_free_births([source], float(plane["z_mm"]))
            if result["crossings"]:
                targets.append((plane["name"], result["crossings"][0]))
            else:
                probes.append(dict(particle_id=pid, plane_name=plane["name"], z_mm=plane["z_mm"],
                                   status="invalid", reason=result["particle_decisions"][0]["reason"]))
        for name, state in targets:
            probe = pa_field_diagnostics.probe_pa(raw, header, box, [state[f"{a}_mm"] for a in "xyz"])
            probes.append(phase_space.field_probe_response(source, state, birth, probe, name, mass, charge))
    return probes


def export_field_theory(source_run: Path, output_directory: Path) -> dict:
    """Diagnose explicitly selected recorded files without changing their source run."""
    run, output = Path(source_run).resolve(strict=True), Path(output_directory).resolve()
    if output.is_relative_to(run):
        raise ValueError("field theory output must be outside the original source run")
    resolved_path = run/"inputs/resolved_study.json"
    resolved_record = file_record(resolved_path)
    with guarded_input_records([resolved_record]):
        study = json.loads(resolved_path.read_text(encoding="utf-8-sig"))
        source_paths = []
        for owner in study["field_owners"]:
            source_paths.extend((Path(owner["directory"])/"source_states.json",
                                 Path(owner["directory"])/"geometry.json", Path(owner["source_census_csv"])))
            if Path(owner["field_path"]).resolve().is_relative_to(output):
                raise ValueError("field theory output would contain an original PA")
        if any(path.resolve().is_relative_to(output) for path in source_paths):
            raise ValueError("field theory output would contain an original input")
        dependencies = [file_record(Path(module.__file__)) for module in
            (phase_space, beam_linear_optics, figures, pa_field_diagnostics, ip_prism_records,
             population_moments, particle_physics, standalone_pa_composition)]
        dependencies.insert(0, file_record(Path(__file__)))
        records = [file_record(path) for path in source_paths]
        with guarded_input_records([*records, *dependencies]):
            return _write_field_theory(run, output, study, resolved_path, dependencies)


def _write_field_theory(run, output, study, resolved_path, dependencies):
    owners = study["field_owners"]
    planes = study["contract"]["observation_planes"]
    if not owners or len({r["field_case_id"] for r in owners}) != len(owners):
        raise ValueError("nonempty unique field owners required")
    if not planes or len({r["name"] for r in planes}) != len(planes):
        raise ValueError("nonempty unique declared planes required")
    output.mkdir(parents=True, exist_ok=False)
    statistics, optics, decisions, probes, records, covariances = [], [], [], [], [], []
    lens_axis = []
    for owner in owners:
        directory = Path(owner["directory"])
        source_path, geometry_path = directory/"source_states.json", directory/"geometry.json"
        states = json.loads(source_path.read_text(encoding="utf-8-sig"))
        source_map = phase_space.index_particle_rows(states, "theory source")
        census_path = Path(owner["source_census_csv"])
        census = phase_space.index_particle_rows(ip_prism_records.read_particle_rows(census_path), "theory mother census")
        if len(states) != owner["source_count"] or len(census) != owner["mother_count"] or not source_map.keys() <= census.keys():
            raise ValueError("theory source/mother identity mismatch")
        for state in states:
            if not all(math.isfinite(float(state[k])) for k in PROJECT_TIMED_STATE_FIELDS if k != "potential_v") or state["vz_mm_us"] >= 0:
                raise ValueError("theory requires finite downstream source states")
        prepared = json.loads(geometry_path.read_text(encoding="utf-8-sig"))
        path = Path(owner["field_path"])
        checks = prepared["geometry_checks"]
        with pa_field_diagnostics.open_diagnostic_pa(path, prepared, owner["pitch_mm"]) as (header, raw):
            s, o, d = phase_space.drift_reference_rows(states, planes, owner["mass_u"])
            p = sample_drift_path_fields(states, planes, header, raw, checks["box_mm"], owner["mass_u"], owner["charge_state"])
            axis_rows = (pa_field_diagnostics.probe_lens_axis(raw, header, prepared, planes,
                                        float(study["contract"]["numerics"]["probe_step_mm"]))
                         if prepared.get("geometry", {}).get("lens_electrodes") else [])
        base = dict(field_case_id=owner["field_case_id"], mother_count=len(census), source_count=len(states))
        lens_axis.extend(dict(base, **row) for row in axis_rows)
        for target, rows in ((statistics, s), (optics, o), (decisions, d), (probes, p)):
            target.extend(dict(base, **r) for r in rows)
        covariances.extend(dict(base, **r) for r in phase_space.drift_plane_covariances(states, planes))
        records.append(dict(base, source=file_record(source_path), census=file_record(census_path),
                            geometry=file_record(geometry_path), pa_path=str(path), pa_bytes=path.stat().st_size,
                            pa_header=asdict(header), full_pa_hash_performed=False,
                            upstream_not_transferred_ids=sorted(census.keys()-source_map.keys())))
        # The source decomposition is meaningful as a single lens plane only
        # when all frozen birth z coordinates are identical (times may differ).
        optics.extend(dict(base, **row) for row in phase_space.birth_surface_optics(states, planes))
    field_statistics = phase_space.summarize_field_probes(owners, planes, probes)
    table_records = {}
    for name, rows in (("source_drift_moments", statistics), ("linear_optics", optics), ("drift_decisions", decisions), ("drift_path_field_probes", probes), ("field_probe_statistics", field_statistics), ("drift_covariances", covariances)):
        table_records[name+".parquet"] = ip_prism_records.write_field_theory_table(output/f"{name}.parquet", name, rows)
    if lens_axis:
        table_records["lens_axis_field_response.parquet"] = ip_prism_records.write_field_theory_table(
            output/"lens_axis_field_response.parquet", "lens_axis_field_response", lens_axis)
    figure = figures.build_field_theory_figure(statistics, probes, owners, optics)
    from matplotlib import pyplot as plt
    for extension in ("png", "svg"):
        figure.savefig(output/f"field_theory.{extension}", dpi=160)
    plt.close(figure)
    metadata = dict(schema_version=2, table_format=ip_prism_records.FIELD_THEORY_FORMAT, role="ip_prism_preflight_field_theory", resolved=file_record(resolved_path),
                    generator=file_record(Path(__file__)), source_dependencies=dependencies, fields=records, observation_planes=planes,
                    covariance_units="Population covariance in the product of the named quantity units: t_us, x_mm, y_mm, vx/vy/vz_mm_us. Upper triangle, paired identical IDs at each reference plane; missing-ID lists live in drift_decisions and source_drift_moments.",
                    stencil="Nearest signed physical grid node; seven-point axis central differences, actual anisotropic pitch; x mirror restored. Reject entire stencil containing electrode/outside/nonfinite values. A valid stencil does not prove the non-node probe position or intervening path is vacuum. No fractional-boundary interpolation or vendor force claim.",
                    scope="Exact individual birth clocks and 6D states, population moments without tail removal. Surface ensembles are not simultaneous cloud snapshots. Whole declared source and mother mapping retained; incomplete-plane moments describe available mathematical crossings only. Zero-field references ignore all electrodes and terminal survival. Actual PA sampled only along these straight reference paths; no trajectory integration or actual focus prediction.",
                    kick_definition="a_local=q/m E_node, delta_v_hold=a_local*(t_reference-t_birth). Endpoint local field held over elapsed time: a local scale that may flag breakdown, not an integral, bound or predicted real deflection. Small endpoint values cannot establish constant-velocity validity because intervening fields may be strong. Curvature is diagonal potential Hessian; no mixed derivatives or full focusing matrix.",
                    lens_tradeoff="Ideal centered slope lens xprime_new=xprime-k*(x-mean_x), k_col=Cov(x,xprime)/Var(x). Emittance preserved; residual spread=epsilon/sigma_x. Decorrelation places a waist at this lens plane. For the final declared downstream surface at distance L>0, k_spot=1/L+k_col minimizes spot to L*epsilon/sigma_x; not generally a waist at that surface. No voltage feasibility claim. All declared planes have their own k/lower bounds; source residual is not a general lens limit. arctan regression reported separately, not used as exact ray slope.",
                    voltage_sensitivity_limit="One ordinary PA at one voltage working point cannot identify individual-electrode dE/dV. Probes begin at the transferred source surface and cannot predict how changing upstream LP auxiliary voltages changes extraction states; that requires an upstream controlled fast-adjust case and newly generated source states.",
                    minimal_validation="Compare same-ID actual crossings to straight reference at existing declared planes; local field/curvature scales identify regions requiring this comparison, not confirmed trajectory error. Then compare unchanged-source mesh and time-step pairs. A physical lens voltage test requires a new frozen controlled native case, not interpretation of the ideal lens map.",
                    files=[table_records[p.name] if p.name in table_records else file_record(p) for p in sorted(output.iterdir())])
    if lens_axis:
        metadata["lens_axis_sampling"] = dict(
            file="lens_axis_field_response.parquet", sample_count=len(lens_axis),
            probe_step_mm=study["contract"]["numerics"]["probe_step_mm"],
            coordinates="Requested x=0, y=geometry_checks.nominal_y_mm; descending z from exit_z_mm to last declared observation plane, inclusive. Repeated nearest nodes retained.",
            units="Positions mm; potential V; E=-grad(V) V/mm; diagonal potential Hessian and Laplacian V/mm^2.",
            scope="Actual working-point PA only, seven-point nearest-node diagnostic, not vendor trajectory force or an integrated transfer matrix. Invalid stencils retained without physics values. A single PA is not an individual-lens unit-voltage response or dE/dV; compare explicitly bound same-geometry zero/unit-voltage fields separately.")
    (output/"metadata.json").write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return metadata
