"""Bounded RF declared-budget ownership and receipt safety; no native admission."""
from __future__ import annotations

import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from msplatform.applications import rf_resource_budget as application
from msplatform.inputs import rf_budget as contract
from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.io.file_identity import file_sha256

REPO=Path(__file__).resolve().parents[4]
PROJECT='rf_multipole_ion_optics'


def budget_fixture(root: Path, *, release=False) -> dict:
    """Authorize only a disposable copy of actual declared values for software tests."""
    root.mkdir(parents=True,exist_ok=True)
    runtime=resolve_runtime_profile(REPO,PROJECT,'octupole_no_acceleration_full_length')
    runtime=json.loads(json.dumps(runtime))
    budget=runtime['engineering_budget']['inline_contract']
    budget['pilot_authorization']['authorized']=True
    budget['pilot_authorization']['scope']['retention_class']='compact'
    source=root/'source.csv';shutil.copyfile(Path(runtime['particle_source']['path']),source)
    runtime['particle_source']['path']=str(source)
    release_path=None
    if release:
        release_path=root/'declared-release.json'
        release_path.write_text('{"role":"inert-declared-release-fixture","native_executed":false}')
        runtime['particle_source']=dict(profile_id='inert-declared-release',particle_count=budget['pilot_authorization']['scope']['particle_count'],
            release_spec=dict(path=str(release_path),bytes=release_path.stat().st_size,sha256=file_sha256(release_path)))
        budget['pilot_authorization']['scope']['particle_source_profile_id']='inert-declared-release'
    authority=root/'budget.json';authority.write_text(json.dumps(budget),encoding='utf-8')
    runtime['engineering_budget']['path']=str(authority)
    runtime['engineering_budget']['sha256']=file_sha256(authority)
    resolved=root/'runtime.json';resolved.write_text(json.dumps(runtime),encoding='utf-8')
    options=dict(repo_root=REPO,budget_path=authority,project_id=PROJECT,solver='simion',
        runtime_profile_id=runtime['runtime_profile_id'],design_profile_id=runtime['design_profile_id'],
        particle_source_path=None if release else source,retention_class='compact',resolved_runtime=runtime)
    arguments=['--repo-root',str(REPO),'--budget',str(authority),'--project-id',PROJECT,'--solver','simion',
        '--runtime-profile-id',runtime['runtime_profile_id'],'--design-profile-id',runtime['design_profile_id'],
        '--retention-class','compact','--resolved-runtime-profile',str(resolved)]
    if not release:arguments+=['--particle-source',str(source)]
    return dict(runtime=runtime,budget=budget,source=source,authority=authority,resolved=resolved,
        release_path=release_path,options=options,arguments=arguments)


class BudgetOwnershipTests(unittest.TestCase):
    def test_one_policy_owner_existing_loader_and_old_entry_absence(self):
        from msplatform.inputs import rf_runtime
        self.assertIs(application.validate_resource_limits,contract.validate_resource_limits)
        self.assertIs(application.validate_budget_authorization,contract.validate_budget_authorization)
        self.assertIs(application._load,rf_runtime._load)
        self.assertIs(application._particle_count,rf_runtime._particle_count)
        self.assertEqual(contract.validate_analysis_budget.__module__,'msplatform.inputs.rf_budget')
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows.rf_resource_budget'))

    def test_actual_cli_preserves_receipt_and_source_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);case=budget_fixture(root)
            before={p:p.read_bytes() for p in (case['authority'],case['resolved'],case['source'])}
            output=root/'receipt.json'
            result=subprocess.run([sys.executable,'-I','-B','-m','msplatform.applications.rf_resource_budget',
                *case['arguments'],'--output',str(output)],cwd=root,capture_output=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(result.stdout.strip(),b'MULTIPOLE_RESOURCE_BUDGET=PASS PROJECT=rf_multipole_ion_optics SOLVER=simion')
            self.assertEqual(json.loads(output.read_text()),application.validate_pilot_budget(**case['options']))
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_authorization_remains_primary_even_with_alias_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            case=budget_fixture(Path(temporary));case['budget']['pilot_authorization']['authorized']=False
            case['authority'].write_text(json.dumps(case['budget']));case['resolved'].write_text(json.dumps(case['runtime']))
            before={p:p.read_bytes() for p in (case['authority'],case['resolved'],case['source'])}
            with self.assertRaisesRegex(ValueError,'not authorized'):
                application.main([*case['arguments'],'--output',str(case['authority'])])
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_receipt_refuses_exact_resolved_and_hardlink_input_aliases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);case=budget_fixture(root);(root/'nested').mkdir()
            before={p:p.read_bytes() for p in (case['authority'],case['resolved'],case['source'])}
            for source in before:
                link=root/('link-'+source.name);os.link(source,link)
                for output in (source,root/'nested'/'..'/source.name,link):
                    with self.subTest(output=output),redirect_stdout(io.StringIO()) as stdout:
                        with self.assertRaisesRegex(ValueError,'aliases a declared input'):
                            application.main([*case['arguments'],'--output',str(output)])
                        self.assertEqual(stdout.getvalue(),'')
                self.assertEqual(link.read_bytes(),before[source])
            self.assertEqual({p:p.read_bytes() for p in before},before)

    def test_release_declaration_is_not_sampled_or_overwritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            case=budget_fixture(Path(temporary),release=True);source=case['release_path'];before=source.read_bytes()
            with patch.object(application,'_particle_count',side_effect=AssertionError('release was rescanned')):
                with self.assertRaisesRegex(ValueError,'aliases a declared input'):
                    application.main([*case['arguments'],'--output',str(source)])
            self.assertEqual(source.read_bytes(),before)
