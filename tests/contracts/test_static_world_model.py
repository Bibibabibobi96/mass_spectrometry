"""Static neutral-world source-level model contract; no native qualification."""
import copy
import unittest
from msplatform import assembly, components
from msplatform.adapters.simion.prepared_model import RF_PHYSICS
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from tests.contracts.test_support.registered_component import ensure_registered

class StaticWorldModelTests(unittest.TestCase):
    def setUp(self):
        ensure_registered()
        a=components.resolve_component({'provider_id':'toy_registered','design':{'width_mm':2}})
        b=components.resolve_component({'provider_id':'toy_registered','design':{'width_mm':3}})
        def pose(x):return dict(schema_version=1,role='rigid_transform',from_frame_id='toy_local',to_frame_id='world',rotation=[[1,0,0],[0,1,0],[0,0,1]],translation_mm=[x,0,0])
        recipe=dict(schema_version=5,role='assembly_composition',assembly_definition_id='toy_integration',assembly_frame_id='world',position_tolerance_mm=1e-6,angular_tolerance_rad=1e-6,instances=[dict(instance_id='first',component_id='toy_registered',transform=pose(0)),dict(instance_id='second',component_id='toy_registered',transform=pose(10))],connections=[],containments=[])
        self.assembly=assembly.assemble(recipe,{'first':a,'second':b})
        self.numerics=dict(representation='neutral_world_collision',domain=dict(frame_id='world',minimum_mm=[-5,-5,-5],maximum_mm=[20,5,5]),pitch_mm=1,boundary='native_zero_neumann',metal_witnesses=[dict(instance_id='first',electrode_group_id='body',gu=[5,5,5]),dict(instance_id='second',electrode_group_id='body',gu=[15,5,5])],void_witnesses=[[0,0,0]])
        self.compiled=compile_admitted_simion_geometry(self.assembly,numerics=self.numerics)
        self.drive=dict(groups={'first':{'body':dict(kind='static',voltage_v=1.25)},'second':{'body':dict(kind='static',voltage_v=0)}},clock=dict(clock_epoch_id='test',authority_sha256='0'*64,phase_reference_instrument_time_us=0))

    def test_shared_exterior_drives_real_world_geometry_without_solver_overrides(self):
        from msplatform.applications.comsol_tracing import project_assembly_geometry
        from msplatform.applications.native_tracing import _compile_simion_geometry

        box = {'min': [-5, -5, -5], 'max': [20, 5, 5]}
        domain = dict(schema_version=1, role='finite_electrostatic_domain', frame_id='world', outer_box_mm=box,
            relative_permittivity=1, exterior=dict(kind='zero_normal_displacement', surface='all_outer_faces',
                                                normal_displacement_c_m2=0))
        geometry = {key: value for key, value in self.numerics.items() if key not in {'domain', 'boundary'}}
        inputs = dict(numerics={'geometry': geometry}, physics=dict(field_model='external_electrostatic_linear',
                                                                 field_domain=domain), gas_environment={'status': 'vacuum'})
        compiled, physics, split = _compile_simion_geometry(self.assembly, inputs)
        self.assertEqual(compiled, self.compiled)
        self.assertEqual(physics, RF_PHYSICS)
        self.assertIsNone(split)
        snapshot = compiled.frontend_geometry['source_snapshot']
        self.assertEqual(project_assembly_geometry(snapshot, outer_box_mm=box)['outer_box_mm'], box)
        with self.assertRaisesRegex(ValueError, 'owns its exterior'):
            _compile_simion_geometry(self.assembly, dict(inputs, numerics={'geometry': self.numerics}))
    def test_voltage_mapping_and_refusals(self):
        def compile_(drive=None,physics=RF_PHYSICS,compiled=None):return compile_admitted_prepared_model(compiled or self.compiled,self.assembly.components_resolved,drive=drive or self.drive,physics=physics).document
        shifted=copy.deepcopy(self.drive);shifted['clock']['phase_reference_instrument_time_us']=12.5
        self.assertEqual(compile_(shifted)['drive']['clock']['phase_reference_instrument_time_us'],12.5)
        from msplatform.adapters.simion.prepared_model import validate_model_timing
        with self.assertRaises(ValueError):validate_model_timing(shifted,requires_pulse=False)
        for value in (float('nan'),float('inf')):
            invalid=copy.deepcopy(self.drive);invalid['clock']['phase_reference_instrument_time_us']=value
            with self.subTest(phase=value),self.assertRaises(ValueError):compile_(invalid)
        result=compile_();mapping={(r['instance_id'],r['electrode_group_id']):r['native_targets'][0] for r in result['native_drive_rows']}
        self.assertEqual(mapping,{(r['instance_id'],r['electrode_group_id']):dict(domain='world',electrode_id=r['native_id']) for r in self.compiled.frontend_geometry['electrode_mapping']})
        for bad in (True,float('nan'),float('inf')):
            drive=copy.deepcopy(self.drive);drive['groups']['first']['body']['voltage_v']=bad
            with self.subTest(bad=bad),self.assertRaises(ValueError):compile_(drive)
        drive=copy.deepcopy(self.drive);del drive['groups']['second']
        with self.assertRaises(ValueError):compile_(drive)
        drive=copy.deepcopy(self.drive);drive['groups']['first']['body']['kind']='rf'
        with self.assertRaises(ValueError):compile_(drive)
        with self.assertRaises(ValueError):compile_(physics=dict(RF_PHYSICS,boundary_policy='grounded_pa_faces'))
        damaged=copy.deepcopy(self.compiled);damaged.frontend_gems['world']+='--tamper'
        with self.assertRaises(ValueError):compile_(compiled=damaged)

    def test_static_field_graph_is_explicit(self):
        from msplatform.adapters.simion.assembly_fields import plan_fields_execution
        model=compile_admitted_prepared_model(self.compiled,self.assembly.components_resolved,drive=self.drive,physics=RF_PHYSICS)
        graph=plan_fields_execution(model,numerics=dict(refine_policy='explicit_convergence',convergence_v={'world':1e-5}))
        self.assertEqual(graph['expected_operation_ids'],['materialize_geometry','refine_world','audit_family','export_operating','audit_fields'])
        self.assertEqual(graph['operation_dependencies'],{'refine_world':['materialize_geometry'],
            'audit_family':['refine_world'],'export_operating':['audit_family'],'audit_fields':['export_operating']})
        self.assertFalse(graph['reuse_requested'])
        # This pure planner only chooses the graph; the owner validates the reference.
        reuse=plan_fields_execution(model,numerics=dict(refine_policy='explicit_convergence',convergence_v={'world':1e-5}),reuse_fields_reference={'fixture':'reference'})
        self.assertEqual(reuse['expected_operation_ids'],['audit_fields'])
        self.assertEqual(reuse['operation_dependencies'],{'audit_fields':[]})
        self.assertTrue(reuse['reuse_requested'])
        for value in (True,0,-1,float('nan')):
            with self.subTest(value=value),self.assertRaises(ValueError):
                plan_fields_execution(model,numerics=dict(refine_policy='explicit_convergence',convergence_v={'world':value}))
        with self.assertRaises(ValueError):plan_fields_execution(model,numerics=dict(refine_policy='vendor_default',convergence_v=1))

    def test_tracing_refuses_changed_operating_identity_before_reuse(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications.tracing_field_binding import bind_rf_tracing_fields
        from msplatform.io.file_identity import canonical_json_sha256
        model=compile_admitted_prepared_model(self.compiled,self.assembly.components_resolved,drive=self.drive,physics=RF_PHYSICS)
        vector=sorted((dict(electrode_id=row['native_targets'][0]['electrode_id'],voltage_v=row['voltage_v']) for row in model.document['native_drive_rows']),key=lambda row:row['electrode_id'])
        identity=dict(schema_version=1,role='simion_static_world_operating_identity',spatial_operator={'fixture':'bound'},voltages=vector)
        identity['identity_sha256']=canonical_json_sha256(identity)
        source=SimpleNamespace(reference={'fixture':'reference'},metadata={'spatial_identity':identity})
        class ReachedReuse(Exception):pass
        with patch('msplatform.adapters.simion.rf_fields.static_world_voltage_vector',return_value=vector,create=True), patch('msplatform.applications.field_admission.require_static_world_reuse',side_effect=ReachedReuse,create=True) as loader:
            wrong=copy.deepcopy(identity);wrong['voltages'][0]['voltage_v']+=1;wrong['identity_sha256']=canonical_json_sha256({key:value for key,value in wrong.items() if key!='identity_sha256'})
            source.metadata['spatial_identity']=wrong
            with self.assertRaisesRegex(ValueError,'workpoint identity'):bind_rf_tracing_fields(None,source=source,model=model,document=model.document)
            loader.assert_not_called()
            source.metadata['spatial_identity']=dict(identity,identity_sha256='0'*64)
            with self.assertRaisesRegex(ValueError,'workpoint identity'):bind_rf_tracing_fields(None,source=source,model=model,document=model.document)
            loader.assert_not_called()
            source.metadata['spatial_identity']=identity
            with self.assertRaises(ReachedReuse):bind_rf_tracing_fields(None,source=source,model=model,document=model.document)
            loader.assert_called_once()

    def _published_projection(self, drive=None):
        from msplatform.adapters.simion.prepared_model import _compile_static_world_published_model
        from msplatform.applications.simion_operations import (
            _seal_neutral_geometry_for_publication, admit_published_neutral_layout,
        )

        sealed = _seal_neutral_geometry_for_publication(self.compiled)
        layout = admit_published_neutral_layout(sealed)
        model = _compile_static_world_published_model(sealed, self.assembly.components_resolved,
            drive=self.drive if drive is None else drive, physics=RF_PHYSICS, canonical_neutral_layout=layout)
        return sealed, layout, model

    def test_public_model_plan_binds_world_assets(self):
        from pathlib import Path
        from msplatform.adapters.simion.native_plans import plan_model_preparation
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        sealed,layout,model=self._published_projection()
        base=Path.cwd()/'world-plan-only'
        seed=dict(path=str(base/'seed.iob'),bytes=STRUCTURAL_SEEDS[1][0],sha256=STRUCTURAL_SEEDS[1][1])
        def rec(name):return dict(path=str(base/name),bytes=1,sha256='a'*64)
        assets={'world':dict(raw_record=rec('world.pa#'),surface_records=[rec('world.pa-surf')],witness_record=rec('world.parquet'))}
        plan=plan_model_preparation(model,geometry_assets=assets,run_directory=base,seed_record=seed,native_path_resource=base/'native.lua',canonical_neutral_layout=layout)
        self.assertEqual([r['operation_id'] for r in plan.operations],['materialize_geometry','build_model','verify_model'])
        self.assertIn('neutral_world_model_iob_build',plan.materializations[str(base/'inputs/geometry_iob.lua')])
        self.assertIn('NEUTRAL_WORLD_MODEL_BUILD=PASS',plan.operations[1]['success_marker'])
        with self.assertRaises(ValueError):plan_model_preparation(model,geometry_assets={},run_directory=base,seed_record=seed,native_path_resource=base/'native.lua',canonical_neutral_layout=layout)

    def test_neutral_geometry_and_model_plan_propagate_surface_state(self):
        from pathlib import Path
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        from msplatform.adapters.simion.native_plans import plan_model_preparation
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        sealed,layout,model=self._published_projection()
        root=Path.cwd()/'neutral-state-plan'
        seed=dict(path=str(root/'seed.iob'),bytes=STRUCTURAL_SEEDS[1][0],sha256=STRUCTURAL_SEEDS[1][1])
        geometry=plan_geometry_build(sealed,run_directory=root,seed_record=seed,native_path_resource=root/'path.lua',canonical_neutral_layout=layout)
        op=geometry.operations[0]
        self.assertTrue(op['optional_surface'].endswith('world.pa-surf'))
        self.assertEqual([Path(x).name for x in op['outputs']],['world.pa#','world_surface.parquet','world_surface_state.json'])
        self.assertIn('surface_state',geometry.materializations[str(root/'inputs/geometry_iob.lua')])
        def record(name):return dict(path=str(root/name),bytes=1,sha256='a'*64)
        empty={'world':dict(raw_record=record('raw.pa#'),surface_records=[],witness_record=record('w.parquet'),state_record=record('state.json'))}
        plan=plan_model_preparation(model,geometry_assets=empty,run_directory=root,seed_record=seed,native_path_resource=root/'path.lua',canonical_neutral_layout=layout)
        self.assertEqual({Path(row['destination']).name for row in plan.input_copies},
                         {'1_instance_seed.iob','world.pa#','world_surface.parquet','world_surface_state.json'})
        self.assertIn('surface_state',plan.materializations[str(root/'inputs/geometry_iob.lua')])
        old={'world':dict(raw_record=record('raw.pa#'),surface_records=[record('raw.pa-surf')],witness_record=record('w.parquet'))}
        plan=plan_model_preparation(model,geometry_assets=old,run_directory=root,seed_record=seed,native_path_resource=root/'path.lua',canonical_neutral_layout=layout)
        self.assertIn('spec.instances[1].surface_state=nil',plan.materializations[str(root/'inputs/geometry_iob.lua')])
        invalid=copy.deepcopy(empty);invalid['world']['surface_records']=[record('a.pa-surf'),record('b.pa-surf')]
        with self.assertRaisesRegex(ValueError,'ambiguous fractional surface'):
            plan_model_preparation(model,geometry_assets=invalid,run_directory=root,seed_record=seed,native_path_resource=root/'path.lua',canonical_neutral_layout=layout)

    def test_static_empty_surface_tracing_plan_binds_proof(self):
        import json, tempfile
        from pathlib import Path
        from unittest.mock import patch
        from types import SimpleNamespace
        from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths, lua_value
        from msplatform.adapters.simion.surface_wire import write_private_surface_wire
        from msplatform.adapters.simion.tracing_workbench import plan_rf_tracing_workbench
        from msplatform.io.manifest_records import file_record
        from msplatform.io.simion_surface_samples import write_surface_samples
        sealed,layout,_=self._published_projection()
        labels=sorted(row['native_id'] for row in self.compiled.frontend_geometry['electrode_mapping'])
        grid=self.compiled.frontend_geometry
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); carrier=root/'world.pa';carrier.write_bytes(b'fixture')
            witness=root/'operating_surface.parquet'
            write_surface_samples(witness, [(1, 1, 1, None, None, None)])
            dims=grid['dimensions'];pitch=grid['pitch_mm']
            state=root/'state.json';state.write_text(json.dumps(dict(schema_version=1,mode='empty',grid=dims,pitch=[pitch]*3,
                scanned_nodes=dims[0]*dims[1]*dims[2],offset_nodes=0)))
            assets={'world':dict(carrier_record=file_record(carrier),witness_record=file_record(witness),state_record=file_record(state))}
            values=[dict(electrode_id=n,voltage_v=0) for n in labels]
            args=dict(carriers=assets,run_directory=root,program='-- test',native_source_rows=[dict()],native_path_resource=root/'native.lua',
                      program_metadata=dict(static_operating_voltages=values))
            with patch('msplatform.adapters.simion.tracing_workbench.render_restart_fly2',return_value='particles{}'):
                plan=plan_rf_tracing_workbench(sealed,canonical_neutral_layout=layout,**args)
            spec=plan.materializations[str(root/'inputs/tracing_iob.lua')]
            self.assertIn('.surface_state=',spec);self.assertIn(str(state).replace('\\','\\\\'),spec)
            self.assertIn('.fractional_surface=',spec)
            self.assertEqual(spec.count('surface_witnesses='), 1)
            self.assertNotIn(lua_value(str(root/'results/world_surface.parquet')),spec)
            private=root/'private'
            private.mkdir()
            wire=write_private_surface_wire(SimpleNamespace(native_work_directory=lambda: private),
                                           assets['world']['witness_record'])
            bound=bind_native_wire_paths(spec,{str(witness): wire},field='surface_witnesses')
            self.assertIn('surface_witnesses='+lua_value(str(wire)),bound)
            self.assertEqual(wire.read_bytes(),b'1,1,1,nil,nil,nil\n')
            with self.assertRaisesRegex(ValueError,'not bound'):
                bind_native_wire_paths(spec,{},field='surface_witnesses')
            state.write_text('tampered')
            with self.assertRaises((ValueError,AssertionError)):
                plan_rf_tracing_workbench(sealed,canonical_neutral_layout=layout,**args)

    def test_original_birth_tracing_plan_and_program(self):
        from pathlib import Path
        from tests.contracts.test_simion_rf_tracing import rf_tracing_case
        from msplatform.applications.simion_tracing_plan import plan_tracing_execution
        from msplatform.adapters.simion.rf_tracing_program import render_rf_controls
        _,rf_model,packet,clocks,policy,numerics=rf_tracing_case()
        drive=copy.deepcopy(self.drive);drive['clock']=rf_model.document['drive']['clock'];drive['clock']['phase_reference_instrument_time_us']=12.5
        sealed,layout,model=self._published_projection(drive)
        for row in packet['rows']:row['frame_id']='toy_local'
        for row in packet['mother']['records'].values():row['frame_id']='toy_local'
        numerics.pop('rf_steps_per_period')
        plan=plan_tracing_execution(model,particles=packet,clock_records=clocks,propagation=policy,observations=dict(plane_observations=[]),numerics=numerics)
        self.assertEqual([row['particle_id'] for row in plan['rows']],[7,91])
        self.assertEqual(plan['flight']['tracing_kind'],'static_world')
        from unittest.mock import patch
        from msplatform.applications.tracing_recovery import tracing_applicability
        original_read = Path.read_bytes
        identity = tracing_applicability(plan)
        package = Path(__file__).resolve().parents[2] / 'src/msplatform'
        for relative, affected in (('applications/tracing_field_binding.py', True),
                                   ('applications/ip_hs1_admission.py', False)):
            selected_path = (package / relative).resolve()
            def changed_read(path):
                body = original_read(path)
                return body + b'\n# binding source mutation\n' if path.resolve() == selected_path else body
            with patch.object(Path, 'read_bytes', changed_read):
                self.assertEqual(identity != tracing_applicability(plan), affected)
        on_face=copy.deepcopy(packet);on_face['rows'][0]['position_x_mm']=-5
        on_face['mother']['records'][7]['position_x_mm']=-5
        face_plan=plan_tracing_execution(model,particles=on_face,clock_records=clocks,propagation=policy,observations=dict(plane_observations=[]),numerics=numerics)
        self.assertEqual(face_plan['rows'][0]['position_x_mm'],-5)
        outside=copy.deepcopy(packet);outside['rows'][0]['position_x_mm']=-5.01
        outside['mother']['records'][7]['position_x_mm']=-5.01
        with self.assertRaisesRegex(ValueError,'outside the explicit field domain'):
            plan_tracing_execution(model,particles=outside,clock_records=clocks,propagation=policy,observations=dict(plane_observations=[]),numerics=numerics)
        controls=render_rf_controls(model,plan,assets={},native_sources={})
        state_asset=dict(carrier_record={'path':'world.pa'},witness_record={'path':'witness.csv'},state_record={'path':'state.json'})
        state_controls=render_rf_controls(model,plan,assets={'world':state_asset},native_sources={})
        self.assertEqual(state_controls['immutable_input_records'],list(state_asset.values()))
        present_asset=dict(state_asset,surface_record={'path':'world.pa-surf'})
        present_controls=render_rf_controls(model,plan,assets={'world':present_asset},native_sources={})
        self.assertEqual({r['path'] for r in present_controls['immutable_input_records']},
                         {'world.pa','witness.csv','state.json','world.pa-surf'})
        program=controls['program']
        self.assertIn('world',program);self.assertIn('1.25',program);self.assertIn('12.5',program)
        from msplatform.adapters.simion.tracing_workbench import plan_rf_tracing_workbench
        base=Path.cwd()/'static-tracing-plan-only'
        carrier=dict(path=str(base/'world.pa'))
        assets={'world':dict(carrier_record=carrier,surface_record=dict(path=str(base/'world.pa-surf')),witness_record=dict(path=str(base/'witness.csv')))}
        workbench=plan_rf_tracing_workbench(sealed,canonical_neutral_layout=layout,carriers=assets,run_directory=base,program=program,native_source_rows=plan['native_source_rows'],native_path_resource=base/'native.lua',program_metadata=controls['build_metadata'])
        spec=workbench.materializations[str(base/'inputs/tracing_iob.lua')]
        self.assertIn('static_world_tracing_iob',spec);self.assertIn('world.pa',spec);self.assertIn('operating_voltages',spec)
        self.assertEqual(workbench.operations[0]['success_marker'],'STATIC_WORLD_TRACING_IOB=PASS')
        with self.assertRaises(ValueError):plan_rf_tracing_workbench(sealed,canonical_neutral_layout=layout,carriers={},run_directory=base,program=program,native_source_rows=plan['native_source_rows'],native_path_resource=base/'native.lua')
        import subprocess, tempfile
        from tests.contracts.test_simion_prepared_model import LUA as lua
        if not lua.is_file(): self.skipTest('verified Lua interpreter unavailable')
        ids={(r['instance_id'],r['electrode_group_id']):r['native_id'] for r in self.compiled.frontend_geometry['electrode_mapping']}
        self.assertEqual(controls['build_metadata']['static_operating_voltages'],sorted([dict(electrode_id=ids[('first','body')],voltage_v=1.25),dict(electrode_id=ids[('second','body')],voltage_v=0.)],key=lambda row:row['electrode_id']))
        script="simion={workbench_program=function() segment={} end};ion_number=1;ion_instance=1;ion_time_of_flight=0;adj_elect={}\n"+program+"\nassert(segment.fast_adjust==nil);assert(next(adj_elect)==nil);print('STATIC_VALUES_PASS')\n"
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'static.lua';path.write_text(script,encoding='utf-8')
            child=subprocess.run([str(lua),str(path)],cwd=directory,capture_output=True,text=True,timeout=30)
            self.assertEqual(child.returncode,0,child.stderr);self.assertIn('STATIC_VALUES_PASS',child.stdout)
            coverage="simion={workbench_program=function() segment={} end};ion_number=1;ion_instance=1;ion_time_of_flight=0;ion_px_mm=0;ion_py_mm=0;ion_pz_mm=0;ion_vx_mm=1;ion_vy_mm=1;ion_vz_mm=1;ion_mass=100;ion_charge=1;ion_splat=0;adj_elect={};sim_grouped=1\n"+program+"\nsegment.initialize_run();ion_instance=0;local ok,msg=pcall(segment.initialize);assert(not ok and msg:find('STATIC_WORLD_FIELD_COVERAGE_MISSING') and msg:find('slot=0'));ion_instance=1;segment.initialize();ion_px_mm=-5;segment.other_actions();local original=segment.fast_adjust;ion_instance=0;ok,msg=pcall(segment.other_actions);assert(not ok and msg:find('STATIC_WORLD_FIELD_COVERAGE_MISSING') and msg:find('particle=7') and msg:find('slot=0'));assert(segment.fast_adjust==original);ion_instance=1;ion_px_mm=21;ok,msg=pcall(segment.terminate);assert(not ok and msg:find('STATIC_WORLD_FIELD_COVERAGE_MISSING') and msg:find('x_mm=21'));print('COVERAGE_PASS')\n"
            path.write_text(coverage,encoding='utf-8');child=subprocess.run([str(lua),str(path)],cwd=directory,capture_output=True,text=True,timeout=30)
            self.assertEqual(child.returncode,0,child.stderr);self.assertIn('COVERAGE_PASS',child.stdout)
        import json
        from msplatform.applications.simion_tracing_execution import collect_tracing_logs
        lines=['RF_DYNAMICS_V1: {"grouped":1,"repulsion":"none","relativity":0,"segment_global":1}']
        for ion,state in enumerate(plan['rows'],1):
            row=dict(event='source_release',reason='none',particle_id=state['particle_id'],ion=ion,instrument_time_us=state['instrument_time_us'],mass_amu=state['mass_amu'],charge_state=state['charge_state'],instance=1)
            row.update({axis+'_mm':state['position_'+axis+'_mm'] for axis in 'xyz'})
            row.update({'v'+axis+'_mm_per_us':state['velocity_'+axis+'_m_s']/1000 for axis in 'xyz'})
            lines.append('RF_NATIVE_STATE_V1: '+json.dumps(row))
            lines.append('RF_NATIVE_STATE_V1: '+json.dumps(dict(row,event='terminal',reason='unknown',instrument_time_us=2.)))
        lines.append('status,Fly completed. 2 splats')
        with tempfile.TemporaryDirectory() as directory:
            log=Path(directory)/'inert.log';log.write_text('\n'.join(lines)+'\n')
            result=collect_tracing_logs([log],source_rows={r['particle_id']:r for r in plan['rows']},source_provenance=plan['source_provenance'],flight=plan['flight'],batches=[dict(source_row_range=[1,2],expected_particle_ids=[7,91],build_metadata=controls['build_metadata'])])
            self.assertEqual([row['particle_id'] for row in result['native_terminals']],[7,91])
            self.assertEqual(result['original_mother']['mother_records'],plan['source_provenance']['mother_records'])
        wrong_scope=copy.deepcopy(policy);wrong_scope['scope']='segmented_upstream'
        with self.assertRaises(ValueError):plan_tracing_execution(model,particles=packet,clock_records=clocks,propagation=wrong_scope,observations=dict(plane_observations=[]),numerics=numerics)
        policy=copy.deepcopy(policy);policy['dynamics']['collisions']='hs1'
        with self.assertRaises(ValueError):plan_tracing_execution(model,particles=packet,clock_records=clocks,propagation=policy,observations=dict(plane_observations=[]),numerics=numerics)
