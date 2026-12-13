"""Ordinal/full-mother recovery and actual original-owner inert process tests.

Inert Python emits explicitly synthetic TRACE. No SIMION/PA/native qualification.
"""
import copy
from msplatform.io.component_particle_state_table import read_component_particle_states
from msplatform.applications.tracing_recovery import tracing_applicability, prepare_tracing_recovery_for_session
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

from tests.contracts import test_simion_tracing_execution as base_fixture
from msplatform.applications.simion_tracing_plan import plan_tracing_execution
from msplatform.applications.field_admission import require_downstream_reuse
from msplatform.applications.simion_tracing_execution import execute_tracing
from msplatform.adapters.simion.tracing_units import partition_tracing_units, slice_tracing_plan, require_tracing_executable_identity
from msplatform.applications.tracing_recovery import inspect_tracing_recovery
from msplatform.results.simion_tracing_units import select_tracing_recovery_records
from msplatform.execution import owner
from msplatform.execution.capacity_policy import load_capacity_policy as _capacity_policy
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import file_record
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore


from tests.contracts.test_support.terminal_evidence_fixture import inert_wire_source

INERT = inert_wire_source() + r'''
import json,sys,time
from pathlib import Path
p=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))

def await_file(path):
    target=Path(path)
    deadline=time.monotonic()+120
    while not target.is_file():
        if time.monotonic()>=deadline:raise RuntimeError('inert tracing barrier timed out: '+str(target))
        time.sleep(.05)
    return target

if p['kind']=='build':
    Path(p['iob']).write_bytes(b'INERT_NOT_IOB')
    print('SINGLE_REFLECTION_IOB=PASS',flush=True)
elif p['kind']=='verify':print('SINGLE_REFLECTION_IOB_REOPEN=PASS',flush=True)
else:
    for ion,row in enumerate(p['rows'],1):
        pid,t=row['particle_id'],row['instrument_time_us']
        state=' '.join(f'{a}_mm={row["position_"+a+"_mm"]:.17g}' for a in 'xyz')+' '+' '.join(f'v{a}_mm_per_us={row["velocity_"+a+"_m_s"]/1000:.17g}' for a in 'xyz')
        xyz=' '.join(f'{a}={row["position_"+a+"_mm"]:.17g}' for a in 'xyz')
        print(f'TRACE: source_release ion={ion} particle_id={pid} instrument_time_us={t:.17g} {state}')
        print(f'TRACE: handoff_terminal_raw ion={ion} instance=3 instrument_time_us={t+1:.17g} {state}')
        print(f'TRACE: non_detector_splat ion={ion} instance=3 t={t+1:.17g} {xyz} zmax=0')
        print("\n".join(terminal_wire_lines(row,ion,p["native_run"],t+1,3)))
    if p.get('partial'):
        await_file(p['wait_for_ready'])
        sys.exit(7)
    if p.get('ready_signal'):
        Path(p['ready_signal']).touch(exist_ok=False)
        receipt=json.loads(await_file(p['wait_for_failure_observation']).read_bytes())
        assert receipt['operation_id']=='tracing_fly__unit_0002'
        assert receipt['exit_code']==7 and receipt['root_process_id']>0
        assert receipt['root_process_started_at_utc_ticks']>0
    print(f'status,Fly completed. {len(p["rows"])} splats',flush=True)
'''


_TRACING_FIXTURE_RUN_PREFIX = '20261104_120000__test__python__tracing'
_FAILED_TRACE_RUN_ID = _TRACING_FIXTURE_RUN_PREFIX + '-failed'
_TRACING_FAILING_FLY = 'tracing_fly__unit_0002'


def _is_failed_trace_wave(session):
    return session.run_id == _FAILED_TRACE_RUN_ID


def _fixture_wave_barrier(session, name, *, partial, ready):
    failed = _is_failed_trace_wave(session)
    if partial != (failed and name == _TRACING_FAILING_FLY):
        raise ValueError('inert partial child differs from failed wave identity')
    if partial:
        return {'partial': True, 'wait_for_ready': str(ready)}
    if failed and name == 'tracing_fly__unit_0001':
        return {'ready_signal': str(ready),
                'wait_for_failure_observation': str(ready.with_suffix('.observed.json'))}
    return {}


def _add_fixture_failure_observer(source, signal):
    marker = '      $batchFailureDetected=$true'
    if source.count(marker) != 1:
        raise ValueError('inert fixture could not find the one pending-cancellation boundary')
    observer = r'''
      foreach($fixtureFailed in $failedThisCycle){
        if($fixtureFailed.name -ceq 'tracing_fly__unit_0002' -and $fixtureFailed.exit_code -eq 7 -and
            $fixtureFailed.specification.PSObject.Properties.Name -contains 'exclusive_resource_key' -and
            $fixtureFailed.specification.exclusive_resource_key -ceq 'inert-failure-barrier'){
          $fixtureSignal='__INERT_FAILURE_OBSERVATION__'
          $fixtureEvidence=@{operation_id=[string]$fixtureFailed.name;exit_code=[int]$fixtureFailed.exit_code;
            root_process_id=[int]$fixtureFailed.root_process_id;
            root_process_started_at_utc_ticks=[int64]$fixtureFailed.root_process_started_at_utc_ticks}
          [IO.File]::WriteAllText("$fixtureSignal.tmp",($fixtureEvidence|ConvertTo-Json -Compress))
          [IO.File]::Move("$fixtureSignal.tmp",$fixtureSignal)
        }
      }'''
    return source.replace(marker, marker + observer.replace(
        '__INERT_FAILURE_OBSERVATION__', str(signal).replace("'", "''")), 1)


class TracingUnitPlanTests(unittest.TestCase):
    def test_failed_wave_payload_exactly_matches_grouped_inert_transport(self):
        from tests.contracts.test_support.grouped_tracing_fixture import grouped_inert_transport

        operations = tuple(f'tracing_fly__unit_{index:04d}' for index in range(1, 5))
        specs = [{'operation_id': name, 'scheduler_batch': {'index': i}, 'arguments': []}
                 for i, name in enumerate(operations, 1)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ready = root / 'unit_0001.ready'
            group = grouped_inert_transport(lambda _session, rows, **_kwargs: rows,
                lambda session, name, _argv, *, partial_log: _fixture_wave_barrier(
                    session, name, partial=partial_log, ready=ready), [], is_failed=_is_failed_trace_wave)
            for label in ('failed', 'resumed', 'fresh', 'failed-after-reuse'):
                session = SimpleNamespace(run_id=_TRACING_FIXTURE_RUN_PREFIX+'-'+label,
                    expected_operation_ids=operations, log_dir=root)
                by_name = {item['operation_id']: item['arguments'] for item in group(session, specs)}
                with self.subTest(label=label):
                    self.assertEqual(by_name[_TRACING_FAILING_FLY],
                        {'partial': True, 'wait_for_ready': str(ready)} if label == 'failed' else {})
                    self.assertEqual(by_name[operations[0]], {'ready_signal': str(ready),
                        'wait_for_failure_observation': str(ready.with_suffix('.observed.json'))}
                        if label == 'failed' else {})
                    self.assertEqual([by_name[name] for name in operations[2:]], [{}, {}])
                    with self.assertRaisesRegex(ValueError, 'failed wave identity'):
                        _fixture_wave_barrier(session, operations[2], partial=True, ready=ready)


    def test_recovery_record_selector_separates_current_v2_and_exact_legacy_v1(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'input.json').write_text('{}', encoding='utf-8')
            (root / 'stdout.log').write_text('complete', encoding='utf-8')
            (root / 'process.json').write_text('{}', encoding='utf-8')
            immutable = file_record(root / 'input.json', 'required_evidence')
            stdout = file_record(root / 'stdout.log', 'required_evidence')
            process = file_record(root / 'process.json', 'required_evidence')
            records = {}
            for name, version, role in (('tracing_units.json', 2, 'simion_tracing_units'),
                                        ('tracking_units.json', 1, 'simion_tracking_units')):
                index_path = root / 'logs' / name
                index_path.parent.mkdir(exist_ok=True)
                index = {'schema_version': version, 'role': role,
                         'immutable_inputs': [immutable], 'units': [{'key': 'unit_0001', 'complete': True,
                         'stdout_record': stdout, 'process_record': process}]}
                index_path.write_text(json.dumps(index), encoding='utf-8')
                records[name] = file_record(index_path, 'required_evidence')
                self.assertEqual(select_tracing_recovery_records({'outputs': [records[name]]}),
                                 [records[name], immutable, stdout, process])
            from msplatform.results import simion_tracing_units as unit_records
            held = []
            original_read = unit_records._read_tracing_unit_index
            def read_after_hold(record):
                self.assertEqual(held, [records['tracing_units.json']])
                return original_read(record)
            with patch.object(unit_records, '_read_tracing_unit_index', side_effect=read_after_hold):
                select_tracing_recovery_records({'outputs': [records['tracing_units.json']]}, hold_records=held.extend)
            self.assertEqual(held, [records['tracing_units.json'], immutable, stdout, process])
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                select_tracing_recovery_records({'outputs': list(records.values())})
            with self.assertRaisesRegex(ValueError, 'exactly one'):
                select_tracing_recovery_records({'outputs': []})
            for name, version, role in (('tracing_units.json', 1, 'simion_tracing_units'),
                                        ('tracing_units.json', 2, 'simion_tracking_units'),
                                        ('tracking_units.json', 2, 'simion_tracking_units'),
                                        ('tracking_units.json', 1, 'simion_tracing_units'),
                                        ('tracing_units.json', 3, 'simion_tracing_units')):
                with self.subTest(name=name, version=version, role=role):
                    path = root / 'logs' / name
                    path.write_text(json.dumps({'schema_version': version, 'role': role, 'units': []}), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'exact SIMION'):
                        select_tracing_recovery_records({'outputs': [records[name]]})

    def test_all_consumers_bind_shared_terminal_collection(self):
        from msplatform.applications.tracing_recovery import tracing_applicability
        case=base_fixture.TracingExecutionPlanTests();case.setUp()
        original_read=Path.read_bytes
        def changed_collector(path):
            content=original_read(path)
            return content+b'\n# changed terminal collection\n' if path.name=='tracing_collection.py' else content
        for kind in (None,'independent_rf'):
            plan=case.plan(unit_size=27)
            if kind is not None:plan['flight']['tracing_kind']=kind
            before=tracing_applicability(plan)
            with patch.object(Path,'read_bytes',new=changed_collector):
                self.assertNotEqual(tracing_applicability(plan),before)
            package = Path(tracing_applicability.__code__.co_filename).resolve().parents[1]
            for relative in ('applications/tracing_recovery.py', 'applications/simion_tracing_execution.py',
                             'applications/simion_tracing_plan.py',
                             'execution/resources/native_run_path.lua',
                             'adapters/simion/tracing_units.py',
                             'results/simion_tracing_units.py'):
                selected_path = (package / relative).resolve()
                def changed_role(path):
                    body = original_read(path)
                    return body + b'\n# actual unit role mutation\n' if path.resolve() == selected_path else body
                with patch.object(Path, 'read_bytes', changed_role):
                    self.assertNotEqual(tracing_applicability(plan), before)

    def test_runtime_and_replay_bind_one_required_shared_native_path_resource(self):
        from msplatform.applications.tracing_recovery import (
            _tracing_native_source_paths, tracing_applicability, tracing_runtime_sources,
        )
        from msplatform.execution.resources import resource_path
        case = base_fixture.TracingExecutionPlanTests()
        case.setUp()
        plan = case.plan()
        _, runtime_path, _ = tracing_runtime_sources(plan)
        self.assertEqual(runtime_path, resource_path('native_run_path.lua'))
        self.assertEqual(_tracing_native_source_paths(plan)['native_run_path.lua'], runtime_path)
        with patch('msplatform.execution.resources.resource_path',
                   side_effect=FileNotFoundError('missing installed shared native path helper')):
            for select in (tracing_runtime_sources, tracing_applicability):
                with self.assertRaisesRegex(FileNotFoundError, 'missing installed shared native path helper'):
                    select(plan)

    def test_sampled_recovery_fingerprints_selected_generic_composer(self):
        import hashlib
        from msplatform.applications import tracing_recovery
        from msplatform.adapters.simion.resources import native_resource_path

        case=base_fixture.TracingExecutionPlanTests();case.setUp()
        plan=case.plan(unit_size=27)
        plan['flight']['tracing_kind']='ip_mr'
        plan['scalar_field_basis']={'explicit':'fixture'}
        plan['hs1_identity']={'explicit':'fixture'}
        plan['collision_priority']={'explicit':'fixture'}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); generic=root/'generic_scalar_field.lua';generic.write_bytes(b'fixture-composer-a')
            names=[]
            def selected_resource(name):
                names.append(name)
                return generic if name=='generic_scalar_field.lua' else native_resource_path(name)
            with patch('msplatform.adapters.simion.resources.native_resource_path',side_effect=selected_resource):
                applicability=tracing_recovery.tracing_applicability(plan)
                self.assertIn('generic_scalar_field.lua',names)
                self.assertNotIn('ip_mr_scalar_field.lua',names)
                manifest=root/'run_manifest.json';manifest.write_text('{}',encoding='utf-8')
                index_path=root/'logs'/'tracking_units.json';index_path.parent.mkdir()
                index={'schema_version':1,'role':'simion_tracking_units','applicability_sha256':applicability,
                       'units':[{'key':unit['key']} for unit in plan['units']]}
                index_path.write_text(json.dumps(index),encoding='utf-8')
                hashes={index_path.resolve():hashlib.sha256(index_path.read_bytes()).hexdigest().upper()}
                with patch.object(tracing_recovery,'_whole_unit_artifact_hashes',
                                  return_value=(hashes,{'outputs':[file_record(index_path)]})):
                    with self.assertRaisesRegex(ValueError,'lacks its frozen execution input closure'):
                        tracing_recovery.inspect_tracing_recovery(plan,file_record(manifest))
                    generic.write_bytes(b'fixture-composer-b')
                    self.assertNotEqual(tracing_recovery.tracing_applicability(plan),applicability)
                    with self.assertRaisesRegex(ValueError,'scientific applicability'):
                        tracing_recovery.inspect_tracing_recovery(plan,file_record(manifest))

                names.clear();plan['flight']['tracing_kind']='neutral_sampled'
                plan['neutral_source_identity']={'explicit':'fixture'}
                tracing_recovery.tracing_applicability(plan)
                self.assertIn('generic_scalar_field.lua',names)
                self.assertNotIn('ip_mr_scalar_field.lua',names)
                # SFI retains its separate existing composer identity.
                names.clear();plan['flight']['tracing_kind']='independent_rf'
                tracing_recovery.tracing_applicability(plan)
                self.assertIn('carrier_rf_pulse_scalar_field.lua',names)
                self.assertNotIn('generic_scalar_field.lua',names)

    def test_recovery_rejects_same_directory_sidecar_before_reading_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            sidecar=Path(directory)/'result.json';sidecar.write_text('{}',encoding='utf-8')
            with patch('msplatform.applications.tracing_recovery._whole_unit_artifact_hashes') as read:
                with self.assertRaisesRegex(ValueError,'canonical run_manifest.json'):
                    inspect_tracing_recovery({},file_record(sidecar,'required_evidence'))
                read.assert_not_called()

    def test_partial_replay_binds_binary_bytes_and_missing_identity_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            tool=Path(directory)/'first.exe';tool.write_bytes(b'INERT_IDENTITY_A')
            relocated=Path(directory)/'elsewhere.exe';relocated.write_bytes(tool.read_bytes())
            changed=Path(directory)/'changed.exe';changed.write_bytes(b'INERT_IDENTITY_B')
            plan={'expected_operation_ids':['tracing_fly__unit_0002']}
            identity=require_tracing_executable_identity(plan,None,tool)
            recovery={'index':{'native_executable_identity':identity},'reused_unit_keys':['unit_0001']}
            self.assertEqual(require_tracing_executable_identity(plan,recovery,relocated),identity)
            with self.assertRaisesRegex(ValueError,'executable identity differs'):
                require_tracing_executable_identity(plan,recovery,changed)
            historical={'index':{},'reused_unit_keys':['unit_0001']}
            with self.assertRaisesRegex(ValueError,'executable identity is missing'):
                require_tracing_executable_identity(plan,historical,tool)
            historical['reused_unit_keys']=[]
            self.assertEqual(require_tracing_executable_identity(plan,historical,changed),
                             require_tracing_executable_identity(plan,None,changed))
            with self.assertRaisesRegex(ValueError,'selected native executable'):
                require_tracing_executable_identity(plan,recovery,None)

    def test_reused_version_comes_only_from_completed_matching_parent(self):
        # Software-only adapter seam; no binary or native output is claimed.
        from msplatform.applications.simion_tracing_execution import _publish_split_particle_data
        identity={'bytes':123,'sha256':'A'*64}
        plan={'expected_operation_ids':[],'observations':{'plane_observations':[]},'rows':[],
              'flight':{'detector_instance':4},'species':[]}
        geometry={'native_frame_id':'fixture'}
        document={'drive':{'clock':{'clock_epoch_id':'fixture','authority_sha256':'A'*64}}}
        class Session:
            context=SimpleNamespace(tools={})
            def __init__(self,root):self.result_dir=root
            def declare_file(self,path,role):return path
            def canonical_path(self,path):return path
        def write_fixture(directory,result,*,metadata):
            for name in ('initial_states.parquet','terminal_states.parquet','events.parquet','trajectories.h5','execution.json'):
                (directory/name).write_bytes(b'inert-result-fixture')
        for status, parent_version, previous, expected in (
            ('complete','inert_fixture_not_simion',identity,'inert_fixture_not_simion'),
            ('complete',None,identity,None),('failed','inert_fixture_not_simion',identity,None),
            ('complete','unavailable',identity,None),
            ('complete','inert_fixture_not_simion',{'bytes':124,'sha256':'B'*64},None)):
            with self.subTest(status=status,parent_version=parent_version,previous=previous), tempfile.TemporaryDirectory() as directory:
                recovery={'manifest':{'products':{'trajectory':{'status':status,'metadata':{'backend_version':parent_version}}}},
                          'index':{'native_executable_identity':previous}}
                with patch('msplatform.applications.simion_tracing_execution.windows_binary_version') as lookup,\
                     patch('msplatform.applications.simion_tracing_execution.build_simion_trace_result',return_value='inert'),\
                     patch('msplatform.results.particle_data.write_particle_data',side_effect=write_fixture),\
                     patch('msplatform.results.particle_data.read_particle_data'):
                    if expected is None:
                        with self.assertRaisesRegex(ValueError,'authenticated predecessor SIMION version'):
                            _publish_split_particle_data(Session(Path(directory)),plan,{},geometry,document,identity,{},recovery=recovery)
                    else:
                        _, version=_publish_split_particle_data(Session(Path(directory)),plan,{},geometry,document,identity,{},recovery=recovery)
                        self.assertEqual(version,expected)
                lookup.assert_not_called()

    def test_complete_reuse_preserves_recorded_or_unknown_identity_without_tools(self):
        prior={'bytes':17,'sha256':'A'*64}
        with patch('msplatform.adapters.simion.tracing_units.file_record',side_effect=AssertionError('no tool read')):
            for identity in (prior,None):
                recovery={'index':{'native_executable_identity':identity},'reused_unit_keys':['unit_0001']}
                self.assertEqual(require_tracing_executable_identity({'expected_operation_ids':[]},recovery,None),identity)
            self.assertIsNone(require_tracing_executable_identity({'expected_operation_ids':[]},
                {'index':{},'reused_unit_keys':['unit_0001']},None))
            self.assertIsNone(require_tracing_executable_identity({'expected_operation_ids':[]},None,None))

    def test_slice_copies_only_selected_execution_records_and_detaches_nested_values(self):
        class CountedRow(dict):
            copies = 0

            def __deepcopy__(self, memo):
                type(self).copies += 1
                return copy.deepcopy(dict(self), memo)

        ids = (50, 9, 70, 2, 15, 41)
        def cohort():
            return [CountedRow(particle_id=pid, payload=[]) for pid in ids]
        plan = dict(rows=cohort(), native_source_rows=cohort(),
                    propagation=dict(consumed_plane_events=cohort(), controls=[]),
                    source_provenance=dict(mother_records=[{"keep": []}]))
        units = partition_tracing_units(plan, unit_size=2)['units']
        for unit in units:
            sliced = slice_tracing_plan(plan, unit)
            for rows in (sliced['rows'], sliced['native_source_rows'], sliced['propagation']['consumed_plane_events']):
                self.assertEqual([row['particle_id'] for row in rows], unit['expected_particle_ids'])
                rows[0]['payload'].append('child')
            sliced['propagation']['controls'].append('child')
            sliced['source_provenance']['mother_records'][0]['keep'].append('child')
        self.assertEqual(CountedRow.copies, 3 * len(ids))
        self.assertEqual(plan['rows'], cohort())
        self.assertEqual(plan['native_source_rows'], cohort())
        self.assertEqual(plan['propagation'], dict(consumed_plane_events=cohort(), controls=[]))
        self.assertEqual(plan['source_provenance']['mother_records'], [{"keep": []}])

    def test_ordinal_partition_not_ids_and_global_mother_immutable(self):
        case=base_fixture.TracingExecutionPlanTests();case.setUp()
        plan=case.plan(unit_size=27)
        self.assertEqual(plan['execution_profile'],'explicit_fixed_ordinal_tracing_units_v1')
        self.assertEqual([len(unit['expected_particle_ids']) for unit in plan['units']],[27,27,27,19])
        self.assertEqual(len(plan['expected_operation_ids']),12)
        before=copy.deepcopy(plan)
        for unit in plan['units']:
            sliced=slice_tracing_plan(plan,unit)
            self.assertEqual([row['particle_id'] for row in sliced['rows']],unit['expected_particle_ids'])
            self.assertEqual(sliced['source_provenance']['mother_records'],plan['source_provenance']['mother_records'])
            self.assertEqual(sliced['absolute_deadlines_us_by_particle_id'],plan['absolute_deadlines_us_by_particle_id'])
        self.assertEqual(plan,before)
        for invalid in (True,0,-1,2.5,'25'):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):case.plan(unit_size=invalid)
        selected=partition_tracing_units(plan,unit_size=27,reused_unit_keys=['unit_0003','unit_0001'])
        self.assertEqual(len(selected['expected_operation_ids']),6)
        self.assertEqual([u['action'] for u in selected['units']],['reuse','replay','reuse','replay'])
        self.assertEqual(partition_tracing_units(plan,unit_size=27,reused_unit_keys=[u['key'] for u in plan['units']])['expected_operation_ids'],[])
        for bad in (['unit_0001','unit_0001'],['unknown']):
            with self.assertRaises(ValueError):partition_tracing_units(plan,unit_size=27,reused_unit_keys=bad)


@unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows PowerShell required')
class TracingUnitOwnerTests(unittest.TestCase):
    def test_original_owner_four_units_out_of_order_partial_replay_then_zero_calls(self):
        """Real owner/dispatcher/guards/children, controlled test-only role/CPU seams."""
        case=base_fixture.TracingExecutionPlanTests();case.setUp()
        release = case.case['release']
        batch_counts = (17, 42, 11, 30)
        particle_ids = release['particle_ids']
        case.packet = base_fixture.particle_release_api.sample_release(
            dict(release, relative_weights={pid: 1. + i / 100 for i, pid in enumerate(particle_ids)})
        ).to_dict()
        self.assertTrue(os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'),'shared GATE required')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            artifact,_session,producer=base_fixture.tracing_action_fixture(case,root)
            case.clocks={key:dict(artifact.data_records[key],path=str(artifact.data_path(key)))
                         for key in ('clock_authority','instrument_epoch')}
            script=root/'inert.py';script.write_text(INERT,encoding='utf-8',newline='\n')
            budget=root/'budget.json';budget.write_text('{"bytes":67108864}',encoding='utf-8')
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools={'simion':Path(sys.executable)},
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']),
                policy_path=resource_path('host_resource_policy.json'))
            copied=root/'copied-ps';copied.mkdir()
            originals={}
            for name in ('batch_process_owner.ps1','simion_dispatch_support.ps1','resource_process_support.ps1','host_execution_lease.ps1','payload_file_support.ps1'):
                raw=resource_path(name).read_bytes();originals[name]=raw;text=raw.decode('utf-8')
                if name=='batch_process_owner.ps1':
                    marker=". (Join-Path $PSScriptRoot 'simion_dispatch_support.ps1')"
                    text=text.replace(marker,marker+"\nfunction Assert-HostResourceHeavyStage {}\nfunction Get-SystemCpuPercent {return 0}\n")
                    # Reserve the same fixture-only scheduler slot for units 2 and 4.
                    # Unit 4 must be pending when the real owner observes unit 2's failure.
                    prepare_marker = '  $prepare={param($observed)'
                    self.assertEqual(text.count(prepare_marker), 1)
                    text = text.replace(prepare_marker, """  if($request.run_id -ceq '__FAILED_TRACE_RUN_ID__'){
    foreach($fixtureSpec in $specifications){
      if($fixtureSpec.name -in @('tracing_fly__unit_0002','tracing_fly__unit_0004')){
        $fixtureSpec | Add-Member -NotePropertyName exclusive_resource_key -NotePropertyValue 'inert-failure-barrier'
      }
    }
  }
""".replace('__FAILED_TRACE_RUN_ID__', _FAILED_TRACE_RUN_ID) + prepare_marker)
                if name=='simion_dispatch_support.ps1':
                    text = _add_fixture_failure_observer(text, root/'unit_0001.observed.json')
                (copied/name).write_text(text,encoding='utf-8',newline='\n')
            actual_single,actual_group=RunSession.run_process,RunSession.run_process_group
            from msplatform.execution.simion_dispatch import plan_simion_dispatch as actual_plan
            calls=[]
            def payload(session,name,argv,*,partial_log=False):
                key=name.split('__')[-1];index=int(key.split('_')[-1]);low=sum(batch_counts[:index-1]);high=low+batch_counts[index-1]
                value={'kind':'fly' if name.startswith('tracing_fly') else ('build' if name.startswith('build_') else 'verify')}
                if value['kind']=='fly':
                    value.update(native_run=key,rows=read_component_particle_states(session.input_dir/'canonical_source_states.parquet')[low:high],
                        **_fixture_wave_barrier(session, name, partial=partial_log, ready=root/'unit_0001.ready'))
                else:value['iob']=str(session.run_dir/'units'/key/'simion/tracing/instrument.iob')
                target=session.declare_file(session.input_dir/(name+'.inert.json'),'required_evidence')
                target.write_text(json.dumps(value),encoding='utf-8')
                session.add_input('inert_'+name,file_record(target,'required_evidence'))
                return ['-I','-B',str(script),str(target)]
            def single(session,name,*,immutable_input_records=(),**kwargs):
                kwargs['immutable_input_records']=immutable_input_records
                calls.append((session.run_id,name))
                kwargs.update(arguments=payload(session,name,kwargs['arguments']),executable=Path(sys.executable),role='GATE',stage='unclassified')
                return actual_single(session,name,**kwargs)
            from tests.contracts.test_support.grouped_tracing_fixture import grouped_inert_transport
            group=grouped_inert_transport(actual_group,payload,calls,is_failed=_is_failed_trace_wave,
                sort_failed=lambda row:{3:0,2:1,1:2,4:3}[row['scheduler_batch']['index']])
            def dispatch(*args,**kwargs):
                value=actual_plan(*args,**kwargs)
                value['estimation']=dict(kind='exact_resource_profile',per_process_memory_budget_bytes=1024**2,
                    per_process_cpu_percent=1.,observed_batch_work_units=max(batch_counts))
                value['limits'].update(maximum_concurrency=2,launch_stagger_seconds=1)
                return value
            def fail_after_reuse(session,execute_action):
                execute_action(session)
                raise RuntimeError('INERT_FAIL_AFTER_REUSE')
            store=ArtifactStore(root/'store')
            def failed_run(label):
                run_id=_TRACING_FIXTURE_RUN_PREFIX+'-'+label
                with store._db() as db:
                    asset_id=db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?',(run_id,)).fetchone()[0]
                return Path(store.asset_status(asset_id)['path'])/'runs'/run_id
            def run(label,recovery=None,after_error=False,selected_tool=None):
                field_manifest = artifact.reference['manifest']
                counts, reused = batch_counts, ()
                if recovery is not None:
                    unpartitioned = case.plan(field_manifest_record=field_manifest)
                    inspected = inspect_tracing_recovery(unpartitioned, recovery, restore_partition=True)
                    counts, reused = inspected['batch_counts'], inspected['reused_unit_keys']
                    self.assertEqual(counts, batch_counts)
                graph = case.plan(batch_counts=counts, reused_unit_keys=reused, field_manifest_record=field_manifest)
                run_id=_TRACING_FIXTURE_RUN_PREFIX+'-'+label
                action=partial(execute_tracing,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=case.packet,propagation=case.policy,
                    observations=copy.deepcopy(case.observations),numerics=case.numerics,limits={},batch_counts=counts,recovery_reference=recovery,
                    downstream_reuse_validator=require_downstream_reuse)
                if after_error:action=partial(fail_after_reuse,execute_action=action)
                from dataclasses import replace
                active_context=replace(context,tools={}) if label=='all-reused' or after_error else context
                if selected_tool is not None:active_context=replace(active_context,tools={'simion':selected_tool})
                return owner.run_managed_stage(active_context,artifact_store=store,
                    descriptor=dict(project='instrument_assembly',mode='inert_tracing',software=[]),
                    run_id=run_id,payload={},committed_new_bytes=67108864,commitment_inputs=[file_record(budget,'required_evidence')],
                    retention=dict(policy_version=1,**{'class':'solver_review'},reason='explicit inert Python not native'),
                    expected_operation_ids=graph['expected_operation_ids'],operation_dependencies=graph['operation_dependencies'],
                    action=action,action_record=file_record(Path(__file__) if after_error else Path(execute_tracing.__code__.co_filename),'required_evidence'),
                    completion_api=lambda:SimpleNamespace(recoverable_batch_logs=lambda _root:set()))
            private=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            policy=dict(_capacity_policy(),target_gib=1,minimum_free_gib=0)
            real_resource=resource_path
            # Inert Python is not SIMION: this explicit fixture label is not vendor evidence.
            with patch('msplatform.applications.simion_tracing_execution.windows_binary_version',
                    return_value='inert_fixture_not_simion') as version_lookup,patch.dict(os.environ,private),patch(
                    'msplatform.execution.capacity_policy.load_capacity_policy',return_value=policy),patch(
                    'msplatform.applications.simion_model_execution._protected_source'),patch.object(RunSession,'run_process',new=single),patch.object(
                    RunSession,'run_process_group',new=group),patch('msplatform.applications.simion_tracing_plan.plan_tracing_execution',wraps=plan_tracing_execution),patch(
                    'msplatform.execution.simion_dispatch.plan_simion_dispatch',side_effect=dispatch),patch(
                    'msplatform.execution.processes.resource_path',side_effect=lambda name:copied/name if name=='batch_process_owner.ps1' else real_resource(name)):
                with self.assertRaisesRegex(Exception, 'batch wave failed') as wave_failure:
                    run('failed')
                predecessor=failed_run('failed')
                reference=file_record(predecessor/'run_manifest.json','required_evidence')
                index=json.loads((predecessor/'logs/tracing_units.json').read_text())
                self.assertEqual((index['schema_version'],index['role']),(2,'simion_tracing_units'))
                self.assertFalse((predecessor/'logs/tracking_units.json').exists())
                complete_flags = [row['complete'] for row in index['units']]
                if complete_flags != [True, False, True, False]:
                    diagnostics = {'wave_notes': getattr(wave_failure.exception, '__notes__', [])}
                    for row in index['units']:
                        process = Path(row['process_record']['path'])
                        stdout = Path(row['stdout_record']['path'])
                        stderr = stdout.with_name(stdout.name.replace('.stdout.log', '.stderr.log'))
                        diagnostics[row['key']] = {
                            'process': process.read_text(encoding='utf-8-sig') if process.is_file() else None,
                            'completion_banner': any(line.startswith('status,Fly completed.') for line in
                                stdout.read_text(encoding='utf-8-sig').splitlines()) if stdout.is_file() else False,
                            'stderr': stderr.read_text(encoding='utf-8-sig', errors='replace')[-4096:]
                                if stderr.is_file() else None,
                        }
                    self.fail(f'Expected complete unit flags [True, False, True, False], got {complete_flags}; '
                              f'actual owner evidence: {diagnostics!r}')
                selected_record=file_record(Path(sys.executable),'solver_native_binary')
                self.assertEqual(index['native_executable_identity'],{key:selected_record[key] for key in ('bytes','sha256')})
                self.assertEqual([name for rid,name in calls if rid.endswith('failed') and name.startswith('tracing_fly')],
                    ['tracing_fly__unit_0003','tracing_fly__unit_0002','tracing_fly__unit_0001'])
                graph=case.plan(batch_counts=batch_counts,field_manifest_record=artifact.reference['manifest'])
                for key in ('numerics','source_realization','field_manifest_identity'):
                    changed=copy.deepcopy(graph)
                    if key=='numerics':changed[key]['maximum_step_us']*=2
                    elif key=='source_realization':changed[key]['realization']['spec']['sampling']['seed']+=1
                    else:changed[key]['sha256']='F'*64
                    with self.subTest(changed=key),self.assertRaisesRegex(ValueError,'applicability'):
                        inspect_tracing_recovery(changed,reference)
                intact=Path(index['units'][0]['stdout_record']['path'])
                original=intact.read_bytes();intact.write_bytes(original+b'TAMPER')
                try:
                    with self.assertRaises((ValueError,AssertionError)):inspect_tracing_recovery(graph,reference)
                finally:intact.write_bytes(original)
                frozen_path=Path(index['immutable_inputs'][0]['path'])
                original=frozen_path.read_bytes();frozen_path.write_bytes(original+b'TAMPER')
                try:
                    with self.assertRaises((ValueError,AssertionError)):inspect_tracing_recovery(graph,reference)
                finally:frozen_path.write_bytes(original)
                index_path=predecessor/'logs/tracing_units.json'
                original=index_path.read_bytes();index_path.write_bytes(original+b' ')
                try:
                    with self.assertRaisesRegex(ValueError,'index hash differs'):inspect_tracing_recovery(graph,reference)
                finally:index_path.write_bytes(original)
                # A declared partial log is not inspected to guess completion.
                partial_path=Path(index['units'][1]['stdout_record']['path'])
                original_read=Path.read_bytes
                def no_partial(path):
                    if path==partial_path:raise AssertionError('partial output must not be hashed')
                    return original_read(path)
                with patch.object(Path,'read_bytes',new=no_partial):
                    self.assertEqual(inspect_tracing_recovery(graph,reference)['reused_unit_keys'],['unit_0001','unit_0003'])
                # Actual recovery consumer must not mix completed Fly units from
                # one binary with replay under a different selected executable.
                changed_tool=root/'different-selected-tool.exe'
                changed_tool.write_bytes(b'INERT_IDENTITY_FIXTURE_NEVER_EXECUTED')
                before_calls=len(calls)
                with self.assertRaisesRegex(ValueError,'executable identity'):
                    run('changed-tool',reference,selected_tool=changed_tool)
                self.assertEqual(calls[before_calls:],[])
                relocated_tool=root/'same-selected-tool.exe'
                shutil.copyfile(sys.executable,relocated_tool)
                resumed=run('resumed',reference,selected_tool=relocated_tool)
                child=Path(resumed['run_directory'])
                resumed_operations = [name for rid, name in calls if rid.endswith('resumed')]
                self.assertEqual(resumed_operations, [
                    'build_tracing_iob__unit_0002', 'verify_tracing_iob__unit_0002',
                    'build_tracing_iob__unit_0004', 'verify_tracing_iob__unit_0004',
                    'tracing_fly__unit_0002', 'tracing_fly__unit_0004',
                ])
                from msplatform.results.simion_trajectory import load_simion_trajectory
                from msplatform.results.trajectory_product import read_trajectory_product
                trajectory = read_trajectory_product(dict(
                    manifest=file_record(child/'run_manifest.json','required_evidence'), product_id='trajectory'))
                facts = load_simion_trajectory(trajectory)
                collection, provenance = facts['collection'], facts['provenance']
                self.assertEqual(collection['native_calls'],6)
                self.assertEqual(len(collection['native_terminals']),100)
                self.assertNotIn('original_mother', collection)
                self.assertEqual(provenance['mother_particle_ids'],particle_ids)
                version_calls_before_reuse=version_lookup.call_count
                all_reused=run('all-reused',file_record(child/'run_manifest.json','required_evidence'))
                self.assertEqual(version_lookup.call_count,version_calls_before_reuse)
                recovered_manifest=json.loads((Path(all_reused['run_directory'])/'run_manifest.json').read_text())
                recovered_meta=recovered_manifest['products']['trajectory']['metadata']
                self.assertEqual(recovered_meta['backend_version'],'inert_fixture_not_simion')
                self.assertEqual(recovered_meta['backend_version_evidence'],'producer_verified')
                self.assertEqual(len([x for rid,x in calls if rid.endswith('all-reused')]),0)
                self.assertEqual(json.loads((Path(all_reused['run_directory'])/'results/collection.json').read_text())['native_calls'],0)
                self.assertEqual([row['particle_weight'] for row in provenance['mother_records']],
                    [1.+i/100 for i in range(100)])
                self.assertEqual([row['particle_birth_time_us'] for row in provenance['mother_records']],
                    [row['particle_birth_time_us'] for row in case.packet['rows']])
                # Fail after a zero-native reused calculation: its immutable
                # replay plan must remain bound by this FAILED direct parent.
                with self.assertRaisesRegex(RuntimeError,'INERT_FAIL_AFTER_REUSE'):
                    run('failed-after-reuse',file_record(child/'run_manifest.json','required_evidence'),after_error=True)
                failed_child=failed_run('failed-after-reuse')
                failed_manifest=file_record(failed_child/'run_manifest.json','required_evidence')
                self.assertEqual(inspect_tracing_recovery(graph,failed_manifest)['reused_unit_keys'],
                    ['unit_0001','unit_0002','unit_0003','unit_0004'])
                self.assertEqual([name for rid,name in calls if rid.endswith('failed-after-reuse')],[])
                fresh=run('fresh')
                self.assertEqual(len([x for rid,x in calls if rid.endswith('fresh')]),12)
                fresh_collection=json.loads((Path(fresh['run_directory'])/'results/collection.json').read_text())
                self.assertEqual(fresh_collection['native_calls'],12)
                completion=json.loads((child/'results/execution_completion.json').read_text())
                print('TRACING_F1_INERT_PROOF='+json.dumps(dict(native_qualification=False,
                    mother_count=100,execution_ids=particle_ids,frozen_batch_counts=batch_counts,
                    failed_parent_complete=[row['complete'] for row in index['units']],
                    failed_parent_attempt_order=[name for rid,name in calls if rid.endswith('failed') and name.startswith('tracing_fly')],
                    fresh_calls=12,resumed_calls=6,all_reuse_calls=0,refine_calls=0,
                    resumed_actual_operations=completion['writer_completion']['operations'],
                    resumed_release_count=len(completion['writer_completion']['resource_releases']),
                    clock=provenance['clock_authority_sha256']),sort_keys=True))
            for name,raw in originals.items():self.assertEqual(resource_path(name).read_bytes(),raw)


if __name__=='__main__':unittest.main()
