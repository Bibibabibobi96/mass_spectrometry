"""Original fractional producer checkpoints, using inert software payloads."""

from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.applications.rf_field_reuse import read_checkpoint, write_checkpoint

REPO = Path(__file__).resolve().parents[4]
NATIVE_SUCCESS = {"exit_confirmed": True, "returncode": 0, "process_id": 11, "process_started_at_utc_ticks": 123456}


class FieldCheckpointTests(unittest.TestCase):
    def test_adapter_has_no_owner_commands_or_reverse_dependencies(self):
        from msplatform.adapters.simion import rf_field_checkpoint as technical
        self.assertFalse(hasattr(technical, "read_checkpoint"))
        self.assertFalse(hasattr(technical, "write_checkpoint"))
        source = Path(technical.__file__).read_text(encoding="utf-8")
        self.assertNotIn("msplatform.execution", source)
        self.assertNotIn("msplatform.results", source)
        run_current = (
            'import runpy, sys; from pathlib import Path; '
            'root = Path(sys.argv.pop(1)).resolve(); sys.path.insert(0, str(root)); '
            'import msplatform; assert Path(msplatform.__file__).resolve().is_relative_to(root); '
            'runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)'
        )
        command = [sys.executable, "-I", "-B", "-c", run_current, str(REPO / 'src')]
        process = subprocess.run([*command,
            "msplatform.adapters.simion.rf_field_checkpoint", "read", "--help"],
            cwd=REPO, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("application field reuse owner", process.stderr)
        retired = subprocess.run([*command,
            "msplatform.backends.simion.rf_field_checkpoint", "--help"],
            cwd=REPO, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn("No module named", retired.stderr)

    def run_powershell(self, script: str, root: Path) -> None:
        process = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=REPO,
            env={**os.environ, "RF_TEST_REPO": str(REPO), "RF_TEST_ROOT": str(root),
                "SIMULATION_PYTHON_EXE": sys.executable}, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_actual_include_identity_preserves_provenance_but_detects_geometry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "root.gem").write_text('; resolved_design_sha256=first\npa_define(5,5,5,planar,xyz, surface=fractional)\ninclude(quad_include.gem)\n')
            (root / "quad_include.gem").write_text('; Generated from first; do not edit.\ne(1){fill{within{box(1,1,1,2,2,2)}}}\n')
            self.run_powershell(r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/adapters/simion/resources/simion_field_checkpoint_support.ps1')
$root=$env:RF_TEST_ROOT;$gem=Join-Path $root 'root.gem';$include=Join-Path $root 'quad_include.gem'
$a=@{GemPath=$gem;SimionExe=$gem;Grid=@(5,5,5);CellMm=@(1,1,1);ResponseIds=@(1);GemIncludePaths=@($include);Gem2PaArguments=@('gem2pa','root.gem');RefineArguments=@('refine','root.pa#')}
$first=New-RfSimionFieldIdentity @a
$a.SimionExe=(Get-Process -Id $PID).Path
$first=New-RfSimionFieldIdentity @a
(Get-Content $gem -Raw).Replace('first','second')|Set-Content $gem -NoNewline
(Get-Content $include -Raw).Replace('first','second')|Set-Content $include -NoNewline
$second=New-RfSimionFieldIdentity @a
if(($first|ConvertTo-Json -Depth 12)-cne($second|ConvertTo-Json -Depth 12)){throw 'provenance changed field'}
(Get-Content $include -Raw).Replace('box(1,1,1,2,2,2)','box(1,1,1,3,2,2)')|Set-Content $include -NoNewline
$third=New-RfSimionFieldIdentity @a
if($third.gem_includes['quad_include.gem']-ceq$first.gem_includes['quad_include.gem']){throw 'include geometry was ignored'}
$a.GemIncludePaths=@();$blocked=$false;try{New-RfSimionFieldIdentity @a|Out-Null}catch{$blocked=$true};if(-not$blocked){throw 'unbound include accepted'}
''', root)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_finite_missing_fly_uses_shared_field_without_refine(self):
        with tempfile.TemporaryDirectory() as temporary:
            self.run_powershell(r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$root=$env:RF_TEST_ROOT;$physicalRunDir=$root;$solverDir=$root;$runConfig=Join-Path $root 'run_config.json'
New-Item -ItemType Directory (Join-Path $root 'inputs')|Out-Null
$scientificConfig=[ordered]@{inputs=[ordered]@{}}
$scientificConfig|ConvertTo-Json -Depth 5 -Compress|Set-Content $runConfig
$workflowRequestPath=Join-Path $root 'request.json';$workflowRequest=@{capacity=@{protected_paths=@()}}
$continuationCapacity=@{};$continuationChain=@();$continuationPredecessor='';$NativeFieldRunPath='explicit-producer'
$gem='gem';$simion='exe';$python='python';$codeRoot=$env:RF_TEST_REPO;$repoRoot=$codeRoot
$gridAuditDocument=@{nx=5;ny=5;nz=5};$resolvedCellMmX=1;$resolvedCellMmY=1;$resolvedCellMmZ=1;$paBasisElectrodeIds=@(1)
$flyPhysics=@{gem2pa_args=@('gem2pa');refine_args=@('refine');iob_args=@('build')}
$templateIob=Join-Path $root 'template.iob';$templateCon=Join-Path $root 'template.con'
$RetentionClass='solver_review';$nativeOperations=@();$fieldCheckpointOutputs=@();$continuationAllReuse=$false;$StopStage='transport'
$script:reads=0;$script:protects=0
function New-RfSimionFieldIdentity {return @{field='fixture'}}
function Write-RunJson {param($Path,$Value,$Depth,[switch]$Atomic) $Value|ConvertTo-Json -Depth 30|Set-Content $Path}
function Read-RfSimionFieldCheckpoint {$script:reads++;return @{protected_paths=@('original');checkpoint_path='receipt';producer_manifest='producer-manifest';iob_path='original.iob';requires_iob_rebind=$false}}
function Protect-RfSimionFieldCheckpoint {$script:protects++;return @{guard='held'}}
function Invoke-SimionStep {throw 'valid field unexpectedly recomputed or rebound'}
function Write-RfSimionFieldCheckpoint {throw 'child overwrote original checkpoint'}
$runner=Join-Path $codeRoot 'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'
$text=Get-Content $runner -Raw
$start=$text.IndexOf('  if(-not$continuationAllReuse){', $text.IndexOf("Set-RfRunPhase 'field_and_layout'"))
$end=$text.IndexOf('  # All cases share one heavy flight stage',$start)
&([scriptblock]::Create($text.Substring($start,$end-$start)))
if($script:reads-ne1-or$script:protects-ne1){throw 'finite consumer bypassed shared field owner'}
$config=Get-Content $runConfig -Raw|ConvertFrom-Json
if($config.inputs.simion_field_producer_manifest-cne'producer-manifest'){throw 'field producer reference omitted'}
''', Path(temporary))

    def test_native_field_reuse_is_worker_scoped_without_changing_comsol_default(self):
        wrapper = (REPO / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1").read_text(encoding="utf-8-sig")
        comsol = (REPO / "src/msplatform/applications/resources/run_finite_3d_transport.ps1").read_text(encoding="utf-8-sig")
        transport = (REPO / "src/msplatform/inputs/rf_transport.py").read_text(encoding="utf-8-sig")
        self.assertIn("[string]$NativeFieldRunPath=''", wrapper)
        self.assertIn("$fieldSource=if($NativeFieldRunPath){$NativeFieldRunPath}", wrapper)
        self.assertRegex(wrapper, r"\[string\]\$RetentionClass\s*=\s*'solver_review'")
        self.assertNotIn("NativeFieldRunPath", comsol)
        self.assertIn("native_field_manifest: Path | None", transport)
        owner = (REPO / "src/msplatform/applications/rf_transport.py").read_text(encoding="utf-8")
        self.assertIn("NativeFieldRunPath=request.native_field_manifest.parent", owner)
        self.assertFalse((REPO/"src/msplatform/workflows/rf_native_transport.py").exists())

    def test_finite_inspects_permanent_layout_with_actual_case_before_ready_receipt(self):
        finite = (REPO / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("$iobBuildArguments[4]=$flightIobPath", finite)
        layout = finite[finite.index("  $iobBuildArguments=@($flyPhysics.iob_args)"):]
        self.assertLess(layout.index("New-RfSimionLayoutSeedCompanion"), layout.index("Invoke-SimionStep 'build_runtime_iob'"))
        self.assertLess(layout.index("Invoke-SimionStep 'build_runtime_iob'"), layout.index("Remove-RfSimionLayoutSeedCompanion"))
        self.assertIn("-BuildObservation $buildFact.observation", layout)
        inspect = finite[finite.index("    if($script:layoutInspectionRequired){"):]
        self.assertIn("local config=dofile([[$($batchRuns[0].lua_config)]])", inspect)
        self.assertIn("RFQUAD_SIMION_REFERENCE_IOB=$flightIobPath", inspect)
        self.assertIn("MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA=$rfDriveKernelLua", inspect)
        self.assertLess(inspect.index("Invoke-SimionStep 'inspect_runtime_iob'"), inspect.index("Write-RfSimionFieldCheckpoint"))
        lua = (REPO / "src/msplatform/adapters/simion/resources/inspect_builtin_quad_reference.lua").read_text()
        self.assertIn("if cell_x ~= nil or cell_y ~= nil or cell_z ~= nil then", lua)
        self.assertIn("type(cell_x) == 'number' and type(cell_y) == 'number' and type(cell_z) == 'number'", lua)
        self.assertIn("cell_y, cell_z = cell_x, cell_x", lua)
        for axis, cell in (("dx", "cell_x"), ("dy", "cell_y"), ("dz", "cell_z")):
            self.assertIn(f"math.abs(pa.{axis}_mm - {cell}) < 1e-12", lua)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_actual_producer_write_accepts_collector_list_and_completes_same_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run, _, _ = self.fixture(root)
            self.run_powershell(r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/adapters/simion/resources/simion_field_checkpoint_support.ps1')
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/applications/resources/rf_simion_run_inputs.ps1')
$run=Join-Path $env:RF_TEST_ROOT '20261030_000000__sim__simion__field-producer'
$native=[Collections.Generic.List[object]]::new()
$native.Add(@{operation_id='refine';observation=@{exit_confirmed=$true;returncode=0;process_id=11;process_started_at_utc_ticks=123456}})
$args=@{RunDirectory=$run;IdentityPath=(Join-Path $run 'inputs/simion_field_identity.json');IobPath=(Join-Path $run 'simion/quad_monolithic.iob');NativeOperations=$native;Python=$env:SIMULATION_PYTHON_EXE;RepoRoot=$env:RF_TEST_REPO}
$first=Write-RfSimionFieldCheckpoint @args
if((Get-Content $first.checkpoint_path -Raw|ConvertFrom-Json).iob_path){throw 'layout falsely ready'}
$native.Add(@{operation_id='build_runtime_iob';observation=@{exit_confirmed=$true;returncode=0;process_id=12;process_started_at_utc_ticks=123457}})
$native.Add(@{operation_id='inspect_runtime_iob';observation=@{exit_confirmed=$true;returncode=0;process_id=13;process_started_at_utc_ticks=123458}})
$second=Write-RfSimionFieldCheckpoint @args
if($first.checkpoint_path-cne$second.checkpoint_path){throw 'second checkpoint created'}
if(-not(Get-Content $second.checkpoint_path -Raw|ConvertFrom-Json).iob_path){throw 'completed layout omitted'}
foreach($path in $second.output_paths|Where-Object{$_-ne$second.checkpoint_path}){if(-not(Get-Item $path).IsReadOnly){throw 'producer did not seal member'}}
''', root)
            self.assertEqual(json.loads((run / "results/simion_field_checkpoint.json").read_text())["status"], "prepared")

    def fixture(self, root: Path, *, layout: bool = True) -> tuple[Path, Path, Path]:
        run = root / "20261030_000000__sim__simion__field-producer"
        for folder in ("inputs", "results", "simion"):
            (run / folder).mkdir(parents=True)
        identity = run / "inputs/simion_field_identity.json"
        identity.write_text(json.dumps({"schema_version": 1, "role": "multipole_simion_field_identity",
            "gem_sha256": "A"*64, "gem_includes": {}, "grid": [5, 5, 5], "cell_mm": [1., 1., 1.], "surface": "fractional",
            "response_ids": [1, 2], "simion_executable_sha256": "B"*64,
            "gem2pa_arguments": ["gem2pa", "quad_monolithic.gem", "quad_monolithic.pa#"],
            "refine_arguments": ["refine", "quad_monolithic.pa#"]}), encoding="utf-8")
        config = {"schema_version": 2, "run_id": run.name, "project": "rf_multipole_ion_optics",
            "mode": "resolved_design_transport", "inputs": {"simion_field_identity": str(identity)},
            "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "inert checkpoint fixture"}}
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        (run / "run_manifest.json").write_text(json.dumps(build_run_manifest(run / "run_config.json", "checkpoint", retention_api=_manifest_retention_api)), encoding="utf-8")
        for suffix in ("pa#", "pa0", "pa1", "pa2", "pa-surf", *( ("iob", "lua", "fly2", "con") if layout else () )):
            (run / "simion" / ("quad_monolithic." + suffix)).write_bytes(("inert " + suffix).encode())
        return run, identity, run / "simion/quad_monolithic.iob"

    def publish(self, run: Path, result: dict) -> None:
        for path in map(Path, result["output_paths"]):
            if path.suffix != ".json":
                path.chmod(path.stat().st_mode & ~stat.S_IWRITE)
        (run / "run_manifest.json").write_text(json.dumps(build_run_manifest(run / "run_config.json", "failed",
            output_paths=list(map(Path, result["output_paths"])), retention_api=_manifest_retention_api)), encoding="utf-8")

    def test_original_fractional_family_is_metadata_bound_without_pa_reads(self):
        with tempfile.TemporaryDirectory() as temporary:
            run, identity, iob = self.fixture(Path(temporary))
            result = write_checkpoint(run, identity, iob, [
                {"operation_id": name, "observation": dict(NATIVE_SUCCESS)}
                for name in ("refine", "build_runtime_iob", "inspect_runtime_iob")])
            self.publish(run, result)
            from msplatform.io import manifest_records
            original = manifest_records.file_record
            def no_pa(path, *args, **kwargs):
                if ".pa" in Path(path).name:
                    raise AssertionError("protected field was reread by metadata projection")
                return original(path, *args, **kwargs)
            with patch("msplatform.io.manifest_records.file_record", side_effect=no_pa):
                plan = read_checkpoint(run, identity, iob.with_suffix(".lua"))
            self.assertFalse(plan["requires_iob_rebind"])
            self.assertEqual(plan["controller_path"], str(iob.with_suffix(".pa0")))
            self.assertTrue(any(r["path"].endswith(".pa-surf") for r in plan["payload_records"]))
            inventory = plan["pa_core_inventory"]
            expected = {"quad_monolithic." + member for member in ("pa#", "pa0", "pa1", "pa2", "pa-surf")}
            self.assertEqual(set(inventory), expected)
            for record in plan["payload_records"]:
                name = Path(record["path"]).name
                if name in expected:
                    self.assertEqual(inventory[name], {"bytes": record["bytes"], "sha256": record["sha256"].upper()})
            changed_program = Path(temporary) / "new_program.lua"
            changed_program.write_text("new program", encoding="utf-8")
            self.assertTrue(read_checkpoint(run, identity, changed_program)["requires_iob_rebind"])

    def test_pa_core_projection_rejects_missing_duplicate_or_malformed_member(self):
        from msplatform.adapters.simion.rf_field_checkpoint import pa_core_from_records

        stem = Path("producer/simion/quad_monolithic")
        controller = stem.with_suffix(".pa0")
        records = [{"path": str(stem) + suffix, "bytes": 4, "sha256": "a" * 64}
                   for suffix in (".pa#", ".pa0", ".pa1", ".pa-surf")]
        self.assertEqual(len(pa_core_from_records(controller, [1], records)), 4)
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            pa_core_from_records(controller, [1], records[:-1] + [
                {**records[-1], "path": str(Path("decoy") / Path(records[-1]["path"]).name)}])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            pa_core_from_records(controller, [1], records + records[:1])
        with self.assertRaisesRegex(ValueError, "Invalid"):
            pa_core_from_records(controller, [1], [{**records[0], "sha256": "Q" * 64}] + records[1:])

    def test_completed_refine_survives_missing_layout_and_field_mismatch_rejects(self):
        with tempfile.TemporaryDirectory() as temporary:
            run, identity, iob = self.fixture(Path(temporary), layout=False)
            result = write_checkpoint(run, identity, iob, [{"operation_id": "refine", "observation": dict(NATIVE_SUCCESS)}])
            self.publish(run, result)
            plan = read_checkpoint(run, identity, Path(temporary) / "unused.lua")
            self.assertTrue(plan["requires_iob_rebind"])
            self.assertIsNone(plan["iob_path"])
            altered = Path(temporary) / "other_identity.json"
            value = json.loads(identity.read_text()); value["cell_mm"][0] = .5
            altered.write_text(json.dumps(value), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "identity differs"):
                read_checkpoint(run, altered, Path(temporary) / "unused.lua")

    def test_uninspected_legacy_iob_requires_rebind_without_discarding_field(self):
        with tempfile.TemporaryDirectory() as temporary:
            run, identity, iob = self.fixture(Path(temporary))
            facts = [{"operation_id": name, "observation": dict(NATIVE_SUCCESS)}
                for name in ("refine", "build_runtime_iob", "inspect_runtime_iob")]
            result = write_checkpoint(run, identity, iob, facts)
            receipt = Path(result["checkpoint_path"])
            legacy = json.loads(receipt.read_text())
            legacy["native_operations"] = facts[:2]
            receipt.write_text(json.dumps(legacy))
            self.publish(run, result)
            plan = read_checkpoint(run, identity, iob.with_suffix(".lua"))
            self.assertTrue(plan["requires_iob_rebind"])
            self.assertEqual(plan["controller_path"], str(iob.with_suffix(".pa0")))

    def test_field_only_child_keeps_original_producer_reference_for_next_child(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            producer, identity, iob = self.fixture(root, layout=False)
            result = write_checkpoint(producer, identity, iob, [{"operation_id": "refine", "observation": dict(NATIVE_SUCCESS)}])
            self.publish(producer, result)
            child = root / "20261030_000001__sim__simion__field-child"
            child.mkdir()
            config = json.loads((producer / "run_config.json").read_text())
            config["run_id"] = child.name
            config["inputs"].update(simion_field_checkpoint=result["checkpoint_path"],
                simion_field_producer_manifest=str(producer / "run_manifest.json"))
            (child / "run_config.json").write_text(json.dumps(config))
            (child / "run_manifest.json").write_text(json.dumps(build_run_manifest(child / "run_config.json", "success", retention_api=_manifest_retention_api)))
            plan = read_checkpoint(child, identity, root / "unused.lua")
            self.assertEqual(plan["producer_manifest"], str(producer / "run_manifest.json"))
            self.assertIn(str(producer), plan["protected_paths"])
            self.assertEqual(plan["pa_core_inventory"], read_checkpoint(producer, identity, root / "unused.lua")["pa_core_inventory"])
            self.assertFalse(any(child.rglob("*.pa*")))
            del config["inputs"]["simion_field_producer_manifest"]
            (child / "run_config.json").write_text(json.dumps(config))
            (child / "run_manifest.json").write_text(json.dumps(build_run_manifest(child / "run_config.json", "success", retention_api=_manifest_retention_api)))
            with self.assertRaisesRegex(ValueError, "manifest bound"):
                read_checkpoint(child, identity, root / "unused.lua")

    def test_unknown_native_completion_and_compact_retention_are_not_field_ready(self):
        with tempfile.TemporaryDirectory() as temporary:
            run, identity, iob = self.fixture(Path(temporary))
            with self.assertRaisesRegex(ValueError, "confirmed successful"):
                write_checkpoint(run, identity, iob, [{"operation_id": "refine", "observation": {"exit_confirmed": False, "returncode": 0}}])
            for key in ("process_id", "process_started_at_utc_ticks"):
                for value in (None, True, 0):
                    facts = {**NATIVE_SUCCESS, key: value}
                    with self.assertRaisesRegex(ValueError, key):
                        write_checkpoint(run, identity, iob, [{"operation_id": "refine", "observation": facts}])
            config = json.loads((run / "run_config.json").read_text()); config["artifact_retention"]["class"] = "compact"
            (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "retention"):
                write_checkpoint(run, identity, iob, [])

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PA guards required")
    def test_public_pa_guard_reads_once_and_holds_original_members_until_close(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary); run, identity, iob = self.fixture(root)
            result = write_checkpoint(run, identity, iob, [
                {"operation_id": name, "observation": dict(NATIVE_SUCCESS)}
                for name in ("refine", "build_runtime_iob", "inspect_runtime_iob")])
            self.publish(run, result)
            plan = read_checkpoint(run, identity, iob.with_suffix(".lua"))
            plan_path = root / "plan.json"; plan_path.write_text(json.dumps(plan), encoding="utf-8")
            script = r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/adapters/simion/resources/simion_field_checkpoint_support.ps1')
$plan=Get-Content $env:RF_TEST_PLAN -Raw|ConvertFrom-Json
$original=(Get-Command Get-ImmutablePaSourceVerificationSha256).ScriptBlock;$script:reads=0
function Get-ImmutablePaSourceVerificationSha256 {param($Stream,$Length) $script:reads++;&$original -Stream $Stream -Length $Length}
$context=Protect-RfSimionFieldCheckpoint -Checkpoint $plan
try{
 if($script:reads-ne5){throw 'field payload was not verified exactly once'}
 foreach($record in $context.pa_records){
  $blocked=$false;try{$writer=[IO.File]::Open($record.path,'Open','Write','ReadWrite');$writer.Dispose()}catch{$blocked=$true}
  if(-not$blocked){throw 'original field remained writable'}
 }
}finally{Close-RfSimionFieldCheckpointGuard -Context $context}
if($global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'field guard leaked'}
'''
            process = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=REPO,
                env={**os.environ, "RF_TEST_REPO": str(REPO), "RF_TEST_PLAN": str(plan_path),
                    "SIMULATION_PYTHON_EXE": sys.executable}, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
