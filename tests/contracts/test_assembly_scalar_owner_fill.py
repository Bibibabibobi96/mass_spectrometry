"""Scalar public option and selected native-tool boundary tests."""
import json
from contextlib import nullcontext
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests.contracts.test_assembly_scalar_fill import fixture
from msplatform.assembly.scalar_interiors import InvalidNodeClassifier
from msplatform.adapters.comsol import assembly_field_export as subject
from msplatform.io.manifest_records import file_record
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
        stage['limits']['transient_run_directory_bytes'] = 1 << 20
        for enabled in (False,True):
            with self.subTest(enabled=enabled),patch.object(Path,'stat',stat),patch.object(subject,'open_artifact',side_effect=[self.source,'published']),patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),patch('msplatform.execution.owner.standalone_native_store',return_value=nullcontext()),patch.object(subject,'validate_solution_readback'),patch.object(subject,'read_stage_policy',return_value=(stage,{})),patch.object(subject.comsol_field_source,'resolve_model_source_manifests',return_value=({'path':'source'},None)),patch.object(subject,'run_managed_stage',return_value={'manifest':{}}) as owner, patch.object(subject,'derive_world_scalar_support',return_value='published') as derive:
                self.assertEqual(subject.export_world_scalar(None,grid=grid,context=self.context,fill_conductor_interiors=enabled,classifier_factory=InvalidNodeClassifier,artifact_store=self.store),'published')
                self.assertNotIn('fill_conductor_interiors', owner.call_args.kwargs['payload'])
                self.assertNotIn('fill_conductor_interiors', owner.call_args.kwargs['action'].keywords)
                self.assertEqual(list(owner.call_args.kwargs['payload']['grids']), ['world'])
                self.assertEqual(owner.call_args.kwargs['payload']['scalar_grid_format'], subject.CARTESIAN_SCALAR_GRID_FORMAT)
                if enabled:
                    self.assertEqual(derive.call_args.args, ('published',))
                    self.assertIs(derive.call_args.kwargs['classifier_factory'], InvalidNodeClassifier)
                else:
                    derive.assert_not_called()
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
    def test_missing_classifier_refuses_before_artifact_owner(self):
        with patch.object(subject, '_export_world_scalar') as owner:
            with self.assertRaisesRegex(ValueError, 'classification factory selected by the caller'):
                subject.export_world_scalar(None,grid={},context=self.context,fill_conductor_interiors=True,
                    artifact_store=self.store)
            owner.assert_not_called()

    def test_boolean_policy_is_exact(self):
        stage={'limits':{'transient_run_directory_bytes':1},'artifact_retention':{}}
        with (patch('msplatform.execution.native_source_guard.guard_native_source',return_value=nullcontext(self.source)),
              patch.object(subject,'read_stage_policy',return_value=(stage,{}))):
            with self.assertRaisesRegex(ValueError,'boolean'):
                subject.export_world_scalar(None,grid={},context=self.context,fill_conductor_interiors=1,
                    artifact_store=self.store)
