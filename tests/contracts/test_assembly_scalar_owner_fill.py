"""Inert owner-boundary tests exercising actual private scalar PA fill."""
import json
from contextlib import nullcontext
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.contracts.test_assembly_scalar_fill import fixture
from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from msplatform.adapters.comsol import assembly_field_export as subject
from msplatform.adapters.simion.standalone_pa_composition import HEADER
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.storage import ArtifactStore

class ScalarOwnerFillTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.store=ArtifactStore(self.root/'store')
        for n in ('inputs','results','logs','original','native'): (self.root/n).mkdir()
        self.projection,self.request,self.grid=fixture()
        self.grid.update(block_points=10,study_tag='std1',solution_tag='sol1',dataset_tag='dset1',coordinate_sanity_mm=1e-6)
        self.solution={'study_tag':'std1','solution_tag':'sol1','dataset_tag':'dset1','dataset_solution':'sol1','solution_empty':False,'solution_count':1,'stored_main_solutions':1,'solution_dofs':7}
        data={'projection':self.projection,'request':self.request,'geometry_validation':{'position_mm':1e-6},'reopen_geometry':{'vacuum_domains':[1]},'reopen_solution':self.solution}
        paths={}
        for name,value in data.items():
            path=self.root/'original'/f'{name}.json';path.write_text(json.dumps(value),encoding='utf-8');paths[name]=path
        paths['model']=self.root/'original/model.mph';paths['model'].write_bytes(b'dummy model, never loaded')
        self.source=SimpleNamespace(product_id='field_solution',product_schema_version=1,data_path=lambda n:paths[n],data_locations=paths,data_records={n:file_record(p,'solver_native_binary' if n=='model' else 'required_evidence') for n,p in paths.items()})
        self.context=SimpleNamespace(workspace=self.root,python_executable=self.root/'python',powershell_executable=self.root/'pwsh',host_state_path=self.root/'state',policy_path=self.root/'policy',tools={'comsol_launcher':self.root/'comsol','matlab_root':self.root})
        self.inputs={};self.calls=[];self.session=SimpleNamespace(expected_operation_ids=('export_world_scalar',),input_dir=self.root/'inputs',result_dir=self.root/'results',log_dir=self.root/'logs',run_dir=self.root,context=self.context,run_id='inert',declare_file=lambda p,r:p,add_input=lambda n,r:self.inputs.update({n:r}))
        self.mode='normal';self.session.run_process=self.simulate
    def simulate(self,operation,**kwargs):
        self.calls.append((operation,kwargs))
        if self.mode=='tamper':
            record=next(r for r in kwargs['immutable_input_records'] if 'scalar_support' in r['path'])
            Path(record['path']).write_bytes(b'tampered')
        for record in kwargs['immutable_input_records']:verify_record('mock native guard',record)
        values=[0.]*45;values[0]=-0.;mask=[0.]*45;mask[0]=1.
        if self.mode=='vacuum':mask=[1.]*45;mask[22]=0.
        for name,data in [('field_v.pa',values),('field_valid.pa',mask)]:
            (self.root/'scalar'/name).write_bytes(bytes(HEADER.size)+b''.join(struct.pack('<d',v) for v in data))
        (self.root/'logs/export_world_scalar.bootstrap.log').write_text('STATUS=PASS',encoding='utf-8')
        row=dict(self.grid,status='success',scope='assembly_world_scalar_samples',field_qualification=False,compute_calls=0,filled_conductor_count=0,coordinate_mapping='world_identity',model_path=str(self.source.data_locations['model']),vacuum_domains=[1],fem_valid=int(sum(mask)),invalid_count=45-int(sum(mask)),solution_readback=self.solution,coordinate_witness={'status':'insufficient','index':0,'requested_mm':[],'actual_mm':[],'geometry_length_unit':'mm'})
        (self.root/'results/export_world_scalar.json').write_text(json.dumps(row),encoding='utf-8')
    def action(self, enabled, classifier_factory=InvalidNodeClassifier):
        with patch.object(subject,'freeze_native_sources',return_value=(self.root/'native/launcher.ps1',[])),patch.object(subject,'declare_runtime_files'),patch.object(subject,'require_launcher_completion'):
            return subject.execute_export(self.session,source=self.source,manifest_record={'path':'synthetic'},grid=self.grid,baseline={'vacuum_domains':[1]},solution_identity=self.solution,limits={},fill_conductor_interiors=enabled,
                classifier_factory=classifier_factory if enabled else None)
    def test_false_keeps_raw_export(self):
        product=self.action(False)['manifest_extra_fields']['products']['samples'];self.assertNotIn('conductor_support',product['data']);self.assertEqual(len(self.calls),1)
        self.assertEqual(Path(product['data']['field_v']['path']).name,'field_v.pa')
    def test_fill_without_caller_classifier_refuses_before_solver(self):
        with self.assertRaisesRegex(ValueError, 'classification factory selected by the caller'):
            self.action(True, classifier_factory=None)
        self.assertFalse(self.calls)
        self.assertNotIn('scalar_support_original_0', self.inputs)

    def test_true_real_fill_and_finite_bits(self):
        product=self.action(True)['manifest_extra_fields']['products']['samples'];data=product['data'];self.assertEqual(len(self.calls),1)
        self.assertEqual(product['metadata']['conductor_support_policy'],'equipotential_dirichlet_solid_interiors_v2')
        before=Path(data['sampled_field_v']['path']).read_bytes();after=Path(data['field_v']['path']).read_bytes()
        self.assertEqual(before[56:64],after[56:64]);self.assertEqual(after[56:64],struct.pack('<d',-0.))
        self.assertEqual(struct.unpack_from('<d',after,56+8*21)[0],-100.)
        self.assertGreater(json.loads(Path(data['conductor_support']['path']).read_text())['result']['filled_conductor_count'],0)
        originals = [self.inputs['scalar_support_original_' + str(i)] for i in range(6)]
        self.assertEqual([Path(row['path']).name for row in originals],
                         ['scalar_fill.py', 'scalar_interiors.py', 'shape_query.py', 'rigid_transform.py',
                          'standalone_pa_composition.py', 'collision_pa.py'])
        for i, original in enumerate(originals):
            frozen = self.inputs['scalar_support_frozen_' + str(i)]
            self.assertEqual((original['sha256'], original['bytes']), (frozen['sha256'], frozen['bytes']))
    def test_vacuum_missing_stays_invalid(self):
        self.mode='vacuum';data=self.action(True)['manifest_extra_fields']['products']['samples']['data']
        self.assertEqual(struct.unpack_from('<d',Path(data['field_valid']['path']).read_bytes(),56+8*22)[0],0.)
    def test_bad_request_before_native(self):
        self.request['group_voltages'].pop();self.source.data_locations['request'].write_text(json.dumps(self.request),encoding='utf-8')
        self.source.data_records['request']=file_record(self.source.data_locations['request'],'required_evidence')
        with self.assertRaisesRegex(ValueError,'coverage'):self.action(True)
        self.assertFalse(self.calls)
    def test_tampered_code_fails_and_no_product(self):
        self.mode='tamper'
        with self.assertRaises(AssertionError):self.action(True)
        self.assertEqual(len(self.calls),1)
    def test_fill_error_does_not_return_product(self):
        with patch('msplatform.adapters.simion.scalar_fill.fill_invalid_scalar_pa',side_effect=ValueError('support failure')):
            with self.assertRaisesRegex(ValueError,'support failure') as caught:self.action(True)
        self.assertTrue(any(str(x).endswith('field_v.pa') for x in caught.exception.failure_output_paths))
    def test_missing_code_fails_before_native(self):
        from msplatform.components import shape_query
        with patch.object(shape_query, '__file__', str(self.root/'absent.py')), self.assertRaises(FileNotFoundError):
            self.action(True)
        self.assertFalse(self.calls)
    def test_missing_module_fails_before_native(self):
        import builtins
        actual = builtins.__import__
        def missing(name, globals=None, locals=None, fromlist=(), level=0):
            if name == 'msplatform.components' and 'shape_query' in fromlist:
                raise ImportError('selected shape query unavailable')
            return actual(name, globals, locals, fromlist, level)
        with patch('builtins.__import__', side_effect=missing), self.assertRaisesRegex(ImportError, 'selected shape query unavailable'):
            self.action(True)
        self.assertFalse(self.calls)
    def test_public_opt_in_is_frozen_in_payload_and_action(self):
        self.projection['outer_box_mm']={'min':[-2,-2,-2],'max':[3,3,3]}
        self.source.data_locations['projection'].write_text(json.dumps(self.projection),encoding='utf-8')
        self.source.metadata={'backend':'comsol','scope':'single_stationary_workpoint','field_status':'solved','native_reopen_verified':True,'solution':self.solution}
        self.source.reference={'manifest':{'path':'source'}}
        self.source.manifest_location=self.root/'source.json'
        (self.root/'comsol').write_bytes(b'fixture')
        grid=dict(self.grid);grid.pop('point_count');grid.pop('coordinate_sanity_mm')
        stage={'limits':{'transient_run_directory_bytes':1},'artifact_retention':{}}
        other_tools = {name: self.root / exe for name, exe in
                       (('simion', 'simion.exe'), ('solidworks', 'sldworks.exe'), ('comsol', 'comsol.exe'))}
        self.context.tools.update(other_tools)
        original_stat = Path.stat

        def stat(path, *args, **kwargs):
            if path in other_tools.values():
                raise AssertionError(f'COMSOL export probed an unselected executable: {path}')
            return original_stat(path, *args, **kwargs)

        with (patch.object(Path,'stat',stat),
              patch.object(subject,'open_artifact',return_value=self.source),
              patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),
              patch('msplatform.execution.owner.standalone_native_store',return_value=nullcontext()),
              patch.object(subject,'validate_solution_readback'),
              patch.object(subject,'read_stage_policy',return_value=(stage,{})),
              patch.object(subject.comsol_field_source,'resolve_model_source_manifests',return_value=({'path':'source'},None)),
              patch.object(subject,'run_managed_stage',side_effect=AssertionError('unexpected native owner')) as missing_runtime):
            with self.assertRaisesRegex(ValueError, 'scalar export requires explicit available tool: matlab'):
                subject.export_world_scalar(None,grid=grid,context=self.context,artifact_store=self.store)
            missing_runtime.assert_not_called()
        matlab = self.root / 'bin' / 'matlab.exe'
        matlab.parent.mkdir()
        matlab.write_bytes(b'inert MATLAB fixture')
        for enabled in (False,True):
            with self.subTest(enabled=enabled),patch.object(Path,'stat',stat),patch.object(subject,'open_artifact',side_effect=[self.source,'published']),patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),patch('msplatform.execution.owner.standalone_native_store',return_value=nullcontext()),patch.object(subject,'validate_solution_readback'),patch.object(subject,'read_stage_policy',return_value=(stage,{})),patch.object(subject.comsol_field_source,'resolve_model_source_manifests',return_value=({'path':'source'},None)),patch.object(subject,'run_managed_stage',return_value={'manifest':{}}) as owner:
                self.assertEqual(subject.export_world_scalar(None,grid=grid,context=self.context,fill_conductor_interiors=enabled,classifier_factory=InvalidNodeClassifier,artifact_store=self.store),'published')
                self.assertIs(owner.call_args.kwargs['payload']['fill_conductor_interiors'],enabled)
                self.assertIs(owner.call_args.kwargs['action'].keywords['fill_conductor_interiors'],enabled)
    def test_public_bad_group_refuses_before_owner(self):
        self.projection['outer_box_mm']={'min':[-2,-2,-2],'max':[3,3,3]}
        self.source.data_locations['projection'].write_text(json.dumps(self.projection),encoding='utf-8')
        self.request['group_voltages'].pop();self.source.data_locations['request'].write_text(json.dumps(self.request),encoding='utf-8')
        self.source.metadata={'backend':'comsol','scope':'single_stationary_workpoint','field_status':'solved','native_reopen_verified':True,'solution':self.solution}
        grid=dict(self.grid);grid.pop('point_count');grid.pop('coordinate_sanity_mm')
        stage={'limits':{'transient_run_directory_bytes':1},'artifact_retention':{}}
        with (patch.object(subject,'open_artifact',return_value=self.source),
              patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),
              patch.object(subject,'validate_solution_readback'),
              patch.object(subject,'read_stage_policy',return_value=(stage,{})),
              patch.object(subject,'run_managed_stage') as owner):
            with self.assertRaisesRegex(ValueError,'coverage'):subject.export_world_scalar(None,grid=grid,context=self.context,fill_conductor_interiors=True,classifier_factory=InvalidNodeClassifier,artifact_store=self.store)
        owner.assert_not_called()
    def test_boolean_policy_is_exact(self):
        stage={'limits':{'transient_run_directory_bytes':1},'artifact_retention':{}}
        with (patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),
              patch.object(subject,'read_stage_policy',return_value=(stage,{}))):
            with self.assertRaisesRegex(ValueError,'boolean'):
                subject.export_world_scalar(None,grid={},context=self.context,fill_conductor_interiors=1,
                    artifact_store=self.store)
