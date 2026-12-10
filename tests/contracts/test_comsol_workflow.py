"""Pure COMSOL workflow compilation; no native qualification."""
import copy
from inspect import getsourcefile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from msplatform import assembly, components
from msplatform.particle_release import sample_release
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.comsol_tracing import build_geometry, compile_trace_requirements, run_comsol_stages


class ComsolWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[2] / 'src/msplatform/examples/oa_split_tof_comsol_small_v1.json'
        cls.inputs = read_trace_author(path).to_dict()
        cls.instrument = assembly.assemble(cls.inputs['composition'], {k: components.resolve_component(v) for k, v in cls.inputs['component_requests'].items()})
        cls.particles = sample_release(cls.inputs['resolved_release'])

    def recipe(self):
        return copy.deepcopy(self.inputs)

    def test_geometry_stage_binds_the_adapter_source(self):
        from msplatform.adapters.comsol import geometry_execution

        artifact, store = object(), object()
        context = SimpleNamespace(tools={})
        policy = {'limits': {'transient_run_directory_bytes': 1024}, 'artifact_retention': {}}

        def check_stage(_context, *, action, action_record, **_kwargs):
            self.assertIs(action.func, geometry_execution.execute_geometry)
            self.assertEqual(Path(action_record['path']), Path(getsourcefile(action.func)).resolve())
            return {'manifest': {}}

        geometry = compile_trace_requirements(self.recipe(), self.instrument, self.particles)['geometry']
        with patch('msplatform.adapters.comsol.tool_paths.comsol_tool_paths', return_value={}), \
             patch('msplatform.applications.comsol_tracing.read_stage_policy', return_value=(policy, {})), \
             patch('msplatform.applications.comsol_tracing.run_managed_stage', side_effect=check_stage), \
             patch('msplatform.applications.comsol_tracing.open_artifact', return_value=artifact):
            self.assertIs(build_geometry(self.instrument, context=context, artifact_store=store, **geometry), artifact)

    def test_original_voltage_groups_and_source_frame(self):
        result = compile_trace_requirements(self.recipe(), self.instrument, self.particles)
        off = {(r['instance_id'], r['electrode_group_id']): r['voltage_v'] for r in result['requests']['off']['group_voltages']}
        on = {(r['instance_id'], r['electrode_group_id']): r['voltage_v'] for r in result['requests']['on']['group_voltages']}
        self.assertEqual(off['oa', 'repeller'], 0.0)
        self.assertEqual(on['oa', 'repeller'], 2140.0)
        self.assertEqual(off['tof', 'reflectron_backplate'], on['tof', 'reflectron_backplate'])
        self.assertEqual(len(off), 43)
        self.assertEqual(len(result['source']['rows']), 3)
        self.assertEqual(result['source']['rows'][0]['frame_id'], 'oatof_global')
        self.assertEqual(result['source']['rows'][0]['position_x_mm'], self.particles.rows[0]['position_x_mm'])

    def test_workflow_claims_both_basis_products_without_second_solve(self):
        manifest = {'sha256': 'shared'}
        background = SimpleNamespace(reference={'manifest': manifest, 'product_id': 'background'})
        active = SimpleNamespace(reference={'manifest': manifest, 'product_id': 'on'})
        expected = SimpleNamespace(reference={'manifest': {'sha256': 'trajectory'}, 'product_id': 'trajectory'})
        geometry, model = object(), object()
        artifact_by_stage = {'geometry': geometry, 'model': model, 'basis': background, 'basis_on': active, 'trace': expected}
        called = []
        def cache(name, key, kind, produce):
            called.append(name)
            # Exercise the live geometry miss dispatch; subsequent stages are cached fixtures.
            selected = produce() if name == 'geometry' else artifact_by_stage[name]
            return selected, {'asset_id': name}
        compiled = compile_trace_requirements(self.recipe(), self.instrument, self.particles)
        plan = {'background': {'projection': compiled['projection'], 'request': compiled['requests']['off']},
                'on': {'projection': compiled['projection'], 'request': compiled['requests']['on']}}
        context = object()
        with patch('msplatform.applications.comsol_tracing.build_geometry', return_value=geometry) as build, \
             patch('msplatform.adapters.comsol.assembly_particle_tracing.prepare_basis_model') as solve, \
             patch('msplatform.adapters.comsol.assembly_particle_tracing.prepare_assembly_pulse', return_value=plan):
            trajectory, receipts = run_comsol_stages(self.recipe(), self.instrument, self.particles,
                context=context, invoke=lambda f: f(), stage_cache=cache,
                implementation={'version': 'test'}, epoch_record={'sha256': 'epoch'})
        self.assertIs(trajectory, expected)
        self.assertEqual(called, ['geometry', 'model', 'basis', 'basis_on', 'trace'])
        self.assertEqual(receipts['basis_on']['asset_id'], 'basis_on')
        build.assert_called_once_with(self.instrument, context=context, **compiled['geometry'])
        solve.assert_not_called()

    def test_explicit_basis_reference_skips_solve_and_rejects_wrong_science(self):
        manifest = {'sha256': 'shared'}
        reference = {'manifest': manifest, 'product_id': 'background'}
        background = SimpleNamespace(reference=reference)
        active = SimpleNamespace(reference={'manifest': manifest, 'product_id': 'on'})
        trajectory = object()
        by_stage = {'basis_reference': background, 'basis_on_reference': active, 'trace': trajectory}
        called = []
        def cache(name, key, kind, produce):
            called.append(name)
            return by_stage[name], {'asset_id': name}
        recipe = self.recipe(); recipe['field_source']['reference'] = {'reference': reference, 'snapshot': {}}
        compiled = compile_trace_requirements(recipe, self.instrument, self.particles)
        plan = {'background': {'projection': compiled['projection'], 'request': compiled['requests']['off']},
                'on': {'projection': compiled['projection'], 'request': compiled['requests']['on']}}
        with patch('msplatform.adapters.comsol.assembly_particle_tracing.prepare_assembly_pulse', return_value=plan), \
             patch('msplatform.adapters.comsol.assembly_particle_tracing.prepare_basis_model') as solve:
            result, receipts = run_comsol_stages(recipe, self.instrument, self.particles, context=object(),
                invoke=lambda f: f(), stage_cache=cache, implementation={'version': 'a'}, epoch_record={'sha256': 'epoch'})
            self.assertIs(result, trajectory)
            self.assertEqual(called, ['basis_reference', 'basis_on_reference', 'trace'])
            self.assertEqual(receipts['basis']['execution_kind'], 'explicit_reference_validation')
            solve.assert_not_called()
            plan['on']['request'] = dict(plan['on']['request'], relative_permittivity=2)
            with self.assertRaisesRegex(ValueError, 'differ from the frozen trace input'):
                run_comsol_stages(recipe, self.instrument, self.particles, context=object(),
                    invoke=lambda f: f(), stage_cache=cache, implementation={'version': 'b'}, epoch_record={'sha256': 'epoch'})

    def test_rejects_inexact_native_particle_ids_before_any_stage(self):
        particles = self.particles.to_dict()
        particles['rows'][0]['particle_id'] = 2**53 + 1
        altered = SimpleNamespace(to_dict=lambda: particles)
        with self.assertRaisesRegex(ValueError, 'particle IDs'):
            compile_trace_requirements(self.recipe(), self.instrument, altered)

    def test_zero_normal_input_rejects_saved_fixed_potential_basis_before_trace(self):
        legacy = compile_trace_requirements(self.recipe(), self.instrument, self.particles)
        request = self.recipe()
        geometry = request['numerics']['geometry']
        fields = request['numerics']['fields']
        box = geometry.pop('outer_box_mm')
        fields.pop('exterior')
        request['physics'].pop('boundary_policy')
        request['physics']['field_domain'] = dict(schema_version=1, role='finite_electrostatic_domain',
            frame_id=request['composition']['assembly_frame_id'], outer_box_mm=box,
            relative_permittivity=fields.pop('relative_permittivity'),
            exterior=dict(kind='zero_normal_displacement', surface='all_outer_faces', normal_displacement_c_m2=0))
        manifest = {'sha256': 'shared'}
        reference = {'manifest': manifest, 'product_id': 'background'}
        request['field_source']['reference'] = {'reference': reference, 'snapshot': {}}
        phases = []

        def claim(name, key, kind, produce):
            phases.append(name)
            product = 'background' if name == 'basis_reference' else 'on'
            return SimpleNamespace(reference={'manifest': manifest, 'product_id': product}), {}

        plan = {key:{'projection':legacy['projection'], 'request':legacy['requests'][state]}
                for key,state in [('background','off'), ('on','on')]}
        with patch('msplatform.adapters.comsol.assembly_particle_tracing.prepare_assembly_pulse', return_value=plan):
            with self.assertRaisesRegex(ValueError, 'differ from the frozen trace input'):
                run_comsol_stages(request, self.instrument, self.particles, context=object(),
                    invoke=lambda evaluate: evaluate(), stage_cache=claim, implementation={}, epoch_record={})
        self.assertEqual(phases, ['basis_reference', 'basis_on_reference'])

    def test_rejects_unsupported_pulse_and_boundary(self):
        for mutation in ('boundary', 'pulse', 'horizon', 'bad_group', 'missing_tolerances'):
            recipe = self.recipe()
            inputs = recipe
            if mutation == 'boundary': inputs['physics']['boundary_policy'] = 'native_zero_neumann'
            elif mutation == 'pulse': inputs['drive']['pulse']['mode'] = 'held_off'
            elif mutation == 'horizon': recipe['recording']['observation_times_us'][-1] = 99.0
            elif mutation == 'bad_group': inputs['drive']['groups']['oa']['repeller']['off_voltage_v'] = 1.0
            else: del inputs['numerics']['tracing']['birth_validation']['position_atol_m']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                compile_trace_requirements(recipe, self.instrument, self.particles)
