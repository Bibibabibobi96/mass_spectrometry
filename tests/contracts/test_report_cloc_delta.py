from __future__ import annotations

import re
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from unittest.mock import patch
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_SCRIPT = REPO_ROOT / "tools" / "repository" / "report_cloc_delta.ps1"


def _run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )


class ClocDeltaReportTests(unittest.TestCase):
    def test_fixture_filename_in_test_boundary_preserves_production_priority(self) -> None:
        # Execute the real classifier functions without running CLOC/snapshots.
        profile = REPO_ROOT / 'src/msplatform/components/rf_multipole/config/execution_profiles.json'
        fixture = 'tests/assembly/frontend/frontend_fixtures.py'
        self.assertTrue((REPO_ROOT / fixture).is_file())
        command = f"""
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile('{REPORT_SCRIPT.as_posix()}',[ref]$tokens,[ref]$errors)
if($errors.Count){{throw ($errors|Out-String)}}
foreach($name in @('Get-ExecutionProfileEntrypoints','Get-PathClassification')){{
  $node=$ast.Find({{param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name-eq$name}},$true)
  . ([scriptblock]::Create($node.Extent.Text))
}}
$selected=@([pscustomobject]@{{relative='src/msplatform/components/rf_multipole/config/execution_profiles.json';full='{profile.as_posix()}'}})
$active=Get-ExecutionProfileEntrypoints -Root '{REPO_ROOT.as_posix()}' -SelectedFiles $selected
$paths=@('{fixture}','project/test/other_fixtures.py','project/src/other_fixtures.py',
  'project/tests/helper.py','project/tests/support/helper.py',
  'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1','projects/orthogonal_accelerator/verify_project.ps1',
  'src/msplatform/workflows/resources/run_simion_finite_3d_transport.ps1')
$results=@($paths|ForEach-Object{{Get-PathClassification -RelativePath $_ -ActiveEntrypoints $active}})
# A registered entrypoint overrides even an otherwise explicit fixture name.
$null=$active.Add('{fixture}')
$results+=Get-PathClassification -RelativePath '{fixture}' -ActiveEntrypoints $active
ConvertTo-Json -InputObject $results -Compress
"""
        completed = _run(['pwsh', '-NoProfile', '-Command', command], REPO_ROOT)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        results = json.loads(completed.stdout)
        self.assertEqual([(item['category'], item['reason']) for item in results], [
            ('tests', 'test_filename'), ('tests', 'test_filename'),
            ('production', 'non_test_source'), ('unclassified', 'tests_path_without_stable_rule'),
            ('production', 'tests_support_mechanism'),
            ('production', 'active_powershell_entrypoint'), ('production', 'active_powershell_entrypoint'),
            ('production', 'active_powershell_entrypoint'), ('production', 'execution_profile_entrypoint'),
        ])

    def test_default_resolution_prefers_the_workspace_pinned_cloc(self) -> None:
        source = REPORT_SCRIPT.read_text(encoding="utf-8-sig")
        pinned = source.index(".tools\\cloc\\2.10\\cloc.exe")
        path_lookup = source.index("Get-Command $clocRequest")
        self.assertLess(pinned, path_lookup)

    def test_quiet_counting_rejects_stderr_even_with_valid_json_and_exit_zero(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source.py'
            source.write_text("print('fixture')\n", encoding='utf-8')
            for diagnostic in ('', '-B on closed filehandle _GEN_0 at script/cloc line 6722\n'
                               'readline() on closed filehandle _GEN_2 at script/cloc line 7536'):
                with self.subTest(diagnostic=diagnostic):
                    command = f"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile('{REPORT_SCRIPT.as_posix()}',[ref]$tokens,[ref]$errors)
if($errors.Count){{throw ($errors|Out-String)}}
foreach($name in @('Invoke-ClocSnapshot','Add-ClocMetric','Get-InputIdentity')){{
  $node=$ast.Find({{param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name-eq$name}},$true)
  . ([scriptblock]::Create($node.Extent.Text))
}}
$record=[pscustomobject]@{{relative='source.py';full='{source.as_posix()}';category='production';function='tooling_other';reason='non_test_source';is_script=$true}}
$languageDefinitionPath='unused_by_test_double'
function Invoke-ClocText {{
  param([string[]]$Arguments)
  if($Arguments -notcontains '--quiet'){{throw 'Expected quiet counting'}}
  $document=@{{header=@{{cloc_version='2.10-test-double'}};SUM=@{{code=0}}}}
  $document[$record.full]=@{{language='Python';blank=0;comment=0;code=0}}
  return [pscustomobject]@{{exit_code=0;stdout=($document|ConvertTo-Json -Depth 5);stderr='{diagnostic}'}}
}}
$null=Invoke-ClocSnapshot -Records @($record) -ListPath '{(root / 'list.txt').as_posix()}'
Write-Output 'CLOC_SNAPSHOT=PASS'
"""
                    completed = _run(['pwsh', '-NoProfile', '-Command', command], root)
                    if diagnostic:
                        self.assertNotEqual(completed.returncode, 0)
                        self.assertNotIn('CLOC_SNAPSHOT=PASS', completed.stdout)
                        self.assertIn('quiet counting', completed.stderr)
                        self.assertIn('closed filehandle _GEN_0', completed.stderr)
                        self.assertIn('closed filehandle _GEN_2', completed.stderr)
                    else:
                        self.assertEqual(completed.returncode, 0, completed.stderr)
                        self.assertIn('CLOC_SNAPSHOT=PASS', completed.stdout)
                        self.assertEqual(completed.stderr, '')

    def test_explicit_official_perl_counter_keeps_quiet_counting_successful(self) -> None:
        cloc = REPO_ROOT.parent / '.tools/cloc/2.10/cloc-2.10.pl'
        if not cloc.is_file():
            self.skipTest('official CLOC 2.10 Perl source is unavailable')
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._initialize_repo(root)
            completed = _run([
                'pwsh', '-NoProfile', '-File', str(REPORT_SCRIPT),
                '-Base', 'HEAD', '-Current', 'HEAD', '-ClocExe', str(cloc),
                '-RepoRoot', str(root),
            ], root)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, '')
        self.assertIn('CLOC_DELTA=PASS', completed.stdout)
        self.assertIn('CLOC_VERSION=2.10', completed.stdout)
        self.assertEqual(self._category_code_sums(completed.stdout)['total'], 5)

    def _initialize_repo(self, root: Path) -> None:
        (root / "src").mkdir()
        (root / "config").mkdir()
        (root / "docs" / "history" / "baseline_snapshot").mkdir(parents=True)
        (root / "scratch" / "baseline_task").mkdir(parents=True)
        (root / "projects" / "active_project").mkdir(parents=True)
        (root / "projects" / "active_project" / "archive").mkdir()
        (root / "src" / "main.py").write_text("print('base')\n", encoding="utf-8")
        (root / "src" / "test_legacy.py").write_text(
            "def test_base(): pass\n", encoding="utf-8"
        )
        (root / "config" / "settings.json").write_text("{}\n", encoding="utf-8")
        (root / "docs" / "history" / "baseline_snapshot" / "legacy.py").write_text(
            "raise RuntimeError('history is not active code')\n", encoding="utf-8"
        )
        (root / "scratch" / "baseline_task" / "temporary.m").write_text(
            "error('scratch is not active code');\n", encoding="utf-8"
        )
        (root / "projects" / "active_project" / "model.m").write_text(
            "value = 1;\n", encoding="utf-8"
        )
        (
            root
            / "projects"
            / "active_project"
            / "archive"
            / "active_authority.json"
        ).write_text('{"active": true}\n', encoding="utf-8")
        for command in (
            ["git", "init", "-q"],
            ["git", "config", "user.name", "CLOC Test"],
            ["git", "config", "user.email", "cloc-test@example.invalid"],
            ["git", "add", "."],
            ["git", "commit", "-qm", "baseline"],
        ):
            completed = _run(command, root)
            self.assertEqual(completed.returncode, 0, completed.stderr)

    def _write_fake_cloc(self, root: Path) -> Path:
        fake = root / ".venv" / "fake_cloc.ps1"
        fake.parent.mkdir()
        fake.write_text(
            textwrap.dedent(
                r"""
                param([Parameter(ValueFromRemainingArguments=$true)][string[]]$Arguments)
                $ErrorActionPreference='Stop'
                if($Arguments -contains '--version'){
                  Write-Output '2.02-test-double'
                  exit 0
                }
                if($Arguments -notcontains '--by-file'){throw 'Expected --by-file.'}
                if($Arguments -notcontains '--skip-uniqueness'){
                  throw 'Expected --skip-uniqueness.'
                }
                if($Arguments -notcontains '--force-lang=MATLAB,m'){
                  throw 'Expected MATLAB language override.'
                }
                if($Arguments -notcontains '--force-lang=Lua,fly2'){
                  throw 'Expected Fly2 language override.'
                }
                $languageDefinition=@(
                  $Arguments|Where-Object{$_ -like '--read-lang-def=*'}
                )
                if($languageDefinition.Count-ne 1){
                  throw 'Expected one --read-lang-def argument.'
                }
                $definitionPath=$languageDefinition[0].Substring(
                  '--read-lang-def='.Length
                )
                if(-not(Test-Path -LiteralPath $definitionPath -PathType Leaf)){
                  throw 'CLOC language definition does not exist.'
                }
                $listArgument=@($Arguments|Where-Object{$_ -like '--list-file=*'})
                if($listArgument.Count-ne 1){throw 'Expected one --list-file argument.'}
                $listPath=$listArgument[0].Substring('--list-file='.Length)
                if(
                  -not [string]::IsNullOrWhiteSpace($env:CLOC_TEST_DELETE_ONCE) -and
                  (Test-Path -LiteralPath $env:CLOC_TEST_DELETE_ONCE -PathType Leaf)
                ){
                  Remove-Item -LiteralPath $env:CLOC_TEST_DELETE_ONCE -Force
                }
                Add-Content -LiteralPath (Join-Path $PSScriptRoot 'calls.log') `
                  -Value $listPath -Encoding UTF8
                $document=[ordered]@{header=[ordered]@{cloc_version='2.02-test-double'}}
                foreach($path in @(Get-Content -LiteralPath $listPath -Encoding UTF8)){
                  $testRoot=Split-Path -Parent $PSScriptRoot
                  $relative=[IO.Path]::GetRelativePath($testRoot,$path).Replace('\','/').ToLowerInvariant()
                  $normalized='/'+($relative -replace '^\.tmp/cloc_[a-f0-9]{8}/(?:base|current)/','')
                  if(
                    $normalized-match '/(artifacts|generated|vendor|third_party|runs)/' -or
                    $normalized-match '/docs/history/' -or
                    $normalized-match '/scratch/'
                  ){
                    throw "Excluded path reached cloc: $path"
                  }
                  $language=switch([IO.Path]::GetExtension($path).ToLowerInvariant()){
                    '.py' {'Python';break}
                    '.lua' {'Lua';break}
                    '.fly2' {'Lua';break}
                    '.m' {'MATLAB';break}
                    '.gem' {'SIMION GEM';break}
                    '.json' {'JSON';break}
                    '.ps1' {'PowerShell';break}
                    default {'Other';break}
                  }
                  $metrics=[ordered]@{
                    blank=0
                    comment=0
                    code=0
                    language=$language
                  }
                  foreach($line in @(Get-Content -LiteralPath $path -Encoding UTF8)){
                    if([string]::IsNullOrWhiteSpace($line)){
                      $metrics.blank+=1
                    }elseif($line.TrimStart().StartsWith('#')){
                      $metrics.comment+=1
                    }else{
                      $metrics.code+=1
                    }
                  }
                  $document[$path]=$metrics
                }
                $document.SUM=[ordered]@{blank=0;comment=0;code=0}
                $document|ConvertTo-Json -Depth 6
                """
            ).strip()
            + "\n",
            encoding="utf-8",
        )
        return fake

    @staticmethod
    def _category_code_sums(output: str) -> dict[str, int]:
        sums: dict[str, int] = {}
        current_category: str | None = None
        for line in output.splitlines():
            if line.startswith("CATEGORY="):
                current_category = line.removeprefix("CATEGORY=")
            elif current_category and line.startswith("LANGUAGE=SUM "):
                match = re.search(r" RESULT_CODE=(\d+)", line)
                if match:
                    sums[current_category] = int(match.group(1))
        return sums

    def test_report_classifies_tests_and_excludes_untracked_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._initialize_repo(root)
            fake_cloc = self._write_fake_cloc(root)

            (root / "src" / "main.py").write_text(
                "print('base')\nprint('current')\n", encoding="utf-8"
            )
            (root / "src" / "new.lua").write_text("return 1\n", encoding="utf-8")
            (root / "src" / "forced_matlab.m").write_text(
                "value = 2;\n", encoding="utf-8"
            )
            (root / "src" / "geometry.gem").write_text(
                "; geometry\npa_define(10, 10, 10)\n", encoding="utf-8"
            )
            (root / "src" / "particles.fly2").write_text(
                "particles { }\n", encoding="utf-8"
            )
            worktree_history = (
                root
                / "projects"
                / "active_project"
                / "docs"
                / "history"
                / "worktree_snapshot"
            )
            worktree_history.mkdir(parents=True)
            (worktree_history / "superseded.py").write_text(
                "raise RuntimeError('history is not active code')\n",
                encoding="utf-8",
            )
            worktree_scratch = root / "scratch" / "worktree_task"
            worktree_scratch.mkdir(parents=True)
            (worktree_scratch / "temporary.m").write_text(
                "error('scratch is not active code');\n", encoding="utf-8"
            )
            worktree_tmp = root / ".tmp" / "worktree_task"
            worktree_tmp.mkdir(parents=True)
            (worktree_tmp / "temporary.json").write_text(
                '{"temporary": true}\n', encoding="utf-8"
            )
            test_dir = root / "project" / "tests"
            test_dir.mkdir(parents=True)
            (test_dir / "test_api.py").write_text(
                "def test_api(): pass\n", encoding="utf-8"
            )
            (test_dir / "run_case.ps1").write_text(
                "Write-Output 'run'\n", encoding="utf-8"
            )
            (test_dir / "helper.py").write_text(
                "VALUE = 1\n", encoding="utf-8"
            )
            pure_support = test_dir / "test_support"
            pure_support.mkdir()
            (pure_support / "helper.py").write_text(
                "FIXTURE_VALUE = 1\n", encoding="utf-8"
            )
            ignored_profile = (
                root
                / "projects"
                / "active_project"
                / "config"
                / "execution_profiles.json"
            )
            ignored_profile.parent.mkdir()
            (root / ".gitignore").write_text(
                "projects/active_project/config/execution_profiles.json\n",
                encoding="utf-8",
            )
            ignored_profile.write_text(
                '{"profiles":[{"steps":[{"entrypoint":"tests/helper.py"}]}]}\n',
                encoding="utf-8",
            )
            local_project = root / "projects" / "local_project"
            (local_project / "config").mkdir(parents=True)
            (local_project / "config" / "execution_profiles.json").write_text(
                '{"role":"ion_processor_execution_profiles","profiles":['
                '{"profile_id":"native_functional",'
                '"entrypoint":"simion/run_functional.ps1"}]}\n',
                encoding="utf-8",
            )
            (local_project / "simion").mkdir()
            (local_project / "simion" / "run_functional.ps1").write_text(
                "Write-Output 'functional'\n", encoding="utf-8"
            )
            ignored_test_dir = root / "projects" / "active_project" / "tests"
            ignored_test_dir.mkdir()
            (ignored_test_dir / "helper.py").write_text(
                "VALUE = 2\n", encoding="utf-8"
            )
            for relative in (
                "artifacts/run/output.py",
                "generated/output.py",
                "vendor/package.py",
                "third_party/package.py",
                "runs/run_id/output.py",
            ):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("raise RuntimeError\n", encoding="utf-8")

            completed = _run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-File",
                    str(REPORT_SCRIPT),
                    "-Base",
                    "HEAD",
                    "-Current",
                    "WORKTREE",
                    "-ClocExe",
                    str(fake_cloc),
                    "-RepoRoot",
                    str(root),
                ],
                root,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            output = completed.stdout
            for required in (
                "CLOC_DELTA=PASS",
                "BASELINE=",
                "RESULT=WORKTREE(head=",
                "CLOC_VERSION=2.02-test-double",
                "CREATED_UTC=",
                "CLASSIFIER_SHA256=",
                "LANGUAGE_DEFINITION_SHA256=",
                "WORKTREE_DIRTY=true",
                "WORKTREE_TRACKED_DIRTY_COUNT=1",
                "INPUT_IDENTITY SNAPSHOT=baseline",
                "INPUT_IDENTITY SNAPSHOT=result",
                "FILTER=extensions=",
                "language_overrides=.m:MATLAB|.fly2:Lua|.gem:SIMION_GEM",
                "excluded_lifecycle_paths=any/docs/history/**|root/scratch/**|"
                "artifacts/projects/<project>/(archive|scratch)/**",
                "CATEGORY=total",
                "CATEGORY=production",
                "CATEGORY=tests",
                "CATEGORY=unclassified",
                "REASON=active_powershell_entrypoint FILES=2",
                "CLASSIFICATION_WARNING SNAPSHOT=result "
                "PATH=project/tests/helper.py",
                "CLASSIFICATION_WARNING SNAPSHOT=result "
                "PATH=projects/active_project/tests/helper.py",
            ):
                self.assertIn(required, output)
            self.assertRegex(
                output,
                r"(?s)CATEGORY=production.*LANGUAGE=Lua "
                r"BASE_FILES=0 RESULT_FILES=2 DELTA_FILES=2",
            )
            self.assertRegex(
                output,
                r"(?s)CATEGORY=production.*LANGUAGE=MATLAB "
                r"BASE_FILES=1 RESULT_FILES=2 DELTA_FILES=1",
            )
            self.assertRegex(
                output,
                r"(?s)CATEGORY=production.*LANGUAGE=SIMION GEM "
                r"BASE_FILES=0 RESULT_FILES=1 DELTA_FILES=1",
            )
            self.assertRegex(
                output,
                r"(?s)CATEGORY=tests.*LANGUAGE=Python "
                r"BASE_FILES=1 RESULT_FILES=3 DELTA_FILES=2",
            )
            self.assertRegex(
                output,
                r"(?s)CATEGORY=production.*LANGUAGE=PowerShell "
                r"BASE_FILES=0 RESULT_FILES=2 DELTA_FILES=2",
            )
            self.assertRegex(
                output,
                r"(?s)CATEGORY=production.*LANGUAGE=JSON "
                r"BASE_FILES=2 RESULT_FILES=3 DELTA_FILES=1",
            )
            self.assertNotIn("Excluded path reached cloc", output)
            identities = re.findall(
                r"INPUT_IDENTITY SNAPSHOT=(?:baseline|result) FILES=\d+ "
                r"SHA256=([0-9a-f]{64})",
                output,
            )
            self.assertEqual(len(identities), 2, identities)
            self.assertNotEqual(identities[0], identities[1])
            calls = (fake_cloc.parent / "calls.log").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(len(calls), 2, calls)
            sums = self._category_code_sums(output)
            self.assertEqual(
                sums["total"],
                sums["production"] + sums["tests"] + sums["unclassified"],
            )

    def test_scratch_is_owned_and_restores_temp_after_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary).resolve()
            root = parent / "checkout"
            root.mkdir()
            self._initialize_repo(root)
            scratch = root / ".tmp"
            scratch.mkdir()
            (scratch / "keep").write_text("unrelated scratch", encoding="utf-8")
            outside = parent / "outside"
            outside.mkdir()
            fake_cloc = self._write_fake_cloc(root)
            probe = r"""
                Add-Content -LiteralPath (Join-Path $PSScriptRoot 'scratch.log') -Value $env:TEMP
                if((Split-Path -Parent $env:TEMP) -cne $env:CLOC_TEST_SCRATCH -or
                   (Split-Path -Leaf $env:TEMP) -cnotmatch '^cloc_[a-f0-9]{8}$' -or
                   $env:TMP -cne $env:TEMP -or $env:TMPDIR -cne $env:TEMP){
                    throw 'CLOC inherited an unowned temporary directory'
                }
                if($Arguments -contains '--version'){
                    Set-Content -LiteralPath (Join-Path $env:TEMP 'version.probe') -Value 'owned'
                }else{
                    if(Get-ChildItem -LiteralPath $env:TEMP -Filter '*.tar' -File){
                        throw 'Snapshot archive still exists after extraction'
                    }
                    if($env:CLOC_TEST_FAIL){
                        throw 'Deliberate CLOC failure after snapshot extraction'
                    }
                }
            """
            source = fake_cloc.read_text(encoding="utf-8")
            anchor = "$ErrorActionPreference='Stop'"
            fake_cloc.write_text(source.replace(anchor, anchor + "\n" + textwrap.dedent(probe), 1),
                                 encoding="utf-8")
            env = {"TEMP": str(outside), "TMP": str(parent), "TMPDIR": str(outside),
                   "CLOC_TEST_SCRATCH": str(scratch), "CLOC_TEST_REPORT": str(REPORT_SCRIPT),
                   "CLOC_TEST_EXE": str(fake_cloc), "CLOC_TEST_ROOT": str(root), "CLOC_TEST_FAIL": ""}
            if os.name != "nt":
                # Preserve the reporter's Windows tar path while exercising actual archive extraction.
                system = parent / "system"
                tar = system / "System32/tar.exe"
                tar.parent.mkdir(parents=True)
                tar.write_text(
                    '#!/bin/sh\n'
                    'test "$TEMP" = "$TMP" && test "$TEMP" = "$TMPDIR" && '
                    'test "${TEMP%/*}" = "$CLOC_TEST_SCRATCH" && '
                    'test -f "$TEMP/version.probe" || exit 98\n'
                    'exec tar "$@"\n', encoding="utf-8",
                )
                tar.chmod(0o755)
                env["SystemRoot"] = str(system)
            command = ["pwsh", "-NoProfile", "-Command", r"""
if($env:CLOC_TEST_FAIL){Remove-Item Env:TMPDIR}
$before=@($env:TEMP,$env:TMP,$env:TMPDIR)
$beforeHasTmpDir=Test-Path Env:TMPDIR
$failure=$null
try{
    & $env:CLOC_TEST_REPORT -Base HEAD -Current HEAD -ClocExe $env:CLOC_TEST_EXE -RepoRoot $env:CLOC_TEST_ROOT
}catch{$failure=$_}
if($beforeHasTmpDir -ne (Test-Path Env:TMPDIR) -or
   ($before -join '|') -cne (@($env:TEMP,$env:TMP,$env:TMPDIR) -join '|')){
    throw 'Caller temporary environment changed'
}
Write-Output 'CLOC_TEST_ENV_RESTORED'
if($null-ne$failure){[Console]::Error.WriteLine($failure.Exception.Message); exit 1}
"""]
            for fail in (False, True):
                with self.subTest(fail=fail), patch.dict(os.environ, dict(env, CLOC_TEST_FAIL="yes" if fail else "")):
                    completed = _run(command, root)
                    self.assertEqual(completed.returncode != 0, fail, completed.stderr)
                    self.assertIn("CLOC_TEST_ENV_RESTORED", completed.stdout)
                    if fail:
                        self.assertIn("Deliberate CLOC failure", completed.stderr)
                    else:
                        self.assertIn("CLOC_DELTA=PASS", completed.stdout)
                    self.assertEqual([p.name for p in scratch.iterdir()], ["keep"])
                    self.assertEqual(list(outside.iterdir()), [])
            log = fake_cloc.with_name("scratch.log")
            before = log.read_bytes()
            scratch.rename(root / ".tmp-saved")
            if os.name == "nt":
                with patch.dict(os.environ, {"CLOC_TEST_LINK": str(scratch), "CLOC_TEST_OUTSIDE": str(outside)}):
                    junction = _run(["pwsh", "-NoProfile", "-Command",
                                     "New-Item -ItemType Junction -Path $env:CLOC_TEST_LINK -Target $env:CLOC_TEST_OUTSIDE"], root)
                self.assertEqual(junction.returncode, 0, junction.stderr)
            else:
                scratch.symlink_to(outside, target_is_directory=True)
            with patch.dict(os.environ, env):
                refused = _run(command, root)
            self.assertNotEqual(refused.returncode, 0, refused.stdout)
            self.assertIn("CLOC scratch must be a real directory under the checkout", refused.stderr)
            self.assertIn("CLOC_TEST_ENV_RESTORED", refused.stdout)
            self.assertEqual(log.read_bytes(), before)  # The counter's version probe never ran.
            self.assertEqual(list(outside.iterdir()), [])

    def test_missing_cloc_fails_without_fallback(self) -> None:
        completed = _run(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(REPORT_SCRIPT),
                "-Base",
                "HEAD",
                "-ClocExe",
                "definitely_missing_cloc_for_test",
            ],
            REPO_ROOT,
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("CLOC_UNAVAILABLE", completed.stderr)
        self.assertIn("no fallback counter", completed.stderr)
        self.assertIn("is permitted", completed.stderr)

    def test_worktree_snapshot_retries_when_selected_file_disappears(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._initialize_repo(root)
            fake_cloc = self._write_fake_cloc(root)
            transient = root / "config" / "transient_campaign.json"
            transient.write_text('{"temporary": true}\n', encoding="utf-8")
            with patch.dict(os.environ, {"CLOC_TEST_DELETE_ONCE": str(transient)}):
                completed = _run(
                    [
                        "pwsh", "-NoProfile", "-File", str(REPORT_SCRIPT),
                        "-Base", "HEAD", "-Current", "WORKTREE",
                        "-ClocExe", str(fake_cloc), "-RepoRoot", str(root),
                    ],
                    root,
                )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("CLOC_DELTA=PASS", completed.stdout)
            self.assertFalse(transient.exists())
            calls = (fake_cloc.parent / "calls.log").read_text(
                encoding="utf-8"
            ).splitlines()
            self.assertEqual(len(calls), 3, calls)

    def test_identical_commit_has_no_json_delta(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self._initialize_repo(root)
            fake_cloc = self._write_fake_cloc(root)
            completed = _run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-File",
                    str(REPORT_SCRIPT),
                    "-Base",
                    "HEAD",
                    "-Current",
                    "HEAD",
                    "-ClocExe",
                    str(fake_cloc),
                    "-RepoRoot",
                    str(root),
                ],
                root,
            )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertRegex(
            completed.stdout,
            r"LANGUAGE=JSON .* DELTA_CODE=0",
        )
        identities = re.findall(
            r"INPUT_IDENTITY SNAPSHOT=(?:baseline|result) FILES=5 SHA256=([0-9a-f]{64})",
            completed.stdout,
        )
        self.assertEqual(len(identities), 2)
        self.assertEqual(identities[0], identities[1])
        deltas = re.findall(r"DELTA_(?:FILES|BLANK|COMMENT|CODE)=(-?\d+)", completed.stdout)
        self.assertTrue(deltas)
        self.assertEqual(set(deltas), {"0"})


if __name__ == "__main__":
    unittest.main()
