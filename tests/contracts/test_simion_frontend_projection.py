"""Frontend physical selection, native slot projection and recorded-format refusal."""
from __future__ import annotations
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

import copy
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.simion.frontend import frontend_electrode_maps, read_recorded_frontend_electrode_maps
from msplatform.adapters.simion.geometry_compiler import compile_geometry
from msplatform.adapters.simion.prepared_model import compile_prepared_model
from msplatform.adapters.simion.native_plans import plan_solve_fields
from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances, validate_frontend_binding_coverage
from tests.contracts.test_simion_geometry_compiler import compiler_inputs
from tests.contracts.test_support.legacy_plan5_geometry import load_legacy_geometry
from tests.assembly.single_reflection.test_support.legacy_transport import load_transport_case


class FrontendProjectionTests(unittest.TestCase):
    def current_geometry(self):
        with tempfile.TemporaryDirectory() as directory:
            assembly, numerics, _ = compiler_inputs(Path(directory))
            return compile_geometry(admit_split_geometry_facts(assembly), numerics=numerics).frontend_geometry

    def recorded_maps(self, geometry):
        # Exact frozen witness facts, not selection through the current Assembly API.
        plan = geometry['composition_plan']
        self.assertEqual(plan['schema_version'], 5)
        self.assertEqual({name: row['project_id'] for name, row in plan['components'].items()},
                         {'multipole': 'rf_multipole_ion_optics',
                          'oatof': 'single_reflection_oa_tof_mass_analyzer'})
        multipoles, downstream = ('multipole',), 'oatof'
        scope = validate_frontend_binding_coverage(geometry['composition_plan'],
            geometry['frontend_field_domain'], geometry['backend_electrode_bindings'], multipoles, downstream)
        return read_recorded_frontend_electrode_maps(geometry, multipole_instance_ids=multipoles,
            accelerator_instance_id=downstream, electrode_group_scope=scope)

    def test_current_physical_scope_and_native_maps_preserve_the_compiled_groups(self):
        geometry = self.current_geometry()
        original = copy.deepcopy(geometry)
        rf, oa, tof = split_frontend_instances(geometry['composition_plan'])
        self.assertEqual((rf, oa, tof), (('multipole',), 'oa', 'tof'))
        mappings, accelerator = frontend_electrode_maps(geometry)
        self.assertEqual(mappings, {name: geometry['electrode_bindings'][name] for name in rf})
        groups = geometry['electrode_bindings'][oa]
        self.assertEqual(accelerator['grounded_shield_id'], groups['grounded_shield'])
        self.assertEqual(accelerator['accelerator_repeller_id'], groups['repeller'])
        self.assertEqual(accelerator['accelerator_ring_ids'],
                         [groups[name] for name in sorted(groups) if name.startswith('ring_')])
        self.assertEqual(geometry, original)

    def test_original_recorded_groups_are_explicit_metadata_reads(self):
        case = load_transport_case('iob_octupole')
        geometry = case['geometry']
        original = copy.deepcopy(case)
        rf, slots = self.recorded_maps(geometry)
        self.assertEqual(rf, {'multipole': geometry['electrode_bindings']['multipole']})
        self.assertEqual(slots['grounded_shield_id'], 11)
        self.assertEqual(slots['accelerator_repeller_id'], 12)
        self.assertEqual(slots['accelerator_ring_ids'], list(range(20, 40)))
        with self.assertRaisesRegex(ValueError, 'requires independent OA'):
            frontend_electrode_maps(geometry)
        with self.assertRaisesRegex(ValueError, 'exact admitted electrode group scope'):
            read_recorded_frontend_electrode_maps(geometry,
                multipole_instance_ids=('multipole',), accelerator_instance_id='oatof')
        self.assertEqual(case, original)

    def test_bad_native_maps_and_wrong_physical_scope_are_rejected(self):
        geometry = self.current_geometry()
        bad = copy.deepcopy(geometry)
        bad['electrode_bindings']['oa']['repeller'] = bad['electrode_bindings']['oa']['grounded_shield']
        with self.assertRaisesRegex(ValueError, 'distinct valid solver electrode IDs'):
            frontend_electrode_maps(bad)
        plan = copy.deepcopy(geometry['composition_plan'])
        plan['components']['tof']['component_id'] = 'unsupported'
        with self.assertRaisesRegex(ValueError, 'unsupported split native component'):
            split_frontend_instances(plan)
        plan = copy.deepcopy(geometry['composition_plan'])
        plan['schema_version'] = True
        with self.assertRaisesRegex(ValueError, 'composition plan9'):
            split_frontend_instances(plan)

    def test_recorded_binding_and_provider_domain_mutations_fail_closed(self):
        case = load_transport_case('iob_octupole')
        geometry = copy.deepcopy(case['geometry'])
        geometry['backend_electrode_bindings']['bindings'][0]['native_electrode_id'] += 100
        with self.assertRaisesRegex(ValueError, 'native maps differ'):
            self.recorded_maps(geometry)
        geometry = copy.deepcopy(case['geometry'])
        geometry['frontend_field_domain']['domain_id'] = 'different'
        with self.assertRaisesRegex(ValueError, 'field domain differs'):
            self.recorded_maps(geometry)
        geometry = copy.deepcopy(case['geometry'])
        geometry['accelerator_electrodes'] = {}
        with self.assertRaisesRegex(ValueError, 'legacy mapping aliases'):
            self.recorded_maps(geometry)

    def test_readable_recorded_geometry_cannot_become_a_new_prepared_model(self):
        assembly, _, compiled = load_legacy_geometry()
        self.recorded_maps(compiled.frontend_geometry)
        with self.assertRaisesRegex(ValueError, 'requires independent OA'):
            frontend_electrode_maps(compiled.frontend_geometry)
        with self.assertRaisesRegex(ValueError, 'requires a current prepared model'):
            plan_solve_fields(compiled, numerics={})
        with self.assertRaisesRegex(ValueError, 'legacy composite prepared-model production is retired'):
            compile_prepared_model(compiled, assembly['components_resolved'], drive={}, physics={})
