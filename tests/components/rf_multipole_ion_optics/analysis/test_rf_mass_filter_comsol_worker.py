"""Actual COMSOL mass-filter application/launcher seam; inert PowerShell only."""
from __future__ import annotations

import json
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import rf_transport as app
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.inputs.rf_transport import RFMassFilterRequest
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

REPO = Path(__file__).resolve().parents[4]
PACKAGE = REPO / 'src/msplatform'
WORKER = PACKAGE / 'applications/resources/rf_mass_filter_comsol_stage.ps1'
LAUNCHER = PACKAGE / 'adapters/comsol/launcher/rf_mass_filter_scan.ps1'


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(shutil.which('pwsh'), 'PowerShell7 required')
class MassFilterComsolWorkerTests(unittest.TestCase):
    def test_actual_launcher_preserves_abi_attempt_and_environment_on_success_and_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / 'adapters/comsol/launcher'
            launcher.mkdir(parents=True)
            (launcher/'resolve_comsol_64.ps1').write_text("""function Get-ComsolLauncherParameters {
 param($HostContext,$WorkingDirectory)
 if($env:RF_INERT_RESOLVER_FAIL-eq'1'){throw 'inert resolver failure'}
 if($env:RF_INERT_RESOLVER_FAIL-eq'2'){Write-Error 'inert nonterminating resolver failure'}
 return @{HostContextJson=($HostContext|ConvertTo-Json -Compress);WorkingDirectory=$WorkingDirectory}
}
""", encoding='utf-8')
            (launcher/'run_comsol_r2025b.ps1').write_text("""param($HostContextJson,$WorkingDirectory,$TaskScript,$ReportPath,$RunId,$RunDir,$CompletionPath,$StartupAttempts,$StartupReportTimeoutSeconds)
@{host=($HostContextJson|ConvertFrom-Json);working_directory=$WorkingDirectory;task=$TaskScript;report=$ReportPath;run_id=$RunId;run_dir=$RunDir;completion=$CompletionPath;attempts=$StartupAttempts;timeout=$StartupReportTimeoutSeconds;scan=$env:RFQUAD_SCAN_CONFIG;bootstrap=$env:COMSOL_BOOTSTRAP_REPORT}|ConvertTo-Json -Depth 10 -Compress|Set-Content -LiteralPath $env:RF_INERT_ARGS
$global:LASTEXITCODE=[int]$env:RF_INERT_EXIT
""", encoding='utf-8')
            for code, resolver in ((0, 0), (17, 0), (0, 1), (0, 2)):
                with self.subTest(exit=code, resolver=resolver):
                    arguments = root/'args.json'
                    arguments.unlink(missing_ok=True)
                    command = """$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. SUPPORT
. LEAF
$env:RFQUAD_SCAN_CONFIG='original-scan';$env:COMSOL_BOOTSTRAP_REPORT='original-report'
$env:RF_INERT_ARGS=ARGS;$env:RF_INERT_EXIT='EXIT';$env:RF_INERT_RESOLVER_FAIL='RESOLVER'
$attempted=$false;$failure=$null
try{Invoke-RfMassFilterComsolScan -PackageRoot ROOT -HostContext @{workspace=ROOT} -ScanConfig 'frozen-scan.json' -TaskScript 'frozen-run_scan.m' -ReportPath 'scan-report.txt' -RunId 'original-id' -RunDir ROOT -CompletionPath 'original-completion.json' -NativeAttempted ([ref]$attempted)}catch{$failure=$_.Exception.Message}
@{attempted=$attempted;failure=$failure;scan=$env:RFQUAD_SCAN_CONFIG;bootstrap=$env:COMSOL_BOOTSTRAP_REPORT}|ConvertTo-Json -Compress
"""
                    for key, value in {'SUPPORT':literal(PACKAGE/'execution/resources/run_artifact_support.ps1'),
                        'LEAF':literal(LAUNCHER), 'ARGS':literal(arguments), 'ROOT':literal(root),
                        'EXIT':str(code), 'RESOLVER':str(int(resolver))}.items():
                        command = re.sub(r"\b"+key+r"\b", lambda _: value, command)
                    result = subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command',command],
                        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=20)
                    self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
                    receipt = json.loads(result.stdout)
                    self.assertEqual((receipt['scan'],receipt['bootstrap']),('original-scan','original-report'))
                    self.assertEqual(receipt['attempted'], not resolver)
                    self.assertEqual(receipt['failure'], ('inert resolver failure' if resolver == 1 else 'inert nonterminating resolver failure') if resolver else
                        'COMSOL RF+DC mass-filter scan failed.' if code else None)
                    if not resolver:
                        value = json.loads(arguments.read_text(encoding='utf-8-sig'))
                        self.assertEqual(value, dict(host=dict(workspace=str(root)),working_directory=str(root),
                            task='frozen-run_scan.m',report='scan-report.txt',run_id='original-id',run_dir=str(root),
                            completion='original-completion.json',attempts=1,timeout=1200,
                            scan='frozen-scan.json',bootstrap='scan-report.txt'))
                    else:
                        self.assertFalse(arguments.exists())

    def test_current_application_binds_launcher_and_explicit_python_before_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source.ion';source.write_text('inert source')
            numerics = PACKAGE/'components/rf_multipole/variants/quadrupole/config/comsol_solver_numerics.json'
            context = ExecutionContext(workspace=root/'workspace', python_executable=Path(sys.executable),
                powershell_executable=Path(shutil.which('pwsh')), tools={},host_state_path=root/'host.sqlite3',
                policy_path=resource_path('host_resource_policy.json'))
            store = ArtifactStore(root/'store')
            policy = dict(limits=dict(transient_run_directory_bytes=4096),artifact_retention={})
            request = RFMassFilterRequest('comsol',source,numerics,solver_numerics_profile_id='baseline')
            with patch.object(app,'_stage_policy',return_value=(policy,file_record(numerics))), \
                    patch.object(app,'run_managed_stage',return_value={'status':'inert-admitted'}) as owner:
                app.execute_mass_filter(request,context=context,artifact_store=store,
                    run_id='20261203_120001__test__python__mass-filter-worker')
            call = owner.call_args.kwargs
            action = call['action'].keywords
            self.assertEqual(action['script'],WORKER)
            argv = action['arguments']
            self.assertEqual(argv[argv.index('-PythonExe')+1],str(context.python_executable))
            self.assertIn(LAUNCHER,action['input_paths'])
            self.assertIn(file_record(LAUNCHER,'required_evidence'),call['commitment_inputs'])
            fake = root/'incomplete-package';fake.mkdir()
            target=fake/'applications/resources/rf_mass_filter_comsol_stage.ps1';target.parent.mkdir(parents=True)
            target.write_bytes(WORKER.read_bytes())
            helper=fake/'applications/resources/rf_comsol_numerics.ps1'
            helper.write_bytes((PACKAGE/'applications/resources/rf_comsol_numerics.ps1').read_bytes())
            with patch('importlib.resources.files',return_value=fake), \
                    patch.object(app,'_stage_policy',return_value=(policy,file_record(numerics))), \
                    patch.object(app,'run_managed_stage') as owner:
                with self.assertRaises(FileNotFoundError):
                    app.execute_mass_filter(request,context=context,artifact_store=store,
                        run_id='20261203_120002__test__python__missing-mass-launcher')
                owner.assert_not_called()

    def test_retired_resource_is_absent_and_attempted_worker_needs_original_completion(self):
        old = PACKAGE/'workflows/resources/run_mass_filter_comsol.ps1'
        self.assertFalse(old.exists())
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-File',str(old)],cwd=root,
                capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=15)
            self.assertNotEqual(result.returncode,0)
            command="""$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(WORKER,[ref]$t,[ref]$e)
$definition=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Get-MassFilterComsolWriterCompletion'},$true)
. ([scriptblock]::Create($definition.Extent.Text))
$nativeAttempted=$true;$RunId='original-id';$launcherCompletion=MISSING
try{$null=Get-MassFilterComsolWriterCompletion;throw 'missing original receipt accepted'}catch{if($_.Exception.Message-cne'COMSOL mass-filter launcher completion is unknown.'){throw}}
$nativeAttempted=$false;$r=Get-MassFilterComsolWriterCompletion
if($r.operations.Count-ne0-or$r.resource_releases.Count-ne0){throw 'unstarted native operation invented'}
""".replace('WORKER',literal(WORKER)).replace('MISSING',literal(root/'absent.json'))
            result=subprocess.run(['pwsh','-NoProfile','-NonInteractive','-Command',command],cwd=root,
                capture_output=True,text=True,encoding='utf-8',timeout=15)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
