"""Current assembly identity and exact historical-plan boundaries."""
import copy
import unittest
from msplatform.assembly.resolve_assembly import (_layout_facts, compile_assembly_layout,
    read_historical_assembly_plan)
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.contracts.machine_contracts import ContractError
from tests.assembly.test_resolve_assembly import direct_fixture


def current_fixture():
    composition, components = direct_fixture()
    composition['schema_version'] = 5
    composition['assembly_definition_id'] = composition.pop('integration_id')
    composition['containments'] = []
    for row in composition['instances']:
        row['component_id'] = row.pop('project_id')
    for item in components.values():
        item['schema_version'] = 5
        item['component_id'] = item.pop('project_id')
        item['component_electrodes'] = [{'electrode_group_id': 'rod', 'role': 'rod'}]
    return composition, components


class AssemblyIdentityTests(unittest.TestCase):
    def test_current_identity_and_historical_plan(self):
        old, old_components = direct_fixture()
        historical = _layout_facts(old, old_components, enclosure_layout=False, historical=True)
        historical.update(schema_version=7, composition=copy.deepcopy(old))
        self.assertEqual(read_historical_assembly_plan(historical), historical)
        with self.assertRaises(ContractError):
            validate_composition_plan_contract(historical)
        with self.assertRaises(ContractError):
            compile_assembly_layout(old, old_components)
        corrupted = copy.deepcopy(historical)
        corrupted['connection_checks'][0]['gap_mm'] += 1
        with self.assertRaises(ContractError):
            read_historical_assembly_plan(corrupted)
        composition, components = current_fixture()
        plan = compile_assembly_layout(composition, components)
        self.assertEqual((plan['schema_version'], plan['role']), (9, 'assembly_composition_plan'))
        self.assertEqual(plan['assembly_definition_id'], composition['assembly_definition_id'])
        self.assertNotIn('integration_id', plan)
        self.assertEqual(plan['connection_checks'][0]['gap_mm'], historical['connection_checks'][0]['gap_mm'])
        components['guide']['component_id'] = 'another_component'
        with self.assertRaises(ContractError):
            compile_assembly_layout(composition, components)

    def test_noncoaxial_open_connection_keeps_gap_and_default_alignment(self):
        composition, components = current_fixture()
        composition['instances'][0]['transform']['translation_mm'][0] = -2.01970489258953
        edge = composition['connections'][0]
        with self.assertRaisesRegex(ContractError, 'gap or alignment'):
            compile_assembly_layout(composition, components)
        edge['transverse_offset_mm'] = [2.01970489258953, 0, 0]
        plan = compile_assembly_layout(composition, components)
        self.assertEqual(plan['connection_checks'][0]['gap_mm'], edge['gap_mm'])
        validate_composition_plan_contract(plan)
        edge['transverse_offset_mm'] = [2.01970489258953, .1, 0]
        with self.assertRaisesRegex(ContractError, 'transverse offset'):
            compile_assembly_layout(composition, components)
        edge['transverse_offset_mm'] = [2, 0, 0]
        with self.assertRaisesRegex(ContractError, 'gap or alignment'):
            compile_assembly_layout(composition, components)

    def test_actual_split_assemblies_admit_real_component_facts(self):
        from msplatform import assembly, components, examples
        from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        for name, expected in (
            ('oa_split_tof_native_small_v1', ((), 'oa', 'tof')),
            ('rf_split_oatof_native_small_v1', (('multipole',), 'oa', 'tof')),
        ):
            with self.subTest(name=name):
                document = examples.load_example_document(name)
                parts = {key: components.resolve_component(value)
                         for key, value in document['component_requests'].items()}
                actual = assembly.assemble(document['composition'], parts)
                plan = actual.composition_plan
                self.assertEqual(split_frontend_instances(plan), expected)
                self.assertIsNotNone(admit_split_geometry_facts(actual))
                bad = copy.deepcopy(plan)
                bad['components']['tof']['component_id'] = 'another_component'
                with self.assertRaises((ValueError, ContractError)):
                    admit_split_geometry_facts({'composition_plan': bad,
                                                'components_resolved': actual.components_resolved})
                bad = copy.deepcopy(plan)
                bad['schema_version'] = 8
                with self.assertRaises(ValueError):
                    split_frontend_instances(bad)

    def test_real_detector_uses_component_identity_and_frozen_pose(self):
        from msplatform import assembly, components, examples
        from msplatform.assembly.resolve_assembly import assembly_geometry_members
        from msplatform.assembly.detector_surface import resolve_detector_surface
        document = examples.load_example_document('oa_split_tof_native_small_v1')
        parts = {key: components.resolve_component(value)
                 for key, value in document['component_requests'].items()}
        actual = assembly.assemble(document['composition'], parts)
        snapshot = dict(composition_plan=actual.composition_plan,
                        components_resolved=actual.components_resolved,
                        components_source=actual.components_source)
        members = assembly_geometry_members(snapshot)
        face = resolve_detector_surface(actual, members)
        self.assertEqual((face['instance_id'], face['member_id']), ('tof', 'detector'))
        self.assertEqual(face['radius_mm'], 40.0)
        bad = copy.deepcopy(list(members))
        detector = next(row for row in bad if row['instance_id'] == 'tof' and row['member_id'] == 'detector')
        detector['transform']['translation_mm'][0] += 1
        with self.assertRaises(ValueError):
            resolve_detector_surface(actual, bad)

    def test_current_ip_mr_connection_retains_explicit_ports_and_transform(self):
        from msplatform import assembly, components
        from msplatform.assembly.ip_mr_connection import resolve_ip_mr_connection, resolve_ip_mr_transform
        from tests.contracts.test_ip_mr_model import current_fixture

        fixture = current_fixture()
        parts = {name: components.resolve_component(request)
                 for name, request in fixture['component_requests'].items()}
        instrument = assembly.assemble(fixture['composition'], parts)
        plan = instrument.composition_plan
        edge = resolve_ip_mr_connection(plan)
        self.assertEqual((edge['upstream']['instance_id'], edge['downstream']['instance_id']),
                         ('ion_processor', 'mrtof'))
        actual = resolve_ip_mr_transform(plan, edge)
        self.assertEqual(actual.rotation, ((0, 0, -1), (1, 0, 0), (0, -1, 0)))
        changed = copy.deepcopy(plan)
        changed['composition']['instances'][0]['component_id'] = 'another_component'
        with self.assertRaises(ValueError):
            resolve_ip_mr_connection(changed)
        changed = copy.deepcopy(plan)
        changed['schema_version'] = 8
        with self.assertRaises(ValueError):
            resolve_ip_mr_connection(changed)

    def test_ip_mr_projection_preserves_schedule_and_rejects_bad_component(self):
        from msplatform.assembly.ip_mr_scalar_basis import project_ip_mr_basis_vectors
        plan = {'scope': {'instance_ids': ['ip', 'mr']}, 'components': {
            'ip': {'component_id': 'ion_processor'}, 'mr': {'component_id': 'multi_reflection_tof'}}}
        groups = [dict(instance_id='ip', electrode_group_id=f'e{i}') for i in range(1, 16)]
        groups.append(dict(instance_id='mr', electrode_group_id='mirror'))
        rows = [dict(instance_id='ip', electrode_group_id=f'e{i}', kind='ip_schedule', schedule_index=i)
                for i in range(1, 16)]
        rows.append(dict(instance_id='mr', electrode_group_id='mirror', kind='static', voltage_v=12.5))
        result = project_ip_mr_basis_vectors(plan, rows, groups)
        self.assertEqual(len(result['ip_unit_volt']), 15)
        self.assertEqual(result['carrier']['group_voltages'][-1]['voltage_v'], 12.5)
        self.assertEqual([x['schedule_index'] for x in result['ip_unit_volt']], list(range(1, 16)))
        plan['components']['ip']['component_id'] = 'another_component'
        with self.assertRaises(ValueError):
            project_ip_mr_basis_vectors(plan, rows, groups)

    def test_enclosure_and_historical_v8(self):
        from tests.assembly.test_containment_layout import enclosure_fixture
        old, old_components = enclosure_fixture()
        old['schema_version'] = 4
        old['role'] = 'assembly_composition'
        old.pop('recipe_id', None)
        historical = _layout_facts(old, old_components, enclosure_layout=True, historical=True)
        historical.update(schema_version=8, composition=copy.deepcopy(old))
        self.assertEqual(read_historical_assembly_plan(historical), historical)
        bad = copy.deepcopy(historical)
        bad['containment_checks'][0]['contained_corners_in_container_mm'][0][0] += 1
        with self.assertRaises(ContractError):
            read_historical_assembly_plan(bad)
        old['schema_version'] = 5
        old['assembly_definition_id'] = old.pop('integration_id')
        for row in old['instances']:
            row['component_id'] = row.pop('project_id')
        for item in old_components.values():
            item['schema_version'] = 5
            item['component_id'] = item.pop('project_id')
        current = compile_assembly_layout(old, old_components)
        self.assertEqual(current['containment_checks'], historical['containment_checks'])
        del old_components['inner']['material_bounds_mm']
        del old_components['inner']['vacuum_domains']
        with self.assertRaises(ContractError):
            compile_assembly_layout(old, old_components)

    def test_disconnected_and_overlap_and_unverified_mixed_containment(self):
        composition, components = current_fixture()
        composition['connections'] = []
        self.assertEqual(compile_assembly_layout(composition, components)['connection_checks'], [])
        composition, components = current_fixture()
        composition['connections'][0]['coupling_mode'] = 'field_overlap'
        self.assertEqual(len(compile_assembly_layout(composition, components)['connection_checks']), 1)
        composition['containments'] = [{'relation_id': 'inside', 'container_instance_id': 'guide',
            'contained_instance_id': 'oa', 'domain_id': 'vacuum'}]
        with self.assertRaises(ContractError):
            compile_assembly_layout(composition, components)

if __name__ == '__main__':
    unittest.main()
