import copy
import json
from contextlib import nullcontext
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.adapters.comsol import assembly_electrostatic_model as mod
HERE = Path(__file__).resolve().parent

def _supported_geometry(root):
    """Small explicit artifact double with real Assembly and bound geometry provenance."""
    from types import SimpleNamespace
    from msplatform import assembly, components, examples
    from msplatform.applications.comsol_tracing import resolve_geometry_request
    from msplatform.io.manifest_records import file_record

    example = examples.load_example_document('rf_split_oatof_native_small_v1')
    recipe = copy.deepcopy(example['composition'])
    if 'containments' in recipe:
        recipe['containments'] = []
    recipe['instances'] = recipe['instances'][:1]
    recipe['connections'] = []
    instrument = assembly.assemble(recipe, {'multipole': components.resolve_component(example['component_requests']['multipole'])})
    resolved = resolve_geometry_request(instrument, outer_box_mm={'min': [-1000, -1000, -1000], 'max': [1000, 1000, 2000]},
                                        geometry_validation={'position_mm': 1e-6, 'normal_abs': 1e-6})
    projection = root/'projection.json'
    projection.write_text(json.dumps(resolved['projection']),encoding='utf8')
    projection_record=file_record(projection,'required_evidence')
    config=root/'run_config.json'
    config.write_text(json.dumps({'parameters':{'action':'build_comsol_geometry','assembly':resolved['assembly'],
                                               'projection':resolved['projection']}}),encoding='utf8')
    manifest=root/'run_manifest.json'
    metadata={'backend':'comsol','scope':'geometry_only','native_reopen_verified':True}
    product={'schema_version':1,'kind':'geometry_artifact','status':'complete',
             'metadata':metadata,'data':{'projection':projection_record}}
    manifest.write_text(json.dumps({'schema_version':2,'role':'simulation_run_manifest','status':'success',
                                    'run_config':file_record(config,'required_evidence'), 'inputs':{},
                                    'outputs':[projection_record], 'products':{'geometry':product}}),encoding='utf8')
    source=SimpleNamespace(kind='geometry_artifact', manifest_location=manifest,
        metadata=metadata,
        data_records={'projection':projection_record}, data_path=lambda name: projection,
        reference={'manifest':file_record(manifest,'required_evidence')})
    groups=resolved['projection']['electrode_groups']
    request={'group_voltages':[{'instance_id':g['instance_id'],'electrode_group_id':g['electrode_group_id'],
                                'voltage_v':17.0 if i==0 else 0.0} for i,g in enumerate(groups)],
             'relative_permittivity':1, 'exterior':{'kind':'potential','voltage_v':0},
             'mesh':{'global_automatic_level':5,'electrode_hmax_mm':4},'study':{'kind':'stationary'}}
    return source,request


class ExplicitRequestTests(unittest.TestCase):
    def setUp(self):
        self.projection = {'electrode_groups': [{'instance_id': 'a', 'electrode_group_id': 'one'}, {'instance_id': 'b', 'electrode_group_id': 'two'}]}
        self.request = {'group_voltages': [{'instance_id': 'b', 'electrode_group_id': 'two', 'voltage_v': -3}, {'instance_id': 'a', 'electrode_group_id': 'one', 'voltage_v': 2}], 'relative_permittivity': 1, 'exterior': {'kind': 'potential', 'voltage_v': 0}, 'mesh': {'global_automatic_level': 5, 'electrode_hmax_mm': 4}, 'study': {'kind': 'stationary'}}
    def test_explicit_request_order_and_values(self):
        result = mod.validate_request(self.projection, self.request)
        self.assertEqual([r['voltage_v'] for r in result['group_voltages']], [2, -3])
        self.assertEqual(result['study'], {'kind':'stationary'})
    def test_missing_duplicate_unknown_and_nonfinite_refuse(self):
        for mutation in ('missing', 'duplicate', 'unknown', 'nan', 'mesh', 'study'):
            value = copy.deepcopy(self.request)
            if mutation == 'missing': value['group_voltages'].pop()
            if mutation == 'duplicate': value['group_voltages'][1] = value['group_voltages'][0]
            if mutation == 'unknown': value['group_voltages'][0]['instance_id'] = 'other'
            if mutation == 'nan': value['group_voltages'][0]['voltage_v'] = float('nan')
            if mutation == 'mesh': value['mesh']['electrode_hmax_mm'] = 0
            if mutation == 'study': del value['study']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError): mod.validate_request(self.projection, value)
    def test_one_group_scalar_voltage_and_face_are_accepted(self):
        projection={'electrode_groups':[{'instance_id':'one','electrode_group_id':'g'}]}
        request=dict(self.request,group_voltages=[{'instance_id':'one','electrode_group_id':'g','voltage_v':2}])
        request=mod.validate_request(projection,request)
        row={'operation':'build','scope':'assembly_electrostatic_unsolved','group_keys':['one/g'],'group_voltages_v':2,'relative_permittivity':1,'exterior_voltage_v':0,'mesh':request['mesh'],'compute_calls':0,'solution_count':0,'model_rewritten':True,'model_path':str(HERE/'model.mph'),'vacuum_domains':[1],'outer_faces':[4],'group_faces':[3]}
        mod._check_report(row,'build',projection,request,HERE/'model.mph')

    def test_report_must_be_unsolved_and_bound_to_request(self):
        request=mod.validate_request(self.projection,self.request)
        row={'operation':'build','scope':'assembly_electrostatic_unsolved','group_keys':['a/one','b/two'],'group_voltages_v':[2,-3],'relative_permittivity':1,'exterior_voltage_v':0,'mesh':request['mesh'],'compute_calls':0,'solution_count':0,'model_rewritten':True,'model_path':str(HERE/'model.mph'),'vacuum_domains':[1],'outer_faces':[1],'group_faces':[[2],3]}
        mod._check_report(row,'build',self.projection,request,HERE/'model.mph')
        for key in ('compute_calls','solution_count','exterior_voltage_v'):
            bad=dict(row);bad[key]=1
            with self.subTest(key=key),self.assertRaises(ValueError): mod._check_report(bad,'build',self.projection,request,HERE/'model.mph')

    def test_zero_displacement_requires_numeric_zero_and_actual_zero_charge_readback(self):
        exterior = {'kind':'zero_charge','normal_displacement_c_m2':0}
        request = mod.validate_request(self.projection,dict(self.request,exterior=exterior))
        row={'operation':'reopen','scope':'assembly_electrostatic_unsolved','group_keys':['a/one','b/two'],
             'group_voltages_v':[2,-3],'relative_permittivity':1,'exterior_kind':'zero_charge',
             'exterior_normal_displacement_c_m2':0,'mesh':request['mesh'],'compute_calls':0,'solution_count':0,
             'model_rewritten':False,'model_path':str(HERE/'model.mph'),'vacuum_domains':[1],
             'outer_faces':[1],'group_faces':[[2],3]}
        mod._check_report(row,'reopen',self.projection,request,HERE/'model.mph')
        for value in (False, None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                mod._check_report(dict(row,exterior_normal_displacement_c_m2=value),'reopen',
                                  self.projection,request,HERE/'model.mph')
            with self.subTest(value=value), self.assertRaises(ValueError):
                mod.validate_request(self.projection,dict(request,exterior=dict(exterior,normal_displacement_c_m2=value)))
        with self.assertRaises(ValueError):
            mod._check_report(dict(row,exterior_kind='potential'),'reopen',self.projection,request,HERE/'model.mph')
    def test_invalid_groups_stop_before_managed_owner(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temporary:
            source, _ = _supported_geometry(Path(temporary))
            with patch.object(mod, 'run_managed_stage') as owner:
                with self.assertRaises(ValueError):
                    mod._prepare_model_guarded(source, request={}, context=None, stage={}, authority={})
                owner.assert_not_called()

    def test_valid_public_dispatch_uses_existing_managed_owner(self):
        import tempfile
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary); source,request=_supported_geometry(root)
            executable=root/'comsol.exe';executable.touch();matlab=root/'matlab';matlab.mkdir()
            context=SimpleNamespace(tools={'comsol_launcher':executable,'matlab_root':matlab})
            stage={'limits':{'transient_run_directory_bytes':123},'artifact_retention':{}}
            final=object()
            with patch.object(mod,'open_artifact',return_value=final), patch.object(mod,'file_record',return_value={}), patch.object(mod,'run_managed_stage',return_value={'manifest':{'path':'result.json'}}) as owner:
                with self.assertRaisesRegex(ValueError, 'COMSOL model requires explicit available tool: matlab$'):
                    mod._prepare_model_guarded(source, request=request, context=context, stage=stage, authority={})
                owner.assert_not_called()
                (matlab / 'bin').mkdir()
                (matlab / 'bin' / 'matlab.exe').write_bytes(b'inert MATLAB fixture')
                result=mod._prepare_model_guarded(source,request=request,context=context,stage=stage,authority={})
            self.assertIs(result,final)
            args=owner.call_args.kwargs
            self.assertEqual(args['expected_operation_ids'],('build_model','reopen_model'))
            self.assertEqual(args['action'].func,mod.execute_model)
            self.assertEqual(args['source_references'],[{'manifest_record':source.reference['manifest']}])
            self.assertEqual(args['payload']['request']['study'],{'kind':'stationary'})
            self.assertEqual(len(args['payload']['request']['group_voltages']),8)
            self.assertEqual(args['operation_dependencies'],{'reopen_model':['build_model']})

    def test_missing_required_native_resource_refuses_before_copy(self):
        from msplatform.adapters.comsol import native_execution
        from types import SimpleNamespace
        session=SimpleNamespace(input_dir=HERE/'not-created')
        with patch.object(native_execution,'native_resource_path',side_effect=FileNotFoundError('assembly_electrostatic_model.m')):
            with self.assertRaisesRegex(FileNotFoundError,'assembly_electrostatic_model'):
                native_execution.freeze_native_sources(session,mod._NATIVE_SOURCES)
        self.assertFalse((HERE/'not-created').exists())

    def test_actual_action_binds_geometry_and_checks_cold_tamper(self):
        import tempfile
        from types import SimpleNamespace
        from msplatform.io.manifest_records import file_record
        for tamper in (False,True):
            with self.subTest(tamper=tamper), tempfile.TemporaryDirectory() as temporary:
                root=Path(temporary)
                for directory in ('inputs','results','logs','original'): (root/directory).mkdir()
                original={}
                baseline={'group_keys':['a/one','b/two'],'group_faces':[[2],3],'vacuum_domains':[1],'outer_faces':[4]}
                for name in ('projection','geometry_validation','model','descriptor','build_geometry','reopen_geometry'):
                    path=root/'original'/(name+('.mph' if name=='model' else '.json'))
                    path.write_text(json.dumps(baseline) if name=='reopen_geometry' else 'fixture',encoding='utf8')
                    original[name]=path
                manifest_path=root/'source-manifest.json'; manifest_path.write_text('{}',encoding='utf-8')
                source=SimpleNamespace(data_path=lambda name: original[name], data_records={name:file_record(path,'solver_native_binary' if name=='model' else 'required_evidence') for name,path in original.items()}, data_locations=original,manifest_location=manifest_path,reference={'manifest':file_record(manifest_path,'required_evidence')})
                context=SimpleNamespace(workspace=root,python_executable=root/'python',powershell_executable=root/'pwsh',host_state_path=root/'state',policy_path=root/'policy',tools={'comsol_launcher':root/'comsol','matlab_root':root})
                added={}
                session=SimpleNamespace(expected_operation_ids=('build_model','reopen_model'),input_dir=root/'inputs',result_dir=root/'results',log_dir=root/'logs',run_dir=root,context=context,run_id='inert',declare_file=lambda path,role:path,add_input=lambda name,record:added.update({name:record}))
                request=mod.validate_request(self.projection,self.request); output=root/'assembly-electrostatic-unsolved.mph'; calls=[]
                def simulate(operation,**kwargs):
                    calls.append((operation,kwargs))
                    args = kwargs['arguments']
                    self.assertTrue(kwargs['run_in_native_work'])
                    self.assertEqual(Path(args[args.index('-WorkingDirectory') + 1]), root)
                    self.assertEqual(Path(args[args.index('-RunDir') + 1]), scratch / operation)
                    mode='build' if operation=='build_model' else 'reopen'
                    if mode=='build': output.write_bytes(b'inert model')
                    if mode=='reopen' and tamper: output.write_bytes(b'tampered model')
                    (root/'logs'/(operation+'.bootstrap.log')).write_text('STATUS=PASS',encoding='utf8')
                    row=dict(baseline,operation=mode,scope='assembly_electrostatic_unsolved',model_path=str(output),group_voltages_v=[2,-3],relative_permittivity=1,exterior_voltage_v=0,mesh=request['mesh'],compute_calls=0,solution_count=0,model_rewritten=(mode=='build'))
                    (root/'results'/(operation+'.json')).write_text(json.dumps(row),encoding='utf8')
                scratch = root/'inert-private'
                scratch.mkdir()
                session.native_work_directory = lambda: scratch
                session.run_process=simulate
                with patch.object(mod,'freeze_native_sources',return_value=(root/'native'/'launcher.ps1',[])), patch('msplatform.adapters.comsol.native_execution.observe_private_comsol_writer',return_value=nullcontext()), patch.object(mod,'require_launcher_completion'):
                    if tamper:
                        with self.assertRaises((AssertionError,ValueError)): mod.execute_model(session,source=source,projection=self.projection,request=request,limits={})
                    else:
                        result=mod.execute_model(session,source=source,projection=self.projection,request=request,limits={})
                        product=result['manifest_extra_fields']['products']['model']
                        self.assertEqual(product['kind'],'prepared_model')
                        first_guard=[r['path'] for r in calls[0][1]['immutable_input_records']]
                        second_guard=[r['path'] for r in calls[1][1]['immutable_input_records']]
                        self.assertIn(str(original['model']),first_guard)
                        self.assertNotIn(str(original['model']),second_guard)
                        self.assertFalse((root/'inputs/geometry/model.mph').exists())
                        self.assertEqual(product['metadata']['field_status'],'not_solved')
                        self.assertEqual(product['data']['projection'],added['geometry_projection'])
                        self.assertEqual(set(product['data']),{'model','request','geometry_manifest','projection','descriptor','geometry_validation','reopen_geometry','build_model','reopen_model'})

if __name__ == '__main__': unittest.main()
