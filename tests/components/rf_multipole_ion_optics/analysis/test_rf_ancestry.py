"""Read exact RF terminal lineage without PA payloads or execution admission."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from msplatform.execution.retention import verify_record
from msplatform.io.manifest_records import file_record, TERMINAL_JOURNAL_NAME
from msplatform.io.strict_json import StrictJsonError
from msplatform.results.rf_continuation import read_rf_ancestry

PROJECT = 'rf_multipole_ion_optics'
MODE = 'resolved_design_transport'


def terminal(root, name, *, parent=None, status='failed'):
    run = root / name
    run.mkdir()
    document = dict(project=PROJECT, mode=MODE, run_id=name, status=status, inputs={})
    if parent is not None:
        parent_record = file_record(parent / 'run_manifest.json')
        plan = dict(role='simion_whole_unit_replay_plan', status='ready',
                    predecessor=dict(run_dir=str(parent), manifest_sha256=parent_record['sha256']))
        plan_path = run / 'plan.json'
        plan_path.write_text(json.dumps(plan), encoding='utf-8')
        document['inputs'] = dict(continuation_plan=file_record(plan_path),
                                 continuation_predecessor_manifest=parent_record)
    (run / 'run_manifest.json').write_text(json.dumps(document), encoding='utf-8')
    return run


class RfAncestryTests(unittest.TestCase):
    def test_exact_chain_and_original_verification_order_leave_bytes_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = terminal(root, 'first', status='success')
            child = terminal(root, 'child', parent=first, status='interrupted')
            before = {p: p.read_bytes() for p in root.rglob('*.json')}
            calls = []
            def actual(name, record, **kwargs):
                calls.append(name)
                verify_record(name, record, **kwargs)
            self.assertEqual(read_rf_ancestry(child, PROJECT, MODE, record_verifier=actual), [child, first])
            self.assertEqual(calls, ['RF continuation plan', 'RF continuation parent'])
            self.assertEqual({p: p.read_bytes() for p in root.rglob('*.json')}, before)

    def test_stale_pending_parent_and_partial_provenance_refuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = terminal(root, 'first')
            child = terminal(root, 'child', parent=first)
            manifest = child / 'run_manifest.json'
            original = manifest.read_bytes()
            journal = first / TERMINAL_JOURNAL_NAME
            journal.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'publication is incomplete'):
                read_rf_ancestry(child, PROJECT, record_verifier=verify_record)
            journal.unlink()
            parent_manifest = first / 'run_manifest.json'
            saved = parent_manifest.read_bytes()
            parent_manifest.write_bytes(saved+b' ')
            with self.assertRaisesRegex(AssertionError, 'byte count changed'):
                read_rf_ancestry(child, PROJECT, record_verifier=verify_record)
            parent_manifest.write_bytes(saved)
            bad = json.loads(original)
            bad['inputs'].pop('continuation_plan')
            manifest.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, 'provenance is incomplete'):
                read_rf_ancestry(child, PROJECT, record_verifier=verify_record)
            manifest.write_bytes(original)
            plan = child / 'plan.json'
            value = json.loads(plan.read_text())
            value['predecessor']['manifest_sha256'] = '0'*64
            plan.write_text(json.dumps(value))
            bound = json.loads(original)
            bound['inputs']['continuation_plan'] = file_record(plan)
            manifest.write_text(json.dumps(bound))
            with self.assertRaisesRegex(ValueError, 'parent binding differs'):
                read_rf_ancestry(child, PROJECT, record_verifier=verify_record)

    def test_wrong_owner_and_missing_manifest_keep_existing_failure_kinds(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = terminal(root, 'run')
            manifest = run / 'run_manifest.json'
            original = manifest.read_bytes()
            for field, value in (('status','running'),('project','other'),('mode','other'),('run_id','other')):
                document = json.loads(original)
                document[field] = value
                manifest.write_text(json.dumps(document))
                with self.subTest(field=field), self.assertRaisesRegex(ValueError, 'terminal owner run'):
                    read_rf_ancestry(run, PROJECT, record_verifier=verify_record)
            manifest.unlink()
            with self.assertRaises(StrictJsonError) as caught:
                read_rf_ancestry(run, PROJECT, record_verifier=verify_record)
            self.assertIsInstance(caught.exception.__cause__, FileNotFoundError)

    def test_existing_cli_reads_current_result_owner_without_old_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            run = terminal(Path(directory), 'run')
            command = [sys.executable,'-B','-m','msplatform.applications.rf_continuation','ancestry',
                       '--predecessor',str(run),'--project',PROJECT,'--mode',MODE]
            result = subprocess.run(command, cwd=directory, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout),[str(run)])
        try:
            old_spec = importlib.util.find_spec('msplatform.backends.simion.rf_continuation')
        except ModuleNotFoundError:
            old_spec = None
        self.assertIsNone(old_spec)
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows.rf_batch_continuation'))


if __name__ == '__main__':
    unittest.main()
