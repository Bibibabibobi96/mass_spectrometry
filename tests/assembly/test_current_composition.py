"""Current composition issuance and sealed historical geometry stay distinct."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import unittest

from msplatform import assembly, components
from msplatform.assembly.model import Assembly
from msplatform.assembly.resolve_assembly import (
    compile_assembly_layout, derive_assembly_scope, read_historical_assembly_plan,
)
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.contracts.machine_contracts import ContractError, validate_schema
from msplatform.io.file_identity import canonical_json_sha256
from tests.assembly.test_resolve_assembly import direct_fixture
from tests.assembly.test_containment_layout import enclosure_fixture

ROOT = Path(__file__).parents[2]


def issue_current_author(authored):
    """Issue synthetic current authors without modifying sealed evidence."""
    issued = copy.deepcopy(authored)
    issued['schema_version'] = 5
    issued['role'] = 'assembly_composition'
    issued['assembly_definition_id'] = issued.pop('integration_id')
    issued.pop('recipe_id', None)
    issued.setdefault('containments', [])
    for item in issued['instances']:
        item['component_id'] = item.pop('project_id')
    return issued


def current_interfaces(interfaces):
    result = copy.deepcopy(interfaces)
    for item in result.values():
        item['schema_version'] = 5
        item['component_id'] = item.pop('project_id')
        for electrode in item['component_electrodes']:
            if 'component_electrode_id' in electrode:
                value = electrode.pop('component_electrode_id')
                electrode['electrode_group_id'] = f'group_{value}'
                electrode.pop('electrical_group_id', None)
    return result


class CurrentCompositionTests(unittest.TestCase):
    def test_direct_layout_coordinates_scope_and_physical_digest(self):
        old, interfaces = direct_fixture()
        current = issue_current_author(old)
        interfaces = current_interfaces(interfaces)
        plan = compile_assembly_layout(current, interfaces)
        self.assertEqual(plan['schema_version'], 9)
        self.assertEqual(plan['composition'], current)
        self.assertEqual(plan['scope']['instance_ids'], ['guide', 'oa'])
        self.assertEqual(plan['scope']['connection_ids'], ['guide_to_oa'])
        self.assertEqual(plan['connection_checks'][0]['gap_mm'], 1)
        self.assertNotIn('recipe', plan)
        self.assertNotIn('recipe_id', plan)
        physical = lambda value: {key: value[key] for key in ('instances', 'connections', 'assembly_frame_id')}
        self.assertNotEqual(canonical_json_sha256(physical(old)), canonical_json_sha256(physical(current)))
        self.assertEqual([x['transform'] for x in old['instances']], [x['transform'] for x in current['instances']])
        self.assertEqual(derive_assembly_scope(plan), plan)
        local = derive_assembly_scope(plan, local_scope=dict(instance_ids=['guide'],
            research_scope='local', boundary_assumptions='parent recorded'))
        self.assertEqual(local['scope']['boundary_connection_ids'], ['guide_to_oa'])

    def test_enclosure_facts_and_local_boundary_preserve_actual_geometry(self):
        old, interfaces = enclosure_fixture()
        current = issue_current_author(old)
        interfaces = current_interfaces(interfaces)
        plan = compile_assembly_layout(current, interfaces)
        self.assertEqual(plan['schema_version'], 9)
        self.assertEqual(plan['scope']['containment_ids'], ['inner_in_outer'])
        self.assertEqual({row[0] for row in plan['containment_checks'][0]['contained_corners_in_container_mm']}, {1, 3})
        local = derive_assembly_scope(plan, local_scope=dict(instance_ids=['inner'],
            research_scope='inner', boundary_assumptions='outer recorded'))
        self.assertEqual(local['scope']['boundary_containment_ids'], ['inner_in_outer'])
        disconnected = copy.deepcopy(current)
        disconnected['containments'] = []
        self.assertEqual(compile_assembly_layout(disconnected, interfaces)['containment_checks'], [])

    def test_old_or_mixed_author_and_plan_versions_refuse(self):
        old, interfaces = direct_fixture()
        current = issue_current_author(old)
        interfaces = current_interfaces(interfaces)
        for bad in (old, dict(current, recipe_id='old'), dict(current, role='assembly_recipe'),
                    dict(current, schema_version=4), dict(current, schema_version=True)):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                compile_assembly_layout(bad, interfaces)
        plan = compile_assembly_layout(current, interfaces)
        for bad in (dict(plan, recipe=old), dict(plan, recipe_id='old'), dict(plan, schema_version=5),
                    dict(plan, schema_version=8)):
            with self.subTest(bad=bad), self.assertRaises(ContractError):
                validate_composition_plan_contract(bad)
        handoff = copy.deepcopy(current)
        handoff['connections'][0]['coupling_mode'] = 'state_handoff'
        with self.assertRaises(ContractError):
            compile_assembly_layout(handoff, interfaces)

    def test_current_file_provenance_uses_exact_composition_record(self):
        old, interfaces = direct_fixture()
        plan = compile_assembly_layout(issue_current_author(old), current_interfaces(interfaces))
        record = dict(path='composition.json', sha256='A' * 64)
        plan['input_files'] = dict(composition=record, components=dict(record, path='components.json'))
        validate_composition_plan_contract(plan)
        plan['input_files']['recipe'] = plan['input_files'].pop('composition')
        with self.assertRaises(ContractError):
            validate_composition_plan_contract(plan)

    def test_actual_provider_public_assembly_and_disconnected_geometry(self):
        path = ROOT / 'tests/fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json'
        raw = path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), '98d670d7b3ef8e5d590a6548c8a7f38e01da1e4380b0b719c1ffcd2e1b119d7d')
        witness = json.loads(raw)
        parts = {name: components.resolve_component(request) for name, request in witness['component_requests'].items()}
        current = issue_current_author(witness['recipe'])
        current['connections'] = []
        actual = assembly.assemble(composition=current, components=parts)
        self.assertEqual(actual.composition_plan['schema_version'], 9)
        self.assertEqual(actual.composition_plan['scope']['connection_ids'], [])
        self.assertEqual(actual.components_resolved, {name: part.resolved_design for name, part in parts.items()})
        with self.assertRaises(ContractError):
            assembly.assemble(witness['recipe'], parts)
        bad = actual.composition_plan
        bad['recipe'] = bad.pop('composition')
        with self.assertRaises(ContractError):
            Assembly(bad, parts)
        self.assertEqual(path.read_bytes(), raw)

    def test_exact_historical_plan_stays_read_only_and_refuses_tamper(self):
        path = ROOT / 'docs/history/integrations/frozen_inputs/oa_mr_two_zone_gap30_plan.json'
        raw = path.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest().upper(), '47DFA0FB0721DBC366666517BB837EF75F304EF6909B400010A320C42C17072D')
        historical = json.loads(raw)
        self.assertEqual(read_historical_assembly_plan(historical), historical)
        for bad in (dict(historical, schema_version=1), dict(historical, schema_version=7)):
            with self.assertRaises(ContractError):
                read_historical_assembly_plan(bad)
        tampered = copy.deepcopy(historical)
        tampered['connection_checks'][0]['gap_mm'] += 1
        with self.assertRaises(ContractError):
            read_historical_assembly_plan(tampered)
        with self.assertRaises(ContractError):
            compile_assembly_layout(historical['recipe'], historical['components'])
        with self.assertRaises(ContractError):
            validate_composition_plan_contract(historical)
        self.assertEqual(path.read_bytes(), raw)

    def test_all_current_schemas_are_independently_valid(self):
        old, interfaces = direct_fixture()
        current = issue_current_author(old)
        validate_schema(current, 'assembly_composition_v5.schema.json')
        validate_schema(compile_assembly_layout(current, current_interfaces(interfaces)), 'composition_plan_v9.schema.json')
        old, interfaces = enclosure_fixture()
        current = issue_current_author(old)
        validate_schema(current, 'assembly_composition_v5.schema.json')
        validate_schema(compile_assembly_layout(current, current_interfaces(interfaces)), 'composition_plan_v9.schema.json')


if __name__ == '__main__':
    unittest.main()
