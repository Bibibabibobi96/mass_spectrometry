"""Retired Assembly workflow launchers refuse execution; project queries remain current."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tools.repository.build_project_registry import query_capabilities
from tools.repository.repository_root import REPO_ROOT


class AssemblyWorkflowRetirementTests(unittest.TestCase):
    def test_empty_registry_schema_and_compiler_are_physically_absent(self):
        self.assertFalse((REPO_ROOT/'src/msplatform/workflows/config/assembly_registry.json').exists())
        self.assertFalse((REPO_ROOT/'src/msplatform/contracts/schemas/assembly_registry.schema.json').exists())
        self.assertFalse((REPO_ROOT/'tools/repository/compile_execution_plan.py').exists())
        registry = json.loads((REPO_ROOT/'config/project_registry.json').read_bytes())
        with self.assertRaisesRegex(ValueError, 'Unknown capability owner'):
            query_capabilities(registry, owner='instrument_assembly')
        rows = query_capabilities(registry, owner='ion_processor')
        self.assertEqual([(r['owner_kind'], r['owner_id']) for r in rows], [('project', 'ion_processor')])

    def test_old_workflow_run_options_are_argparse_errors(self):
        for arguments in [('--owner', 'instrument_assembly', '--workflow', 'oa_mr_flight'),
                          ('--list-capabilities', '--run-id', 'retired-run')]:
            with self.subTest(arguments=arguments):
                result = subprocess.run([sys.executable, '-m', 'tools.repository.build_project_registry', *arguments],
                    cwd=REPO_ROOT, capture_output=True, text=True, encoding='utf8', timeout=15, check=False)
                self.assertEqual(result.returncode, 2)
                self.assertIn('unrecognized arguments', result.stderr)
                self.assertNotIn('COMPILED_EXECUTION=COMPLETED', result.stdout)

    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_saved_assembly_owner_has_no_execution_entry(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan = root/'plan.json'
            plan.write_text(json.dumps(dict(schema_version=2, role='execution_dry_run', status='EXECUTION_READY',
                safe_to_execute=True, owner_kind='assembly', owner_id='instrument_assembly',
                execution_contract=dict(path='must-not-open-retired-contract'), commands=[])), encoding='utf8')
            result = subprocess.run([sys.executable, '-m', 'tools.repository.compile_execution_plan',
                '--execute-plan', str(plan)], cwd=REPO_ROOT, capture_output=True, text=True,
                encoding='utf8', timeout=15, check=False)
            self.assertEqual(result.returncode, 1)
            self.assertIn('No module named tools.repository.compile_execution_plan', result.stderr)
            script = root/'reject.ps1'
            script.write_text("param($Support,$Plan,$Repo)\n$ErrorActionPreference='Stop'\n. $Support\nInvoke-CompiledExecutionPlan -PlanPath $Plan -RepoRoot $Repo\n", encoding='utf8')
            result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-File', str(script),
                str(REPO_ROOT/'src/msplatform/execution/resources/run_artifact_support.ps1'), str(plan), str(root)],
                cwd=root, capture_output=True, text=True, encoding='utf8', timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Invoke-CompiledExecutionPlan', result.stderr)
            self.assertNotIn('COMPILED_EXECUTION=COMPLETED', result.stdout)
            self.assertEqual({p.name for p in root.iterdir()}, {'plan.json', 'reject.ps1'})
