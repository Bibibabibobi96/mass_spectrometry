"""Compare five authenticated archived C3 flights and optional matched axis exports."""
from __future__ import annotations
from contextlib import ExitStack
import math
import numpy as np
from msplatform.analysis.axis_field_transport import load_total_axis_field,integrate_axis_to_plane_us
from msplatform.assembly.models.oa_tof.paired_control_derivative import C3_SCALES,compare_local_control_derivatives
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.results.oa_recorded_three_zone import read_recorded_c3_source,_local_axis_initial_states

def _scale_key(value: float) -> str:
    return f"{value:+.0f}h"

def _build_axis_reference(flights,axes,observations,dt_us_values):
    if len(dt_us_values) < 2 or any(
        not math.isfinite(value) or value <= 0 for value in dt_us_values
    ) or any(right >= left for left, right in zip(dt_us_values, dt_us_values[1:])):
        raise ValueError("axis reference time steps must be strictly decreasing positive values")
    pulses = {item["pulse_time_us"] for item in observations.values()}
    if len(pulses) != 1:
        raise ValueError("C3 real-PA points use different effective pulse times")
    reference_times: dict[float, dict[float, np.ndarray]] = {}
    field_bindings: dict[str, str] = {}
    species: tuple[float, int] | None = None
    for scale in C3_SCALES:
        real=flights[scale];axis=axes[scale]
        candidate_species=real['particle_species']
        if species is None:species=candidate_species
        elif candidate_species!=species:raise ValueError('C3 field-reference candidates use different species identities')
        if (axis['design_bytes'],axis['design_sha256'])!=(real['design_bytes'],real['design_sha256']):
            raise ValueError('C3 axis export is not bound to its real-PA design')
        actual_pulse=axis['configured_pulse_time_us']
        if not math.isfinite(actual_pulse) or not math.isclose(actual_pulse,next(iter(pulses)),rel_tol=0.0,abs_tol=1.0e-10):
            raise ValueError('C3 axis export uses a different effective pulse')
        field_path=axis['csv_path']
        field = load_total_axis_field(field_path)
        states, exit_plane = _local_axis_initial_states(
            real["csv_path"]
        )
        expected_ids = set(observations[scale]["local_accelerator_segment_times_ns"])
        if set(states) != expected_ids:
            raise ValueError(f"{_scale_key(scale)} C3 axis state cohort differs from real-PA local cohort")
        values_by_dt: dict[float, np.ndarray] = {}
        assert species is not None
        for dt_us in dt_us_values:
            values_by_dt[dt_us] = np.asarray([
                integrate_axis_to_plane_us(
                    field, z0_mm=states[particle_id][0],
                    vz0_mm_per_us=states[particle_id][1], z_stop_mm=exit_plane,
                    mass_to_charge_th=species[0], charge_sign=species[1], dt_us=dt_us,
                ) * 1000.0
                for particle_id in sorted(expected_ids)
            ], dtype=float)
        reference_times[scale] = values_by_dt
        field_bindings[_scale_key(scale)] = str(field_path.resolve())
    derivatives: dict[float, float] = {}
    for dt_us in dt_us_values:
        derivatives[dt_us] = float(np.mean(
            (reference_times[2.0][dt_us] - reference_times[-2.0][dt_us]) / 4.0
        ))
    finest, next_finest = dt_us_values[-1], dt_us_values[-2]
    finest_derivative = derivatives[finest]
    if finest_derivative == 0.0:
        raise ValueError("C3 axis reference derivative is zero and cannot support a relative comparison")
    convergence_error = abs(derivatives[next_finest] - finest_derivative) / abs(finest_derivative)
    return {
        "schema_version":2,
        "role": "paper1_c3_j3_exported_axis_field_reference",
        "claim_limit": "Local pre-pulse-to-local-exit 1D reference only; no detector, peak-width, transmission, optimization, Candidate, Formal, or multi-mass claim.",
        "axis_field_runs": {_scale_key(scale): axes[scale]["run_directory"] for scale in C3_SCALES},
        "axis_field_csv": field_bindings,
        "mass_to_charge_th": species[0] if species is not None else None,
        "charge_state": species[1] if species is not None else None,
        "dt_us_values": list(dt_us_values),
        "central_derivative_ns_per_h_by_dt_us": {str(dt_us): derivatives[dt_us] for dt_us in dt_us_values},
        "axis_reference_derivative_ns_per_h": finest_derivative,
        "finest_pair_relative_difference": convergence_error,
        "dt_converged_le_1_percent": convergence_error <= 0.01,
    }

def compare_recorded_c3_sources(*,flight_manifests,axis_manifests=None,bootstrap_seed=20260825,
                                bootstrap_replicates=400,axis_reference_derivative_ns_per_h=None,
                                dt_us_values=(1.0e-4,5.0e-5,2.5e-5)):
    """Hold all explicit five/ten sources through the complete comparison; never dispatch native work."""
    if set(flight_manifests)!=set(C3_SCALES):raise ValueError('C3 requires exactly five flight scales')
    if axis_manifests is not None and set(axis_manifests)!=set(C3_SCALES):raise ValueError('C3 requires exactly five axis scales')
    if axis_manifests is not None and axis_reference_derivative_ns_per_h is not None:
        raise ValueError('provide either five axis sources or a scalar reference, not both')
    with ExitStack() as held:
        def read(reference,scale,axis):
            source=held.enter_context(guard_historical_run(reference,
                expected_project='rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer',
                expected_mode='rf_to_oatof_simion_single_flight'))
            return read_recorded_c3_source(source,scale,axis_field=axis)
        flights={scale:read(flight_manifests[scale],scale,False) for scale in C3_SCALES}
        observations={scale:facts['observation'] for scale,facts in flights.items()}
        axis_reference=None
        if axis_manifests is not None:
            axes={scale:read(axis_manifests[scale],scale,True) for scale in C3_SCALES}
            axis_reference=_build_axis_reference(flights,axes,observations,dt_us_values)
            axis_reference_derivative_ns_per_h=float(axis_reference['axis_reference_derivative_ns_per_h'])
        result=compare_local_control_derivatives(observations,bootstrap_seed=bootstrap_seed,
            bootstrap_replicates=bootstrap_replicates,axis_reference_derivative_ns_per_h=axis_reference_derivative_ns_per_h)
        result['inputs']['runs']={_scale_key(scale):facts['run_directory'] for scale,facts in flights.items()}
        result['sources']={_scale_key(scale):dict(record) for scale,record in flight_manifests.items()}
        if axis_reference is not None:
            result['axis_sources']={_scale_key(scale):dict(record) for scale,record in axis_manifests.items()}
            result['axis_reference']=axis_reference
            result['metrics']['gates']['axis_reference_dt_converged_le_1_percent']=bool(axis_reference['dt_converged_le_1_percent'])
            if not axis_reference['dt_converged_le_1_percent']:
                result['conclusion']='INCONCLUSIVE_REVISE'
                result['failures'].append('axis_reference_dt_converged_le_1_percent')
        return result
