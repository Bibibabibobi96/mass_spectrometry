"""Real existing-CLI analysis successor with synthetic scientific inputs only."""
import csv
import json
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import venv

PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
CLI = PROJECT.parents[3] / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def isolated_analysis_python(root: Path) -> tuple[Path, Path]:
    """Provision actual installed dependencies, without executing .pth under -S."""
    import importlib.util

    venv.EnvBuilder(with_pip=False).create(root)
    windows = os.name == "nt"
    interpreter = root / ("Scripts/python.exe" if windows else "bin/python")
    site = root / ("Lib/site-packages" if windows else
                   f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages")
    for package in ("numpy", "pyarrow"):
        spec = importlib.util.find_spec(package)
        source = Path(spec.origin).parent
        shutil.copytree(source, site / package)
        native_libraries = source.parent / (package + ".libs")
        if native_libraries.is_dir():
            shutil.copytree(native_libraries, site / native_libraries.name)
    return interpreter, site


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell7 required")
class InterfacePostprocessChildTests(unittest.TestCase):
    def test_terminal_and_checkpoint_references_use_existing_public_admission(self):
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "run_manifest.json"
            manifest.write_text('{"status":"success"}', encoding="utf-8")
            stopped = root / "stopped.json"
            stopped.write_text('{"fixture":"explicit stopped receipt"}', encoding="utf-8")
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path REPO 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path REPO 'src/msplatform/execution/resources/rf_store_worker.ps1')
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
$definition=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-InterfacePostprocessChild'},$true)
. ([scriptblock]::Create($definition.Extent.Text))
$metadata=Get-Command ENTRY
if($metadata.Parameters['StoppedReceiptPath'].ParameterSets['Analyze'].IsMandatory){throw 'terminal sources incorrectly require checkpoint receipt'}
if($definition.Extent.Text-notmatch 'stopped_receipt_record=New-RfStoreFileRecord'){throw 'explicit checkpoint receipt binding is absent'}
function Enter-RunTerminalConsumptionGuard {
 param($RunDirectory)
 if($RunDirectory-cne ROOT){throw 'actual parent admission was not forwarded'}
 return [pscustomobject]@{}
}
function New-RfStoreWorkerPackage {throw 'EXPECTED_STORE_PACKAGE_BOUNDARY'}
$ParentManifestPath=MANIFEST;$RunId='fixture';$python=PYTHON;$repoRoot=REPO;$storeRequest=@{}
foreach($script:expectStopped in @($false,$true)){
 $StoppedReceiptPath=if($script:expectStopped){STOPPED}else{''}
 $caught=$false;try{Invoke-InterfacePostprocessChild}catch{if($_.Exception.Message-cne'EXPECTED_STORE_PACKAGE_BOUNDARY'){throw};$caught=$true}
 if(-not$caught){throw 'existing public source admission bypassed'}
}
"""
            for key, value in {"REPO": repo, "ENTRY": CLI, "MANIFEST": manifest, "STOPPED": stopped,
                               "PYTHON": sys.executable, "ROOT": root}.items():
                command = re.sub(r"\b" + key + r"\b", lambda _: literal(value), command)
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_frozen_analysis_consumes_parent_offset_and_actual_module_origins(self):
        from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS
        from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, publish_state_wire
        from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states as ion11_sources

        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = r"""
$ErrorActionPreference='Stop'
$python=PYTHON;$repo=REPO;$repoRoot=$repo
. (Join-Path $repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $repo 'src/msplatform/execution/resources/resource_process_support.ps1')
. (Join-Path $repo 'src/msplatform/execution/resources/frozen_python_package.ps1')
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
$list=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$frozenPythonRelativePaths'},$true)
Invoke-Expression $list.Extent.Text
$package=New-FrozenPythonPackage -Python $python -SourceRoot $repo -CodeRoot (Join-Path ROOT 'frozen') -RelativePaths $frozenPythonRelativePaths
$function=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-InterfacePostprocessChild'},$true)
$code=$function.FindAll({param($n)$n-is[Management.Automation.Language.StringConstantExpressionAst]-and$n.Value.StartsWith('import importlib,json,pathlib,runpy,sys')},$true)
if($code.Count-ne1){throw 'actual project analysis Python body missing'}
@{code=$code[0].Value;root=$package.code_root}|ConvertTo-Json -Compress
"""
            for key, value in {"PYTHON": sys.executable, "REPO": repo, "ENTRY": CLI, "ROOT": root}.items():
                command = re.sub(r"\b" + key + r"\b", lambda _: literal(value), command)
            result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                                    cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            execution = json.loads(result.stdout)
            # Observe the actual launcher's dependency boundary before scientific
            # imports, for both the selected venv and its ordinary base interpreter.
            for interpreter in dict.fromkeys((sys.executable, sys._base_executable)):
                with self.subTest(interpreter=interpreter):
                    expected = subprocess.run([interpreter, '-I', '-c',
                        'import sysconfig;print(sysconfig.get_path("purelib"))'],
                        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=20)
                    self.assertEqual(expected.returncode, 0, expected.stdout + expected.stderr)
                    probe = '''
import json,pathlib,sys
expected=pathlib.Path(sys.argv.pop(1)).resolve()
def dependency_boundary(event,args):
    if event=='import' and args[0]=='msplatform':
        assert expected in [pathlib.Path(p).resolve() for p in sys.path]
        assert 'sitecustomize' not in sys.modules
        print('CONFIGURED_DEPENDENCY_PATH=PASS')
        raise SystemExit(0)
sys.addaudithook(dependency_boundary)
'''
                    observed = subprocess.run([interpreter, '-I', '-S', '-B', '-c',
                        probe + execution['code'], expected.stdout.strip(), execution['root']],
                        cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=20)
                    self.assertEqual(observed.returncode, 0, observed.stdout + observed.stderr)
                    self.assertIn('CONFIGURED_DEPENDENCY_PATH=PASS', observed.stdout)
            ions = root / "ions.ion"
            ions.write_text("0.25,100,1,0,0,0,0,0,2,1,3\n", encoding="utf-8")
            rows = []
            for event in ("source", "terminal"):
                row = {key: 0 for key in PARTICLE_STATE_COLUMNS}
                row.update(ion11_sources(ions, axial_offset_mm=7.)[1])
                row.update(particle_id=1, event=event, status="alive" if event == "source" else "transmitted",
                           terminal_reason="none" if event == "source" else "acceptance_surface")
                if event == "terminal":
                    row.update(time_us=1.25, elapsed_time_us=1.)
                row["rf_phase_rad"] = (2 * math.pi * 1.1e6 * row["time_us"] * 1e-6) % (2 * math.pi)
                if event == "terminal":
                    row.update(acceptance_status="accepted", acceptance_reason="none")
                rows.append(row)
            wire = root / "state.csv"
            state = root / "results/particle_state.parquet"
            state.parent.mkdir()
            with wire.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=(*PARTICLE_STATE_COLUMNS, "acceptance_status", "acceptance_reason"))
                writer.writeheader()
                writer.writerows(rows)
            publish_state_wire(wire, state, solver="COMSOL", prepared_count=1)
            from msplatform.io.manifest_records import file_record

            metadata = root / "raw.json"
            metadata.write_text(json.dumps(dict(role="rf_quadrupole_comsol_raw_solver_metadata", source_ids=[1],
                                                native_order=[1], source_birth_s=[.25e-6], source_weights=[1.],
                                                source_initial_position_mm=[[0., 0., 7.]],
                                                source_initial_velocity_m_s=[[0., 0., 1.]],
                                                source_axial_offset_mm=7.)), encoding="utf-8")
            contract = root / "contract.json"
            shutil.copyfile(PROJECT / "variants/quadrupole/config/interface_contract.json", contract)
            environment = os.environ.copy()
            environment.update(PYTHONPATH=execution["root"], PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
            interpreter, _ = isolated_analysis_python(root / "analysis_python")
            result = subprocess.run([str(interpreter), "-I", "-S", "-B", "-c", execution["code"], execution["root"],
                                     str(metadata), str(state), str(root / "metrics.json"), str(ions), str(contract),
                                     "1100000", "0", str(root / "report.json"), str(root / "origins.json"),
                                     TRANSPORT_TABLE_FORMAT, json.dumps(file_record(state)), 'null', ''],
                                    cwd=execution["root"], env=environment, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(json.loads((root / "report.json").read_text())["status"], "PASS")
            origins = json.loads((root / "origins.json").read_text())
            physics_origin = Path(origins['msplatform.contracts.particle_physics'])
            self.assertTrue(physics_origin.is_relative_to(Path(execution['root']) / 'src/msplatform'))
            self.assertEqual(physics_origin.read_bytes(),
                             (repo / 'src/msplatform/contracts/particle_physics.py').read_bytes())
            self.assertTrue(all(Path(path).is_relative_to(execution["root"]) for path in
                                json.loads((root / "origins.json").read_text()).values()))

            from msplatform.io.comsol_deterministic_release_mapping import FORMAT, publish_wire

            expected_summary = (root / "metrics.json").read_bytes()
            legacy = json.loads(metadata.read_bytes())
            mapping_wire, mapping = root/'mapping.native.json', root/'mapping.parquet'
            mapping_wire.write_text(json.dumps({key: legacy[key] for key in
                ('source_ids','native_order','source_birth_s','source_weights','source_initial_position_mm',
                 'source_initial_velocity_m_s')} | dict(native_scope='complete_cohort', source_color=[3],
                    release_group_count=1, release_files=[dict(relative_path='runtime/particle_001.txt',
                                                                   source_rows=1, birth_s=.25e-6)])))
            publish_wire(mapping_wire, mapping)
            mapping_wire.unlink()
            metadata.write_text(json.dumps(dict(role=legacy["role"], source_axial_offset_mm=7.,
                                               release_mapping_format=FORMAT)), encoding="utf-8")
            gui_ids = root / "saved_gui_particle_ids.json"
            command = result.args[:-2] + [json.dumps(file_record(mapping)), str(gui_ids)]
            current = subprocess.run(command, cwd=execution["root"], env=environment, capture_output=True,
                                     text=True, encoding="utf-8", errors="replace", timeout=20)
            self.assertEqual(current.returncode, 0, current.stdout + current.stderr)
            self.assertEqual((root / "metrics.json").read_bytes(), expected_summary)
            self.assertEqual(json.loads(gui_ids.read_text()), [1])
            from tests.components.rf_multipole_ion_optics.analysis.test_interface_gui_parity_report import (
                assert_saved_gui_analysis,
            )

            saved_gui = root / "saved_gui"
            saved_gui.mkdir()
            assert_saved_gui_analysis(self, saved_gui, gui_ids)
            gui_ids.unlink()
            changed = json.loads(command[-2])
            changed["sha256"] = "0" * 64
            rejected = subprocess.run(command[:-2] + [json.dumps(changed), str(gui_ids)],
                                      cwd=execution["root"], env=environment, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=20)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertRegex(rejected.stderr.lower(), r"sha-?256")
            self.assertFalse(gui_ids.exists())
            self.assertEqual(json.loads((root / "report.json").read_text())["status"], "PASS")

    def test_unknown_analysis_writer_does_not_release_the_existing_guard(self):
        # Only the project-to-public-owner boundary is substituted here; the
        # common owner unknown-writer matrix remains its single real authority.
        command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
$definition=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Write-InterfaceCompletion'},$true)
. ([scriptblock]::Create($definition.Extent.Text))
function Exit-HostResourceStage {throw 'UNKNOWN_ANALYSIS_RELEASED'}
function Write-RfStoreWorkerCompletion {throw 'UNKNOWN_ANALYSIS_RETAINED'}
$workerPackage=@{run_directory='unused';result_path='unused'}
$ownerState=@{calls=[Collections.Generic.List[object]]::new();writer_unknown=$true;finalization_started=$false;prepare_seconds=0.;timer=[Diagnostics.Stopwatch]::StartNew();analysis_operations=@();analysis_usage=@()}
try{throw 'primary parse observer error'}catch{$failure=$_}
Write-InterfaceCompletion -Status failed -Summary @{scientific_result='NOT_EVALUATED'} -Failure $failure
if(-not$ownerState.writer_unknown){throw 'unknown writer failed to retain protection'}
""".replace('ENTRY', literal(CLI))
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                                cwd=PROJECT.parents[3], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_actual_cli_reuses_checkpoint_exports_and_resumes_without_compute(self):
        from msplatform.execution.capacity_ledger import initialize_capacity_ledger
        from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS
        from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, publish_state_wire
        from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states as ion11_sources

        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            facade = root / "repo"
            # Private public-policy fixture, copied from the tested source tree.
            # No shared scheduler/ledger or production policy is modified.
            for area in ("src/msplatform/components/rf_multipole",):
                for file in (repo / area).rglob("*"):
                    if (file.is_file() and file.suffix in {".py", ".ps1", ".json"}
                            and not any(part in {"tests", "assets", "__pycache__"} for part in file.relative_to(repo).parts)):
                        target = facade / file.relative_to(repo)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(file, target)
            from tests.contracts.test_support.source_copy import copy_scientific_core

            copy_scientific_core(repo, facade)
            particle_policy = "src/msplatform/contracts/particle_count_policy.json"
            shutil.copyfile(repo / particle_policy, facade / particle_policy)
            self.assertEqual((facade / particle_policy).read_bytes(), (repo / particle_policy).read_bytes())
            from tests.contracts.test_support.host_cpu import install_controlled_cpu_snapshot

            install_controlled_cpu_snapshot(repo, facade)
            target = facade / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1"
            shutil.copyfile(CLI, target)
            # The worker locates the package through its explicit interpreter under -I.
            # Bind that interpreter to this controlled copy, including during recovery.
            interpreter, site = isolated_analysis_python(root / "python")
            (site / 'fixture-provider.pth').write_text(str(facade / 'src') + '\n', encoding='utf-8')
            owner = repo / "src/msplatform/components/rf_multipole/config/project.json"
            for descriptor in json.loads(owner.read_text(encoding="utf-8"))["retired_project_descriptors"]:
                destination = facade / descriptor["path"]
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(repo / descriptor["path"], destination)
            policy = facade / "src/msplatform/execution/resources/artifact_capacity_policy.json"
            document = json.loads(policy.read_text(encoding="utf-8"))
            document.update(target_gib=.125, minimum_free_gib=0)
            policy.write_text(json.dumps(document), encoding="utf-8")
            artifact = root / "artifacts"
            artifact.mkdir()
            (root / "workspace").mkdir()
            initialize_capacity_ledger(artifact, objects=[])
            ions = root / "fixture.ion"
            ions.write_text("0.25,100,1,0,0,0,0,0,2,1,3\n", encoding="utf-8")
            expected = ion11_sources(ions)[1]
            source_map = root / "mapping.json"
            source_map.write_text(json.dumps(dict(native_order=[1], source_ids=[1], source_birth_s=[.25e-6],
                                                   source_weights=[1.], source_initial_position_mm=[[0., 0., 0.]],
                                                   source_initial_velocity_m_s=[[expected["velocity_x_m_s"], expected["velocity_y_m_s"], expected["velocity_axial_m_s"]]],
                                                   native_scope="complete_cohort")), encoding="utf-8")
            rows = []
            for event in ("source", "terminal"):
                row = {key: 0 for key in PARTICLE_STATE_COLUMNS}
                row.update(expected)
                row.update(particle_id=1, event=event, status="alive" if event == "source" else "transmitted",
                           terminal_reason="none" if event == "source" else "acceptance_surface")
                if event == "terminal":
                    row.update(time_us=1.25, elapsed_time_us=1.)
                row["rf_phase_rad"] = (2 * math.pi * 1.1e6 * row["time_us"] * 1e-6) % (2 * math.pi)
                if event == "terminal":
                    row.update(acceptance_status="accepted", acceptance_reason="none")
                rows.append(row)
            wire = root / "fixture.csv"
            state = root / "results/particle_state.parquet"
            state.parent.mkdir()
            with wire.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=(*PARTICLE_STATE_COLUMNS, "acceptance_status", "acceptance_reason"))
                writer.writeheader()
                writer.writerows(rows)
            publish_state_wire(wire, state, solver="COMSOL", prepared_count=1)
            limits = root / "limits.json"
            limits.write_text(json.dumps(dict(wall_clock_seconds=90, transient_run_directory_bytes=16777216,
                                              process_tree_working_set_bytes=2147483648,
                                              minimum_system_available_memory_bytes=1073741824)), encoding="utf-8")
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$repo=REPO;$testRepo=TEST_REPO;$python=PYTHON;$artifact=ARTIFACT
foreach($key in @('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN','MASS_SPECTROMETRY_HOST_RESOURCE_LEASE_TOKEN','MASS_SPECTROMETRY_HOST_RESOURCE_PARENT_TOKEN')){[Environment]::SetEnvironmentVariable($key,$null,'Process')}
$env:SIMULATION_PYTHON_EXE=$python;$env:MASS_SPECTROMETRY_ARTIFACT_ROOT=$artifact
$env:MASS_SPECTROMETRY_EXECUTION_ROOT=Join-Path $artifact 'execution'
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $artifact 'host.sqlite3'
. (Join-Path $repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $repo 'src/msplatform/execution/resources/resource_process_support.ps1')
$store=Join-Path ROOT 'store';$stages=Join-Path ROOT 'stages.json';$deployment=Join-Path ROOT 'environment.json'
Write-RunJson -Path $stages -Value @{schema_version=1;role='execution_stage_policy';stages=@{}}
Write-RunJson -Path $deployment -Value @{schema_version=1;role='execution_environment';tools=@{python=$python;powershell=(Get-Command pwsh).Source};policy=@{host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH};profiles=@{test=@{stage_policy_path=$stages}}}
$env:PYTHONPATH=Join-Path $repo 'src'
$recoveryHost=Join-Path ROOT 'recovery-host.json'
Write-RunJson -Path $recoveryHost -Value @{workspace=(Join-Path ROOT 'workspace');python_executable=$python;powershell_executable=(Get-Command pwsh).Source;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Join-Path $repo 'src/msplatform/execution/resources/host_resource_policy.json')}
function Get-StoreRun([string]$Id){
 $run=Get-ChildItem -LiteralPath $store -Recurse -Directory -Filter $Id|Where-Object{$_.Parent.Name-eq'runs'}
 if(@($run).Count-ne1){throw 'Store run identity is not unique'};return $run[0].FullName
}
function Get-StoreAssetId([string]$Id){
 $lookup="import sys;from msplatform.storage import ArtifactStore;print(ArtifactStore(sys.argv[1]).native_run_status(sys.argv[2])['asset_id'])"
 $assetId=& $python -B -c $lookup $store $Id
 if($LASTEXITCODE-or-not$assetId){throw 'Store run has no registered asset identity'}
 return $assetId
}
function Invoke-StoreAnalysis([string]$Id,[string]$Parent,[string]$Stopped){
 $script:storeOutput=@(& $python -m msplatform.cli rf-reanalyze-interface --workspace (Join-Path ROOT 'workspace') `
  --execution-environment $deployment --environment-profile test --artifact-root $store `
  --parent-manifest $Parent --stopped-receipt $Stopped --limits LIMITS --run-id $Id 2>&1)
 $script:storeOutput|Write-Host
 if($LASTEXITCODE){
  $failedRun=Get-ChildItem -LiteralPath $store -Recurse -Directory -Filter $Id|Where-Object{$_.Parent.Name-eq'runs'}
  $stderr=if(@($failedRun).Count-eq1){Join-Path $failedRun[0].FullName 'logs/postprocess.stderr.log'}else{''}
  $detail=if($stderr-and(Test-Path $stderr)){Get-Content $stderr -Raw}else{''}
  throw (($script:storeOutput-join"`n")+"`n"+$detail)
 };return Get-StoreRun $Id
}
. (Join-Path $repo 'src/msplatform/execution/resources/workspace_paths.ps1')
. (Join-Path $repo 'src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext @{workspace=$artifact;python_executable=$python;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Join-Path $repo 'src/msplatform/execution/resources/host_resource_policy.json')}
$paths=Resolve-WorkspacePaths -SourceRoot $repo -Python $python
$parentId='20261031_230000__test__python__interface-parent'
$parentRun=Join-Path $artifact ('components/rf_multipole_ion_optics/runs/'+$parentId)
$parent=[pscustomobject]@{run_dir=$parentRun;artifact_run_dir=$parentRun;input_dir=(Join-Path $parentRun 'inputs');result_dir=(Join-Path $parentRun 'results');log_dir=(Join-Path $parentRun 'logs');run_config=(Join-Path $parentRun 'run_config.json');summary=(Join-Path $parentRun 'summary.json')}
New-Item -ItemType Directory -Force -Path $parent.input_dir,$parent.result_dir,$parent.log_dir,(Join-Path $parentRun 'comsol')|Out-Null
$initialize="import sys;from pathlib import Path;from msplatform.execution.capacity_ledger import initialize_capacity_ledger,load_capacity_ledger;root=Path(sys.argv[1]);initialize_capacity_ledger(root,objects=[]) if load_capacity_ledger(root) is None else None"
& $python -B -c $initialize $artifact;if($LASTEXITCODE){throw 'fixture ledger initialization failed'}
Write-RunJson -Path $parent.run_config -Depth 64 -Value @{schema_version=2;run_id=$parentId;project='rf_multipole_ion_optics';mode='transport_interface_readiness';project_root=$repo;inputs=@{};parameters=@{lifecycle_stage='fixture_initialized'};paths=$paths;artifact_retention=@{policy_version=1;class='solver_review';reason='synthetic completed stage test'};capacity_ledger_lifecycle=@{schema_version=1;enabled=$true;artifact_root=$artifact;light_evidence_budget_bytes=1048576}}
$register="import json,sys;from pathlib import Path;sys.path.insert(0,sys.argv[3]);from tests.test_support.historical_capacity_witness import register_writing;print(json.dumps(register_writing(Path(sys.argv[1]),Path(sys.argv[2]))))"
Push-Location $repo;try{$json=& $python -B -c $register $artifact $parent.run_config $testRepo;if($LASTEXITCODE){throw 'fixture registration failed'}}finally{Pop-Location}
Write-RunJson -Path $parent.summary -Value @{schema_version=1;role='fixture_parent_summary';status='checkpoint'}
$config=Get-Content $parent.run_config -Raw|ConvertFrom-Json -AsHashtable
$config.parameters=@{execution_stage='full_particle_transport';transport_table_format=FORMAT}
$source=Join-Path $parent.input_dir 'source.ion';Copy-Item IONS $source
$interface=Join-Path $parent.input_dir 'interface.json';Copy-Item (Join-Path $repo 'src/msplatform/components/rf_multipole/variants/quadrupole/config/interface_contract.json') $interface
$design=Join-Path $parent.input_dir 'design.json';Write-RunJson -Path $design -Value @{drive=@{frequency_Hz=1100000.;phase_rad=0.}}
$config.inputs.particle_table=$source;$config.inputs.interface_contract=$interface;$config.inputs.resolved_design=$design
Write-RunJson -Path $parent.run_config -Value $config -Depth 64
Copy-Item STATE (Join-Path $parent.result_dir 'particle_state.parquet')
$map=Get-Content SOURCE_MAP -Raw|ConvertFrom-Json -AsHashtable
Write-RunJson -Path (Join-Path $parent.result_dir 'release_source_mapping.json') -Value $map -Depth 10
$raw=$map.Clone();$raw.role='rf_quadrupole_comsol_raw_solver_metadata';$raw.raw_solution_persisted=$true;$raw.source_axial_offset_mm=0.
Write-RunJson -Path (Join-Path $parent.result_dir 'solver_raw_metadata.json') -Value $raw -Depth 10
'synthetic inert model, not COMSOL output'|Set-Content (Join-Path $parent.run_dir 'comsol/rf_multipole_ion_optics__model.mph')
'STATUS=PASS'|Set-Content (Join-Path $parent.log_dir 'comsol_bootstrap_report.txt')
# Actual managed Python PID/start/exit and public host release provide the
# process evidence. The project receipt role and scientific inputs are a fixture.
$limit=Get-Content LIMITS -Raw|ConvertFrom-Json
$budget=(Get-HostResourceBudget -Role COMSOL -Stage postprocess).Clone();$budget.memory_bytes=[long]$limit.process_tree_working_set_bytes
$lease=Enter-HostResourceStage -StatePath $paths.host_resource_state_path -Role COMSOL -Stage postprocess -RunId $parentId -Budget $budget
$seen=Invoke-ResourceBudgetedProcess -Limits $limit -RunDir $parent.artifact_run_dir -UsagePath (Join-Path $parent.log_dir 'fixture_usage.json') -FilePath $python -ArgumentList @('-c','"pass"') -WorkingDirectory $repo
$released=Exit-HostResourceStage -Lease $lease -PassThru
if($lease.inherited-or$released.status-cne'released'-or$released.token-cne$lease.token){throw 'Original independent COMSOL release changed'}
$receipt=@{role='comsol_launcher_completion';run_id=$parentId;fixture='not_native_comsol';host_release=@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$released;error=$null};operations=@(@{operation_id='synthetic-completed-task';observation=@{exit_confirmed=$true;returncode=[int]$seen.exit_code;process_id=[int]$seen.root_process_id;process_started_at_utc_ticks=[long]$seen.root_process_started_at_utc_ticks}})}
Write-RunJson -Path (Join-Path $parent.log_dir 'native_completion.json') -Value $receipt -Depth 20
$parentOutputs=@(Get-ChildItem -LiteralPath $parentRun -Recurse -File|Where-Object{$_.Name-ne'run_manifest.json'}|ForEach-Object FullName)
Write-VerifiedRunManifest -Python $python -RepoRoot $repo -RunConfig $parent.run_config -Status checkpoint -Software @('Python software fixture') -Outputs $parentOutputs
$stopped=Join-Path ROOT 'stopped.json'
$seal="import json,sys;from pathlib import Path;sys.path.insert(0,sys.argv[3]);from tests.test_support.historical_capacity_witness import seal_checkpoint;print(json.dumps(seal_checkpoint(Path(sys.argv[1]),Path(sys.argv[2]),owner='rf_multipole_ion_optics',writing_stopped=True,retain_payload=True,retention_reason='explicit synthetic fixture source')))"
Push-Location $repo;try{$json=& $python -B -c $seal $artifact $parent.run_config $testRepo;if($LASTEXITCODE){throw 'fixture seal failed'};$json|Set-Content $stopped}finally{Pop-Location}
$before=@{};foreach($file in @('run_config.json','run_manifest.json','summary.json','logs/native_completion.json','results/solver_raw_metadata.json','results/release_source_mapping.json','results/particle_state.parquet','inputs/source.ion')){$before[$file]=[Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $parent.artifact_run_dir $file)))}
$badStopped=Join-Path ROOT 'bad_stopped.json';'{}'|Set-Content $badStopped
$badId='20261031_230050__analysis__python__invalid-source';$caught=$false
$leaseDirectory=Join-Path $artifact 'platform/capacity_protection_leases'
$leasesBefore=@(Get-ChildItem $leaseDirectory -File -ErrorAction SilentlyContinue|ForEach-Object Name)
try{$null=Invoke-StoreAnalysis $badId (Join-Path $parent.artifact_run_dir 'run_manifest.json') $badStopped}catch{if($_.Exception.Message-notlike'*checkpoint source stopped payload receipt differs*'){throw};$caught=$true}
$leasesAfter=@(Get-ChildItem $leaseDirectory -File -ErrorAction SilentlyContinue|ForEach-Object Name)
if(($leasesBefore-join',')-cne($leasesAfter-join',')){throw 'invalid source leaked a new capacity lease'}
if(-not$caught){throw 'invalid checkpoint source was accepted'}
$childId='20261031_230100__analysis__python__interface'
$outRun=Invoke-StoreAnalysis $childId (Join-Path $parent.artifact_run_dir 'run_manifest.json') $stopped
$out=Get-Content (Join-Path $outRun 'results/store_worker_completion.json') -Raw|ConvertFrom-Json
if($out.status-ne'success'-or-not$out.writers_stopped){throw 'analysis child did not finalize'}
$summary=Get-Content (Join-Path $outRun 'summary.json') -Raw|ConvertFrom-Json
$childConfig=Get-Content (Join-Path $outRun 'run_config.json') -Raw|ConvertFrom-Json
if($childConfig.artifact_retention.class-cne'compact'-or$null-ne$childConfig.artifact_retention.reason){throw 'interface analysis retention differs'}
if($summary.gui_verified-or$summary.parent_request_completed-or$summary.new_solve_calls-ne0-or$summary.scientific_result-cne'NOT_EVALUATED'){throw 'analysis overclaimed parent/GUI/scientific completion'}
$completion=Get-Content (Join-Path $outRun 'results/store_worker_completion.json') -Raw|ConvertFrom-Json
if($completion.writer_completion.operations.Count-ne1-or$completion.writer_completion.operations[0].observation.process_id-le0){throw 'actual analysis process fact missing'}
$manifest=Join-Path $outRun 'run_manifest.json';$manifestBefore=[Convert]::ToBase64String([IO.File]::ReadAllBytes($manifest))
$asset=Get-StoreAssetId $childId
& $python -m msplatform.cli recover-store-stage --stage-asset-id $asset --host-context $recoveryHost --artifact-root $store --project rf_multipole_ion_optics --mode transport_interface_postprocess
if($LASTEXITCODE){throw 'Store resume failed'}
if([Convert]::ToBase64String([IO.File]::ReadAllBytes($manifest))-cne$manifestBefore){throw 'resume rewrote sealed child manifest'}
# A changed analysis fails in its own successor; immutable parent and previous
# frozen analysis remain unchanged. This is a synthetic parser fault, not physics.
$metrics=Join-Path $repo 'src/msplatform/analysis/analyze_comsol_particle_state_metrics.py'
"raise RuntimeError('injected isolated analysis failure')"|Set-Content $metrics
$failedId='20261031_230200__analysis__python__interface-fail';$caught=$false
try{$null=Invoke-StoreAnalysis $failedId (Join-Path $parent.artifact_run_dir 'run_manifest.json') $stopped}catch{if($_.Exception.Message-notlike'*Frozen postprocess failed with exit 1*'){throw};$caught=$true}
if(-not$caught){throw 'analysis child swallowed actual parser failure'}
$failedRun=Get-StoreRun $failedId
$failed=Get-Content (Join-Path $failedRun 'results/store_worker_completion.json') -Raw|ConvertFrom-Json
if($failed.status-cne'failed'-or-not$failed.writers_stopped){throw 'failed parser did not retain failure and safely close actual writer'}
$failedSummary=Get-Content (Join-Path $failedRun 'summary.json') -Raw|ConvertFrom-Json
if($failedSummary.failure_stage-cne'postprocess'-or$failedSummary.scientific_result-cne'NOT_EVALUATED'){throw 'analysis failure phase/science misreported'}
$stderr=Get-Content (Join-Path $failedRun 'logs/postprocess.stderr.log') -Raw
if($stderr-notlike'*injected isolated analysis failure*'){throw 'actual Python primary error absent'}
$failedManifest=Join-Path $failedRun 'run_manifest.json';$failedBytes=[Convert]::ToBase64String([IO.File]::ReadAllBytes($failedManifest))
$failedAsset=Get-StoreAssetId $failedId
$failedRecoveryText = & $python -m msplatform.cli recover-store-stage --stage-asset-id $failedAsset --host-context $recoveryHost --artifact-root $store --project rf_multipole_ion_optics --mode transport_interface_postprocess
$recoveryExit = $LASTEXITCODE
$failedRecovery = ($failedRecoveryText -join "`n") | ConvertFrom-Json
if($recoveryExit-ne1-or$failedRecovery.stage.state-cne'failed'-or$failedRecovery.stage_recovered-or[Convert]::ToBase64String([IO.File]::ReadAllBytes($failedManifest))-cne$failedBytes){throw 'failed terminal resume reran analysis or changed status'}
Write-Output ('ACTUAL_POSTPROCESS_OPERATION='+($completion.writer_completion|ConvertTo-Json -Depth 12 -Compress))
foreach($key in $before.Keys){if([Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $parent.artifact_run_dir $key)))-cne$before[$key]){throw 'analysis changed parent bytes'}}
$origins=Get-Content (Join-Path $outRun 'results/analysis_module_origins.json') -Raw|ConvertFrom-Json
foreach($property in $origins.PSObject.Properties){if(-not$property.Value.StartsWith((Join-Path $outRun 'inputs/code')+[IO.Path]::DirectorySeparatorChar)){throw 'active analysis source fallback'}}
Write-Output ('ACTUAL_INTERFACE_CHILD='+$outRun)
"""
            bindings = {"REPO": facade, "TEST_REPO": Path(__file__).resolve().parents[4], "PYTHON": interpreter, "ARTIFACT": artifact,
                        "IONS": ions, "SOURCE_MAP": source_map, "STATE": state, "LIMITS": limits, "ROOT": root, "ENTRY": target,
                        "FORMAT": TRANSPORT_TABLE_FORMAT}
            for key, value in bindings.items():
                command = re.sub(r"\b" + key + r"\b", lambda _: literal(value), command)
            environment = os.environ.copy()
            for key in list(environment):
                if key.startswith("MASS_SPECTROMETRY_HOST_"):
                    environment.pop(key)
            try:
                result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                                        cwd=facade, env=environment, capture_output=True, text=True,
                                        encoding="utf-8", errors="replace", timeout=180)
            except subprocess.TimeoutExpired as error:
                for stream in ("stdout", "stderr"):
                    partial = getattr(error, stream)
                    if isinstance(partial, bytes):
                        partial = partial.decode("utf-8", errors="replace")
                    print(f"RF_INTERFACE_TIMEOUT_PARTIAL_{stream.upper()}={partial or ''}", file=sys.stderr, flush=True)
                raise
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("ACTUAL_INTERFACE_CHILD=", result.stdout)
            self.assertGreaterEqual(result.stdout.count("SOFTWARE_FIXTURE_CPU CONTROLLED=0"), 3,
                                    result.stdout + result.stderr)
            self.assertNotIn("HOST_RESOURCE=WAIT ROLE=COMSOL STAGE=postprocess", result.stdout)
