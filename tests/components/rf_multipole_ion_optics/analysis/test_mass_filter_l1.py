from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from msplatform.particle_release.numpy_box_cone import sample_numpy_box_cone_phase_space
from msplatform.inputs import rf_mass_filter_l1 as INPUTS
from msplatform.compute.rf_mass_filter_l1 import calculate_ideal_rf_mass_filter
from msplatform.applications import rf_mass_filter_l1 as APPLICATION
from msplatform.components.rf_multipole import mass_filter_l1 as MODULE
from msplatform.results import rf_mass_filter_response as PRODUCT
from msplatform.components.rf_multipole import finite_length_transport as KERNEL
from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C

PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _owned_path(session, path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError(f"Expected an absolute owned path: {path}")
    try:
        relative = path.relative_to(session.run_dir)
    except ValueError:
        relative = path.relative_to(session.artifact_run_dir)
    if ".." in relative.parts:
        raise ValueError(f"Parent traversal in owned path: {path}")
    return session.artifact_run_dir / relative


class MassFilterL1Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline = load_json(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "baseline.json")
        cls.resolved = load_json(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_mass_filter.json")
        cls.mode = load_json(PROJECT_ROOT / "config" / "modes" / "quadrupole_mass_filter_reference.json")
        cls.source = load_json(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json")

    @staticmethod
    def _run(artifact_root: Path, run_id: str) -> Path:
        from msplatform.storage.store import ArtifactStore
        inherited = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='', MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
        with patch.dict(os.environ, inherited):
            request = INPUTS.IdealRFMassFilterRequest(INPUTS.DEFAULT_BASELINE, INPUTS.DEFAULT_RESOLVED,
                INPUTS.DEFAULT_MODE, INPUTS.DEFAULT_SOURCE)
            result = calculate_ideal_rf_mass_filter(request, run_id=run_id,
                context=MassFilterL1Tests._context(artifact_root),
                artifact_store=ArtifactStore(artifact_root.parents[2] / 'rf-l1-store'))
            return Path(result['run_directory'])


    @staticmethod
    def _result_path(artifact_root: Path, run_id: str) -> Path:
        store_root = artifact_root.parents[2] / 'rf-l1-store'
        matches = list(store_root.rglob('native-result-' + run_id + '.json'))
        if len(matches) != 1:
            raise ValueError('RF Store result is not unique')
        return matches[0]

    @staticmethod
    @contextmanager
    def _workspace():
        """Retain unexpected failures and actual owner holds at original paths."""
        root = Path(tempfile.mkdtemp(prefix='rf-managed-l1-'))
        retain = False
        primary = None
        audit_error = None
        results = []
        active = []
        try:
            yield str(root)
        except BaseException as error:
            primary = error
            retain = True
            raise
        finally:
            try:
                from contextlib import closing
                import sqlite3
                for catalog in root.rglob('catalog.sqlite'):
                    with closing(sqlite3.connect(catalog.resolve().as_uri() + '?mode=ro', uri=True)) as db:
                        if db.execute("SELECT 1 FROM native_bindings WHERE state='active' LIMIT 1").fetchone() or \
                           db.execute("SELECT 1 FROM assets WHERE state='publishing' LIMIT 1").fetchone() or \
                           db.execute("SELECT 1 FROM run_execution WHERE status='running' LIMIT 1").fetchone():
                            retain = True
                from msplatform.contracts.stage_wire import require_current_stage_wire
                for path in root.rglob('native-result-*.json'):
                    value = load_json(path)
                    require_current_stage_wire(value, 'result')
                    results.append(str(path))
                    if value.get('resume_action') is not None or value.get('writers_confirmed') is not True:
                        retain = True
                for path in root.rglob('capacity_session.json'):
                    capacity = load_json(path)
                    if (path.parent.name == 'logs' and path.parent.parent.parent.name == 'runs'
                            and capacity.get('status') == 'active' and capacity.get('role') != 'store_native_stage_capacity'):
                        active.append(str(path))
                        retain = True
            except Exception as error:
                retain = True
                if primary is not None:
                    primary.add_note(f'Workspace hold audit failed: {error!r}')
                else:
                    audit_error = error
            finally:
                if retain:
                    print('RF_L1_RETAINED_WORKSPACE=' + json.dumps(dict(path=str(root), results=results, active_capacity_sessions=active)))
                else:
                    if root.resolve().parent != Path(tempfile.gettempdir()).resolve() or not root.name.startswith('rf-managed-l1-'):
                        raise AssertionError('Test cleanup target escaped its owned temporary root')
                    shutil.rmtree(root)
            if audit_error is not None:
                raise audit_error

    @staticmethod
    def _context(artifact_root: Path):
        from msplatform.execution.context import ExecutionContext
        workspace = artifact_root.parents[2]
        stage = workspace / 'test-owned-stage-policy.json'
        stage.write_text(json.dumps(dict(schema_version=1, role='execution_stage_policy', stages={
            'rf_mass_filter_l1': dict(limits=dict(wall_clock_seconds=120,
                transient_run_directory_bytes=268435456, process_tree_working_set_bytes=2147483648,
                minimum_system_available_memory_bytes=1073741824, compact_final_retained_bytes=67108864,
                automatic_retry_count=0), artifact_retention=dict(policy_version=1, **{'class': 'compact'}, reason=None))
        })), encoding='utf-8')
        # Explicit TEST deployment, not the workstation's 295-GiB free-disk floor.
        # Real admission/commitment/reserve checks remain active for these small fixtures.
        from msplatform.execution.resources import resource_path
        capacity = workspace / 'test-owned-capacity-policy.json'
        capacity_policy = load_json(resource_path('artifact_capacity_policy.json'))
        capacity_policy.update(target_gib=1, minimum_free_gib=64 / 1024)
        capacity.write_text(json.dumps(capacity_policy), encoding='utf-8')
        host = json.loads(os.environ['MASS_SPECTROMETRY_HOST_CONTEXT_JSON'])
        return ExecutionContext(workspace=workspace, python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which('pwsh')), tools={},
            host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']),
            policy_path=Path(host['policy_path']), capacity_policy_path=capacity, stage_policy_path=stage)



    @staticmethod
    def _controlled_provider(artifact_root: Path, *, passed: bool = True) -> Path:
        """Freeze a real, explicit test-owned kernel before package preparation."""
        provider = artifact_root.parents[2] / 'controlled_provider/msplatform'
        shutil.copytree(APPLICATION._source_package_root(), provider, ignore=shutil.ignore_patterns('__pycache__'))
        kernel = provider / 'components/rf_multipole/finite_length_transport.py'
        kernel.write_text(
            '"""TEST-OWNED synthetic response; not a scientific kernel qualification."""\n'
            'def simulate_mass(mass, particles, resolved, steps):\n'
            '    count = len(particles["x_m"])\n'
            f'    transmitted = count if {passed!r} and 99.5 <= mass <= 103.5 else 0\n'
            '    return {"mass_Th": mass, "particles": count, "transmitted": transmitted,\n'
            '            "transmission_fraction": transmitted / count}\n', encoding='utf-8')
        return provider

    @staticmethod
    def _synthetic_response(mass: float, particles: dict, resolved: dict, steps: int) -> dict:
        count = len(particles["x_m"])
        transmitted = count if 99.5 <= mass <= 103.5 else 0
        return {"mass_Th": mass, "particles": count, "transmitted": transmitted,
                "transmission_fraction": transmitted / count}








    def test_actual_default_n100_numeric_csv_matches_same_frozen_science(self) -> None:
        with self._workspace() as temporary:
            root = Path(temporary)
            expected_rows = MODULE.scan_response(self.baseline, self.resolved, self.mode, self.source)
            expected = root / 'expected.parquet'
            PRODUCT.write_response_samples(expected, expected_rows, solver='L1')
            artifact_root = root / 'artifacts/components/rf_multipole_ion_optics'
            run_id = '20261110_120013__test__python__l1-numeric'
            captured = {}
            invoke = APPLICATION._invoke_frozen_stage
            def observe(session, request, stage, guards, limits):
                captured['session'] = session
                return invoke(session, request, stage, guards, limits)
            with patch.object(APPLICATION, '_invoke_frozen_stage', side_effect=observe), \
                 patch.object(KERNEL, 'simulate_mass', side_effect=RuntimeError('LIVE_PRODUCER_USED')):
                destination = self._run(artifact_root, run_id)
            self.assertEqual((destination / 'results/mass-response__finite-length.parquet').read_bytes(), expected.read_bytes())
            self.assertEqual(len(expected_rows), 29)
            self.assertTrue(all(row['particles'] == 100 for row in expected_rows))
            self.assertEqual([row['operation_id'] for row in captured['session'].operations],
                             ['prepare', 'simulation', 'analysis'])
            observations = [row['observation'] for row in captured['session'].operations]
            self.assertTrue(all(row['exit_confirmed'] and row['returncode'] == 0 for row in observations))
            self.assertTrue(all(row['process_id'] > 0 and row['process_started_at_utc_ticks'] > 0 for row in observations))
            usage = [load_json(path) for path in sorted((destination / 'logs').glob('operation_*.usage.json'))]
            self.assertEqual(len(usage), 3)
            result = load_json(self._result_path(artifact_root, run_id))
            retained = sum(path.stat().st_size for path in destination.rglob('*') if path.is_file())
            print('RF_L1_N100_PROCESS_EVIDENCE=' + json.dumps(dict(observations=observations, usage=usage,
                retained_logical_bytes=retained, capacity_snapshot=result['capacity_session'])))

    def test_explicit_research_workspace_is_retained_and_conflicting_layout_refused(self) -> None:
        with self._workspace() as temporary:
            workspace = Path(temporary) / 'explicit-alternate-workspace'
            workspace.mkdir()
            artifact_root = workspace / 'artifacts/components/rf_multipole_ion_optics'
            from msplatform.storage.store import ArtifactStore
            with self.assertRaises(ValueError):
                ArtifactStore(workspace / 'artifacts')
            self.assertFalse((workspace / 'artifacts').exists())
            provider = self._controlled_provider(artifact_root)
            with patch.object(APPLICATION, '_source_package_root', return_value=provider):
                destination = self._run(artifact_root, '20261110_120015__test__python__l1-workspace')
            self.assertTrue(destination.is_relative_to(workspace / 'rf-l1-store'))
            self.assertEqual(load_json(destination / 'run_config.json')['project_root'], str(workspace))

    def test_typed_l1_request_binds_actual_action_and_contract_without_running_it(self):
        from msplatform.compute.api import calculate
        from dataclasses import FrozenInstanceError
        from importlib.util import find_spec
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.storage import ArtifactStore
        self.assertIsNone(find_spec('msplatform.workflows'))
        request = INPUTS.IdealRFMassFilterRequest(INPUTS.DEFAULT_BASELINE, INPUTS.DEFAULT_RESOLVED,
            INPUTS.DEFAULT_MODE, INPUTS.DEFAULT_SOURCE)
        with self.assertRaises(FrozenInstanceError):
            request.source_path = Path('changed')
        with self.assertRaises(TypeError):
            INPUTS.IdealRFMassFilterRequest('implicit',Path('design'),Path('mode'),Path('source'))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            policy = root/'stages.json'
            policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages={
                'rf_mass_filter_l1':dict(limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=1024**3,
                    process_tree_working_set_bytes=1024**3,minimum_system_available_memory_bytes=1024**2,
                    compact_final_retained_bytes=1024**3,automatic_retry_count=0),
                    artifact_retention=dict(policy_version=1,**{'class':'compact'},reason=None))})))
            context = ExecutionContext(workspace=root,python_executable=Path(sys.executable),
                powershell_executable=Path(sys.executable),tools={},host_state_path=root/'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'),stage_policy_path=policy)
            store = ArtifactStore(root/'store')
            with patch('msplatform.execution.owner.run_managed_stage',return_value={'status':'success'}) as owner:
                self.assertEqual(calculate(request,context=context,artifact_store=store,
                    run_id='20261203_120001__test__python__typed-ideal-l1'), {'status':'success'})
            actual = owner.call_args.kwargs
            self.assertIs(actual['action'].func, APPLICATION._run_action)
            self.assertEqual(Path(actual['action_record']['path']),Path(APPLICATION.__file__).resolve())
            self.assertEqual(actual['expected_operation_ids'],['prepare','simulation','analysis'])
            authorities = {Path(row['path']).resolve() for row in actual['commitment_inputs']}
            self.assertIn(Path(INPUTS.__file__).resolve(),authorities)
            from msplatform.compute import rf_mass_filter_l1 as compute
            self.assertIn(Path(compute.__file__).resolve(),authorities)
            self.assertFalse(list((store.root/'assets').rglob('run_manifest.json')))

    def test_current_science_has_one_owner_and_strict_author_reads_fail_before_science(self):
        from importlib.util import find_spec
        from types import SimpleNamespace
        from msplatform.compute.rf_mass_filter_l1 import preflight_ideal_rf_mass_filter
        from msplatform.io.strict_json import StrictJsonError
        self.assertIsNone(find_spec('msplatform.analysis.rf_mass_filter_l1'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'invalid.json'
            request=SimpleNamespace(baseline_path=path,mode_path=path,source_path=path)
            for text in ('{"value":1,"value":2}', '{"value":NaN}'):
                path.write_text(text,encoding='utf-8')
                with patch.object(MODULE,'validate_l1_contract') as validate:
                    with self.assertRaises(StrictJsonError):preflight_ideal_rf_mass_filter(request)
                    validate.assert_not_called()

    def test_contract_brackets_theory_passband(self) -> None:
        derived = MODULE.validate_l1_contract(self.baseline, self.mode, self.source)
        self.assertAlmostEqual(derived["theory_low_mass_Th"], 99.3275, delta=0.001)
        self.assertAlmostEqual(derived["theory_high_mass_Th"], 103.4120, delta=0.001)
        self.assertAlmostEqual(derived["calibration_mass_Th"], 101.3707, delta=0.001)

    def test_l1_charge_is_exactly_positive_one_without_integer_truncation(self) -> None:
        for charge in (True, 1.5, -1, 0, float("nan"), float("inf")):
            with self.subTest(charge=charge), self.assertRaisesRegex(ValueError, "singly charged"):
                MODULE.validate_l1_contract(self.baseline, self.mode, {**self.source, "charge_state": charge})

    def test_sample_envelope_and_existing_functional_values_are_preserved(self) -> None:
        derived = MODULE.validate_l1_contract(self.baseline, self.mode, self.source)
        rows = [{"mass_Th": mass, "transmission_fraction": float(99.5 <= mass <= 103.5)}
                for mass in derived["masses_Th"]]
        result = MODULE.evaluate_response(rows, derived, self.mode)
        self.assertEqual({key: value for key, value in result.items() if key != "sampled_response_analysis"}, {
            "status": "PASS", "checks": {name: True for name in (
                "peak_transmission", "inside_band_transmission", "outside_endpoint_rejection",
                "low_boundary_alignment", "high_boundary_alignment")},
            "peak_mass_Th": 99.5, "peak_transmission": 1.0,
            "minimum_inside_theory_band_transmission": 1.0, "maximum_scan_endpoint_transmission": 0.0,
            "theory_passband_Th": [derived["theory_low_mass_Th"], derived["theory_high_mass_Th"]],
            "observed_half_maximum_band_Th": [99.5, 103.5], "mass_step_Th": 0.5,
        })
        self.assertEqual(result["sampled_response_analysis"]["interpolated_main_peak_fwhm_Th"], 4.5)
        for row in rows:
            row["transmission_fraction"] = 0.0
        zero = MODULE.evaluate_response(rows, derived, self.mode)
        self.assertEqual(zero["status"], "FAIL")
        self.assertIsNone(zero["observed_half_maximum_band_Th"])
        self.assertFalse(zero["checks"]["low_boundary_alignment"])
        self.assertFalse(zero["checks"]["high_boundary_alignment"])

    def test_selected_rf_worker_probe_rejects_missing_and_tampered_closure(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        from msplatform.io.manifest_records import file_record
        pwsh = shutil.which('pwsh')
        self.assertIsNotNone(pwsh)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('inputs', 'results', 'logs'):
                (root / name).mkdir()
            run_config = root / 'run_config.json'
            run_config.write_text('{}', encoding='utf-8')
            records = {}
            session = SimpleNamespace(input_dir=root / 'inputs', result_dir=root / 'results',
                log_dir=root / 'logs', run_config=run_config,
                context=SimpleNamespace(python_executable=Path(sys.executable), powershell_executable=Path(pwsh)),
                declare_file=lambda path, role: Path(path),
                add_input=lambda name, record: records.update({name: record}), add_inputs=records.update,
                run_process=Mock())
            scientific = {}
            for name in ('baseline', 'mode', 'source', 'resolved_design'):
                path = root / (name + '.json')
                path.write_text('{}', encoding='utf-8')
                scientific[name] = file_record(path, 'required_evidence')
            request, guards = APPLICATION._prepare_frozen_request(session, scientific)
            prepared = load_json(request)
            self.assertEqual(prepared['module'], 'msplatform.applications._rf_mass_filter_l1_worker')
            analysis_args = prepared['stages']['analysis']['arguments']
            self.assertEqual(Path(analysis_args[analysis_args.index('--analyze-response')+1]),
                             session.result_dir/'mass-response__finite-length.parquet')
            package_path = Path(records['analysis_package']['path'])
            document = load_json(package_path)
            package = document['package']
            selected = {entry['relative_path']: entry for entry in package['files']}
            module = 'msplatform/components/round_rod_geometry.py'
            self.assertIn('msplatform/components/rf_multipole/finite_length_transport.py', selected)
            self.assertNotIn('msplatform/components/rf_multipole/round_rod_geometry.py', selected)
            resource = 'msplatform/execution/resources/frozen_python_package.ps1'
            self.assertIn(module, selected)
            self.assertIn('msplatform/particle_release/numpy_box_cone.py', selected)
            self.assertIn(resource, selected)
            for implementation in ('inputs/rf_mass_filter_l1.py','compute/rf_mass_filter_l1.py',
                                   'applications/rf_mass_filter_l1.py','applications/_rf_mass_filter_l1_worker.py'):
                self.assertIn('msplatform/'+implementation, selected)
            self.assertFalse(any(path.startswith('msplatform/workflows/rf_mass_filter/') for path in selected))
            self.assertNotIn('msplatform/backends/simion/ip_geometry.py', selected)
            executor = Path(selected[resource]['path'])
            driver = root / 'probe.ps1'
            driver.write_text("""param($Executor,$Package,$Python,$Forbidden)
$ErrorActionPreference='Stop'
. $Executor
$p=Get-Content -LiteralPath $Package -Raw -Encoding UTF8 | ConvertFrom-Json
$r=Invoke-IsolatedFrozenPythonModule -Python $Python -Package $p.package `
 -Module 'msplatform.applications._rf_mass_filter_l1_worker' -Arguments @('--help') `
 -RequiredModuleNames @('msplatform.components.round_rod_geometry','msplatform.particle_release.numpy_box_cone') `
 -DistributionNames @('numpy','scipy','matplotlib','pyarrow') `
 -ForbiddenRoots @($Forbidden) -ProbeOnly
$r | ConvertTo-Json -Depth 20 -Compress
""", encoding='utf-8')
            provider = APPLICATION._source_package_root()
            command = [pwsh, '-NoProfile', '-NonInteractive', '-File', str(driver), str(executor),
                       str(package_path), sys.executable, str(provider.parent)]
            positive = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(positive.returncode, 0, positive.stderr)
            observation = json.loads(positive.stdout)
            origins = {row['name']: Path(row['origin']).resolve() for row in observation['frozen_modules']}
            self.assertEqual(origins['msplatform.components.round_rod_geometry'],
                             (root / 'inputs/analysis_code' / module).resolve())
            original = executor.read_bytes()
            try:
                executor.unlink()
                with self.assertRaisesRegex(RuntimeError, 'Frozen Python dependency is missing'):
                    APPLICATION._invoke_frozen_stage(session, request, 'prepare', guards, {})
                session.run_process.assert_not_called()
                executor.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                with self.assertRaisesRegex(RuntimeError, 'Frozen Python dependency hash differs'):
                    APPLICATION._invoke_frozen_stage(session, request, 'prepare', guards, {})
                session.run_process.assert_not_called()
            finally:
                executor.write_bytes(original)
            target = Path(selected[module]['path'])
            target.unlink()
            missing = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn('Frozen Python dependency is missing', missing.stderr)
            package['files'] = [row for row in package['files'] if row['relative_path'] != module]
            package_path.write_text(json.dumps(document), encoding='utf-8')
            cold = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertNotEqual(cold.returncode, 0)
            self.assertIn('required frozen module has no file origin', cold.stderr)
            self.assertTrue(provider.is_dir())

    def test_frozen_l1_analysis_runs_from_snapshot_and_rejects_changed_peak_source(self) -> None:
        with self._workspace() as temporary:
            root = Path(temporary)
            artifact_root = root / 'artifacts/components/rf_multipole_ion_optics'
            provider = self._controlled_provider(artifact_root)
            run_id = '20261110_120010__test__python__l1-frozen'
            captured = {}
            invoke = APPLICATION._invoke_frozen_stage

            def observe(session, request, stage, guards, limits):
                package_path = session.input_dir / 'analysis_package.json'
                if not captured:
                    captured.update(request=request.read_bytes(), package=package_path.read_bytes(), session=session)
                process = session.run_process
                def competing_worker(*args, **kwargs):
                    kwargs['environment'] = {**kwargs.get('environment', {}), 'PYTHONPATH': str(competing.parent)}
                    arguments = list(kwargs['arguments'])
                    # An actual observed-worker startup marker; no host-broker
                    # environment change and no fabricated process receipt.
                    arguments[-1] = "[Console]::Out.WriteLine('RF_WORKER_PYTHONPATH=' + $env:PYTHONPATH)\n" + arguments[-1]
                    kwargs['arguments'] = arguments
                    return process(*args, **kwargs)
                with patch.object(session, 'run_process', side_effect=competing_worker):
                    result = invoke(session, request, stage, guards, limits)
                ordinal = session.expected_operation_ids.index(stage) + 1
                self.assertIn('RF_WORKER_PYTHONPATH=' + str(competing.parent),
                    (session.log_dir / f'operation_{ordinal:04d}.stdout.log').read_text(encoding='utf-8'))
                self.assertEqual(request.read_bytes(), captured['request'])
                self.assertEqual(package_path.read_bytes(), captured['package'])
                return result

            competing = root / 'competing/msplatform'
            competing.mkdir(parents=True)
            (competing / '__init__.py').write_text("raise RuntimeError('COMPETING_PACKAGE_USED')\n", encoding='utf-8')
            with patch.object(APPLICATION, '_source_package_root', return_value=provider), \
                 patch.object(APPLICATION, '_invoke_frozen_stage', side_effect=observe), \
                 patch.object(KERNEL, 'simulate_mass', side_effect=RuntimeError('LIVE_KERNEL_USED')):
                destination = self._run(artifact_root, run_id)
            inputs, results = destination / 'inputs', destination / 'results'
            derived = MODULE.validate_l1_contract(self.baseline, self.mode, self.source)
            count = int(self.mode['functional_screen']['particle_count'])
            rows = [{'mass_Th': float(mass), 'particles': count,
                     'transmitted': count if 99.5 <= mass <= 103.5 else 0,
                     'transmission_fraction': float(99.5 <= mass <= 103.5)}
                    for mass in derived['masses_Th']]
            package = load_json(inputs / 'analysis_package.json')
            execution = load_json(results / 'analysis_execution.json')['environment']
            self.assertTrue(execution["module_invoked"])
            origins = {entry["name"]: Path(entry["origin"]) for entry in execution["frozen_modules"]}
            for name in ("msplatform.analysis.peak_metrics", "msplatform.analysis.mass_response"):
                self.assertTrue(origins[name].is_relative_to(inputs / "analysis_code"))
            actual = load_json(results / "mass-filter__functional-metrics.json")
            self.assertEqual(actual["status"], "PASS")
            expected_analysis=MODULE.evaluate_response(rows, derived, self.mode)["sampled_response_analysis"]
            for name in ('mass_samples_Th','transmission_fraction_samples'):
                expected_analysis.pop(name)
            self.assertEqual(actual["sampled_response_analysis"],expected_analysis)
            self.assertEqual(PRODUCT.read_response_reference(results,actual['response_samples'],solver='L1'),rows)
            self.assertTrue((results / "mass-response__passband.png").is_file())
            files = package["package"]["files"]
            self.assertEqual(len({entry["relative_path"] for entry in files}), len(files))
            self.assertEqual(
                {str(_owned_path(captured['session'], Path(entry['path']))) for entry in files},
                {str(path.resolve()) for path in (inputs / "analysis_code").rglob("*") if path.is_file()},
            )
            self.assertEqual([row['operation_id'] for row in captured['session'].operations],
                             ['prepare', 'simulation', 'analysis'])
            self.assertTrue(all(row['observation']['process_id'] > 0 for row in captured['session'].operations))
            self.assertTrue(load_json(results / 'simulation_execution.json')['environment']['module_invoked'])
            expected_csv = root / 'expected.parquet'
            PRODUCT.write_response_samples(expected_csv, rows, solver='L1')
            self.assertEqual((results / 'mass-response__finite-length.parquet').read_bytes(), expected_csv.read_bytes())

            def rejected(case: str) -> None:
                case_root = root / case
                target_root = case_root / 'artifacts/components/rf_multipole_ion_optics'
                target_provider = self._controlled_provider(target_root)
                seen = {}
                target_id = '20261110_120011__test__python__l1-frozen-identity'
                def corrupt_before_producer(session, request, stage, guards, limits):
                    if stage == 'simulation':
                        frozen_package = load_json(session.input_dir / 'analysis_package.json')['package']
                        peak = next(Path(row['path']) for row in frozen_package['files']
                                    if row['relative_path'].endswith('/analysis/peak_metrics.py'))
                        original = peak.read_bytes()
                        record = next(row for row in frozen_package['files'] if Path(row['path']) == peak)
                        self.assertEqual(hashlib.sha256(original).hexdigest().upper(), record['sha256'])
                        seen.update(session=session, request=request.read_bytes(), peak=peak,
                                    original=original, sha256=record['sha256'],
                                    package=(session.input_dir / 'analysis_package.json').read_bytes())
                        if case == 'changed':
                            peak.write_bytes(peak.read_bytes() + b'\n# changed frozen source\n')
                        else:
                            peak.unlink()
                    return invoke(session, request, stage, guards, limits)
                try:
                    with patch.object(APPLICATION, '_source_package_root', return_value=target_provider), \
                         patch.object(APPLICATION, '_invoke_frozen_stage', side_effect=corrupt_before_producer):
                        self._run(target_root, target_id)
                finally:
                    if seen:
                        self.assertEqual([row['operation_id'] for row in seen['session'].operations], ['prepare'])
                        self.assertTrue(seen['session'].writers_stopped)
                        self.assertEqual((seen['session'].artifact_run_dir / 'inputs/analysis_request.json').read_bytes(), seen['request'])
                        self.assertEqual((seen['session'].artifact_run_dir / 'inputs/analysis_package.json').read_bytes(), seen['package'])
                        result_path = self._result_path(target_root, target_id)
                        result = load_json(result_path)
                        failure_path = seen['session'].artifact_run_dir / 'results/failure_context.json'
                        failure_bytes = failure_path.read_bytes()
                        self.assertEqual(result['status'], 'failed')
                        self.assertTrue(result['writers_confirmed'])
                        seen['peak'] = _owned_path(seen['session'], seen['peak'])
                        if case == 'missing':
                            self.assertIsNone(result['resume_action'])
                            self.assertEqual(seen['peak'].read_bytes(), seen['original'])
                            self.assertEqual(hashlib.sha256(seen['original']).hexdigest().upper(), seen['sha256'])
                        self.assertEqual(result['status'], 'failed')
                        self.assertIsNone(result['resume_action'])
                        self.assertEqual(result['capacity_session']['role'], 'store_native_stage_capacity')
                        self.assertEqual(failure_path.read_bytes(), failure_bytes)
                        self.assertEqual([row['operation_id'] for row in seen['session'].operations], ['prepare'])
                        self.assertFalse((seen['session'].artifact_run_dir / 'results/simulation_execution.json').exists())
            with self.assertRaises(PermissionError):
                rejected('changed')
            with self.assertRaises(PermissionError):
                rejected('missing')



    def test_finite_kernel_uses_common_particle_constants(self) -> None:
        self.assertEqual((KERNEL.atomic_mass, KERNEL.elementary_charge), (AMU_KG, ELEMENTARY_CHARGE_C))

    def test_finite_length_screen_transmits_tuned_and_rejects_outer_masses(self) -> None:
        particles = MODULE._l1_particles_from_release(self.source, 64, 20260722)
        transmissions = {}
        for mass in (96.0, 101.5, 106.0):
            result = KERNEL.simulate_mass(mass, particles, self.resolved, 80)
            transmissions[mass] = result["transmission_fraction"]
        self.assertGreaterEqual(transmissions[101.5], 0.9)
        self.assertLessEqual(transmissions[96.0], 0.1)
        self.assertLessEqual(transmissions[106.0], 0.1)

    def test_l1_projection_preserves_common_box_cone_release(self) -> None:
        release = sample_numpy_box_cone_phase_space(
            source=self.source, seed=20260722, particle_count=64,
        )
        particles = MODULE._l1_particles_from_release(self.source, 64, 20260722)
        self.assertTrue(np.array_equal(particles["x_m"], release["transverse_1_mm"] * 1e-3))
        self.assertTrue(np.array_equal(particles["y_m"], release["transverse_2_mm"] * 1e-3))
        self.assertTrue(np.array_equal(particles["energy_j"], release["energy_eV"] * MODULE.electron_volt))
        self.assertTrue(np.array_equal(particles["direction_x"], release["direction_transverse_1"]))
        self.assertTrue(np.array_equal(particles["direction_y"], release["direction_transverse_2"]))
        self.assertTrue(np.array_equal(particles["direction_z"], release["direction_axial"]))
        self.assertTrue(np.array_equal(particles["rf_phase_rad"], release["phase_rad"]))


if __name__ == "__main__":
    unittest.main()
