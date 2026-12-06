"""Real MR provider and local Assembly scope; no native field is assumed."""
from tests.contracts.test_support.ip_mr_requests import current_fixture
import json
from pathlib import Path
import unittest

from msplatform.assembly.factory import assemble
from msplatform.components.catalog import resolve_component
from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.particle_release.authoring import ReleaseRealization

ROOT = Path(__file__).resolve().parents[2]



class MrLocalAssemblyTests(unittest.TestCase):
    def test_selected_mr_keeps_real_geometry_and_declared_boundary(self):
        fixture = current_fixture()
        providers = {key: resolve_component(value) for key, value in fixture['component_requests'].items()}
        assembly = assemble(fixture['composition'], providers, local_scope=dict(instance_ids=['mrtof'],
            research_scope='local MR original-birth field study',
            boundary_assumptions='external field and independent local particle release are explicit'))
        scope = assembly.composition_plan['scope']
        self.assertEqual(scope['instance_ids'], ['mrtof'])
        self.assertEqual(scope['connection_ids'], [])
        self.assertEqual(scope['boundary_connection_ids'], ['ip_to_mr'])
        members = assembly_geometry_members(dict(composition_plan=assembly.composition_plan,
            components_resolved=assembly.components_resolved, components_source=assembly.components_source))
        self.assertEqual(len(members), 24)
        self.assertEqual({member['instance_id'] for member in members}, {'mrtof'})
        self.assertEqual(len({member['electrode_group_id'] for member in members}), 22)
        self.assertTrue(all(member['source_refs'] for member in members))
        # This is an explicitly authored local source, not a measured IP exit.
        request = json.loads((ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.json').read_text(encoding='utf-8'))['release']
        request['source_component_id'] = 'mrtof'
        request['release_spec']['frame_id'] = assembly.composition_plan['components']['mrtof']['local_frame_id']
        release = ReleaseRealization(request)
        self.assertEqual([row['particle_id'] for row in release.rows], [1, 2, 3])
        self.assertTrue(all(row['state_event'] == 'source_birth' and row['source_component_id'] == 'mrtof'
                            and row['target_component_id'] == 'mrtof' and row['parent_particle_id'] is None
                            for row in release.rows))
