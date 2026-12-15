"""Independent RF field contracts; inert PA bytes never stand for native evidence."""
import copy
import json
import os
import shutil
import sys
import subprocess
from contextlib import contextmanager
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.contracts.test_simion_rf_prepared_model import rf_inputs, clock_reference, assets_at
from tests.contracts.test_simion_model_execution import _InertModelSession, _inert_small_materialization
from msplatform.adapters.simion import prepared_model as model_api
from msplatform.applications import field_admission as field_closure
from msplatform.adapters.simion import rf_fields as rf_plan
from msplatform.applications import field_admission as rf_reader
from msplatform.adapters.simion import assembly_fields as field_execution
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.execution.terminal_publication import publish_terminal_state as _publish_terminal_state
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from msplatform.adapters.simion.lua_serialization import lua_value
from msplatform.adapters.simion.resources import native_resource_path
from tests.contracts.test_simion_prepared_model import LUA
from msplatform.applications import assembly_fields as field_actions


def publish_terminal_state(run_root, summary, manifest):
    run_root = Path(run_root)
    config = run_root/'run_config.json'
    if not config.exists():
        config.write_text(json.dumps({'schema_version': 1, 'run_id': manifest['run_id'],
            'project': manifest['project'], 'mode': manifest['mode'], 'inputs': {}}), encoding='utf-8')
    manifest = dict(manifest, run_config=file_record(config, 'required_evidence'))
    return _publish_terminal_state(run_root, summary, manifest)


@contextmanager
def store_scope(root):
    from msplatform.execution.owner import standalone_native_store
    from msplatform.storage import ArtifactStore
    store = ArtifactStore(Path(root)/'store')
    with standalone_native_store(store, task_key='inert-field-fixture', budget=64*1024**2) as scope:
        try:
            yield store
        finally:
            work = store.root/store.run_status(scope['parent_run_id'])['work_path']
            (work/'inert-field-execution.json').write_text('{"inert":true}', encoding='utf-8')


def model_source(root):
    root = root.parent/'artifacts'/root.name
    compiled, components, drive = rf_inputs()
    clock = clock_reference()
    validated = validate_clock_authority(Path(clock['contract']['path']), Path(clock['data_root']))
    drive['clock'].update(clock_epoch_id=validated['clock_epoch_id'], authority_sha256=validated['authority_sha256'])
    model = compile_admitted_prepared_model(compiled, components, drive=drive, physics=model_api.RF_PHYSICS)
    assets = assets_at(root, compiled)
    clock_dir = root/'clock'
    clock_dir.mkdir()
    records = {}
    for name in ('contract', 'authority'):
        target = clock_dir/Path(clock[name]['path']).name
        target.write_bytes(Path(clock[name]['path']).read_bytes())
        records['clock_authority' if name == 'contract' else 'instrument_epoch'] = file_record(target, 'required_evidence')
    compiled_path = root/'model.json'
    compiled_path.write_text(json.dumps(model.document))
    records['compiled_model'] = file_record(compiled_path,'required_evidence')
    bindings = {}
    for name, row in assets.items():
        bindings[name] = {}
        for label, record in [('raw_geometry',row['raw_record']), ('fractional_surface',row['surface_records'][0]), ('surface_witnesses',row['witness_record'])]:
            key=name+'_'+label; records[key]=record; bindings[name][label]=key
    manifest=dict(schema_version=2,role='simulation_run_manifest',run_id='inert-RF-model',project='software_fixture',
        mode='explicit_inert_RF_model',status='success',inputs={},outputs=list(records.values()),
        products=dict(model=dict(schema_version=1,kind='prepared_model',status='complete',data=records,
            metadata=dict(backend='simion',drive_configured=True,geometry_materialized=True,
                field_status='not_solved',source_status='not_requested',native_assets=bindings))))
    publish_terminal_state(root,{'status':'success'},manifest)
    return field_closure.load_field_model(dict(manifest=file_record(root/'run_manifest.json'),product_id='model'))


class InertFieldSession(_InertModelSession):
    """Only in-memory owner protocol, explicitly not SIMION or valid PA output."""
    def __init__(self,root,source,graph):
        super().__init__(root,source)
        self.expected_operation_ids=tuple(graph['expected_operation_ids'])
        self.operation_dependencies=graph['operation_dependencies']
        tool=root/'inert_tool/simion.exe'
        tool.parent.mkdir(parents=True);tool.write_bytes(b'INERT_NOT_EXECUTABLE')
        self.context.tools['simion']=tool
        self.domains=graph['numerical_domains']
        self.requests=[]
        self.incomplete=False
        self.omit_marker=False
    def run_process(self,operation_id,**options):
        self.requests.append((operation_id,options))
        self.operations.append(dict(operation_id=operation_id,observation=dict(exit_confirmed=True,returncode=0,
            process_id=1,process_started_at_utc_ticks=1)))
        if operation_id.startswith('refine_'):
            name=operation_id.removeprefix('refine_')
            raw=self.run_dir/'simion/fields'/name/(name+'.pa#')
            # Deliberate tiny fixture representation. Native verification remains separate.
            for eid in ([0] if self.incomplete else [0,*self.labels[operation_id.removeprefix('refine_')]]):
                raw.with_suffix('.pa'+str(eid)).write_bytes(b'INERT_SOFTWARE_NOT_NATIVE_RESPONSE')
        if operation_id=='audit_fields':
            (self.run_dir/'results/rf_field_audit.json').write_text(json.dumps(dict(role='simion_rf_fractional_field_audit',
                status='success',checked_domains=self.domains)))
        ordinal=self.expected_operation_ids.index(operation_id)+1
        marker='INDEPENDENT_RF_REFINE=PASS' if operation_id.startswith('refine_') else ('' if self.omit_marker else 'INDEPENDENT_RF_FIELDS_READBACK=PASS')
        (self.log_dir/f'operation_{ordinal:04d}.stdout.log').write_text(marker)


def session_for(root,source,numerics,reuse=None):
    root = root.parent/'artifacts'/root.name
    graph=rf_plan.plan_rf_fields(source.model,numerics=numerics,reuse_fields_reference=reuse)
    session=InertFieldSession(root,source.artifact.data_path('compiled_model').parent,graph)
    session.context.workspace=root.parents[1]
    geometry=model_api.model_geometry(source.model).frontend_geometry
    session.labels={name:sorted(set(values.values())) for name,values in geometry['electrode_bindings'].items()}
    return session


def execute(session,source,numerics,reuse=None):
    return field_actions.execute_fields(session,model_reference=source.artifact.reference,numerics=numerics,
        limits=dict(reserved_run_payload_bytes=1),materialize_geometry=_inert_small_materialization,
        materializer_record=file_record(Path(_inert_small_materialization.__code__.co_filename),'required_evidence'),
        allow_asynchronous_io=False,reuse_fields_reference=reuse)


class RfFieldTests(unittest.TestCase):
    def test_plan_vendor_default_and_explicit_per_real_domain_are_source_free(self):
        compiled,components,drive=rf_inputs()
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        for values in [dict(refine_policy='vendor_default'),dict(refine_policy='explicit_convergence',convergence_v=dict(first=.001,second=.002))]:
            before=copy.deepcopy(values)
            plan=field_execution.plan_fields_execution(model,numerics=values)
            self.assertEqual(values,before)
            self.assertEqual(plan['field_representation'], 'producer_owned_rf_fractional_family')
            self.assertFalse(plan['mirror_empty_surface'])
            self.assertEqual(plan['response_ids'], {'first': list(range(1, 9)), 'second': list(range(1, 9))})
            self.assertEqual(plan['expected_operation_ids'],['materialize_geometry','refine_first','refine_second','audit_fields'])
            self.assertEqual(plan['operation_dependencies']['audit_fields'],['refine_first','refine_second'])
            reused=field_execution.plan_fields_execution(model,numerics=values,reuse_fields_reference={})
            self.assertEqual(reused['expected_operation_ids'],['audit_fields'])
            self.assertEqual(reused['operation_dependencies'],{'audit_fields':[]})
    def test_bad_numerics_do_not_silently_select_a_default(self):
        compiled,components,drive=rf_inputs()
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        for values in [{},{'refine_policy':'auto'},{'refine_policy':'vendor_default','convergence_v':{}},
                {'refine_policy':'explicit_convergence','convergence_v':{'first':1}},
                *[{'refine_policy':'explicit_convergence','convergence_v':dict(first=value,second=1)} for value in [True,0,-1,float('nan'),float('inf')]]]:
            with self.subTest(values=values),self.assertRaises(ValueError):rf_plan.plan_rf_fields(model,numerics=values)
    def test_published_model_requires_original_fractional_witness_binding(self):
        with tempfile.TemporaryDirectory() as directory:
            source=model_source(Path(directory)/'source')
            self.assertEqual(set(source.native_assets),{'first','second'})
            for row in source.native_assets.values():self.assertIn('witness_record',row)
            damaged=copy.deepcopy(source.artifact.metadata)
            del damaged['native_assets']['first']['surface_witnesses']
            object.__setattr__(source.artifact,'_metadata',damaged)
            with patch.object(field_closure,'open_artifact',return_value=source.artifact),self.assertRaisesRegex(ValueError,'incomplete'):
                field_closure.load_field_model(source.artifact.reference)
    def test_fresh_action_refines_only_owned_raw_and_guards_all_cold_members(self):
        for policy in ['vendor_default','explicit_convergence']:
            with self.subTest(policy=policy),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);source=model_source(root/'source')
                values=dict(refine_policy=policy)
                if policy=='explicit_convergence':values['convergence_v']=dict(first=.001,second=.002)
                session=session_for(root/'run',source,values)
                with store_scope(root),patch('subprocess.Popen',side_effect=AssertionError('inert test cannot launch native')):
                    result=execute(session,source,values)
                product=result['manifest_extra_fields']['products']['fields']
                self.assertEqual(product['metadata']['refine_calls'],2)
                self.assertEqual(product['metadata']['sampled_particles'],0)
                self.assertEqual(product['metadata']['fly_calls'],0)
                self.assertEqual(product['metadata']['field_representation'],rf_plan.REPRESENTATION)
                self.assertNotIn('family_producer_reference',product['metadata'])
                for op,options in session.requests:
                    if op.startswith('refine_'):
                        self.assertTrue(Path(options['arguments'][-1]).is_relative_to(session.run_dir))
                        overrides=['convergence_v'] if 'convergence_v' in Path(options['arguments'][-1]).read_text() else []
                        self.assertEqual(bool(overrides),policy=='explicit_convergence')
                        self.assertNotIn('immutable_input_records',options)
                    elif op=='audit_fields':
                        protected={row['path'] for row in options['immutable_input_records']}
                        expected={record['path'] for name,record in product['data'].items() if '_family_' in name or name.endswith('_surface_witnesses')}
                        wires = {session.native_work_directory()/f'{name}_surface.csv' for name in session.domains}
                        self.assertEqual(protected, expected | {str(path) for path in wires})
                        for path in wires:
                            self.assertEqual(path.read_bytes(), b'0,0,0,0.25,nil,nil\n')
                        self.assertTrue(all(Path(path).is_relative_to(session.run_dir) for path in expected))
                        self.assertFalse(list(session.run_dir.rglob('*_surface.csv')))
                self.assertTrue(all('fly' not in op.lower() for op,_ in session.requests))
    def test_incomplete_refine_family_and_missing_cold_marker_fail_closed(self):
        for incomplete in [True,False]:
            with self.subTest(incomplete=incomplete),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);source=model_source(root/'source');values=dict(refine_policy='vendor_default')
                session=session_for(root/'run',source,values);session.incomplete=incomplete;session.omit_marker=not incomplete
                with store_scope(root),self.assertRaises((ValueError,FileNotFoundError)):
                    execute(session,source,values)
                self.assertEqual(any(op=='audit_fields' for op,_ in session.requests),not incomplete)
    def test_source_without_store_scope_rejects_before_materialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=model_source(root/'source');values=dict(refine_policy='vendor_default')
            session=session_for(root/'run',source,values)
            with self.assertRaisesRegex(ValueError,'managed native Store scope'):
                execute(session,source,values)
            self.assertEqual(session.requests,[])

    def test_explicit_reuse_and_second_reuse_keep_original_family_without_copy_or_refine(self):
        def publish(session,result):
            product=result['manifest_extra_fields']['products']['fields']
            manifest=dict(schema_version=2,role='simulation_run_manifest',run_id=session.run_dir.name,
                project='software_fixture',mode='explicit_inert_RF_fields',status='success',inputs=dict(session.inputs),
                outputs=[row for row in product['data'].values() if Path(row['path']).is_relative_to(session.artifact_run_dir)],products=dict(fields=product))
            publish_terminal_state(session.run_dir,{'status':'success'},manifest)
            return dict(manifest=file_record(session.run_dir/'run_manifest.json'),product_id='fields')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=model_source(root/'source');values=dict(refine_policy='vendor_default')
            first=session_for(root/'producer',source,values)
            with store_scope(root),patch('subprocess.Popen',side_effect=AssertionError('no native in inert fixture')):
                first_ref=publish(first,execute(first,source,values))
                original=open_artifact(first_ref,expected_kind='field_bundle')
                original_data=copy.deepcopy(original.data_records)
                selected=first_ref
                for index in [1,2]:
                    current=session_for(root/('reuse'+str(index)),source,values,reuse=selected)
                    result=execute(current,source,values,reuse=selected)
                    metadata=result['manifest_extra_fields']['products']['fields']['metadata']
                    self.assertEqual(metadata['family_producer_reference'],first_ref)
                    self.assertEqual(metadata['refine_calls'],0)
                    self.assertEqual([row[0] for row in current.requests],['audit_fields'])
                    self.assertFalse((current.run_dir/'simion/fields').exists())
                    actual={r['path'] for r in current.requests[0][1]['immutable_input_records']}
                    expected={record['path'] for name,record in original_data.items() if '_family_' in name or name.endswith('_surface_witnesses')}
                    wires = {current.native_work_directory()/f'{name}_surface.csv' for name in current.domains}
                    self.assertEqual(actual,expected | {str(path) for path in wires})
                    for path in wires:
                        self.assertEqual(path.read_bytes(), b'0,0,0,0.25,nil,nil\n')
                    selected=publish(current,result)
                    self.assertTrue(all(not Path(record['path']).is_relative_to(current.native_work_directory())
                                        for record in open_artifact(selected, expected_kind='field_bundle').data_records.values()))
                self.assertEqual(open_artifact(first_ref,expected_kind='field_bundle').data_records,original_data)

    def test_spatial_identity_excludes_drive_clock_and_source_but_binds_numerics_and_raw(self):
        with tempfile.TemporaryDirectory() as directory:
            source=model_source(Path(directory)/'source')
            args=dict(numerics=dict(refine_policy='vendor_default'),tool_identity=dict(sha256='A'*64),auditor_identity='B'*64)
            identity=rf_plan.rf_spatial_identity(source.model,source.native_assets,**args)
            compiled,components,drive=rf_inputs()
            for row in drive['groups']['first'].values():
                if row['kind']=='rf':row['phase_rad']+=.3
            changed=SimpleNamespace(model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS),native_assets=source.native_assets)
            self.assertEqual(rf_plan.rf_spatial_identity(changed.model,changed.native_assets,**args),identity)
            varied=copy.deepcopy(args);varied['numerics']=dict(refine_policy='explicit_convergence',convergence_v=dict(first=.001,second=.001))
            self.assertNotEqual(rf_plan.rf_spatial_identity(source.model,source.native_assets,**varied),identity)
            assets=copy.deepcopy(source.native_assets);assets['first']['raw_record']['sha256']='C'*64
            self.assertNotEqual(rf_plan.rf_spatial_identity(source.model,assets,**args),identity)

    def test_capability_uses_same_field_plan_and_refuses_bad_policy(self):
        from msplatform.capabilities import capabilities
        compiled,components,drive=rf_inputs()
        model=compile_admitted_prepared_model(compiled,components,drive=drive,physics=model_api.RF_PHYSICS)
        arguments=dict(model=model,numerics=dict(refine_policy='vendor_default'))
        result=capabilities(dict(schema_version=1,operation='solve_fields',arguments=arguments))
        self.assertEqual(result['contract_status'],'accepted')
        self.assertEqual(result['validator'],'msplatform.applications.capability_planning.plan_simion_fields')
        self.assertEqual(result['native_qualification'],'not_granted')
        arguments['numerics']={}
        self.assertEqual(capabilities(dict(schema_version=1,operation='solve_fields',arguments=arguments))['contract_status'],'rejected')

    def test_reuse_rejects_missing_family_chains_and_unconfirmed_refine_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=model_source(root/'source');values=dict(refine_policy='vendor_default')
            first=session_for(root/'producer',source,values)
            with store_scope(root):
                product=execute(first,source,values)['manifest_extra_fields']['products']['fields']
            manifest=dict(schema_version=2,role='simulation_run_manifest',run_id='inert-producer',project='software_fixture',
                mode='explicit_inert_RF_fields',status='success',inputs={},outputs=list(product['data'].values()),products=dict(fields=product))
            publish_terminal_state(first.run_dir,{'status':'success'},manifest)
            reference=dict(manifest=file_record(first.run_dir/'run_manifest.json'),product_id='fields')
            original=open_artifact(reference,expected_kind='field_bundle')
            geometry=model_api.model_geometry(source.model).frontend_geometry
            identity=product['metadata']['spatial_identity']
            for mutation,reason in [('missing','exact same-producer'),('chain','original producer'),
                                    ('representation','actual fractional spatial operator'),
                                    ('receipt','successful actual Refine')]:
                damaged=copy.copy(original)
                metadata=copy.deepcopy(original.metadata)
                if mutation=='missing':metadata['native_assets']['first']['family'].pop()
                elif mutation=='chain':metadata['family_producer_reference']=reference
                elif mutation=='representation':metadata['field_representation']='another_backend_format'
                else:
                    receipt=first.input_dir/'bad_receipts.json'
                    receipt.write_text(json.dumps([dict(operation_id='refine_'+name,observation=dict(exit_confirmed=True,returncode=0,process_id=0,process_started_at_utc_ticks=1)) for name in geometry['numerical_domains']]))
                    object.__setattr__(damaged,'_paths',dict(original._paths,field_native_receipts=receipt))
                    object.__setattr__(damaged,'_records',dict(original._records,field_native_receipts=file_record(receipt,'required_evidence')))
                object.__setattr__(damaged,'_metadata',metadata)
                with self.subTest(mutation=mutation),patch.object(rf_reader,'open_artifact',return_value=damaged),self.assertRaisesRegex(ValueError,reason):
                    rf_reader.require_rf_reuse(reference,identity=identity,geometry=geometry)

    @unittest.skipUnless(LUA.is_file(),'plain Lua interpreter unavailable')
    def test_official_refine_command_keeps_default_and_explicit_convergence_distinct(self):
        for convergence in [None,.001]:
            with self.subTest(convergence=convergence),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                spec=dict(input=str(root/'owned.pa#'))
                if convergence is not None:spec['convergence_v']=convergence
                path=root/'spec.lua';path.write_text('return '+lua_value(spec))
                resource=native_resource_path('refine_rf_field_family.lua')
                script='simion={command=function(s) print(s) end,pas={close=function() end}};arg={'+lua_value(str(path))+'};dofile('+lua_value(str(resource))+')'
                result=subprocess.run([str(LUA),'-e',script],cwd=root,text=True,capture_output=True,timeout=30,check=True)
                self.assertIn('refine --resume=0',result.stdout)
                self.assertEqual('--convergence=' in result.stdout,convergence is not None)
                self.assertIn('INDEPENDENT_RF_REFINE=PASS',result.stdout)

    @unittest.skipUnless(LUA.is_file(),'plain Lua interpreter unavailable')
    def test_native_auditor_exact_surface_and_scope_checks_with_read_only_inert_pas(self):
        for mismatch in [False,True]:
            with self.subTest(mismatch=mismatch),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);paths=[]
                for suffix in ['.pa#','.pa0','.pa1','.pa-surf']:
                    path=root/('inert'+suffix);path.write_bytes(b'INERT_NOT_NATIVE');paths.append(str(path))
                witness=root/'surface.csv';witness.write_bytes(b'0,0,0,0.25,nil,nil\n')
                output=root/'audit.json'
                spec=dict(output=str(output),assets=[dict(domain_id='real_domain',carrier_path=paths[1],family_paths=paths,
                    response_ids=[1],grid=dict(nx=3,ny=3,nz=3,dx_mm=.2,dy_mm=.3,dz_mm=.4),
                    physical_samples=[dict(gu=[0,0,0],metal=True),dict(gu=[1,0,0],metal=False)],surface_witnesses=str(witness))])
                path=root/'spec.lua';path.write_text('return '+lua_value(spec))
                script='local pa={potential_type="electric",symmetry="3dplanar",nx=3,ny=3,nz=3,dx_mm=.2,dy_mm=.3,dz_mm=.4,electrode_numbers={1}}; '
                script+='function pa:surface_info() return '+('.5' if mismatch else '.25')+' end; '
                script+='function pa:point(x) return 10,x==0 end;function pa:potentials_minmax() return 0,10000 end;function pa:close() end;function pa:save() error("audit wrote PA") end; '
                script+='simion={pas={close=function() end,open=function() return pa end}};arg={'+lua_value(str(path))+'};dofile('+lua_value(str(native_resource_path('audit_rf_field_family.lua')))+')'
                result=subprocess.run([str(LUA),'-e',script],cwd=root,text=True,capture_output=True,timeout=30)
                if mismatch:
                    self.assertNotEqual(result.returncode,0)
                    self.assertIn('RF fractional surface readback differs',result.stderr)
                    self.assertFalse(output.exists())
                else:
                    self.assertEqual(result.returncode,0,result.stderr)
                    report=json.loads(output.read_text())
                    self.assertEqual(report['checked_domains'],['real_domain'])
                    self.assertEqual(report['checked_assets'][0]['fractional_witness_count'],1)
                    self.assertEqual(report['checked_assets'][0]['nonnil_surface_offsets'],1)
                    self.assertEqual(report['checked_assets'][0]['responses'],[dict(native_electrode_id=1,minimum_v=0,maximum_v=10000)])
                    self.assertEqual(report['checked_assets'][0]['physical_witnesses'][1]['metal'],False)
                    self.assertIn('INDEPENDENT_RF_FIELDS_READBACK=PASS',result.stdout)

    def test_public_dispatch_protects_both_selected_bundle_and_original_producer(self):
        from msplatform.applications.simion_operations import solve_fields
        from msplatform.execution import owner, stage_policy
        from msplatform.results import artifacts
        from msplatform.storage import ArtifactStore
        from contextlib import nullcontext
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=model_source(root/'source');values=dict(refine_policy='vendor_default')
            session=session_for(root/'inert',source,values)
            producer_file=root/'original_manifest.json';producer_file.write_text('INERT_ORIGINAL_MANIFEST')
            selected_file=root/'selected_manifest.json';selected_file.write_text('INERT_SELECTED_MANIFEST')
            producer_reference=dict(manifest=file_record(producer_file),product_id='fields')
            selected_reference=dict(manifest=file_record(selected_file),product_id='fields')
            reused=SimpleNamespace(reference=selected_reference,metadata=dict(field_representation=rf_plan.REPRESENTATION,
                family_producer_reference=producer_reference))
            sentinel=object()
            def managed_stage(*args,**kwargs):
                from msplatform.execution.native_artifact_controls import current_native_artifact_scope
                work = Path(current_native_artifact_scope()['work_directory'])
                (work/'result.json').write_text('{}', encoding='utf-8')
                return dict(manifest=producer_reference['manifest'])
            with patch('msplatform.execution.native_source_guard.guard_native_source',side_effect=lambda *args,**kwargs:nullcontext()),patch.object(owner,'run_managed_stage',side_effect=managed_stage) as managed,patch.object(stage_policy,'read_stage_policy',return_value=(dict(runtime={},limits=dict(transient_run_directory_bytes=1000000),artifact_retention={}),{})),patch.object(artifacts,'open_artifact',side_effect=[reused,sentinel]):
                actual=solve_fields(source.artifact.reference,numerics=values,context=session.context,reuse_fields=selected_reference,artifact_store=ArtifactStore(root/'store'))
            self.assertIs(actual,sentinel)
            call=managed.call_args.kwargs
            self.assertEqual(call['source_references'],[dict(manifest_record=source.artifact.reference['manifest']),
                dict(manifest_record=selected_reference['manifest']),dict(manifest_record=producer_reference['manifest'])])
            self.assertEqual(call['expected_operation_ids'],('audit_fields',))
            self.assertIs(call['action'].func,field_actions.execute_fields)
            self.assertEqual(call['action'].keywords['reuse_fields_reference'],selected_reference)

    @unittest.skipUnless(os.name=='nt' and shutil.which('pwsh'),'Windows process owner required')
    def test_real_owner_and_normal_reader_bind_original_inputs_through_second_reuse(self):
        from msplatform.execution import owner,run_session,capacity_policy
        from msplatform.storage import ArtifactStore
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.applications.simion_operations import solve_fields
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            seeded=model_source(root/'seeded_inert_model')
            policy=root/'fixture_capacity.json'
            policy.write_text(json.dumps(dict(capacity_policy.load_capacity_policy(),target_gib=1,minimum_free_gib=0)))
            budget=root/'fixture_budget.json';budget.write_text('{"bytes":16777216}')
            retention=dict(policy_version=1,**{'class':'solver_review'},reason='Inert RF owner/reader external-input fixture; no native science')
            stage=root/'stages.json'
            stage.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages=dict(solve_fields=dict(
                limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=16777216,process_tree_working_set_bytes=536870912,
                    minimum_system_available_memory_bytes=1073741824,compact_final_retained_bytes=16777216,
                    automatic_retry_count=0,reserved_run_payload_bytes=1048576),artifact_retention=retention)))))
            context=ExecutionContext(workspace=root/'study',python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')),tools=dict(simion=Path(sys.executable)),
                host_state_path=Path(os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH', str(root/'host.sqlite3'))),
                policy_path=resource_path('host_resource_policy.json'),capacity_policy_path=policy,stage_policy_path=stage)
            def source_action(session):
                records={}
                for name,record in seeded.artifact.data_records.items():
                    folder='clock' if name in {'clock_authority','instrument_epoch'} else 'inert_model'
                    target=session.declare_file(session.input_dir/folder/Path(record['path']).name,record['retention_role'])
                    target.parent.mkdir(parents=True,exist_ok=True)
                    target.write_bytes(Path(record['path']).read_bytes())
                    records[name]=file_record(session.canonical_path(target),record['retention_role'])
                    session.add_input(name,records[name])
                paths=[Path(row['path']) for row in records.values()]
                return dict(status='success',summary=dict(fixture='INERT_ONLY'),output_paths=paths,
                    required_output_paths=paths,retention_preserve_paths=[],manifest_extra_fields=dict(products=dict(model=dict(
                        schema_version=1,kind='prepared_model',status='complete',metadata=seeded.artifact.metadata,data=records))))
            result=owner.run_managed_stage(context,descriptor=dict(project='instrument_assembly',mode='inert_model_source',software=[]),
                run_id='20261109_000001__test__python__inert-rf-model',payload={},committed_new_bytes=16777216,
                commitment_inputs=[file_record(budget,'required_evidence')],retention=retention,expected_operation_ids=(),operation_dependencies={},
                action=source_action,action_record=file_record(Path(__file__),'required_evidence'),artifact_store=store)
            model_reference=dict(manifest=result['manifest'],product_id='model')
            actual_process=run_session.run_observed_process
            observed=[]
            def inert_native(context,**options):
                # Only vendor behavior is substituted. The real process/lease,
                # immutable input guards, RunSession, owner and reader still run.
                if options['role']!='SIMION':return actual_process(context,**options)
                args=options['arguments'];spec=Path(args[-1])
                name=spec.name
                run=Path(options['working_directory'])
                if name.endswith('_refine.lua'):
                    domain=name.removesuffix('_refine.lua')
                    raw=run/'simion/fields'/domain/(domain+'.pa#')
                    model=json.loads((run/'inputs/compiled_model.json').read_text())
                    labels=sorted(set(model['geometry']['frontend_geometry']['electrode_bindings'][domain].values()))
                    outputs=[str(raw.with_suffix('.pa'+str(eid))) for eid in [0,*labels]]
                    code="from pathlib import Path\nfor p in "+repr(outputs)+": Path(p).write_bytes(b'INERT_RESPONSE_NOT_NATIVE')\nprint('INDEPENDENT_RF_REFINE=PASS')"
                else:
                    model=json.loads((run/'inputs/compiled_model.json').read_text())
                    domains=model['geometry']['frontend_geometry']['composition_plan']['scope']['instance_ids']
                    report=dict(role='simion_rf_fractional_field_audit',status='success',checked_domains=domains,fixture='INERT_ONLY')
                    paths=[record['path'] for record in options['immutable_input_records']]
                    self.assertTrue(paths)
                    wires = {Path(path) for path in paths if Path(path).suffix == '.csv'}
                    self.assertEqual({path.name for path in wires}, {f'{name}_surface.csv' for name in domains})
                    self.assertTrue(all(path.parent.parent == store.root/'work' for path in wires))
                    self.assertEqual(len({path.parent for path in wires}), 1)
                    for path in wires:
                        self.assertEqual(path.read_bytes(), b'0,0,0,0.25,nil,nil\n')
                        self.assertEqual(file_record(path, 'required_evidence'),
                                         next(record for record in options['immutable_input_records']
                                              if record['path'] == str(path)))
                    observed.append((set(paths), wires))
                    code="from pathlib import Path;import json\nfor p in "+repr(paths)+":\n try:\n  stream=open(p,'ab');stream.close()\n except PermissionError: pass\n else: raise AssertionError('original source lacks immutable OS guard')\nPath("+repr(str(run/'results/rf_field_audit.json'))+").write_text("+repr(json.dumps(report))+")\nprint('INDEPENDENT_RF_FIELDS_READBACK=PASS')"
                replaced=dict(options,executable=Path(sys.executable),arguments=['-I','-c',code],role='GATE',stage='inert_rf_field_native_observation')
                return actual_process(context,**replaced)
            private=dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='',
                MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
            with patch.dict(os.environ,private),patch.object(run_session,'run_observed_process',side_effect=inert_native):
                first=solve_fields(model_reference,numerics=dict(refine_policy='vendor_default'),context=context,artifact_store=store)
                original_paths={row['path'] for name,row in first.data_records.items() if '_family_' in name or name.endswith('_surface_witnesses')}
                original_bytes={path:Path(path).read_bytes() for path in original_paths}
                selected=first
                for _ in range(2):
                    current=solve_fields(model_reference,numerics=dict(refine_policy='vendor_default'),context=context,reuse_fields=selected,artifact_store=store)
                    reread=open_artifact(current.reference,expected_kind='field_bundle')
                    self.assertEqual(reread.metadata['family_producer_reference'],first.reference)
                    self.assertEqual(reread.metadata['refine_calls'],0)
                    manifest=json.loads(current.manifest_location.read_text())
                    self.assertEqual({row['path'] for name,row in manifest['inputs'].items() if name.startswith('rf_reuse_')},
                        original_paths|{first.data_records['field_native_receipts']['path']})
                    self.assertTrue(all(not Path(row['path']).is_relative_to(current.manifest_location.parent)
                        for name,row in manifest['inputs'].items() if name.startswith('rf_reuse_')))
                    self.assertFalse((current.manifest_location.parent/'simion/fields').exists())
                    for key,row in reread.data_records.items():
                        if '_family_' in key:self.assertEqual(row,first.data_records[key])
                    completion=json.loads((current.manifest_location.parent/'results/execution_completion.json').read_text())
                    self.assertEqual([r['operation_id'] for r in completion['writer_completion']['operations']],['audit_fields'])
                    result_path=next((root/'store').rglob('native-result-'+current.manifest_location.parent.name+'.json'))
                    final=json.loads(result_path.read_text());capacity=final['capacity_session']
                    self.assertEqual((final['status'],final['stage'],capacity['status']),('success','complete','active'))
                    self.assertEqual(capacity['role'],'store_native_stage_capacity')
                    selected=reread
                for path,before in original_bytes.items():self.assertEqual(Path(path).read_bytes(),before)
                self.assertEqual(len(observed),3)
                private_roots = set()
                for guarded, wires in observed[1:]:
                    self.assertEqual(guarded, original_paths | {str(path) for path in wires})
                    private_roots.update(path.parent for path in wires)
                    self.assertTrue(all(not path.exists() for path in wires))
                self.assertEqual(len(private_roots), 2)


if __name__=='__main__':unittest.main()
