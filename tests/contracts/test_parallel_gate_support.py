"""Process-lifecycle regressions for budgeted gate orchestration.

Tests use mocked entry points or an isolated SQLite ledger with fixture telemetry;
they never touch the host ledger. Atomic accounting has separate scheduler tests.
"""

from __future__ import annotations

import os
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[2]
SUPPORT = ROOT / "tools/repository/parallel_gate_support.ps1"


def quote(value: str | Path) -> str:
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell Core is required")
class ParallelGateSupportTests(unittest.TestCase):
    def test_declared_native_resource_metadata_and_neighbor_isolation(self):
        script = self.prelude() + """
function Assert-HostResourceHeavyStage { param($Lease) $script:heavy += 1 }
$script:heavy=0
$resource=Get-GateResourceDeclaration -Name ordinary
if($resource.role-ne'GATE'-or$resource.stage-ne'ordinary'){throw 'default changed'}
foreach($bad in @(@{resource_role=''},@{resource_stage=''},@{resource_role='COMSOL'},
                  @{resource_role='SIMION';resource_stage='missing'})){
 $rejected=$false
 try { Get-GateResourceDeclaration -Name fixture -Metadata $bad|Out-Null } catch { $rejected=$true }
 if(-not$rejected){throw 'invalid resource declaration accepted'}
}
$before=[Environment]::GetEnvironmentVariable('SIMION_SOLVER_TEST_AUTHORIZED','Process')
Invoke-ResourceBudgetedGateAction -Name native -ResourceRole SIMION -ResourceStage pa_refine -Action {
 if([Environment]::GetEnvironmentVariable('SIMION_SOLVER_TEST_AUTHORIZED','Process')-ne$before){throw 'native opt-in leaked'}
}
Invoke-ResourceBudgetedGateAction -Name ordinary -Action {
 if([Environment]::GetEnvironmentVariable('SIMION_SOLVER_TEST_AUTHORIZED','Process')-ne$before){throw 'neighbor opt-in leaked'}
}
if($script:heavy-ne1-or$script:acquired-ne2-or$script:released-ne2){throw 'admission/release changed'}
Write-Output 'NATIVE_RESOURCE_METADATA=PASS'
"""
        self.assertIn('NATIVE_RESOURCE_METADATA=PASS', self.run_script(script).stdout)

    def test_native_resource_saved_request_worker_transport(self):
        with tempfile.TemporaryDirectory(prefix='gate_native_request_') as directory:
            request = Path(directory) / 'request.json'
            script = self.prelude() + f"""
. {quote(ROOT / 'tools/repository/gate_catalog_support.ps1')}
$item=@{{Name='native';Reason='contract';Run=$true;DependencyProfile='stdlib';RequiresStages=@();
 ResourceRole='SIMION';ResourceStage='pa_refine';Command=@{{runner='python';arguments=@('-c','pass')}}}}
$request=New-ResolvedGateStageRequest -Items @($item) -PythonExe {quote(sys.executable)}
$request|ConvertTo-Json -Depth 32|Set-Content -LiteralPath {quote(request)} -Encoding utf8
$loaded=Get-Content -LiteralPath {quote(request)} -Raw|ConvertFrom-Json
if($loaded.stages[0].resource_role-ne'SIMION'-or$loaded.stages[0].resource_stage-ne'pa_refine'){{throw 'saved declaration lost'}}
function Invoke-LoggedGateStage {{param($Name,$LogPath,$Action) & $Action}}
function Invoke-RecordedGateStage {{param($Name,$Reason,$ResourceRole,$ResourceStage,$Action)
 if($ResourceRole-ne'SIMION'-or$ResourceStage-ne'pa_refine'){{throw 'worker declaration lost'}}
 Write-Output 'NATIVE_WORKER_TRANSPORT=PASS'
}}
Invoke-ResolvedGateStage -RepoRoot {quote(ROOT)} -Stage native -RequestPath {quote(request)} -LogPath {quote(Path(directory) / 'worker.log')}
"""
            self.assertIn('NATIVE_WORKER_TRANSPORT=PASS', self.run_script(script).stdout)

    def test_native_fixture_io_mode_is_explicit_and_executable_scoped(self):
        from unittest.mock import Mock, patch
        from tests.simion import test_dirichlet_patch_basis as fixture
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(fixture, "SIMION", root / "configured" / "simion.exe"))
        native = [str(fixture.SIMION), '--nogui', '--noprompt', 'lua', 'owned.lua', 'same-input']
        self.assertEqual(fixture._fixture_execution_command(native, disable_async_io=False), native)
        actual = fixture._fixture_execution_command(native, disable_async_io=True)
        self.assertEqual(actual[:3] + actual[5:], native)
        self.assertEqual(actual[3:5], ['--lua', fixture._ASYNC_IO_PRELUDE])
        for command in ([sys.executable, '-c', 'pass'], ['pwsh', '-Command', 'exit 0'],
                        [str(root / 'unowned' / 'simion.exe'), *native[1:]]):
            self.assertEqual(fixture._fixture_execution_command(command, disable_async_io=False), command)
            with self.assertRaisesRegex(ValueError, 'configured SIMION'):
                fixture._fixture_execution_command(command, disable_async_io=True)
        with self.assertRaisesRegex(ValueError, 'headless SIMION'):
            fixture._fixture_execution_command([native[0], 'lua', 'owned.lua'], disable_async_io=True)
        with self.assertRaisesRegex(ValueError, 'conflicts'):
            fixture._fixture_execution_command(actual, disable_async_io=True)
        process = Mock(pid=123, returncode=0)
        process.poll.return_value = 0
        process.communicate.return_value = (b'ASYNC_IO_CONTROL applied=false', b'')
        process._handle = 123
        with patch.object(fixture.subprocess, 'Popen', return_value=process) as launch, \
                patch.object(fixture.fixture_process, '_creation_filetime', return_value=123), \
                patch.object(fixture, '_save_native_evidence') as save:
            fixture.run_native_fixture(native, root=root, disable_async_io=True)
        self.assertEqual(launch.call_args.args[0], actual)
        metadata = save.call_args.args[2]
        self.assertEqual(metadata['original_command'], native)
        self.assertEqual(metadata['command'], actual)
        self.assertEqual(metadata['io_mode'], 'explicit_async_disabled')
        self.assertEqual(metadata['control_lua_prelude'], fixture._ASYNC_IO_PRELUDE)

    def test_native_fixture_checkpoint_and_timeout_primary_evidence(self):
        from unittest.mock import Mock, patch
        from tests.simion import test_dirichlet_patch_basis as fixture
        with tempfile.TemporaryDirectory(prefix='dirichlet_diagnostic_negative_') as directory:
            root = Path(directory)
            observed, identity = fixture._instrument_builder(root)
            self.assertTrue(identity['restored_bytes_equal'])
            self.assertEqual(identity['anchor_counts'], [1, 1, 2, 1, 1, 1])
            self.assertIn(b'io.stdout:flush()', observed.read_bytes())
            with patch.dict(os.environ, {}, clear=True), patch.object(fixture, 'ensure_heavy_entry') as grant:
                with self.assertRaisesRegex(RuntimeError, 'declared public SIMION/pa_refine'):
                    fixture.DirichletPatchBasisTest.setUpClass()
                grant.assert_not_called()
            (root / 'donor.pa').write_bytes(b'INERT_NOT_NATIVE_PA')
            result = fixture.run_native_fixture([sys.executable, '-c', "print('PURE_CHILD')"], root=root)
            self.assertIn('PURE_CHILD', result.stdout)
            process = Mock(returncode=9)
            process.poll.return_value = 9
            process.kill.side_effect = OSError('KILL_SECONDARY')
            process.communicate.side_effect = OSError('DRAIN_SECONDARY')
            primary = subprocess.TimeoutExpired(['owned-fixture'], 120, output=b'PARTIAL')
            fixture._stop_timed_out_child(process, primary, {'secondary_errors': []})
            self.assertIn('KILL_SECONDARY', str(primary.__notes__))
            self.assertIn('DRAIN_SECONDARY', str(primary.__notes__))
            with patch.object(fixture, '_save_native_evidence', side_effect=OSError('SAVE_SECONDARY')):
                with self.assertRaises(subprocess.TimeoutExpired) as caught:
                    fixture.run_native_fixture([sys.executable, '-u', '-c',
                        "import time; print('BEFORE_TIMEOUT', flush=True); time.sleep(10)"],
                        root=root, timeout=0.8)
            self.assertIn(b'BEFORE_TIMEOUT', caught.exception.output)
            self.assertIn('SAVE_SECONDARY', str(caught.exception.__notes__))
            process = Mock(pid=123, returncode=0)
            process.stdout.close.side_effect = OSError('CLOSE_SECONDARY')
            process.poll.return_value = 0
            primary = subprocess.TimeoutExpired(['owned-fixture'], 120, output=b'RAW_PARTIAL')
            process.communicate.side_effect = [primary, (b'RAW_PARTIAL', b'')]
            with patch.object(fixture.subprocess, 'Popen', return_value=process), \
                    patch.object(fixture.fixture_process, '_creation_filetime', return_value=123), \
                    patch.object(fixture, '_save_native_evidence') as save:
                with self.assertRaises(subprocess.TimeoutExpired) as caught:
                    fixture.run_native_fixture(['owned-fixture'], root=root)
            self.assertIs(caught.exception, primary)
            self.assertIn('CLOSE_SECONDARY', str(primary.__notes__))
            save.assert_called_once()

    def test_single_inline_stage_preserves_real_outcomes(self):
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary.json"
            self.run_script(self.prelude() + f'''
$items=@([pscustomobject]@{{Name='inline_probe';Run=$true;Reason='fixture';RequiresStages=@()}})
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try{{Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 1 -Summary $summary -GateScriptPath {quote(SUPPORT)} -PythonExe {quote(sys.executable)} -ChildBaseArguments @() -TempNamePrefix gate_inline_probe_ -FailureMessage failed -InvokeSkipStage {{throw 'unexpected skip'}} -InvokeInlineStage {{
 Invoke-RecordedGateStage -Name inline_probe -Reason fixture -Summary $summary -Action {{
  & {quote(sys.executable)} -m tools.repository.gate_unittest tests.contracts.test_gate_outcome_report
  if($LASTEXITCODE){{throw 'real unittest failed'}}
 }}
}}}}catch{{$failure=$_;throw}}finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
            stage = json.loads(summary.read_text(encoding="utf-8-sig"))["stages"][0]
            self.assertEqual(stage["status"], "PASS")
            self.assertEqual(stage["test_outcome_invocations"][-1]["tests_run"], 7)
            self.assertEqual(len(stage["test_outcomes"]), 7)
            self.assertTrue(all(row["outcome"] == "success" for row in stage["test_outcomes"]))

    def test_real_unittest_outcomes_survive_successful_group_cleanup(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "test_probe.py").write_text(
                "import unittest\nclass Probe(unittest.TestCase):\n"
                " def test_ok(self): pass\n"
                " @unittest.skip('explicit missing fixture')\n"
                " def test_skip(self): pass\n", encoding="utf-8")
            child = root / "child.ps1"
            child.write_text(f'''
param($InternalStage,$InternalLogPath)
$env:PYTHONPATH={quote(ROOT)}
Set-Location -LiteralPath {quote(root)}
& {quote(sys.executable)} -m tools.repository.gate_unittest test_probe *> $InternalLogPath
exit $LASTEXITCODE
''', encoding="utf-8")
            summary = root / "summary.json"
            self.run_script(self.prelude() + f'''
$env:TEMP={quote(root)};$env:TMP={quote(root)}
$items=@('outcome_probe','second_probe')|ForEach-Object{{[pscustomobject]@{{Name=$_;Run=$true;Reason='fixture';RequiresStages=@()}}}}
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try{{Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} -ChildBaseArguments @() -TempNamePrefix gate_outcome_probe_ -FailureMessage failed -InvokeSkipStage {{throw 'unexpected skip'}} -InvokeInlineStage {{throw 'unexpected fallback'}}}}
catch{{$failure=$_;throw}}finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
            stage = json.loads(summary.read_text(encoding="utf-8-sig"))["stages"][0]
            self.assertEqual(stage["status"], "PASS")
            self.assertEqual([row["outcome"] for row in stage["test_outcomes"]], ["success", "skip"])
            self.assertEqual(stage["test_outcomes"][1]["reason"], "explicit missing fixture")
            self.assertTrue(all(row["identity_status"] == "known" for row in stage["test_outcomes"]))
            self.assertEqual(stage["test_outcome_invocations"][-1]["record_count"], 2)
            self.assertFalse(Path(stage["log_path"]).exists())

    def test_outcome_transport_preserves_entities_and_rejects_incomplete_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [dict(schema_version=1, invocation_id="one", seq=index,
                         test_key=f"tests/components/{owner}/test_same.py::Probe.test_x",
                         entity_kind="test", outcome="skip", reason="no fixture")
                    for index, owner in enumerate(("a", "b"), 1)]
            receipts = [dict(schema_version=1, invocation_id="one", event="started"),
                        dict(schema_version=1, invocation_id="one", event="completed",
                             completed=True, record_count=2, tests_run=2,
                             status="success", outcome_counts={"skip": 2})]
            lines = ["TEST_OUTCOME_INVOCATION_JSON=" + json.dumps(receipts[0])]
            lines += ["TEST_OUTCOME_JSON=" + json.dumps(row) for row in rows]
            lines += ["TEST_OUTCOME_INVOCATION_JSON=" + json.dumps(receipts[1])]
            (root / "valid.log").write_text("\n".join(lines), encoding="utf-8")
            (root / "truncated.log").write_text("\n".join(lines[:-1]), encoding="utf-8")
            (root / "bad.log").write_text("TEST_OUTCOME_JSON={broken", encoding="utf-8")
            for field, value in (("tests_run", 3), ("event", "unknown"), ("outcome_counts", {"skip": 1})):
                damaged = dict(receipts[1], **{field: value})
                (root / (field + ".log")).write_text("\n".join([
                    *lines[:-1], "TEST_OUTCOME_INVOCATION_JSON=" + json.dumps(damaged)]), encoding="utf-8")
            output = root / "result.json"
            self.run_script(self.prelude() + f'''
$result=Read-GateTestOutcomeEvidence -LogPath {quote(root / 'valid.log')} -Stage actual_owner
$command=@{{runner='python';arguments=@('-m','tools.repository.gate_unittest','test_probe')}}
if(-not(Test-GateItemUnittestCommand -Item @{{Command=$command}})){{throw 'hash command lost'}}
if(-not(Test-GateItemUnittestCommand -Item ([pscustomobject]@{{Command=$command}}))){{throw 'object command lost'}}
$rejected=@()
foreach($path in @({quote(root / 'truncated.log')},{quote(root / 'bad.log')},{quote(root / 'tests_run.log')},{quote(root / 'event.log')},{quote(root / 'outcome_counts.log')})){{
 try{{Read-GateTestOutcomeEvidence -LogPath $path -Stage actual_owner;throw 'accepted bad evidence'}}
 catch{{if($_.Exception.Message-eq'accepted bad evidence'){{throw}};$rejected+=$path}}
}}
try{{Read-GateTestOutcomeEvidence -Lines @() -Stage actual_owner -RequireInvocation;throw 'accepted missing invocation'}}
catch{{if($_.Exception.Message-eq'accepted missing invocation'){{throw}};$rejected+='missing_invocation'}}
@{{evidence=$result;rejected=$rejected}}|ConvertTo-Json -Depth 16|Set-Content -LiteralPath {quote(output)} -Encoding utf8
''')
            result = json.loads(output.read_text(encoding="utf-8-sig"))
            self.assertEqual(len(result["rejected"]), 6)
            actual = result["evidence"]["outcomes"]
            self.assertEqual([row["test_key"] for row in actual], [row["test_key"] for row in rows])
            self.assertEqual([row["reason"] for row in actual], ["no fixture"] * 2)
            self.assertTrue(all(row["stage"] == "actual_owner" for row in actual))

    def plan_transport_fixture(self, *, git=False):
        temporary=tempfile.TemporaryDirectory(prefix="resolved_software_plan_")
        self.addCleanup(temporary.cleanup)
        base=Path(temporary.name);root=base/"checkout";common=root/"tools/repository"
        common.mkdir(parents=True)
        for name in ("verify.ps1","gate_catalog_support.ps1","parallel_gate_support.ps1","gate_outcome_report.py"):
            shutil.copyfile(ROOT/"tools/repository"/name,common/name)
        preflight = root / "src/msplatform/execution/resources/require_powershell7.ps1"
        preflight.parent.mkdir(parents=True)
        (root / "src/msplatform/components").mkdir(parents=True)
        shutil.copyfile(ROOT / preflight.relative_to(root), preflight)
        process_support = root / "src/msplatform/execution/resources/resource_process_support.ps1"
        shutil.copyfile(ROOT / process_support.relative_to(root), process_support)
        with (common/"gate_catalog_support.ps1").open("a",encoding="utf-8",newline="\n") as stream:
            stream.write("\n$script:originalCatalogReader=${function:Read-GateCatalog}\nfunction Read-GateCatalog {param($RepoRoot);Add-Content -LiteralPath $env:PLAN_READ_COUNT -Value 'read';& $script:originalCatalogReader -RepoRoot $RepoRoot}\n")
        (common/"host_execution_lease.ps1").write_text("function Get-HostResourceBudget {param($Role,$Stage) @{}}\nfunction Enter-HostResourceStage {param($Role,$Stage,$Budget);Add-Content -LiteralPath $env:PLAN_ADMISSION_COUNT -Value 'enter';@{}}\nfunction Exit-HostResourceStage {param($Lease)}\n",encoding="utf-8",newline="\n")
        (common/"verify_repository_hygiene.ps1").write_text("Write-Output 'HYGIENE_ONCE'\n",encoding="utf-8")
        (common/"verify_documentation.ps1").write_text("param($PythonExe,[switch]$StructureOnly,[string[]]$ChangedPath)\nWrite-Output 'DOCUMENTATION_ONCE'\n",encoding="utf-8")
        for name in ("verify_repository_text_bytes","verify_development_standards"):
            (common/(name+".py")).write_text("print('GLOBAL_CHECK')\n",encoding="utf-8")
        for name in ("a","b"):
            (common/("fixture_"+name+".py")).write_text(
                "import os\nfrom pathlib import Path\np=Path(os.environ['PLAN_EVENTS'])\n"
                f"with p.open('a',encoding='utf-8') as stream: stream.write('{name}\\n')\n"
                f"print('EXECUTED_{name}')\n"+("raise SystemExit(int(os.environ.get('PLAN_FAIL','0')))\n" if name=="a" else ""),
                encoding="utf-8",newline="\n")
        routes=[{"stage":"fixture_"+name,"owner":"fixture_group","dependency_profile":"stdlib",
            "matches":[{"exact":"fixture.policy","reason":"fixture"}],
            "command":{"runner":"python","arguments":["tools/repository/fixture_"+name+".py"]}} for name in ("a","b")]
        (common/"gate_catalog.json").write_text(json.dumps({"schema_version":2,"role":"repository_gate_catalog","routes":routes}),encoding="utf-8",newline="\n")
        (root/"fixture.policy").write_text("selected input\n",encoding="utf-8",newline="\n")
        (root/".gitignore").write_text(".venv/\n__pycache__/\n.ruff_cache/\n",encoding="utf-8",newline="\n")
        if git:
            for command in (["git","init","--quiet"],["git","add","."],
                ["git","-c","user.name=Test","-c","user.email=test@example.invalid","commit","--quiet","-m","Fixture"]):
                subprocess.run(command,cwd=root,capture_output=True,check=True,timeout=30)
        environment={**os.environ,"PLAN_READ_COUNT":str(base/"catalog_reads"),"PLAN_ADMISSION_COUNT":str(base/"admissions"),"PLAN_EVENTS":str(base/"events")}
        environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",None)
        return base,root,environment

    def invoke_plan_fixture(self, root, environment, *arguments):
        return subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(root/"tools/repository/verify.ps1"),
            "-MaxConcurrency","1",*map(str,arguments)],cwd=root,env=environment,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)

    def workflow_step_script(self, *, scope=False):
        text=(ROOT/".github/workflows/lightweight-gate.yml").read_text(encoding="utf-8-sig")
        job=text.split("  changed_scope:\n",1)[1].split("  repository_scope:\n",1)[0]
        steps=re.split(r"(?m)^      - ",job)[1:]
        selected=[step for step in steps if ("        id: scope\n" in step if scope
                  else "        run: &gate_command |\n" in step)]
        self.assertEqual(len(selected),1,"actual workflow step is missing or ambiguous")
        body=selected[0].split("        run: |\n" if scope else "        run: &gate_command |\n",1)[1]
        return "\n".join(line[10:] if line.startswith("          ") else line
                         for line in body.splitlines())+"\n"

    def invoke_workflow_scope(self, root, environment, destination, *, event, before, after, comparison=""):
        destination.mkdir()
        script=destination/"scope.ps1"
        script.write_text(self.workflow_step_script(scope=True),encoding="utf-8",newline="\n")
        env={**environment,"RUNNER_TEMP":str(destination),"GITHUB_OUTPUT":str(destination/"outputs"),
             "PUBLIC_GATE_EVENT_NAME":event,"PUBLIC_GATE_PUSH_BEFORE":before,
             "PUBLIC_GATE_COMPARISON_BASE":comparison,"PUBLIC_GATE_AFTER":after,
             "PUBLIC_GATE_WORKERS":"4","PUBLIC_GATE_RESOURCE_WAIT_TIMEOUT_SECONDS":"1800",
             "PUBLIC_GATE_ACTUAL_SOURCE_SHA":after,
             "PUBLIC_GATE_SCOPE_FILE":"changed_scope.json","PUBLIC_GATE_OUTPUT_PREFIX":"changed",
             "PATH":str(Path(sys.executable).parent)+os.pathsep+environment["PATH"]}
        result=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(script)],cwd=root,env=env,
            capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
        return result,env

    def test_workflow_retires_completed_cross_source_baseline_without_removing_routes(self):
        workflow=(ROOT/".github/workflows/lightweight-gate.yml").read_text(encoding="utf-8-sig")
        self.assertNotRegex(workflow, r"(?m)^\s+source_ref:")
        self.assertIn("inputs.owner == ''",workflow)
        self.assertIn("inputs.comparison_base == '' || inputs.owner != ''",workflow)
        self.assertIn("owner and comparison_base are mutually exclusive.",workflow)

    def test_workflow_manual_comparison_matches_push_plan_and_propagates_real_failure(self):
        base,root,environment=self.plan_transport_fixture(git=True)
        retired = root / "before name.txt"
        retired.write_text("relocated input\n", encoding="utf-8")
        author = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        for command in (["git", "add", "-A"], [*author, "commit", "--quiet", "--amend", "--no-edit"]):
            subprocess.run(command, cwd=root, capture_output=True, check=True, timeout=30)
        before=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True,encoding="utf-8",timeout=30).strip()
        retired.rename(root / "after name.txt")
        (root/"fixture.policy").write_text("changed selection\n",encoding="utf-8")
        for command in (["git", "add", "-A"], [*author, "commit", "--quiet", "-m", "Changed"]):
            subprocess.run(command,cwd=root,capture_output=True,check=True,timeout=30)
        after=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True,encoding="utf-8",timeout=30).strip()
        plans=[]
        for event in ("push","workflow_dispatch"):
            destination=base/event
            result,env=self.invoke_workflow_scope(root,environment,destination,event=event,before=before,
                after=after,comparison=before if event=="workflow_dispatch" else "")
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            if event == "push":
                push_env = dict(env, PLAN_EVENTS=str(destination / "events"),
                                PLAN_ADMISSION_COUNT=str(destination / "admissions"))
            plans.append(json.loads((destination/"software_gate_plan.json").read_text(encoding="utf-8-sig")))
            self.assertEqual(plans[-1]["resource_context"]["requested_workers"], 4)
            self.assertEqual(plans[-1]["resource_context"]["wait_timeout_seconds"], 1800)
            status = {"fixture.policy": "M", "before name.txt": "D", "after name.txt": "A"}
            self.assertEqual(plans[-1]["selection"]["changed_status"], status)
            self.assertEqual(json.loads((destination/"changed_scope.json").read_text(encoding="utf-8-sig")),
                             {"full_scope":False,"changed_paths":sorted(status)})
            text_bytes, = [row for row in plans[-1]["stages"] if row["name"] == "repository_text_bytes"]
            self.assertEqual(text_bytes["command"]["arguments"][1::2], ["--path"] * len(status))
            self.assertCountEqual(text_bytes["command"]["arguments"][2::2], status)
            self.assertIn("dependency_profile=stdlib",(destination/"outputs").read_text(encoding="utf-8-sig"))
        self.assertEqual(plans[0]["selection"],plans[1]["selection"])
        self.assertEqual(plans[0]["stages"],plans[1]["stages"])

        self.assertFalse((base/"admissions").exists())
        env["PLAN_FAIL"]="7"
        script=destination/"execute.ps1"
        script.write_text(self.workflow_step_script(),encoding="utf-8",newline="\n")
        executed=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(script)],cwd=root,env=env,
            capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
        self.assertNotEqual(executed.returncode,0,executed.stdout+executed.stderr)
        timing=json.loads((destination/"changed_gate_command_timing.json").read_text())
        self.assertEqual(timing["exit_code"],executed.returncode)
        self.assertEqual(timing["source_sha"],after)
        self.assertNotIn("requested_source_ref",timing)
        self.assertEqual(timing["wait_policy"],"finite_resource_wait_deadline")
        self.assertEqual(json.loads((destination/"changed_gate_summary.json").read_text(encoding="utf-8-sig"))["status"],"FAIL")

        # Execute the untouched push plan, making only its outcome artifact unwritable.
        destination = base / "push"
        self.assertFalse((destination / "changed_gate_summary.json").exists())
        (destination / "changed_gate_test_outcomes.json").mkdir()
        script = destination / "execute.ps1"
        script.write_text(self.workflow_step_script(), encoding="utf-8", newline="\n")
        evidence_failed = subprocess.run(
            [shutil.which("pwsh"), "-NoProfile", "-File", str(script)], cwd=root, env=push_env,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(evidence_failed.returncode, 1)
        timing = json.loads((destination / "changed_gate_command_timing.json").read_text())
        self.assertEqual(timing["exit_code"], 0, "execution succeeded; only evidence failed")
        self.assertEqual(timing["evidence_exit_code"], 1)
        self.assertIn(timing["summary_observation_error"]["type"], ("IsADirectoryError", "PermissionError"))
        self.assertEqual((base/"catalog_reads").read_text().splitlines(),["read","read"])

    def test_workflow_explicit_bad_or_unavailable_base_fails_before_planning(self):
        base,root,environment=self.plan_transport_fixture(git=True)
        after=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True,encoding="utf-8",timeout=30).strip()
        marker=base/"injected"
        malformed = "comparison_base must be a nonzero 40-hex commit."
        cases = (
            ("0" * 40, malformed),
            ("not-a-commit", malformed),
            ("f" * 40, "comparison_base commit is unavailable; refusing a different scope."),
            ("';New-Item '" + str(marker) + "';#", malformed),
            (after, "comparison_base diff is empty; refusing a different scope."),
        )
        for index, (value, reason) in enumerate(cases):
            with self.subTest(value=value):
                output=base/("bad_"+str(index))
                result,_=self.invoke_workflow_scope(root,environment,output,event="workflow_dispatch",
                    before=after,after=after,comparison=value)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertFalse((output/"changed_scope.json").exists())
                self.assertFalse((output/"software_gate_plan.json").exists())
                self.assertFalse((base/"catalog_reads").exists())
                self.assertFalse((base/"admissions").exists())
                self.assertFalse(marker.exists())
        workflow=(ROOT/".github/workflows/lightweight-gate.yml").read_text(encoding="utf-8-sig")
        self.assertRegex(workflow,r"(?s)comparison_base:.*?required: false.*?type: string.*?default: ''")
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.comparison_base == ''",workflow)
        self.assertNotIn("${{",self.workflow_step_script(scope=True))

    def test_workflow_comparison_fetches_only_requested_shallow_base(self):
        base,root,environment=self.plan_transport_fixture(git=True)
        before=subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True,encoding="utf-8",timeout=30).strip()
        revisions=[]
        for value in ("middle","after"):
            (root/"fixture.policy").write_text(value+"\n",encoding="utf-8")
            for command in (["git","add","fixture.policy"],["git","-c","user.name=Test","-c","user.email=test@example.invalid","commit","--quiet","-m",value]):
                subprocess.run(command,cwd=root,capture_output=True,check=True,timeout=30)
            revisions.append(subprocess.check_output(["git","rev-parse","HEAD"],cwd=root,text=True,encoding="utf-8",timeout=30).strip())
        origin=base/"origin.git";checkout=base/"shallow"
        subprocess.run(["git","clone","--bare","--quiet",str(root),str(origin)],cwd=base,check=True,capture_output=True,timeout=30)
        subprocess.run(["git","clone","--quiet","--depth=1",origin.as_uri(),str(checkout)],cwd=base,check=True,capture_output=True,timeout=30)
        (checkout/"src/msplatform/components").mkdir(parents=True)
        missing=subprocess.run(["git","cat-file","-e",before+"^{commit}"],cwd=checkout,capture_output=True,timeout=30)
        self.assertNotEqual(missing.returncode,0)
        trace=base/"git_trace.txt"
        result,_=self.invoke_workflow_scope(checkout,{**environment,"GIT_TRACE":str(trace)},base/"fetched",
            event="workflow_dispatch",before="",after=revisions[-1],comparison=before)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(subprocess.run(["git","cat-file","-e",before+"^{commit}"],cwd=checkout,capture_output=True,timeout=30).returncode,0)
        self.assertNotEqual(subprocess.run(["git","cat-file","-e",revisions[0]+"^{commit}"],cwd=checkout,capture_output=True,timeout=30).returncode,0)
        fetches=[line for line in trace.read_text(encoding="utf-8").splitlines() if "built-in: git fetch " in line]
        self.assertEqual(len(fetches),1)
        self.assertIn("fetch --no-tags --depth=1 origin "+before,fetches[0])

    def test_root_consumes_one_plan_with_scope_failure_policy_and_explicit_summary(self):
        base,root,environment=self.plan_transport_fixture()
        for scope in ("Changed","Owner","Repository"):
            with self.subTest(scope=scope):
                reads, events = base/(scope+".reads"), base/(scope+".events")
                case_env = dict(environment, PLAN_FAIL="7", PLAN_READ_COUNT=str(reads),
                                PLAN_ADMISSION_COUNT=str(base/(scope+".admissions")), PLAN_EVENTS=str(events))
                plan=base/(scope+".plan.json");summary=base/(scope+".summary.json")
                selection=["-Scope",scope]+(["-ChangedPath","fixture.policy"] if scope=="Changed" else ["-Owner","fixture_group"] if scope=="Owner" else [])
                prepared=self.invoke_plan_fixture(root,case_env,"-PythonExe",sys.executable,"-PlanOnly","-PlanPath",plan,*selection)
                self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
                request=json.loads(plan.read_text(encoding="utf-8-sig"))
                self.assertEqual(request["selection"]["scope"],scope)
                self.assertTrue(all({"dependency_profile","requires_stages","selected"}<=row.keys() for row in request["stages"]))
                if scope == "Changed":
                    (root/".venv").mkdir()
                    (root/".venv/installed.py").write_text("# ignored dependency installation\n",encoding="utf-8")
                result=self.invoke_plan_fixture(root,case_env,"-PlanPath",plan,"-SummaryPath",summary)
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                document=json.loads(summary.read_text(encoding="utf-8-sig"))
                self.assertEqual((document["gate"],document["scope"],document["status"]),("software_verification",scope,"FAIL"))
                self.assertEqual(document["owner"],["fixture_group"] if scope=="Owner" else [])
                self.assertEqual(reads.read_text().splitlines(),["read"])
                self.assertEqual(events.read_text().splitlines(),["a","b"] if scope=="Repository" else ["a"])
                self.assertIn("GATE_FIRST_FAILURE",result.stdout+result.stderr)

    def test_plan_resource_context_overrides_fail_before_admission(self):
        base,root,environment=self.plan_transport_fixture()
        plan=base/"plan.json"
        prepared=self.invoke_plan_fixture(root,environment,"-PythonExe",sys.executable,
            "-PlanOnly","-PlanPath",plan,"-ChangedPath","fixture.policy")
        self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
        for parameter, value in (("MaxConcurrency", "2"), ("ResourceWaitTimeoutSeconds", "1")):
            with self.subTest(parameter=parameter):
                summary=base/(parameter+".json")
                result=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(root/"tools/repository/verify.ps1"),
                    "-PlanPath",str(plan),"-"+parameter,value,"-SummaryPath",str(summary)],
                    cwd=root,env=environment,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
                self.assertNotEqual(result.returncode,0,result.stdout+result.stderr)
                self.assertIn("PlanPath execution cannot change resource context: "+parameter,
                    result.stdout+result.stderr)
                self.assertFalse(summary.exists())
                self.assertFalse((base/"admissions").exists())
                self.assertFalse((base/"events").exists())
        self.assertEqual((base/"catalog_reads").read_text().splitlines(),["read"])

    def test_plan_checkout_facts_ignore_installation_but_reject_changed_inputs_and_head(self):
        base,root,environment=self.plan_transport_fixture(git=True)
        plan=base/"plan.json"
        added = "测试资源.py"
        (root / added).write_text("# untracked source\n", encoding="utf-8")
        prepared=self.invoke_plan_fixture(root,environment,"-PythonExe",sys.executable,"-PlanOnly","-PlanPath",plan,"-ChangedPath","fixture.policy")
        self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
        checkout = json.loads(plan.read_text(encoding="utf-8-sig"))["checkout"]
        self.assertEqual(checkout["dirty_paths"], [added])
        self.assertTrue(checkout["files"][added]["exists"])
        (root/".venv").mkdir();(root/".venv/installed.py").write_text("# ignored installation\n",encoding="utf-8")
        result=self.invoke_plan_fixture(root,environment,"-PlanPath",plan,"-SummaryPath",base/"valid.json")
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        before=(base/"admissions").read_bytes()
        for relative in ("tools/repository/fixture_a.py","tools/repository/gate_catalog.json","fixture.policy"):
            path=root/relative;original=path.read_bytes();path.write_bytes(original+b"\n")
            rejected=self.invoke_plan_fixture(root,environment,"-PlanPath",plan,"-SummaryPath",base/(path.name+".json"))
            self.assertNotEqual(rejected.returncode,0)
            self.assertIn("create a new plan",rejected.stdout+rejected.stderr)
            self.assertEqual((base/"admissions").read_bytes(),before)
            path.write_bytes(original)
        (root/"later.txt").write_text("new revision\n",encoding="utf-8")
        subprocess.run(["git","add","later.txt"],cwd=root,check=True,capture_output=True,timeout=30)
        subprocess.run(["git","-c","user.name=Test","-c","user.email=test@example.invalid","commit","--quiet","-m","Later"],cwd=root,check=True,capture_output=True,timeout=30)
        rejected=self.invoke_plan_fixture(root,environment,"-PlanPath",plan,"-SummaryPath",base/"later_summary.json")
        self.assertNotEqual(rejected.returncode,0)
        self.assertEqual((base/"admissions").read_bytes(),before)
        self.assertEqual((base/"catalog_reads").read_text().splitlines(),["read"])

    def test_no_git_plan_rejects_changed_source_and_another_checkout(self):
        base,root,environment=self.plan_transport_fixture()
        plan=base/"plan.json"
        prepared=self.invoke_plan_fixture(root,environment,"-PythonExe",sys.executable,"-PlanOnly","-PlanPath",plan,"-ChangedPath","fixture.policy")
        self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
        with (root/"tools/repository/fixture_a.py").open("a",encoding="utf-8") as stream:
            stream.write("# changed after planning\n")
        rejected=self.invoke_plan_fixture(root,environment,"-PlanPath",plan,"-SummaryPath",base/"stale.json")
        self.assertNotEqual(rejected.returncode,0)
        self.assertIn("create a new plan",rejected.stdout+rejected.stderr)
        self.assertFalse((base/"admissions").exists())
        other,checkout,other_environment=self.plan_transport_fixture()
        rejected=self.invoke_plan_fixture(checkout,other_environment,"-PlanPath",plan,"-SummaryPath",other/"other.json")
        self.assertNotEqual(rejected.returncode,0)
        self.assertIn("another checkout",rejected.stdout+rejected.stderr)
        self.assertFalse((other/"admissions").exists())

    def test_ready_dependencies_fail_fast_and_natural_completion(self) -> None:
        for concurrency, stop, first in ((1, True, 'fail'), (2, True, 'fail'),
                                         (1, False, 'fail'), (2, False, 'fail'),
                                         (2, False, 'pass'), (2, True, 'missing_zero'),
                                         (2, False, 'launchfail')):
            with self.subTest(concurrency=concurrency, stop=stop, first=first), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                child = root / 'child.ps1'
                child.write_text(r'''
param($Root,$First,[int]$Concurrency,$InternalStage,$InternalLogPath)
function Wait-FixtureSignal {
 param($Path)
 $wait=[Diagnostics.Stopwatch]::StartNew()
 while(-not(Test-Path -LiteralPath $Path)){
  # A missing test protocol event fails naturally before run_script's existing
  # 30-second limit; it is not a scheduler budget or a healthy-worker kill.
  if($wait.Elapsed.TotalSeconds-ge20){throw "Fixture signal was not published: $Path"}
  Start-Sleep -Milliseconds 20
 }
}
if($InternalStage-eq'first'){
 if($Concurrency-gt1){Wait-FixtureSignal (Join-Path $Root 'slow_started')}
 if($First-eq'missing_zero'){exit 0}
 if($First-eq'pass'){Set-Content -LiteralPath (Join-Path $Root 'first_done') -Value done}
}
if($InternalStage-eq'slow'){
 Set-Content -LiteralPath (Join-Path $Root 'slow_started') -Value started
 Wait-FixtureSignal (Join-Path $Root 'first_collected')
 Set-Content -LiteralPath (Join-Path $Root 'slow_done') -Value done
}
if($InternalStage-eq'first'-and$First-eq'fail'){
 Set-Content -LiteralPath $InternalLogPath -Value @('TEST_FAILURE_IMMEDIATE=probe','traceback detail','TEST_FAILURE_IMMEDIATE_END','TEST_DURATION_SECONDS=0.125000 TEST=probe')
 Start-Sleep -Milliseconds 300
}else{Set-Content -LiteralPath $InternalLogPath -Value $InternalStage}
if($InternalStage-eq'dependent'-and-not(Test-Path (Join-Path $Root 'first_done'))){exit 9}
if($InternalStage-eq'first'-and$First-eq'fail'){exit 7}
''', encoding='utf-8')
                summary = root / 'summary.json'
                completed = self.run_script(self.prelude() + f'''
$env:TEMP={quote(root)};$env:TMP={quote(root)}
# Preserve the actual public writer, then signal only its recorded terminal fact.
$script:writeFixtureStageResult=${{function:Set-GateStageResult}}
function Set-GateStageResult {{
 param($Summary,[string]$Name,[Collections.IDictionary]$Result)
 & $script:writeFixtureStageResult @PSBoundParameters
 if($Name-eq'first'-and$Result.Contains('status')-and$Result.status-in@('PASS','FAIL','INTERRUPTED')){{
  Set-Content -LiteralPath {quote(root / 'first_collected')} -Value $Result.status
 }}
}}
if({quote(first)}-eq'launchfail'){{
 function Start-Process {{
  param($FilePath,$ArgumentList,$WindowStyle,[switch]$PassThru)
  if($ArgumentList-match '"-InternalStage" "first"'){{throw 'LAUNCH_FAILURE'}}
  Microsoft.PowerShell.Management\Start-Process @PSBoundParameters
 }}
}}
$items=@(
 [pscustomobject]@{{Name='first';Run=$true;Reason='fixture';RequiresStages=@()}},
 [pscustomobject]@{{Name='slow';Run=$true;Reason='fixture';RequiresStages=@()}},
 [pscustomobject]@{{Name='dependent';Run=$true;Reason='fixture';RequiresStages=@('first')}},
 [pscustomobject]@{{Name='late';Run=$true;Reason='fixture';RequiresStages=@()}}
)
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try {{
 Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency {concurrency} -StopOnFailure:${str(stop).lower()} -Summary $summary `
  -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} -ChildBaseArguments @('-Root',{quote(root)},'-First',{quote(first)},'-Concurrency','{concurrency}') `
  -TempNamePrefix gate_fixture_ -FailureMessage failed -InvokeSkipStage {{throw 'unexpected skip'}} `
  -InvokeInlineStage {{Set-Content -LiteralPath {quote(root / 'inline_started')} -Value unexpected}}
}}catch{{$failure=$_}}finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
                records = {row['name']: row for row in json.loads(summary.read_text(encoding='utf-8'))['stages']}
                self.assertFalse((root / 'inline_started').exists())
                if first in ('fail', 'launchfail', 'missing_zero'):
                    if first == 'fail':
                        self.assertIn('GATE_LIVE_FAILURE NAME=first', completed.stdout)
                        self.assertLess(completed.stdout.index('GATE_LIVE_FAILURE NAME=first'),
                                        completed.stdout.index('COMPLETE NAME=first'))
                        self.assertEqual(completed.stdout.count('traceback detail'), 1)
                        self.assertEqual(records['first']['test_durations'],
                                         [{'test': 'probe', 'elapsed_seconds': 0.125}])
                    if first == 'missing_zero':
                        self.assertEqual(records['first']['status'], 'FAIL')
                        self.assertEqual(records['first']['reason_code'], 'CHILD_EVIDENCE_MISSING')
                        self.assertEqual((records['first']['exit_code'], records['first']['child_exit_code']), (1, 0))
                        self.assertFalse(records['first']['log_retained'])
                        self.assertIn('without a stage log or result receipt', records['first']['error'])
                    self.assertEqual(records['dependent']['reason_code'], 'PREREQUISITE_NOT_PASSED')
                    self.assertNotIn('START NAME=dependent', completed.stdout)
                    self.assertEqual(records['late']['status'], 'BLOCKED' if stop else 'PASS')
                    if stop:
                        self.assertEqual(records['late']['reason_code'], 'FAIL_FAST')
                        self.assertNotIn('START NAME=late', completed.stdout)
                    if concurrency == 2 or not stop:
                        self.assertEqual(records['slow']['status'], 'PASS')
                        self.assertTrue((root / 'slow_done').is_file(), 'started child must finish naturally')
                        self.assertTrue((root / 'first_collected').is_file(), 'release follows the actual recorded first outcome')
                else:
                    self.assertTrue(all(row['status'] == 'PASS' for row in records.values()))
                    self.assertLess(completed.stdout.index('COMPLETE NAME=first'),
                                    completed.stdout.index('START NAME=dependent'))
                for row in records.values():
                    if row['status'] == 'PASS':
                        self.assertGreaterEqual(row['queue_seconds'], 0)
                        self.assertGreaterEqual(row['launch_seconds'], 0)
                        self.assertGreaterEqual(row['process_elapsed_seconds'], row['launch_seconds'])

    def test_exit_between_completion_sweep_and_slot_count_is_collected_before_dependency(self) -> None:
        for exit_code in (0, 7):
            with self.subTest(exit_code=exit_code), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                summary = root / 'summary.json'
                completed = self.run_script(self.prelude() + f'''
$env:TEMP={quote(root)};$env:TMP={quote(root)}
function Start-Process {{
 param($FilePath,$ArgumentList,$WindowStyle,[switch]$PassThru)
 $null=$ArgumentList-match '"-InternalStage" "([^"]+)"';$stage=$Matches[1]
 $null=$ArgumentList-match '"-InternalLogPath" "([^"]+)"';$log=$Matches[1]
 Set-Content -LiteralPath $log -Value "INERT_CHILD=$stage"
 $process=[pscustomobject]@{{Id=1;ExitCode=$(if($stage-eq'first'){{{exit_code}}}else{{0}});ExitReads=0;Stage=$stage}}
 $process|Add-Member ScriptProperty HasExited {{
  $this.ExitReads++
  # First sweep sees running; the next OS-status read sees exited.
  return $this.Stage-ne'first'-or$this.ExitReads-ge2
 }}
 $process|Add-Member ScriptMethod WaitForExit {{}}
 $process|Add-Member ScriptMethod Dispose {{}}
 return $process
}}
$items=@(
 [pscustomobject]@{{Name='first';Run=$true;Reason='fixture';RequiresStages=@()}},
 [pscustomobject]@{{Name='dependent';Run=$true;Reason='fixture';RequiresStages=@('first')}}
)
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try {{
 Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 1 -Summary $summary `
 -GateScriptPath unused -PythonExe {quote(sys.executable)} -ChildBaseArguments @() -TempNamePrefix gate_fixture_ `
 -FailureMessage failed -InvokeInlineStage {{throw 'unexpected fallback'}} -InvokeSkipStage {{throw 'unexpected skip'}}
}}catch{{$failure=$_}}finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
                records = {row['name']: row for row in json.loads(summary.read_text(encoding='utf-8'))['stages']}
                self.assertEqual(records['first']['status'], 'PASS' if exit_code == 0 else 'FAIL')
                if exit_code == 0:
                    self.assertEqual(records['dependent']['status'], 'PASS', completed.stdout)
                    self.assertEqual(completed.stdout.count('GATE_PROCESS=START NAME=dependent '), 1)
                    self.assertLess(completed.stdout.index('COMPLETE NAME=first'),
                                    completed.stdout.index('START NAME=dependent'))
                else:
                    self.assertEqual(records['dependent']['status'], 'BLOCKED')
                    self.assertEqual(records['dependent']['reason_code'], 'PREREQUISITE_NOT_PASSED')
                    self.assertNotIn('START NAME=dependent', completed.stdout)

    def test_missing_unselected_and_unresolved_prerequisites_never_run(self) -> None:
        for count, prerequisite, reason in ((1, 'missing', 'PREREQUISITE_MISSING'),
                                            (2, 'not_selected', 'PREREQUISITE_NOT_SELECTED'),
                                            (2, 'cycle', 'UNRESOLVED_PREREQUISITE')):
            with self.subTest(prerequisite=prerequisite), tempfile.TemporaryDirectory() as directory:
                summary = Path(directory) / 'summary.json'
                self.run_script(self.prelude() + f'''
$env:TEMP={quote(directory)};$env:TMP={quote(directory)}
$items=@([pscustomobject]@{{Name='first';Run=$true;Reason='fixture';RequiresStages=@('{prerequisite}')}})
if({count}-gt1){{
 $items+= [pscustomobject]@{{Name='{prerequisite}';Run=${str(prerequisite == 'cycle').lower()};Reason='fixture';RequiresStages=@('first')}}
}}
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
function Start-Process {{throw 'must not launch'}}
$failure=$null
try {{
 Invoke-IndependentGateStageGroup -Items $items -Summary $summary -MaxConcurrency 2 -GateScriptPath unused `
 -PythonExe {quote(sys.executable)} -ChildBaseArguments @() -TempNamePrefix gate_fixture_ -FailureMessage blocked `
 -InvokeInlineStage {{throw 'must not run inline'}} -InvokeSkipStage {{}}
}}catch{{$failure=$_}}finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
                record = json.loads(summary.read_text(encoding='utf-8'))['stages'][0]
                self.assertEqual(record['status'], 'BLOCKED')
                self.assertEqual(record['reason_code'], reason)
                self.assertIsNone(record['execution_seconds'])

    def test_stage_timing_uses_actual_admission_action_and_cleanup_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / 'summary.json'
            self.run_script(self.prelude() + f'''
function Enter-HostResourceStage {{param($Stage,$Role,$Budget) Start-Sleep -Milliseconds 40;@{{token='fixture'}}}}
function Exit-HostResourceStage {{param($Lease) Start-Sleep -Milliseconds 35;throw 'CLEANUP_SECONDARY'}}
$items=@([pscustomobject]@{{Name='timed';Run=$true;Reason='fixture'}})
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try {{Invoke-RecordedGateStage -Name timed -Reason fixture -Summary $summary -Action {{Start-Sleep -Milliseconds 60;throw 'ACTION_PRIMARY'}}}}
catch{{$failure=$_;if($_.Exception.Message-ne'ACTION_PRIMARY'){{throw}};if($_.Exception.Data['gate_release_error']-ne'CLEANUP_SECONDARY'){{throw 'secondary lost'}}}}
finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
''')
            row = json.loads(summary.read_text(encoding='utf-8'))['stages'][0]
            for field, minimum in (('resource_wait_seconds', .03), ('execution_seconds', .05), ('cleanup_seconds', .025)):
                self.assertGreaterEqual(row[field], minimum)
            self.assertGreaterEqual(row['elapsed_seconds'], sum(row[field] for field in
                                   ('resource_wait_seconds', 'execution_seconds', 'cleanup_seconds')))
            self.assertIsNone(row['process_elapsed_seconds'], 'inline stage has no child process timer')

    def test_admission_timeout_records_reason_without_running_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            summary = Path(directory) / "summary.json"
            self.run_script(self.prelude() + f"""
$script:GateResourceWaitTimeoutSeconds=17
function Enter-HostResourceStage {{param($Stage,$Role,$Budget,$WaitTimeoutSeconds)
  if($WaitTimeoutSeconds-ne17){{throw 'configured deadline was not passed'}}
  $failure=[TimeoutException]::new('fixture admission deadline')
  $failure.Data['resource_wait_reason']='memory_pressure'
  throw $failure
}}
$items=@([pscustomobject]@{{Name='blocked';Run=$true;Reason='fixture'}})
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
try{{Invoke-RecordedGateStage -Name blocked -Reason fixture -Summary $summary -Action {{throw 'ACTION_MUST_NOT_RUN'}}}}
catch{{$failure=$_;if($_.Exception.Message-ne'fixture admission deadline'){{throw}}}}
finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
if($script:released-ne0){{throw 'unacquired lease was released'}}
""")
            row = json.loads(summary.read_text(encoding="utf-8"))["stages"][0]
            self.assertEqual(row["status"], "FAIL")
            self.assertEqual(row["resource_wait_reason"], "memory_pressure")
            self.assertIsNone(row["execution_seconds"])
            self.assertIsNone(row["cleanup_seconds"])

    def test_real_integration_file_entry_records_parallel_stages_in_script_scope(self) -> None:
        """Invoke the real root as a script, not as the global -Command prelude."""
        with tempfile.TemporaryDirectory(prefix="parallel_gate_root_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            temporary = root / "temporary"
            for path in (common, temporary, root / "src/msplatform/components", root / "tests"):
                path.mkdir(parents=True)
            subprocess.run(["git", "init", "--quiet"], cwd=root, check=True, capture_output=True, timeout=30)
            for name in ("verify.ps1", "parallel_gate_support.ps1", "verify_repository_hygiene.ps1",
                         "require_powershell7.ps1", "resource_process_support.ps1"):
                source = ROOT / ("src/msplatform/execution/resources" if name in ("require_powershell7.ps1", "resource_process_support.ps1") else "tools/repository") / name
                destination = root / source.relative_to(ROOT)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            (common / "gate_catalog_support.ps1").write_text(
                (ROOT / "tools/repository/gate_catalog_support.ps1").read_text(encoding="utf-8") + """
function Read-GateCatalog {
    param($RepoRoot)
    return [pscustomobject]@{
        stage='fixture_regression'; dependency_profile='stdlib'
        command=[pscustomobject]@{runner='python'; arguments=@('tools/repository/fixture_regression.py')}
    }
}
""", encoding="utf-8", newline="\n")
            (common / "host_execution_lease.ps1").write_text("""
function Get-HostResourceBudget { param($Stage, $Role) return @{} }
function Enter-HostResourceStage { param($Stage, $Role, $Budget) return @{} }
function Exit-HostResourceStage { param($Lease) }
function Enter-HostExecutionLease { param($Role) return @{} }
function Exit-HostExecutionLease { param($Lease) }
""", encoding="utf-8", newline="\n")
            (common / "verify_documentation.ps1").write_text(
                "param($PythonExe,[switch]$StructureOnly,[string[]]$ChangedPath=@())\nWrite-Output 'ROOT_DOCUMENTATION_MARKER'\n",
                encoding="utf-8", newline="\n",
            )
            (common / "verify_repository_text_bytes.py").write_text(
                "print('ROOT_TEXT_MARKER')\n", encoding="utf-8", newline="\n")
            (common / "fixture_regression.py").write_text(
                "print('ROOT_REGRESSION_MARKER')\n", encoding="utf-8", newline="\n")
            for command in (["git", "add", "--", "tools/repository/fixture_regression.py"],
                            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Fixture"]):
                subprocess.run(command, cwd=root, check=True, capture_output=True, timeout=30)
            driver = root / "driver.ps1"
            driver.write_text(f"""
param($PythonExe, $SummaryPath)
$ErrorActionPreference = 'Stop'
& {quote(common / 'verify.ps1')} -Scope Repository -PythonExe $PythonExe `
    -MaxConcurrency 2 -SummaryPath $SummaryPath
exit $LASTEXITCODE
""", encoding="utf-8", newline="\n")
            environment = dict(os.environ, TEMP=str(temporary), TMP=str(temporary))
            environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
            for exit_code, documentation_fails in ((0, False), (7, False), (0, True)):
                with self.subTest(exit_code=exit_code, documentation_fails=documentation_fails):
                    (common / "verify_documentation.ps1").write_text(
                        "param($PythonExe,[switch]$StructureOnly,[string[]]$ChangedPath=@())\nWrite-Output 'ROOT_DOCUMENTATION_MARKER'\n" +
                        ("throw 'DOCUMENTATION_FAILURE'\n" if documentation_fails else ""), encoding="utf-8")
                    (common / "verify_development_standards.py").write_text(
                        f"print('ROOT_DEVELOPMENT_MARKER')\nraise SystemExit({exit_code})\n",
                        encoding="utf-8", newline="\n",
                    )
                    summary = root / f"summary_{exit_code}_{documentation_fails}.json"
                    completed = subprocess.run(
                        [shutil.which("pwsh"), "-NoProfile", "-File",
                         str(driver), "-PythonExe", sys.executable,
                         "-SummaryPath", str(summary)],
                        cwd=root, env=environment, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=40, check=False,
                    )
                    self.assertEqual(completed.returncode, int(bool(exit_code or documentation_fails)),
                                     completed.stdout + completed.stderr)
                    document = json.loads(summary.read_text(encoding="utf-8"))
                    records = {record["name"]: record for record in document["stages"]}
                    self.assertEqual(document["status"], "FAIL" if exit_code or documentation_fails else "PASS")
                    self.assertEqual(records['documentation']['status'], 'FAIL' if documentation_fails else 'PASS')
                    self.assertEqual(records["repository_hygiene"]["status"], "PASS")
                    self.assertEqual(records["repository_text_bytes"]["status"], "PASS")
                    self.assertEqual(records["ruff_changed_python"]["status"], "PASS")
                    self.assertEqual(records["development_standards"]["status"],
                                     "FAIL" if exit_code else "PASS")
                    self.assertEqual(records["fixture_regression"]["status"], "PASS")
                    self.assertEqual(completed.stdout.count("REPOSITORY_HYGIENE=PASS TRACKED_FILES=1"), 1)
                    self.assertEqual(completed.stdout.count("ROOT_TEXT_MARKER"), 1)
                    self.assertEqual(completed.stdout.count("ROOT_DOCUMENTATION_MARKER"), 1)
                    for name in ("repository_text_bytes", "development_standards", "ruff_changed_python"):
                        if records[name]["log_path"]:
                            self.assertEqual(records[name]["log_retained"], bool(exit_code))

    def test_real_changed_file_entry_stops_queued_stages_after_scoped_check_failure(self) -> None:
        for concurrency in (1, 2):
            with self.subTest(concurrency=concurrency), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                common = root / 'tools/repository'
                for path in (common, root / 'temporary'):
                    path.mkdir(parents=True)
                for name in ('verify.ps1', 'parallel_gate_support.ps1', 'require_powershell7.ps1', 'resource_process_support.ps1'):
                    source = ROOT / ('src/msplatform/execution/resources' if name in ('require_powershell7.ps1', 'resource_process_support.ps1') else 'tools/repository') / name
                    destination = root / source.relative_to(ROOT)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, destination)
                (common / 'gate_catalog_support.ps1').write_text(
                    (ROOT / 'tools/repository/gate_catalog_support.ps1').read_text(encoding='utf-8') + r'''
$script:fixtureOriginalSetGateStageResult = (Get-Command Set-GateStageResult).ScriptBlock
function Set-GateStageResult {
 param($Summary,[string]$Name,[Collections.IDictionary]$Result)
 & $script:fixtureOriginalSetGateStageResult @PSBoundParameters
 if($Name-eq'development_standards'-and$Result.Contains('status')-and$Result.status-eq'FAIL'){
  $row=@($Summary.Document.stages|Where-Object name -eq $Name)[0]
  $fact=[ordered]@{name=$Name;status=$row.status;exit_code=$row.exit_code;child_exit_code=$row.child_exit_code;error=$row.error;delegate_completed=$true}
  $target=Join-Path $PSScriptRoot 'failure-collected.json'
  if(-not(Test-Path -LiteralPath $target)){
   [IO.File]::WriteAllText(($target+'.candidate'),($fact|ConvertTo-Json -Compress),[Text.UTF8Encoding]::new($false))
   [IO.File]::Move(($target+'.candidate'),$target)
  }
 }
}
function Read-GateCatalog {param($RepoRoot)
 @(Get-Content -Raw (Join-Path $PSScriptRoot 'fixture_catalog.json')|ConvertFrom-Json)
}
''', encoding='utf-8')
                (common / 'host_execution_lease.ps1').write_text('''
function Get-HostResourceBudget {param($Stage,$Role) @{}}
function Enter-HostResourceStage {param($Stage,$Role,$Budget) @{}}
function Exit-HostResourceStage {param($Lease)}
''', encoding='utf-8')
                (common / 'verify_repository_hygiene.ps1').write_text("Write-Output 'HYGIENE_OK'\n", encoding='utf-8')
                (common / 'verify_repository_text_bytes.py').write_text("print('BYTES_OK')\n", encoding='utf-8')
                (common / 'changed.ps1').write_text('# fixture\n', encoding='utf-8')
                # Cap2 must start its genuine sibling before publishing failure;
                # cap1 never waits for a sibling which cannot yet be admitted.
                rendezvous = (
                    "import time\n"
                    "ready = pathlib.Path(__file__).with_name('registry-started.json')\n"
                    "deadline = time.monotonic() + 30\n"
                    "while not ready.is_file():\n"
                    " if time.monotonic() >= deadline: raise RuntimeError('registry start missing')\n"
                    " time.sleep(.01)\n"
                    "started = json.loads(ready.read_text(encoding='utf-8'))\n"
                    "assert started['stage'] == 'owner_contracts'\n"
                    "assert type(started['pid']) is int and started['pid'] > 0\n"
                    "print('REGISTRY_START_OBSERVED=' + json.dumps(started), flush=True)\n"
                ) if concurrency == 2 else ''
                (common / 'verify_development_standards.py').write_text(
                    "import json, pathlib, sys\n"
                    "assert sys.argv[1] == '--changed-paths-file'\n"
                    "assert json.loads(pathlib.Path(sys.argv[2]).read_text()) == ['tools/repository/changed.ps1']\n" +
                    rendezvous +
                    "print('SCOPED_STANDARD_PATHS_OK')\nraise SystemExit(7)\n", encoding='utf-8')
                routes = []
                for name in ('owner_contracts', 'rf_multipole_generated_publications', 'fixture_regression'):
                    program = "print('STAGE_DONE')\n"
                    if name == 'owner_contracts':
                        program = (
                            "import json, os, pathlib, time\n"
                            "ready = pathlib.Path(__file__).with_name('registry-started.json')\n"
                            "candidate = ready.with_suffix('.candidate')\n"
                            "candidate.write_text(json.dumps(dict(stage='owner_contracts', pid=os.getpid())), encoding='utf-8')\n"
                            "candidate.replace(ready)\n"
                            "print('REGISTRY_STARTED=' + ready.read_text(encoding='utf-8'), flush=True)\n"
                            "signal = pathlib.Path(__file__).with_name('failure-collected.json')\n"
                            "deadline = time.monotonic() + 30\n"
                            "while not signal.is_file():\n"
                            " if time.monotonic() >= deadline: raise RuntimeError('failure collection signal missing')\n"
                            " time.sleep(.01)\n"
                            "fact = json.loads(signal.read_text(encoding='utf-8'))\n"
                            "assert fact['name'] == 'development_standards' and fact['status'] == 'FAIL'\n"
                            "assert fact['delegate_completed'] is True and fact['child_exit_code'] == 1\n"
                            "assert fact['exit_code'] != 0 and 'exit code 7' in fact['error']\n"
                            "print('FAILURE_COLLECTION_OBSERVED')\nprint('STAGE_DONE')\n"
                        )
                    (common / (name + '.py')).write_text(program, encoding='utf-8')
                    routes.append(dict(stage=name, dependency_profile='stdlib', matches=[dict(prefix='tools/repository/', reason='fixture')],
                                       command=dict(runner='python', arguments=['tools/repository/' + name + '.py'])))
                (common / 'fixture_catalog.json').write_text(json.dumps(routes), encoding='utf-8')
                summary = root / 'summary.json'
                environment = dict(os.environ, TEMP=str(root / 'temporary'), TMP=str(root / 'temporary'))
                environment.pop('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN', None)
                completed = subprocess.run(
                    [shutil.which('pwsh'), '-NoProfile', '-File', str(common / 'verify.ps1'),
                     '-PythonExe', sys.executable, '-MaxConcurrency', str(concurrency),
                     '-ChangedPath', 'tools/repository/changed.ps1', '-SummaryPath', str(summary)],
                    cwd=root, env=environment, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=40, check=False)
                self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
                records = {row['name']: row for row in json.loads(summary.read_text(encoding='utf-8'))['stages']}
                self.assertEqual(records['development_standards']['status'], 'FAIL')
                self.assertIn('SCOPED_STANDARD_PATHS_OK', completed.stdout)
                for name in ('rf_multipole_generated_publications', 'fixture_regression'):
                    self.assertEqual(records[name]['reason_code'], 'FAIL_FAST')
                    self.assertNotIn('START NAME=' + name, completed.stdout)
                signal = json.loads((common / 'failure-collected.json').read_text(encoding='utf-8'))
                self.assertTrue(signal['delegate_completed'])
                self.assertEqual(signal['name'], 'development_standards')
                self.assertEqual(signal['status'], 'FAIL')
                # Multiple selected stages use worker transport even with one worker.
                self.assertEqual(signal['child_exit_code'], 1)
                self.assertNotEqual(signal['exit_code'], 0)
                self.assertIn('exit code 7', signal['error'])
                if concurrency == 2:
                    self.assertIn('REGISTRY_START_OBSERVED=', completed.stdout)
                    started = json.loads((common / 'registry-started.json').read_text(encoding='utf-8'))
                    self.assertEqual(started['stage'], 'owner_contracts')
                    self.assertGreater(started['pid'], 0)
                    self.assertIn('REGISTRY_STARTED=' + json.dumps(started), completed.stdout)
                    self.assertIn('REGISTRY_START_OBSERVED=' + json.dumps(started), completed.stdout)
                    self.assertIn('FAILURE_COLLECTION_OBSERVED', completed.stdout)
                    self.assertEqual(records['owner_contracts']['status'], 'PASS')
                else:
                    self.assertNotIn('START NAME=owner_contracts', completed.stdout)
                    self.assertFalse((common / 'registry-started.json').exists())
                    self.assertNotIn('REGISTRY_START_OBSERVED=', completed.stdout)

    def test_failed_child_receipt_cannot_be_overridden_by_zero_process_exit(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_receipt_") as directory:
            root = Path(directory)
            summary = root / "summary.json"
            child = root / "child.ps1"
            child.write_text("""
param($InternalStage, $InternalLogPath)
Set-Content -LiteralPath $InternalLogPath -Value ('DIAG_' + $InternalStage)
if ($InternalStage -eq 'second') {
    '{"status":"FAIL","reason_code":"STAGE_EXCEPTION","exit_code":7}' |
        Set-Content -LiteralPath ($InternalLogPath + '.result.json')
}
exit 0
""", encoding="utf-8", newline="\n")
            self.run_script(self.prelude() + f"""
$env:TEMP = {quote(root)}
$env:TMP = {quote(root)}
$items = @([pscustomobject]@{{Name='first';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='second';Run=$true;Reason='fixture'}})
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure = $null
try {{
    Invoke-IndependentGateStageGroup -Items $items -Summary $summary -MaxConcurrency 2 `
        -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
        -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
        -FailureMessage 'test group failed' -InvokeInlineStage {{ throw 'unexpected inline' }} `
        -InvokeSkipStage {{ throw 'unexpected skip' }}
    throw 'failure receipt was ignored'
}} catch {{
    $failure = $_
    if ($_.Exception.Message -ne 'test group failed: second=7') {{ throw }}
}} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
""")
            document = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(document["status"], "FAIL")
            failed = document["stages"][1]
            self.assertEqual(failed["status"], "FAIL")
            self.assertEqual(failed["child_exit_code"], 0)
            self.assertTrue(failed["log_retained"])
            self.assertTrue(Path(failed["log_path"]).is_file())

    def test_group_summary_failure_preserves_launch_error_and_environment(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_receipt_") as directory:
            root = Path(directory)
            child = root / "child.ps1"
            summary = root / "summary.json"
            child.write_text(
                "param($InternalStage, $InternalLogPath)\nStart-Sleep -Milliseconds 200\n"
                "Set-Content -LiteralPath $InternalLogPath -Value 'CHILD_FINISHED'\n",
                encoding="utf-8", newline="\n",
            )
            completed = self.run_script(self.prelude() + f"""
$env:TEMP = {quote(root)}
$env:TMP = {quote(root)}
$env:MPLCONFIGDIR = 'prior-matplotlib-config'
$items = @([pscustomobject]@{{Name='first';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='second';Run=$true;Reason='fixture'}})
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$script:failRecording = $false
$writer = ${{function:Write-GateRunSummary}}
function Write-GateRunSummary {{
    param($Summary)
    if ($script:failRecording) {{ throw 'SUMMARY_WRITE_FAILURE' }}
    & $writer -Summary $Summary
}}
$script:childId = $null
function Start-Process {{
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru)
    if ($null -ne $script:childId) {{
        $script:failRecording = $true
        throw 'ORIGINAL_LAUNCH_FAILURE'
    }}
    $process = Microsoft.PowerShell.Management\\Start-Process @PSBoundParameters
    $script:childId = $process.Id
    return $process
}}
$failure = $null
try {{
    Invoke-IndependentGateStageGroup -Items $items -Summary $summary -MaxConcurrency 2 `
        -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
        -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
        -FailureMessage 'test group failed' -InvokeInlineStage {{ throw 'unexpected inline' }} `
        -InvokeSkipStage {{ throw 'unexpected skip' }}
    throw 'missing launch failure'
}} catch {{
    $failure = $_
    if ($_.Exception.Message -ne 'ORIGINAL_LAUNCH_FAILURE') {{ throw }}
}} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
if ($env:MPLCONFIGDIR -ne 'prior-matplotlib-config') {{ throw 'matplotlib environment leaked' }}
if (Get-Process -Id $script:childId -ErrorAction SilentlyContinue) {{ throw 'child survived unwind' }}
Write-Output 'ORIGINAL_LAUNCH_FAILURE_PRESERVED'
""")
            self.assertIn("ORIGINAL_LAUNCH_FAILURE_PRESERVED", completed.stdout)
            self.assertIn("SUMMARY_WRITE_FAILURE", completed.stdout)

    def test_real_integration_entry_dispatches_once_and_preserves_failure(self) -> None:
        """Exercise the unchanged root entry with isolated catalog/resource inputs."""
        with tempfile.TemporaryDirectory(prefix="parallel_gate_entry_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            for name in ("verify.ps1", "parallel_gate_support.ps1",
                         "require_powershell7.ps1", "resource_process_support.ps1"):
                source = ROOT / ("src/msplatform/execution/resources" if name in ("require_powershell7.ps1", "resource_process_support.ps1") else "tools/repository") / name
                destination = root / source.relative_to(ROOT)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            (common / "gate_catalog_support.ps1").write_text(
                (ROOT / "tools/repository/gate_catalog_support.ps1").read_text(encoding="utf-8")
                + "\nfunction Read-GateCatalog { param($RepoRoot) return @() }\n",
                encoding="utf-8", newline="\n",
            )
            for exit_code, fail_recording in ((0, False), (7, False), (7, True), (0, True)):
                with self.subTest(exit_code=exit_code, fail_recording=fail_recording):
                    (common / "verify_repository_text_bytes.py").write_text(
                        f"print('ROOT_ENTRY_MARKER')\nraise SystemExit({exit_code})\n",
                        encoding="utf-8", newline="\n",
                    )
                    (common / "host_execution_lease.ps1").write_text(f"""
$script:failRecording = $false
$script:summaryWriter = ${{function:Write-GateRunSummary}}
function Write-GateRunSummary {{
    param($Summary)
    if ($script:failRecording) {{ throw 'SUMMARY_WRITE_FAILURE' }}
    & $script:summaryWriter -Summary $Summary
}}
function Get-HostResourceBudget {{ param($Stage, $Role) return @{{}} }}
function Enter-HostResourceStage {{ param($Stage, $Role, $Budget) return @{{}} }}
function Exit-HostResourceStage {{ param($Lease) $script:failRecording = ${str(fail_recording).lower()} }}
""", encoding="utf-8", newline="\n")
                    log = root / f"stage_{exit_code}_{fail_recording}.log"
                    request = root / "resolved_request.json"
                    request.write_text(json.dumps({"python_exe":sys.executable,"stages":[{
                        "name":"repository_text_bytes","reason":"fixture",
                        "command":{"runner":"python","arguments":["tools/repository/verify_repository_text_bytes.py"]}}]}),encoding="utf-8")
                    script = f"""
$env:SIMULATION_PYTHON_EXE = 'previous-runtime'
& {quote(common / 'verify.ps1')} -Scope Repository -PythonExe {quote(sys.executable)} `
    -InternalStage repository_text_bytes -InternalRequestPath {quote(request)} -InternalLogPath {quote(log)}
$code = $LASTEXITCODE
if ($env:SIMULATION_PYTHON_EXE -ne 'previous-runtime') {{ throw 'runtime environment leaked' }}
Write-Output 'RUNTIME_RESTORED'
exit $code
"""
                    completed = subprocess.run(
                        [shutil.which("pwsh"), "-NoProfile", "-Command", script],
                        cwd=root, capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=30, check=False,
                    )
                    self.assertEqual(completed.returncode, int(bool(exit_code or fail_recording)),
                                     completed.stdout + completed.stderr)
                    self.assertIn("RUNTIME_RESTORED", completed.stdout)
                    text = log.read_text(encoding="utf-8")
                    self.assertEqual(text.count("ROOT_ENTRY_MARKER"), 1, text)
                    if exit_code:
                        self.assertIn("Gate catalog command failed with exit code 7", text)
                    if fail_recording:
                        self.assertIn("SUMMARY_WRITE_FAILURE", text)
                    else:
                        record = json.loads(Path(str(log) + ".result.json").read_text(encoding="utf-8"))
                        self.assertEqual(record["status"], "FAIL" if exit_code else "PASS")

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics are required")
    def test_summary_atomic_publish_retries_after_owned_reader_release(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gate_summary_sharing_") as directory:
            path = Path(directory) / "summary.json"
            path.write_text('{"generation":"old","valid":true}', encoding="utf-8")
            completed = self.run_script(self.prelude() + f"""
$path={quote(path)}
$before=[IO.File]::ReadAllText($path)
$script:reader=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
$script:releasedReader=$false
$script:serializeCalls=0
$script:warnings=@()
function ConvertTo-Json {{
 param([Parameter(ValueFromPipeline)]$InputObject,[int]$Depth)
 process {{$script:serializeCalls++;Microsoft.PowerShell.Utility\\ConvertTo-Json -InputObject $InputObject -Depth $Depth}}
}}
function Write-Warning {{
 param($Message,$WarningAction)
 $script:warnings+= [string]$Message
 if(-not$script:releasedReader) {{
  if([IO.File]::ReadAllText($path)-cne$before){{throw 'old JSON changed before reader release'}}
  $script:reader.Dispose();$script:releasedReader=$true
 }}
}}
try {{
 Write-GateRunSummary -Summary @{{Path=$path;Document=@{{generation='new';valid=$true}}}}
}} finally {{$script:reader.Dispose()}}
if(-not$script:releasedReader-or$script:serializeCalls-ne1){{throw 'no actual transient retry or candidate reserialized'}}
if($script:warnings.Count-ne1-or$script:warnings[0]-notmatch 'ATTEMPT=1 .*WIN32=5' -or
   -not$script:warnings[0].Contains('DESTINATION='+$path)){{throw 'first retry diagnostic missing'}}
$after=[IO.File]::ReadAllText($path)|ConvertFrom-Json
if($after.generation-ne'new'-or-not$after.valid){{throw 'new JSON invalid'}}
if(@(Get-ChildItem -LiteralPath {quote(path.parent)} -Filter 'summary.json.*.tmp').Count){{throw 'temporary leaked'}}
Write-Output 'SUMMARY_TRANSIENT_READER_RELEASE=PASS'
""")
            self.assertIn("SUMMARY_TRANSIENT_READER_RELEASE=PASS", completed.stdout)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             {"generation": "new", "valid": True})

    @unittest.skipUnless(os.name == "nt", "Windows sharing semantics are required")
    def test_summary_atomic_publish_persistent_reader_preserves_primary_and_candidate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gate_summary_persistent_") as directory:
            completed = self.run_script(self.prelude() + f"""
$root={quote(directory)}
$script:cleanupFailure=$false
function Remove-Item {{
 param($LiteralPath,$ErrorAction)
 if($script:cleanupFailure){{throw 'OWNED_CLEANUP_SECONDARY'}}
 Microsoft.PowerShell.Management\\Remove-Item -LiteralPath $LiteralPath -ErrorAction Stop
}}
foreach($failCleanup in @($false,$true)) {{
 $path=Join-Path $root ('summary-'+$failCleanup+'.json')
 $before='{{"generation":"old","valid":true}}'
 [IO.File]::WriteAllText($path,$before)
 $reader=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::ReadWrite)
 $script:cleanupFailure=$failCleanup
 $failure=$null
 try {{
  try {{Write-GateRunSummary -Summary @{{Path=$path;Document=@{{generation='new';valid=$true}}}}}}
  catch {{$failure=$_}}
  if($null-eq$failure-or$failure.Exception.GetBaseException().HResult-ne-2147024891){{throw 'original access error lost'}}
  $detail=$failure.Exception.Data['gate_summary_publication']
  if($detail.first.attempt-ne1-or$detail.first.win32_code-ne5-or
     $detail.last.attempt-lt2-or$detail.last.attempt-gt5-or
     $detail.last.attempt_started_seconds-ge0.75-or$detail.retry_window_seconds-ne0.75){{throw 'retry bound or first/last diagnostic invalid'}}
  if($detail.first.source-cne$detail.last.source-or$detail.last.destination-cne$path){{throw 'candidate identity changed'}}
  if([IO.File]::ReadAllText($path)-cne$before){{throw 'persistent denial altered old JSON'}}
  $left=@(Get-ChildItem -LiteralPath $root -Filter ('summary-'+$failCleanup+'.json.*.tmp'))
  if($failCleanup){{
   if($failure.Exception.Data['gate_summary_temporary_cleanup_error']-notmatch'OWNED_CLEANUP_SECONDARY'-or$left.Count-ne1){{throw 'cleanup secondary missing'}}
   $candidate=[IO.File]::ReadAllText($left[0].FullName)|ConvertFrom-Json
   if($candidate.generation-ne'new'-or-not$candidate.valid){{throw 'failed candidate is not complete valid JSON'}}
  }}elseif($left.Count){{throw 'candidate cleanup failed'}}
 }} finally {{
  $reader.Dispose();$script:cleanupFailure=$false
  foreach($file in @(Get-ChildItem -LiteralPath $root -Filter '*.tmp')){{[IO.File]::Delete($file.FullName)}}
 }}
}}
Write-Output 'SUMMARY_PERSISTENT_PRIMARY=PASS'
""")
            self.assertIn("SUMMARY_PERSISTENT_PRIMARY=PASS", completed.stdout)
            self.assertIn("GATE_SUMMARY_PUBLISH_RETRY", completed.stdout)
            self.assertIn("GATE_SUMMARY_PUBLISH_FAILED", completed.stdout)

    @unittest.skipUnless(os.name == "nt", "Windows error codes are required")
    def test_summary_atomic_publish_nonretryable_error_is_immediate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gate_summary_nonretry_") as directory:
            completed = self.run_script(self.prelude() + f"""
$script:path={quote(Path(directory) / 'summary.json')}
$script:missing={quote(Path(directory) / 'absent' / 'summary.json')}
$script:pathReads=0;$script:sleeps=0;$script:candidateBefore=$null
$before='{{"generation":"old","valid":true}}'
[IO.File]::WriteAllText($script:path,$before)
$summary=[pscustomobject]@{{Document=@{{generation='new';valid=$true}}}}
# Change only the fixture destination after the candidate is created. Move is real.
$summary|Add-Member ScriptProperty Path {{
 $script:pathReads++
 if($script:pathReads-eq1){{return $script:path}}
 $candidate=@(Get-ChildItem -LiteralPath {quote(directory)} -Filter 'summary.json.*.tmp')
 if($candidate.Count-eq1){{$script:candidateBefore=[IO.File]::ReadAllText($candidate[0].FullName)}}
 return $script:missing
}}
function Start-Sleep {{param($Milliseconds) $script:sleeps++;throw 'NONRETRYABLE_ERROR_SLEPT'}}
$failure=$null
try {{Write-GateRunSummary -Summary $summary}}catch{{$failure=$_}}
if($null-eq$failure-or($failure.Exception.GetBaseException().HResult-band65535)-ne3){{throw 'real Move missing-directory error lost'}}
$detail=$failure.Exception.Data['gate_summary_publication']
if($script:sleeps-ne0-or$detail.first.attempt-ne1-or$detail.last.attempt-ne1){{throw 'nonretryable error retried'}}
if([IO.File]::ReadAllText($script:path)-cne$before){{throw 'old source JSON changed'}}
$candidate=$script:candidateBefore|ConvertFrom-Json
if($candidate.generation-ne'new'-or-not$candidate.valid){{throw 'candidate missing before actual Move'}}
if(@(Get-ChildItem -LiteralPath {quote(directory)} -Filter '*.tmp').Count){{throw 'nonretry candidate leaked'}}
Write-Output 'SUMMARY_NONRETRYABLE=PASS'
""")
            self.assertIn("SUMMARY_NONRETRYABLE=PASS", completed.stdout)

    def test_summary_write_failure_does_not_replace_original_stage_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_summary_") as directory:
            summary = Path(directory) / "summary.json"
            completed = self.run_script(self.prelude() + f"""
$items = @([pscustomobject]@{{Name='fixture';Run=$true;Reason='fixture'}})
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$script:failRecording = $false
$writer = ${{function:Write-GateRunSummary}}
function Write-GateRunSummary {{
    param($Summary)
    if ($script:failRecording) {{ throw 'SUMMARY_WRITE_FAILURE' }}
    & $writer -Summary $Summary
}}
$failure = $null
try {{
    Invoke-RecordedGateStage -Name fixture -Reason fixture -Summary $summary -Action {{
        $script:failRecording = $true
        throw 'ORIGINAL_STAGE_FAILURE'
    }}
}} catch {{
    $failure = $_
    if ($_.Exception.Message -ne 'ORIGINAL_STAGE_FAILURE') {{ throw }}
}} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
Write-Output 'ORIGINAL_FAILURE_PRESERVED'
""")
            self.assertIn("ORIGINAL_FAILURE_PRESERVED", completed.stdout)
            self.assertIn("SUMMARY_WRITE_FAILURE", completed.stdout)

    def test_summary_records_inline_failure_blocked_and_unselected_stages(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_summary_") as directory:
            summary = Path(directory) / "summary.json"
            completed = self.run_script(self.prelude() + f"""
$items = @(
    [pscustomobject]@{{Name='pass';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='fail';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='blocked';Run=$true;Reason='fixture';RequiresStages=@('fail')}},
    [pscustomobject]@{{Name='unused';Run=$false;Reason='no_route_match'}}
)
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$initial = Get-Content -LiteralPath {quote(summary)} -Raw | ConvertFrom-Json
if ($initial.status -ne 'RUNNING' -or $initial.stages[0].status -ne 'PENDING') {{
    throw 'initial plan was not persisted'
}}
$failure = $null
function Invoke-FixtureStage {{
    param([string]$Name, [scriptblock]$Action)
    Invoke-RecordedGateStage -Name $Name -Reason fixture -Summary $summary -Action {{ & $Action }}
}}
try {{
    Invoke-FixtureStage -Name pass -Action {{ 'passed' }}
    Invoke-FixtureStage -Name fail -Action {{
        & {quote(sys.executable)} -c 'raise SystemExit(7)'
        if ($LASTEXITCODE -ne 0) {{ throw 'expected nonzero stage' }}
    }}
}} catch {{ $failure = $_ }} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
""")
            document = json.loads(summary.read_text(encoding="utf-8"))
            self.assertIn(f"GATE_SUMMARY_PATH={summary}", completed.stdout)
            self.assertEqual(document["status"], "FAIL")
            records = {record["name"]: record for record in document["stages"]}
            self.assertEqual(records["pass"]["status"], "PASS")
            self.assertEqual(records["fail"]["status"], "FAIL")
            self.assertEqual(records["fail"]["exit_code"], 7)
            self.assertEqual(records["blocked"]["status"], "BLOCKED")
            self.assertEqual(records["blocked"]["reason_code"], "PREREQUISITE_NOT_PASSED")
            self.assertIsNone(records["blocked"]["elapsed_seconds"])
            self.assertEqual(records["unused"]["status"], "NOT_APPLICABLE")
            self.assertGreaterEqual(document["elapsed_seconds"], records["fail"]["elapsed_seconds"])

    def test_summary_marks_controlled_interruption_without_claiming_completion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_summary_") as directory:
            summary = Path(directory) / "summary.json"
            script = self.prelude() + f"""
$items = @([pscustomobject]@{{Name='interrupted';Run=$true;Reason='fixture'}})
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure = $null
try {{
    Invoke-RecordedGateStage -Name interrupted -Reason fixture -Summary $summary -Action {{
        throw [Management.Automation.PipelineStoppedException]::new('controlled interruption')
    }}
}} catch {{ $failure = $_ }} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
"""
            completed = subprocess.run(
                [shutil.which("pwsh"), "-NoProfile", "-Command", script],
                cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=30, check=False,
            )
            self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            document = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(document["status"], "INTERRUPTED")
            self.assertEqual(document["stages"][0]["status"], "INTERRUPTED")
            self.assertIsNotNone(document["finished_at"])

    def test_adapter_uses_real_facade_with_isolated_ledger(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_ledger_") as directory:
            ledger = Path(directory) / "isolated.sqlite3"
            completed = self.run_script(f"""
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = {quote(ledger)}
$env:SIMULATION_PYTHON_EXE = {quote(sys.executable)}
$hostContext=@{{workspace={quote(ROOT)};python_executable={quote(sys.executable)};host_state_path={quote(ledger)};policy_path={quote(ROOT / 'src/msplatform/execution/resources/host_resource_policy.json')}}}
. {quote(ROOT / 'src/msplatform/execution/resources/host_execution_lease.ps1')} -HostContext $hostContext
. {quote(SUPPORT)}
# Deterministic resource observations; no claim about the host's actual load.
function Get-HostResourceSnapshot {{
    return @{{ complete=$true; logical_processors=4; cpu_percent=0;
        total_memory_bytes=32GB; available_memory_bytes=24GB; io_pressure=$false;
        processes=@(@{{pid=$PID;parent_pid=0;started='fixture-owner';memory_bytes=64MB}}) }}
}}
# Use the real central budget policy as well as the real facade.
$script:performed = 0
Invoke-ResourceBudgetedGateAction -Name 'outer-fixture' -Action {{
    Invoke-ResourceBudgetedGateAction -Name 'nested-fixture' -Action {{ $script:performed += 1 }}
}}
try {{
    Invoke-ResourceBudgetedGateAction -Name 'failed-fixture' -Action {{ throw 'fixture failure' }}
    throw 'missing failure'
}} catch {{ if ($_.Exception.Message -ne 'fixture failure') {{ throw }} }}
$snapshot = Get-HostResourceStatus -StatePath {quote(ledger)}
if (@($snapshot.records).Count -ne 0) {{ throw 'ledger reservation leaked' }}
if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN) {{ throw 'token environment leaked' }}
if ($script:performed -ne 1) {{ throw 'nested action did not execute once' }}
""")
            self.assertIn("INHERITED=True", completed.stdout)
            self.assertTrue(ledger.exists())

    def test_stdlib_analysis_batch_does_not_upgrade_to_unrelated_locked_work(self):
        with tempfile.TemporaryDirectory(prefix="stdlib_analysis_plan_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            (root / "src/msplatform/components").mkdir(parents=True)
            for name in ("verify.ps1", "parallel_gate_support.ps1", "gate_catalog_support.ps1", "require_powershell7.ps1", "resource_process_support.ps1"):
                source = ROOT / ("src/msplatform/execution/resources" if name in ("require_powershell7.ps1", "resource_process_support.ps1") else "tools/repository") / name
                destination = root / source.relative_to(ROOT)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            (common / "host_execution_lease.ps1").write_text("# no resource admission in PlanOnly\n", encoding="utf-8")
            routes = []
            for name, profile in (("alpha", "stdlib"), ("beta", "stdlib"), ("unrelated", "locked")):
                routes.append({"stage":name,"dependency_profile":profile,"execution_batch":"analysis","matches":[{"exact":"fixture.policy" if profile=="stdlib" else "other.policy","reason":"fixture"}],
                    "command":{"runner":"python","arguments":["-m","tools.repository.gate_unittest","tools.repository.analysis.test_"+name]}})
            (common / "gate_catalog.json").write_text(json.dumps({"schema_version":2,"role":"repository_gate_catalog","routes":routes}),encoding="utf-8")
            request = root / "request.json"
            result = subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(common/"verify.ps1"),
                "-PythonExe",sys.executable,"-ChangedPath","fixture.policy","-PlanOnly","-InternalRequestPath",str(request)],
                cwd=root,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn("DEPENDENCY_PROFILE=stdlib",result.stdout)
            stages=json.loads(request.read_text(encoding="utf-8-sig"))["stages"]
            modules=[module for row in stages if row["name"]=="analysis_stdlib_tests" for module in row["command"]["arguments"][2:]]
            self.assertCountEqual(modules,["tools.repository.analysis.test_alpha","tools.repository.analysis.test_beta"])
            self.assertNotIn("unrelated",{row["name"] for row in stages})

    def test_plan_only_does_not_create_resource_ledger(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_plan_") as directory:
            ledger = Path(directory) / "isolated.sqlite3"
            for value, expected in ((None, 4), ("auto", None), ("0", None), ("2", 2)):
                with self.subTest(workers=value):
                    request = Path(directory) / "request.json"
                    argument = "" if value is None else f"-MaxConcurrency {value}"
                    completed = self.run_script(f"""
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = {quote(ledger)}
$env:SIMULATION_PYTHON_EXE = 'prior-runtime'
& {quote(ROOT / 'tools/repository/verify.ps1')} -PythonExe {quote(sys.executable)} `
    -ChangedPath README.md -PlanOnly -PlanPath {quote(request)} {argument}
if ($LASTEXITCODE -ne 0) {{ throw 'plan failed' }}
if ($env:SIMULATION_PYTHON_EXE -ne 'prior-runtime') {{ throw 'runtime environment leaked' }}
""")
                    self.assertIn("CHANGED_GATE_PLAN=PASS", completed.stdout)
                    context = json.loads(request.read_text(encoding="utf-8-sig"))["resource_context"]
                    self.assertEqual(context["wait_timeout_seconds"], 1800)
                    self.assertEqual(context["resolved_workers"], expected or min(8, context["logical_processors"]))
                    self.assertFalse(ledger.exists(), "read-only planning acquired resources")

    def test_unplanned_internal_stage_is_rejected_before_resource_admission(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_runtime_") as directory:
            ledger = Path(directory) / "isolated.sqlite3"
            request = Path(directory) / "request.json"
            request.write_text(json.dumps({
                "python_exe": sys._base_executable,
                "stages": [],
            }), encoding="utf-8")
            for name, extra, expected in (
                ("verify.ps1", f"-InternalRequestPath {quote(request)}",
                 "Internal request must contain exactly one matching planned stage and a log path."),
            ):
                with self.subTest(gate=name):
                    self.run_script(f"""
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH = {quote(ledger)}
$env:SIMULATION_PYTHON_EXE = 'prior-runtime'
try {{
    & {quote(ROOT / 'tools/repository' / name)} -PythonExe {quote(sys._base_executable)} `
        -InternalStage fixture_missing {extra}
    throw 'missing stage error'
}} catch {{ if ($_.Exception.Message -ne {quote(expected)}) {{ throw }} }}
if ($env:SIMULATION_PYTHON_EXE -ne 'prior-runtime') {{ throw 'runtime environment leaked' }}
""")
            self.assertFalse(ledger.exists(), "invalid stages acquired resources")

    def run_script(self, text: str) -> subprocess.CompletedProcess[str]:
        environment = dict(os.environ)
        environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
        completed = subprocess.run(
            [shutil.which("pwsh"), "-NoProfile", "-Command", text + "\nexit 0\n"],
            cwd=ROOT, env=environment, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30, check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        return completed

    def prelude(self) -> str:
        return f"""
. {quote(SUPPORT)}
function Get-HostResourceBudget {{ param($Stage, $Role) return @{{ stage=$Stage; role=$Role }} }}
function Enter-HostResourceStage {{ param($Stage, $Role, $Budget)
    if ($Budget.stage -ne $Stage -or $Budget.role -ne $Role) {{ throw 'wrong budget' }}
    $script:acquired += 1
    return @{{ token='isolated-mock' }}
}}
function Exit-HostResourceStage {{ param($Lease)
    if ($Lease.token -ne 'isolated-mock') {{ throw 'wrong lease' }}
    $script:released += 1
}}
$script:acquired = 0
$script:released = 0
"""

    def test_logged_stage_flushes_while_alive_and_closes_after_success_or_error(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_stream_") as directory:
            root = Path(directory)
            emitter = root / "emitter.py"
            emitter.write_text(
                "import sys\nprint('LATER_STDOUT', flush=True)\n"
                "print('NATIVE_STDERR', file=sys.stderr, flush=True)\n",
                encoding="utf-8", newline="\n",
            )
            for failed in (False, True):
                with self.subTest(failed=failed):
                    log = root / f"stage_{failed}.log"
                    release = root / f"release_{failed}"
                    script = root / f"stage_{failed}.ps1"
                    script.write_text(self.prelude() + f"""
$okay = Invoke-LoggedGateStage -Name fixture -LogPath {quote(log)} -Action {{
    Invoke-RecordedGateStage -Name fixture -Reason fixture -Action {{
        Write-Output 'FIRST_LINE'
        while (-not (Test-Path -LiteralPath {quote(release)})) {{ Start-Sleep -Milliseconds 20 }}
        & {quote(sys.executable)} {quote(emitter)}
        if ($LASTEXITCODE -ne 0) {{ throw 'native emitter failed' }}
        {"throw 'EXPECTED_STAGE_ERROR'" if failed else "Write-Output 'FINAL_LINE'"}
    }}
}}
if ($okay -ne ${str(not failed).lower()}) {{ throw 'stage success result changed' }}
$exclusive = [IO.File]::Open({quote(log)}, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
$exclusive.Dispose()
Write-Output "STAGE_RESULT=$okay"
exit 0
""", encoding="utf-8", newline="\n")
                    process = subprocess.Popen(
                        [shutil.which("pwsh"), "-NoProfile", "-File", str(script)],
                        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding="utf-8", errors="replace",
                    )
                    try:
                        deadline = time.monotonic() + 15
                        text = ""
                        while process.poll() is None and time.monotonic() < deadline:
                            if log.exists():
                                text = log.read_text(encoding="utf-8")
                                if "FIRST_LINE" in text:
                                    break
                            time.sleep(0.025)
                        self.assertIn("FIRST_LINE", text)
                        self.assertIsNone(process.poll(), "stage exited before live log observation")
                        self.assertNotIn("LATER_STDOUT", text)
                    finally:
                        release.touch()
                        stdout, stderr = process.communicate(timeout=20)
                    self.assertEqual(process.returncode, 0, stdout + stderr)
                    text = log.read_text(encoding="utf-8")
                    self.assertLess(text.index("FIRST_LINE"), text.index("LATER_STDOUT"))
                    self.assertIn("NATIVE_STDERR", text)
                    self.assertIn("EXPECTED_STAGE_ERROR" if failed else "FINAL_LINE", text)
                    self.assertNotIn("FIRST_LINE", stdout, "live stage output bypassed stable replay")
                    result = json.loads(Path(str(log) + ".result.json").read_text(encoding="utf-8"))
                    self.assertEqual(result["status"], "FAIL" if failed else "PASS")
                    self.assertIsNotNone(result["finished_at"])

    def test_action_releases_on_success_and_failure(self) -> None:
        self.run_script(self.prelude() + """
function Invoke-TestStage {
    param([scriptblock]$Action)
    Invoke-ResourceBudgetedGateAction -Name 'first' -Action { & $Action }
}
Invoke-TestStage -Action { 'work' }
try {
    Invoke-ResourceBudgetedGateAction -Name 'second' -Action { throw 'expected failure' }
    throw 'missing failure'
} catch {
    if ($_.Exception.Message -ne 'expected failure') { throw }
}
if ($script:acquired -ne 2 -or $script:released -ne 2) { throw 'reservation leaked' }
""")

    def test_ruff_worker_limit_restores_environment_after_failure(self) -> None:
        self.run_script(self.prelude() + """
$env:RAYON_NUM_THREADS = '3'
foreach ($stage in @('ruff_all', 'ruff_changed_python')) {
    try {
        Invoke-ResourceBudgetedGateAction -Name $stage -Action {
            if ($env:RAYON_NUM_THREADS -ne '1') { throw 'worker limit missing' }
            throw 'fixture failure'
        }
    } catch { if ($_.Exception.Message -ne 'fixture failure') { throw } }
    if ($env:RAYON_NUM_THREADS -ne '3') { throw 'worker environment leaked' }
}
Remove-Item Env:RAYON_NUM_THREADS
Invoke-ResourceBudgetedGateAction -Name 'ruff_all' -Action {
    if ($env:RAYON_NUM_THREADS -ne '1') { throw 'worker limit missing' }
}
if ($env:RAYON_NUM_THREADS) { throw 'unset worker environment not restored' }
""")

    @unittest.skipUnless(os.name == "nt", "Windows console code-page inheritance contract")
    def test_stage_utf8_reaches_python_child_powershell_and_restores_cp936(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_encoding_") as directory:
            root = Path(directory)
            child = root / "child.ps1"
            child.write_text(
                "[Console]::Out.WriteLine('中文标准输出')\n"
                "[Console]::Error.WriteLine('中文错误输出')\nexit 7\n",
                encoding="utf-8", newline="\n",
            )
            probe = root / "probe.py"
            probe.write_text("""import subprocess, sys
result = subprocess.run([sys.argv[1], '-NoProfile', '-File', sys.argv[2]],
    cwd=sys.argv[3], capture_output=True, timeout=15, check=False)
assert result.returncode == 7
stdout, stderr = result.stdout, result.stderr
if sys.argv[4] == 'before':
    assert stdout.decode('cp936').strip() == '中文标准输出'
    assert stderr.decode('cp936').strip() == '中文错误输出'
    try:
        stderr.decode('utf-8')
    except UnicodeDecodeError:
        pass
    else:
        raise AssertionError('CP936 reproduction did not reach the child')
else:
    assert stdout == '中文标准输出\\r\\n'.encode('utf-8')
    assert stderr == '中文错误输出\\r\\n'.encode('utf-8')
print('ENCODING_PROBE=' + sys.argv[4])
""", encoding="utf-8", newline="\n")
            completed = self.run_script(self.prelude() + f"""
$prior = [Console]::OutputEncoding
try {{
    [Console]::OutputEncoding = [Text.Encoding]::GetEncoding(936)
    & {quote(sys.executable)} {quote(probe)} {quote(shutil.which('pwsh'))} {quote(child)} {quote(root)} before
    if ($LASTEXITCODE -ne 0) {{ throw 'CP936 reproduction failed' }}
    foreach ($failed in @($false, $true)) {{
        try {{
            Invoke-ResourceBudgetedGateAction -Name outer -Action {{
                if ([Console]::OutputEncoding.CodePage -ne 65001) {{ throw 'outer is not UTF8' }}
                try {{
                    Invoke-ResourceBudgetedGateAction -Name nested -Action {{
                        & {quote(sys.executable)} {quote(probe)} {quote(shutil.which('pwsh'))} {quote(child)} {quote(root)} stage
                        if ($LASTEXITCODE -ne 0) {{ throw 'UTF8 transport failed' }}
                        if ($failed) {{ throw 'expected encoding fixture failure' }}
                    }}
                }} finally {{
                    if ([Console]::OutputEncoding.CodePage -ne 65001) {{ throw 'nested restore failed' }}
                }}
            }}
            if ($failed) {{ throw 'failure was swallowed' }}
        }} catch {{
            if (-not $failed -or $_.Exception.Message -ne 'expected encoding fixture failure') {{ throw }}
        }}
        if ([Console]::OutputEncoding.CodePage -ne 936) {{ throw 'outer restore failed' }}
    }}
    if ($script:acquired -ne 4 -or $script:released -ne 4) {{ throw 'encoding fixture lease leaked' }}
}} finally {{ [Console]::OutputEncoding = $prior }}
""")
            self.assertEqual(completed.stdout.count("ENCODING_PROBE=before"), 1)
            self.assertEqual(completed.stdout.count("ENCODING_PROBE=stage"), 2)

    def test_group_unwinding_waits_for_its_child_before_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_fixture_") as directory:
            child = Path(directory) / "child.ps1"
            summary = Path(directory) / "summary.json"
            child.write_text(
                "param($InternalStage, $InternalLogPath)\nStart-Sleep -Seconds 1\n"
                "Set-Content -LiteralPath $InternalLogPath -Value 'CHILD_FINISHED'\n",
                encoding="utf-8",
            )
            started = time.monotonic()
            completed = self.run_script(self.prelude() + f"""
$env:TEMP = {quote(directory)}
$env:TMP = {quote(directory)}
$script:started = $null
function Start-Process {{
    param($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru)
    if ($null -ne $script:started) {{ throw 'injected second launch failure' }}
    $script:started = Microsoft.PowerShell.Management\Start-Process @PSBoundParameters
    $script:childId = $script:started.Id
    return $script:started
}}
$items = @(
    [pscustomobject]@{{Name='first';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='second';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='third';Run=$true;Reason='fixture';RequiresStages=@('second')}}
)
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure = $null
try {{
    Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary `
        -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
        -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
        -FailureMessage 'test group failed' -InvokeInlineStage {{ throw 'unexpected inline' }} `
        -InvokeSkipStage {{ throw 'unexpected skip' }}
    throw 'missing launch failure'
}} catch {{
    $failure = $_
    if ($_.Exception.Message -ne 'injected second launch failure') {{ throw }}
}} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
if ($null -eq $script:started) {{ throw 'first child never started' }}
# The Process object has been disposed; natural completion precedes cleanup.
if (Get-Process -Id $script:childId -ErrorAction SilentlyContinue) {{ throw 'child survived' }}
""")
            self.assertGreaterEqual(time.monotonic() - started, 0.8)
            retained = re.search(r"^GATE_DIAGNOSTICS=RETAINED PATH=(.+)$", completed.stdout, re.MULTILINE)
            self.assertIsNotNone(retained, completed.stdout)
            group = Path(retained.group(1).strip())
            self.assertEqual(group.parent.resolve(), Path(directory).resolve())
            self.assertIn("CHILD_FINISHED", (group / "00_first.log").read_text(encoding="utf-8"))
            self.assertIn("injected second launch failure", (group / "group_failure.log").read_text(encoding="utf-8"))
            self.assertFalse((group / "matplotlib").exists())
            document = json.loads(summary.read_text(encoding="utf-8"))
            records = {record["name"]: record for record in document["stages"]}
            self.assertEqual(document["status"], "FAIL")
            self.assertEqual(records["first"]["status"], "PASS")
            self.assertEqual(records["second"]["reason_code"], "CHILD_START_FAILED")
            self.assertEqual(records["third"]["status"], "BLOCKED")
            self.assertEqual(records["third"]["reason_code"], "PREREQUISITE_NOT_PASSED")

    def test_group_cleanup_failure_preserves_published_outcomes_and_primary(self):
        for child_exit, mode in ((7, "normal"), (0, "normal"),
                                 (7, "warning_stop"), (0, "partial_delete")):
            with self.subTest(child_exit=child_exit, mode=mode), tempfile.TemporaryDirectory(
                prefix="gate_cleanup_primary_"
            ) as directory:
                root = Path(directory)
                (root / "test_probe.py").write_text(
                    "import unittest\nclass Probe(unittest.TestCase):\n"
                    " def test_actual(self): self.assertTrue(True)\n", encoding="utf-8"
                )
                child = root / "child.ps1"
                child.write_text(f"""
param($InternalStage,$InternalLogPath)
$env:PYTHONPATH={quote(ROOT)}
Set-Location -LiteralPath {quote(root)}
& {quote(sys.executable)} -m tools.repository.gate_unittest test_probe *> $InternalLogPath
if($LASTEXITCODE-ne0){{exit $LASTEXITCODE}}
if($InternalStage-eq'actual'){{exit {child_exit}}}
exit 0
""", encoding="utf-8")
                summary = root / "summary.json"
                completed = self.run_script(self.prelude() + f"""
$env:TEMP={quote(root)};$env:TMP={quote(root)}
$script:cleanupCalls=0;$script:retentionWrites=0
$script:fixtureWriter=(Get-Command Write-GateRunSummary).ScriptBlock
function Write-GateRunSummary {{
 param($Summary)
 if($script:cleanupCalls-gt0-and$Summary.Document.status-eq'RUNNING'){{
  $script:retentionWrites++
  if({quote(mode)}-eq'warning_stop'){{throw 'INJECTED_RETENTION_PUBLISH_FAILURE'}}
 }}
 & $script:fixtureWriter @PSBoundParameters
}}
function Remove-GateTemporaryDirectory {{
 param($Path,$ExpectedNamePrefix)
 $script:cleanupCalls++
 $persisted=Get-Content -LiteralPath {quote(summary)} -Raw|ConvertFrom-Json
 $row=$persisted.stages[0]
 if($row.child_exit_code-ne{child_exit}-or$row.test_outcomes.Count-ne1-or$row.test_outcomes[0].outcome-ne'success'){{throw 'OUTCOMES_NOT_PUBLISHED_BEFORE_CLEANUP'}}
 if({child_exit}-eq7-and[IO.Path]::GetFileName($Path)-ne'matplotlib'){{throw 'wrong failed-group cleanup target'}}
 if({child_exit}-eq0-and[IO.Path]::GetFileName($Path)-notlike'gate_cleanup_test_*'){{throw 'wrong successful-group cleanup target'}}
 if({quote(mode)}-eq'partial_delete'){{
  $deleted=$persisted.stages[0].log_path
  Remove-Item -LiteralPath $deleted -ErrorAction Stop
  if(Test-Path -LiteralPath $deleted){{throw 'partial deletion did not happen'}}
 }}
 throw 'INJECTED_CLEANUP_FAILURE'
}}
$items=@('actual','peer')|ForEach-Object{{[pscustomobject]@{{Name=$_;Run=$true;Reason='fixture'}}}}
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure=$null
$priorWarningPreference=$WarningPreference
if({quote(mode)}-eq'warning_stop'){{$WarningPreference='Stop'}}
try{{
 Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} -ChildBaseArguments @() -TempNamePrefix gate_cleanup_test_ -FailureMessage 'original group failure' -InvokeSkipStage {{throw 'unexpected skip'}} -InvokeInlineStage {{throw 'unexpected fallback'}}
}}catch{{$failure=$_}}finally{{$WarningPreference=$priorWarningPreference;Complete-GateRunSummary -Summary $summary -Failure $failure}}
if($null-eq$failure){{throw 'cleanup failure was swallowed'}}
if({child_exit}-eq7){{
 if($failure.Exception.Message-ne'original group failure: actual=7'){{throw ('PRIMARY_REPLACED: '+$failure.Exception.Message)}}
 if($failure.Exception.Data['gate_group_cleanup_error']-notmatch'INJECTED_CLEANUP_FAILURE'){{throw 'cleanup secondary not retained'}}
}}elseif($failure.Exception.Message-ne'INJECTED_CLEANUP_FAILURE'){{throw 'success cleanup failure not propagated'}}
if($script:cleanupCalls-ne1){{throw 'cleanup repeated'}}
if($script:retentionWrites-ne1){{throw "retention snapshot repeated: $script:retentionWrites"}}
if($script:acquired-ne$script:released){{throw 'admission/release unbalanced'}}
Write-Output 'CLEANUP_PRIMARY_BOUNDARY=PASS'
""")
                self.assertIn("CLEANUP_PRIMARY_BOUNDARY=PASS", completed.stdout)
                document = json.loads(summary.read_text(encoding="utf-8-sig"))
                self.assertEqual(document["status"], "FAIL")
                row = document["stages"][0]
                self.assertEqual(row["child_exit_code"], child_exit)
                self.assertEqual(row["log_retained"], mode != "partial_delete")
                self.assertEqual(row["status"], "FAIL" if child_exit else "PASS")
                self.assertEqual([x["outcome"] for x in row["test_outcomes"]], ["success"])
                started = re.search(r"GATE_PROCESS=START NAME=actual PID=(\d+) LOG_PATH=(.+)", completed.stdout)
                self.assertIsNotNone(started, completed.stdout)
                self.assertEqual(Path(started.group(2).strip()).is_file(), mode != "partial_delete")
                peer = document["stages"][1]
                self.assertTrue(peer["log_retained"])
                self.assertTrue(Path(peer["log_path"]).is_file())
                self.assertEqual(peer["child_exit_code"], 0)

        # NON_NATIVE exact-finally branch fixture, not a public-group E2E claim.
        with self.subTest(mode="finalization_and_cleanup"), tempfile.TemporaryDirectory(
            prefix="gate_finalization_cleanup_"
        ) as directory:
            root = Path(directory)
            log = root / "actual.log"
            (root / "test_probe.py").write_text(
                "import unittest\nclass Probe(unittest.TestCase):\n"
                " def test_actual(self): self.assertTrue(True)\n", encoding="utf-8"
            )
            child = root / "child.ps1"
            child.write_text(f"""
$env:PYTHONPATH={quote(ROOT)}
Set-Location -LiteralPath {quote(root)}
& {quote(sys.executable)} -m tools.repository.gate_unittest test_probe *> {quote(log)}
$code=$LASTEXITCODE
$null=[Console]::ReadLine()
exit $code
""", encoding="utf-8")
            summary = root / "summary.json"
            completed = self.run_script(self.prelude() + f"""
$functionAst=(Get-Command Invoke-IndependentGateStageGroup).ScriptBlock.Ast
$blocks=@($functionAst.FindAll({{
 param($node)
 $node-is[Management.Automation.Language.TryStatementAst]-and$null-ne$node.Finally-and
 $node.Finally.Extent.Text.Contains('# Do not release the work/log directory while a child is alive.')
}},$true))
if($blocks.Count-ne1){{throw 'unique actual finally AST not found'}}
$extent=$blocks[0].Finally.Extent.Text
$actualFinally=[scriptblock]::Create($extent.Substring(1,$extent.Length-2))
$items=@([pscustomobject]@{{Name='actual';Run=$true;Reason='branch fixture'}})
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$info=[Diagnostics.ProcessStartInfo]::new()
$info.FileName=(Get-Command pwsh).Source;$info.UseShellExecute=$false
$info.RedirectStandardInput=$true
foreach($argument in @('-NoProfile','-File',{quote(child)})){{$info.ArgumentList.Add($argument)}}
$process=[Diagnostics.Process]::new();$process.StartInfo=$info
$null=$process.Start()
if($process.HasExited){{throw 'owned child ended before explicit input release'}}
$records=@{{actual=[pscustomobject]@{{Process=$process;LogPath={quote(log)}}}}}
$groupFailure=$null;$groupSucceeded=$false
$groupRoot={quote(root)};$TempNamePrefix='gate_finalization_cleanup_'
$originalMatplotlibConfig=$env:MPLCONFIGDIR
$script:reporterCalls=0;$script:cleanupCalls=0
$reportCompletions={{
 $script:reporterCalls++
 if(-not$process.HasExited-or$process.ExitCode-ne0){{throw 'natural owned process drain not confirmed'}}
 $evidence=Read-GateTestOutcomeEvidence -LogPath {quote(log)} -Stage actual -RequireInvocation
 Set-GateStageResult -Summary $summary -Name actual -Result @{{status='PASS';exit_code=0;child_exit_code=0;log_path={quote(log)};log_retained=$true;test_outcomes=@($evidence.outcomes);test_outcome_invocations=@($evidence.invocations)}}
 throw 'OWNED_FINALIZATION_PRIMARY'
}}
function Remove-GateTemporaryDirectory {{
 param($Path,$ExpectedNamePrefix)
 $script:cleanupCalls++
 if([IO.Path]::GetFileName($Path)-ne'matplotlib'){{throw 'wrong branch cleanup target'}}
 throw 'OWNED_FINALIZATION_CLEANUP_SECONDARY'
}}
$process.StandardInput.WriteLine('release')
$process.StandardInput.Close()
$failure=$null
try{{& $actualFinally}}catch{{$failure=$_}}
finally{{Complete-GateRunSummary -Summary $summary -Failure $failure}}
if($null-eq$failure-or$failure.Exception.Message-ne'OWNED_FINALIZATION_PRIMARY'){{throw 'finalization primary replaced'}}
if($failure.Exception.Data['gate_group_cleanup_error']-ne'OWNED_FINALIZATION_CLEANUP_SECONDARY'){{throw 'branch cleanup secondary lost'}}
if($script:reporterCalls-ne1-or$script:cleanupCalls-ne1){{throw 'branch invocation counts differ'}}
Write-Output 'NON_NATIVE_FINALIZATION_BRANCH=PASS'
""")
            self.assertIn("NON_NATIVE_FINALIZATION_BRANCH=PASS", completed.stdout)
            document = json.loads(summary.read_text(encoding="utf-8-sig"))
            self.assertEqual(document["status"], "FAIL")
            self.assertEqual(document["error"], "OWNED_FINALIZATION_PRIMARY")
            row = document["stages"][0]
            self.assertEqual(row["child_exit_code"], 0)
            self.assertEqual([x["outcome"] for x in row["test_outcomes"]], ["success"])
            self.assertTrue(row["log_retained"])
            self.assertTrue(log.is_file())

    def test_failed_group_keeps_reported_logs_until_explicit_cleanup(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_fixture_") as directory:
            child = Path(directory) / "child.ps1"
            summary = Path(directory) / "summary.json"
            child.write_text(
                "param($InternalStage, $InternalLogPath)\n"
                "Set-Content -LiteralPath $InternalLogPath -Value ('DIAG_' + $InternalStage)\n"
                "if ($InternalStage -eq 'second') { exit 7 }\n",
                encoding="utf-8",
            )
            completed = self.run_script(self.prelude() + f"""
$env:TEMP = {quote(directory)}
$env:TMP = {quote(directory)}
$items = @(
    [pscustomobject]@{{Name='first';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='second';Run=$true;Reason='fixture'}}
)
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
$failure = $null
try {{
    Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary `
        -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
        -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
        -FailureMessage 'test group failed' -InvokeInlineStage {{ throw 'unexpected inline' }} `
        -InvokeSkipStage {{ throw 'unexpected skip' }}
    throw 'missing stage failure'
}} catch {{
    $failure = $_
    if ($_.Exception.Message -ne 'test group failed: second=7') {{ throw }}
}} finally {{ Complete-GateRunSummary -Summary $summary -Failure $failure }}
""")
            reported_logs = re.findall(
                r"^GATE_PROCESS=START NAME=(\w+) PID=\d+ LOG_PATH=(.+)$",
                completed.stdout, re.MULTILINE,
            )
            self.assertEqual(len(reported_logs), 2, completed.stdout)
            self.assertIn("GATE_DIAGNOSTICS=TEMPORARY PATH=", completed.stdout)
            self.assertIn("GATE_DIAGNOSTICS=RETAINED PATH=", completed.stdout)
            self.assertNotIn("GATE_DIAGNOSTICS=CLEANED PATH=", completed.stdout)
            document = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(document["status"], "FAIL")
            self.assertEqual([record["status"] for record in document["stages"]], ["PASS", "FAIL"])
            self.assertEqual(document["stages"][1]["child_exit_code"], 7)
            self.assertTrue(all(record["log_retained"] for record in document["stages"]))
            for name, log_path in reported_logs:
                log = Path(log_path.strip())
                self.assertEqual(log.parent.parent.resolve(), Path(directory).resolve())
                self.assertEqual(log.read_text(encoding="utf-8").strip(), f"DIAG_{name}")
                self.assertFalse((log.parent / "matplotlib").exists())
            command = re.search(
                r"^GATE_DIAGNOSTICS_CLEANUP=AFTER_REVIEW COMMAND=(.+)$", completed.stdout, re.MULTILINE,
            )
            self.assertIsNotNone(command, completed.stdout)
            self.run_script(self.prelude() + f"""
$env:TEMP = {quote(directory)}
$env:TMP = {quote(directory)}
{command.group(1)}
""")
            self.assertFalse(Path(reported_logs[0][1].strip()).parent.exists())

    def test_missing_child_evidence_retains_nonzero_exit_without_rerunning(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_fixture_") as directory:
            root = Path(directory)
            child = root / "child.ps1"
            child.write_text("param($InternalStage, $InternalLogPath)\nexit 7\n", encoding="utf-8")
            summary = root / 'summary.json'
            completed = self.run_script(self.prelude() + f"""
$env:TEMP = {quote(directory)}
$env:TMP = {quote(directory)}
$items = @(@{{Name='first';Run=$true;Reason='fixture'}}, @{{Name='second';Run=$true;Reason='fixture'}})
$summary=New-GateRunSummary -Items $items -GateName fixture -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
try {{
    Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary `
        -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
        -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
        -FailureMessage 'test group failed' -InvokeInlineStage {{Set-Content -LiteralPath {quote(root / 'inline_started')} -Value unexpected}} `
        -InvokeSkipStage {{ throw 'unexpected skip' }}
    throw 'missing evidence failure was not raised'
}} catch {{
    if ($_.Exception.Message -notlike 'test group failed: *CHILD_EVIDENCE_MISSING(child_exit_code=7)*') {{ throw }}
    Complete-GateRunSummary -Summary $summary -Failure $_
}}
""")
            logs = re.findall(r"^GATE_PROCESS=START .+ LOG_PATH=(.+)$", completed.stdout, re.MULTILINE)
            self.assertEqual(len(logs), 2, completed.stdout)
            self.assertFalse((root / 'inline_started').exists())
            rows = json.loads(summary.read_text(encoding='utf-8'))['stages']
            self.assertEqual([(r['status'], r['reason_code'], r['exit_code'], r['child_exit_code'], r['log_retained'])
                              for r in rows], [('FAIL', 'CHILD_EVIDENCE_MISSING', 7, 7, False)] * 2)
            for log_path in logs:
                log = Path(log_path.strip())
                self.assertEqual(log.parent.parent.resolve(), root.resolve())
                self.assertFalse(log.exists())
            self.assertIn('CHILD_EVIDENCE_MISSING(child_exit_code=7)',
                          (log.parent / 'group_failure.log').read_text(encoding='utf-8'))

    def test_python_partition_catalog_rejects_wrong_discovery_scope_and_parent_preflight(self) -> None:
        with tempfile.TemporaryDirectory(prefix="python_partition_contract_") as directory:
            root=Path(directory); common=root/"tools/repository"; common.mkdir(parents=True); (root/"tests/contracts").mkdir(parents=True)
            (root/"src/msplatform/components").mkdir(parents=True)
            for name in ("gate_catalog_support.ps1", "parallel_gate_support.ps1"):
                shutil.copyfile(ROOT / "tools/repository" / name, common / name)
            process_support = root / "src/msplatform/execution/resources/resource_process_support.ps1"
            process_support.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / process_support.relative_to(root), process_support)
            route=dict(stage="fixture",owner="fixture",dependency_profile="locked",matches=[dict(prefix="tools/repository/",reason="fixture")],
                command=dict(runner="python",arguments=["-m","tools.repository.gate_unittest","discover","-s","tests/contracts","-p","test_*.py"]),
                test_selection=dict(scope="tests/contracts/",roots=["tests/contracts/"]),partition_preflight=False,
                repository_gate_partition=dict(count=3,default_seconds=1,measured_seconds={}))
            (common/"gate_catalog.json").write_text(json.dumps(dict(schema_version=2,role="repository_gate_catalog",routes=[route])),encoding="utf-8")
            result=self.run_script(f"""
. {quote(common/'gate_catalog_support.ps1')}
$path={quote(common/'gate_catalog.json')};$root={quote(root)}
$null=Read-GateCatalog -RepoRoot $root
$original=Get-Content $path -Raw
foreach($case in @('scope','runner','parent','plain_unittest')){{
 $document=$original|ConvertFrom-Json -Depth 32
 if($case-eq'scope'){{$document.routes[0].command.arguments[4]='tests/components/other/tests'}}
 if($case-eq'runner'){{$document.routes[0].command.arguments=@('tools/repository/arbitrary.py')}}
 if($case-eq'parent'){{$document.routes[0].partition_preflight=$true}}
 if($case-eq'plain_unittest'){{$document.routes[0].command.arguments[1]='unittest'}}
 $document|ConvertTo-Json -Depth 32|Set-Content $path
 $rejected=$false
 try{{$null=Read-GateCatalog -RepoRoot $root}}catch{{$rejected=$_.Exception.Message-match'Invalid repository gate test partition|Gate tests must use tools.repository.gate_unittest'}}
 if(-not$rejected){{throw "Invalid Python partition accepted: $case"}}
}}
'PYTHON_PARTITION_CONTRACT=PASS'
""")
            self.assertIn("PYTHON_PARTITION_CONTRACT=PASS",result.stdout)

    def test_expanded_subroots_do_not_claim_complete_owner_scope(self) -> None:
        with tempfile.TemporaryDirectory(prefix="partial_owner_roots_") as directory:
            root=Path(directory)
            for relative in ("tests/components/fixture/tests/selected/test_a.py","tests/components/fixture/tests/other/test_b.py"):
                path=root/relative
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text("",encoding="utf-8")
            result=self.run_script(f"""
. {quote(ROOT/'tools/repository/gate_catalog_support.ps1')}
$route=[pscustomobject]@{{dependency_profile='locked';test_selection=[pscustomobject]@{{
 roots=@('tests/components/fixture/tests/selected/');scope='tests/components/fixture/tests/'}}}}
$selection=Get-GateChangedTests -Route $route -ChangedPaths @('tests/components/fixture/tests/selected/__init__.py') `
 -KnownTestRoots @('tests/components/fixture/tests/selected/','tests/components/fixture/tests/other/') -RepoRoot {quote(root)}
if(-not$selection.Expanded-or$selection.CompleteOwner){{throw 'Expanded subroot was mistaken for a complete scope'}}
if(($selection.Modules-join',')-ne'tests/components/fixture/tests/selected/test_a.py'){{throw 'fixture did not exercise a real partial discovery'}}
$selection|ConvertTo-Json -Depth 16 -Compress
""")
            self.assertFalse(json.loads(result.stdout.strip().splitlines()[-1])["CompleteOwner"])

    def test_python_owner_partitions_reuse_selected_modules_without_rediscovery(self) -> None:
        paths = sorted((ROOT/"tests/contracts").glob("test_*.py"))
        selected = [path.relative_to(ROOT).as_posix() for path in paths]
        expected = {name.removesuffix(".py").replace("/", ".") for name in selected}
        route = next(row for row in json.loads((ROOT/"tools/repository/gate_catalog.json").read_text(encoding="utf-8"))["routes"]
                     if row["stage"] == "machine_contracts")
        configured_count = route["repository_gate_partition"]["count"]
        result = self.run_script(self.prelude()+f"""
. {quote(ROOT/'tools/repository/gate_catalog_support.ps1')}
$route=(Get-Content {quote(ROOT/'tools/repository/gate_catalog.json')} -Raw|ConvertFrom-Json -Depth 32).routes|Where-Object stage -eq 'machine_contracts'
$selected=@({','.join(quote(name) for name in selected)})
function Get-ChildItem {{throw 'already-selected owner modules were rediscovered'}}
$parts=@(Get-GateRepositoryTestPartitions -Route $route -RepoRoot {quote(ROOT)} -Modules $selected)
ConvertTo-Json -InputObject $parts -Depth 32 -Compress
""")
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        parts = json.loads(result.stdout.strip().splitlines()[-1])
        modules = [name for part in parts for name in part["modules"]]
        self.assertEqual(set(modules), expected)
        self.assertEqual(len(modules), len(expected))
        self.assertEqual(len(parts), min(configured_count, len(expected)))

    def test_python_owner_compiled_partitions_keep_import_roots_and_exit_seven(self) -> None:
        with tempfile.TemporaryDirectory(prefix="python_gate_partition_") as directory:
            root=Path(directory); common=root/"tools/repository"; modules_root=root/"tests/contracts"
            modules_root.mkdir(parents=True)
            (root/"tests/__init__.py").write_text("", encoding="utf-8")
            (modules_root/"__init__.py").write_text("", encoding="utf-8")
            (root/"temporary").mkdir(); (root/"src").mkdir()
            for name in ("verify.ps1","parallel_gate_support.ps1","require_powershell7.ps1","resource_process_support.ps1","gate_unittest.py"):
                source = ROOT / ("src/msplatform/execution/resources" if name in ("require_powershell7.ps1", "resource_process_support.ps1") else "tools/repository") / name
                destination = root / source.relative_to(ROOT)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            (common/"gate_catalog_support.ps1").write_text(
                (ROOT/"tools/repository/gate_catalog_support.ps1").read_text(encoding="utf-8")+r"""
$script:originalPartitioner=${function:Get-GateRepositoryTestPartitions}
function Get-GateRepositoryTestPartitions {param($Route,$RepoRoot,$Modules)
 Add-Content -LiteralPath $env:PARTITION_COUNT -Value 'partition'
 & $script:originalPartitioner @PSBoundParameters
}
function Read-GateCatalog {param($RepoRoot)
 Add-Content -LiteralPath $env:CATALOG_COUNT -Value 'catalog'
 @([pscustomobject]@{stage='machine_contracts';owner='machine_contracts';dependency_profile='locked';matches=@([pscustomobject]@{prefix='tests/contracts/';reason='fixture'});
 command=[pscustomobject]@{runner='python';arguments=@('-m','tools.repository.gate_unittest','discover','-s','tests/contracts','-p','test_*.py')};
 test_selection=[pscustomobject]@{scope='tests/contracts/';roots=@('tests/contracts/')};partition_preflight=$false;
 repository_gate_partition=[pscustomobject]@{count=3;default_seconds=1;measured_seconds=[pscustomobject]@{test_a=3;test_b=2;test_c=1}}})
}
""",encoding="utf-8",newline="\n")
            (common/"host_execution_lease.ps1").write_text(
                "function Get-HostResourceBudget {param($Stage,$Role) @{}}\n"
                "function Enter-HostResourceStage {param($Stage,$Role,$Budget) @{}}\n"
                "function Exit-HostResourceStage {param($Lease)}\n",encoding="utf-8")
            (common/"verify_documentation.ps1").write_text("param($PythonExe)\n",encoding="utf-8")
            (common/"verify_repository_hygiene.ps1").write_text("# Inert hygiene fixture.\n", encoding="utf-8")
            for name in ("verify_repository_text_bytes","verify_development_standards"):
                (common/(name+".py")).write_text("pass\n",encoding="utf-8")
            (modules_root/"fixture_helper.py").write_text("VALUE=7\n",encoding="utf-8")
            for name in "abc":
                (modules_root/("test_"+name+".py")).write_text(
                    "import os\nimport unittest\nfrom pathlib import Path\nfrom fixture_helper import VALUE\n"
                    f"with Path(os.environ['MODULE_EVENTS']).open('a') as stream:\n    stream.write('{name}\\n')\n"
                    +( "if os.environ.get('TOY_FAIL'):\n    raise SystemExit(7)\n" if name=="b" else "")+
                    "class Probe(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(VALUE,7)\n",encoding="utf-8")
            env=dict(os.environ,TEMP=str(root/"temporary"),TMP=str(root/"temporary"),PYTHONDONTWRITEBYTECODE="1",
                     PARTITION_COUNT=str(root/"partition.txt"),CATALOG_COUNT=str(root/"catalog.txt"),MODULE_EVENTS=str(root/"events.txt"))
            env.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",None)
            plan=root/"plan.json"
            prepared=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(common/"verify.ps1"),
                "-Scope","Repository","-PlanOnly","-PlanPath",str(plan),"-PythonExe",sys.executable,"-MaxConcurrency","3"],
                cwd=root,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
            document=json.loads(plan.read_text(encoding="utf-8"))
            self.assertEqual(document["resource_context"]["requested_workers"], 3)
            self.assertEqual(document["resource_context"]["resolved_workers"], 3)
            children=[row for row in document["stages"] if row["name"].startswith("machine_contracts__tests_")]
            selected=[name for row in children for name in row["command"]["arguments"][2:]]
            self.assertCountEqual(selected,["tests.contracts.test_"+name for name in "abc"])
            self.assertFalse(any(row["name"]=="machine_contracts" for row in document["stages"]))
            self.assertTrue(all(row["command"]["python_path_roots"]==[".", "tests/contracts/"] for row in children))
            for failed in (False,True):
                with self.subTest(failed=failed):
                    (root/"events.txt").unlink(missing_ok=True)
                    summary=root/("failed.json" if failed else "passed.json")
                    child_env={**env,**({"TOY_FAIL":"1"} if failed else {})}
                    result=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(common/"verify.ps1"),
                        "-PlanPath",str(plan),"-MaxConcurrency","3","-SummaryPath",str(summary)],
                        cwd=root,env=child_env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=60)
                    self.assertTrue(summary.exists(), result.stdout+result.stderr)
                    records=json.loads(summary.read_text(encoding="utf-8"))
                    parts=[row for row in records["stages"] if row["name"].startswith("machine_contracts__tests_")]
                    self.assertEqual(result.returncode==0,not failed,result.stdout+result.stderr)
                    self.assertEqual(sum(row["status"]=="FAIL" for row in parts),int(failed))
                    if failed:self.assertIn("Gate catalog command failed with exit code 7",result.stdout+result.stderr)
                    self.assertCountEqual((root/"events.txt").read_text().splitlines(),list("abc"))
            self.assertEqual((root/"partition.txt").read_text().splitlines(),["partition"])
            self.assertEqual((root/"catalog.txt").read_text().splitlines(),["catalog"])
            narrow=root/"narrow.json"
            planned=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(common/"verify.ps1"),
                "-ChangedPath","tests/contracts/test_a.py","-PlanOnly","-PlanPath",str(narrow),"-PythonExe",sys.executable],
                cwd=root,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            self.assertEqual(planned.returncode,0,planned.stdout+planned.stderr)
            stages=json.loads(narrow.read_text(encoding="utf-8"))["stages"]
            self.assertFalse(any(row["name"].startswith("machine_contracts__tests_") for row in stages))
            owner=next(row for row in stages if row["name"]=="machine_contracts")
            self.assertEqual(owner["command"]["arguments"][2:],["tests/contracts/test_a.py"])
            self.assertEqual((root/"partition.txt").read_text().splitlines(),["partition"])

    def test_repository_partitions_preserve_all_modules_and_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_partition_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            for path in (common, root / "temporary", root / "tests/components/fixture/tests"):
                path.mkdir(parents=True)
            for name in ("verify.ps1", "parallel_gate_support.ps1",
                         "require_powershell7.ps1", "resource_process_support.ps1"):
                source = ROOT / ("src/msplatform/execution/resources" if name in ("require_powershell7.ps1", "resource_process_support.ps1") else "tools/repository") / name
                destination = root / source.relative_to(ROOT)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)
            (common / "gate_catalog_support.ps1").write_text(
                (ROOT / "tools/repository/gate_catalog_support.ps1").read_text(encoding="utf-8") + r'''
$script:originalPartitioner=${function:Get-GateRepositoryTestPartitions}
function Get-GateRepositoryTestPartitions {param($Route,$RepoRoot,$Modules);Add-Content -LiteralPath $env:PARTITION_COUNT -Value 'partition';& $script:originalPartitioner @PSBoundParameters}
function Read-GateCatalog {param($RepoRoot)
    @([pscustomobject]@{stage='fixture';dependency_profile='locked';command=[pscustomobject]@{runner='powershell';script='tools/repository/owner.ps1';parameters=[pscustomobject]@{PythonExe='{python}'}};
      repository_gate_command=[pscustomobject]@{runner='powershell';script='tools/repository/owner.ps1';parameters=[pscustomobject]@{PythonExe='{python}';PreflightOnly=$true}};
      test_selection=[pscustomobject]@{scope='tests/components/fixture/tests/';roots=@('tests/components/fixture/tests/');module_parameter='ChangedTestModules'};
      repository_gate_partition=[pscustomobject]@{count=3;parameter='SelectedTestModules';default_seconds=1;measured_seconds=[pscustomobject]@{test_a=10}}})
}
''', encoding="utf-8", newline="\n")
            (common / "host_execution_lease.ps1").write_text(
                "function Get-HostResourceBudget {param($Stage,$Role) @{}}\n"
                "function Enter-HostResourceStage {param($Stage,$Role,$Budget) @{}}\n"
                "function Exit-HostResourceStage {param($Lease)}\n", encoding="utf-8")
            (common / "verify_documentation.ps1").write_text("param($PythonExe)\n", encoding="utf-8")
            (common / "verify_repository_hygiene.ps1").write_text("# Inert hygiene fixture.\n", encoding="utf-8")
            for name in ("verify_repository_text_bytes", "verify_development_standards"):
                (common / f"{name}.py").write_text("pass\n", encoding="utf-8")
            (common / "owner.ps1").write_text('''param($PythonExe,[switch]$PreflightOnly,[switch]$PreflightValidated,[string[]]$SelectedTestModules)
if($PreflightOnly){if($env:FIXTURE_PREFLIGHT_FAIL){throw 'PREFLIGHT_FAILURE'};Write-Output 'OWNER_PREFLIGHT';return}
if(-not$PreflightValidated){throw 'PARTITION_PREFLIGHT_NOT_BOUND'}
foreach($module in $SelectedTestModules){Write-Output "MODULE=$module"}
if($SelectedTestModules -contains 'tests.components.fixture.tests.test_b'){throw 'SHARD_FAILURE'}
''', encoding="utf-8")
            for name in ("a", "b", "c", "d"):
                (root / f"tests/components/fixture/tests/test_{name}.py").write_text("", encoding="utf-8")
            summary = root / "summary.json"
            env = dict(os.environ, TEMP=str(root / "temporary"), TMP=str(root / "temporary"))
            env.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
            env["PARTITION_COUNT"]=str(root/"partition_count.txt")
            plan=root/"executable_plan.json"
            prepared=subprocess.run([shutil.which("pwsh"),"-NoProfile","-File",str(common/"verify.ps1"),
                "-Scope","Repository","-PlanOnly","-PlanPath",str(plan),"-PythonExe",sys.executable,"-MaxConcurrency","3"],
                cwd=root,env=env,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
            self.assertEqual(prepared.returncode,0,prepared.stdout+prepared.stderr)
            context=json.loads(plan.read_text(encoding="utf-8"))["resource_context"]
            self.assertEqual(context["requested_workers"], 3)
            self.assertEqual(context["resolved_workers"], 3)
            result = subprocess.run(
                [shutil.which("pwsh"), "-NoProfile", "-File", str(common / "verify.ps1"), "-PlanPath", str(plan),
                 "-PythonExe", sys.executable, "-MaxConcurrency", "3", "-SummaryPath", str(summary)],
                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(summary.exists(), result.stdout + result.stderr)
            records = {row["name"]: row for row in json.loads(summary.read_text(encoding="utf-8"))["stages"]}
            parts = [row for name, row in records.items() if name.startswith("fixture__tests_")]
            self.assertEqual(len(parts), 3)
            self.assertEqual(records["fixture"]["status"], "PASS")
            self.assertEqual(sum(row["status"] == "FAIL" for row in parts), 1)
            self.assertTrue(all(row["requires_stages"] == ["fixture"] for row in parts))
            modules = [m for row in parts for m in row["command"]["parameters"]["SelectedTestModules"]]
            self.assertCountEqual(modules, [f"tests.components.fixture.tests.test_{name}" for name in "abcd"])
            self.assertIn("SHARD_FAILURE", result.stdout + result.stderr)
            env["FIXTURE_PREFLIGHT_FAIL"] = "1"
            failed_summary = root / "preflight_failure.json"
            result = subprocess.run(
                [shutil.which("pwsh"), "-NoProfile", "-File", str(common / "verify.ps1"), "-PlanPath", str(plan),
                 "-PythonExe", sys.executable, "-MaxConcurrency", "3", "-SummaryPath", str(failed_summary)],
                cwd=root, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            records = {row["name"]: row for row in json.loads(failed_summary.read_text(encoding="utf-8"))["stages"]}
            self.assertEqual(records["fixture"]["status"], "FAIL")
            self.assertTrue(all(row["status"] == "BLOCKED" for name, row in records.items()
                                if name.startswith("fixture__tests_")))

            self.assertEqual((root/"partition_count.txt").read_text().splitlines(),["partition"])

    def test_nested_group_serializes_inherited_reservation(self) -> None:
        with tempfile.TemporaryDirectory(prefix="parallel_gate_fixture_") as directory:
            child = Path(directory) / "child.ps1"
            summary = Path(directory) / "summary.json"
            child.write_text(
                "param($InternalStage, $InternalLogPath)\n"
                "Start-Sleep -Milliseconds 100\n"
                'Set-Content -LiteralPath $InternalLogPath -Value @($InternalStage, "RECEIVED_LOG_PATH=$InternalLogPath")\n',
                encoding="utf-8",
            )
            completed = self.run_script(self.prelude() + f"""
$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN = 'isolated-mock-parent'
$items = @(
    [pscustomobject]@{{Name='first';Run=$true;Reason='fixture'}},
    [pscustomobject]@{{Name='second';Run=$true;Reason='fixture'}}
)
$summary = New-GateRunSummary -Items $items -GateName fixture `
    -PythonExe {quote(sys.executable)} -RepoRoot {quote(ROOT)} -SummaryPath {quote(summary)}
Invoke-IndependentGateStageGroup -Items $items -MaxConcurrency 2 -Summary $summary `
    -GateScriptPath {quote(child)} -PythonExe {quote(sys.executable)} `
    -ChildBaseArguments @() -TempNamePrefix 'parallel_gate_test_' `
    -FailureMessage 'test group failed' -InvokeInlineStage {{ throw 'unexpected inline' }} `
    -InvokeSkipStage {{ throw 'unexpected skip' }}
Complete-GateRunSummary -Summary $summary
""")
            self.assertIn("REASON=inherited_resource_reservation", completed.stdout)
            self.assertIn("GATE_DIAGNOSTICS=CLEANED PATH=", completed.stdout)
            self.assertNotIn("GATE_DIAGNOSTICS=RETAINED PATH=", completed.stdout)
            document = json.loads(summary.read_text(encoding="utf-8"))
            self.assertEqual(document["status"], "PASS")
            self.assertTrue(all(record["status"] == "PASS" for record in document["stages"]))
            self.assertTrue(all(not record["log_retained"] for record in document["stages"]))
            reported_logs = re.findall(
                r"^GATE_PROCESS=START NAME=(\w+) PID=\d+ LOG_PATH=(.+)$",
                completed.stdout, re.MULTILINE,
            )
            self.assertEqual([name for name, _ in reported_logs], ["first", "second"])
            for _, log_path in reported_logs:
                self.assertIn(f"RECEIVED_LOG_PATH={log_path}", completed.stdout)
                self.assertFalse(Path(log_path.strip()).parent.exists(), "successful group left temporary logs")
            self.assertLess(
                completed.stdout.index("COMPLETE NAME=first"),
                completed.stdout.index("START NAME=second"),
            )


if __name__ == "__main__":
    unittest.main()
