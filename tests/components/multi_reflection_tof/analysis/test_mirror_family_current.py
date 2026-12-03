"""Current mirror family public transport and retained exact-K/Stripe admission."""
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from importlib.resources import files
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from msplatform.cli import main
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import file_sha256
from msplatform.storage import ArtifactStore
from msplatform.workflows.mr_design import mirror_exact_k_operating_point as exact, dual_stripe_operating_seed as stripe
from tests.components.multi_reflection_tof.analysis import test_mirror_l0_l1_runner as fixtures
CONTRACT=fixtures.CONTRACT

class MirrorFamilyCurrentTests(unittest.TestCase):
    def test_retired_family_study_rejects_before_request_or_allocation(self):
        from msplatform.workflows import mr_study_store
        self.assertNotIn('mirror_l0_l1_candidate', mr_study_store._MODES)
        with self.assertRaisesRegex(ValueError, 'Unsupported independent MR study'):
            mr_study_store.run_mr_study(object(), artifact_store=object(),
                study='mirror_l0_l1_candidate', request_path=Path('missing.json'))

    def test_retained_exact_k_and_stripe_admit_only_current_bound_family(self):
        fixture = fixtures.MirrorL0L1RunnerTests()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = fixture._managed_manifest(root)
            before = {p: p.read_bytes() for p in root.rglob('*') if p.is_file()}
            sentinel = RuntimeError('ADMITTED_CURRENT_FAMILY_BEFORE_UNCHANGED_SCIENCE')
            with patch.object(exact, 'build_native_stripe_shape_selection', side_effect=sentinel), self.assertRaises(RuntimeError) as caught:
                exact.solve_exact_k_operating_point(manifest, CONTRACT)
            self.assertIs(caught.exception, sentinel)
            with patch.object(stripe, 'solve_dimensionless_paper_target', side_effect=sentinel), self.assertRaises(RuntimeError) as caught:
                stripe.build_operating_seed_report(manifest, CONTRACT, accelerator_geometry_authority=object())
            self.assertIs(caught.exception, sentinel)
            self.assertEqual(before, {p: p.read_bytes() for p in before})
            path = manifest.parent / 'summary.json'
            original = path.read_bytes();path.write_bytes(b'{}')
            for owner, name, call in (
                (exact, 'build_native_stripe_shape_selection', lambda: exact.solve_exact_k_operating_point(manifest, CONTRACT)),
                (stripe, 'solve_dimensionless_paper_target', lambda: stripe.build_operating_seed_report(manifest, CONTRACT, accelerator_geometry_authority=object())),
            ):
                with patch.object(owner, name) as science, self.assertRaises(ValueError):
                    call()
                science.assert_not_called()
            self.assertEqual(path.read_bytes(), b'{}')
            path.write_bytes(original)

    def test_actual_cli_store_freezes_current_sources_without_running_search(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            l0, l1 = fixtures.MirrorL0L1RunnerTests()._receipts(root)
            state = root / 'host.sqlite3';store = ArtifactStore(root / 'store')
            host = dict(workspace=str(root), python_executable=sys.executable,
                powershell_executable=shutil.which('pwsh'), tools={}, host_state_path=str(state),
                policy_path=str(files('msplatform.execution').joinpath('resources/host_resource_policy.json')),
                stage_policy_path=str(files('msplatform.components.multi_reflection_tof').joinpath('config/mr_study_store_policy.json')),
                execution_root=str(root/'aliases'))
            host_path=root/'host.json';host_path.write_text(json.dumps(host))
            request=root/'request.json';request.write_text(json.dumps(dict(contract=str(CONTRACT))))
            original=CONTRACT.read_bytes();original_process=RunSession.run_process
            code="""import json,sys
from pathlib import Path
from msplatform.applications import mr_mirror_geometry as action
from msplatform.components.multi_reflection_tof import mirror_family_selection as selection
action.search_voltage_family=lambda _:json.loads(Path(sys.argv[2]).read_text())
selection.select_mapping_family=lambda *_:json.loads(Path(sys.argv[3]).read_text())
action.run_worker_package(Path(sys.argv[1]))
"""
            def fixture_process(session, operation_id, **kwargs):
                package=kwargs['arguments'][-1]
                self.assertEqual(operation_id,'mirror_family')
                kwargs.update(executable=Path(sys.executable), arguments=['-c',code,str(package),str(l0),str(l1)])
                return original_process(session, operation_id, **kwargs)
            args=['mr-mirror-family','--request',str(request),'--artifact-root',str(store.root),
                '--host-context',str(host_path),'--run-id','20261204_120000__analysis__python__mirror-family-fixture']
            with patch.object(RunSession,'run_process',new=fixture_process), redirect_stdout(StringIO()) as output:
                self.assertEqual(main(args),0)
            report=json.loads(output.getvalue())
            run=Path(report['run_directory'])
            self.assertEqual((run/'inputs/physical_model.json').read_bytes(),original)
            source=run/'inputs/source/components/multi_reflection_tof/physical_model.py'
            self.assertEqual(file_sha256(source),file_sha256(Path(str(files('msplatform.components.multi_reflection_tof')))/'physical_model.py'))
            self.assertEqual(CONTRACT.read_bytes(),original)
            self.assertEqual(json.loads((run/'run_manifest.json').read_text())['mode'],'analytic_mirror_family')
            request.write_text('{}')
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as refused:
                main(args)
            self.assertEqual(refused.exception.code,2)
            with store._db() as db:self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0],1)
