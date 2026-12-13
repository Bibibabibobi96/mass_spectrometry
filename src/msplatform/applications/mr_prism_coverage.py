"""Admit measured prism sources and calculate the existing voltage coverage."""
from __future__ import annotations
import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
import json
import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Sequence
from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import named_manifest_record, record_path
from msplatform.execution.retention import verify_record
from msplatform.execution.host_resource_python import ensure_heavy_entry
from msplatform.applications.mr_prism_source import materialize_accelerator_exit_transport_source
from msplatform.components.multi_reflection_tof.fixed_mirror_stripe_operating_point import load_fixed_mirror_stripe_operating_point
from msplatform.components.multi_reflection_tof.mirror_exact_k import ManagedExactKOperatingPoint
from msplatform.applications.mr_exact_k import load_managed_exact_k_operating_point
from msplatform.components.multi_reflection_tof.mirror_l0 import axial_potential_v
from msplatform.components.multi_reflection_tof.segmented_transport import TransportNumerics
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.prism_workpoint_math import RESIDUAL_NAMES, natural_two_prism_scales
from msplatform.components.multi_reflection_tof.two_prism_transport import two_prism_initial_search_bounds, validate_two_prism_voltage_polarity_domain
from msplatform.components.multi_reflection_tof import prism_voltage_coverage as _science
from msplatform.components.multi_reflection_tof.prism_voltage_coverage import _finite, _positive_integer, _summarize
from msplatform.applications.oa_mr_trial import load_schema5_native_source_state
from msplatform.applications.mr_geometry_admission import resolve_mr_geometry as _resolve_native_geometry

if TYPE_CHECKING:
    from msplatform.execution.context import ExecutionContext
    from msplatform.storage import ArtifactStore


def _load_stripe_seed(
    manifest_path: Path,
    *,
    exact_k_manifest_path: Path,
    managed: ManagedExactKOperatingPoint,
) -> tuple[tuple[float, float], float, float, dict[str, Any]]:
    base = manifest_path.resolve().parent
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ModelContractError("Stripe run manifest is not readable JSON") from error
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != 2
        or manifest.get("project") != "multi_reflection_tof"
        or manifest.get("mode") != "dual_stripe_exact_k_downstream_seed"
        or manifest.get("status") != "success"
    ):
        raise ModelContractError("Stripe run manifest identity or terminal status is invalid")
    try:
        verify_record("run_config", manifest["run_config"], base_dir=base)
        for name, record in manifest.get("inputs", {}).items():
            verify_record(f"input {name}", record, base_dir=base)
        for index, record in enumerate(manifest.get("outputs", []), start=1):
            verify_record(f"output {index}", record, base_dir=base)
    except (AssertionError, KeyError, TypeError, ValueError) as error:
        raise ModelContractError(f"Stripe run manifest integrity failed: {error}") from error
    parent = named_manifest_record(manifest.get("inputs"), "parent_exact_k_run_manifest.json", "parent exact-K",
                                   error_type=ModelContractError)
    if str(parent.get("sha256", "")).lower() != file_sha256(exact_k_manifest_path).lower():
        raise ModelContractError("Stripe run is not descended from the supplied exact-K manifest")
    summary_record = named_manifest_record(manifest.get("outputs"), "summary.json", "summary", error_type=ModelContractError)
    summary_path = record_path(summary_record, base_dir=base)
    summary = json.loads(summary_path.read_text(encoding="utf-8-sig"))
    seed, source_energy = load_schema5_native_source_state(
        summary, managed.contract, managed.axial_energy_per_charge_v,
    )
    biases = seed.get("stripe_biases_v")
    if not isinstance(biases, list) or len(biases) != 2:
        raise ModelContractError("native Stripe seed must contain two biases")
    angle_degrees = _finite(
        seed.get("nominal_injection_angle_degrees"),
        "native Stripe seed nominal injection angle",
    )
    target_tangent_ratio = math.tan(math.radians(angle_degrees))
    if target_tangent_ratio <= 0.0:
        raise ModelContractError("native Stripe seed injection angle must be positive")
    return (
        (_finite(biases[0], "Stripe set 1 bias"), _finite(biases[1], "Stripe set 2 bias")),
        source_energy,
        target_tangent_ratio,
        {"manifest_sha256": file_sha256(manifest_path).lower(), "summary_sha256": file_sha256(summary_path).lower()},
    )


def load_segmented_operating_authority(
    *,
    contract_path: Path,
    exact_k_manifest_path: Path | None = None,
    stripe_seed_manifest_path: Path | None = None,
    fixed_mirror_stripe_manifest_path: Path | None = None,
) -> tuple[
    _science.SegmentedOperatingContext, tuple[float, float], float, float,
    dict[str, Any], str, Path,
]:
    """Load either supported upstream authority into one P1/P2 context."""
    fixed_mode = fixed_mirror_stripe_manifest_path is not None
    legacy_mode = exact_k_manifest_path is not None or stripe_seed_manifest_path is not None
    if fixed_mode == legacy_mode:
        raise ModelContractError(
            "select exactly one fixed-mirror Stripe or legacy exact-K authority"
        )
    if fixed_mode:
        fixed = load_fixed_mirror_stripe_operating_point(
            fixed_mirror_stripe_manifest_path,
            contract_path,
        )
        contract_target_k = _finite(
            fixed.contract.get("nominal", {}).get("target_drift_period_ratio"),
            "downstream contract target K",
        )
        if fixed.target_period_ratio != contract_target_k:
            raise ModelContractError(
                "fixed-mirror Stripe target K differs from the downstream contract"
            )
        context = _science.SegmentedOperatingContext(
            design=fixed.mirror_design,
            axial_energy_per_charge_v=fixed.axial_energy_per_charge_v,
            contract=fixed.contract,
        )
        slow_energy = fixed.slow_energy_per_charge_v
        return (
            context,
            fixed.stripe_biases_v,
            slow_energy,
            math.sqrt(slow_energy / fixed.axial_energy_per_charge_v),
            {
                "authority_kind": "fixed_grid_mirror_variable_slow_energy_stripe",
                "manifest_sha256": file_sha256(
                    fixed_mirror_stripe_manifest_path
                ).lower(),
                "source_fixed_grid_run_id": fixed.fixed_grid_run_id,
                "source_stripe_run_id": fixed.stripe_run_id,
            },
            "fixed_grid_mirror_variable_slow_energy_stripe",
            fixed_mirror_stripe_manifest_path,
        )
    if exact_k_manifest_path is None or stripe_seed_manifest_path is None:
        raise ModelContractError(
            "legacy exact-K mode requires both mirror and Stripe manifests"
        )
    legacy = load_managed_exact_k_operating_point(
        exact_k_manifest_path, contract_path,
    )
    biases, slow_energy, tangent, identity = _load_stripe_seed(
        stripe_seed_manifest_path,
        exact_k_manifest_path=exact_k_manifest_path,
        managed=legacy,
    )
    return (
        _science.SegmentedOperatingContext(
            design=legacy.design,
            axial_energy_per_charge_v=legacy.axial_energy_per_charge_v,
            contract=legacy.contract,
        ),
        biases,
        slow_energy,
        tangent,
        identity,
        "analytic_mirror_exact_k",
        exact_k_manifest_path,
    )


def validate_accelerator_exit_source_binding(
    *, source_receipt_path: Path, source_handoff_receipt: dict[str, Any],
    managed: ManagedExactKOperatingPoint | _science.SegmentedOperatingContext,
    observation_path: Path | None = None,
    expected_slow_energy_per_charge_v: float | None = None,
    expected_target_k: float | None = None,
    expected_accelerator_y_anchor_mm: float | None = None,
) -> dict[str, Any]:
    """Bind source identity and report, without hiding, its measured exact-K mismatch."""
    try:
        expected_sha = source_handoff_receipt["input"]["accelerator_exit_observation"][
            "source_receipt_sha256"
        ]
        expected_mass = source_handoff_receipt["particle_mass_th"]
        expected_charge = source_handoff_receipt["charge_state"]
    except (KeyError, TypeError) as error:
        raise ModelContractError(
            "accelerator-exit transport-source receipt identity is incomplete"
        ) from error
    actual_sha = file_sha256(source_receipt_path).lower()
    if actual_sha != str(expected_sha).lower():
        raise ModelContractError(
            "accelerator-exit observation does not identify the supplied source receipt"
        )
    try:
        receipt = json.loads(source_receipt_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise ModelContractError("accelerator-exit source receipt is not readable JSON") from error
    legacy_source = (
        isinstance(receipt, dict)
        and receipt.get("role") == "mrtof_accelerator_exit_center_source"
        and receipt.get("qualification") == "source_to_accelerator_exit_diagnostic_input_only"
    )
    current_trial = (
        isinstance(receipt, dict)
        and receipt.get("role") == "mrtof_finite_3d_two_prism_voltage_trial"
        and receipt.get("qualification") == "single_center_trial__not_an_operating_point"
    )
    if (
        not isinstance(receipt, dict)
        or receipt.get("schema_version") != 1
        or receipt.get("status") != "materialized"
        or not (legacy_source or current_trial)
    ):
        raise ModelContractError("accelerator-exit source receipt identity is invalid")
    if (
        _finite(receipt.get("particle_mass_th"), "exit-source particle mass")
        != float(expected_mass)
        or receipt.get("charge_state") != expected_charge
    ):
        raise ModelContractError("accelerator-exit source receipt species is inconsistent")
    source_energy = _finite(
        receipt.get("selected_axial_energy_per_charge_v"),
        "accelerator-exit source selected axial energy",
    )
    if source_energy != managed.axial_energy_per_charge_v:
        raise ModelContractError(
            "accelerator-exit source selected axial energy differs from exact-K"
        )
    pair_identity: dict[str, Any] | None = None
    strict_pair_values = (
        observation_path,
        expected_slow_energy_per_charge_v,
        expected_target_k,
        expected_accelerator_y_anchor_mm,
    )
    if any(value is not None for value in strict_pair_values):
        if any(value is None for value in strict_pair_values):
            raise ModelContractError(
                "fixed-grid accelerator-exit pair identity inputs are incomplete"
            )
        if not current_trial:
            raise ModelContractError(
                "fixed-grid coverage requires a current two-prism trial source receipt"
            )
        expected_slow = _finite(
            expected_slow_energy_per_charge_v, "expected source slow energy",
        )
        expected_k = _finite(expected_target_k, "expected target K")
        expected_anchor = _finite(
            expected_accelerator_y_anchor_mm, "expected accelerator y anchor",
        )
        receipt_slow = _finite(
            receipt.get("source_slow_kinetic_energy_per_charge_v"),
            "accelerator-exit receipt source slow energy",
        )
        receipt_k = _finite(
            receipt.get("target_drift_period_ratio"),
            "accelerator-exit receipt target K",
        )
        receipt_position = receipt.get("source_position_project_mm")
        if not isinstance(receipt_position, list) or len(receipt_position) != 3:
            raise ModelContractError(
                "accelerator-exit receipt source position is incomplete"
            )
        receipt_y = _finite(receipt_position[1], "accelerator-exit receipt source y")
        receipt_offset = _finite(
            receipt.get("source_y_offset_from_accelerator_axis_mm"),
            "accelerator-exit receipt source y offset",
        )
        if (
            not math.isclose(receipt_slow, expected_slow, rel_tol=0.0, abs_tol=1e-12)
            or not math.isclose(receipt_k, expected_k, rel_tol=0.0, abs_tol=1e-12)
        ):
            raise ModelContractError(
                "accelerator-exit receipt differs from the fixed-grid K/slow-energy authority"
            )
        if not math.isclose(
            receipt_y - receipt_offset, expected_anchor, rel_tol=0.0, abs_tol=1e-12,
        ):
            raise ModelContractError(
                "accelerator-exit receipt source position differs from the accelerator y anchor"
            )
        try:
            observation = json.loads(
                observation_path.read_text(encoding="utf-8-sig")
            )
            release = observation["source_release_state"]
            release_position = release["position_mm"]
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as error:
            raise ModelContractError(
                "accelerator-exit observation lacks its source release state"
            ) from error
        release_slow = _finite(
            release.get("kinetic_energy_per_charge_v"),
            "accelerator-exit observation release energy",
        )
        if not isinstance(release_position, list) or len(release_position) != 3:
            raise ModelContractError(
                "accelerator-exit observation release position is incomplete"
            )
        release_y = _finite(
            release_position[1], "accelerator-exit observation release y",
        )
        if (
            not math.isclose(release_slow, expected_slow, rel_tol=0.0, abs_tol=1e-12)
            or not math.isclose(release_y, receipt_y, rel_tol=0.0, abs_tol=1e-12)
        ):
            raise ModelContractError(
                "accelerator-exit observation release state differs from its K/y materialization"
            )
        pair_identity = {
            "target_drift_period_ratio": receipt_k,
            "theoretical_release_slow_energy_seed_per_charge_v": receipt_slow,
            "accelerator_y_anchor_mm": expected_anchor,
            "source_y_offset_mm": receipt_offset,
        }
    try:
        position = source_handoff_receipt["position_mm"]
        components = source_handoff_receipt["kinetic_energy_components_ev"]
        charge = int(source_handoff_receipt["charge_state"])
        z_mm = _finite(position[2], "accelerator-exit source z")
        axial_kinetic_per_charge_v = _finite(
            components["z"], "accelerator-exit axial kinetic energy",
        ) / abs(charge)
    except (KeyError, IndexError, TypeError, ValueError, ZeroDivisionError) as error:
        raise ModelContractError(
            "accelerator-exit transport source lacks its measured axial-energy components"
        ) from error
    mirror_potential_v = axial_potential_v(z_mm, managed.design)
    measured_axial_hamiltonian_v = (
        axial_kinetic_per_charge_v
        + (1.0 if charge > 0 else -1.0) * mirror_potential_v
    )
    result = {
        "sha256": actual_sha,
        "selected_axial_energy_per_charge_v": source_energy,
        "measured_axial_kinetic_energy_per_charge_v": axial_kinetic_per_charge_v,
        "mirror_potential_at_source_v": mirror_potential_v,
        "measured_axial_hamiltonian_per_charge_v": measured_axial_hamiltonian_v,
        "measured_minus_selected_axial_energy_v": (
            measured_axial_hamiltonian_v - source_energy
        ),
        "energy_match_qualification": (
            "diagnostic_only__no_user_authorized_acceptance_tolerance"
        ),
    }
    if pair_identity is not None:
        result["pair_identity"] = pair_identity
        measured_exit_slow = _finite(
            components.get("y"), "accelerator-exit measured slow kinetic energy",
        ) / abs(charge)
        release_seed = pair_identity[
            "theoretical_release_slow_energy_seed_per_charge_v"
        ]
        result["exit_slow_energy_diagnostic"] = {
            "measured_exit_slow_kinetic_energy_per_charge_v": measured_exit_slow,
            "theoretical_release_slow_energy_seed_per_charge_v": release_seed,
            "measured_exit_minus_release_seed_v": measured_exit_slow - release_seed,
            "qualification": (
                "diagnostic_only__no_user_authorized_acceptance_tolerance"
            ),
        }
    return result


_WORKER_CONTEXT: dict[str, Any] = {}


def _initialize_worker(context: dict[str, Any]) -> None:
    global _WORKER_CONTEXT
    _resolve_native_geometry(context["contract"], accelerator_geometry_authority=context["accelerator_geometry_authority"])
    _WORKER_CONTEXT = context


def _evaluate_detailed(pair: tuple[float, float]) -> dict[str, Any]:
    """Use the worker's admitted frozen context for the single pure evaluator."""
    return _science.evaluate_voltage_pair(_WORKER_CONTEXT, pair)



def _evaluate(pair: tuple[float, float]) -> dict[str, Any]:
    """Return the compact JSON-safe coverage record for one voltage pair."""
    record = _evaluate_detailed(pair)
    record.pop("transport_diagnostic", None)
    return record


def run_coverage(*, accelerator_geometry_authority, context: dict[str, Any], sobol_pairs: Sequence[tuple[float, float]], local_pairs: Sequence[tuple[float, float]], worker_count: int) -> dict[str, Any]:
    context = {**context, "accelerator_geometry_authority": accelerator_geometry_authority}
    workers = _positive_integer(worker_count, "worker count")
    tagged = [("sobol", pair) for pair in sobol_pairs] + [("local", pair) for pair in local_pairs]
    if workers == 1:
        _initialize_worker(context)
        evaluated = [_evaluate(pair) for _, pair in tagged]
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_initialize_worker, initargs=(context,)) as pool:
            evaluated = list(pool.map(_evaluate, (pair for _, pair in tagged)))
    sobol_records = [item for (kind, _), item in zip(tagged, evaluated, strict=True) if kind == "sobol"]
    local_records = [item for (kind, _), item in zip(tagged, evaluated, strict=True) if kind == "local"]
    return {
        "sobol": {**_summarize(sobol_records), "samples": sobol_records},
        "local": {**_summarize(local_records), "samples": local_records},
        "combined": _summarize(evaluated),
    }


def _csv_floats(text: str, label: str) -> tuple[float, ...]:
    if not text.strip():
        return ()
    return tuple(_finite(value.strip(), label) for value in text.split(","))



# Explicit scientific closure formerly frozen by the coverage action. Native
# scheduler resources are now selected by the sole RunSession process owner.
_PRISM_SOURCES = ('applications/mr_prism_coverage.py',
 'components/multi_reflection_tof/two_prism_transport.py',
 'components/multi_reflection_tof/prism_voltage_seed.py',
 'applications/mr_prism_source.py',
 'applications/oa_mr_trial.py',
 'contracts/machine_contracts.py',
 'contracts/drift_phase_contract.py',
 'components/multi_reflection_tof/prism_workpoint_math.py',
 'components/multi_reflection_tof/prism_handoff.py',
 'components/multi_reflection_tof/segmented_transport.py',
 'components/multi_reflection_tof/mirror_exact_k.py',
 'results/mr_exact_k_records.py',
 'applications/mr_exact_k.py',
 'io/strict_json.py',
 'components/multi_reflection_tof/fixed_mirror_stripe_operating_point.py',
 'components/multi_reflection_tof/fixed_grid_mirror_stripe_handoff.py',
 'components/multi_reflection_tof/stripe_operating_seed.py',
 'applications/mr_stripe_seed.py',
 'results/mr_stripe_records.py',
 'components/multi_reflection_tof/dual_stripe_l0.py',
 'components/multi_reflection_tof/joint_mirror_stripe_l0.py',
 'components/multi_reflection_tof/mirror_family_receipt.py',
 'components/multi_reflection_tof/mirror_geometry_parameters.py',
 'components/multi_reflection_tof/mirror_l0.py',
 'components/multi_reflection_tof/mirror_l1.py',
 'components/multi_reflection_tof/stripe_shape_selection.py',
 'components/multi_reflection_tof/resolved_geometry.py',
 'components/multi_reflection_tof/accelerator_requirements.py',
 'components/orthogonal_accelerator/two_zone_geometry.py',
 'components/orthogonal_accelerator/accelerator_time_focus.py',
 'components/multi_reflection_tof/geometry_contract.py',
 'contracts/rigid_transform.py',
 'applications/mr_geometry_admission.py',
 'adapters/simion/mr_geometry.py',
 'adapters/simion/gem_primitives.py',
 'adapters/simion/two_zone_electrodes.py',
 'adapters/simion/rectangular_accelerator.py',
 'adapters/simion/bare_three_zone_electrodes.py',
 'components/multi_reflection_tof/physical_model.py',
 'inputs/mr_physical_model.py',
 'components/multi_reflection_tof/physical_model.py',
 'contracts/particle_physics.py',
 'io/file_identity.py',
 'execution/manifest_verification.py',
 'execution/host_resource_scheduler.py',
 'contracts/__init__.py',
 'contracts/native_process_receipt.py',
 'components/multi_reflection_tof/prism_analytic.py',
 'components/multi_reflection_tof/prism_l0.py',
 'components/multi_reflection_tof/prism_voltage_coverage.py',
 'components/multi_reflection_tof/__init__.py',
 'applications/__init__.py',
 'execution/inputs.py',
 'io/manifest_records.py',
 'execution/powershell_action.py',
 'execution/host_resource_python.py')

_TRANSPORT_OPTIONS = (
    ('RelativeTolerance', 'relative-tolerance', 'relative_tolerance'),
    ('AbsoluteTolerance', 'absolute-tolerance', 'absolute_tolerance'),
    ('MaximumStepMmPerSqrtV', 'max-step', 'maximum_step_mm_per_sqrt_v'),
    ('EventSamplesPerStep', 'event-samples-per-step', 'event_samples_per_step'),
    ('RootTimeToleranceMmPerSqrtV', 'root-time-tolerance', 'root_time_tolerance_mm_per_sqrt_v'),
    ('BoundaryRootToleranceMm', 'boundary-root-tolerance', 'boundary_root_tolerance_mm'),
    ('MomentumToleranceSqrtV', 'momentum-tolerance', 'momentum_tolerance_sqrt_v'),
    ('NormalEnergyToleranceV', 'normal-energy-tolerance', 'normal_energy_tolerance_v'),
    ('MaximumSteps', 'maximum-steps', 'maximum_steps'),
)


def _read_action_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _action_record(record, base):
    from msplatform.io.manifest_records import record_path, verify_record
    path = record_path(record, base_dir=base)
    resolved = dict(record, path=str(path))
    verify_record('prism action source', resolved)
    return resolved


def _coverage_inputs(arguments):
    """Select only the two actually consumed OA outputs and named authorities."""
    from importlib.resources import files
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.manifest_records import file_record, require_completed_terminal_publication
    contract = Path(arguments.get('ContractPath') or str(files('msplatform.components.multi_reflection_tof').joinpath('config/mr_physical_model_v2.json')))
    model = read_current_physical_model(contract)
    fixed = bool(arguments.get('FixedMirrorStripeRunManifest'))
    legacy = bool(arguments.get('ExactKRunManifest') or arguments.get('StripeSeedRunManifest'))
    if fixed == legacy:
        raise ValueError('Specify either -FixedMirrorStripeRunManifest or both -ExactKRunManifest and -StripeSeedRunManifest.')
    if legacy and not (arguments.get('ExactKRunManifest') and arguments.get('StripeSeedRunManifest')):
        raise ValueError('Legacy mode requires both -ExactKRunManifest and -StripeSeedRunManifest.')
    manifest_path = Path(arguments['AcceleratorExitRunManifest']).resolve(strict=True)
    require_completed_terminal_publication(manifest_path)
    manifest = _read_action_json(manifest_path)
    if (manifest.get('schema_version') != 2 or manifest.get('project') != 'instrument_assembly'
            or manifest.get('status') != 'success' or manifest.get('mode') != 'oa_mr'):
        raise ValueError('Accelerator-exit parent must be one successful finite-3D two-prism trial.')
    # The strict one-read author record proves the present bytes; enrich only
    # its process FileRecord facts without reading or hashing the model again.
    selected = {'physical_model': (dict(model.source_record, exists=True, retention_role='required_evidence'), 'mr_physical_model_v2.json'),
                'parent_accelerator_exit_run_manifest': (file_record(manifest_path, 'required_evidence'), 'parent_accelerator_exit_run_manifest.json')}
    for key, names in (
        ('accelerator_exit_observation', ('accelerator_exit_observation.json', 'two_prism_trial_observation.json')),
        ('accelerator_exit_source_receipt', ('accelerator_exit_source_receipt.json', 'two_prism_trial_materialization.json')),
    ):
        records = [record for record in manifest.get('outputs', []) if Path(str(record.get('path', ''))).name in names]
        if len(records) != 1:
            raise ValueError('Accelerator-exit manifest must declare exactly one supported N=1 ' + key + ' output.')
        selected[key] = (_action_record(records[0], manifest_path.parent), key + '.json')
    for key, parameter in (('parent_fixed_mirror_stripe_run_manifest', 'FixedMirrorStripeRunManifest'),) if fixed else (
        ('parent_exact_k_run_manifest', 'ExactKRunManifest'), ('parent_stripe_seed_run_manifest', 'StripeSeedRunManifest')):
        selected[key] = (file_record(Path(arguments[parameter]).resolve(strict=True), 'required_evidence'), key + '.json')
    selected['accelerator_component_contract'] = (file_record(Path(arguments['AcceleratorComponentContractPath']).resolve(strict=True), 'required_evidence'), 'oa_component_contract.json')
    return selected


def _freeze_action_inputs(session, selected, source_paths, stack):
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record, guarded_input_records
    package = Path(__file__).resolve().parents[1]
    source_records = [file_record(package / name, 'required_evidence') for name in source_paths]
    records = [record for record, _ in selected.values()] + source_records
    # Hold both original authorities and the real installed scientific code until
    # the process and publication selection have completed; copies are evidence.
    stack.enter_context(guarded_input_records(records,
        output_paths=[session.input_dir / name for _, name in selected.values()]))
    frozen = {}
    frozen_records = []
    for key, (record, name) in selected.items():
        destination = session.declare_file(session.input_dir / name, 'required_evidence')
        copied = freeze_file(Path(record['path']), destination, retention_role='required_evidence')
        if copied['bytes'] != record['bytes'] or copied['sha256'].upper() != record['sha256'].upper():
            raise ValueError('Frozen prism source differs from its selected record: ' + key)
        session.add_input(key, copied)
        frozen_records.append(copied)
        frozen[key] = destination
    source_dir = session.input_dir / 'source'
    source_dir.mkdir(exist_ok=True)
    for index, record in enumerate(source_records, 1):
        key = f'analytic_source_{index:02d}'
        destination = session.declare_file(source_dir / f'source_{index:02d}.py', 'required_evidence')
        copied = freeze_file(Path(record['path']), destination, retention_role='required_evidence')
        session.add_input(key, copied)
        frozen_records.append(copied)
    return frozen, [*records, *frozen_records]


def _authority_arguments(frozen):
    if 'parent_fixed_mirror_stripe_run_manifest' in frozen:
        return ['--fixed-mirror-stripe-manifest', str(frozen['parent_fixed_mirror_stripe_run_manifest'])]
    return ['--exact-k-manifest', str(frozen['parent_exact_k_run_manifest']),
            '--stripe-seed-manifest', str(frozen['parent_stripe_seed_run_manifest'])]


def _transport_arguments(arguments):
    argv = [value for parameter, option, _ in _TRANSPORT_OPTIONS
            for value in ('--' + option, str(arguments[parameter]))]
    return argv + ['--stage-a-maximum-reduced-time', str(arguments['StageAMaximumReducedTimeMmPerSqrtV']),
                   '--stage-b-maximum-reduced-time', str(arguments['StageBMaximumReducedTimeMmPerSqrtV'])]


def _transport_parameters(arguments):
    return {key: arguments[parameter] for parameter, _, key in _TRANSPORT_OPTIONS}


def _run_analysis(session, *, module, operation, argv, parameters, limits, records):
    from msplatform.execution import powershell_action as transport
    from msplatform.execution.recorded_file_removal import write_json_atomic
    config = _read_action_json(session.run_config)
    config['parameters'] = parameters
    write_json_atomic(session.run_config, config)
    session.run_process(operation, executable=session.context.python_executable,
        arguments=['-I', '-B', '-m', module, *argv], role='GATE', stage='theory_compute', limits=limits,
        environment={name: '1' for name in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')},
        immutable_input_records=transport.unique_records(records))
    summary = _read_action_json(session.artifact_run_dir / 'summary.json')
    if summary.get('status') != 'failed':
        summary = dict(summary, scientific_status=summary['status'])
    return transport.result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success')


def _failed_action(session, role, stage, failure):
    from msplatform.execution.powershell_action import declare_files
    from msplatform.execution.recorded_file_removal import write_json_atomic
    summary = session.declare_file(session.artifact_run_dir / 'summary.json', 'required_evidence')
    from msplatform.execution.processes import ProcessExecutionError
    existing = _read_action_json(summary) if summary.is_file() else None
    if not (isinstance(failure, ProcessExecutionError) and isinstance(existing, dict)
            and existing.get('status') == 'failed' and existing.get('role') == role):
        write_json_atomic(summary, dict(schema_version=1, role=role, status='failed', failure_stage=stage, reason=str(failure)))
    failure.failure_output_paths = declare_files(session)


def _coverage_action(session, *, arguments, limits, source_records):
    from contextlib import ExitStack
    stage = 'verify_inputs'
    try:
        bounds = [arguments.get(name) for name in ('P1MinimumV', 'P1MaximumV', 'P2MinimumV', 'P2MaximumV')]
        explicit = sum(value is not None for value in bounds)
        if explicit not in (0, 4):
            raise ValueError('Supply all four P1/P2 bound overrides, or omit all four to use the contract-owned initial window.')
        selected = _coverage_inputs(arguments)
        stage = 'freeze_inputs'
        with ExitStack() as stack:
            frozen, records = _freeze_action_inputs(session, selected, _PRISM_SOURCES, stack)
            argv = ['--accelerator-component-contract', str(frozen['accelerator_component_contract']),
                    '--accelerator-geometry-profile-id', arguments['AcceleratorGeometryProfileId'],
                    '--contract', str(frozen['physical_model']),
                    '--accelerator-exit-observation', str(frozen['accelerator_exit_observation']),
                    '--expected-observation-sha256', selected['accelerator_exit_observation'][0]['sha256'].lower(),
                    '--accelerator-exit-source-receipt', str(frozen['accelerator_exit_source_receipt']),
                    '--source-receipt-output', str(session.result_dir / 'accelerator_exit_transport_source.json'),
                    '--output', str(session.artifact_run_dir / 'summary.json'),
                    '--sobol-sample-count', str(arguments['SobolSampleCount']),
                    '--local-p1-values-v=' + ','.join(str(v) for v in arguments['LocalP1ValuesV']),
                    '--local-p2-values-v=' + ','.join(str(v) for v in arguments['LocalP2ValuesV']),
                    '--worker-count', str(arguments['WorkerCount']), *_transport_arguments(arguments), *_authority_arguments(frozen)]
            if explicit:
                argv += [value for option, bound in zip(('p1-min-v','p1-max-v','p2-min-v','p2-max-v'), bounds, strict=True)
                         for value in ('--' + option, str(bound))]
            parameters = dict(
                accelerator_geometry_profile_id=arguments['AcceleratorGeometryProfileId'],
                accelerator_exit_consumer_projection='parent_identity_and_two_consumed_outputs__unconsumed_records_not_asserted',
                requested_p1_bounds_v=bounds[:2] if explicit else None,
                requested_p2_bounds_v=bounds[2:] if explicit else None,
                voltage_domain_source='explicit_signed_override' if explicit else 'contract_current_initial_search_window',
                sobol_sample_count=arguments['SobolSampleCount'], local_p1_values_v=arguments['LocalP1ValuesV'],
                local_p2_values_v=arguments['LocalP2ValuesV'], worker_count=arguments['WorkerCount'],
                transport_numerics=_transport_parameters(arguments),
                stage_a_maximum_reduced_time_mm_per_sqrt_v=arguments['StageAMaximumReducedTimeMmPerSqrtV'],
                stage_b_maximum_reduced_time_mm_per_sqrt_v=arguments['StageBMaximumReducedTimeMmPerSqrtV'],
                solver_execution='none', qualification='solver_neutral_topology_coverage_only__not_a_voltage_solution')
            stage = 'segmented_transport_coverage'
            return _run_analysis(session, module=__name__, operation='coverage_action', argv=argv,
                                 parameters=parameters, limits=limits, records=[*source_records, *records])
    except BaseException as failure:
        _failed_action(session, 'mrtof_two_prism_segmented_voltage_branch_coverage', stage, failure)
        from msplatform.execution.processes import ProcessExecutionError
        if isinstance(failure, ProcessExecutionError):
            from msplatform.execution.powershell_action import result
            return result(session, _read_action_json(session.artifact_run_dir / 'summary.json'), 'failed')
        raise

def execute_coverage(context: ExecutionContext, *, artifact_store: ArtifactStore, run_id: str,
                     arguments: Mapping[str, Any], policy: Mapping[str, Any], retention: Mapping[str, Any],
                     limits: Mapping[str, Any], committed_new_bytes: int) -> dict:
    """Launch this measured prism calculation in its existing parent Store scope."""
    from functools import partial
    from msplatform.execution import powershell_action as transport
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.io.manifest_records import file_record

    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR scientific children require the active condition Store scope')
    if arguments.get('RunId') != run_id:
        raise ValueError('MR prism action RunId differs from its Store identity')
    action_record = file_record(Path(__file__), 'required_evidence')
    records = [*transport.argument_file_records(arguments),
               file_record(Path(__file__), 'required_evidence'), action_record]
    return run_managed_stage(context,
        descriptor=dict(project='multi_reflection_tof', mode='two_prism_segmented_voltage_branch_coverage', software=['Python 3.11', 'SciPy']),
        run_id=run_id, payload=dict(store_managed=True, scientific_child='two_prism_segmented_voltage_branch_coverage'),
        committed_new_bytes=committed_new_bytes,
        commitment_inputs=[policy, *records],
        retention=retention, expected_operation_ids=['coverage_action'], operation_dependencies={},
        action=partial(_coverage_action, arguments=arguments, limits=limits, source_records=records),
        action_record=action_record,
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
        artifact_store=artifact_store)


def main() -> None:
    ensure_heavy_entry(
        "msplatform.applications.mr_prism_coverage",
        role="GATE", stage="theory_compute",
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("--accelerator-component-contract", type=Path, required=True)
    parser.add_argument("--accelerator-geometry-profile-id", required=True)
    parser.add_argument("--contract", type=Path, required=True)
    authority = parser.add_mutually_exclusive_group(required=True)
    authority.add_argument("--exact-k-manifest", type=Path)
    authority.add_argument("--fixed-mirror-stripe-manifest", type=Path)
    parser.add_argument("--stripe-seed-manifest", type=Path)
    parser.add_argument("--accelerator-exit-observation", type=Path, required=True)
    parser.add_argument("--accelerator-exit-source-receipt", type=Path, required=True)
    parser.add_argument("--expected-observation-sha256", required=True)
    parser.add_argument("--source-receipt-output", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--p1-min-v", type=float)
    parser.add_argument("--p1-max-v", type=float)
    parser.add_argument("--p2-min-v", type=float)
    parser.add_argument("--p2-max-v", type=float)
    parser.add_argument("--sobol-sample-count", type=int, required=True)
    parser.add_argument("--local-p1-values-v", required=True)
    parser.add_argument("--local-p2-values-v", required=True)
    parser.add_argument("--worker-count", type=int, required=True)
    parser.add_argument("--relative-tolerance", type=float, required=True)
    parser.add_argument("--absolute-tolerance", type=float, required=True)
    parser.add_argument("--max-step", type=float, required=True)
    parser.add_argument("--event-samples-per-step", type=int, required=True)
    parser.add_argument("--root-time-tolerance", type=float, required=True)
    parser.add_argument("--boundary-root-tolerance", type=float, required=True)
    parser.add_argument("--momentum-tolerance", type=float, required=True)
    parser.add_argument("--normal-energy-tolerance", type=float, required=True)
    parser.add_argument("--maximum-steps", type=int, required=True)
    parser.add_argument("--stage-a-maximum-reduced-time", type=float, required=True)
    parser.add_argument("--stage-b-maximum-reduced-time", type=float, required=True)
    args = parser.parse_args()
    accelerator_geometry_authority = read_accelerator_geometry_authority(
        read_current_physical_model(args.contract).document,
        component_contract_path=args.accelerator_component_contract,
        geometry_profile_id=args.accelerator_geometry_profile_id,
    )

    (
        managed, stripe_biases, source_energy, target_tangent_ratio,
        stripe_identity, operating_authority_kind, operating_authority_path,
    ) = load_segmented_operating_authority(
        contract_path=args.contract,
        exact_k_manifest_path=args.exact_k_manifest,
        stripe_seed_manifest_path=args.stripe_seed_manifest,
        fixed_mirror_stripe_manifest_path=args.fixed_mirror_stripe_manifest,
    )
    species = managed.contract.get("particle_source", {}).get("species", {})
    mass = _finite(species.get("mass_th"), "contract particle mass")
    charge = species.get("charge_e")
    if type(charge) is not int or charge == 0:
        raise ModelContractError("contract particle charge must be a nonzero integer")
    explicit_bounds = (
        args.p1_min_v, args.p1_max_v, args.p2_min_v, args.p2_max_v,
    )
    if all(value is None for value in explicit_bounds):
        p1_bounds, p2_bounds = two_prism_initial_search_bounds(
            managed.contract, charge_state=charge,
        )
        voltage_domain_source = "contract_current_initial_search_window"
    elif any(value is None for value in explicit_bounds):
        raise ModelContractError(
            "explicit P1/P2 coverage bounds must supply all four endpoints"
        )
    else:
        p1_bounds = (args.p1_min_v, args.p1_max_v)
        p2_bounds = (args.p2_min_v, args.p2_max_v)
        validate_two_prism_voltage_polarity_domain(
            managed.contract,
            charge_state=charge,
            p1_bounds_v=p1_bounds,
            p2_bounds_v=p2_bounds,
        )
        voltage_domain_source = "explicit_signed_override"
    source, source_receipt = materialize_accelerator_exit_transport_source(
        observation_path=args.accelerator_exit_observation,
        expected_observation_sha256=args.expected_observation_sha256,
        expected_particle_mass_th=mass, expected_charge_state=charge,
        receipt_path=args.source_receipt_output,
    )
    source_binding = validate_accelerator_exit_source_binding(
        source_receipt_path=args.accelerator_exit_source_receipt,
        source_handoff_receipt=source_receipt, managed=managed,
        observation_path=(
            args.accelerator_exit_observation
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_slow_energy_per_charge_v=(
            source_energy
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_target_k=(
            _finite(
                managed.contract.get("nominal", {}).get("target_drift_period_ratio"),
                "downstream contract target K",
            )
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
        expected_accelerator_y_anchor_mm=(
            _finite(
                managed.contract.get("accelerator", {}).get("focus_y_anchor", {}).get("project_y_mm"),
                "downstream contract accelerator y anchor",
            )
            if operating_authority_kind == "fixed_grid_mirror_variable_slow_energy_stripe"
            else None
        ),
    )
    prism_ids = (
        int(managed.contract["prism_transport"]["first_prism"]["electrode_id"]),
        int(managed.contract["prism_transport"]["second_prism"]["electrode_id"]),
    )
    numerics = TransportNumerics(
        args.relative_tolerance, args.absolute_tolerance, args.max_step,
        args.event_samples_per_step, args.root_time_tolerance,
        args.boundary_root_tolerance, args.momentum_tolerance,
        args.normal_energy_tolerance, args.maximum_steps,
    )
    _, residual_scales = natural_two_prism_scales(managed.contract)
    context = {
        "contract": managed.contract, "source": source, "mass": mass, "charge": charge,
        "mirror_design": managed.design, "axial_energy": managed.axial_energy_per_charge_v,
        "slow_energy": source_energy, "stripe_biases": stripe_biases, "prism_ids": prism_ids,
        "target_tangent_ratio": target_tangent_ratio,
        "numerics": numerics, "stage_a": _finite(args.stage_a_maximum_reduced_time, "stage A maximum time"),
        "stage_b": _finite(args.stage_b_maximum_reduced_time, "stage B maximum time"),
        "residual_scales": tuple(residual_scales),
    }
    sobol_pairs = _science.deterministic_sobol_voltage_pairs(
        p1_bounds_v=p1_bounds, p2_bounds_v=p2_bounds,
        sample_count=args.sobol_sample_count,
    )
    local_p1 = _csv_floats(args.local_p1_values_v, "local P1 voltage")
    local_p2 = _csv_floats(args.local_p2_values_v, "local P2 voltage")
    local_pairs = tuple((p1, p2) for p1 in local_p1 for p2 in local_p2)
    coverage = run_coverage(context=context, sobol_pairs=sobol_pairs, local_pairs=local_pairs, worker_count=args.worker_count, accelerator_geometry_authority=accelerator_geometry_authority)
    output = {
        "schema_version": 1,
        "role": "mrtof_two_prism_segmented_voltage_branch_coverage",
        "status": "coverage_complete",
        "qualification": "solver_neutral_topology_coverage_only__not_a_voltage_solution",
        "inputs": {
            "contract_sha256": file_sha256(args.contract).lower(),
            "operating_authority_kind": operating_authority_kind,
            "operating_authority_manifest_sha256": file_sha256(
                operating_authority_path
            ).lower(),
            "stripe_seed": stripe_identity,
            "accelerator_exit_observation_sha256": file_sha256(args.accelerator_exit_observation).lower(),
            "accelerator_exit_source_receipt": source_binding,
            "source_receipt_sha256": file_sha256(args.source_receipt_output).lower(),
        },
        "frozen_state": {
            "particle_mass_th": mass, "charge_state": charge,
            "source": asdict(source), "selected_axial_energy_per_charge_v": managed.axial_energy_per_charge_v,
            "source_slow_energy_per_charge_v": source_energy, "stripe_biases_v": list(stripe_biases),
            "target_p2_reference_tangent_ratio": target_tangent_ratio,
            "source_observation_input": source_receipt["input"],
            "accelerator_geometry_authority": accelerator_geometry_authority,
        },
        "controls": {
            "sobol": {"scramble": False, "sample_count": len(sobol_pairs), "p1_bounds_v": list(p1_bounds), "p2_bounds_v": list(p2_bounds), "voltage_domain_source": voltage_domain_source},
            "local_cartesian_values_v": {"p1": list(local_p1), "p2": list(local_p2)},
            "worker_count": args.worker_count, "transport_numerics": asdict(numerics),
            "stage_a_maximum_reduced_time_mm_per_sqrt_v": args.stage_a_maximum_reduced_time,
            "stage_b_maximum_reduced_time_mm_per_sqrt_v": args.stage_b_maximum_reduced_time,
            "residual_names": list(RESIDUAL_NAMES), "residual_scales": list(residual_scales),
            "residual_scale_authority": "contract_natural_two_prism_scales",
        },
        "coverage": coverage,
        "limitations": [
            "Independent sign enclosure by both residual ranges does not prove a common two-dimensional root.",
            "This hard-boundary two-dimensional diagnostic does not qualify finite-3D fields or a time platform.",
        ],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(
        "MRTOF_TWO_PRISM_SEGMENTED_COVERAGE_ANALYSIS=PASS "
        f"sobol={len(sobol_pairs)} local={len(local_pairs)}"
    )


if __name__ == "__main__":
    main()
