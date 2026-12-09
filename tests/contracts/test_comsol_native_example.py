"""COMSOL technical author input compiles without running a native solver."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from msplatform import assembly, components
from msplatform.applications.native_tracing import preflight_native
from msplatform.particle_release import sample_release
from msplatform.particle_release.release import validated_release_constants_version
from msplatform.applications.comsol_tracing import compile_trace_requirements
from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input
from msplatform.physics import CONSTANTS
from msplatform.adapters.comsol.assembly_trace_inputs import compile_comsol_inputs
from msplatform.adapters.comsol.assembly_electrostatic_model import _check_report, validate_request


class ComsolNativeExampleTests(unittest.TestCase):
    def test_center_first_release_uses_shared_generator_authority_in_both_preflights(self):
        examples = Path(__file__).resolve().parents[2] / 'src/msplatform/examples'
        names = ('oa_split_tof_native_small_v1.json', 'oa_split_tof_comsol_small_v1.json')
        rows = []
        with tempfile.TemporaryDirectory() as directory:
            for name in names:
                with self.subTest(author=name):
                    raw = json.loads((examples / name).read_bytes())
                    release = raw['release']['release_spec']
                    center = release['geometry']['center_mm']
                    release['geometry'] = dict(shape='cylinder', center_mm=center, axis='z',
                                               radius_mm=0.25, height_mm=0.25)
                    release['sampling'] = dict(strategy='center_first_halton_cylinder_v1',
                                               kinetic_energy={'center_ev': 5.0, 'full_width_ev': 0.0},
                                               nominal_direction=[0, 0, 1], angular_full_width_deg=0.0)
                    path = Path(directory) / name
                    path.write_text(json.dumps(raw), encoding='utf-8')
                    inputs = read_trace_author(path).to_dict()
                    result = preflight_native(inputs, check_host=False)
                    self.assertTrue(result['implemented'])
                    self.assertFalse(result['native_verified'])
                    batch = sample_release(inputs['resolved_release'])
                    self.assertEqual(batch.rows[0]['position_z_mm'], center[2])
                    self.assertGreater(batch.rows[0]['velocity_z_m_s'], 0.0)
                    rows.append(batch.rows)
                    release['sampling']['constants_id'] = 'unknown_constants_version'
                    path.write_text(json.dumps(raw), encoding='utf-8')
                    with self.assertRaisesRegex(ValueError, 'Halton sampling fields are invalid'):
                        read_trace_author(path)
            self.assertEqual(rows[0], rows[1])
            raw = json.loads((examples / names[1]).read_bytes())
            self.assertEqual(raw['release']['release_spec']['sampling']['constants_id'], CONSTANTS['version'])
            raw['release']['release_spec']['sampling']['constants_id'] = 'unknown_constants_version'
            path = Path(directory) / names[1]
            path.write_text(json.dumps(raw), encoding='utf-8')
            with self.assertRaises(ValueError):
                read_trace_author(path)

    def test_shared_field_domain_drives_both_native_workpoints(self):
        root = Path(__file__).resolve().parents[2] / 'src/msplatform/examples'
        inputs = read_trace_author(root / 'oa_split_tof_comsol_small_v1.json').to_dict()
        instrument = assembly.assemble(inputs['composition'], {k: components.resolve_component(v)
                                                        for k, v in inputs['component_requests'].items()})
        particles = sample_release(inputs['resolved_release'])

        def compile_input(physics, numerics):
            return compile_comsol_inputs(instrument, particles, composition=inputs['composition'],
                drive=inputs['drive'], physics=physics, numerics=numerics,
                release=inputs['resolved_release'], recording=inputs['recording'], species=inputs['species'],
                validated_release_constants_version=validated_release_constants_version)

        legacy = compile_input(inputs['physics'], inputs['numerics'])
        physics = copy.deepcopy(inputs['physics'])
        physics.pop('boundary_policy')
        numerics = copy.deepcopy(inputs['numerics'])
        box = numerics['geometry'].pop('outer_box_mm')
        fields = numerics['fields']
        permittivity = fields.pop('relative_permittivity')
        fields.pop('exterior')
        physics['field_domain'] = {'schema_version': 1, 'role': 'finite_electrostatic_domain',
            'frame_id': instrument.composition_plan['assembly_frame_id'], 'outer_box_mm': box,
            'relative_permittivity': permittivity,
            'exterior': {'kind': 'fixed_potential', 'surface': 'all_outer_faces', 'voltage_v': 0.0}}
        with self.assertRaisesRegex(ValueError, 'unsupported explicit exterior condition'):
            compile_input(physics, numerics)
        self.assertEqual(legacy['requests']['off']['exterior'], {'kind': 'potential', 'voltage_v': 0.0})
        physics['field_domain']['exterior'] = {'kind': 'zero_normal_displacement', 'surface': 'all_outer_faces',
                                                'normal_displacement_c_m2': 0}
        bad = copy.deepcopy(numerics)
        bad['fields']['exterior'] = {'kind': 'potential', 'voltage_v': 0}
        with self.assertRaisesRegex(ValueError, 'legacy boundary'):
            compile_input(physics, bad)
        physics['field_domain']['frame_id'] = 'wrong_frame'
        with self.assertRaisesRegex(ValueError, 'frame'):
            compile_input(physics, numerics)
        physics['field_domain']['frame_id'] = instrument.composition_plan['assembly_frame_id']
        zero = compile_input(physics, numerics)
        for state in ('off', 'on'):
            self.assertEqual(zero['requests'][state]['exterior'],
                             {'kind': 'zero_charge', 'normal_displacement_c_m2': 0.0})
        self.assertEqual(zero['geometry'], legacy['geometry'])
        self.assertEqual(zero['source'], legacy['source'])
        self.assertEqual(zero['drive'], legacy['drive'])
        request = zero['requests']['off']
        self.assertEqual(validate_request(zero['projection'], request), request)
        model = Path('inert_model.mph').resolve()
        report = {'operation': 'build', 'scope': 'assembly_electrostatic_unsolved',
            'group_keys': [r['instance_id'] + '/' + r['electrode_group_id'] for r in request['group_voltages']],
            'group_voltages_v': [r['voltage_v'] for r in request['group_voltages']],
            'relative_permittivity': request['relative_permittivity'], 'exterior_kind': 'zero_charge',
            'exterior_normal_displacement_c_m2': 0, 'mesh': request['mesh'], 'compute_calls': 0,
            'solution_count': 0, 'model_rewritten': True, 'model_path': str(model), 'vacuum_domains': [1],
            'outer_faces': [1], 'group_faces': [[1] for _ in request['group_voltages']]}
        _check_report(report, 'build', zero['projection'], request, model)
        report['exterior_kind'] = 'potential'
        with self.assertRaisesRegex(ValueError, 'report differs'):
            _check_report(report, 'build', zero['projection'], request, model)
        physics['field_domain']['exterior']['normal_displacement_c_m2'] = 1
        with self.assertRaisesRegex(ValueError, 'explicit zero'):
            compile_input(physics, numerics)

    def test_frozen_example_preserves_source_and_compiles_actual_workpoints(self):
        root = Path(__file__).resolve().parents[2] / 'src/msplatform/examples'
        loaded = read_trace_author(root / 'oa_split_tof_comsol_small_v1.json').to_dict()
        self.assertEqual(validate_trace_input(loaded), loaded)
        inputs = loaded
        original = json.loads((root / 'oa_split_tof_native_small_v1.json').read_text(encoding='utf-8'))
        for key in ('component_requests', 'composition', 'drive', 'release'):
            self.assertEqual(inputs[key], original[key])
        instrument = assembly.assemble(inputs['composition'], {k: components.resolve_component(v)
                                                        for k, v in inputs['component_requests'].items()})
        result = compile_comsol_inputs(instrument, sample_release(inputs['resolved_release']),
            composition=inputs['composition'], drive=inputs['drive'], physics=inputs['physics'],
            numerics=inputs['numerics'], release=inputs['resolved_release'],
            recording=inputs['recording'], species=inputs['species'],
            validated_release_constants_version=validated_release_constants_version)
        public = compile_trace_requirements(inputs, instrument, sample_release(inputs['resolved_release']))
        self.assertEqual(json.dumps(public, sort_keys=True), json.dumps(result, sort_keys=True))
        invalid = copy.deepcopy(inputs)
        release = invalid['resolved_release']
        release.get('species_requests', [release])[0]['release_spec']['sampling']['constants_id'] = 'unknown_constants_version'
        with self.assertRaises(ValueError):
            compile_trace_requirements(invalid, instrument, sample_release(inputs['resolved_release']))
        self.assertEqual(len(result['projection']['members']), 45)
        self.assertEqual(len(result['requests']['off']['group_voltages']), 43)
        self.assertEqual(len(result['source']['rows']), 3)
        self.assertEqual(result['geometry']['outer_box_mm'], {'min': [-400, -400, -100], 'max': [400, 400, 920]})
        self.assertEqual(result['observation_times_us'], [0.0, 80.0513730009902, 90.0, 100.0])
        off = {(r['instance_id'], r['electrode_group_id']): r['voltage_v'] for r in result['requests']['off']['group_voltages']}
        on = {(r['instance_id'], r['electrode_group_id']): r['voltage_v'] for r in result['requests']['on']['group_voltages']}
        self.assertEqual((off['oa', 'repeller'], on['oa', 'repeller']), (0.0, 2140.0))
        self.assertEqual(off['tof', 'reflectron_backplate'], on['tof', 'reflectron_backplate'])


if __name__ == '__main__':
    unittest.main()
