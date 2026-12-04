"""OA-specific focus analysis over validated solver-neutral SI records."""
from __future__ import annotations

import math
from statistics import fmean
from collections.abc import Mapping
from typing import Any

from msplatform.analysis.oa_focus_events import focus_plane_measurements
from msplatform.contracts.particle_physics import AMU_KG
from msplatform.contracts.particle_state import binary64_serialization_close
from msplatform.contracts.species import validate_species
from msplatform.io.file_identity import canonical_json_sha256
from .focus_campaign import validate_campaign,ComponentFocusError,_finite
from .focus_theory import _exit_energy_assessment, _ideal_two_zone_contrast


def analyze_focus_result(data: Mapping[str, Any], *, campaign: Mapping[str, Any],
                         geometry_profile: Mapping[str, Any], authority: Mapping[str, Any],
                         projected_birth_rows: list[Mapping[str, Any]], exit_surface_id: str, focus_surface_id: str) -> dict[str, Any]:
    """Analyze one complete SI cohort using the authenticated original focus author.

    The caller authenticates campaign/contract/model, supplies the same frozen
    birth packet projected through the native geometry, and owns source lifetime.
    Nonpositive-charge species retain geometric metrics, but the historical
    positive-ion ideal and energy-target theory is explicitly unavailable.
    """
    campaign=validate_campaign(dict(campaign),geometry_profile=geometry_profile)
    if (data.get('execution_status')!='succeeded' or data.get('data_integrity',{}).get('status')!='complete'):
        raise ValueError('focus analysis requires complete successful particle evidence')
    if (authority.get('role')!='oa_focus_plane_authority' or authority.get('schema_version')!=1
            or authority.get('campaign_content_sha256')!=canonical_json_sha256(campaign)
            or authority.get('geometry_profile_sha256')!=canonical_json_sha256(dict(geometry_profile))
            or authority.get('focus_z_mm')!=campaign['operating_point']['focus_plane_offset_from_exit_mm']
            or authority.get('exit_z_mm')!=0. or authority.get('direction')!='negative_z'):
        raise ValueError('focus analysis authority differs from its original author')
    metadata=data.get('metadata',{});clock=metadata.get('clock',{});declared=authority.get('clock',{})
    if (metadata.get('frame_id')!=authority.get('frame_id')
            or any(clock.get(key)!=declared.get(key) for key in ('clock_epoch_id','authority_sha256'))):
        raise ValueError('focus particle frame or clock differs from its authority')
    initial=data.get('initial_states');terminal=data.get('terminal_states');events=data.get('events')
    if not all(isinstance(value,list) for value in (initial,terminal,events)):
        raise ValueError('focus particle products require explicit lists')
    species=campaign['release_spec']['species'];mass=float(species['mass_amu'])*AMU_KG;charge=species['charge_state']
    registry=metadata.get('species')
    if not isinstance(registry,list) or len(registry)!=1:
        raise ValueError('focus source requires its single explicit species identity')
    registered=validate_species(registry[0])
    if (registered['species_kind']!=species['species_kind'] or registered['charge_state']!=charge
            or not math.isclose(registered['mass_kg'],mass,rel_tol=1e-14,abs_tol=0.)):
        raise ValueError('focus species registry differs from its original author')
    for row in initial:
        if (row.get('species_id')!=registered['species_id'] or row.get('charge_state')!=charge
                or row.get('charge_c')!=registered['charge_c']
                or not math.isclose(float(row.get('mass_kg',math.nan)),mass,rel_tol=1e-14,abs_tol=0.)):
            raise ValueError('focus particle mass or signed charge differs from its original author')
    births=projected_birth_rows
    if not isinstance(births,list) or len(births)!=len(initial):
        raise ValueError('focus source differs from its frozen birth cohort')
    by_id={row.get('particle_id'):row for row in births if isinstance(row,Mapping)}
    if len(by_id)!=len(births) or {row.get('particle_id') for row in initial}!=set(by_id):
        raise ValueError('focus source differs from its frozen birth cohort')
    for row in initial:
        birth=by_id[row['particle_id']]
        if (birth.get('species_id')!=row['species_id'] or birth.get('charge_state')!=charge
                or birth.get('frame_id')!=metadata['frame_id']
                or birth.get('clock_epoch_id')!=clock['clock_epoch_id']
                or not math.isclose(float(birth.get('mass_amu',math.nan))*AMU_KG,mass,rel_tol=1e-14,abs_tol=0.)
                or not binary64_serialization_close(float(birth.get('particle_weight',math.nan)),float(row.get('weight',math.nan)))
                or not binary64_serialization_close(float(birth.get('instrument_time_us',math.nan)),float(row['time_s'])*1e6)
                or any(not binary64_serialization_close(float(birth.get(f'position_{axis}_mm',math.nan)),float(row['position_m'][i])*1e3)
                       or not binary64_serialization_close(float(birth.get(f'velocity_{axis}_m_s',math.nan)),float(row['velocity_m_s'][i]))
                       for i,axis in enumerate('xyz'))):
            raise ValueError('focus source differs from its frozen birth cohort')
    if any(row.get('component_id') != authority.get('component_id') for row in events
           if row.get('surface_id') in {exit_surface_id,focus_surface_id}):
        raise ValueError('focus event component differs from the authenticated authority')
    tolerance=float(campaign['acceptance']['focus_plane_tolerance_mm'])
    measured=focus_plane_measurements(initial,terminal,events,frame_id=authority['frame_id'],
        exit_surface_id=exit_surface_id,focus_surface_id=focus_surface_id,exit_z_m=0.,
        focus_z_m=float(authority['focus_z_mm'])*1e-3,plane_tolerance_m=tolerance*1e-3)
    if species['species_kind']!='ion' or charge<=0:
        return dict(schema_version=1,role='oa_focus_si_analysis',status='analyzed',measurements=measured,
                    energy_assessment={'status':'unsupported_nonpositive_charge'},
                    ideal_contrast={'status':'unsupported_nonpositive_charge'})
    def state(row):
        p=row['position_m'];v=row['velocity_m_s']
        return dict(t_us=row['time_s']*1e6,x_mm=p[0]*1e3,y_mm=p[1]*1e3,z_mm=p[2]*1e3,
                    vx_mm_us=v[0]/1e3,vy_mm_us=v[1]/1e3,vz_mm_us=v[2]/1e3)
    sources={row['particle_id']:dict(state(row),vx_m_s=row['velocity_m_s'][0],
        vy_m_s=row['velocity_m_s'][1],vz_m_s=row['velocity_m_s'][2]) for row in initial}
    by_id={pid:{} for pid in sources}
    for role,key in (('exit','selected_exit_states'),('focus','selected_focus_states')):
        for row in measured[key]:by_id[row['particle_id']][role]=state(row)
    hits={pid:(sources[pid],rows['focus']) for pid,rows in by_id.items() if 'focus' in rows}
    energy=_exit_energy_assessment(sources,by_id,campaign,tolerance,geometry_profile=geometry_profile)
    ideal=_ideal_two_zone_contrast(hits,campaign,geometry_profile=geometry_profile)
    return dict(schema_version=1,role='oa_focus_si_analysis',status='analyzed',measurements=measured,
                energy_assessment=energy,ideal_contrast=ideal)


def _linear_association(values: list[float], arrivals_ns: list[float]) -> dict[str, float] | None:
    if len(values) < 2:
        return None
    mean_value, mean_arrival = fmean(values), fmean(arrivals_ns)
    value_sum_squares = sum((value - mean_value) ** 2 for value in values)
    arrival_sum_squares = sum((arrival - mean_arrival) ** 2 for arrival in arrivals_ns)
    if value_sum_squares == 0.0 or arrival_sum_squares == 0.0:
        return None
    covariance = sum((value - mean_value) * (arrival - mean_arrival) for value, arrival in zip(values, arrivals_ns, strict=True))
    slope = covariance / value_sum_squares
    correlation = covariance / math.sqrt(value_sum_squares * arrival_sum_squares)
    return {"pearson_r": correlation, "slope_ns_per_unit": slope, "r_squared": correlation ** 2}


def _arrival_time_diagnostics(hits: list[tuple[dict[str, float], dict[str, float]]]) -> dict[str, Any]:
    """Classify source-coordinate evidence without claiming a field mechanism."""
    if not hits:
        return {"status": "unavailable_no_focus_hits", "coordinate_associations": {}, "edge_field_evidence": "not_assessed", "numerical_convergence": "not_assessed"}
    arrivals_ns = [focus["t_us"] * 1000.0 for _, focus in hits]
    associations = {
        field: _linear_association([source[field] for source, _ in hits], arrivals_ns)
        for field in ("x_mm", "y_mm", "z_mm", "vx_m_s", "vy_m_s", "vz_m_s")
    }
    coordinates = {field: associations[field] for field in ("x_mm", "y_mm", "z_mm")}
    ranked = sorted(((abs(value["pearson_r"]), field) for field, value in coordinates.items() if value is not None), reverse=True)
    status = "no_single_source_coordinate_dominates"
    if ranked and ranked[0][0] >= 0.8:
        status = f"source_{ranked[0][1][0]}_dominated"
    return {
        "status": status,
        "coordinate_associations": associations,
        "edge_field_evidence": "not_determined_from_arrival_coordinate_association",
        "numerical_convergence": "not_assessed_from_one_numerics_setting",
    }


def _recorded_scalar_equal(left: float, right: float) -> bool:
    # Each %.12g scalar rounds by at most half its final significant digit.
    # Two independently rounded records can differ by one such decimal unit.
    scale = max(abs(left), abs(right))
    decimal_unit = 10.0 ** (math.floor(math.log10(scale)) - 11) if scale else 0.0
    return abs(left-right) <= max(decimal_unit, math.ulp(left), math.ulp(right))


def _validate_event_sequence(ion: int, record: dict[str, dict[str, float]], plane: float) -> None:
    # Physical order is per ID, independent of cross-particle CSV row order.
    present = [kind for kind in ("source", "exit", "focus", "terminal") if kind in record]
    for before, after in zip(present, present[1:]):
        left, right = record[before]["t_us"], record[after]["t_us"]
        if left > right and not _recorded_scalar_equal(left, right):
            raise ComponentFocusError(f"ion {ion} event order violates {before} <= {after}")
    if plane == 0.0 and "exit" in record and "focus" in record:
        for field in ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"):
            if not _recorded_scalar_equal(record["exit"][field], record["focus"][field]):
                raise ComponentFocusError(f"ion {ion} same-plane exit/focus crossing differs in {field}")


def analyze_recorded_focus_events(events,sources,campaign,*,mother_particle_count,geometry_profile,identity):
    """Apply the original per-ID sequence, cohort energy and focus acceptance to decoded observations."""
    if sorted(events) != sorted(sources):
        raise ComponentFocusError("component-focus event identities differ from the common release")
    plane = _finite(campaign["operating_point"]["focus_plane_offset_from_exit_mm"], "focus plane")
    plane_tolerance = _finite(campaign["acceptance"]["focus_plane_tolerance_mm"], "focus-plane tolerance")
    hits: dict[int, tuple[dict[str, float], dict[str, float]]] = {}
    for ion, state in sources.items():
        record = events[ion]
        if "source" not in record or "terminal" not in record:
            raise ComponentFocusError(f"ion {ion} lacks source or terminal evidence")
        for field in ("x_mm", "y_mm", "z_mm"):
            if not math.isclose(record["source"][field], state[field], rel_tol=0.0, abs_tol=1e-9):
                raise ComponentFocusError(f"ion {ion} source event differs from common release state")
        # The event writer uses %.12g; accept only its serialization rounding.
        if not math.isclose(record["source"]["t_us"], state["t_us"], rel_tol=5e-12, abs_tol=1e-12):
            raise ComponentFocusError(f"ion {ion} source event clock differs from common release birth")
        _validate_event_sequence(ion, record, plane)
        focus = record.get("focus")
        if focus is None:
            continue
        if focus["vz_mm_us"] >= 0.0:
            raise ComponentFocusError(f"ion {ion} focus crossing is not -z directed")
        if abs(focus["z_mm"] - plane) > plane_tolerance:
            raise ComponentFocusError(f"ion {ion} focus event differs from declared focus plane")
        if focus["t_us"] < record["source"]["t_us"] or focus["t_us"] > record["terminal"]["t_us"]:
            raise ComponentFocusError(f"ion {ion} focus event clock is outside its source-to-terminal interval")
        hits[ion] = (state, focus)
    total = len(sources)
    fraction = len(hits) / total
    rms_radius = math.sqrt(fmean(focus["x_mm"] ** 2 + focus["y_mm"] ** 2 for _, focus in hits.values())) if hits else None
    acceptance = campaign["acceptance"]
    warnings = ([] if fraction == 1.0 else ["transport_not_complete"])
    peak_to_peak_time_ns = ((max(focus["t_us"] for _, focus in hits.values()) - min(focus["t_us"] for _, focus in hits.values())) * 1000.0
                            if len(hits) >= 2 else None)
    if peak_to_peak_time_ns is not None and peak_to_peak_time_ns > _finite(acceptance["maximum_focus_peak_to_peak_time_ns"], "maximum focus time spread"):
        warnings.append("longitudinal_time_spread_exceeds_target")
    transport_ok = fraction == _finite(acceptance["required_transport_fraction"], "required transport")
    focus_ok = peak_to_peak_time_ns is not None and peak_to_peak_time_ns <= _finite(acceptance["maximum_focus_peak_to_peak_time_ns"], "maximum focus time spread")
    exit_energy = _exit_energy_assessment(sources, events, campaign, plane_tolerance, geometry_profile=geometry_profile)
    slow_energy_ok = bool(exit_energy["cohort"]["slow_energy_passed"])
    axial_energy_ok = bool(exit_energy["cohort"]["axial_energy_passed"])
    transverse_energy_ok = bool(exit_energy["cohort"]["transverse_energy_passed"])
    transverse_velocity_bias_ok = bool(exit_energy["cohort"]["transverse_velocity_bias_passed"])
    hard_gate_passed = transport_ok and slow_energy_ok and axial_energy_ok and transverse_energy_ok and transverse_velocity_bias_ok
    return {
        "schema_version": 2, "role": "orthogonal_accelerator_component_focus_analysis",
        "status": "candidate_complete" if hard_gate_passed else "candidate_incomplete",
        "qualification": "candidate_prototype_numeric_component_focus_only",
        "geometry_profile_id": campaign["geometry_profile_id"], "particle_count": total,
        "focus_particle_count": len(hits),
        "not_reached_focus_particle_count": total - len(hits),
        "not_reached_focus_particle_ids": sorted(set(sources) - set(hits)),
        "release_mother_particle_count": int(mother_particle_count),
        "transport_fraction": fraction, "transport_fraction_denominator_semantics": "this_run_released_cohort",
        "focus_metrics": {"mean_t_us": fmean(focus["t_us"] for _, focus in hits.values()) if hits else None, "peak_to_peak_t_ns": peak_to_peak_time_ns, "transverse_rms_radius_mm": rms_radius,
            "clock_semantics": "instrument_clock_arrival_times",
            "propagation_duration_mean_us": fmean(focus["t_us"]-source["t_us"] for source, focus in hits.values()) if hits else None,
            "propagation_duration_peak_to_peak_ns": (max(focus["t_us"]-source["t_us"] for source, focus in hits.values())-min(focus["t_us"]-source["t_us"] for source, focus in hits.values()))*1000.0 if len(hits)>=2 else None},
        "exit_energy_assessment": exit_energy,
        "arrival_time_diagnostics": _arrival_time_diagnostics(list(hits.values())),
        "ideal_field_contrast": _ideal_two_zone_contrast(hits, campaign, geometry_profile=geometry_profile),
        "warnings": warnings, "hard_gate": {"complete_transport_passed": transport_ok, "exit_slow_energy_passed": slow_energy_ok, "exit_axial_energy_passed": axial_energy_ok, "exit_transverse_energy_passed": transverse_energy_ok, "exit_transverse_velocity_bias_passed": transverse_velocity_bias_ok},
        "time_focus_assessment": {"passed": focus_ok, "threshold_ns": _finite(acceptance["maximum_focus_peak_to_peak_time_ns"], "maximum focus time spread"), "exceedance_policy": acceptance["time_spread_exceedance"]},
        "identity": dict(identity),
        "simion_projection": campaign["simion_projection"],
        "limitations": ["Component-only result; it does not qualify system transport, detector arrival, or mass resolution."],
    }
