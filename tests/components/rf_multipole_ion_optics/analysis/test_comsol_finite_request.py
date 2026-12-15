"""Named RF author and independent finite-budget worker contracts; no solver."""
from pathlib import Path
import copy
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from msplatform.inputs import rf_runtime as runtime
from msplatform.applications.rf_resource_budget import validate_pilot_budget

REPO = Path(runtime.__file__).resolve().parents[3]
PROJECT = Path('src/msplatform/components/rf_multipole')


def copy_rf_tree(tree):
    from tests.contracts.test_support.source_copy import copy_scientific_core
    copy_scientific_core(REPO, tree)
    (tree/PROJECT/'config/project.json').unlink(missing_ok=True)
    (tree/'config/project_registry.json').unlink(missing_ok=True)


def named_authors(repo, cases):
    """Write ordinary named profile rows and separately authorized budgets."""
    project = repo/PROJECT
    registry_path = project/'config/runtime_profiles.json'
    registry = json.loads(registry_path.read_text(encoding='utf-8'))
    base = registry['profiles']['octupole_no_acceleration_full_length_volume_snapshot_n100']
    seed = json.loads((project/'variants/octupole/config/bare_transport_budget.json').read_text(encoding='utf-8'))
    for case in cases:
        row = copy.deepcopy(base)
        row.update(stop_stage=case.get('stop_stage', 'transport'),
            comsol_solver_numerics_profile_id='core_flow_development_coarse_8us',
            design_variable_values={'vacuum_z_min': -3},
            design_variable_limits=[dict(variable_id='vacuum_z_min', unit='mm', minimum=-3, maximum=-3)],
            engineering_budget_path='config/'+case['runtime_profile_id']+'-budget.json')
        registry['profiles'][case['runtime_profile_id']] = row
        (project/row['engineering_budget_path']).write_text(json.dumps(seed), encoding='utf-8')
    registry_path.write_text(json.dumps(registry), encoding='utf-8')
    selected = []
    for case in cases:
        resolved = runtime.resolve_runtime_profile(repo, 'rf_multipole_ion_optics', case['runtime_profile_id'])
        budget = copy.deepcopy(seed)
        budget['contract_id'] = case['runtime_profile_id']+'-finite-budget'
        pilot = budget['pilot_authorization']; pilot['authorized'] = True
        pilot['scope'] = dict(project_id='rf_multipole_ion_optics', runtime_profile_id=case['runtime_profile_id'],
            stop_stage=case.get('stop_stage', 'transport'), design_profile_id=resolved['design_profile_id'],
            particle_source_profile_id=resolved['particle_source']['profile_id'],
            particle_count=resolved['particle_source']['particle_count'],
            solver_numerics_profile_ids={solver: resolved['solver_numerics'][solver]['profile_id'] for solver in ('comsol','simion')},
            allowed_solvers=[case['solver']], retention_class='solver_review', authorized_run_id=case['run_id'],
            expected_run_parent_resolved_design_sha256=resolved['design_profile_resolution']['resolved_design']['resolved_sha256'])
        if case['solver'] == 'simion': pilot['limits']['maximum_pa_grid_points'] = 35000000
        path = Path(resolved['engineering_budget']['path'])
        path.write_text(json.dumps(budget), encoding='utf-8')
        resolved = runtime.resolve_runtime_profile(repo, 'rf_multipole_ion_optics', case['runtime_profile_id'])
        # Retention is selected explicitly by the independent finite budget.
        resolved['retention_class'] = budget['pilot_authorization']['scope']['retention_class']
        selected.append((case, path, resolved))
    return selected


def author(solver='comsol', stop_stage='transport'):
    return dict(solver=solver, stop_stage=stop_stage, runtime_profile_id='software_finite_'+solver,
        run_id='20261031_01000'+('0' if solver=='comsol' else '1')+'__test__'+solver+'__geometry-fixture')


class ComsolNamedRequestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.source.cleanup)
        cls.tree = Path(cls.source.name)/'source'; copy_rf_tree(cls.tree)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def resolve(self):
        case, path, resolved = named_authors(self.tree, [author()])[0]
        return path, resolved

    def budget(self, path, resolved, **changes):
        args = dict(repo_root=self.tree, budget_path=path, project_id='rf_multipole_ion_optics', solver='comsol',
            runtime_profile_id=resolved['runtime_profile_id'], design_profile_id=resolved['design_profile_id'],
            particle_source_path=Path(resolved['particle_source']['path']), retention_class='solver_review',
            run_id=author()['run_id'], resolved_runtime=resolved)
        args.update(changes); return validate_pilot_budget(**args)

    def test_named_author_resolves_and_independent_budget_authorizes_exact_worker(self):
        path, resolved = self.resolve(); budget = self.budget(path, resolved)
        self.assertNotIn('campaign', resolved)
        self.assertNotEqual(path, Path(resolved['runtime_profile_registry_path']))
        self.assertEqual(resolved['engineering_budget']['inline_contract']['pilot_authorization']['scope']['allowed_solvers'], ['comsol'])
        self.assertIn('volume_snapshot_receipt', resolved['particle_source'])
        self.assertEqual(budget['solver_numerics']['mesh']['global_auto_level'], 9)
        self.assertEqual(budget['limits']['wall_clock_seconds'], 1200)

    def test_finite_permission_solver_and_run_identity_fail_closed(self):
        path, resolved = self.resolve()
        for changes in (dict(run_id='wrong'), dict(solver='simion')):
            with self.subTest(changes=changes), self.assertRaises(ValueError): self.budget(path, resolved, **changes)
        budget = resolved['engineering_budget']['inline_contract']; budget['pilot_authorization']['authorized'] = False
        path.write_text(json.dumps(budget), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'not authorized'): self.budget(path, resolved)

    def test_budget_source_drift_refuses_without_recompiling_science(self):
        path, resolved = self.resolve(); before = copy.deepcopy(resolved['design_profile_resolution'])
        budget = json.loads(path.read_text(encoding='utf-8')); budget['claim_limit'] = 'changed after freezing'
        path.write_text(json.dumps(budget), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'definition differs from its authority'): self.budget(path, resolved)
        self.assertEqual(before, resolved['design_profile_resolution'])

    def test_backend_definition_drift_is_refused_by_exact_budget_scope(self):
        path, resolved = self.resolve()
        resolved['solver_numerics']['comsol']['profile_id'] = 'another-definition'
        with self.assertRaisesRegex(ValueError, 'identity differs from authorized scope'):
            self.budget(path, resolved)

    def test_direct_finite_named_profile_requires_store_worker(self):
        target = self.root/'run_finite_3d_transport.ps1'
        shutil.copyfile(REPO/'src/msplatform/applications/resources/run_finite_3d_transport.ps1', target)
        result = subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(target),'-RuntimeProfileId','software_finite_comsol'],
            env=os.environ.copy(), cwd=self.root, capture_output=True, text=True, encoding='utf-8', timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('StoreWorkerRequest', result.stdout+result.stderr)

    def test_actual_launcher_transports_frozen_mesh_and_time(self):
        _, resolved = self.resolve(); snapshot = self.root/'resolved.json'
        snapshot.write_text(json.dumps(resolved), encoding='utf-8')
        from msplatform.applications.rf_transport import _finite_arguments
        from msplatform.applications.rf_transport import _project_options
        typed = _finite_arguments(dict(ResolvedRuntimeProfilePath=snapshot), 'comsol', json.loads(snapshot.read_bytes()))
        self.assertEqual(_project_options(typed), [
            "-ResolvedRuntimeProfilePath", str(snapshot),
            "-ProjectId", resolved["project_id"], "-RuntimeProfileId", resolved["runtime_profile_id"],
            "-DesignProfileId", resolved["design_profile_id"], "-EngineeringBudgetPath", resolved["engineering_budget"]["path"],
            "-RfStepsPerPeriod", str(resolved["solver_numerics"]["comsol"]["values"]["trajectory"]["rf_steps_per_period"]),
            "-MaximumTimeUs", "8.0", "-StopStage", resolved["stop_stage"],
            "-ParticleSourcePath", resolved["particle_source"]["path"], "-RetentionClass", resolved["retention_class"],
            "-RetentionReason", "Producer-owned fractional field/IOB and complete batch evidence retained for explicit stage reuse.",
            "-MeshAutoLevel", "9", "-MinimumElementSizeMm", "0.2", "-WorkingRegionMaximumElementSizeMm", "2.0",
        ])



if __name__ == '__main__': unittest.main()
