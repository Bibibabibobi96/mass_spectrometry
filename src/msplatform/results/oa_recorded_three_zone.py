"""Read exact archived three-zone facts; never normalize them to current author inputs."""
from __future__ import annotations
import hashlib
import csv
import math
from typing import Mapping
import numpy as np
import json
from pathlib import Path


C3_EVENTS = (
    "pre_pulse_state",
    "accelerator_grid1_forward",
    "accelerator_intermediate2_forward",
    "local_accelerator_exit",
    "accelerator_focus_forward",
    "reflectron_entrance_forward",
    "reflectron_midgrid_forward",
    "reflectron_turning_point",
    "reflectron_exit_return",
    "detector_crossing",
)


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True)


def _read(record):
    value=json.loads(Path(record['path']).read_text(encoding='utf-8-sig'))
    if not isinstance(value,dict):raise ValueError('recorded three-zone member must be an object')
    return value


def _identity(document,version,role,label):
    if type(document.get('schema_version')) is not int or document['schema_version']!=version or document.get('role')!=role:
        raise ValueError('unsupported archived '+label+' identity')


def read_recorded_three_zone_axis_source(source,*,require_axis_field=True):
    """Decode only after the application's successful historical source guard is held."""
    run=source.root
    roles={
        'three_zone_t5_candidate':'inputs/three_zone_t5_candidate_resolved.json',
        'oatof_resolved_geometry':'inputs/oatof_resolved_geometry.json',
        'resolved_single_flight_execution_profile':'inputs/resolved_single_flight_execution_profile.json',
        'pulse_schedule':'inputs/resolved_single_flight_pulse_schedule.json',
        'resolved_source_contract':'inputs/resolved_source_contract.json',
    }
    records={}
    for role,relative in roles.items():
        record=source.input(role)
        if Path(record['path'])!=(run/relative).resolve():
            raise ValueError('archived '+role+' path differs')
        records[role]=record
    summary_record=source.output('summary.json')
    field_record=source.output('results/total_axis_field.csv') if require_axis_field else None
    checkpoint_record=None if require_axis_field else source.output('results/single_flight_particle_checkpoints.csv')
    summary=_read(summary_record)
    _identity(summary,1 if require_axis_field else 3,'rf_oatof_simion_single_flight_summary','summary')
    if summary.get('status')!='success':raise ValueError('archived source summary is not successful')
    if require_axis_field and summary.get('execution_mode')!='program_axis_field_export':
        raise ValueError('archived axis source is not an exported program-axis field')
    if not require_axis_field and summary.get('resolution_time_basis')!='detector_time_minus_pulse_effective_time':
        raise ValueError('archived trajectory clock is not pulse-relative')
    candidate_path=Path(records['three_zone_t5_candidate']['path'])
    candidate=_read(records['three_zone_t5_candidate'])
    geometry=_read(records['oatof_resolved_geometry'])
    numerics=_read(records['resolved_single_flight_execution_profile'])
    pulse=_read(records['pulse_schedule'])
    source=_read(records['resolved_source_contract'])
    _identity(candidate,1,'oatof_three_zone_simion_candidate_resolved','three-zone design')
    if candidate.get('qualification')!='CANDIDATE_ONLY' or candidate.get('compiler_mode') not in {
        'T5_FROZEN_PRIMARY_AND_BRANCH_ONLY','C3_J3_EXACT_LOCAL_DIRECTION_V1','J2_REAL_FIELD_CANDIDATE_POOL_V1',
        'IDEAL_ACCEPTANCE_250MM_SELECTED_POINT_V1','IDEAL_ACCEPTANCE_250MM_GRID_REALIZED_V1',
        'IDEAL_ACCEPTANCE_300MM_SELECTED_POINT_V1','IDEAL_ACCEPTANCE_300MM_GRID_REALIZED_V1'}:
        raise ValueError('archived three-zone derivation identity differs')
    _identity(geometry,1,'oa_tof_resolved_contract_do_not_edit','geometry')
    _identity(pulse,1,'rf_oatof_resolved_single_flight_pulse_schedule','pulse')
    _identity(source,2,'rf_multipole_oatof_source_contract','source')
    try:
        candidate_planes = candidate["accelerator_topology"]["planes_global_z_mm"]
        candidate_potentials = candidate["accelerator_topology"]["potentials_v"]
        geometry_planes = geometry["accelerator_topology"]["planes_global_z_mm"]
        geometry_potentials = geometry["accelerator_topology"]["potentials_v"]
        candidate_sha = hashlib.sha256(candidate_path.read_bytes()).hexdigest().upper()
        declared_sha = geometry["single_flight_layout_derivation"]["design_compilation"]["candidate"]["sha256"]
        if candidate_sha != str(declared_sha).upper():
            raise ValueError("geometry Candidate SHA does not bind the run-local Candidate")
        translation = float(
            geometry.get("single_flight_layout_derivation", {})
            .get("design_compilation", {})
            .get("candidate_axial_translation_z_mm", 0.0)
        )
        translated_candidate_planes = {
            role: float(value) + translation
            for role, value in candidate_planes.items()
        }
        planes_match = (
            set(translated_candidate_planes) == set(geometry_planes)
            and all(
                abs(translated_candidate_planes[role] - float(geometry_planes[role]))
                <= 1.0e-9
                for role in translated_candidate_planes
            )
        )
        if not planes_match or _canonical(candidate_potentials) != _canonical(geometry_potentials):
            raise ValueError("geometry planes or potentials differ from the run-local Candidate")
        source_branch = source["source_branches"]["simion"]["source"]
        source_identity = {"state_sha256": source_branch["state"]["sha256"], "manifest_sha256": source_branch["manifest"]["sha256"], "particle_count": source_branch["particle_count"]}
        pulse_identity = {"policy": pulse["policy"], "rf_period_us": pulse["rf_period_us"], "pulse_base_time_us": pulse["pulse_base_time_us"], "pulse_offset_us": pulse["pulse_offset_us"], "pulse_effective_time_us": pulse["pulse_effective_time_us"], "source_state_sha256": pulse["source_state_sha256"], "selected_particle_ids": pulse["selected_particle_ids"]}
        rings = geometry["rings"]
    except (KeyError, TypeError) as error:
        raise ValueError(f"{run.name} lacks a complete 300 mm realization identity") from error
    species=candidate['source_identity']['frozen_source']
    return {'run_directory':str(run),'design_source_sha256':candidate_sha,
        'particle_species':{key:species[key] for key in ('mass_to_charge_th','charge_sign')},
        'planes_global_z_mm':geometry_planes,'axial_translation_z_mm':translation,'potentials_v':candidate_potentials,
        'rings':rings,'numerics':numerics,'pulse':pulse_identity,'source':source_identity,
        'realization_id':geometry.get('geometry_derivation',{}).get('accelerator',{}).get('realization_id'),
        'field_path':None if field_record is None else Path(field_record['path']),
        'checkpoint_path':None if checkpoint_record is None else Path(checkpoint_record['path'])}


def _local_accelerator_segment_times_ns(checkpoints: Path) -> dict[int, float]:
    """Return pre-pulse to local-exit elapsed time for particles with both events."""
    pre_pulse: dict[int, float] = {}
    local_exit: dict[int, float] = {}
    with checkpoints.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            particle_id = int(row["particle_id"])
            event = row.get("event")
            target = pre_pulse if event == "pre_pulse_state" else (
                local_exit if event == "local_accelerator_exit" else None
            )
            if target is not None:
                if particle_id in target:
                    raise ValueError(f"duplicate {event} for particle {particle_id}")
                target[particle_id] = float(row["instrument_time_us"])
    common = set(pre_pulse).intersection(local_exit)
    if not common:
        raise ValueError("checkpoint table has no complete pre-pulse to local-exit paths")
    return {particle_id: (local_exit[particle_id] - pre_pulse[particle_id]) * 1000.0 for particle_id in common}

def _event_particle_ids(checkpoints: Path) -> dict[str, set[int]]:
    result = {event: set() for event in C3_EVENTS}
    with checkpoints.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            event = row.get("event")
            if event in result:
                result[event].add(int(row["particle_id"]))
    return result

def _local_axis_initial_states(checkpoints: Path) -> tuple[dict[int, tuple[float, float]], float]:
    """Read the exact C3 pre-pulse z/vz states and common local-exit plane."""
    initial: dict[int, tuple[float, float]] = {}
    exit_planes: dict[int, float] = {}
    with checkpoints.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            particle_id = int(row["particle_id"])
            if row.get("event") == "pre_pulse_state":
                if particle_id in initial:
                    raise ValueError(f"duplicate pre_pulse_state for particle {particle_id}")
                initial[particle_id] = (float(row["z_mm"]), float(row["vz_mm_per_us"]))
            elif row.get("event") == "local_accelerator_exit":
                if particle_id in exit_planes:
                    raise ValueError(f"duplicate local_accelerator_exit for particle {particle_id}")
                exit_planes[particle_id] = float(row["z_mm"])
    common = set(initial).intersection(exit_planes)
    if not common:
        raise ValueError("checkpoint table has no local axis paths")
    if set(initial) != common or set(exit_planes) != common:
        raise ValueError("local axis reference may not discard incomplete checkpoint paths")
    values = np.asarray([exit_planes[item] for item in sorted(common)], dtype=float)
    if not np.all(np.isfinite(values)) or np.ptp(values) > 1.0e-9:
        raise ValueError("local_accelerator_exit is not one common axial plane")
    return initial, float(values[0])


def read_recorded_c3_source(source,scale,*,axis_field=False):
    """Read exact C3 archive values only under its successful HistoricalRun guard."""
    record=source.input('three_zone_t5_candidate')
    if Path(record['path'])!=(source.root/'inputs/three_zone_t5_candidate_resolved.json').resolve():
        raise ValueError('archived C3 design role path differs')
    summary_record=source.output('summary.json')
    csv_record=source.output('results/total_axis_field.csv' if axis_field else 'results/single_flight_particle_checkpoints.csv')
    design=_read(record);summary=_read(summary_record)
    _identity(design,1,'oatof_three_zone_simion_candidate_resolved','C3 design')
    if design.get('compiler_mode')!='C3_J3_EXACT_LOCAL_DIRECTION_V1' or design.get('qualification')!='CANDIDATE_ONLY':
        raise ValueError('archived C3 design derivation differs')
    evidence=design.get('c3_j3_evidence')
    if not isinstance(evidence,Mapping) or float(evidence.get('scale_h',math.nan))!=scale:
        raise ValueError('archived flight is not bound to its C3 scale')
    _identity(summary,1 if axis_field else 3,'rf_oatof_simion_single_flight_summary','C3 summary')
    if summary.get('status')!='success':raise ValueError('archived C3 summary is not successful')
    species=design.get('source_identity',{}).get('frozen_source',{})
    mass=float(species.get('mass_to_charge_th',math.nan));charge=species.get('charge_sign')
    if not math.isfinite(mass) or mass<=0 or charge not in (-1,1):
        raise ValueError('archived C3 design lacks a finite signed mass-to-charge identity')
    facts=dict(run_directory=str(source.root),design_bytes=record['bytes'],design_sha256=record['sha256'],
        particle_species=(mass,int(charge)),csv_path=Path(csv_record['path']))
    if axis_field:
        if summary.get('execution_mode')!='program_axis_field_export':
            raise ValueError('archived C3 source is not an exported program-axis field')
        facts['configured_pulse_time_us']=float(source.config.get('parameters',{}).get('pulse_time_us',math.nan))
    else:
        if summary.get('resolution_time_basis')!='detector_time_minus_pulse_effective_time':
            raise ValueError('archived C3 flight clock is not pulse-relative')
        census=summary.get('census')
        if not isinstance(census,Mapping) or any(int(census.get(event,-1))<0 for event in C3_EVENTS):
            raise ValueError('archived C3 flight lacks its census')
        facts['observation']=dict(run_directory=str(source.root),census={event:int(census[event]) for event in C3_EVENTS},
            pulse_time_us=float(summary['pulse_effective_time_us']),
            local_accelerator_segment_times_ns=_local_accelerator_segment_times_ns(facts['csv_path']),
            event_particle_ids=_event_particle_ids(facts['csv_path']))
    return facts
