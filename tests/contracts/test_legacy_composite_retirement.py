"""Historical composite data remains readable but cannot start new native owners."""
import json
import sys
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from msplatform import components, examples
from msplatform.backends import simion
from tests.contracts.test_support.legacy_plan5_geometry import load_legacy_geometry
from msplatform.contracts.machine_contracts import ContractError


class LegacyCompositeRetirementTests(unittest.TestCase):
    def test_canonical_split_example_needs_no_composite_provider(self):
        from tests.contracts.test_support.split_rf_fixture import split_case
        from msplatform.components.registry import provider_descriptor
        original = provider_descriptor

        def independent_only(provider):
            if provider == 'single_reflection_oa_tof':
                raise AssertionError('canonical split fixture invoked retired composite')
            return original(provider)

        case = examples.load_example('rf_split_oatof_native_small_v1')
        with patch('msplatform.components.catalog.provider_descriptor', side_effect=independent_only):
            _, _, compiled, model = split_case(dict(case.drive['clock'], **case.release['clock']), case.drive['pulse'])
        self.assertEqual(set(case.component_requests), {'multipole', 'oa', 'tof'})
        self.assertEqual(compiled.frontend_geometry['composition_plan']['schema_version'], 6)
        self.assertEqual(set(model.document['drive']['groups']), {'multipole', 'oa', 'tof'})
        self.assertEqual(case.field_numerics, case.document['numerics']['fields'])

    def test_public_execution_rejects_before_owner_and_pure_history_is_readable(self):
        # Import before stubbing model validation so module-level bindings stay real.
        import msplatform.adapters.simion.assembly_fields  # noqa: F401
        import msplatform.backends.simion.tracing_execution  # noqa: F401
        _, _, old = load_legacy_geometry()
        with self.assertRaisesRegex(ValueError, 'unknown example'):
            examples.load_example('rf_oatof_functional_v1')
        with self.assertRaisesRegex(ContractError, 'unsupported component provider'):
            components.resolve_component(dict(provider_id='single_reflection_oa_tof', design={}))
        self.assertTrue(old.frontend_geometry['composition_plan']['scope']['instance_ids'])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            compiled = root/'compiled.json'
            compiled.write_text(json.dumps(asdict(old)), encoding='utf8')
            fake = SimpleNamespace(kind='field_bundle', metadata=dict(backend='simion', field_status='available', source_status='not_requested'),
                                   data_path=lambda key: compiled)
            context = SimpleNamespace(tools={'simion':Path(sys.executable)})
            stage = dict(runtime={})
            document = dict(geometry=dict(frontend_geometry=old.frontend_geometry))
            with patch('msplatform.execution.owner.run_managed_stage') as owner, \
                 patch('msplatform.backends.simion.operations.artifact_reader.open_artifact', return_value=fake), \
                 patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})), \
                 patch('msplatform.backends.simion.field_closure.load_field_model', return_value=SimpleNamespace(model=SimpleNamespace(document=document))), \
                 patch('msplatform.adapters.simion.model_types.CompiledPreparedModel', return_value=object()), \
                 patch('msplatform.adapters.simion.prepared_model.require_prepared_model', return_value=document):
                with self.assertRaisesRegex(ValueError, 'historical read-only'):
                    from msplatform.backends.simion.compiler import compile_geometry
                    compile_geometry(dict(composition_plan=old.frontend_geometry["composition_plan"], components_resolved=old.components_resolved), numerics={})
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    simion.build_geometry(old, context=context)
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    simion.prepare_model({}, drive={}, physics={}, context=context)
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    simion.solve_fields({}, numerics={}, context=context)
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    simion.trace_particles({}, {}, propagation={}, observations={}, numerics={}, context=context)
                owner.assert_not_called()

    def test_old_prepared_model_is_readable_but_has_no_producer(self):
        from msplatform.backends.simion.model import compile_prepared_model, project_resolved_drive
        from msplatform.adapters.simion.prepared_model import require_prepared_model
        from tests.contracts.test_support.legacy_plan5_model import load_legacy_prepared_model
        frozen = load_legacy_prepared_model()
        original = require_prepared_model(frozen)
        _, _, geometry = load_legacy_geometry()
        with self.assertRaisesRegex(ValueError, 'production is retired'):
            compile_prepared_model(geometry, geometry.components_resolved,
                                   drive=original['drive'], physics=original['physics'])
        with self.assertRaisesRegex(ValueError, 'production is retired'):
            project_resolved_drive(geometry, geometry.components_resolved,
                                   clock=original['drive']['clock'], pulse=original['drive']['pulse'])
        self.assertEqual(require_prepared_model(frozen), original)

    def test_legacy_mass_producers_are_absent(self):
        import importlib.util
        for name in ("msplatform.backends.simion.mass_spectrum",
                     "msplatform.workflows.single_reflection_mass_spectrum_study"):
            self.assertIsNone(importlib.util.find_spec(name))


if __name__ == '__main__': unittest.main()
