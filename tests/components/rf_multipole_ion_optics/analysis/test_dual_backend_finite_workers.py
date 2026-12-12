"""Named author/compiler/budget/Store dispatch with inert solver boundaries."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from msplatform.inputs import rf_runtime as runtime
from tests.components.rf_multipole_ion_optics.analysis import test_comsol_finite_request as fixture
REPO = Path(runtime.__file__).resolve().parents[3]
PWSH = shutil.which("pwsh")

@unittest.skipUnless(PWSH, "PowerShell required for actual worker boundary")
class DualNamedWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.tree = self.root / "source"
        fixture.copy_rf_tree(self.tree)

    def test_explicit_finite_requests_dispatch_both_backends(self):
        self.dispatch([fixture.author('comsol'), fixture.author('simion')])

    def test_comsol_mesh_build_dispatch_preserves_stop_stage(self):
        self.dispatch([fixture.author('comsol', 'mesh_build')])

    def test_minimum_argument_drift_rejected_by_real_preflight(self):
        self.dispatch([fixture.author()], minimum_override=.3, expected_error='minimum element size')

    def test_frozen_budget_source_drift_refused_before_dispatch(self):
        rows = [fixture.author()]
        _, budget, resolved = fixture.named_authors(self.tree, rows)[0]
        snapshot = self.root / 'frozen.json'
        snapshot.write_text(json.dumps(resolved), encoding='utf-8')
        data = json.loads(budget.read_text(encoding='utf-8'))
        data['claim_limit'] = 'source drift'
        budget.write_text(json.dumps(data), encoding='utf-8')
        self.dispatch(rows, snapshot=snapshot, expected_error='definition differs from its authority')

    def test_simion_refuses_nontransport_stop_stage(self):
        from msplatform.applications.rf_transport import _finite_arguments
        resolved = fixture.named_authors(self.tree, [fixture.author('simion', 'mesh_build')])[0][2]
        path = self.root/'resolved.json'
        path.write_text(json.dumps(resolved), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'stationary'):
            _finite_arguments(dict(ResolvedRuntimeProfilePath=path), 'simion', json.loads(path.read_bytes()))

    def dispatch(self, data, snapshot=None, path=None, expected_error=None, minimum_override=None):
        resolved_rows = fixture.named_authors(self.tree, data) if snapshot is None else None
        # Only final solver consumers are inert; each explicitly selected request,
        # resolver and budget execute. This produces no native/scientific result.
        script = self.root / "invoke.ps1"
        stages = self.root / "stages.json"
        stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={})), encoding="utf-8")
        deployment = self.root / "environment.json"
        deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=sys.executable, powershell=PWSH),
            policy=dict(host_state_path=str(self.root / "host.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_simion_layout_registration import registered_layout_fixture
        layout = (registered_layout_fixture(self.root, ArtifactStore(self.root/"store"))
            if any(row["solver"] == "simion" for row in data) else None)
        commands=[]
        for index,row in enumerate(data):
            selected=snapshot
            if selected is None:
                resolved=resolved_rows[index][2]
                selected=self.root/f"runtime-{index}.json"
                selected.write_text(json.dumps(resolved),encoding="utf-8")
            request_path=self.root/f"request-{index}.json"
            authored=dict(solver=row["solver"],resolved_runtime_profile=str(selected))
            if row["solver"]=="simion":authored["layout_template_reference"]=str(layout)
            request_path.write_text(json.dumps(authored),encoding="utf-8")
            quote=lambda value: "'"+str(value).replace("'","''")+"'"
            command="& $python -m msplatform.cli rf-finite-transport --request "+quote(request_path)+" --run-id "+quote(row["run_id"])
            if row["solver"]=="simion":command+=" --simion-exe $python"
            command+=" --workspace (Join-Path $source 'workspace') --execution-environment '@@DEPLOYMENT@@' --environment-profile test --artifact-root '@@STORE@@'"
            commands.append(command+"\nif($LASTEXITCODE-ne0){exit $LASTEXITCODE}")
        instrument = r"""
$ErrorActionPreference='Stop'
$source='@@SOURCE@@';$events='@@EVENTS@@';$python='@@PYTHON@@'
# Retain the real authorized-argument check and frozen numerical materialization.
$finiteText=Get-Content -LiteralPath '@@FINITE_SOURCE@@' -Raw -Encoding UTF8
$checkStart=$finiteText.IndexOf('  $authorizedHmin=')
$checkEnd=$finiteText.IndexOf('}finally{',$checkStart)
$checkText=$finiteText.Substring($checkStart,$checkEnd-$checkStart)
$freezeStart=$finiteText.IndexOf('  $solverNumericsDocument=[ordered]')
$freezeEnd=$finiteText.IndexOf('  $evidence=$null',$freezeStart)
$freezeText=$finiteText.Substring($freezeStart,$freezeEnd-$freezeStart)
foreach($solver in @('comsol','simion')){
 $relative=if($solver-eq'comsol'){'src/msplatform/applications/resources/run_finite_3d_transport.ps1'}else{'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'}
 $file=Join-Path $source $relative
 $ast=[Management.Automation.Language.Parser]::ParseFile($file,[ref]$null,[ref]$null)
 $body=@'
$ErrorActionPreference='Stop'
$resolved=Get-Content -LiteralPath $ResolvedRuntimeProfilePath -Raw|ConvertFrom-Json
$budget=Join-Path (Split-Path '@@EVENTS@@') ('budget_@@SOLVER@@.json')
Push-Location '@@SOURCE@@'
try{& $PythonExe -B -m msplatform.applications.rf_resource_budget --repo-root '@@SOURCE@@' --budget $EngineeringBudgetPath --project-id $ProjectId --solver '@@SOLVER@@' --runtime-profile-id $RuntimeProfileId --design-profile-id $DesignProfileId --particle-source $ParticleSourcePath --retention-class $RetentionClass --run-id $RunId --resolved-runtime-profile $ResolvedRuntimeProfilePath --output $budget
 if($LASTEXITCODE-ne0){throw 'REAL_BUDGET_FAILED'}
 & $PythonExe -B -c 'import sys;from msplatform.execution.artifact_retention import validate_retention;validate_retention(dict(policy_version=1,**{"class":sys.argv[1]},reason=sys.argv[2] if sys.argv[1]!="compact" else None))' $RetentionClass $RetentionReason
 if($LASTEXITCODE-ne0){throw 'REAL_RETENTION_POLICY_FAILED'}
}finally{Pop-Location}
$frozenMinimum=$null
if('@@SOLVER@@'-eq'comsol'){
 $authorizedNumerics=$resolved.solver_numerics.comsol.values
 $authorizedBackend=$authorizedNumerics.stationary_linear_solver_backend
 $authorizedElementOrder=$authorizedNumerics.electric_potential_element_order
 @@MINIMUM_OVERRIDE@@
 @@AUTH_CHECK@@
 $numerics=Join-Path (Split-Path '@@EVENTS@@') 'actual_frozen_numerics.json'
 @@MATERIALIZE@@
 $frozen=Get-Content -LiteralPath $numerics -Raw|ConvertFrom-Json
 if($frozen.mesh.PSObject.Properties.Name-contains'minimum_element_size_mm'){$frozenMinimum=$frozen.mesh.minimum_element_size_mm}
}
@{minimum_parameter=$(if('@@SOLVER@@'-eq'comsol'-and-not[double]::IsNaN($MinimumElementSizeMm)){$MinimumElementSizeMm}else{$null});frozen_minimum=$frozenMinimum;solver='@@SOLVER@@';run_id=$RunId;runtime_id=$RuntimeProfileId;domain=$resolved.design_profile_resolution.resolved_design.geometry_mm.numerical_domain;budget=$budget;stop_stage=$resolved.stop_stage;consumer_stop_stage=$(if('@@SOLVER@@'-eq'comsol'){$StopStage}else{'transport'});budget_stop_stage=(Get-Content -LiteralPath $budget -Raw|ConvertFrom-Json).stop_stage;retention_class=$RetentionClass;retention_reason=$RetentionReason;inert=$true;simion_exe_forwarded=$PSBoundParameters.ContainsKey('SimionExe')}|ConvertTo-Json -Compress|Add-Content -LiteralPath '@@EVENTS@@' -Encoding utf8
$workerRoot='@@SOURCE@@'
. (Join-Path $workerRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $workerRoot 'src/msplatform/execution/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$owner=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
$modeId=$resolved.design_profile_resolution.profile.PSObject.Properties['mode_id']
$parameters=@{model_level='L3';runtime_profile_id=$RuntimeProfileId;design_profile_id=$DesignProfileId;
    stop_stage=$resolved.stop_stage;operating_mode_id=$(if($modeId){$modeId.Value});operating_point_id=$null}
if('@@SOLVER@@'-eq'simion'){
    $parameters.case_set=$CaseSet
    $parameters.transport_table_format='rf_transport_parquet_v1'
}
Write-RunJson -Atomic -Path $package.configuration_contribution -Value @{
    role='multipole_resolved_@@SOLVER@@_run_config';schema_version=$owner.schema_version;
    run_id=$owner.run_id;project=$owner.project;mode=$owner.mode;artifact_retention=$owner.artifact_retention;
    project_root=$package.path_context.source_root;inputs=@{};parameters=$parameters;
    provenance=@{software_fixture=$true}}
Write-RfStoreWorkerCompletion -Request $storeRequest -Status success -Summary @{role='inert_rf_transport';run_id=$RunId} `
 -OutputPaths @() -RequiredOutputPaths @() -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
'@
 $body=$body.Replace('@@SOLVER@@',$solver).Replace('@@AUTH_CHECK@@',$checkText).Replace('@@MATERIALIZE@@',$freezeText)
 [IO.File]::WriteAllText($file,'[CmdletBinding()]'+[Environment]::NewLine+$ast.ParamBlock.Extent.Text+[Environment]::NewLine+$body,[Text.UTF8Encoding]::new($false))
}
@@EXECUTE@@
"""
        instrument = instrument.replace("@@EXECUTE@@", "\n".join(commands))
        replacements = {
            "@@MINIMUM_OVERRIDE@@": "" if minimum_override is None else f"$MinimumElementSizeMm={minimum_override}",
            "@@FINITE_SOURCE@@": str(REPO / "src/msplatform/applications/resources/run_finite_3d_transport.ps1").replace("'", "''"),
            "@@SOURCE@@": str(self.tree).replace("'", "''"),
            "@@EVENTS@@": str(self.root / "events.jsonl").replace("'", "''"),
            "@@PYTHON@@": sys.executable.replace("'", "''"),
            "@@LAYOUT_OPTION@@": ("--layout-template-reference '"+str(layout).replace("'", "''")+"'") if layout else "",
            "@@DEPLOYMENT@@": str(deployment).replace("'", "''"),
            "@@STORE@@": str(self.root / "store").replace("'", "''"),
        }
        for key, value in replacements.items():
            instrument = instrument.replace(key, value)
        script.write_text(instrument, encoding="utf-8", newline="\n")
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join((str(self.tree / "src"), str(self.tree)))
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        result = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(script)],
            cwd=self.tree,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        if expected_error:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            diagnostics = "\n".join(path.read_text(encoding="utf-8-sig", errors="replace")
                for path in (self.root / "store").rglob("operation_*.stderr.log"))
            self.assertIn(expected_error, result.stdout + result.stderr + diagnostics)
            self.assertFalse((self.root / "events.jsonl").exists())
            return
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        diagnostics = "\n".join(path.read_text(encoding="utf-8-sig", errors="replace")
            for path in (self.root / "store").rglob("operation_*.stderr.log"))
        worker = self.tree / "src/msplatform/applications/resources/run_finite_3d_transport.ps1"
        diagnostics += "\n" + worker.read_text(encoding="utf-8-sig")
        self.assertTrue((self.root / "events.jsonl").is_file(), result.stdout + result.stderr + diagnostics)
        records = [
            json.loads(line)
            for line in (self.root / "events.jsonl")
            .read_text(encoding="utf-8-sig")
            .splitlines()
        ]
        self.assertEqual(
            [r["solver"] for r in records], [r["solver"] for r in data],
            result.stdout + result.stderr + diagnostics,
        )
        self.assertTrue(
            all(r["inert"] and r["domain"]["z_min_mm"] == -3 for r in records)
        )
        self.assertEqual(
            [r["simion_exe_forwarded"] for r in records],
            [row["solver"] == "simion" for row in data],
        )
        for record in records:
            if record["solver"] == "comsol":
                self.assertEqual(record["minimum_parameter"], 0.2)
                self.assertEqual(record["frozen_minimum"], 0.2)
        expected_stages = [row["stop_stage"] for row in data]
        self.assertEqual([r["stop_stage"] for r in records], expected_stages)
        self.assertEqual([r["consumer_stop_stage"] for r in records], expected_stages)
        self.assertEqual([r["budget_stop_stage"] for r in records], expected_stages)
        self.assertFalse((self.tree.parent / "artifacts").exists())


if __name__ == "__main__":
    unittest.main()
