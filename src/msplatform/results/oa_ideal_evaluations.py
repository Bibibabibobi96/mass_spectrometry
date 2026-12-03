"""Typed outer evaluations and root audits for the OA–TOF ideal field models."""
from __future__ import annotations
from collections import defaultdict
import json
from pathlib import Path
import math
import re
from typing import Mapping
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records


def _struct(fields):
    return pa.struct([pa.field(name, kind) for name, kind in fields])


_INNER = _struct([(name, pa.float64()) for name in ('eta','u_r1_v','f_r2_v_per_mm')])
_AUDIT = _struct([(name, pa.int64() if name=='numerical_rank' else pa.bool_() if name=='passed' else pa.float64())
    for name in ('root_residual_infinity_norm','numerical_rank','condition_number','reciprocal_condition',
        'jacobian_stability_relative_error','gamma3_scaled','gamma3_step_uncertainty','passed')])
_POST = _struct([('audit_h_5e_5',_AUDIT),('audit_h_1e_4',_AUDIT),
    ('maximum_jacobian_relative_variation',pa.float64()),('maximum_gamma3_relative_variation',pa.float64()),
    ('stability_limit',pa.float64()),('physics_gates_passed',pa.bool_()),
    ('physics_failed_names',pa.list_(pa.string())),('post_root_passed',pa.bool_())])
_METRIC_NAMES = ('sample_count','sigma_2p2_population_ns','sigma_2p2_sample_ns','fwhm_2p2_ns','modes_2p2',
    'mean_tof_2p2_us','sigma_1p0_population_ns','sigma_1p0_sample_ns','fwhm_1p0_ns','modes_1p0','mean_tof_1p0_us')
_METRICS = _struct([(name,pa.int64() if name in ('sample_count','modes_2p2','modes_1p0') else pa.float64()) for name in _METRIC_NAMES])
_GATE = _struct([(name,pa.float64() if name in ('sigma_2p2_reduction','fwhm_2p2_reduction','sigma_1p0_degradation') else pa.bool_())
    for name in ('passed','sigma_2p2_reduction','fwhm_2p2_reduction','sigma_1p0_degradation',
                 'sigma_2p2_passed','fwhm_2p2_passed','sigma_1p0_passed','modes_2p2_passed','modes_1p0_passed')])
_FIELDS = {
 'rows': [('row_id',pa.string()),('sequence',pa.int64()),('role',pa.string()),
    ('accelerator_zones',pa.uint8()),('matched_control_row_id',pa.string()),
    ('zone1_length_mm',pa.float64()),('downstream_length_mm',pa.float64()),('split_fraction',pa.float64()),
    ('zone1_voltage_drop_v',pa.float64()),('attempt_count',pa.int64()),
    ('attempt_reason_census',pa.map_(pa.string(),pa.int64())),('clustered_root_count',pa.int64()),
    ('accepted_root_count',pa.int64()),('row_status',pa.string()),('selected_root_id',pa.string()),
    ('branch_policy',pa.string()),('performance_used',pa.bool_()),('reference_fixture_id',pa.string()),
    ('reference_coordinates',pa.list_(pa.float64())),('nearest_distance',pa.float64()),
    ('second_nearest_distance',pa.float64()),('nearest_distance_margin',pa.float64()),
    ('machine_safe_tie',pa.bool_()),('tie_rule',pa.string()),('metrics',_METRICS),
    ('accelerator_field_contrast',pa.float64()),('boundary_limited',pa.bool_()),('target_gate',_GATE),
    ('rank_index',pa.int64())],
 'root_audits': [('root_id',pa.string()),('row_id',pa.string()),('accepted',pa.bool_()),
    ('cluster_index',pa.int64()),('accepted_index',pa.int64()),('inner',_INNER),
    ('coordinates',pa.list_(pa.float64())),('distance_to_branch_reference',pa.float64()),
    ('jacobian_condition',pa.float64()),('post_root_audit',_POST)]}
_KINDS = {'rows':'oa_ideal_outer_evaluations','root_audits':'oa_ideal_root_audits'}
_FILENAMES = {'rows':'rows.parquet','root_audits':'root_audits.parquet'}
_UNITS = {'geometry':'mm','zone1_voltage_drop_v':'V','inner.u_r1_v':'V','inner.f_r2_v_per_mm':'V/mm',
    'inner.eta':'1','metrics.sigma':'ns','metrics.fwhm':'ns','metrics.mean_tof':'us','counts':'1',
    'scaled_coordinates':'1','rejected_nonfinite_audit_values':'IEEE nonfinite retained as numerical failure evidence'}


def _schema(name):
    return pa.schema([pa.field(key,kind) for key,kind in _FIELDS[name]])


def _selected_root(row, accepted):
    zones = row['accelerator_zones']
    if row['performance_used'] is not False:
        raise ValueError('Root selection must precede performance ranking')
    if zones == 2:
        if (row['branch_policy'] != 'unique_accepted_root_only' or row['machine_safe_tie'] is not False
                or any(row[name] is not None for name in ('reference_fixture_id', 'reference_coordinates',
                    'nearest_distance', 'second_nearest_distance', 'nearest_distance_margin'))
                or any(root['distance_to_branch_reference'] is not None for root in accepted)):
            raise ValueError('Two-zone root selection differs from the unique-root rule')
        return accepted[0] if len(accepted) == 1 else None
    reference = row['reference_coordinates']
    if (zones != 3 or row['branch_policy'] != 'scaled_parameter_distance_unique_nearest'
            or not row['reference_fixture_id'] or reference is None or len(reference) != 3
            or not all(math.isfinite(value) for value in reference)):
        raise ValueError('Three-zone root selection is missing its scaled reference')
    for root in accepted:
        coordinates = root['coordinates']
        distance = root['distance_to_branch_reference']
        if (len(coordinates) != 3 or distance is None or not math.isfinite(distance)
                or not math.isclose(distance, math.dist(coordinates, reference), rel_tol=1e-14, abs_tol=1e-15)):
            raise ValueError('Accepted root axis or distance differs from its scaled reference')
    ordered = sorted(accepted, key=lambda root: root['distance_to_branch_reference'])
    nearest = ordered[0]['distance_to_branch_reference'] if ordered else None
    second = ordered[1]['distance_to_branch_reference'] if len(ordered) > 1 else None
    margin = None if second is None else second - nearest
    tie = second is not None and second <= math.nextafter(nearest, math.inf)
    if (row['nearest_distance'], row['second_nearest_distance'], row['nearest_distance_margin'],
            row['machine_safe_tie']) != (nearest, second, margin, tie):
        raise ValueError('Three-zone root ordering or tie evidence differs')
    return ordered[0] if ordered and not tie else None


def _validate(tables):
    rows=tables['rows'].to_pylist(); roots=tables['root_audits'].to_pylist()
    ids={row['row_id']:row for row in rows}; root_ids={root['root_id'] for root in roots}
    if len(ids)!=len(rows) or any(not value for value in ids) or len(root_ids)!=len(roots):
        raise ValueError('benchmark rows and root audits require unique nonempty identities')
    roots_by_row = defaultdict(list)
    for root in roots:
        if not root['root_id'] or type(root['accepted']) is not bool:
            raise ValueError('root audit requires its explicit identity and acceptance fact')
        if root['accepted'] and (root['inner'] is None or root['coordinates'] is None
                or root['cluster_index'] is None or root['accepted_index'] is None
                or root['jacobian_condition'] is None or not math.isfinite(root['jacobian_condition'])):
            raise ValueError('accepted root requires its actual finite physical solution')
        if root['row_id'] not in ids or not isinstance(root['post_root_audit'],dict):
            raise ValueError('root audit has no bound benchmark row')
        if (type(root['cluster_index']) is not int or root['cluster_index'] < 0
                or root['post_root_audit']['post_root_passed'] is not root['accepted']):
            raise ValueError('Root cluster or post-root acceptance differs')
        roots_by_row[root['row_id']].append(root)
    ranks=[]
    for row in rows:
        if (not row['role'] or row['accelerator_zones'] not in (2, 3)
                or any(type(row[key]) is not int or row[key]<0 for key in ('sequence','attempt_count','clustered_root_count','accepted_root_count'))
                or row['attempt_reason_census'] is None
                or any(type(value) is not int or value<0 for _,value in row['attempt_reason_census'])
                or sum(value for _,value in row['attempt_reason_census'])!=row['attempt_count']):
            raise ValueError('benchmark identity, role or attempt census is invalid')
        control = row['matched_control_row_id']
        if control is not None and (row['accelerator_zones'] != 3 or control not in ids
                                    or ids[control]['accelerator_zones'] != 2):
            raise ValueError('Three-zone response control is not a bound two-zone row')
        actual=roots_by_row[row['row_id']]
        accepted=[root for root in actual if root['accepted'] is True]
        if (row['clustered_root_count']!=len(actual) or row['accepted_root_count']!=len(accepted)
                or len({root['cluster_index'] for root in actual}) != len(actual)
                or row['attempt_count']<len(actual)):
            raise ValueError('benchmark root census or branch policy differs')
        selected = _selected_root(row, accepted)
        if row['row_status']=='accepted_unique_root':
            if (selected is None or selected['root_id'] != row['selected_root_id'] or row['metrics'] is None
                    or selected['post_root_audit']['post_root_passed'] is not True):
                raise ValueError('Selected root differs from its audited branch rule')
            if any(not math.isfinite(float(value)) for value in row['metrics'].values()):
                raise ValueError('selected benchmark metrics must be finite')
        elif row['row_status'] not in ('no_accepted_root','ambiguous_multiple_accepted_roots') or row['selected_root_id'] is not None or row['metrics'] is not None:
            raise ValueError('unavailable benchmark root cannot carry selected metrics')
        if ((row['row_status']=='no_accepted_root' and accepted)
                or (row['row_status']=='ambiguous_multiple_accepted_roots' and (len(accepted)<2 or selected is not None))):
            raise ValueError('benchmark unavailable-root status differs from its actual audits')
        if row['rank_index'] is not None:
            if row['metrics'] is None or row['target_gate'] is None:
                raise ValueError('ranked benchmark row requires its observed metrics and target comparison')
            ranks.append(row['rank_index'])
    if sorted(ranks)!=list(range(1,len(ranks)+1)):
        raise ValueError('benchmark ranks are not a unique contiguous ordering')


def _current_audit(audit):
    return {('post_root_passed' if key=='workflow_post_root_passed' else key):value for key,value in audit.items()}


def write_ideal_evaluation_products(directory: Path, rows, *, ranked_rows, input_sha256: str,
                                    accelerator_zones_by_row: Mapping[str, int]) -> dict:
    if set(accelerator_zones_by_row) != {row.record['row_id'] for row in rows}:
        raise ValueError('Every outer evaluation needs its declared accelerator zone count')
    rank={row.record['row_id']:index for index,row in enumerate(ranked_rows,1)}
    if not rank.keys() <= accelerator_zones_by_row.keys():
        raise ValueError('Ranked evaluations must refer to recorded rows')
    outer_rows=[]; roots=[]
    for evaluated in rows:
        record=evaluated.record; branch=record['branch_selection_audit']; row_id=record['row_id']
        selected=None
        for accepted in branch['accepted_root_summaries']:
            root_id=f"{row_id}:accepted:{accepted['accepted_index']}"
            roots.append(dict(root_id=root_id,row_id=row_id,accepted=True,
                **{key:accepted[key] for key in ('cluster_index','accepted_index','inner','coordinates',
                     'distance_to_branch_reference','jacobian_condition')},
                post_root_audit=_current_audit(accepted['post_root_audit'])))
            if accepted['accepted_index']==branch['chosen_accepted_index']:
                selected=root_id
        for audit in record.get('rejected_candidate_audits',[]):
            cluster = audit['cluster_index']
            roots.append(dict(root_id=f'{row_id}:rejected:{cluster}',row_id=row_id,accepted=False,
                              cluster_index=cluster,post_root_audit=_current_audit(audit)))
        outer=record['outer']
        outer_rows.append(dict(row_id=row_id,sequence=record['sequence'],role=record['arm_role'],
            accelerator_zones=accelerator_zones_by_row[row_id], matched_control_row_id=record.get('matched_control_row_id'),
            zone1_length_mm=outer['d1_mm'],downstream_length_mm=outer['l23_mm'],split_fraction=outer['lambda'],
            zone1_voltage_drop_v=outer['delta_v1_v'],attempt_count=record['attempt_count'],
            attempt_reason_census=sorted(record['attempt_reason_census'].items()),
            clustered_root_count=record['clustered_root_count'],accepted_root_count=record['workflow_accepted_root_count'],
            row_status=record['row_status'],selected_root_id=selected,branch_policy=branch['policy'],
            **{key:branch[key] for key in ('performance_used','reference_fixture_id','reference_coordinates',
                'nearest_distance','second_nearest_distance','nearest_distance_margin','machine_safe_tie','tie_rule')},
            metrics=record.get('metrics'),accelerator_field_contrast=record.get('accelerator_field_contrast'),
            boundary_limited=record.get('boundary_limited'),target_gate=record.get('target_gate'),rank_index=rank.get(row_id)))
    tables={name:pa.Table.from_pylist(values,schema=_schema(name)) for name,values in (('rows',outer_rows),('root_audits',roots))}
    _validate(tables)
    references={}
    for name,table in tables.items():
        metadata={'schema_version':1,'kind':_KINDS[name],'units':_UNITS,'input_sha256':input_sha256}
        table=table.replace_schema_metadata({b'msplatform':json.dumps(metadata,sort_keys=True,allow_nan=False).encode()})
        path=directory/_FILENAMES[name];pq.write_table(table,path)
        references[name]=dict(file_record(path,recorded_path=Path(path.name)),schema_version=1,
            kind=_KINDS[name],status='complete',rows=table.num_rows,input_sha256=input_sha256)
    return references


def read_ideal_evaluation_products(directory: Path, references: Mapping) -> dict[str,pa.Table]:
    if not isinstance(references,Mapping) or set(references)!=set(_KINDS):
        raise ValueError('benchmark requires its exact row and root-audit products')
    if any(not isinstance(ref,Mapping) for ref in references.values()):
        raise ValueError('benchmark products require typed file references')
    identities={ref.get('input_sha256') for ref in references.values()}
    if len(identities)!=1 or not re.fullmatch('[0-9a-fA-F]{64}',str(next(iter(identities)))):
        raise ValueError('benchmark product physical-input identities differ')
    records=[]
    for name,reference in references.items():
        if (type(reference.get('schema_version')) is not int or reference['schema_version']!=1
                or reference.get('kind')!=_KINDS[name] or reference.get('status')!='complete'
                or reference.get('path')!=_FILENAMES[name] or type(reference.get('rows')) is not int):
            raise ValueError('invalid benchmark typed product reference')
        records.append(dict(reference,path=str(directory/_FILENAMES[name])))
    with guarded_input_records(records) as verify_inputs:
        tables={name:pq.read_table(directory/_FILENAMES[name]) for name in references}
        verify_inputs()
        for name,table in tables.items():
            metadata=json.loads((table.schema.metadata or {}).get(b'msplatform',b'{}'))
            if (not table.schema.equals(_schema(name),check_metadata=False) or table.num_rows!=references[name]['rows']
                    or type(metadata.get('schema_version')) is not int
                    or metadata!={'schema_version':1,'kind':_KINDS[name],'units':_UNITS,'input_sha256':references[name]['input_sha256']}):
                raise ValueError('benchmark table schema, rows, units or commitment differs')
        _validate(tables)
        return tables
