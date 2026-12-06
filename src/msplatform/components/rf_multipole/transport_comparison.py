"""RF-specific cross-solver acceptance; recorded-event math stays neutral."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from msplatform.analysis.particle_state_comparison import (
    aggregate_comparison, aggregate_handoff, pair_event_census, source_id_evidence,
)


def _within(value: float | None, maximum: float) -> bool:
    return value is not None and value <= maximum


def validate_transport_mode(mode: dict, expected_mode: str) -> None:
    """Admit the current RF author revision; archived author bytes are read-only."""
    if (not isinstance(mode, dict) or type(mode.get("schema_version")) is not int
            or mode["schema_version"] != 2 or mode.get("mode") != expected_mode
            or expected_mode not in {"transport_no_collision", "transport_interface_readiness"}
            or mode.get("status") != "cross_solver_qualification_pending"
            or "candidate_acceptance_targets" in mode):
        raise ValueError("Current RF transport mode author schema2 required")
    if expected_mode == "transport_interface_readiness" and not isinstance(mode.get("interface_acceptance_targets"), dict):
        raise ValueError("Current interface_acceptance_targets are required")

def _no_collision_gates(
    *, mode: dict[str, Any], resolved: dict[str, Any], policy: dict[str, Any],
    particle_count: int, paired: int, comsol: dict[str, Any], simion: dict[str, Any],
    comparison: dict[str, Any], eligible: bool,
) -> tuple[int, dict[str, bool]]:
    if policy.get("role") != "repository_particle_count_policy":
        raise ValueError("particle-count policy identity differs")
    minimum = int(policy["functional_check_count"])
    if not eligible:
        return minimum, {}
    numerics = mode["numerics"]
    maximum_radius = max(
        float(comsol["max_rod_radius_mm"]), float(simion["max_rod_radius_mm"])
    ) if comsol["max_rod_radius_mm"] is not None and simion["max_rod_radius_mm"] is not None else None
    return minimum, {
        "full_handoff_pairing": paired == particle_count,
        "minimum_transmission_comsol": float(comsol["transmission"]) >= numerics["minimum_expected_transmission"],
        "minimum_transmission_simion": float(simion["transmission"]) >= numerics["minimum_expected_transmission"],
        "transmission": comparison["transmission_absolute_difference"] <= numerics["cross_solver_transmission_absolute_tolerance"],
        "mean_tof": _within(comparison["mean_tof_relative_difference"], numerics["cross_solver_relative_mean_tof_tolerance"]),
        "confinement": maximum_radius is not None and maximum_radius < resolved["geometry_mm"]["inscribed_radius_r0"],
    }

def _interface_gates(
    *, mode: dict[str, Any], particle_count: int, comsol: dict[str, Any],
    simion: dict[str, Any], comparison: dict[str, Any], eligible: bool,
) -> tuple[int, dict[str, bool]]:
    minimum = int(mode["numerics"]["minimum_diagnostic_particles"])
    if not eligible:
        return minimum, {}
    targets = mode["interface_acceptance_targets"]
    return minimum, {
        "minimum_transmission_comsol": float(comsol["transmission"]) >= targets["minimum_transmission"],
        "minimum_transmission_simion": float(simion["transmission"]) >= targets["minimum_transmission"],
        "transmission": _within(comparison["transmission_absolute_difference"], targets["cross_solver_transmission_absolute_difference"]),
        "mean_tof": _within(comparison["mean_tof_relative_difference"], targets["cross_solver_relative_mean_tof_difference"]),
        "rms_radius": _within(comparison["rms_radius_relative_difference"], targets["cross_solver_relative_rms_output_radius_difference"]),
        "rms_divergence": _within(comparison["rms_divergence_relative_difference"], targets["cross_solver_relative_rms_divergence_difference"]),
        "mean_energy": _within(comparison["mean_energy_relative_difference"], targets["cross_solver_relative_mean_energy_difference"]),
    }


def evaluate_cross_solver(left, right, mode: dict, particle_count: int, *, resolved=None, policy=None, inputs=None):
    """Apply the existing two distinct scientific contracts to admitted event tables."""
    scientific_mode = mode.get("mode")
    if scientific_mode not in {"transport_no_collision", "transport_interface_readiness"}:
        raise ValueError("unsupported cross-solver mode contract")
    validate_transport_mode(mode, scientific_mode)
    if type(particle_count) is not int or particle_count <= 0:
        raise ValueError("particle source is empty")
    if scientific_mode == "transport_no_collision":
        if resolved is None or policy is None:
            raise ValueError("no-collision comparison requires resolved design and count policy")
        if resolved.get("role") != "multipole_resolved_design_do_not_edit":
            raise ValueError("resolved physical authority role differs")
    source = source_id_evidence(left, right, particle_count)
    census, residuals = pair_event_census(left, right, set(range(1, particle_count+1)))
    comsol, simion = aggregate_handoff(left, particle_count), aggregate_handoff(right, particle_count)
    comparison = aggregate_comparison(comsol, simion, residuals)
    if scientific_mode == "transport_no_collision":
        minimum = int(policy["functional_check_count"])
        eligible = bool(source["valid"]) and particle_count >= minimum
        minimum, gates = _no_collision_gates(mode=mode, resolved=resolved, policy=policy,
            particle_count=particle_count, paired=len(residuals), comsol=comsol, simion=simion,
            comparison=comparison, eligible=eligible)
        role = "rf_quadrupole_no_collision_cross_solver_result"
        extra = {"minimum_functional_particles": minimum}
    else:
        minimum = int(mode["numerics"]["minimum_diagnostic_particles"])
        eligible = bool(source["valid"]) and particle_count >= minimum
        minimum, gates = _interface_gates(mode=mode, particle_count=particle_count, comsol=comsol,
            simion=simion, comparison=comparison, eligible=eligible)
        role = "rf_quadrupole_interface_readiness_cross_solver_result"
        extra = {"minimum_diagnostic_particles": minimum,
                 "target_policy": mode["interface_acceptance_targets"].get("policy")}
    status = "NOT_EVALUATED" if not eligible else "PASS" if all(gates.values()) else "FAIL"
    result = dict(schema_version=3, role=role, mode=scientific_mode, status=status,
        execution_status="success", claim_status=mode.get("status"), particles=particle_count,
        **extra, sample_size_eligible=eligible, source_evidence=source,
        paired_handoff_particles=len(residuals), inputs=inputs or {},
        solvers={"COMSOL": comsol, "SIMION": simion}, comparison=comparison, gates=gates)
    return result, census


def paired_binding_evidence(configs, paths, *, policy_path, explicit_ion11=None):
    """Recompute both existing representations and compare their admitted provenance."""
    from msplatform.components.rf_multipole.particle_source_binding import resolve_binding
    from msplatform.io.file_identity import file_sha256

    if configs['COMSOL']['operating_point'] != configs['SIMION']['operating_point']:
        raise ValueError('COMSOL and SIMION operating points differ.')
    bindings = {}
    typed_authority = ('canonical_table_format', 'canonical_states_sha256', 'ordered_particle_ids_sha256')
    provenance_fields = (
        'source_sample_family_sha256', 'source_family_sha256', 'distribution_sha256', 'latent_sha256',
        'coordinate_mapping_version', 'operating_point_id', 'particle_count', 'representation',
        'consumed_sha256', 'ion11_sha256', 'canonical10_sha256', 'representation_equivalence',
    )
    parents = ('n1000_parent', 'ion11_n1000_parent', 'canonical10_n1000_parent')
    for solver, role, representation in (
        ('COMSOL', 'rf_quadrupole_comsol_run_config', 'ion11'),
        ('SIMION', 'rf_quadrupole_simion_run_config', 'canonical10'),
    ):
        config, selected = configs[solver], paths[solver]
        if config.get('role') != role or config.get('mode') != 'transport_interface_readiness':
            raise ValueError('Particle identity accepts only interface transport run-config roles.')
        if selected['particle_table'] != selected['consumed_particle_table']:
            raise ValueError(f'{solver} particle_table is not its declared consumed file.')
        binding = resolve_binding(selected['particle_bundle_metadata'], selected['particle_source_family'],
            selected['particle_source_distribution'], selected['resolved_design'], config['operating_point'],
            int(config['particles']), representation, selected['particle_table'], policy_path=policy_path)
        if binding['representation_equivalence'] != 'PASS' or binding['representation'] != representation:
            raise ValueError(f'{solver} paired representation equivalence is invalid.')
        for key, bound in (('source_canonical10', 'canonical10_path'), ('source_ion11', 'ion11_path')):
            if selected[key].resolve() != Path(binding[bound]):
                raise ValueError(f'{solver} {key} is not its declared paired source artifact.')
        provenance = config.get('provenance', {})
        for field in typed_authority:
            if provenance.get(field) != binding[field]:
                raise ValueError(f'{solver} run provenance differs from recomputed {field}.')
        for field in provenance_fields:
            if field not in config.get('provenance', {}) or str(config['provenance'][field]) != str(binding[field]):
                raise ValueError(f'{solver} run provenance differs from recomputed {field}.')
        for field in parents:
            if field not in config['provenance'] or config['provenance'][field] != binding[field]:
                raise ValueError(f'{solver} {field} identity differs.')
        bindings[solver] = binding
    for field in ('bundle_metadata_sha256', 'source_sample_family_sha256', 'source_family_sha256',
        'distribution_sha256', 'latent_sha256', 'coordinate_mapping_version', 'operating_point_id',
        'particle_count', 'ion11_sha256', 'canonical10_sha256', 'representation_equivalence',
        'ion11_n1000_parent', 'canonical10_n1000_parent', *typed_authority):
        if bindings['COMSOL'][field] != bindings['SIMION'][field]:
            raise ValueError(f'COMSOL and SIMION paired source identity differs at {field}.')
    if explicit_ion11 is not None and file_sha256(explicit_ion11).upper() != bindings['COMSOL']['ion11_sha256'].upper():
        raise ValueError('Explicit ION11 table differs from the paired source binding.')
    return bindings


def resolved_drive(designs, hashes):
    """Require exact resolved physical identity and the original finite RF drive."""
    import math

    values = {}
    for solver, design in designs.items():
        drive = design['drive']
        for field in ('rf_amplitude_V_zero_to_peak_per_group', 'frequency_Hz'):
            if type(drive.get(field)) not in (int, float) or not math.isfinite(drive[field]):
                raise ValueError(f'{solver} resolved drive lacks finite numeric {field}.')
        if drive['frequency_Hz'] <= 0:
            raise ValueError(f'{solver} resolved drive frequency_Hz must be positive.')
        values[solver] = (drive['rf_amplitude_V_zero_to_peak_per_group'], drive['frequency_Hz'])
    if hashes['COMSOL'] != hashes['SIMION'] or values['COMSOL'] != values['SIMION']:
        raise ValueError('COMSOL and SIMION frozen resolved designs or drive values differ.')
    return values['COMSOL'][1]


def no_collision_identity(configs, selected, particle_count):
    from msplatform.io.file_identity import file_sha256
    for solver, role in (('COMSOL', 'multipole_resolved_comsol_run_config'),
                         ('SIMION', 'multipole_resolved_simion_run_config')):
        config = configs[solver]
        if config.get('role') != role or config.get('mode') != 'resolved_design_transport':
            raise ValueError('No-collision comparison accepts only resolved multipole transport runs.')
        if config['parameters']['design_profile_id'] != 'official_transport':
            raise ValueError('No-collision source run design profile is not official_transport.')
    for field in ('parent_resolved_design_sha256', 'particle_source_sha256', 'source_family_sha256', 'operating_point_id'):
        if configs['COMSOL']['provenance'][field] != configs['SIMION']['provenance'][field]:
            raise ValueError(f'No-collision source provenance differs at {field}.')
    for name, message in (('multipole_resolved_design', 'resolved designs'), ('particle_source', 'particle files')):
        if file_sha256(selected['COMSOL'][name]) != file_sha256(selected['SIMION'][name]):
            raise ValueError(f'No-collision source {message} differ.')
    count = int(particle_count)
    if count <= 0:
        raise ValueError('No-collision particle source count is missing or empty.')
    return count
