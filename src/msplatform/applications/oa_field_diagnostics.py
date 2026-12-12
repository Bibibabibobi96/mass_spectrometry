"""Current-source OA field diagnostics using the common RunSession and Store owner."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import asdict
from functools import partial
import json
from pathlib import Path
import time
from typing import Any, Mapping

from msplatform.adapters.simion.field_intervention import build_field_intervention_argv
from msplatform.adapters.simion.oa_field_diagnostics import (
    matrix_flight_arguments, rebind_runtime_arguments, runtime_resources, verify_runtime_arguments,
)
from msplatform.adapters.simion.detector_census import read_detector_census
from msplatform.applications.pa_family_store import validate_ready_pa_publication
from msplatform.analysis.detector_census import analyze_detector_census
from msplatform.components.single_reflection_oa_tof.field_diagnostics import analyze_intervention_census
from msplatform.contracts.field_intervention import IDEAL_MATRIX_CASES as CASES, IDEAL_MATRIX_DISTRIBUTIONS as DISTRIBUTIONS, _case
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.payload_inputs import materialize_payloads
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, freeze_file, verify_record
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.results.oa_two_zone_runtime import read_two_zone_runtime
from msplatform.results.oa_field_diagnostic_tables import write_particle_table, write_matrix_table

PROJECT = "single_reflection_oa_tof_mass_analyzer"
SWEEP_MODE = "simion_field_idealization_sweep"
MATRIX_MODE = "simion_ideal_field_matrix"
PURPOSE = "simion_field_idealization_feasibility"
CAPABILITY = "composable Ez by region; Ex/Ey unsupported in current SIMION PA representation"


def analyze_field_intervention(*, case: Mapping[str, Any], log: Path, particle_table: Path,
                               particle_count: int, detector_radius_mm: float):
    """Read a complete detector census and preserve unavailable metrics as null."""
    _case(case)
    if type(particle_count) is not int or particle_count < 1:
        raise ValueError('particle_count must be a positive integer')
    log, particle_table = Path(log), Path(particle_table)
    initial, crossings = read_detector_census(log, particle_table, allow_incomplete_census=False)
    return analyze_intervention_census(initial,crossings,case=case,log_path=log,particle_table=particle_table,
        particle_count=particle_count,detector_radius_mm=detector_radius_mm)


def _resource_records():
    return {name: file_record(path, 'required_evidence') for name, path in runtime_resources().items()}


def _prepare_runtime(session, *, source, executable, resources, limits):
    """Copy the complete real PA family, then rewrite only this run's owned IOB."""
    runtime = session.run_dir / 'simion_runtime'
    runtime.mkdir(parents=True)
    copies = [dict(source_record=record, destination=runtime/relative)
              for relative, record in source.runtime_files.items()]
    materialize_payloads(copies, session=session, operation_id='materialize_runtime', limits=limits)
    frozen_text = {}
    for name, record in source.text_files.items():
        target = session.declare_file(session.input_dir/'runtime_source'/name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(record['path']), target, retention_role='required_evidence')
        session.add_input('source_'+name, file_record(target, 'required_evidence'))
        frozen_text[name] = target
    # The source IOB's absolute parent bindings are never executed. The actual
    # verified GUI seed is opened against our already-copied physical PA files.
    iob = session.declare_file(runtime/'oatof_ideal_grounded.iob', 'solver_native_binary')
    freeze_file(Path(source.template_files['oa_layout.iob']['path']), iob, retention_role='required_evidence')
    for name in ('oatof_resolved.lua', 'oatof_ideal_grounded.con'):
        target = session.declare_file(runtime/name, 'required_evidence')
        freeze_file(frozen_text[name], target, retention_role='required_evidence')
    local = {}
    for name, record in resources.items():
        target = session.declare_file(session.input_dir/'native_code'/name, 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(Path(record['path']), target, retention_role='required_evidence')
        session.add_input('native_'+name, file_record(target, 'required_evidence'))
        local[name] = target
    for name in ('oatof_ideal_grounded.lua', 'oatof_ideal_grounded.fly2'):
        session.declare_file(runtime/name, 'required_evidence')
    immutable = [file_record(path, 'required_evidence') for path in frozen_text.values()]
    immutable += [dict(record, path=str(runtime/relative)) for relative, record in source.runtime_files.items()]
    immutable += [file_record(local['build_oatof_iob.lua'], 'required_evidence')]
    session.run_process('rebind_runtime', executable=executable,
        arguments=rebind_runtime_arguments(runtime, local, iob, frozen_text),
        role='SIMION', stage='prepare', limits=limits, immutable_input_records=immutable)
    for name in ('oatof_ideal_grounded.lua', 'oatof_ideal_grounded.fly2'):
        verify_record('rebound current runtime '+name, dict(source.text_files[name], path=str(runtime/name)))
    if not iob.is_file() or iob.stat().st_size == 0:
        raise ValueError('rebound current runtime IOB is missing or empty')
    return runtime, local


def _verify_runtime(session, *, runtime, executable, resources, limits):
    """The former PreparedRuntime branch, with no Formal/CAD/source selector."""
    report = session.declare_file(session.log_dir/'actual_runtime_geometry.txt', 'required_evidence')
    session.run_process('geometry_validation', executable=session.context.powershell_executable,
        arguments=verify_runtime_arguments(runtime, executable, resources, report),
        role='SIMION', stage='prepare', limits=limits,
        immutable_input_records=[file_record(path, 'required_evidence') for path in resources.values()]
            + [file_record(runtime/'oatof_ideal_grounded.iob', 'solver_native_binary'),
               file_record(runtime/'oatof_resolved.lua', 'required_evidence')])
    if 'STATUS=PASS' not in report.read_text(encoding='utf-8-sig'):
        raise ValueError('actual ideal-field runtime geometry validation did not pass')


def _action(session, *, request, source, resources, executable, limits, matrix):
    runtime, local = _prepare_runtime(session, source=source, resources=resources, executable=executable, limits=limits)
    configuration = json.loads(session.run_config.read_text(encoding='utf-8-sig'))
    configuration.update(runtime_source_reference=source.source.reference, source_sampling=asdict(request.source))
    session.run_config.write_text(json.dumps(configuration, indent=2)+'\n', encoding='utf8')
    session.add_input('runtime_source_manifest', file_record(source.source.manifest_location, 'required_evidence'))
    arguments = dict(runtime=runtime, simion_executable=executable, particle_count=request.particle_count,
        seed=request.seed, trajectory_quality=request.trajectory_quality, detector_radius_mm=request.detector_radius_mm,
        limits=limits, source=request.source)
    if matrix:
        result = _matrix_action(session, resources=local, **arguments)
    else:
        cases = session.declare_file(session.input_dir/'case_config.json', 'required_evidence')
        cases.write_text(json.dumps(dict(cases=list(request.cases)), indent=2)+'\n', encoding='utf8')
        result = _sweep_action(session, case_config=cases, **arguments)
    # Keep the complete owned runtime evidence, including copied physical PA
    # families. The original source is held and never opened for writing.
    for path in sorted(runtime.rglob('*')):
        if path.is_file():
            if str(path.resolve()) not in session.file_roles:
                session.declare_file(path, classify_file(path))
            result['output_paths'].append(str(path))
            result['required_output_paths'].append(str(path))
    return result


def _run(request, *, context, artifact_store, run_id, committed_new_bytes, matrix):
    validate_run_id(run_id)
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('OA field diagnostics require an explicit positive Store budget')
    manifest_path = Path(request.runtime_reference['manifest']['path']).resolve(strict=True)
    if not manifest_path.is_relative_to((artifact_store.root/'assets/native_stage').resolve()):
        raise ValueError('OA field diagnostics require a current runtime product in the same Store')
    executable = context.tools.get('simion')
    if executable is None or not executable.is_file():
        raise FileNotFoundError('SIMION executable is missing')
    executable_record = file_record(executable, 'required_evidence')
    mode = MATRIX_MODE if matrix else SWEEP_MODE
    stage, policy = read_stage_policy(context, mode, required_roles=('required_evidence', 'solver_native_binary'))
    resources = _resource_records()
    cases = tuple(f'{distribution}__{name}' for distribution, name, _ in CASES) if matrix else tuple(case['id'] for case in request.cases)
    prefix = ('materialize_runtime', 'rebind_runtime') + (('geometry_validation',) if matrix else ())
    operations = (*prefix, *('fly_'+name for name in cases))
    dependencies = {'rebind_runtime':['materialize_runtime']}
    if matrix:
        dependencies['geometry_validation'] = ['rebind_runtime']
    dependencies.update({'fly_'+name:[prefix[-1]] for name in cases})
    with standalone_native_store(artifact_store, task_key='oa-field-diagnostic:'+run_id, budget=committed_new_bytes) as scope:
        with ExitStack() as guards:
            guards.enter_context(guard_native_source(request.runtime_reference,
                expected_kind='oa_two_zone_simion_evaluation', expected_artifact_root=artifact_store.root,
                artifact_store=artifact_store))
            source = read_two_zone_runtime(request.runtime_reference,
                ready_family_validator=partial(validate_ready_pa_publication, artifact_store, guards))
            if source.receipt['simion_executable_sha256'].upper() != executable_record['sha256'].upper():
                raise ValueError('diagnostic SIMION executable differs from the current runtime producer')
            for record in (*source.records.values(), *resources.values(), executable_record):
                guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'], expected_sha256=record['sha256']))
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor=dict(project=PROJECT, mode=mode, software=['SIMION 2020', 'Python 3.11']),
                run_id=run_id, payload=dict(particle_count=request.particle_count, seed=request.seed,
                    trajectory_quality=request.trajectory_quality, detector_radius_mm=request.detector_radius_mm,
                    source_sampling=asdict(request.source), runtime_source_reference=source.source.reference,
                    analysis_only=False), committed_new_bytes=committed_new_bytes,
                commitment_inputs=[policy, file_record(source.source.manifest_location, 'required_evidence'), *source.records.values(), *resources.values(), executable_record],
                retention=stage['artifact_retention'], expected_operation_ids=operations, operation_dependencies=dependencies,
                action=partial(_action, request=request, source=source, resources=resources, executable=executable,
                    limits=stage['limits'], matrix=matrix), action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
            scope['reported_status'] = result['status']
    return dict(run_directory=result['run_directory'], store_run_id=scope['parent_run_id'],
        store_run_path=scope['published_path'], store_stage_asset_id=scope['produced'][-1])


def run_sweep(request, **kwargs):
    return _run(request, matrix=False, **kwargs)


def run_matrix(request, **kwargs):
    return _run(request, matrix=True, **kwargs)

def _sweep_action(session, *, runtime: Path, simion_executable: Path, case_config: Path,
            particle_count: int, seed: int, trajectory_quality: int,
            detector_radius_mm: float, limits: dict, source) -> dict:
    configuration = json.loads(case_config.read_text(encoding="utf-8-sig"))
    cases = configuration["cases"]
    session.add_input("case_config", file_record(case_config, "required_evidence"))
    session.add_input("simion_executable", file_record(simion_executable, "required_evidence"))
    ion = session.declare_file(session.run_dir / "simion" / f"oatof_N{particle_count}.ion", "required_evidence")
    from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
    write_particle_source(source_path=ion, particle_count=particle_count, mass_amu=source.mass_amu, charge=source.charge,
        energy_mean_ev=source.energy_mean_ev, energy_std_ev=source.energy_std_ev, half_width_xyz_mm=source.half_width_xyz_mm,
        center_xyz_mm=source.center_xyz_mm, seed=seed, validator=validate_particle_source)
    iob = runtime / "oatof_ideal_grounded.iob"
    rows, ordinals, tables = [], {}, {}
    for case in cases:
        name = case["id"]
        arguments = build_field_intervention_argv(case=case, particle_count=particle_count,
            particle_table=ion, iob=iob, trajectory_quality=trajectory_quality)
        started = time.perf_counter()
        session.run_process("fly_" + name, executable=simion_executable, arguments=arguments,
            role="SIMION", stage="flight", limits=limits,
            immutable_input_records=[file_record(case_config, "required_evidence"),
                file_record(ion, "required_evidence"), file_record(iob, "required_evidence")])
        solve_seconds = time.perf_counter() - started
        ordinal = len(session.operations)
        ordinals[name] = ordinal
        stdout = session.log_dir / f"operation_{ordinal:04d}.stdout.log"
        frame, metrics = analyze_field_intervention(case=case, log=stdout, particle_table=ion,
            particle_count=particle_count, detector_radius_mm=detector_radius_mm)
        particle_path = session.declare_file(session.result_dir / f"{name}_particles.parquet", "required_evidence")
        tables['particles:'+name] = dict(write_particle_table(particle_path, frame),
                                        path=f"results/{name}_particles.parquet")
        rows.append({"case_id": name, "selector": case["selector"], "detected": metrics["Hit"],
            "mean_tof_us": metrics["MeanTofUs"], "tof_std_ns": metrics["StdTofNs"],
            "landing_max_mm": metrics["MaxHitRadiusMm"], "solve_seconds": solve_seconds,
            "particle_table": "particles:" + name})
    summary = session.declare_file(session.run_dir / "summary.json", "required_evidence")
    summary.write_text(json.dumps({"schema_version": 2, "role": "oa_tof_field_sweep_summary", "status": "success", "tables": tables,
        "particle_count": particle_count, "seed": seed, "purpose": "method feasibility, not precision agreement",
        "cases": rows, "capability_boundary": "SIMION validates composable regional Ez interventions only; current PA topology does not expose independent global Ex/Ey."},
        ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    outputs = [summary, ion]
    for root in (session.result_dir, session.log_dir):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if str(path.resolve()) not in session.file_roles:
                    session.declare_file(path, classify_file(path))
                outputs.append(path)
    config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
    config.update(purpose=PURPOSE, particle_count=particle_count, seed=seed, analysis_only=False,
                  source_run_id=None, capability_scope=CAPABILITY, runtime_package=str(runtime),
                  runtime_package_reused=False, case_log_layout="run_session_operations_v2", case_log_ordinals=ordinals)
    session.run_config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "success", "summary": json.loads(summary.read_text()),
        "output_paths": list(map(str, dict.fromkeys(outputs))),
        "required_output_paths": list(map(str, dict.fromkeys(outputs))),
        "retention_preserve_paths": [], "manifest_extra_fields": {"particle_count": particle_count, "seed": seed}}


def _matrix_action(session, *, runtime: Path, simion_executable: Path, particle_count: int, seed: int,
            trajectory_quality: int, detector_radius_mm: float, limits: dict, source, resources) -> dict:
    session.add_input("simion_executable", file_record(simion_executable, "required_evidence"))
    _verify_runtime(session, runtime=runtime, executable=simion_executable, resources=resources, limits=limits)
    ions = {}
    for name, hx, hy, hz, energy_std in DISTRIBUTIONS:
        path = session.declare_file(session.run_dir / "simion" / f"ions_{name}_N{particle_count}.ion",
                                    "required_evidence")
        from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
        write_particle_source(source_path=path, particle_count=particle_count, mass_amu=source.mass_amu, charge=source.charge,
            energy_mean_ev=source.energy_mean_ev, energy_std_ev=energy_std, half_width_xyz_mm=(hx, hy, hz),
            center_xyz_mm=source.center_xyz_mm, seed=seed, validator=validate_particle_source)
        ions[name] = path
    rows, ordinals, tables = [], {}, {}
    iob = runtime / "oatof_ideal_grounded.iob"
    for distribution, mode, flags in CASES:
        stem = f"{distribution}__{mode}"
        args = matrix_flight_arguments(flags=flags, particle_count=particle_count,
            particle_table=ions[distribution], iob=iob, trajectory_quality=trajectory_quality)
        session.run_process("fly_" + stem, executable=simion_executable, arguments=args,
            role="SIMION", stage="flight", limits=limits,
            immutable_input_records=[file_record(ions[distribution], "required_evidence"),
                                     file_record(iob, "required_evidence")])
        ordinal = len(session.operations)
        ordinals[stem] = ordinal
        stdout = session.log_dir / f"operation_{ordinal:04d}.stdout.log"
        initial, crossings = read_detector_census(
            stdout, ions[distribution], allow_incomplete_census=False
        )
        frame, metrics = analyze_detector_census(
            initial, crossings, log_path=stdout, ion_path=ions[distribution],
            mode=mode, distribution=distribution,
            detector_radius_mm=detector_radius_mm, allow_incomplete_census=False)
        if metrics["Emitted"] != particle_count:
            raise ValueError("Diagnostic source particle count differs from its frozen run control.")
        particle_path = session.declare_file(session.result_dir / f"{stem}_particles.parquet", "required_evidence")
        tables['particles:'+stem] = dict(write_particle_table(particle_path, frame),
                                        path=f"results/{stem}_particles.parquet")
        rows.append(metrics)
    matrix_path = session.declare_file(session.result_dir / "ideal_field_matrix_summary.parquet", "required_evidence")
    tables['matrix'] = dict(write_matrix_table(matrix_path, rows), path="results/ideal_field_matrix_summary.parquet")
    summary = session.declare_file(session.run_dir / "summary.json", "required_evidence")
    summary.write_text(json.dumps({"schema_version": 2, "role": "oa_tof_ideal_field_matrix_summary",
        "status": "success", "cases": len(rows), "tables": tables},
        indent=2) + "\n", encoding="utf-8")
    outputs = [summary]
    for root in (session.result_dir, session.log_dir, session.run_dir / "simion"):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if str(path.resolve()) not in session.file_roles:
                    session.declare_file(path, classify_file(path))
                outputs.append(path)
    config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
    config.update(particles=particle_count, seed=seed, analysis_only=False,
        case_log_layout="run_session_operations_v2", case_log_ordinals=ordinals)
    session.run_config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "success", "summary": json.loads(summary.read_text()),
        "output_paths": list(map(str, outputs)), "required_output_paths": list(map(str, outputs)),
        "retention_preserve_paths": [], "manifest_extra_fields": {"particle_count": particle_count, "seed": seed}}
