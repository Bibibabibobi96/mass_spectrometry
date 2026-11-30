"""Read-only historical capacity snapshots, audits, receipts, and CLI boundaries."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from msplatform.io.file_identity import file_sha256
from tools.repository import historical_capacity_audit as audit


REPO = Path(__file__).resolve().parents[2]
ENTRY = REPO/'tools/repository/historical_capacity_audit.py'


class HistoricalCapacityAuditTests(unittest.TestCase):
    def test_snapshot_and_checkpoint_audit_preserve_historical_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key, generation = 'a'*64, 'b'*64
            cache = root/'common/simion/pa_family_cache'/key
            published = cache/'generations'/generation
            published.mkdir(parents=True)
            (published/'cache_manifest.json').write_text(json.dumps({'schema_version': 2,
                'role': 'simion_pa_family_cache', 'cache_key': key, 'generation_sha256': generation}), encoding='utf-8')
            (cache/'current_generation.json').write_text(json.dumps({'generation_sha256': generation}), encoding='utf-8')
            run = root/'projects/p/runs/20260101_000000__test__python__historical'
            run.mkdir(parents=True)
            (run/'summary.json').write_text('{"status":"failed"}', encoding='utf-8')
            before = {path: path.read_bytes() for path in root.rglob('*') if path.is_file()}
            snapshot = audit.snapshot_published_pa_cache_keys(root)
            self.assertEqual(snapshot['protected_cache_keys'], [key])
            audit_result = audit.audit_checkpoint_terminalization(root)
            self.assertEqual(audit_result['finding_count'], 1)
            self.assertEqual(audit_result['findings'][0]['status'], 'explicit_terminalization_required')
            self.assertEqual(before, {path: path.read_bytes() for path in root.rglob('*') if path.is_file()})

    def test_historical_receipt_validation_and_negatives(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = root/'receipt.json'
            original = json.dumps({'role': 'artifact_capacity_gate', 'measured_after_bytes': 17}).encode()
            receipt.write_bytes(original)
            digest = file_sha256(receipt)
            self.assertEqual(audit.read_capacity_baseline_measurement(receipt, digest), 17)
            for mutation in ('role', 'digest', 'bytes'):
                with self.subTest(mutation=mutation):
                    if mutation == 'role':
                        receipt.write_text('{"role":"other","measured_after_bytes":17}', encoding='utf-8')
                        with self.assertRaisesRegex(ValueError, 'role differs'):
                            audit.read_capacity_baseline_measurement(receipt, file_sha256(receipt))
                    elif mutation == 'digest':
                        with self.assertRaisesRegex(ValueError, 'identity differs'):
                            audit.read_capacity_baseline_measurement(receipt, '0'*64)
                    else:
                        receipt.write_text(json.dumps({'role': 'artifact_capacity_gate', 'measured_after_bytes': True}), encoding='utf-8')
                        with self.assertRaisesRegex(ValueError, 'valid measured byte count'):
                            audit.read_capacity_baseline_measurement(receipt, file_sha256(receipt))
                    receipt.write_bytes(original)
            self.assertEqual(receipt.read_bytes(), original)

    def test_real_read_only_cli_and_retired_mutations_cannot_start(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root/'payload.bin'
            marker.write_bytes(b'HISTORICAL_PAYLOAD_UNCHANGED')
            environment = dict(os.environ, PYTHONPATH=str(REPO/'src'))
            def run(*arguments):
                return subprocess.run([sys.executable, str(ENTRY), '--artifact-root', str(root), *arguments],
                    cwd=REPO, env=environment, capture_output=True, text=True, encoding='utf-8', timeout=30)
            for action, role in (('--snapshot-published-pa-cache-keys', 'artifact_capacity_published_pa_cache_protection_snapshot'),
                    ('--audit-checkpoint-terminalization', 'artifact_checkpoint_terminalization_audit')):
                result = run(action)
                self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                self.assertEqual(json.loads(result.stdout)['role'], role)
            for arguments in ((), ('--apply',), ('--resume-pending-disposals',),
                    ('--create-protection-lease', 'fixture'), ('--renew-protection-lease', 'fixture'),
                    ('--delete-protection-lease', 'fixture'), ('--known-measured-bytes', '0')):
                with self.subTest(arguments=arguments):
                    self.assertNotEqual(run(*arguments).returncode, 0)
            self.assertEqual(marker.read_bytes(), b'HISTORICAL_PAYLOAD_UNCHANGED')
            self.assertEqual(list(root.iterdir()), [marker])

    def test_deleted_gc_and_alias_writers_are_not_importable(self):
        for name in ('msplatform.execution.reconcile_interrupted_compact_runs',
                'msplatform.execution.capacity_lease_cli', 'msplatform.execution.capacity_lease_maintenance'):
            self.assertIsNone(importlib.util.find_spec(name))
        for name in ('plan', 'apply', 'resume_pending_disposals'):
            self.assertFalse(hasattr(audit, name))
        from msplatform.execution import execution_aliases
        self.assertFalse(hasattr(execution_aliases, 'reconcile_execution_alias_root'))
        self.assertTrue(callable(execution_aliases.execution_alias_root_is_valid))


if __name__ == '__main__':
    unittest.main()
