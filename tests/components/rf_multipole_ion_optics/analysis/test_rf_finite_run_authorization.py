"""Real RF authorization preflight; the positive arm stops before any worker dispatch."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import rf_transport as transport
from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.io.manifest_records import file_record
from tests.components.rf_multipole_ion_optics.analysis import test_rf_store_worker_lifecycle as fixtures


class FiniteRunAuthorizationTests(unittest.TestCase):
    def test_explicit_numerical_registry_needs_its_hash_in_the_independent_budget(self):
        repo = Path(__file__).resolve().parents[4]
        runtime = resolve_runtime_profile(repo, 'rf_multipole_ion_optics', 'quadrupole_no_acceleration_full_length')
        numerics_registry = Path(runtime['solver_numerics_registry_paths']['simion'])
        runtime['solver_numerics']['simion']['definition_record'] = file_record(numerics_registry)
        run_id = '20261204_120000__test__simion__explicit-numerics'
        runtime['retention_class'] = 'compact'
        budget = runtime['engineering_budget']['inline_contract']
        budget['pilot_authorization']['authorized'] = True
        scope = budget['pilot_authorization']['scope']
        scope.update(allowed_solvers=['simion'], authorized_run_id=run_id)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'runtime.json'
            budget_path = Path(directory) / 'budget.json'
            runtime['engineering_budget']['path'] = str(budget_path)
            args = dict(ResolvedRuntimeProfilePath=path)
            for expected, digest in (
                ('requires its registry hash', None),
                ('differs from the selected RF runtime', '0' * 64),
                (None, runtime['solver_numerics']['simion']['definition_record']['sha256']),
            ):
                with self.subTest(expected=expected):
                    if digest is not None:
                        scope['expected_simion_solver_numerics_registry_sha256'] = digest
                    path.write_text(json.dumps(runtime), encoding='utf-8')
                    budget_path.write_text(json.dumps(budget), encoding='utf-8')
                    if expected is not None:
                        with self.assertRaisesRegex(ValueError, expected):
                            transport._validate_finite_budget(args, 'simion', run_id, json.loads(path.read_bytes()))
                    else:
                        self.assertEqual(transport._validate_finite_budget(args, 'simion', run_id, json.loads(path.read_bytes())), runtime)

    def test_retired_runtime_and_unimplemented_comsol_variable_refuse_before_budget_admission(self):
        repo = Path(__file__).resolve().parents[4]
        baseline = resolve_runtime_profile(repo, 'rf_multipole_ion_optics', 'quadrupole_no_acceleration_full_length')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'runtime.json'
            for expected, configure in (
                ('current resolved runtime', lambda data: data.pop('role')),
                ('explicit current design', lambda data: data.update(campaign={})),
                ('only the vacuum_z_min', lambda data: data['design_profile_resolution'].update(
                    applied_design_variables={'applied_values': {'frequency': {'value': 2.8e6, 'unit': 'Hz'}}})),
            ):
                with self.subTest(expected=expected):
                    request = copy.deepcopy(baseline)
                    configure(request)
                    path.write_text(json.dumps(request), encoding='utf-8')
                    with patch('msplatform.applications.rf_resource_budget.validate_pilot_budget') as admitted:
                        with self.assertRaisesRegex(ValueError, expected):
                            transport._validate_finite_budget(dict(ResolvedRuntimeProfilePath=path), 'comsol',
                                                              '20261204_120000__test__comsol__rejected', json.loads(path.read_bytes()))
                        admitted.assert_not_called()

    def test_both_solvers_bind_authorized_run_before_dispatch(self):
        fixture = fixtures.RfStoreWorkerFixture(methodName='runTest')
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        repo = Path(__file__).resolve().parents[4]
        baseline = resolve_runtime_profile(repo, 'rf_multipole_ion_optics', 'quadrupole_no_acceleration_full_length')
        for solver in ('comsol', 'simion'):
            with self.subTest(solver=solver):
                runtime = copy.deepcopy(baseline)
                runtime['retention_class'] = 'compact'
                budget = runtime['engineering_budget']['inline_contract']
                budget['pilot_authorization']['authorized'] = True
                budget['pilot_authorization']['scope'].update(allowed_solvers=[solver], authorized_run_id='20261204_120000__sim__simion__approved-fixture')
                budget_file = fixture.root / (solver+'-budget.json')
                budget_file.write_text(json.dumps(budget), encoding='utf-8')
                runtime['engineering_budget']['path'] = str(budget_file)
                runtime_file = fixture.root / (solver+'-runtime.json')
                runtime_file.write_text(json.dumps(runtime), encoding='utf-8')
                args = dict(ResolvedRuntimeProfilePath=runtime_file, RunId='20261204_120000__sim__simion__approved-fixture')
                # _retention is the first step after the real budget preflight.
                with (patch.object(transport, '_retention', side_effect=RuntimeError('SOFTWARE_STOP_AFTER_AUTHORIZATION')) as admitted,
                      patch.object(transport, 'run_managed_stage') as dispatch,
                      patch.object(transport, '_json', wraps=transport._json) as reads):
                    with self.assertRaisesRegex(RuntimeError, 'SOFTWARE_STOP_AFTER_AUTHORIZATION'):
                        transport._run_native('finite-'+solver, args, context=fixture.context, artifact_store=fixture.store)
                    admitted.assert_called_once()
                    reads.assert_called_once_with(runtime_file)
                    dispatch.assert_not_called()
                if solver == "comsol":
                    with patch.object(transport, 'run_managed_stage', return_value={"status": "inert"}) as dispatch:
                        self.assertEqual(transport._run_native('finite-comsol', args, context=fixture.context,
                            artifact_store=fixture.store), {"status": "inert"})
                    action = dispatch.call_args.kwargs["action"]
                    self.assertEqual(action.keywords["configuration_role"], "multipole_resolved_comsol_run_config")
                    self.assertFalse(action.keywords["use_job"])
                for requested_solver, run_id, error in ((solver, '20261204_120001__sim__simion__unapproved-fixture', 'authorized_run_id'), ('simion' if solver=='comsol' else 'comsol', '20261204_120000__sim__simion__approved-fixture', 'solver is not authorized')):
                    with self.subTest(requested_solver=requested_solver, run_id=run_id), patch.object(transport, '_retention') as admitted, patch.object(transport, 'run_managed_stage') as dispatch:
                        with self.assertRaisesRegex(ValueError, error):
                            transport._run_native('finite-'+requested_solver, dict(ResolvedRuntimeProfilePath=runtime_file, RunId=run_id),context=fixture.context,artifact_store=fixture.store)
                        admitted.assert_not_called()
                        dispatch.assert_not_called()
