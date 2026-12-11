"""Submit independent MR scientific operations without a study container."""

from __future__ import annotations

from contextlib import ExitStack
from importlib.resources import files
import math
from pathlib import Path
import re
from typing import TYPE_CHECKING, Any, Mapping

from msplatform.execution.stage_sources import guard_source_output, guard_source_output_path, read_stage_json
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import guarded_input_records, record_path, validate_file_record
from msplatform.applications._mr_action import (
    hold_sources,
    submit_action,
)

if TYPE_CHECKING:
    from msplatform.inputs.mr_operations import (
        MirrorFamilyRequest,
        ExactKOperatingPointRequest,
        StripeOperatingSeedRequest,
        FixedGridVoltageCorrectionRequest,
        SampledMirrorVoltageScreenRequest,
        TimestepConvergenceRequest,
        BunchPulseScheduleRequest,
    )


def _contract(value: Path | None) -> Path:
    return Path(
        value or str(files("msplatform.components.multi_reflection_tof").joinpath("config", "mr_physical_model_v2.json"))
    ).resolve(strict=True)


def _theory_transport() -> Path:
    return Path(str(files('msplatform.applications').joinpath('resources/mr_theory_action.ps1')))


def _submit(action, mode, suffix, arguments, records, execution, *, scipy=False, script=None):
    if script is None:
        script = Path(str(files('msplatform.applications').joinpath('resources', action + '_action.ps1')))
    return submit_action(
        action=action,
        mode=mode,
        suffix=suffix,
        software=["Python 3.11", "SciPy"] if scipy else ["Python 3.11"],
        arguments=arguments,
        source_records=records,
        owner_source=Path(__file__),
        script=script,
        **execution,
    )


def mirror_family(request: MirrorFamilyRequest, **execution):
    if request.contract is None:
        raise ValueError("Mirror family requires an explicit physical contract")
    contract = _contract(request.contract)
    with ExitStack() as guards:
        records = hold_sources(guards, [contract])
        return _submit(
            "mirror_family",
            "analytic_mirror_family",
            "mirror-l0-l1-family",
            dict(ContractPath=str(contract)),
            records,
            execution,
            scipy=True,
            script=Path(str(files('msplatform.applications').joinpath('resources/mr_mirror_geometry_action.ps1'))),
        )


def exact_k_operating_point(request: ExactKOperatingPointRequest, **execution):
    contract = _contract(request.contract)
    mirror = Path(request.mirror_manifest).resolve(strict=True)
    with ExitStack() as guards:
        records = hold_sources(guards, [contract, mirror])
        return _submit(
            "mirror_exact_k_operating_point",
            "analytic_mirror_exact_k_operating_point",
            "mirror-exact-k-operating-point",
            dict(TheoryAction="mirror_exact_k_operating_point", ContractPath=str(contract), MirrorRunManifest=str(mirror)),
            records,
            execution,
            scipy=True,
            script=_theory_transport(),
        )


def stripe_operating_seed(request: StripeOperatingSeedRequest, **execution):
    sources = [
        (
            "MirrorRunManifest",
            request.mirror_manifest,
            "dual_stripe_paper_theory_instance_seed",
            "dual-stripe-operating-seed",
        ),
        (
            "ExactKRunManifest",
            request.exact_k_manifest,
            "dual_stripe_exact_k_downstream_seed",
            "dual-stripe-exact-k-operating-seed",
        ),
        (
            "FixedGridRunManifest",
            request.fixed_grid_manifest,
            "dual_stripe_fixed_grid_native_downstream_seed",
            "dual-stripe-fixed-grid-operating-seed",
        ),
        (
            "ExistingOperatingSeedManifest",
            request.existing_seed_manifest,
            "fixed_stripe_parameter_authority",
            "fixed-stripe-parameter-authority",
        ),
    ]
    selected = [item for item in sources if item[1] is not None]
    if len(selected) != 1:
        raise ValueError("Stripe seed requires exactly one scientific source")
    name, source, mode, suffix = selected[0]
    arguments = {name: str(Path(source).resolve(strict=True))}
    paths = [Path(source)]
    if request.existing_seed_manifest is None:
        if request.accelerator_contract is None or not request.accelerator_geometry_profile_id:
            raise ValueError("Geometry construction requires explicit OA component contract and profile ID")
        contract = _contract(request.contract)
        accelerator = Path(request.accelerator_contract).resolve(strict=True)
        arguments.update(
            ContractPath=str(contract),
            AcceleratorComponentContractPath=str(accelerator),
            AcceleratorGeometryProfileId=request.accelerator_geometry_profile_id,
        )
        paths.extend([contract, accelerator])
    with ExitStack() as guards:
        records = hold_sources(guards, paths)
        arguments["TheoryAction"] = "dual_stripe_operating_seed"
        return _submit("dual_stripe_operating_seed", mode, suffix, arguments, records, execution,
                       scipy=True, script=_theory_transport())


def screen_sampled_mirror_voltages(
    held: ExitStack, artifact_store, *, response_manifest: Path, workers: int = 4,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Screen finite-field mirror voltages from one sealed regional response pair."""
    from msplatform.applications.mr_condition_sources import (
        enter_native_stage,
        registered_native_manifest_record,
        same_stage_record,
    )
    from msplatform.applications.mr_exact_k import load_managed_exact_k_operating_point
    from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
    from msplatform.components.multi_reflection_tof.mirror_l0 import derive_mirror_l0_slope_tolerance_per_v
    from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS, solve_sampled_l0_family
    from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import refine_sampled_gamma_family
    from msplatform.components.multi_reflection_tof.physical_model import (
        derive_mirror_voltage_bounds,
        derive_operating_energy_envelope,
    )

    source_records, _, sampled_potential, sampled_axial_field, sampled_transverse_field = (
        hold_sampled_mirror_response_pair(held, artifact_store, response_manifest)
    )
    exact_k_path = Path(source_records['exact_k_manifest']['path'])
    exact_k_record = registered_native_manifest_record(artifact_store, str(exact_k_path))
    if not same_stage_record(exact_k_record, source_records['exact_k_manifest']):
        raise ValueError('Sampled mirror response refers to a different exact-K seal')
    _, exact_k_manifest, _, exact_k_summary, hold_exact_k = enter_native_stage(
        held, artifact_store, exact_k_record, mode='analytic_mirror_exact_k_operating_point', ready=True,
    )
    if exact_k_summary.get('schema_version') != 3 or 'physical_model' not in exact_k_manifest['inputs']:
        raise ValueError('Sampled mirror screening requires the current exact-K physical-model identity')
    held.enter_context(guarded_input_records(list(exact_k_manifest['inputs'].values())))
    hold_exact_k(exact_k_manifest['outputs'], outputs_only=True)

    model_path = Path(source_records['physical_model']['path'])
    model = read_current_physical_model(model_path).document
    exact_k_point = load_managed_exact_k_operating_point(exact_k_path, model_path)
    axial_energy_v = exact_k_point.axial_energy_per_charge_v
    energy_nodes_v = derive_operating_energy_envelope(model, selected_center_v=axial_energy_v).mirror_energy_nodes_v
    lower_voltages_v, upper_voltages_v = derive_mirror_voltage_bounds(model, selected_center_v=axial_energy_v)
    voltage_bounds = dict(zip(GROUPS, zip(lower_voltages_v, upper_voltages_v, strict=True), strict=True))

    requirements = model['mirror']['theory_requirements']
    budget = requirements['l0_acceptance_budget']
    family_profile = requirements['real_3d_l0_voltage_family_profile']
    sampling_plan = read_stage_json(Path(source_records['sampling_plan']['path']))
    spacing = family_profile['response_grid_spacing_mm']
    if any(sampling_plan[name]['step_mm'] != spacing for name in ('x_grid', 'z_grid')):
        raise ValueError('Sampled mirror screen spacing differs from its frozen response-grid contract')
    if sampled_transverse_field.probe_y_mm != float(family_profile['axis_probe_y_mm']):
        raise ValueError('Sampled mirror response probe plane differs from the current physical model')
    species = model['particle_source']['species']
    if species['charge_e'] != 1:
        raise ValueError('Current mirror screening requires its declared singly charged positive-ion model')
    slope_tolerance = derive_mirror_l0_slope_tolerance_per_v(
        budget['minimum_mass_resolution'], budget['mirror_time_width_fraction'], energy_nodes_v,
    )
    voltage_family = solve_sampled_l0_family(
        sampled_axial_field, energy_nodes_v,
        requirements['global_l0_search_profile']['period_slope_derivative_step_v'],
        exact_k_point.design.electrode_voltages_v[1:], voltage_bounds, slope_tolerance, family_profile,
        workers=workers,
    )
    transverse_profile = requirements['real_3d_l1_screen_profile']
    trajectory_profile = model['simion']['trajectory_profiles'][transverse_profile['screen_trajectory_profile_id']]
    transverse_screen = refine_sampled_gamma_family(
        sampled_potential_axis=sampled_potential, axis_basis=sampled_axial_field,
        response_basis=sampled_transverse_field, family=voltage_family,
        l1=requirements['l1_screen_profile'], real=transverse_profile,
        workers=workers,
        trace_controls=dict(
            particle_mass_th=species['mass_th'], particle_charge_e=species['charge_e'],
            relative_tolerance=transverse_profile['surrogate_relative_tolerance'],
            absolute_tolerance=transverse_profile['surrogate_absolute_tolerance'],
            maximum_step_us=trajectory_profile['maximum_step_us'],
            maximum_leg_time_us=transverse_profile['maximum_leg_time_us'],
            central_plane_offset_mm=transverse_profile['central_plane_offset_mm'],
        ),
    )
    return voltage_family, transverse_screen


def sampled_mirror_voltage_screen(
    request: SampledMirrorVoltageScreenRequest, *, context, artifact_store,
    run_id: str | None = None, committed_new_bytes: int | None = None,
) -> dict[str, Any]:
    """Run the bounded, solver-independent mirror screen under the shared Store owner."""
    from datetime import datetime
    from functools import partial
    from msplatform.applications.mr_condition_sources import enter_native_stage, registered_native_manifest_record
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.inputs import resolve_python_module_sources
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.execution.stage_sources import guard_source_file

    if current_managed_native_store() is not None:
        raise ValueError('Sampled mirror screen requires its own reservation')
    record = registered_native_manifest_record(artifact_store, str(request.response_manifest))
    stage_policy, policy_record = read_stage_policy(context, 'mr_sampled_mirror_voltage_screen')
    limits = stage_policy['limits']
    budget = limits['transient_run_directory_bytes'] if committed_new_bytes is None else committed_new_bytes
    if type(budget) is not int or not 0 < budget <= limits['transient_run_directory_bytes']:
        raise ValueError('Sampled mirror screen exceeds its declared commitment')
    run_id = run_id or datetime.now().strftime('%Y%m%d_%H%M%S') + '__analysis__python__mirror-voltage-screen'
    with ExitStack() as held:
        modules = resolve_python_module_sources((
            'msplatform.applications.mr_analysis',
            'msplatform.applications.mr_field_execution',
            'msplatform.components.multi_reflection_tof.mirror_sampled_axis',
            'msplatform.components.multi_reflection_tof.mirror_sampled_l1',
            'msplatform.results.mr_mirror_family',
        ))
        code_records = {name: guard_source_file(held, path) for name, path in modules.items()}
        operation = 'screen_sampled_mirror_voltages'
        action = partial(_execute_sampled_mirror_screen, operation=operation,
                         response_record=record, code_records=code_records, limits=limits, workers=request.workers)
        enter_native_stage(held, artifact_store, record, mode='mirror_paired_response_samples', ready=True)
        response_asset = artifact_store.native_run_status(Path(record['path']).parent.name)['asset_id']
        with standalone_native_store(artifact_store, task_key='mirror-voltage-screen:' + run_id,
                                     budget=budget, required_assets=(response_asset,)) as parent:
            result = run_managed_stage(
                context, artifact_store=artifact_store,
                descriptor=dict(project='multi_reflection_tof', mode='sampled_mirror_voltage_screen',
                                software=['Python 3.11', 'SciPy']),
                run_id=run_id, payload=dict(response_manifest=record, workers=request.workers), committed_new_bytes=budget,
                commitment_inputs=[policy_record, record, *code_records.values()],
                retention=stage_policy['artifact_retention'], expected_operation_ids=(operation,),
                operation_dependencies={}, action=action, action_record=code_records[__name__],
                completion_api=no_particle_batch_completion_api,
            )
            parent['reported_status'] = result['status']
        published = parent['published_path']
        return dict(result, store_run_id=parent['parent_run_id'],
                    store_run_path=str(published) if published is not None else None)


def _execute_sampled_mirror_screen(session, *, operation, response_record, code_records, limits, workers):
    from msplatform.execution.stage_sources import declare_stage_payload
    from msplatform.io.manifest_records import file_record, verify_record

    session.add_input('sampled_mirror_response_manifest', response_record)
    session.add_inputs((f'code:{name}', record) for name, record in code_records.items())
    summary = session.artifact_run_dir / 'summary.json'
    checkpoint = file_record(summary, 'required_evidence')
    receipt_path = session.native_work_directory() / 'sampled_mirror_receipt.json'
    result_paths = [
        session.declare_file(session.result_dir / filename, 'required_evidence') for filename in (
            'mirror_voltage_family.parquet', 'mirror_gamma_endpoints.parquet',
        )
    ]
    try:
        session.run_process(operation, executable=session.context.python_executable,
            arguments=['-I', '-B', '-m', __name__, '--sampled-mirror-screen', response_record['path'],
                       response_record['sha256'], str(response_record['bytes']), str(workers)],
            role='GATE', stage='theory_compute', limits=limits,
            immutable_input_records=[response_record, *code_records.values()], run_in_native_work=True)
        verify_record('unchanged managed summary checkpoint', checkpoint)
        terminal = read_stage_json(receipt_path)
        if (terminal.get('role') != 'mrtof_sampled_mirror_voltage_screen'
                or terminal.get('run_id') != session.run_id or terminal.get('status') != 'success'
                or terminal.get('response_manifest') != response_record
                or terminal.get('workers') != workers
                or terminal.get('qualification_passed') is not False):
            raise ValueError('Mirror screen worker did not publish its bound diagnostic receipt')
        for path, key in zip(result_paths, ('voltage_family_members', 'gamma_endpoints'), strict=True):
            record = terminal['voltage_family' if key == 'voltage_family_members' else 'transverse_screen'][key]
            if record_path(record).resolve(strict=True) != Path(path).resolve(strict=True):
                raise ValueError('Mirror screen worker output escapes its declared result')
            verify_record(key, record)
        return dict(status='success', summary=terminal, output_paths=declare_stage_payload(session),
                    required_output_paths=[summary, *result_paths], retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        failure.failure_output_paths = declare_stage_payload(session)
        raise


def _sampled_mirror_screen_worker(response_manifest: str, expected_sha256: str, expected_bytes: int, workers: int = 4) -> int:
    import os
    from msplatform.applications.mr_condition_sources import registered_native_manifest_record
    from msplatform.execution.host_resource_python import ensure_heavy_entry
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.results.mr_mirror_family import publish_sampled_gamma_endpoints, publish_sampled_voltage_family
    from msplatform.storage import ArtifactStore
    from msplatform.storage.store import _check_entry

    if type(workers) is not int or workers < 1:
        raise ValueError('Mirror screen workers must be a positive integer')
    if not os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN'):
        raise ValueError('Sampled mirror screen is an internal managed invocation')
    ensure_heavy_entry('msplatform.applications.mr_analysis')
    print(f'MR_SCREEN_WORKERS={workers}', flush=True)
    root = Path(os.environ['MASS_SPECTROMETRY_ARTIFACT_ROOT']).resolve(strict=True)
    run = Path(os.environ['MASS_SPECTROMETRY_RUN_DIRECTORY']).resolve(strict=True)
    if (not (root / '.msplatform-store').is_file() or not run.is_relative_to(root / 'assets/native_stage')
            or not (run / 'run_config.json').is_file() or (run / 'results').resolve() != run / 'results'):
        raise ValueError('Sampled mirror screen requires its existing managed Store run')
    config = read_stage_json(run / 'run_config.json')
    if (config['run_id'] != run.name or config['project'] != 'multi_reflection_tof'
            or config['mode'] != 'sampled_mirror_voltage_screen'):
        raise ValueError('Sampled mirror screen run does not match the authorized stage')
    work = Path.cwd()
    receipt_path = work / 'sampled_mirror_receipt.json'
    checkpoint = read_stage_json(run / 'summary.json')
    if (work.parent != root / 'work' or work.resolve(strict=True) != work
            or receipt_path.exists() or receipt_path.is_symlink()
            or checkpoint.get('role') != 'run_package_initialization_summary'
            or checkpoint.get('status') != 'checkpoint'):
        raise ValueError('Sampled mirror screen requires private work and the initialized owner checkpoint')
    _check_entry(work.parent)
    _check_entry(work)
    store = ArtifactStore(root)
    with ExitStack() as held:
        response_record = registered_native_manifest_record(store, response_manifest)
        if (config['inputs'].get('sampled_mirror_response_manifest') != response_record['path']
                or response_record['sha256'].lower() != expected_sha256.lower()
                or response_record['bytes'] != expected_bytes):
            raise ValueError('Sampled mirror screen worker requires the exact admitted response')
        family, transverse_screen = screen_sampled_mirror_voltages(
            held, store, response_manifest=Path(response_manifest), workers=workers)
        family_receipt = publish_sampled_voltage_family(family, run / 'results/mirror_voltage_family.parquet')
        screen_receipt = publish_sampled_gamma_endpoints(
            transverse_screen, family, run / 'results/mirror_gamma_endpoints.parquet')
        summary = dict(schema_version=1, role='mrtof_sampled_mirror_voltage_screen',
                       run_id=run.name, status='success', qualification_passed=False,
                       response_manifest=response_record, workers=workers,
                       voltage_family=family_receipt, transverse_screen=screen_receipt)
        write_json_atomic(receipt_path, summary, allow_nan=False, replace=False)
    return 0


def _hold_correction_input(
    guards: ExitStack, manifest: Path, *, relative: str | None = None, expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Select an already-held parent's declared input rather than a sibling file."""
    if (relative is None) == (expected_sha256 is None):
        raise ValueError("Select exactly one fixed-grid input identifier")
    if expected_sha256 is not None and re.fullmatch(r"[0-9A-Fa-f]{64}", expected_sha256) is None:
        raise ValueError("Fixed-grid model requires a frozen SHA-256 in its scientific evidence")
    root = manifest.parent.resolve(strict=True)
    entries = read_stage_json(manifest).get("inputs")
    if not isinstance(entries, Mapping):
        raise ValueError("Fixed-grid manifest inputs must be an object")
    target = (root / relative).resolve() if relative is not None else None
    records = []
    for item in entries.values():
        if not isinstance(item, Mapping) or not isinstance(item.get("path"), str):
            continue
        path = record_path(item, base_dir=root)
        if path.parent != root / "inputs":
            continue
        if target is not None:
            matches = path == target
        else:
            matches = path.suffix == ".json" and str(item.get("sha256", "")).upper() == expected_sha256.upper()
        if matches:
            record = validate_file_record(item, "fixed-grid recorded input")
            role = record.get("retention_role", "required_evidence")
            if role not in {"required_evidence", "lightweight_optional"}:
                raise ValueError("Fixed-grid recorded input has an incompatible retention_role")
            records.append(dict(record, path=str(path), retention_role=role))
    if len(records) != 1:
        raise ValueError(f"Expected exactly one manifest-bound fixed-grid input: {relative or expected_sha256}")
    guards.enter_context(guarded_input_records(records))
    return records[0]


def fixed_grid_voltage_correction(request: FixedGridVoltageCorrectionRequest, **execution):
    if bool(request.source_correction_run) != bool(request.secant_fixed_grid_run):
        raise ValueError("Fixed-grid source correction and secant runs must be supplied together")
    if request.source_correction_run and request.gamma_gradient_source_run:
        raise ValueError("Fixed-grid secant and one-point gradient sources are mutually exclusive")
    arguments = {
        name: str(Path(value).resolve(strict=True))
        for name, value in (
            ("CoarseRefinementRunPath", request.coarse_refinement_run),
            ("FixedGridRunPath", request.fixed_grid_run),
            ("NativeL1RunPath", request.native_l1_run),
            ("GammaGradientSourceRunPath", request.gamma_gradient_source_run),
            ("SourceCorrectionRunPath", request.source_correction_run),
            ("SecantFixedGridRunPath", request.secant_fixed_grid_run),
        )
        if value is not None
    }
    with ExitStack() as guards:
        contract = _contract(None)
        records = hold_sources(guards, [*(Path(value) for value in arguments.values()), contract])
        read_current_physical_model(contract)
        coarse_manifest = Path(arguments["CoarseRefinementRunPath"]) / "run_manifest.json"
        for relative in (
            "inputs/real_3d_mirror_l0_voltage_family.json",
            "inputs/real_3d_mirror_axis_response_basis.csv",
            "inputs/real_3d_mirror_l1_response_basis.csv",
            "inputs/mirror_l1_response_sampling_plan.json",
        ):
            records.append(_hold_correction_input(guards, coarse_manifest, relative=relative))
        arguments["PhysicalModelPath"] = str(contract)
        selections = {
            "CoarseRefinementRunPath": ("results/real_3d_mirror_l1_continuous_refinement.json",),
            "FixedGridRunPath": (
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
            ),
            "NativeL1RunPath": (
                "results/native_transverse_l1.json",
                "results/native_transverse_l1_probe_contract.json",
            ),
            "GammaGradientSourceRunPath": ("results/fixed_grid_multifidelity_voltage_correction.json",),
            "SourceCorrectionRunPath": ("results/fixed_grid_multifidelity_voltage_correction.json",),
            "SecantFixedGridRunPath": (
                "results/fixed_grid_voltage_point.json",
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
            ),
        }
        selected_paths = {}
        for name, relatives in selections.items():
            if name not in arguments:
                continue
            manifest = Path(arguments[name]) / "run_manifest.json"
            for relative in relatives:
                record = guard_source_output(guards, manifest, relative)
                records.append(record)
                selected_paths[name, relative] = Path(record["path"])
            if name == "SecantFixedGridRunPath":
                for relative in (
                    "results/native_transverse_l1.json",
                    "results/native_transverse_l1_probe_contract.json",
                ):
                    if (manifest.parent / relative).is_file():
                        records.append(guard_source_output(guards, manifest, relative))
        fixed_l1 = read_stage_json(selected_paths["FixedGridRunPath", "results/fixed_operating_field_l1.json"])
        fixed_model = _hold_correction_input(
            guards, Path(arguments["FixedGridRunPath"]) / "run_manifest.json",
            expected_sha256=str(fixed_l1.get("inputs", {}).get("project_contract_sha256", "")),
        )
        records.append(fixed_model)
        arguments["FixedPhysicalModelPath"] = fixed_model["path"]
        if "SecantFixedGridRunPath" in arguments:
            point = read_stage_json(selected_paths["SecantFixedGridRunPath", "results/fixed_grid_voltage_point.json"])
            secant_model = _hold_correction_input(
                guards, Path(arguments["SecantFixedGridRunPath"]) / "run_manifest.json",
                expected_sha256=str(point.get("source_contract_sha256", "")),
            )
            records.append(secant_model)
            arguments["SecantPhysicalModelPath"] = secant_model["path"]
        for run_key, path_key in (
            ("GammaGradientSourceRunPath", "GammaGradientSourcePath"),
            ("SourceCorrectionRunPath", "SourceCorrectionPath"),
        ):
            if run_key in arguments:
                arguments[path_key] = str(selected_paths[run_key, "results/fixed_grid_multifidelity_voltage_correction.json"])
        return _submit(
            "mirror_fixed_grid_voltage_correction",
            "fixed_grid_multifidelity_voltage_correction",
            "mrtof-fixed-grid-voltage-correction",
            arguments,
            records,
            execution,
        )


def timestep_convergence(request: TimestepConvergenceRequest, **execution):
    manifests = tuple(Path(value).resolve(strict=True) for value in request.run_manifests)
    if len(manifests) != 3 or len(set(manifests)) != 3:
        raise ValueError("Single-centre convergence requires three distinct source manifests")
    with ExitStack() as guards:
        records = hold_sources(guards, manifests)
        for manifest in manifests:
            for relative in (
                "summary.json",
                "results/two_prism_trial_materialization.json",
                "results/two_prism_trial_observation.json",
                "logs/native_two_prism_flight.log",
            ):
                records.append(guard_source_output(guards, manifest, relative))
        return _submit(
            "single_center_timestep_convergence",
            "single_center_timestep_convergence",
            "mrtof-single-center-timestep-convergence",
            dict(RunManifestPaths=list(map(str, manifests))),
            records,
            execution,
        )


def bunch_pulse_schedule(request: BunchPulseScheduleRequest, **execution):
    if (
        isinstance(request.guard_us, bool)
        or not isinstance(request.guard_us, (int, float))
        or not math.isfinite(request.guard_us)
        or request.guard_us < 0
    ):
        raise ValueError("Bunch pulse guard_us must be a finite nonnegative number")
    off = request.pulse_off_time_us
    if off is not None and (isinstance(off, bool) or not isinstance(off, (int, float)) or not math.isfinite(off)):
        raise ValueError("Bunch pulse pulse_off_time_us must be finite")
    source, pilot, receipt, log = (
        Path(value).resolve(strict=True)
        for value in (
            request.bunch_source_manifest,
            request.static_pilot_manifest,
            request.pilot_trial_receipt,
            request.pilot_log,
        )
    )
    with ExitStack() as guards:
        records = hold_sources(guards, [source, pilot, receipt, log])
        records.append(guard_source_output(guards, source, "results/bunch_source_receipt.json"))
        records.append(guard_source_output_path(guards, pilot, receipt))
        records.append(guard_source_output_path(guards, pilot, log))
        # Keep the exact admitted payloads protected through managed publication.
        from msplatform.applications.mr_bunch_source import load_verified_bunch_source_receipt
        admitted = load_verified_bunch_source_receipt(source.parent / "results/bunch_source_receipt.json")
        records.extend(hold_sources(guards, [Path(admitted[key]["path"])
            for key in ("state_table", "fly2", "definition", "geometry_contract", "accelerator_provider_receipt")
            if key in admitted]))
        return _submit(
            "freeze_bunch_pulse_schedule",
            "bunch_global_pulse_schedule_freeze",
            "mrtof-bunch-pulse-schedule",
            dict(
                BunchSourceRunManifest=str(source),
                StaticPilotRunManifest=str(pilot),
                PilotTrialReceiptPath=str(receipt),
                PilotLogPath=str(log),
                GuardUs=request.guard_us,
                PulseOffTimeUs=off,
            ),
            records,
            execution,
        )


def _stripe_submission_worker(argv: list[str]) -> int:
    """Submit from MR Condition in a fresh process with its independent Store scope."""
    import json
    import sys
    from msplatform.execution.context import execution_context_from_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.inputs.mr_operations import read_stripe_seed_request
    from msplatform.storage import ArtifactStore

    if len(argv) != 5:
        print("Stripe submission requires request, Store, host context, run ID and output", file=sys.stderr)
        return 2
    request, store, context, run_id, output = argv
    try:
        selected = read_stripe_seed_request(Path(request))
        result = stripe_operating_seed(selected, context=execution_context_from_record(Path(context)),
                                       artifact_store=ArtifactStore(Path(store).absolute()), run_id=run_id,
                                       committed_new_bytes=None)
        write_json_atomic(Path(output), result)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        status = result.get("status")
        if status not in {"success", "failed", "cancelled", "interrupted"}:
            raise ValueError("native stage returned an unsupported execution status")
        return 0 if status == "success" else 1
    except (ValueError, OSError, RuntimeError, KeyError) as error:
        print(f"msplatform: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 6 and sys.argv[1] == "--sampled-mirror-screen":
        raise SystemExit(_sampled_mirror_screen_worker(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])))
    raise SystemExit(_stripe_submission_worker(sys.argv[1:]))
