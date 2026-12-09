"""Construct and compare bare-mirror period diagnostics from frozen records.

The comparison keeps the manufactured three-dimensional electrodes and the
accepted mirror voltages, but grounds both Stripe sets and both prisms.  It is
therefore a finite-geometry mirror diagnostic, not a complete-analyser result.
"""
from __future__ import annotations

import math
import copy
import re
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.strict_json import load_json_object


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ContractError(f"{label} must be finite")
    return float(value)


_ENERGY_REFERENCE_FIELDS = frozenset(('reference_energy_ev', 'launch_energy_ev',
                                      'nominal_readback_delta_ev', 'relativity'))


def validate_energy_reference(event: Mapping, nominal: float, *, required: bool = False) -> bool:
    """Validate independently recorded native launch evidence, retaining legacy events."""
    present = _ENERGY_REFERENCE_FIELDS.intersection(event)
    if not present:
        if required:
            raise ContractError('native launch energy reference is required')
        return False
    if present != _ENERGY_REFERENCE_FIELDS:
        raise ContractError('native launch energy reference is incomplete')
    reference = _finite(event['reference_energy_ev'], 'native reference energy')
    actual = _finite(event['launch_energy_ev'], 'native launch energy')
    delta = _finite(event['nominal_readback_delta_ev'], 'native nominal readback delta')
    relativity = event['relativity']
    if type(relativity) is not int or relativity not in (0, 1):
        raise ContractError('native relativity must be 0 or 1')
    if delta != reference - _finite(nominal, 'nominal energy') or abs(actual - reference) > 1e-9:
        raise ContractError('native launch energy differs from independent reference')
    return True


def build_period_probe_contract(*, energy_centers_ev, derivative_step_ev, nominal_energy_ev,
                                particle_mass_th, particle_charge_e, probe_y_mm,
                                mirror_voltages_v, theory_periods_us,
                                theory_normalized_period_slopes_per_v, source_records,
                                source_particle_id, time_of_birth_us):
    """Prepare explicit bare-mirror probes without executing or writing a flight."""
    centers = [_finite(value, "energy center") for value in energy_centers_ev]
    step = _finite(derivative_step_ev, "derivative step")
    nominal = _finite(nominal_energy_ev, "nominal energy")
    mass = _finite(particle_mass_th, "particle mass")
    charge = _finite(particle_charge_e, "particle charge")
    y = _finite(probe_y_mm, "probe y")
    birth = _finite(time_of_birth_us, "birth time")
    volts = [_finite(value, "mirror voltage") for value in mirror_voltages_v]
    slopes = [_finite(value, "theory slope") for value in theory_normalized_period_slopes_per_v]
    if (len(centers) != 3 or centers != sorted(set(centers)) or step <= 0 or nominal != centers[1]
            or mass <= 0 or charge <= 0 or birth != 0.0 or len(volts) != 5 or volts[0] != 0 or len(slopes) != 3
            or type(source_particle_id) is not int or source_particle_id <= 0):
        raise ContractError("period probe science identity is invalid")
    if not isinstance(source_records, Mapping) or not source_records:
        raise ContractError("period probe requires explicit source records")
    from msplatform.io.manifest_records import validate_file_record
    sources = {name: dict(validate_file_record(record, "period probe source"))
               for name, record in source_records.items() if isinstance(name, str) and name}
    if len(sources) != len(source_records):
        raise ContractError("period probe source names are invalid")
    energies = sorted({center + offset * step for center in centers for offset in (-1, 0, 1)})
    periods = [_finite(value, "theory period") for value in theory_periods_us]
    if len(periods) != len(energies) or min(energies) <= 0 or any(value <= 0 for value in periods):
        raise ContractError("period probe theory must cover every positive probe energy")
    particles = [dict(particle_id=index, source_particle_id=source_particle_id,
                      target_energy_ev=energy, theory_period_us=period,
                      position_project_mm=[0.0, y, 0.0], direction_project=[0.0, 0.0, 1.0],
                      time_of_birth_us=birth)
                 for index, (energy, period) in enumerate(zip(energies, periods, strict=True), 1)]
    return dict(schema_version=2, role="mrtof_bare_mirror_real_field_period_probe", status="prepared",
                qualification="finite_3d_candidate_diagnostic__not_complete_analyser",
                source_records=sources, mirror_voltages_v=volts, stripe_biases_v=[0.0, 0.0],
                prism_voltages_v=[0.0, 0.0], energy_centers_ev=centers, derivative_step_ev=step,
                nominal_energy_ev=nominal, nominal_theory_period_us=periods[energies.index(nominal)],
                particle_mass_th=mass, particle_charge_e=charge,
                probe_y_mm=y, source_particle_id=source_particle_id, time_of_birth_us=birth,
                particles=particles, theory_normalized_period_slopes_per_v=slopes)


def build_native_l1_probe_contract(period_probe, *, period_probe_sha256, position_probe_mm, angle_probe_rad,
                                   energy_center_ev=None):
    """Preserve the historical ten-particle two-direction transverse probe."""
    if (not isinstance(period_probe, Mapping) or period_probe.get("schema_version") != 2
            or period_probe.get("role") != "mrtof_bare_mirror_real_field_period_probe"
            or period_probe.get("status") != "prepared"):
        raise ContractError("native L1 requires the prepared period probe")
    if not isinstance(period_probe_sha256, str) or re.fullmatch(r"[A-Fa-f0-9]{64}", period_probe_sha256) is None:
        raise ContractError("native L1 requires the period-probe SHA-256")
    dx, da = _finite(position_probe_mm, "position probe"), _finite(angle_probe_rad, "angle probe")
    y = _finite(period_probe.get("probe_y_mm"), "probe y")
    source_nominal = _finite(period_probe.get("nominal_energy_ev"), "source nominal energy")
    centers = [_finite(value, "period energy center") for value in period_probe.get("energy_centers_ev", [])]
    energy = source_nominal if energy_center_ev is None else _finite(energy_center_ev, "L1 energy center")
    mass = _finite(period_probe.get("particle_mass_th"), "mass")
    charge = _finite(period_probe.get("particle_charge_e"), "charge")
    birth = _finite(period_probe.get("time_of_birth_us"), "birth time")
    source_id = period_probe.get("source_particle_id")
    volts = [_finite(value, "mirror voltage") for value in period_probe.get("mirror_voltages_v", [])]
    if (len(centers) != 3 or centers != sorted(set(centers)) or source_nominal != centers[1] or energy not in centers
            or dx <= 0 or da <= 0 or energy <= 0 or mass <= 0 or charge <= 0 or birth != 0.0 or type(source_id) is not int
            or source_id <= 0 or len(volts) != 5 or volts[0] != 0
            or period_probe.get("stripe_biases_v") != [0.0, 0.0]
            or period_probe.get("prism_voltages_v") != [0.0, 0.0]):
        raise ContractError("native L1 probe science identity is invalid")
    period_particles = period_probe.get("particles")
    if not isinstance(period_particles, list) or not all(isinstance(row, Mapping) for row in period_particles):
        raise ContractError("native L1 requires the original period probe particles")
    nominal = [row for row in period_particles if row.get("target_energy_ev") == energy]
    if (len(nominal) != 1 or nominal[0].get("position_project_mm") != [0., y, 0.]
            or nominal[0].get("direction_project") != [0., 0., 1.]
            or nominal[0].get("source_particle_id") != source_id
            or nominal[0].get("time_of_birth_us") != birth):
        raise ContractError("native L1 nominal particle differs from the frozen period probe")
    states = (("center", 0., 0.), ("x_positive", dx, 0.), ("x_negative", -dx, 0.),
              ("alpha_positive", 0., da), ("alpha_negative", 0., -da))
    particles = []
    for direction in (-1, 1):
        for kind, x, alpha in states:
            particles.append(dict(particle_id=len(particles)+1, source_particle_id=source_id,
                direction_z=direction, probe_kind=kind, initial_x_mm=x, initial_alpha_rad=alpha,
                position_project_mm=[x, y, 0.], direction_project=[math.sin(alpha), 0., direction*math.cos(alpha)],
                energy_ev=energy, time_of_birth_us=birth))
    return dict(schema_version=1, role="mrtof_native_simion_transverse_l1_probe", status="prepared",
                qualification="native_simion_bare_mirror_transverse_l1_diagnostic__not_candidate",
                source_period_probe_contract_sha256=period_probe_sha256.upper(), mirror_voltages_v=volts,
                stripe_biases_v=[0., 0.], prism_voltages_v=[0., 0.], nominal_energy_ev=energy,
                source_period_nominal_energy_ev=source_nominal, energy_centers_ev=centers,
                particle_mass_th=mass, particle_charge_e=charge, probe_y_mm=y,
                position_probe_mm=dx, angle_probe_rad=da, source_particle_id=source_id,
                time_of_birth_us=birth, particles=particles)


def analyze_native_l1_events(contract, events, *, native_probe_sha256):
    """Reduce complete observed returns without granting native qualification."""
    from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import TraceResult, l1_map_from_returns

    if not isinstance(native_probe_sha256, str) or re.fullmatch(r"[A-Fa-f0-9]{64}", native_probe_sha256) is None:
        raise ContractError("native L1 analysis requires its probe SHA-256")
    if (not isinstance(contract, Mapping) or contract.get("schema_version") != 1
            or contract.get("role") != "mrtof_native_simion_transverse_l1_probe"
            or contract.get("status") != "prepared"):
        raise ContractError("native L1 contract identity is invalid")
    period = dict(schema_version=2, role="mrtof_bare_mirror_real_field_period_probe", status="prepared",
                  probe_y_mm=contract.get("probe_y_mm"), nominal_energy_ev=contract.get("source_period_nominal_energy_ev"),
                  energy_centers_ev=contract.get("energy_centers_ev"), particle_mass_th=contract.get("particle_mass_th"),
                  particle_charge_e=contract.get("particle_charge_e"), time_of_birth_us=contract.get("time_of_birth_us"),
                  source_particle_id=contract.get("source_particle_id"), mirror_voltages_v=contract.get("mirror_voltages_v"),
                  stripe_biases_v=contract.get("stripe_biases_v"), prism_voltages_v=contract.get("prism_voltages_v"))
    period['particles'] = [dict(target_energy_ev=contract.get('nominal_energy_ev'),
        position_project_mm=[0., period['probe_y_mm'], 0.], direction_project=[0., 0., 1.],
        source_particle_id=period['source_particle_id'], time_of_birth_us=period['time_of_birth_us'])]
    expected = build_native_l1_probe_contract(period, period_probe_sha256=contract.get('source_period_probe_contract_sha256'),
        position_probe_mm=contract.get('position_probe_mm'), angle_probe_rad=contract.get('angle_probe_rad'),
        energy_center_ev=contract.get('nominal_energy_ev'))
    if dict(contract) != expected:
        raise ContractError('native L1 probe differs from its frozen science identity')
    sources = {row['particle_id']: row for row in expected['particles']}
    if not isinstance(events, Mapping) or set(events) != {
        (ion, phase) for ion in sources for phase in ('first_return', 'full_return')
    }:
        raise ContractError('native L1 requires exactly both return events for every particle')
    directions = {}
    for direction in (-1, 1):
        states, returns = {}, []
        for kind in ('center', 'x_positive', 'x_negative', 'alpha_positive', 'alpha_negative'):
            source = next(row for row in sources.values() if row['direction_z'] == direction and row['probe_kind'] == kind)
            ion, pair = source['particle_id'], {}
            for phase in ('first_return', 'full_return'):
                event = events[ion, phase]
                if not isinstance(event, Mapping) or event.get('particle_id') != ion or event.get('phase') != phase:
                    raise ContractError('native L1 event identity differs')
                values = {key: _finite(event.get(key), 'native L1 ' + key) for key in
                          ('energy_ev', 'time_us', 'x_mm', 'y_mm', 'vx_mm_us', 'vy_mm_us', 'vz_mm_us')}
                if (event.get('turns') != (1 if phase == 'first_return' else 2) or values['time_us'] <= 0
                        or values['energy_ev'] != source['energy_ev']
                        or values['vz_mm_us'] * direction * (-1 if phase == 'first_return' else 1) <= 0):
                    raise ContractError('native L1 event violates the frozen return contract')
                validate_energy_reference(event, source['energy_ev'], required=True)
                pair[phase] = dict(event)
            first, full = pair['first_return'], pair['full_return']
            if (full['time_us'] <= first['time_us']
                    or any(first.get(key) != full.get(key) for key in _ENERGY_REFERENCE_FIELDS)):
                raise ContractError('native L1 return order or energy references differ')
            returns.append(TraceResult(first_return_time_us=first['time_us'], full_period_us=full['time_us'],
                first_return_x_mm=first['x_mm'], first_return_alpha_rad=first['vx_mm_us']/(-direction*first['vz_mm_us']),
                full_return_x_mm=full['x_mm'], full_return_alpha_rad=full['vx_mm_us']/(direction*full['vz_mm_us'])))
            states[kind] = pair
        result = l1_map_from_returns(returns, energy_per_charge_v=expected['nominal_energy_ev']/expected['particle_charge_e'],
            launch_direction=direction, position_probe_mm=expected['position_probe_mm'],
            angle_probe_rad=expected['angle_probe_rad'])
        result['particles'] = states
        directions[str(direction)] = result
    return dict(schema_version=1, role='mrtof_native_simion_transverse_l1_analysis', status='native_l1_diagnostic_complete',
        qualification='native_simion_bare_mirror_transverse_l1_diagnostic__not_candidate',
        source_native_l1_probe_contract_sha256=native_probe_sha256.upper(), nominal_energy_ev=expected['nominal_energy_ev'],
        probe_y_mm=expected['probe_y_mm'], position_probe_mm=expected['position_probe_mm'],
        angle_probe_rad=expected['angle_probe_rad'], directions=directions)


def compare_native_l1_scales(profile: Mapping[str, Any], observations: list[Mapping[str, Any]],
                             *, native_profile: Mapping[str, Any]) -> dict[str, Any]:
    """Apply the declared L1 probe gates to three actual native reductions.

    The application holds and verifies the recorded probes, logs and analyses.
    This function owns only numerical comparison, never file authentication or
    native execution. As in exact-K selection, the last adjacent pair is the
    numerical convergence gate. Every energy must be stable; only the declared
    nominal energy is selected for the physical gamma target.
    """
    factors = [_finite(x, "probe scale") for x in profile["probe_convergence_scale_factors"]]
    if len(factors) != 3 or factors != sorted(set(factors)) or factors[0] <= 0 or len(observations) != 3:
        raise ContractError("native L1 convergence requires the three declared ordered scales")
    dx, da = _finite(profile["position_probe_mm"], "position probe"), _finite(profile["angle_probe_rad"], "angle probe")
    gamma_limit = _finite(profile["maximum_adjacent_gamma_change_degrees"], "gamma convergence")
    tbar_limit = _finite(profile["maximum_adjacent_relative_Tbar_change"], "Tbar convergence")
    target = _finite(profile["target_gamma_degrees"], "gamma target")
    target_limit = _finite(profile["maximum_gamma_target_residual_degrees"], "gamma residual")
    tbar_floor = _finite(native_profile["tbar_relative_change_absolute_floor_us_per_mm2"], "native Tbar floor")
    if dx <= 0 or da <= 0 or min(gamma_limit, tbar_limit, target_limit, tbar_floor) < 0:
        raise ContractError("native L1 convergence controls are invalid")
    reference = observations[0]["probe"]
    require_target = reference["nominal_energy_ev"] == reference["source_period_nominal_energy_ev"]
    records, all_on_target = [], True
    for factor, observation in zip(factors, observations, strict=True):
        probe, analysis = observation["probe"], observation["analysis"]
        probe_sha = observation["probe_sha256"]
        if not isinstance(probe_sha, str) or re.fullmatch(r"[A-Fa-f0-9]{64}", probe_sha) is None:
            raise ContractError("native L1 scale requires its recorded probe SHA-256")
        if (probe.get("position_probe_mm") != dx*factor or probe.get("angle_probe_rad") != da*factor
                or any(probe.get(key) != reference.get(key) for key in (
                    "source_period_probe_contract_sha256", "mirror_voltages_v", "stripe_biases_v", "prism_voltages_v",
                    "nominal_energy_ev", "source_period_nominal_energy_ev", "energy_centers_ev",
                    "particle_mass_th", "particle_charge_e", "probe_y_mm",
                    "source_particle_id", "time_of_birth_us"))
                or analysis.get("role") != "mrtof_native_simion_transverse_l1_analysis"
                or analysis.get("status") != "native_l1_diagnostic_complete"
                or analysis.get("source_native_l1_probe_contract_sha256") != probe_sha.upper()
                or any(analysis.get(key) != probe.get(key) for key in (
                    "nominal_energy_ev", "probe_y_mm", "position_probe_mm", "angle_probe_rad"))):
            raise ContractError("native L1 scale differs from its frozen probe or source identity")
        directions = analysis.get("directions")
        if not isinstance(directions, Mapping) or set(directions) != {"-1", "1"}:
            raise ContractError("native L1 scale requires both physical return directions")
        values = {}
        for direction in ("-1", "1"):
            row = directions[direction]
            gamma = _finite(row.get("gamma_degrees"), "native gamma")
            tbar = _finite(row.get("Tbar_xx_us_per_mm2"), "native Tbar")
            on_target = abs(gamma-target) <= target_limit
            all_on_target = all_on_target and row.get("stable") is True and (not require_target or on_target)
            values[direction] = dict(gamma_degrees=gamma, Tbar_xx_us_per_mm2=tbar, stable=row.get("stable") is True,
                                     gamma_target_passed=on_target)
        records.append(dict(scale_factor=factor, probe_sha256=probe_sha.upper(), directions=values))
    changes = {}
    for direction in ("-1", "1"):
        previous, last = (row["directions"][direction] for row in records[-2:])
        gamma_change = abs(last["gamma_degrees"]-previous["gamma_degrees"])
        denominator = max(abs(last["Tbar_xx_us_per_mm2"]), abs(previous["Tbar_xx_us_per_mm2"]), tbar_floor)
        tbar_change = abs(last["Tbar_xx_us_per_mm2"]-previous["Tbar_xx_us_per_mm2"])
        relative_change = tbar_change/denominator if denominator else 0.
        changes[direction] = dict(last_adjacent_gamma_change_degrees=gamma_change,
            last_adjacent_relative_Tbar_change=relative_change,
            passed=gamma_change <= gamma_limit and relative_change <= tbar_limit)
    passed = all_on_target and all(row["passed"] for row in changes.values())
    result = copy.deepcopy(dict(observations[0]["analysis"]))
    result["probe_convergence"] = dict(status="pass" if passed else "fail", records=records,
        directions=changes, all_scales_stable_and_required_gamma_satisfied=all_on_target,
        maximum_adjacent_gamma_change_degrees=gamma_limit, maximum_adjacent_relative_Tbar_change=tbar_limit,
        tbar_relative_change_absolute_floor_us_per_mm2=tbar_floor,
        target_gamma_degrees=target, maximum_gamma_target_residual_degrees=target_limit,
        gamma_target_required=require_target,
        criterion="declared three native scales; both directions; final adjacent pair numerical convergence")
    return result


def _object(path: Path, label: str) -> dict[str, Any]:
    try:
        return load_json_object(path, error_type=ContractError)
    except ContractError as error:
        raise ContractError(f"{label}: {error}") from error


def fixed_grid_point_qualification(selection: Mapping[str, Any]) -> str:
    """Preserve the frozen point's bounded qualification in downstream evidence."""

    qualification = str(selection.get("qualification", ""))
    if qualification not in {
        "diagnostic_secant_point_only__not_a_candidate_operating_point",
        "secant_model_proposal_fixed_grid_validation_only__not_accepted",
    }:
        raise ContractError("fixed-grid voltage point qualification is unsupported")
    return qualification


def load_exact_k_point(run_dir: Path) -> dict[str, Any]:
    """Load the manifest-bound exact-K summary used by the active field."""
    root = run_dir.resolve()
    manifest = _object(root / "run_manifest.json", "exact-K run manifest")
    if (
        manifest.get("project") != "multi_reflection_tof"
        or manifest.get("status") != "success"
    ):
        raise ContractError("exact-K run is not a successful MR-TOF run")
    summary_path = root / "summary.json"
    matches = [
        item for item in manifest.get("outputs", [])
        if isinstance(item, dict)
        and Path(str(item.get("path", ""))).resolve() == summary_path
    ]
    if len(matches) != 1:
        raise ContractError("exact-K summary is not a unique manifest output")
    summary = _object(summary_path, "exact-K summary")
    point = summary.get("selected_operating_point")
    roots = summary.get("roots")
    root_index = summary.get("selected_root_index")
    if (
        not isinstance(point, dict)
        or not isinstance(roots, list)
        or not roots
        or not isinstance(root_index, int)
        or isinstance(root_index, bool)
        or not 0 <= root_index < len(roots)
    ):
        raise ContractError("exact-K summary lacks an explicit selected mirror root")
    selected_root = roots[root_index]
    root_point = selected_root.get("point") if isinstance(selected_root, dict) else None
    if (
        not isinstance(root_point, dict)
        or any(point.get(key) != value for key, value in root_point.items())
    ):
        raise ContractError("exact-K selected root and operating point differ")
    receipt = selected_root.get("refined_mirror_receipt")
    l0 = receipt.get("l0_receipt") if isinstance(receipt, dict) else None
    if not isinstance(l0, dict):
        raise ContractError("exact-K summary lacks its L0 mirror receipt")
    if point.get("mirror_voltages_v") != l0.get("electrode_voltages_v"):
        raise ContractError("selected mirror voltages differ from the L0 receipt")
    return {"root": root, "manifest": manifest, "summary": summary, "point": point, "l0": l0}


def compare_period_events(contract: dict[str, Any], events: Mapping[int, dict[str, float | int]]) -> dict[str, Any]:
    """Compare a complete recorded cohort with its frozen theoretical periods."""
    expected = {int(item["particle_id"]): item for item in contract["particles"]}
    if set(events) != set(expected):
        raise ContractError("mirror period events do not cover the frozen probe cohort")
    by_energy: dict[float, dict[str, Any]] = {}
    for ion, event in events.items():
        source = expected[ion]
        if not math.isclose(float(event["target_energy_ev"]), float(source["target_energy_ev"]), rel_tol=0, abs_tol=1e-9):
            raise ContractError(f"ion {ion} energy label differs from its source")
        if event["turns"] != 2 or float(event["return_vz_mm_us"]) <= 0.0:
            raise ContractError(f"ion {ion} did not complete one two-mirror period")
        theory = float(source["theory_period_us"])
        event["theory_period_us"] = theory
        event["period_residual_us"] = float(event["period_us"]) - theory
        event["period_residual_ppm"] = 1e6 * (float(event["period_us"]) - theory) / theory
        by_energy[float(source["target_energy_ev"])] = event
    step = float(contract["derivative_step_ev"])
    real_slopes = []
    center_records = []
    for center in contract["energy_centers_ev"]:
        center = float(center)
        low, mid, high = by_energy[center - step], by_energy[center], by_energy[center + step]
        slope = (float(high["period_us"]) - float(low["period_us"])) / (2.0 * step * float(mid["period_us"]))
        real_slopes.append(slope)
        center_records.append(mid)
    theory_slopes = [float(value) for value in contract["theory_normalized_period_slopes_per_v"]]
    return {
        "schema_version": 1,
        "role": "mrtof_bare_mirror_real_field_period_comparison",
        "status": "candidate_diagnostic",
        "qualification": "one_y_slice_finite_3d_period_test__not_grid_converged",
        "probe_y_mm": contract["probe_y_mm"],
        "energy_centers_ev": contract["energy_centers_ev"],
        "derivative_step_ev": step,
        "theory_normalized_period_slopes_per_v": theory_slopes,
        "simion_normalized_period_slopes_per_v": real_slopes,
        "slope_difference_per_v": [real - theory for real, theory in zip(real_slopes, theory_slopes, strict=True)],
        "center_period_residual_ppm": [float(item["period_residual_ppm"]) for item in center_records],
        "particles": [by_energy[energy] for energy in sorted(by_energy)],
        "interpretation": {
            "stripes_and_prisms_grounded": True,
            "manufactured_slots_covers_and_finite_y_geometry_retained": True,
            "absolute_energy_axis_central_potential_correction_applied": False,
            "acceptance_threshold_assigned": False,
        },
    }
