"""Decode only authenticated archived aperture campaign and native evidence."""
from __future__ import annotations
import csv
import json
import re
from pathlib import Path
from typing import Any
import numpy as np
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path,validate_file_record

PRE_CAMPAIGN_IDS=frozenset({'ideal_acceptance_300mm_aperture_height_pre_pulse_n5000','ideal_acceptance_300mm_terminal_aperture_height_axialgrid010_pre_pulse_n5000'})
FULL_CAMPAIGN_IDS=frozenset({'ideal_acceptance_300mm_aperture_height_full_flight_n5000','ideal_acceptance_300mm_terminal_aperture_height_axialgrid010_full_flight_n5000'})
CHECKPOINT_COLUMNS={"particle_id","event","z_mm","vz_mm_per_us","pulse_eligibility"}
STATE_COLUMNS={'particle_id','event','sample_index','z_mm','vz_mm_per_us','survival_status'}

def _read(record):
    value=json.loads(Path(record['path']).read_text(encoding='utf-8-sig'))
    if not isinstance(value,dict):raise ValueError('archived aperture member must be an object')
    return value

def _identity(value,version,role,label):
    if type(value.get('schema_version')) is not int or value['schema_version']!=version or value.get('role')!=role:
        raise ValueError('unsupported archived aperture '+label+' identity')

def read_aperture_campaign(record,held,*,full_flight):
    record=validate_file_record(record,'recorded aperture campaign')
    path=record_path(record)
    held.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
    value=_read(dict(record,path=str(path)))
    _identity(value,7,'rf_multipole_oatof_experiment_campaign','campaign')
    if value.get('status')!='exploration' or value.get('campaign_id') not in (FULL_CAMPAIGN_IDS if full_flight else PRE_CAMPAIGN_IDS):
        raise ValueError('analysis only accepts the registered archived aperture campaign')
    rows=value.get('experiments',{}).get('rows')
    if not isinstance(rows,list) or len(rows)!=8:raise ValueError('campaign must contain exactly eight arms')
    if any(not isinstance(row,dict) or not isinstance(row.get('run_id'),str) for row in rows) or len({row['run_id'] for row in rows})!=8:
        raise ValueError('campaign arm identities are missing or ambiguous')
    digest=value.get('experiments',{}).get('shared',{}).get('single_flight_three_zone_candidate',{}).get('sha256')
    if not isinstance(digest,str):raise ValueError('campaign lacks frozen three-zone design identity')
    return dict(campaign_id=value['campaign_id'],rows=rows,design_sha256=digest,record=dict(record,path=str(path)))

def expected_aperture_row(row: dict[str, Any]) -> tuple[str, str, float, str]:
    overrides = row.get("overrides")
    if not isinstance(overrides, dict):
        raise ValueError("campaign row lacks overrides")
    layout = overrides.get("single_flight_layout_profile_id")
    connection = overrides.get("connection_profile_id")
    if not isinstance(layout, str) or not isinstance(connection, str):
        raise ValueError("campaign row lacks layout or connection identity")
    if "square" in layout:
        realization = "square"
    elif "cylindrical" in layout:
        realization = "cylindrical"
    else:
        raise ValueError("campaign row layout is neither square nor cylindrical")
    match = re.search(r"_aperture_100x(\d+)_", connection)
    height_mm = float(match.group(1)) / 100.0 if match else 0.9
    return layout, realization, height_mm, connection

def read_pre_pulse_arrays(path: Path, expected_count: int) -> tuple[np.ndarray, np.ndarray]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not STATE_COLUMNS.issubset(reader.fieldnames):
            raise ValueError("state table lacks required pre-pulse fields")
        rows = list(reader)
    if len(rows) != expected_count:
        raise ValueError("state table row count differs from receipt")
    ids = np.asarray([int(row["particle_id"]) for row in rows], dtype=np.int64)
    if len(np.unique(ids)) != len(ids):
        raise ValueError("state table repeats particle IDs")
    if any(row["event"] != "pre_pulse_time_series_state" for row in rows):
        raise ValueError("state table contains a non pre-pulse event")
    if any(row["survival_status"] != "alive" for row in rows):
        raise ValueError("state table contains non-alive rows")
    samples = {int(row["sample_index"]) for row in rows}
    if len(samples) != 1:
        raise ValueError("aperture campaign state table must contain exactly one anchor sample")
    z = np.asarray([float(row["z_mm"]) for row in rows], dtype=float)
    vz = np.asarray([float(row["vz_mm_per_us"]) for row in rows], dtype=float)
    if not (np.all(np.isfinite(z)) and np.all(np.isfinite(vz))):
        raise ValueError("state table contains non-finite z or vz")
    return z, vz

def read_full_pre_pulse_arrays(path: Path) -> tuple[np.ndarray, np.ndarray, set[int]]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or not CHECKPOINT_COLUMNS.issubset(reader.fieldnames):
            raise ValueError("checkpoint table lacks required full-flight fields")
        rows = [row for row in reader if row.get("event") == "pre_pulse_state"]
    if not rows:
        raise ValueError("checkpoint table lacks pre_pulse_state rows")
    ids = [int(row["particle_id"]) for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("checkpoint table repeats particle IDs at pre_pulse_state")
    z_mm = np.asarray([float(row["z_mm"]) for row in rows], dtype=float)
    vz_mm_per_us = np.asarray([float(row["vz_mm_per_us"]) for row in rows], dtype=float)
    if not (np.all(np.isfinite(z_mm)) and np.all(np.isfinite(vz_mm_per_us))):
        raise ValueError("checkpoint table has non-finite pre-pulse phase-space values")
    return z_mm, vz_mm_per_us, set(ids)

def read_pre_pulse_members(source):
    summary_record=source.output('summary.json')
    receipt_record=source.output('results/pre_pulse_time_series_screening_receipt.json')
    states_record=source.output('results/pre_pulse_time_series_states.csv')
    summary=_read(summary_record);receipt=_read(receipt_record)
    _identity(summary,1,'rf_oatof_simion_single_flight_summary','pre-pulse summary')
    _identity(receipt,1,'rf_oatof_pre_pulse_time_series_screening_receipt','pre-pulse receipt')
    if summary.get('status')!='success' or receipt.get('status')!='success':
        raise ValueError('not a successful pre-pulse screen')
    return summary,receipt,states_record


def read_integration_parent(source,row,campaign_id):
    summary=_read(source.output('summary.json'))
    _identity(summary,1,'integration_family_source_closure_summary','parent summary')
    if summary.get('status')!='success':raise ValueError('parent run is not a successful integration closure')
    _,_,_,connection=expected_aperture_row(row)
    if (summary.get('campaign_id')!=campaign_id or summary.get('experiment_id')!=row['experiment_id']
            or summary.get('connection_profile_id')!=connection):
        raise ValueError('parent campaign, experiment, or connection identity differs')
    record=validate_file_record(source.manifest.get('inputs',{}).get('single_flight_transport_manifest'),'archived child manifest')
    declared=source.config.get('inputs',{}).get('single_flight_transport_manifest')
    path=record_path(record,base_dir=source.root)
    if not isinstance(declared,str) or path!=record_path({'path':declared},base_dir=source.root) or path.name!='run_manifest.json':
        raise ValueError('parent external child declaration differs from manifest')
    return dict(record,path=str(path))


def read_full_flight_members(source):
    roles={'initial_global_state':'inputs/single_flight_initial_global_state.csv',
           'three_zone_t5_candidate':'inputs/three_zone_t5_candidate_resolved.json',
           'oatof_resolved_geometry':'inputs/oatof_resolved_geometry.json'}
    records={}
    for role,relative in roles.items():
        record=source.input(role)
        if Path(record['path'])!=(source.root/relative).resolve():raise ValueError('archived full-flight '+role+' path differs')
        records[role]=record
    summary_record=source.output('summary.json');checkpoints_record=source.output('results/single_flight_particle_checkpoints.csv')
    summary=_read(summary_record);geometry=_read(records['oatof_resolved_geometry']);design=_read(records['three_zone_t5_candidate'])
    _identity(summary,3,'rf_oatof_simion_single_flight_summary','full-flight summary')
    _identity(geometry,1,'oa_tof_resolved_contract_do_not_edit','geometry')
    _identity(design,1,'oatof_three_zone_simion_candidate_resolved','design')
    if summary.get('status')!='success':raise ValueError('summary is not a successful full flight')
    initial=np.genfromtxt(Path(records['initial_global_state']['path']),delimiter=',',names=True,dtype=None,encoding='utf-8-sig')
    if initial.size!=5000 or 'particle_id' not in initial.dtype.names:raise ValueError('frozen mother cohort is incomplete')
    mother_ids={int(value) for value in np.atleast_1d(initial['particle_id'])}
    if len(mother_ids)!=5000:raise ValueError('frozen mother cohort identities differ')
    return dict(summary=summary,mother_ids=mother_ids,checkpoints=checkpoints_record,design_sha256=records['three_zone_t5_candidate']['sha256'],
        layout_profile_id=geometry.get('single_flight_layout_derivation',{}).get('layout_profile_id'),
        realization_id=geometry.get('geometry_derivation',{}).get('accelerator',{}).get('realization_id'))
