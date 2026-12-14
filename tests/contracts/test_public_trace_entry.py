"""Current public dispatch and component namespaces; no commercial solver."""
import importlib
import importlib.util
from pathlib import Path
import tempfile
import unittest

from msplatform.components import PROVIDER_DEPENDENCIES
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.artifact_identity_archive import historical_project_identities
from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input
from tests.test_support.retirement import module_is_retired

ROOT = Path(__file__).resolve().parents[2]


class PublicTraceEntryTests(unittest.TestCase):
    def test_both_current_author_schemas_and_reject_old_schema(self):
        for path, schema in ((ROOT / 'research/reference_trace/inputs/uniform_e.toml', 3),
                             (ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.json', 4)):
            author = read_trace_author(path)
            self.assertEqual(author.to_dict()['schema_version'], schema)
            self.assertEqual(validate_trace_input(author.to_dict()), author.to_dict())
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / 'old.toml'
            for revision in (1, 2):
                old.write_text(f'schema_version = {revision}\n', encoding='utf-8')
                with self.subTest(revision=revision), self.assertRaisesRegex(
                        ValueError, 'reference tracing requires schema 3 TOML'):
                    read_trace_author(old)
        for revision in (1, 2):
            with self.subTest(revision=revision), self.assertRaisesRegex(ValueError, 'unsupported trace input schema_version'):
                validate_trace_input({'schema_version': revision})

    def test_retired_author_package_has_no_alias_or_executable_entry(self):
        import runpy
        from msplatform.inputs import tracing_author
        self.assertIsNone(importlib.util.find_spec("msplatform.recipes"))
        for name in ("SimulationRecipe", "load_recipe", "validate_recipe"):
            self.assertFalse(hasattr(tracing_author, name))
        for name in ("msplatform.recipes", "msplatform.recipes.native", "msplatform.recipes.reference"):
            with self.subTest(name=name), self.assertRaises(ImportError):
                runpy.run_module(name, run_name="__main__")
        with self.assertRaises(ValueError):
            validate_trace_input({"schema_version": 4})

    def test_components_have_one_active_namespace_and_packaged_resources(self):
        pairs = (('ion_processor', 'dual_pressure_rectilinear_ion_processor'),
                 ('multi_reflection_tof', 'parallel_mirror_dual_stripe_mr_tof'),
                 ('dual_cone_tandem_quadrupole', 'dual_cone_tandem_quadrupole_ion_interface'))
        import tomllib
        package_data = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']['setuptools']['package-data']
        for current, historical in pairs:
            with self.subTest(current=current):
                name = 'msplatform.components.' + current
                self.assertIsNotNone(importlib.util.find_spec(name))
                self.assertIsNone(importlib.util.find_spec('msplatform.components.' + historical))
                self.assertIn(current, PROVIDER_DEPENDENCIES)
                self.assertNotIn(historical, PROVIDER_DEPENDENCIES)
                self.assertIn(name, package_data)
                descriptor = load_json(ROOT / 'src/msplatform/components' / current / 'config/project.json')
                self.assertEqual(descriptor['project_id'], current)
                archive, = (row for row in historical_project_identities(descriptor, ROOT)
                            if row.project_id == historical)
                self.assertEqual(archive.policy['path'],
                    f'docs/history/projects/{current}/retired_projects/{historical}/config/project.json')
                self.assertEqual(archive.artifact_owner_project_id, historical)
                self.assertFalse(archive.policy['new_runs_allowed'])

    def test_migrated_assembly_geometry_has_no_legacy_module(self):
        for name in ('msplatform.assembly.ip_mr_connection', 'msplatform.assembly.geometry_primitives',
                     'msplatform.components.ion_processor.assembly_geometry',
                     'msplatform.results.component_exit_history'):
            self.assertIsNotNone(importlib.util.find_spec(name), name)
        for name in ('msplatform.assembly.ip_mr_geometry',
                     'msplatform.components.multi_reflection_tof.interface_clearance',
                     'msplatform.backends.simion.ip_mr_geometry',
                     'msplatform.workflows.prepared_joint',
                     'msplatform.workflows.single_reflection_flight',
                     'msplatform.workflows.pulse_execution',
                     'msplatform.contracts.single_reflection_preparation',
                     'msplatform.backends.simion.field_plan',
                     'msplatform.backends.simion.frontend_fields',
                     'msplatform.backends.simion.downstream_fields',
                     'msplatform.backends.simion.rf_tracing_program'):
            self.assertTrue(module_is_retired(name), name)

        self.assertFalse((ROOT / "src/msplatform/workflows/resources/single_reflection_flight.ps1").exists())

    def test_reference_implementation_does_not_export_generic_entry_points(self):
        reference = importlib.import_module('msplatform.inputs.reference_trace_contract')
        computation = importlib.import_module('msplatform.compute.reference_trace')
        application = importlib.import_module('msplatform.applications.reference_trace')
        api = importlib.import_module('msplatform.compute.api')
        for name in ('ReferenceFieldReference', 'ReferenceFieldRequest', 'ReferenceTraceRequest',
                     'prepare_reference_field', 'run_reference_trace'):
            self.assertIs(getattr(computation, name), getattr(application, name), name)
            self.assertIs(getattr(api, name), getattr(application, name), name)
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))
        for name in ('TraceAuthorSnapshot', 'read_trace_author', 'validate_trace_input'):
            self.assertFalse(hasattr(reference, name), name)
        for name in ('run_recipe', 'inspect_results', 'validate_trace_input'):
            self.assertFalse(hasattr(computation, name), name)
