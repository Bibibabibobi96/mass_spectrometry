"""Current Assembly composition authoring and a sealed historical geometry witness."""

from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_assembly_geometry
from contextlib import redirect_stderr, redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform import assembly, components, examples
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.contracts.machine_contracts import ContractError,validate_schema
from msplatform.applications.assembly import compile_assembly_files


class AssemblyAuthoringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.witness_path = Path(__file__).parents[1] / 'fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json'
        raw = cls.witness_path.read_bytes()
        assert hashlib.sha256(raw).hexdigest() == '98d670d7b3ef8e5d590a6548c8a7f38e01da1e4380b0b719c1ffcd2e1b119d7d'
        cls.witness = json.loads(raw)
        cls.example = examples.load_example_document('oa_two_three_geometric_v1')
        cls.parts = {name: components.resolve_component(request)
                     for name, request in cls.example['component_requests'].items()}

    def test_exact_published_layout_witness_still_cold_reads_but_is_not_current_authoring(self):
        historical = self.witness['recipe']
        interfaces = {name: part.assembly_interface for name, part in self.parts.items()}
        before = self.witness_path.read_bytes()
        validate_schema(historical,'assembly_recipe.schema.json')
        self.assertEqual(historical['connections'][0]['coupling_mode'],'state_handoff')
        with self.assertRaises(ContractError):
            compile_assembly_layout(historical,interfaces)
        with self.assertRaises(ContractError):
            assembly.assemble(historical, self.parts)
        self.assertEqual(self.witness_path.read_bytes(), before)

    def test_current_disconnected_layout_preserves_every_world_member_and_local_geometry(self):
        composition = self.example['composition']
        self.assertEqual(composition['connections'], [])
        old = copy.deepcopy(self.witness)
        old['recipe']['connections'] = []
        self.assertEqual(self.example['component_requests'], old['component_requests'])
        for field in ('assembly_frame_id','position_tolerance_mm','angular_tolerance_rad','connections'):
            self.assertEqual(composition[field],old['recipe'][field])
        self.assertEqual(composition['assembly_definition_id'], old['recipe']['integration_id'])
        expected_instances = copy.deepcopy(old['recipe']['instances'])
        for item in expected_instances:
            item['component_id'] = item.pop('project_id')
        self.assertEqual(composition['instances'], expected_instances)
        self.assertEqual(composition['containments'], [])
        self.assertEqual((composition['schema_version'], composition['role']), (5, 'assembly_composition'))
        self.assertNotIn('recipe_id',self.example['composition'])
        self.assertEqual(self.example['cad_export'], old['cad_export'])
        current = assembly.assemble(composition,self.parts)
        self.assertEqual(current.composition_plan['schema_version'],9)
        self.assertEqual(current.composition_plan['stage'],'layout_only')
        self.assertEqual(current.composition_plan['scope']['connection_ids'],[])
        self.assertEqual(current.composition_plan['composition']['instances'], expected_instances)
        self.assertEqual(set(current.components_resolved),set(self.witness['component_requests']))

    def test_file_authoring_entry_rejects_retired_transport_before_publishing_a_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            historical = root / 'historical.json'
            providers = root / 'providers.json'
            historical.write_text(json.dumps(self.witness['recipe']), encoding='utf-8')
            providers.write_text(json.dumps({name: part.assembly_interface for name, part in self.parts.items()}))
            with self.assertRaises(ContractError):
                compile_assembly_files(historical, providers, root)
            self.assertEqual(sorted(path.name for path in root.iterdir()), ['historical.json', 'providers.json'])

    def test_public_assembly_compile_verifies_its_output_and_refuses_author_aliases(self):
        from msplatform.cli import main

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            composition = root / 'composition.json'
            providers = root / 'providers.json'
            scope = root / 'scope.json'
            composition.write_text(json.dumps(self.example['composition']), encoding='utf8')
            providers.write_text(json.dumps({name: part.assembly_interface for name, part in self.parts.items()}), encoding='utf8')
            scope.write_text(json.dumps(dict(instance_ids=['two'], research_scope='OA geometry',
                                             boundary_assumptions='geometry only')), encoding='utf8')
            source_bytes = {path: path.read_bytes() for path in (composition, providers, scope)}
            plan = root / 'plan.json'
            argv = ['assembly-compile', '--composition', str(composition), '--components', str(providers),
                    '--source-root', str(root), '--local-scope', str(scope), '--plan-output']
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main([*argv, str(plan)]), 0)
                self.assertEqual(main(['assembly-verify', '--plan', str(plan), '--source-root', str(root)]), 0)
            alias = root / 'alias.json'
            os.link(providers, alias)
            for output in (composition, providers, scope, alias):
                with self.subTest(output=output), redirect_stderr(io.StringIO()) as failure:
                    with self.assertRaises(SystemExit) as stopped:
                        main([*argv, str(output)])
                    self.assertEqual(stopped.exception.code, 2)
                    self.assertIn('Output aliases an original input', failure.getvalue())
            self.assertEqual({path: path.read_bytes() for path in source_bytes}, source_bytes)
            self.assertEqual(alias.read_bytes(), source_bytes[providers])

    def test_geometry_native_plan_keeps_explicit_scope_and_rejects_wrong_structural_seed(self):
        from tests.contracts.test_oa_geometry_compiler import oa_inputs
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        from msplatform.adapters.simion.resources import structural_seed_path
        from msplatform.io.manifest_records import file_record
        instrument, numerics = oa_inputs()
        local = assembly.assemble(self.example['composition'], self.parts, local_scope=dict(instance_ids=['two'], research_scope='independent OA geometry', boundary_assumptions='geometry only; no field or trajectory claim'))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / 'not_created'
            with patch('subprocess.Popen', side_effect=AssertionError('no commercial process')):
                for selected, domains, wrong_count in ((instrument, numerics, 1),
                    (local, dict(component_domains={'two': numerics['component_domains']['two']}), 2)):
                    compiled = compile_assembly_geometry(selected, numerics=domains)
                    with self.assertRaises(ValueError):
                        plan_geometry_build(compiled, run_directory=root,
                            seed_record=file_record(structural_seed_path(wrong_count), 'required_evidence'),
                            native_path_resource=root/'native_run_path.lua')
                self.assertFalse(root.exists())
