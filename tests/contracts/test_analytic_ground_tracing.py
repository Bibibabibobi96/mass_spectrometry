"""Explicit runtime carrier representation rejects published PA families."""
import unittest
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from msplatform.adapters.simion.tracing_program import (
    DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
    DOWNSTREAM_STATIC_ASSET_ROLE,
    _resolve_downstream_static_assets,
)


class AnalyticGroundTracingTests(unittest.TestCase):
    def test_owner_freezes_resources_and_adapter_guards_them(self):
        import ast
        from msplatform.adapters.simion import analytic_ground as transport
        from msplatform.applications import analytic_ground as owner
        source=Path(transport.__file__).read_text(encoding='utf8')
        tree=ast.parse(source)
        self.assertFalse(any(isinstance(node,ast.ImportFrom) and (node.module or '').startswith('msplatform.execution') for node in ast.walk(tree)))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            class Session:
                run_dir=root
                input_dir=root/'inputs'
                expected_operation_ids=()
                @staticmethod
                def canonical_path(path): return Path(path).resolve()
                @staticmethod
                def declare_file(path,role): pass
            session=Session()
            resources=owner._freeze_native_resources(session)
            self.assertEqual(len(resources),5)
            plan=SimpleNamespace(operations=(),materializations={},declared_outputs=())
            with patch.object(transport,'plan_analytic_ground_carriers',return_value=plan) as build:
                result,_=transport.execute_ground_carrier_plan(session,model=None,boundary_conditions={},limits={},frozen_resources=resources)
                self.assertIs(result,plan)
                self.assertEqual(build.call_count,1)
                bad={name:dict(record) for name,record in resources.items()}
                bad['native_run_path.lua']['sha256']='0'*64
                with self.assertRaises((ValueError,AssertionError)):
                    transport.execute_ground_carrier_plan(session,model=None,boundary_conditions={},limits={},frozen_resources=bad)
                self.assertEqual(build.call_count,1)

    def test_retired_grounded_runtime_has_no_live_entry(self):
        from importlib.util import find_spec
        self.assertIsNone(find_spec('msplatform.backends'))

    def test_only_exact_frozen_and_installed_reviewed_builders_are_admitted(self):
        from msplatform.adapters.simion import analytic_ground as transport
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.io.manifest_records import file_record
        records={name:file_record(native_resource_path(name),'required_evidence') for name in transport.REVIEWED_BUILDERS}
        builders={name:record['sha256'] for name,record in records.items()}
        for name,record in records.items():transport.validate_reviewed_ground_builder(name,record,builders)
        changed={name:dict(record) for name,record in records.items()}
        changed[next(iter(changed))]['sha256']='0'*64
        with self.assertRaisesRegex(ValueError,'builder identity differs'):
            name=next(iter(changed))
            transport.validate_reviewed_ground_builder(name,changed[name],builders)

    def test_controlled_action_freezes_both_owners_and_cold_binds_original_members(self):
        import sys
        from msplatform.applications import analytic_ground as subject
        from msplatform.adapters.simion import analytic_ground as transport
        from msplatform.adapters.simion.native_plans import plan_analytic_ground_carriers
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record, verify_record
        from msplatform.results.artifacts import open_artifact
        from msplatform.adapters.simion.prepared_model import PHYSICS
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        from tests.contracts.test_simion_prepared_model import model_inputs
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);assembly,_,compiled,drive=model_inputs(root)
            model=compile_admitted_prepared_model(compiled,assembly['components_resolved'],drive=drive,physics=PHYSICS,
                split_facts=admit_split_geometry_facts(assembly))
            original=root/'original';original.mkdir()
            data={}
            for name in ('frontend','tube_old','tube_family','tube_surface','detector_old','detector_family','detector_surface'):
                path=original/(name+'.pa');path.write_bytes(b'INERT TEST DATA ONLY')
                data[name]=file_record(path,'solver_native_binary')
            metadata=dict(backend='simion',field_status='available',source_status='not_requested',
                model_identity_sha256=model.document['model_identity_sha256'],clock=model.document['drive']['clock'],
                downstream_identity={'inert_test_only':True},native_assets={
                    'flight_tube':dict(carrier='tube_old',family=['tube_family','tube_surface']),
                    'detector':dict(carrier='detector_old',family=['detector_family','detector_surface'])})
            publish_terminal_state(original,{'status':'success'},dict(schema_version=2,role='simulation_run_manifest',
                run_id='original',project='instrument_assembly',mode='fields_only',status='success',inputs={},outputs=list(data.values()),
                products={'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=metadata,data=data)}))
            reference=dict(manifest=file_record(original/'run_manifest.json'),product_id='fields')
            source=open_artifact(reference,expected_kind='field_bundle')
            run=root/'derived';run.mkdir()
            native_plan=plan_analytic_ground_carriers(model,boundary_conditions={'flight_tube':subject.BC,'detector':subject.BC},
                run_directory=run,native_path_resource=run/'inputs/native_sources/native_run_path.lua')
            operations={row['operation_id']:row for row in native_plan.operations}
            class Session:
                def __init__(self):
                    self.run_dir=self.artifact_run_dir=run
                    self.input_dir=run/'inputs';self.log_dir=run/'logs'
                    self.context=SimpleNamespace(tools={'simion':Path(sys.executable)})
                    self.expected_operation_ids=tuple(operations)
                    self.inputs={};self.declared={};self.calls=[]
                @staticmethod
                def canonical_path(path):return Path(path).resolve()
                def add_inputs(self,rows):self.inputs.update(rows)
                def declare_file(self,path,role):self.declared[str(Path(path).resolve())]=role
                def run_process(self,operation,**kwargs):
                    # Execute no native tool: only materialize explicit test-only leaves.
                    for record in kwargs['immutable_input_records']:verify_record('controlled input',record)
                    for name,record in self.inputs.items():
                        if name.startswith('analytic_code_'):
                            if record not in kwargs['immutable_input_records']:
                                raise AssertionError('actual owner source is not protected during native operation')
                    self.calls.append(operation)
                    for output in operations[operation]['outputs']:
                        path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
                        path.write_bytes(b'INERT TEST OUTPUT ONLY')
                    self.log_dir.mkdir(parents=True,exist_ok=True)
                    path=self.log_dir/f'operation_{len(self.calls):04d}.stdout.log'
                    path.write_text(operations[operation]['success_marker'],encoding='utf8')
                    self.declare_file(path,'required_evidence')
            session=Session()
            request=run/'request.json';request.write_text(json.dumps({'payload':{
                'action':'prepare_grounded_runtime_fields','fields':reference}}),encoding='utf8')
            session.add_inputs((('execution_request',file_record(request)),))
            with patch.object(subject,'admit_ground_source',return_value=(source,model,None)):
                result=subject.execute_grounded_runtime_fields(session,fields_reference=reference,limits={})
            self.assertEqual(session.calls,list(operations))
            for name,path in {'owner':Path(subject.__file__),'native_worker':Path(transport.__file__)}.items():
                original_record=session.inputs['analytic_code_source_'+name]
                copied=session.inputs['analytic_code_'+name]
                self.assertEqual(original_record['path'],str(path.resolve()))
                self.assertTrue(Path(copied['path']).is_relative_to(run))
                self.assertEqual((copied['bytes'],copied['sha256']),(original_record['bytes'],original_record['sha256']))
            product=result['manifest_extra_fields']['products']['fields']
            self.assertEqual(product['metadata']['ground_source_reference'],reference)
            self.assertEqual(product['metadata']['ground_refine_calls'],0)
            self.assertEqual(product['metadata']['ground_fly_calls'],0)
            self.assertEqual(product['data']['frontend'],data['frontend'])
            outputs=[file_record(Path(path),role) for path,role in session.declared.items()]
            publish_terminal_state(run,{'status':'success'},dict(schema_version=2,role='simulation_run_manifest',
                run_id='derived',project='instrument_assembly',mode='fields_only',status='success',
                inputs=session.inputs,outputs=outputs,products={'fields':product}))
            reopened=open_artifact(dict(manifest=file_record(run/'run_manifest.json'),product_id='fields'),expected_kind='field_bundle')
            self.assertEqual(reopened.data_path('frontend'),source.data_path('frontend'))
            with patch.object(subject,'admit_ground_source',return_value=(source,model,None)):
                self.assertEqual(subject.verified_ground_origin(reopened).reference,reference)

    def test_only_standalone_ground_with_surface_is_accepted(self):
        roles = {'flight_tube': 1, 'reflectron': 2, 'detector': 4}
        rows = []
        for role, index in roles.items():
            row = dict(role=role, instance_index=index, carrier_pa_basename=role+'.pa',
                       representation='standalone_voltageized_static_pa' if role == 'reflectron'
                       else 'analytic_zero_ground_standalone')
            if role != 'reflectron':
                row['family_members'] = [role+'.pa-surf']
            rows.append(row)
        contract = dict(schema_version=1, role=DOWNSTREAM_STATIC_ASSET_ROLE,
                        runtime_representation=DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
                        receipt=dict(path='C:/receipt.json',bytes=1,sha256='a'*64), static_roles=rows)
        self.assertEqual(len(_resolve_downstream_static_assets(contract, roles)), 3)
        rows[0].update(representation='run_private_native_static_family',carrier_pa_basename='flight_tube.pa0',
                       family_members=['flight_tube.pa#','flight_tube.pa0','flight_tube.pa1','flight_tube.pa-surf'])
        self.assertEqual(len(_resolve_downstream_static_assets(contract, roles)), 3)
        rows[0]['family_members'] = []
        with self.assertRaisesRegex(ValueError, 'complete same-stem'):
            _resolve_downstream_static_assets(contract, roles)


    def test_borrowed_product_members_are_real_manifest_inputs(self):
        from msplatform.applications.analytic_ground import _bind_retained_field_inputs
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import open_artifact

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'original'; source.mkdir()
            derived = root/'derived'; derived.mkdir()
            pa = source/'frontend.pa'; pa.write_bytes(b'original immutable PA')
            script = source/'build.lua'; script.write_bytes(b'original frozen builder')
            data = {'frontend':file_record(pa, 'solver_native_binary'),
                    'resource_build_flight_tube_variant.lua':file_record(script, 'required_evidence')}
            class Session:
                def __init__(self): self.inputs = {}
                def add_inputs(self, entries): self.inputs.update(entries)
            session = Session()
            _bind_retained_field_inputs(session, data)
            self.assertEqual(list(session.inputs.values()), list(data.values()))
            product = dict(schema_version=1,kind='field_bundle',status='complete',metadata={},data=data)
            manifest = dict(schema_version=2,role='simulation_run_manifest',run_id=derived.name,
                project='instrument_assembly',mode='fields_only',status='success',
                inputs=session.inputs,outputs=[],products={'fields':product})
            publish_terminal_state(derived, {'status':'success'}, manifest)
            result = open_artifact({'manifest':file_record(derived/'run_manifest.json'),
                                    'product_id':'fields'}, expected_kind='field_bundle')
            self.assertEqual(result.data_path('frontend'), pa)
            self.assertEqual(result.data_path('resource_build_flight_tube_variant.lua'), script)
            self.assertEqual(result.data_records['frontend']['retention_role'], 'solver_native_binary')
            broken = dict(manifest,inputs={})
            other = root/'unbound'; other.mkdir(); broken['run_id']=other.name
            publish_terminal_state(other, {'status':'success'}, broken)
            with self.assertRaisesRegex(ValueError, 'not bound'):
                open_artifact({'manifest':file_record(other/'run_manifest.json'),
                               'product_id':'fields'}, expected_kind='field_bundle')

    def test_original_borrowed_field_identity_is_required(self):
        from msplatform.applications.analytic_ground import verified_ground_origin
        shared = dict(model_identity_sha256='m', downstream_identity={'operator':'x'}, clock={'epoch':'e'})
        original = SimpleNamespace(metadata=dict(shared), data_records={'frontend':{}}, data_record=Mock())
        meta = dict(shared,ground_representation='analytic_zero_on_native_geometry',
                    ground_source_reference={'manifest':{},'product_id':'fields'},
                    native_assets={'flight_tube':{'carrier':'tube','family':['tube_surface']},
                                   'detector':{'carrier':'det','family':['det_surface']}})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root/'run_manifest.json'
            (root/'inputs').mkdir()
            (root/'inputs/execution_request.json').write_text(json.dumps(dict(payload=dict(
                action='prepare_grounded_runtime_fields', fields=meta['ground_source_reference']))))
            from msplatform.io.manifest_records import file_record
            manifest.write_text(json.dumps(dict(project='instrument_assembly', mode='fields_only', status='success',
                inputs={'execution_request': file_record(root/'inputs/execution_request.json')})))
            def log_path(key):
                path = root/(key+'.txt')
                mode = 'BUILD' if '_build_' in key else 'VERIFY'
                path.write_text('ANALYTIC_ZERO_GROUND_'+mode+'=PASS')
                return path
            derived = SimpleNamespace(metadata=meta,manifest_location=manifest,data_path=log_path,
                data_records={'frontend':{},'tube':{},'tube_surface':{},'det':{},'det_surface':{}})
            value = {'path':'C:/shared.pa','bytes':3,'sha256':'A'*64}
            with patch('msplatform.applications.analytic_ground.admit_ground_source',return_value=(original,None,None)):
                derived.data_record = Mock(return_value=value)
                original.data_record.return_value = value
                self.assertIs(verified_ground_origin(derived), original)
                original.data_record.return_value = dict(value, sha256='B'*64)
                with self.assertRaisesRegex(ValueError, 'borrowed record differs'):
                    verified_ground_origin(derived)



if __name__ == '__main__':
    unittest.main()
