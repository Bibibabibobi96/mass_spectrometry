"""Current recipe authoring vs exact read-only geometric-layout evidence."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform import assembly, components, examples
from msplatform.assembly.model import Assembly
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.contracts.machine_contracts import ContractError
from msplatform.workflows.connection_inputs import resolve_assembly_recipe


class RecipeAuthoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.witness_path = Path(__file__).parents[1] / 'fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json'
        raw = cls.witness_path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == '98d670d7b3ef8e5d590a6548c8a7f38e01da1e4380b0b719c1ffcd2e1b119d7d'
        cls.witness = json.loads(raw)
        cls.study = examples.load_example('oa_two_three_geometric_v1')
        cls.parts = {name: components.resolve_component(request)
                     for name, request in cls.study.component_requests.items()}

    def test_exact_published_layout_witness_still_cold_reads_but_is_not_current_authoring(self):
        recipe = self.witness['recipe']
        interfaces = {name: part.assembly_interface for name, part in self.parts.items()}
        before = self.witness_path.read_bytes()
        frozen_plan = compile_assembly_layout(recipe, interfaces)
        frozen = Assembly(frozen_plan, self.parts)
        self.assertEqual(len(frozen.composition_plan['recipe']['connections']), 1)
        with self.assertRaises(ContractError):
            assembly.assemble(recipe, self.parts)
        self.assertEqual(self.witness_path.read_bytes(), before)

    def test_current_disconnected_layout_preserves_every_world_member_and_local_geometry(self):
        recipe = self.study.recipe
        self.assertEqual(recipe['connections'], [])
        old = copy.deepcopy(self.witness)
        old['recipe']['connections'] = []
        self.assertEqual(self.study.document, old)
        interfaces = {name: part.assembly_interface for name, part in self.parts.items()}
        old_plan = compile_assembly_layout(self.witness['recipe'], interfaces)
        current = assembly.assemble(recipe, self.parts)
        self.assertEqual(current.composition_plan['schema_version'], 5)
        self.assertEqual(current.composition_plan['stage'], 'layout_only')
        self.assertEqual(current.composition_plan['scope']['connection_ids'], [])
        def snapshot(plan):
            return dict(composition_plan=plan, components_resolved=current.components_resolved,
                        components_source=current.components_source)
        self.assertEqual(assembly_geometry_members(snapshot(current.composition_plan)),
                         assembly_geometry_members(snapshot(old_plan)))

    def test_file_authoring_entry_rejects_retired_transport_before_publishing_a_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            recipe = root / 'recipe.json'; providers = root / 'providers.json'
            recipe.write_text(json.dumps(self.witness['recipe']))
            providers.write_text(json.dumps({name: part.assembly_interface for name, part in self.parts.items()}))
            with self.assertRaises(ContractError):
                resolve_assembly_recipe(recipe, providers, root)
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['providers.json', 'recipe.json'])

    def test_geometry_native_plan_keeps_explicit_scope_and_rejects_wrong_structural_seed(self):
        from tests.contracts.test_oa_geometry_compiler import oa_inputs
        from msplatform.backends import simion
        from msplatform.backends.simion.native_plans import plan_geometry_build
        from msplatform.adapters.simion.resources import structural_seed_path
        from msplatform.io.manifest_records import file_record
        instrument, numerics = oa_inputs()
        local = assembly.assemble(self.study.recipe, self.parts, local_scope=dict(instance_ids=['two'], research_scope='independent OA geometry', boundary_assumptions='geometry only; no field or trajectory claim'))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'not_created'
            with patch('subprocess.Popen', side_effect=AssertionError('no commercial process')):
                for selected, domains, wrong_count in ((instrument, numerics, 1),
                    (local, dict(component_domains={'two': numerics['component_domains']['two']}), 2)):
                    compiled = simion.compile_geometry(selected, numerics=domains)
                    with self.assertRaises(ValueError):
                        plan_geometry_build(compiled, run_directory=root,
                            seed_record=file_record(structural_seed_path(wrong_count), 'required_evidence'),
                            native_path_resource=root/'native_run_path.lua')
                self.assertFalse(root.exists())
