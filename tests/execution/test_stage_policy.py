"""Verify the current engineering policy authority without launching a solver."""
from copy import deepcopy
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import sys
import tempfile
import unittest

from msplatform.execution.context import ExecutionContext
from msplatform.execution.stage_policy import read_stage_policy


class StagePolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.policy = root / 'stages.json'
        self.context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=root/'unused-pwsh', host_state_path=root/'host.sqlite3',
            policy_path=root/'host-policy.json', stage_policy_path=self.policy, tools={})
        stage = {'limits': {'wall_clock_seconds': 60, 'transient_run_directory_bytes': 1000,
                           'process_tree_working_set_bytes': 2000, 'minimum_system_available_memory_bytes': 1,
                           'compact_final_retained_bytes': 800, 'automatic_retry_count': 0},
                 'artifact_retention': {'policy_version': 1, 'class': 'solver_review', 'reason': 'fixture'}}
        self.document = {'schema_version': 1, 'role': 'execution_stage_policy',
                         'stages': {'transport': stage, 'workbench': deepcopy(stage)}}

    def write_policy(self, document):
        raw = json.dumps(document).encode()
        self.policy.write_bytes(raw)
        return raw

    def test_selected_actions_share_one_exact_policy_record(self):
        raw = self.write_policy(self.document)
        records = []
        for action in ('transport', 'workbench'):
            stage, record = read_stage_policy(self.context, action)
            self.assertEqual(stage, self.document['stages'][action])
            self.assertEqual(record['sha256'].lower(), sha256(raw).hexdigest())
            self.assertEqual(record['retention_role'], 'required_evidence')
            self.assertEqual(record['bytes'], len(raw))
            self.assertEqual(Path(record['path']), self.policy)
            records.append(record)
        self.assertEqual(records[0], records[1])
        self.assertEqual(list(self.policy.parent.iterdir()), [self.policy])
        self.assertFalse(files('msplatform').joinpath('workflows/resources/engineering_budget.ps1').is_file())

    def test_invalid_engineering_settings_and_unregistered_actions_reject(self):
        for limit, value in (('automatic_retry_count', 1), ('wall_clock_seconds', 0),
                             ('minimum_system_available_memory_bytes', True), ('unrecognized_limit', 1)):
            with self.subTest(limit=limit):
                document = deepcopy(self.document)
                document['stages']['transport']['limits'][limit] = value
                self.write_policy(document)
                with self.assertRaisesRegex(ValueError, 'positive existing process limits'):
                    read_stage_policy(self.context, 'transport')
        self.write_policy(self.document)
        with self.assertRaisesRegex(ValueError, 'omits limits/retention'):
            read_stage_policy(self.context, 'missing')

    def test_conflicting_limits_and_nonfinite_runtime_values_are_rejected(self):
        canonical = json.dumps(self.document)
        duplicate = canonical.replace('"wall_clock_seconds": 60',
                                      '"wall_clock_seconds": 1, "wall_clock_seconds": 60', 1)
        nonfinite = deepcopy(self.document)
        nonfinite['stages']['transport']['runtime'] = {'solver_limit': float('nan')}
        for raw, error in ((duplicate, 'duplicate JSON key'),
                           (json.dumps(nonfinite), 'non-finite JSON number')):
            with self.subTest(error=error):
                original = raw.encode('utf-8-sig')
                self.policy.write_bytes(original)
                with self.assertRaisesRegex(ValueError, error):
                    read_stage_policy(self.context, 'transport')
                self.assertEqual(self.policy.read_bytes(), original)
