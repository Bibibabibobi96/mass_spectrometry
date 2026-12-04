"""Ordinal tracing units and manifest-bound native completion projections.

The shared recovery planner owns reuse/replay; this adapter verifies SIMION
completion and scientific applicability. A unit is never a new mother cohort.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from msplatform.io.manifest_records import file_record,verify_record
from msplatform.execution.recovery import (
    WholeUnitReplayUnit, build_whole_unit_replay_plan, _whole_unit_artifact_hashes,
)


def partition_tracing_units(plan, *, unit_size=None, reused_unit_keys=()):
    """Slice insertion-order source ordinals, preserving every scientific ID."""
    count = len(plan['rows'])
    if unit_size is not None and (type(unit_size) is not int or unit_size <= 0):
        raise ValueError('tracing unit_size must be a positive integer')
    size = unit_size if unit_size is not None else max(count, 1)
    units = []
    for index, start in enumerate(range(0, count, size), 1):
        high = min(start+size, count)
        key = f'unit_{index:04d}'
        names = (['build_tracing_iob','verify_tracing_iob','tracing_fly'] if unit_size is None
                 else [f'{name}__{key}' for name in ('build_tracing_iob','verify_tracing_iob','tracing_fly')])
        units.append(dict(key=key,index=index,source_row_range=[start+1,high],
            expected_particle_ids=[row['particle_id'] for row in plan['rows'][start:high]],
            operation_ids=names,scheduler_batch=dict(index=index,count=high-start,
                particle_id_min=start+1,particle_id_max=high,simion_particle_id_offset=start)))
    reused = set(reused_unit_keys)
    if len(reused) != len(tuple(reused_unit_keys)) or not reused <= {unit['key'] for unit in units}:
        raise ValueError('tracing reused unit keys differ from the frozen ordinal partition')
    operations, dependencies = [], {}
    for unit in units:
        unit['action'] = 'reuse' if unit['key'] in reused else 'replay'
        if unit['action'] == 'replay':
            build, verify, fly = unit['operation_ids']
            operations.extend((build,verify,fly))
            dependencies.update({verify:[build],fly:[verify]})
    return dict(units=units,unit_size=unit_size,expected_operation_ids=operations,operation_dependencies=dependencies)


def slice_tracing_plan(plan, unit):
    """Only native execution rows/events are sliced; provenance mother stays full."""
    result = copy.deepcopy(plan)
    low, high = unit['source_row_range']
    result['rows'] = result['rows'][low-1:high]
    result['native_source_rows'] = result['native_source_rows'][low-1:high]
    ids = set(unit['expected_particle_ids'])
    result['propagation']['consumed_plane_events'] = [event for event in result['propagation']['consumed_plane_events']
                                                    if event['particle_id'] in ids]
    return result


def tracing_applicability(plan):
    """Freeze scientific meanings and exact renderer bytes, not owner paths.

    Clock record locations are transportation; their full remaining identities
    are retained. Every other selected source/policy field is included exactly.
    """
    from msplatform.adapters.simion.resources import native_resource_path
    from . import tracing_program
    from msplatform.execution.resources import resource_path
    names = ('build_tracing_iob.lua','iob_core.lua','oatof_analyzer_component.lua',
             'pulse_timing_hook.lua','rf_oatof_frontend_hook.lua','rf_drive.lua','voltage_waveforms.lua')
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        names=('build_tracing_iob.lua','iob_core.lua','model_drive.lua','rf_drive.lua','rf_tracing.lua')
        if plan['flight']['tracing_kind'] in {'independent_oa','neutral_sampled'}:names+=('pulse_timing_hook.lua','voltage_waveforms.lua')
        if plan['flight']['tracing_kind'] in {'rf_ip','ip_mr'}:
            names+=('pulse_timing_hook.lua','voltage_waveforms.lua','native_drive.lua',
                    'collision_hs1_gas.lua','rf_ip_gas_selection.lua','rf_ip_tracing_hs1.lua')
    if plan['flight'].get('has_ip_schedule'): names += ('native_drive.lua',)
    if plan['flight'].get('oa_focus_runtime') is not None: names += ('oa_focus_observer.lua',)
    if plan['flight'].get('has_hs1'): names += ('collision_hs1_gas.lua','rf_ip_gas_selection.lua','rf_ip_tracing_hs1.lua')
    if plan.get('scalar_field_basis') is not None:
        composer = ('split_scalar_field.lua' if plan['scalar_field_basis'].get('role') == 'split_off_on_scalar_binding'
                    else 'generic_scalar_field.lua' if plan['flight'].get('tracing_kind') in {'ip_mr', 'neutral_sampled'} else 'carrier_rf_pulse_scalar_field.lua')
        names += ('scalar_field_adapter.lua', composer)
    names += ('native_terminal_recording.lua',)
    resources = {name:hashlib.sha256(native_resource_path(name).read_bytes()).hexdigest() for name in names}
    resources['terminal_evidence.py'] = hashlib.sha256(Path(__file__).with_name('terminal_evidence.py').read_bytes()).hexdigest()
    resources['native_run_path.lua'] = hashlib.sha256(resource_path('native_run_path.lua').read_bytes()).hexdigest()
    resources['tracing_program.py'] = hashlib.sha256(Path(tracing_program.__file__).read_bytes()).hexdigest()
    # Keep both the still-active model compiler and the portable snapshot reader in recovery identity.
    from msplatform.adapters.simion import prepared_model
    from msplatform.backends.simion import model as model_compiler
    resources['model.py'] = hashlib.sha256(Path(model_compiler.__file__).read_bytes()).hexdigest()
    resources['prepared_model.py'] = hashlib.sha256(Path(prepared_model.__file__).read_bytes()).hexdigest()
    from msplatform.adapters.simion import trajectory_quality
    resources['trajectory_quality.py'] = hashlib.sha256(Path(trajectory_quality.__file__).read_bytes()).hexdigest()
    if plan.get('scalar_field_basis') is not None:
        scalar_modules = (('split_scalar_binding.py', 'scalar_sample_binding.py', 'split_scalar_workbench.py', 'native_plans.py') if plan['scalar_field_basis'].get('role') == 'split_off_on_scalar_binding'
            else ('ip_mr_tracing_admission.py', 'ip_mr_scalar_binding.py', 'scalar_sample_binding.py', 'ip_mr_collision_priority.py') if plan['flight'].get('tracing_kind') == 'ip_mr'
            else ('generic_scalar_binding.py', 'scalar_sample_binding.py', 'neutral_sampled_field.py', 'ip_mr_collision_lineage.py') if plan['flight'].get('tracing_kind') == 'neutral_sampled'
            else ('carrier_rf_pulse_scalar_binding.py', 'tracing_field_observation.py'))
        for name in scalar_modules:
            resources[name] = hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        if plan['scalar_field_basis'].get('role') == 'split_off_on_scalar_binding' or plan['flight'].get('tracing_kind') == 'ip_mr':
            from msplatform.adapters.simion import iob_placement
            resources['iob_placement.py'] = hashlib.sha256(Path(iob_placement.__file__).read_bytes()).hexdigest()
    resources['tracing_execution.py'] = hashlib.sha256(Path(__file__).with_name('tracing_execution.py').read_bytes()).hexdigest()
    resources['tracing_units.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        for name in ('rf_tracing_program.py','rf_tracing_execution.py','rf_tracing_collection.py'):
            resources[name]=hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
    resources['tracing_collection.py'] = hashlib.sha256(Path(__file__).with_name('tracing_collection.py').read_bytes()).hexdigest()
    fields = ('source_realization','field_manifest_identity','model_identity_sha256','rows','native_source_rows','source_provenance',
              'absolute_deadlines_us_by_particle_id','flight','propagation','observations','numerics')
    value = {key:copy.deepcopy(plan[key]) for key in fields}
    if 'focus_testplane_identity' in plan:
        value['focus_testplane_identity'] = copy.deepcopy(plan['focus_testplane_identity'])
        for name in ('oa_focus_model_projection.py','oa_focus_plan.py'):
            resources[name] = hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
        for name in ('campaign','component_contract'):
            value['observations']['oa_focus_authority'][name].pop('path',None)
    if plan['observations'].get('pulse_discovery') is not None:
        selector = Path(__file__).resolve().parents[2] / 'analysis' / 'pulse_selection.py'
        resources['pulse_selection.py'] = hashlib.sha256(selector.read_bytes()).hexdigest()
        if 'discovery_field_product_id' in plan:
            value['discovery_field_product_id'] = plan['discovery_field_product_id']
    if plan['flight'].get('tracing_kind') in {'rf_ip','ip_mr'} or plan['flight'].get('has_hs1'):
        value['hs1_identity'] = copy.deepcopy(plan['hs1_identity'])
    if plan['flight'].get('tracing_kind') == 'ip_mr':
        value['collision_priority'] = copy.deepcopy(plan['collision_priority'])
    if plan.get('scalar_field_basis') is not None:
        value['scalar_field_basis'] = copy.deepcopy(plan['scalar_field_basis'])
    if plan['flight'].get('tracing_kind') == 'neutral_sampled':
        value['neutral_source_identity'] = copy.deepcopy(plan['neutral_source_identity'])
    clocks = value['source_provenance']['clock_records']
    for key in ('clock_authority','instrument_epoch'):
        clocks[key].pop('path',None)
    # Provenance2 data_root resolves only the two explicitly bound clock files.
    clocks.pop('data_root',None)
    value['units'] = [{key:unit[key] for key in ('key','source_row_range','expected_particle_ids')}
                      for unit in plan['units']]
    value['renderer_resources'] = resources
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()



def require_tracing_executable_identity(plan, recovery, executable):
    """Bind native replay to the actual binary; pure reuse needs no tool.

    Paths are deployment details. A partial replay may combine completed units
    only when their recorded binary bytes match the newly selected executable.
    Historical missing identity stays unknown on read-only/complete reuse.
    """
    previous = recovery['index'].get('native_executable_identity') if recovery else None
    if not plan['expected_operation_ids']:
        return copy.deepcopy(previous)
    if executable is None or not Path(executable).is_file():
        raise ValueError('tracing executable identity requires the selected native executable')
    record = file_record(Path(executable),'solver_native_binary')
    selected = {key:record[key] for key in ('bytes','sha256')}
    if recovery and recovery['reused_unit_keys']:
        if previous is None:
            raise ValueError('tracing predecessor executable identity is missing for partial replay')
        if previous != selected:
            raise ValueError('tracing predecessor executable identity differs for partial replay')
    return selected


def _validate_completed_unit(row, plan, unit):
    from .tracing_collection import collect_tracing_logs
    from msplatform.adapters.simion.native_completion import require_one_fly_completion
    for key in ('stdout_record','process_record'):
        verify_record('completed tracing unit '+key,row[key])
    receipt = json.loads(Path(row['process_record']['path']).read_text(encoding='utf-8-sig'))
    observed, release = receipt.get('observation'),receipt.get('host_release')
    if (not isinstance(observed,dict) or observed.get('exit_code') != 0
            or observed.get('resource_budget_exceeded') is True
            or any(type(observed.get(key)) is not int or observed[key] <= 0
                   for key in ('root_process_id','root_process_started_at_utc_ticks'))
            or not isinstance(release,dict) or release.get('error') is not None
            or release.get('inherited') is not False or not release.get('token')
            or release.get('result') != dict(status='released',token=release['token'])):
        raise ValueError('tracing unit lacks natural successful exit and released actual owner')
    stdout = Path(row['stdout_record']['path'])
    with stdout.open(encoding='utf-8-sig') as stream:
        require_one_fly_completion(stream)
    subset = slice_tracing_plan(plan,unit)
    batch = dict(source_row_range=[1,len(subset['rows'])],expected_particle_ids=unit['expected_particle_ids'],
                 build_metadata=row['build_metadata'])
    strict = (plan['flight'].get('tracing_kind') in {'ip_mr','neutral_sampled'}
              or plan['flight'].get('oa_focus_runtime') is not None
              or (plan['flight'].get('tracing_kind') == 'rf_ip' and plan['flight'].get('original_birth_si') is True))
    return collect_tracing_logs([stdout],source_rows={item['particle_id']:item for item in subset['rows']},
        source_provenance=plan['source_provenance'],flight=plan['flight'],batches=[batch],
        cohort_scope='partition' if strict else 'complete')


_TRACING_UNIT_INDEX_FORMATS = {
    'tracing_units.json': (2, 'simion_tracing_units'),
    'tracking_units.json': (1, 'simion_tracking_units'),
}


def _tracing_unit_index_record(manifest):
    records = [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]
    indices = [row for row in records if isinstance(row, dict) and isinstance(row.get('path'), str)
               and Path(row['path']).name in _TRACING_UNIT_INDEX_FORMATS
               and Path(row['path']).parent.name == 'logs']
    if len(indices) != 1:
        raise ValueError('predecessor requires exactly one manifest-bound current or legacy tracing units output')
    return indices[0]


def _read_tracing_unit_index(index_record):
    version, role = _TRACING_UNIT_INDEX_FORMATS[Path(index_record['path']).name]
    index = json.loads(Path(index_record['path']).read_text(encoding='utf-8-sig'))
    if (not isinstance(index, dict) or type(index.get('schema_version')) is not int
            or index['schema_version'] != version or index.get('role') != role
            or not isinstance(index.get('units'), list)):
        raise ValueError(f'tracing unit index must match its exact SIMION v{version} filename, role and schema')
    return index


def select_tracing_recovery_records(manifest, *, hold_records=None):
    """Hold before parsing a current v2 or exact legacy v1 SIMION unit index."""
    index_record = _tracing_unit_index_record(manifest)
    if hold_records is not None:
        hold_records([index_record])
    index = _read_tracing_unit_index(index_record)
    immutable = index.get('immutable_inputs')
    if not isinstance(immutable, list) or not immutable:
        raise ValueError('stopped predecessor lacks its explicit unit input closure')
    needed = list(immutable)
    for row in index['units']:
        if not isinstance(row, dict) or type(row.get('complete')) is not bool:
            raise ValueError('stopped predecessor has invalid unit completion facts')
        if row['complete']:
            needed.extend([row['stdout_record'], row['process_record']])
    if hold_records is not None:
        hold_records(needed)
    return [index_record, *needed]


def inspect_tracing_recovery(plan, recovery_reference):
    """Read only a directly bound terminal manifest; never search ancestors."""
    verify_record('tracing predecessor manifest',recovery_reference)
    manifest_path = Path(recovery_reference['path']).resolve()
    if manifest_path.name != 'run_manifest.json':
        raise ValueError('tracing recovery requires the canonical run_manifest.json record')
    hashes, manifest = _whole_unit_artifact_hashes(manifest_path.parent)
    index_record = _tracing_unit_index_record(manifest)
    index = _read_tracing_unit_index(index_record)
    path = Path(index_record['path']).resolve()
    if hashlib.sha256(path.read_bytes()).hexdigest().upper() != hashes[path]:
        raise ValueError('tracing unit index hash differs')
    if (index.get('applicability_sha256') != tracing_applicability(plan)
            or [row['key'] for row in index['units']] != [unit['key'] for unit in plan['units']]):
        raise ValueError('tracing predecessor scientific applicability or partition differs')
    immutable = index.get('immutable_inputs')
    if not isinstance(immutable,list) or not immutable:
        raise ValueError('tracing predecessor lacks its frozen execution input closure')
    for record in immutable:
        if hashes.get(Path(record['path']).resolve()) != record['sha256'].upper():
            raise ValueError('tracing predecessor immutable input is not manifest-bound')
        verify_record('tracing predecessor immutable input',record)
    reused = []
    for row,unit in zip(index['units'],plan['units'],strict=True):
        if (row['source_row_range'] != unit['source_row_range'] or row['expected_particle_ids'] != unit['expected_particle_ids']
                or type(row.get('complete')) is not bool):
            raise ValueError('tracing predecessor ordinal/ID/completion facts differ')
        if not row['complete']:
            continue  # Do not read or reinterpret partial native output.
        for name in ('stdout_record','process_record'):
            record = row[name]; target = Path(record['path']).resolve()
            if hashes.get(target) != record['sha256'].upper():
                raise ValueError('completed tracing unit record is not direct-parent manifest-bound')
        _validate_completed_unit(row,plan,unit)
        reused.append(unit['key'])
    return dict(reused_unit_keys=reused,index=index,index_path=str(path),manifest=manifest,
                predecessor_run_dir=str(manifest_path.parent))


def prepare_tracing_recovery(plan, recovery_reference, *, output_dir):
    """Revalidate actual completion, then invoke the sole whole-unit planner."""
    inspected = inspect_tracing_recovery(plan,recovery_reference)
    reused = set(inspected['reused_unit_keys'])
    units = [WholeUnitReplayUnit(row['key'],
        (Path(inspected['index_path']),Path(row['stdout_record']['path']),Path(row['process_record']['path']))
        if row['key'] in reused else (Path('not-read-incomplete-'+row['key']),),row['key'] in reused)
        for row in inspected['index']['units']]
    replay = build_whole_unit_replay_plan(predecessor_run_dir=Path(inspected['predecessor_run_dir']),
        output_dir=Path(output_dir),units=units)
    return inspected,replay
