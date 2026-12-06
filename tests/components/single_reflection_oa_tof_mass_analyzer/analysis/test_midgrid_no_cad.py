"""Midgrid dispatch keeps only the two scientific products."""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import json
from msplatform.applications import oa_midgrid as unit


class PointDispatchTests(TestCase):
    def test_scientific_actions_and_current_reuse_never_dispatch_cad(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/'layout.json').write_text('{}')
            (root/'input.json').write_text('{}')
            exe = root/'simion'; exe.touch()
            materials = {name: {'path': str(root/'input.json'), 'sha256': name}
                for name in ('resolved_contract', 'analysis_contract', 'source_ion', 'source_validation',
                             'baseline', 'template_reference')}
            # evaluate_midgrid_point uses dataclasses.replace for the real context.
            from msplatform.execution.context import ExecutionContext
            context = ExecutionContext(workspace=root, python_executable=exe, powershell_executable=exe,
                tools={}, host_state_path=root/'host', policy_path=root/'policy', stage_policy_path=root/'stage')
            product = lambda name: SimpleNamespace(reference={'id':name}, producer={'status':'success'},
                data_path=lambda member: root/'input.json')
            comsol, simion = product('comsol'), product('simion')
            calls = []
            def dispatch(request, **kwargs):
                calls.append(type(request).__name__)
                if type(request).__name__ == 'OaTwoZoneComsolRequest': return comsol
                if type(request).__name__ == 'OaTwoZoneSimionEvaluationRequest': return simion
                if type(request).__name__ == 'TransportAcceptanceRequest': return {'status':'success'}
                raise AssertionError('unexpected dispatch')
            @contextmanager
            def guard(*a, **k): yield None
            args = dict(simion_executable=exe, particle_source_seed=2, science_root=root,
                layout_reference_path=root/'layout.json', artifact_store=SimpleNamespace(root=root), context=context)
            with patch.object(unit, 'prepare_design_materials', return_value=materials), \
                 patch.object(unit, 'verify_record'), patch.object(unit, 'guard_native_source', guard), \
                 patch('msplatform.applications.oa_two_zone_comsol.solve_two_zone_model', side_effect=dispatch), \
                 patch('msplatform.applications.oa_two_zone_simion.evaluate_two_zone_simion', side_effect=dispatch), \
                 patch.object(unit, 'assess_transport_files', side_effect=dispatch):
                result = unit.evaluate_midgrid_point(root/'input.json', 'test', **args)
                self.assertEqual(calls, ['OaTwoZoneComsolRequest', 'OaTwoZoneSimionEvaluationRequest', 'TransportAcceptanceRequest'])
                self.assertEqual(set(result['products']), {'comsol_solution','simion_transport'})
                calls.clear()
                with patch.object(unit, '_hold_point_products', return_value={'comsol_solution':comsol,'simion_transport':simion}):
                    result = unit.evaluate_midgrid_point(root/'input.json', 'test', existing_products={'x':1}, **args)
                self.assertEqual(calls, ['TransportAcceptanceRequest'])
                self.assertEqual(set(result['products']), {'comsol_solution','simion_transport'})

    def test_reuse_rejects_retired_role_before_source_admission(self):
        with self.assertRaisesRegex(ValueError, 'named current products'):
            unit._hold_point_products(None, {'cad_delivery': {}}, materials={}, artifact_store=None, pa_producer_handoffs=None)

    def test_reuse_rejects_mismatched_scientific_identity(self):
        from contextlib import ExitStack
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/'expected.json').write_text('{"identity": "selected"}')
            (root/'actual.json').write_text('{"identity": "other"}')
            product = SimpleNamespace(producer={'status': 'success'}, data_path=lambda name: root/'actual.json')
            @contextmanager
            def guard(*args, **kwargs):
                yield product
            with patch.object(unit, 'guard_native_source', guard), ExitStack() as held:
                with self.assertRaisesRegex(ValueError, 'different resolved contract'):
                    unit._hold_point_products(held, {'comsol_solution': {}},
                        materials={'resolved_contract': {'path': str(root/'expected.json')}},
                        artifact_store=SimpleNamespace(root=root), pa_producer_handoffs=None)

    def test_historical_comparison_cannot_authorize_resume(self):
        from msplatform.applications import oa_midgrid_comparison as app
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/'summary.json').write_text(json.dumps({'schema_version': 1, 'role': 'oa_midgrid_comparison'}))
            store = SimpleNamespace(inspect_run=lambda run_id: root)
            with patch.object(app, 'inspect_midgrid_comparison', side_effect=AssertionError('historical payload consumed')):
                with self.assertRaisesRegex(ValueError, 'historical comparison is read-only'):
                    app._previous_rows('old', {}, store, [])

    def test_reuse_admits_only_same_scientific_material(self):
        from contextlib import ExitStack
        with TemporaryDirectory() as d:
            root = Path(d)
            (root/'source.json').write_text('{}')
            record = {'path': str(root/'source.json'), 'sha256': 'SAME'}
            materials = {name: dict(record) for name in ('resolved_contract', 'analysis_contract',
                'source_ion', 'source_validation', 'baseline', 'template_registration')}
            product = SimpleNamespace(producer={'status': 'success'},
                data_path=lambda name: root/'source.json',
                data_records={name: {'sha256': 'SAME'} for name in ('source', 'source_validation', 'baseline', 'template_registration')})
            @contextmanager
            def guard(*args, **kwargs):
                yield product
            with patch.object(unit, 'guard_native_source', guard), ExitStack() as held:
                admitted = unit._hold_point_products(held, {'comsol_solution': {}, 'simion_transport': {}},
                    materials=materials, artifact_store=SimpleNamespace(root=root), pa_producer_handoffs=None)
            self.assertEqual(set(admitted), {'comsol_solution', 'simion_transport'})
