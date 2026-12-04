"""Solver-free batch projections and full-ID merge contracts; no physics claim."""
from __future__ import annotations
from tests.components.ion_processor.test_support.manifest_fixture import publish_fixture_manifest
from msplatform.components.ion_processor.native_geometry import native_projection
from msplatform.components.ion_processor.gas_regions import project_ip_baseline
from msplatform.adapters.simion.lua_serialization import lua_literal

import msplatform.execution.retention as _canonical_retention
import msplatform.execution.manifest_verification as _canonical_manifest_verification
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from msplatform.execution.resources import resource_path
from msplatform.execution.inputs import python_import_roots
from msplatform.results import ip_continuation, ip_frozen_runtime
from msplatform.io import manifest_records
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from msplatform.io.file_identity import file_sha256
from msplatform.execution.partitioning import batch_plan_from_dispatch
from msplatform.execution.simion_dispatch import plan_simion_dispatch, plan_adaptive_followup
from msplatform.applications import ip_batch_continuation as continuation_app, ip_batch_restore as restore_app
from msplatform.applications import ip_batch_dispatch as dispatch, ip_batch_merge as merging
from msplatform.adapters.simion import particle_batch_io as batch_csv
from msplatform.applications.ip_batch_materialization import materialize_batches
from msplatform.applications import ip_native_preparation as functional
from msplatform.components.ion_processor.timing import derive_native_timing
from msplatform.components.ion_processor.force_protocol import STEP_COLUMNS, IMPULSE_COLUMNS

PROJECT=Path(__file__).resolve().parents[3]/"src/msplatform/components/ion_processor"


class BatchingTests(unittest.TestCase):
    """Exercise real public planning/merge with inert files, never SIMION."""

    def setUp(self) -> None:
        self.temp=tempfile.TemporaryDirectory(prefix="ion_processor_batch_")
        self.addCleanup(self.temp.cleanup)
        self.run=Path(self.temp.name)/"run"
        for name in ("inputs","simion","results","logs"):(self.run/name).mkdir(parents=True)
        self.config={name:functional.read_json(PROJECT/"config"/f"{name}.json") for name in ("baseline","gas_environment","numerics","source","native_operating_point")}
        self.config["baseline"]=project_ip_baseline(self.config["gas_environment"],self.config["baseline"])
        self.config["coordinate_transform"]=functional.read_json(PROJECT/"config/coordinate_transform.json")
        self.config["native_timing"]=derive_native_timing(self.config["baseline"])
        self.config["native_projection"]=native_projection(self.config["baseline"],self.config["numerics"])
        self.field=Path(self.temp.name)/"native"
        self.field.mkdir()
        (self.field/"processor.pa0").write_bytes(b"inert field fixture")
        self.manifest=self.field/"run_manifest.json"
        functional.write_json(self.manifest,dict(inputs={},outputs=[dict(path=str(self.field/"processor.pa0"),sha256="A"*64)]))
        self.config["native_field"]=dict(directory=str(self.field),source_manifest=str(self.manifest))
        for name in ("processor.lua","collision_hs1.lua","gas_field.lua","collision_hs1_gas.lua","native_drive.lua","simion_rf_drive.lua","voltage_waveforms.lua","extraction_force_audit.lua","processor.iob"):
            (self.run/"simion"/name).write_bytes(b"inert frozen control "+name.encode())
        shutil.copyfile(PROJECT.parents[3]/"src/msplatform/adapters/simion/resources/scientific_event_csv.lua",self.run/"simion/scientific_event_csv.lua")
        self.save_config()
        functional.write_json(self.run/"inputs/runtime_profiles.json",functional.read_json(PROJECT/"config/runtime_profiles.json"))
        functional.write_json(self.run/"run_config.json",dict(inputs={}))

    def save_config(self) -> None:
        functional.write_json(self.run/"inputs/resolved_model.json",self.config)

    def test_diagnostic_source_reuses_selected_frozen_identity_without_rehash(self) -> None:
        source = Path(self.temp.name) / "native_field_samples.csv"
        source.write_bytes(b"inert field sample\n")
        partial = self.run / "inputs/partial_batch_replay/field_source.json"
        partial.parent.mkdir(parents=True)
        record = {"path": str(source), "bytes": source.stat().st_size, "sha256": "A" * 64}
        partial.write_text(json.dumps(record), encoding="utf-8-sig")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), source)
        with patch.object(ip_continuation, "file_sha256", side_effect=AssertionError("must reuse source identity")):
            self.assertEqual(ip_continuation.analysis_source_record(self.run, source), record)
        local = self.run / "simion/native_field_samples.csv"
        local.write_bytes(b"local first\n")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), local)
        local.unlink()
        partial.unlink()
        plan = self.run / "inputs/simion_whole_unit_replay_plan.json"
        plan.write_text(json.dumps({"units": [{"terminal_outputs": [record]}]}), encoding="utf-8-sig")
        self.assertEqual(ip_continuation.native_field_sample_path(self.run), source)
        with patch.object(ip_continuation, "file_sha256", side_effect=AssertionError("must reuse plan identity")):
            self.assertEqual(ip_continuation.analysis_source_record(self.run, source), record)
        plan.write_text(json.dumps({"units": [{"terminal_outputs": [record, record]}]}), encoding="utf-8-sig")
        with self.assertRaisesRegex(ValueError, "field sample reference differs"):
            ip_continuation.native_field_sample_path(self.run)
        with self.assertRaisesRegex(ValueError, "diagnostic source is not bound"):
            ip_continuation.analysis_source_record(self.run, source)
    def current_partial_fixture(self, *, incomplete=False):
        """Current FileRecords and genuinely validated synthetic worker rows; no native producer claim."""
        child = self.run
        parent = self.run.parent/"20261203_120000__test__simion__inert-partial-parent"
        shutil.copytree(child, parent)
        self.run = parent
        try:
            for name in ("processor.gem", "runtime.lua", "processor.fly2", "source_states.lua"):
                (parent/"simion"/name).write_text("INERT_CURRENT_INPUT_NO_NATIVE_SOLVE " + name, encoding="utf-8")
            (parent/"simion/native_field_samples.csv").write_text("INERT_FIELD_RECORD_NO_NATIVE_MEASUREMENT\n", encoding="utf-8")
            _, complete = self.planning()
            plan = self.materialize(complete)
            self.populate(plan)
            for batch in plan["batches"]:
                functional.write_json(parent/f"results/native_batch_completion_{batch['index']:04d}.json",
                    dict(schema_version=1, role="ion_processor_native_batch_completion", completed=True,
                         exit_code=0, batch=batch, process_name="INERT_TEST_METADATA_NO_NATIVE_PROCESS"))
            merging.merge_batches(parent, parent/"results/batches.json")
            functional.write_json(parent/"results/simion_execution_batch_plan.json", plan)
            if incomplete:
                (parent/f"results/native_batch_completion_{plan['batches'][-1]['index']:04d}.json").unlink()
            inputs = {path.relative_to(parent).as_posix(): str(path) for path in (parent/"inputs").rglob("*") if path.is_file()}
            inputs.update({path.relative_to(parent).as_posix(): str(path) for path in (parent/"simion").iterdir()
                           if path.is_file() and path.suffix not in {".csv"}})
            functional.write_json(parent/"run_config.json", dict(schema_version=2, run_id=parent.name,
                project="ion_processor", mode="native_electrode_functional", project_root=str(parent), inputs=inputs,
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"},
                    reason="INERT current continuation metadata; no solver or scientific qualification")))
            manifest = publish_fixture_manifest(parent, "failed")
        finally:
            self.run = child
        for name in ("processor.gem", "runtime.lua", "processor.fly2", "source_states.lua"):
            shutil.copyfile(parent/"simion"/name, child/"simion"/name)
        return parent, plan, manifest

    def test_current_partial_entry_failure_and_archive_restore_refuse_overwrite(self) -> None:
        from contextlib import redirect_stderr
        import io
        from msplatform.workflows.ion_processor import functional as remaining
        self.assertFalse((PROJECT.parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists())
        for action in ("prepare-partial-continuation", "restore-partial-batches"):
            with patch.object(sys, "argv", ["old-worker", action, "--run", str(self.run)]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as refused:
                    remaining.main()
                self.assertEqual(refused.exception.code, 2)
        parent, batches, _ = self.current_partial_fixture(incomplete=True)
        parent_before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        selected = continuation_app.prepare_partial_batch_replay(self.run, parent)
        self.assertEqual((selected["reusable_unit_count"], selected["replay_unit_count"]), (len(batches["batches"])-1, 1))
        restored = restore_app.restore_reusable_batches(self.run)
        self.assertEqual(restored["restored_batch_indices"], list(range(1, len(batches["batches"]))))
        self.assertFalse((self.run/f"simion_batch_{batches['batches'][-1]['index']:04d}").exists())
        first = self.run/"simion_batch_0001/events.csv"
        original = first.read_bytes()
        with self.assertRaises(FileExistsError):
            restore_app.restore_reusable_batches(self.run)
        self.assertEqual(first.read_bytes(), original)
        self.assertEqual(parent_before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_frozen_current_partial_and_zero_native_complete_reuse(self) -> None:
        """Verified synthetic records; real frozen CLI/PS with lease/projection stubs."""
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        powershell = shutil.which("pwsh")
        if not powershell:
            self.skipTest("PowerShell 7 needed for real controlled zero-native branch")
        parent, batches, _ = self.current_partial_fixture()
        parent_before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        repo = PROJECT.parents[3]
        code = self.run/"inputs/code"
        freeze_python_package(repo, code, relative_paths=enumerate_python_sources(repo,
            package_roots=("src/msplatform",), provider_root="src/msplatform", resource_suffixes=(".json",)))
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;root=Path(sys.argv[1]);"
            "sys.path[:0]=[str(root/'src'),str(root)];m=sys.argv[2];spec=importlib.util.find_spec(m);"
            "assert spec is None or Path(spec.origin).resolve()==(root/'src'/Path(*m.split('.'))).with_suffix('.py').resolve();"
            "sys.argv=[m,*sys.argv[3:]];runpy.run_module(m,run_name='__main__')")
        def invoke(module, *args):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(code), module,
                "--run", str(self.run), *args], cwd=self.run.parent, capture_output=True,
                text=True, encoding="utf-8", timeout=60)
        current = "msplatform.applications.ip_batch_continuation"
        selected = invoke(current, "--baseline-run", str(parent))
        self.assertEqual(selected.returncode, 0, selected.stderr)
        planned = json.loads(selected.stdout)
        self.assertEqual((planned["reusable_unit_count"], planned["replay_unit_count"]), (len(batches["batches"]), 0))
        # Missing actual frozen entry cannot borrow the active source tree.
        entry = code/"src/msplatform/applications/ip_batch_continuation.py"
        original = entry.read_bytes();entry.unlink()
        missing = invoke(current, "--baseline-run", str(parent))
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("No module named " + current, missing.stderr)
        entry.write_bytes(original)
        reader = code/"src/msplatform/results/ip_continuation.py"
        original = reader.read_bytes();reader.unlink()
        denied = invoke("msplatform.applications.ip_batch_restore")
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("msplatform.results", denied.stderr)
        self.assertTrue((repo/"src/msplatform/results/ip_continuation.py").is_file())
        reader.write_bytes(original)
        restored = invoke("msplatform.applications.ip_batch_restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual(json.loads(restored.stdout)["restored_batch_indices"], list(range(1, len(batches["batches"])+1)))
        driver = self.run.parent/"zero_native_reuse.ps1"
        driver.write_text(r'''param($Support,$Runner,$Code,$Python,$Run,$Parent)
Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'
. $Support
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$null)
$guard=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Protect-IonProcessorContinuationInputs'},$true)
Invoke-Expression $guard.Extent.Text
$branch=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Extent.Text.StartsWith('if($wholeUnitReplay-and$partialReplayCount-eq0)')},$true)
if($null-eq$branch){throw 'actual complete-reuse branch is missing'}
$script:leases=0
function Enter-HostExecutionLease {param($StatePath,$Role,$Stage) if($Stage-ne'postprocess'){throw 'NATIVE_RELAUNCH_FORBIDDEN'};$script:leases++;return @{}}
function Get-RunNativeExecutionContext {param($Package,$Paths,$Tool) return @{projected_paths=@($Code,$Run);environment=@{PYTHONPATH=(@((Join-Path $Code 'src'),$Code)-join[IO.Path]::PathSeparator)}}}
function Invoke-ResourceBudgetedProcess {throw 'NATIVE_RELAUNCH_FORBIDDEN'}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 100|Set-Content -LiteralPath $Path -Encoding utf8}
$pathContext=@{host_resource_state_path=(Join-Path $Run 'unused_host.sqlite3')}
$package=@{result_dir=(Join-Path $Run 'results')}
$wholeUnitReplay=$true
$partialPlan=Get-Content (Join-Path $Run 'inputs/partial_batch_replay/simion_whole_unit_replay_plan.json') -Raw|ConvertFrom-Json
$partialReplayCount=[int]$partialPlan.replay_unit_count
$predecessor=[string]$partialPlan.predecessor.run_dir
if([IO.Path]::GetFullPath($predecessor)-ne[IO.Path]::GetFullPath($Parent)){throw 'plan parent differs from protected source'}
$guards=@{streams=[Collections.Generic.List[object]]::new()}
Protect-IonProcessorContinuationInputs -Predecessor $Parent -Context $guards
try{
 $archive=Join-Path $Parent 'results/merged_worker_csv_batch_0001.zip'
 $denied=$false;try{$writer=[IO.File]::Open($archive,'Open','Write','None');$writer.Dispose()}catch{$denied=$true}
 if(-not$denied){throw 'source archive was writable during actual reuse'}
 Invoke-Expression $branch.Extent.Text
 if(-not$nativeCompleted-or$script:leases-ne1){throw 'complete reuse did not stay in one postprocess-only branch'}
 $usage=Get-Content (Join-Path $Run 'results/simion_batch_resource_usage.json') -Raw|ConvertFrom-Json
 if($usage.execution_wave.process_count-ne0-or$usage.execution_wave.reused_batch_count-ne$partialPlan.reusable_unit_count){throw 'complete reuse launched or lost batches'}
 if(Test-Path (Join-Path $Run 'unused_host.sqlite3')){throw 'software fixture entered managed host state'}
 'CONTROLLED_COMPLETE_REUSE=PASS'
}finally{foreach($stream in $guards.streams){$stream.Dispose()}}
''', encoding="utf-8")
        runner = repo/"src/msplatform/adapters/simion/resources/evaluate_ion_processor.ps1"
        support = repo/"src/msplatform/execution/resources/run_artifact_support.ps1"
        complete = subprocess.run([powershell, "-NoProfile", "-File", str(driver), str(support),
            str(runner), str(code), sys.executable, str(self.run), str(parent)], cwd=self.run.parent,
            capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(complete.returncode, 0, complete.stdout + complete.stderr)
        self.assertIn("NATIVE_STARTS=0", complete.stdout)
        self.assertIn("CONTROLLED_COMPLETE_REUSE=PASS", complete.stdout)
        self.assertEqual([int(row["particle_id"]) for row in batch_csv.read_native_particle_csv(self.run/"simion/events.csv")[1]
                          if row["event"] == "terminal"], list(range(1, 101)))
        self.assertEqual(parent_before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_partial_replay_restores_raw_and_archived_workers_and_replays_missing(self) -> None:
        parent = Path(self.temp.name)/"parent"
        for name in ("inputs", "results", "logs", "simion_batch_0001", "simion_batch_0002", "simion_batch_0003"):
            (parent/name).mkdir(parents=True)
        batches = [dict(index=i, particle_id_min=(i-1)*2+1, particle_id_max=i*2, count=2,
                        simion_particle_id_offset=(i-1)*2) for i in (1, 2, 3)]
        functional.write_json(parent/"results/simion_execution_batch_plan.json", dict(particle_count=6, batches=batches))
        config = dict(source=dict(particle_count=6))
        functional.write_json(parent/"inputs/resolved_model.json", dict(native_field=dict(directory="fixture")))
        (parent/"simion").mkdir()
        (parent/"simion/native_field_samples.csv").write_text("field fixture\n", encoding="utf-8")
        names = ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv")
        for batch in batches:
            index = batch["index"]
            folder = f"simion_batch_{index:04d}"
            functional.write_json(parent/folder/"batch_input.json", dict(batch=batch, source_global_ids=[index*2-1, index*2]))
            (self.run/folder).mkdir()
            functional.write_json(self.run/folder/"batch_input.json", dict(batch=batch, source_global_ids=[index*2-1, index*2]))
            if index == 3:
                continue
            functional.write_json(parent/f"results/native_batch_completion_{index:04d}.json",
                                  dict(role="ion_processor_native_batch_completion", completed=True, exit_code=0, batch=batch))
            (parent/f"logs/flight_batch_{index:04d}.log").write_text("ION_PROCESSOR_END\nstatus,Fly completed. 2 splats, 2.19 seconds\n", encoding="utf-8")
            for name in (*names, "collision_rng_seeds.csv", "hs1_bound_parameters.csv"):
                (parent/folder/name).write_text(f"fixture {index} {name}\n", encoding="utf-8")
        folder = "simion_batch_0002"
        prefix = "results/merged_worker_csv_batch_0002"
        archive = parent/(prefix+".zip")
        sources = []
        with zipfile.ZipFile(archive, "w") as bundle:
            for name in names:
                path = parent/folder/name
                record = _canonical_retention.file_record(path)
                record["path"] = f"{folder}/{name}"
                sources.append(record)
                bundle.write(path, record["path"])
                path.unlink()
        archive_plan = parent/(prefix+"_archive_plan.json")
        functional.write_json(archive_plan, dict(role="ion_processor_worker_csv_archive_plan", status="verified",
            source_files=sources, archive=dict(path=prefix+".zip")))
        functional.write_json(parent/(prefix+"_archive_receipt.json"), dict(role="ion_processor_worker_csv_archive_receipt",
            status="complete", plan_sha256=file_sha256(archive_plan), removed_files=[row["path"] for row in sources]))
        functional.write_json(parent/"run_config.json", dict(run_id=parent.name))
        records = [_canonical_retention.file_record(path) for path in parent.rglob("*") if path.is_file() and path.name != "run_config.json"]
        manifest = dict(run_config=_canonical_retention.file_record(parent/"run_config.json"), inputs={}, outputs=records)
        functional.write_json(parent/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT,
            mode="native_electrode_functional", run_id=parent.name, status="failed", **manifest))
        before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        with patch.object(continuation_app, "continuation_ancestry", return_value=[parent]), patch.object(continuation_app, "validate_continuation_science", return_value=(manifest, config)):
            plan = continuation_app.prepare_partial_batch_replay(self.run, parent)
        self.assertEqual([row["action"] for row in plan["units"]], ["reuse", "reuse", "replay"])
        with patch.object(restore_app, "frozen_release_states", return_value=[dict(particle_id=i) for i in range(1, 7)]):
            result = restore_app.restore_reusable_batches(self.run)
        self.assertEqual(result["restored_batch_indices"], [1, 2])
        self.assertEqual((self.run/folder/"events.csv").read_text(), "fixture 2 events.csv\n")
        self.assertFalse((self.run/"simion_batch_0001/events.csv").exists())
        self.assertFalse((self.run/"simion_batch_0003/events.csv").exists())
        self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})
        # If this child also fails, the next run follows its bound prior plan;
        # already reused units remain at the original owner instead of re-flying.
        functional.write_json(self.run/"results/simion_execution_batch_plan.json", dict(particle_count=6, batches=batches))
        config_record = functional.read_json(self.run/"run_config.json")
        inputs = {key: _canonical_retention.file_record(Path(value)) for key, value in config_record["inputs"].items()}
        outputs = [_canonical_retention.file_record(path) for path in self.run.rglob("*")
                   if path.is_file() and path.name not in {"run_manifest.json", "run_config.json"}]
        child_manifest = dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT, mode="native_electrode_functional",
            run_id=self.run.name, status="failed", run_config=_canonical_retention.file_record(self.run/"run_config.json"),
            inputs=inputs, outputs=outputs)
        functional.write_json(self.run/"run_manifest.json", child_manifest)
        grandchild = Path(self.temp.name)/"grandchild"
        for name in ("inputs", "results", "logs", "simion"):
            (grandchild/name).mkdir(parents=True)
        functional.write_json(grandchild/"run_config.json", dict(inputs={}, parameters={}))
        with patch.object(continuation_app, "validate_continuation_science", return_value=(child_manifest, config)):
            resumed = continuation_app.prepare_partial_batch_replay(grandchild, self.run)
        self.assertEqual([row["action"] for row in resumed["units"]], ["reuse", "reuse", "replay"])
        self.assertEqual(ip_continuation.reusable_batch_source(resumed["units"][0]), parent)
        (parent/"simion_batch_0001/events.csv").unlink()
        missing_child = Path(self.temp.name)/"missing-child"
        for name in ("inputs", "results", "logs", "simion"):
            (missing_child/name).mkdir(parents=True)
        functional.write_json(missing_child/"run_config.json", dict(inputs={}, parameters={}))
        with patch.object(continuation_app, "continuation_ancestry", return_value=[parent]), patch.object(continuation_app, "validate_continuation_science", return_value=(manifest, config)):
            missing = continuation_app.prepare_partial_batch_replay(missing_child, parent)
        self.assertEqual([row["action"] for row in missing["units"]], ["replay", "reuse", "replay"])

    def test_historical_completed_population_reads_preserve_ancestry_without_native_producer(self) -> None:
        # Inert fixture: the predecessor's exact merge and terminal facts are
        # verified by the real continuation planner, not a simulated solver.
        prior = Path(self.temp.name) / "20261029_120000__test__simion__parent"
        for name in ("inputs", "simion", "results", "logs"):
            (prior / name).mkdir(parents=True)
        for name in ("processor.gem", "runtime.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua",
                     "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua",
                     "processor.fly2", "source_states.lua"):
            (self.run / "simion" / name).write_text("fixture " + name, encoding="utf-8")
            (prior / "simion" / name).write_bytes((self.run / "simion" / name).read_bytes())
        functional.write_json(prior / "inputs/resolved_model.json", self.config)
        functional.write_json(prior / "inputs/runtime_profiles.json", functional.read_json(self.run / "inputs/runtime_profiles.json"))
        functional.write_json(prior / "run_config.json", dict(run_id=prior.name, mode="native_electrode_functional"))
        functional.write_json(self.run / "run_config.json", dict(inputs={}, parameters={}))
        plan = dict(particle_count=100, batches=[dict(index=1, count=100, particle_id_min=1,
            particle_id_max=100, simion_particle_id_offset=0)])
        functional.write_json(prior / "results/simion_execution_batch_plan.json", plan)
        functional.write_json(prior / "results/batch_merge_receipt.json", dict(role="ion_processor_batch_merge", all_ids_closed=True, particle_count=100, batch_count=1))
        functional.write_json(prior / "results/batch_input_validation_receipt.json", dict(role="ion_processor_batch_input_validation", status="validated_before_sample_merge", particle_count=100))
        functional.write_json(prior / "results/simion_batch_resource_usage.json", dict(role="fixture"))
        (prior / "logs/flight.log").write_text("BATCH_LOG index=1 offset=0\nION_PROCESSOR_END\nstatus,Fly completed. 100 splats, 2.19 seconds\n", encoding="utf-8")
        for name in ("events.csv", "samples.csv", "collision_rng_seeds.csv", "hs1_bound_parameters.csv", "extraction_steps.csv", "extraction_impulses.csv", "native_field_samples.csv"):
            (prior / "simion" / name).write_text("inert fixture\n", encoding="utf-8")
        files = [path for path in prior.rglob("*") if path.is_file() and path.name != "run_config.json"]
        manifest = dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT, mode="native_electrode_functional",
            run_id=prior.name, status="failed", run_config=_canonical_retention.file_record(prior / "run_config.json"),
            inputs={}, outputs=[_canonical_retention.file_record(path) for path in files])
        functional.write_json(prior / "run_manifest.json", manifest)
        before = {path: path.read_bytes() for path in prior.rglob("*") if path.is_file()}
        # Fixed historical records, not an executable retired producer.
        def recorded_plan(child, direct):
            plan=dict(role="simion_whole_unit_replay_plan",status="ready",reusable_unit_count=1,replay_unit_count=0,
                predecessor=dict(run_dir=str(prior),manifest_sha256=file_sha256(prior/"run_manifest.json")),
                units=[dict(key="complete_population",action="reuse",terminal_outputs=[
                    _canonical_retention.file_record(prior/"simion/events.csv"),
                    _canonical_retention.file_record(prior/"simion/native_field_samples.csv")])])
            plan_path=child/"inputs/simion_whole_unit_replay_plan.json"
            functional.write_json(plan_path,plan)
            config=dict(inputs={},parameters=dict(continuation_predecessor=str(direct)))
            functional.write_json(child/"run_config.json",config)
            inputs={"continuation_plan":_canonical_retention.file_record(plan_path),
                "continuation_predecessor_manifest":_canonical_retention.file_record(direct/"run_manifest.json")}
            if direct!=prior:inputs["continuation_origin_manifest"]=_canonical_retention.file_record(prior/"run_manifest.json")
            manifest=dict(schema_version=2,role="simulation_run_manifest",project=functional.PROJECT,mode="native_electrode_functional",
                run_id=child.name,status="failed",run_config=_canonical_retention.file_record(child/"run_config.json"),inputs=inputs,outputs=[])
            functional.write_json(child/"run_manifest.json",manifest)
            return manifest
        child_manifest=recorded_plan(self.run,prior)
        self.assertEqual(ip_continuation.native_data_directory(self.run),prior/"simion")
        self.assertEqual(ip_continuation.continuation_ancestry(self.run),[self.run,prior])
        grandchild=Path(self.temp.name)/"grandchild";(grandchild/"inputs").mkdir(parents=True)
        recorded_plan(grandchild,self.run)
        self.assertEqual(ip_continuation.native_data_directory(grandchild),prior/"simion")
        self.assertEqual(ip_continuation.continuation_ancestry(grandchild),[grandchild,self.run,prior])
        self.assertEqual(before,{path:path.read_bytes() for path in prior.rglob("*") if path.is_file()})
        child_manifest["inputs"]["continuation_predecessor_manifest"]["sha256"]="0"*64
        functional.write_json(self.run/"run_manifest.json",child_manifest)
        with self.assertRaisesRegex(ValueError,"not bound"):
            ip_continuation.continuation_ancestry(self.run)
        event=prior/"simion/events.csv";event.write_text("tampered",encoding="utf-8")
        record=ip_continuation.analysis_source_record(grandchild,event)
        with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
            manifest_records.verify_record("historical diagnostic",record)

    def test_private_batch_entries_do_not_forward_old_actions_or_grant_launch(self) -> None:
        from contextlib import redirect_stdout, redirect_stderr
        import io
        from msplatform.execution.run_session import RunSession
        from msplatform.workflows.ion_processor import functional as remaining
        for name in ("prepare_request", "dispatch_request_for_field", "merge_batches", "_archive_merged_worker_csv", "_partial_unit_source"):
            self.assertFalse((PROJECT.parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists(), name)
        for action in ("prepare-dispatch", "merge-batches"):
            with patch.object(sys, "argv", ["old-worker", action, "--run", str(self.run)]), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as refused:
                    remaining.main()
                self.assertEqual(refused.exception.code, 2)
        for module, name, extra in ((dispatch, "prepare_request", []),
                                    (merging, "merge_batches", ["--batch-plan", str(self.run/"results/unused.json")])):
            with patch.object(module, name) as operation, redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as refused:
                    module.main(["--run", str(self.run), *extra, "--launch"])
                self.assertEqual(refused.exception.code, 2)
                operation.assert_not_called()
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert unflown new controller")
        self.save_config()
        output = io.StringIO()
        with patch.object(RunSession, "run_process", side_effect=AssertionError("prepare must not grant launch")), \
                patch.object(subprocess, "Popen", side_effect=AssertionError("prepare must not start a child")), redirect_stdout(output):
            dispatch.main(["--run", str(self.run)])
        self.assertEqual(json.loads(output.getvalue())["particle_count"], 100)
        prepared = functional.read_json(self.run/"inputs/batch_iob_preparation.json")
        self.assertTrue(prepared["requires_vendor_templates"])
        self.assertFalse(list(self.run.glob("simion_batch_*/processor.iob")))
        self.assertFalse((self.run/"logs/flight.log").exists())

    def test_frozen_private_dispatch_and_merge_deny_live_fallback(self) -> None:
        from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
        repo = PROJECT.parents[3]
        code_root = self.run.parent/"detached-code"
        selected = enumerate_python_sources(repo, package_roots=("src/msplatform",),
            provider_root="src/msplatform", resource_suffixes=(".json",))
        freeze_python_package(repo, code_root, relative_paths=selected)
        bootstrap = (
            "import sys,runpy,importlib.util;from pathlib import Path;"
            "root=Path(sys.argv[1]);sys.path[:0]=[str(root/'src'),str(root)];"
            "module=sys.argv[2];spec=importlib.util.find_spec(module);"
            "assert spec is None or Path(spec.origin).resolve()==(root/'src'/Path(*module.split('.'))).with_suffix('.py').resolve();"
            "sys.argv=[module,*sys.argv[3:]];runpy.run_module(module,run_name='__main__')")
        def invoke(module, *args):
            return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                str(code_root), module, "--run", str(self.run), *args], cwd=self.run.parent,
                capture_output=True, text=True, encoding="utf-8", timeout=60)
        current = "msplatform.applications.ip_batch_dispatch"
        projected = invoke(current)
        self.assertEqual(projected.returncode, 0, projected.stderr)
        self.assertEqual(json.loads(projected.stdout)["particle_count"], 100)
        entry = code_root/"src/msplatform/applications/ip_batch_dispatch.py"
        original = entry.read_bytes();entry.unlink()
        missing = invoke(current)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("No module named " + current, missing.stderr)
        self.assertTrue((repo/"src/msplatform/applications/ip_batch_dispatch.py").is_file())
        entry.write_bytes(original)
        _, complete = self.planning();plan = self.materialize(complete);self.populate(plan)
        current = "msplatform.applications.ip_batch_merge"
        measured = invoke(current, "--batch-plan", str(self.run/"results/batches.json"))
        self.assertEqual(measured.returncode, 0, measured.stderr)
        self.assertEqual(json.loads(measured.stdout)["particle_count"], 100)
        self.assertEqual([int(row["particle_id"]) for row in batch_csv.read_native_particle_csv(self.run/"simion/events.csv")[1]
                          if row["event"] == "terminal"], list(range(1, 101)))
        checker = code_root/"src/msplatform/analysis/ip_batch_observations.py"
        checker.unlink()
        denied = invoke(current, "--batch-plan", str(self.run/"results/batches.json"))
        self.assertNotEqual(denied.returncode, 0)
        self.assertIn("ModuleNotFoundError", denied.stderr)
        self.assertIn("msplatform.analysis.ip_batch_observations", denied.stderr)
        self.assertNotIn("FileNotFoundError", denied.stderr)
        self.assertTrue((repo/"src/msplatform/analysis/ip_batch_observations.py").is_file())

    def test_scientific_dispatch_identity_precedes_iob_materialization(self) -> None:
        processor = self.run / "simion/processor.lua"
        frozen_runtime = self.run / "simion/runtime.lua"
        frozen_runtime.write_bytes(processor.read_bytes())
        retain = ip_frozen_runtime.read_frozen_runtime_profile(self.run)["retain_batch_trajectories"]
        before = set(self.run.rglob("*"))
        early = dispatch.dispatch_request_for_field(
            self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
        )
        self.assertEqual(before, set(self.run.rglob("*")))
        self.assertEqual(early, dispatch.prepare_request(self.run))
        frozen_runtime.write_bytes(b"different frozen program")
        changed = dispatch.dispatch_request_for_field(
            self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
        )
        self.assertNotEqual(early["case_input_sha256"], changed["case_input_sha256"])
        frozen_runtime.write_bytes(processor.read_bytes())
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            path = self.run / "simion" / name
            original = path.read_bytes()
            try:
                path.write_bytes(original + b" changed")
                altered = dispatch.dispatch_request_for_field(
                    self.run, self.config, "A" * 64, retain, processor_program=frozen_runtime
                )
                self.assertNotEqual(early["case_input_sha256"], altered["case_input_sha256"])
            finally:
                path.write_bytes(original)

    def test_missing_gas_worker_source_refuses_dispatch(self) -> None:
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            path = self.run / "simion" / name
            original = path.read_bytes()
            try:
                path.unlink()
                with self.subTest(name=name), self.assertRaises(FileNotFoundError):
                    dispatch.dispatch_request_for_field(
                        self.run, self.config, "A" * 64, False,
                        processor_program=self.run / "simion/processor.lua")
            finally:
                path.write_bytes(original)
    def test_frozen_reader_owners_have_no_old_entry_and_archive_checks_are_read_only(self) -> None:
        import hashlib
        self.assertFalse((PROJECT.parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists())
        self.assertFalse((PROJECT.parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists())
        archive = self.run / "results/standalone_worker.zip"
        payloads = {"worker/events.csv": b"exact-events\n", "worker/samples.csv": b"exact-samples\n"}
        records = [dict(path=name, bytes=len(data), sha256=hashlib.sha256(data).hexdigest().upper())
                   for name, data in payloads.items()]
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as bundle:
            for name, data in payloads.items():
                bundle.writestr(name, data)
        original = archive.read_bytes()
        ip_continuation.verify_worker_csv_archive(archive, records)
        self.assertEqual(archive.read_bytes(), original)
        for bad in (list(reversed(records)), [dict(records[0], bytes=0), records[1]],
                    [dict(records[0], sha256="0" * 64), records[1]]):
            with self.subTest(records=bad), self.assertRaisesRegex(ValueError, "archive .* differs"):
                ip_continuation.verify_worker_csv_archive(archive, bad)
            self.assertEqual(archive.read_bytes(), original)
        # A ZIP that still has the same inventory must reject its damaged CRC.
        damaged = bytearray(original)
        damaged[original.index(payloads["worker/events.csv"])] ^= 1
        archive.write_bytes(damaged)
        with self.assertRaisesRegex(ValueError, "inventory or CRC differs"):
            ip_continuation.verify_worker_csv_archive(archive, records)
        self.assertEqual(archive.read_bytes(), damaged)

    def test_frozen_runtime_rejects_duplicate_authority_keys(self) -> None:
        from msplatform.results.ip_frozen_runtime import read_frozen_runtime_profile

        current = self.run / "inputs/runtime_profiles.json"
        original = current.read_text(encoding="utf-8")
        invalid = original.replace('"schema_version": 1', '"schema_version": 2, "schema_version": 1', 1)
        self.assertNotEqual(invalid, original)
        current.write_text(invalid, encoding="utf-8")
        payload = current.read_bytes()
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            read_frozen_runtime_profile(self.run)
        self.assertEqual(current.read_bytes(), payload)

    def test_runtime_budget_identity_is_explicit_and_legacy_is_replay_only(self) -> None:
        current = self.run / "inputs/runtime_profiles.json"
        registry = functional.read_json(current)
        expected = registry["profiles"][0]
        self.assertEqual(ip_frozen_runtime.read_frozen_runtime_profile(self.run), expected)
        legacy = self.run / "inputs/execution_profiles.json"
        registry["role"] = "ion_processor_execution_profiles"
        functional.write_json(legacy, registry)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            ip_frozen_runtime.read_frozen_runtime_profile(self.run, allow_legacy=True)
        current.unlink()
        with self.assertRaises(FileNotFoundError):
            ip_frozen_runtime.read_frozen_runtime_profile(self.run)
        original = legacy.read_bytes()
        self.assertEqual(ip_frozen_runtime.read_frozen_runtime_profile(self.run, allow_legacy=True), expected)
        self.assertEqual(legacy.read_bytes(), original)
        registry["role"] = "project_execution_profiles"
        functional.write_json(legacy, registry)
        with self.assertRaisesRegex(ValueError, "identity differs"):
            ip_frozen_runtime.read_frozen_runtime_profile(self.run, allow_legacy=True)

    def publishable_config(self) -> None:
        functional.write_json(self.run/"run_config.json", dict(
            schema_version=2, run_id="20261017_120000__test__simion__manifest-fixture",
            project=functional.PROJECT, mode="native_electrode_functional",
            project_root=str(self.run),
            inputs=dict(model="inputs/resolved_model.json", runtime=str(self.run/"simion/processor.lua")),
            artifact_retention=dict(policy_version=1, **{"class":"solver_review"}, reason="Inert native output fixture")))

    def verify_published_manifest(self) -> None:
        with patch.object(sys, "argv", ["verifier", str(self.run/"run_manifest.json")]):
            _canonical_manifest_verification.main(retention_api=_manifest_retention_api)

    def test_frozen_inputs_are_read_once_per_publication_stage_and_generated_assets_remain_outputs(self) -> None:
        self.publishable_config()
        field = self.run/"simion/processor.pa0"
        field.write_bytes(b"inert generated native field")
        checkpoint = self.run/"results/native_field_preparation.json"
        checkpoint.write_text('{"status":"prepared"}', encoding="utf-8")
        runtime = (self.run/"simion/processor.lua").resolve()
        with patch.object(manifest_records, "file_sha256", wraps=file_sha256) as reader:
            manifest = publish_fixture_manifest(self.run,"success")
            self.assertEqual(sum(Path(call.args[0]).resolve()==runtime for call in reader.call_args_list),1)
            reader.reset_mock()
            self.verify_published_manifest()
            self.assertEqual(sum(Path(call.args[0]).resolve()==runtime for call in reader.call_args_list),1)
        inputs = {Path(record["path"]).resolve() for record in manifest["inputs"].values()}
        outputs = {Path(record["path"]).resolve():record for record in manifest["outputs"]}
        self.assertFalse(inputs & outputs.keys())
        self.assertIn((self.run/"inputs/resolved_model.json").resolve(), inputs)
        self.assertEqual(outputs[field.resolve()]["retention_role"],"solver_native_binary")
        self.assertIn(checkpoint.resolve(), outputs)

    def test_input_tampering_fails_full_verifier_without_duplicate_output(self) -> None:
        self.publishable_config()
        publish_fixture_manifest(self.run,"success")
        runtime = self.run/"simion/processor.lua"
        payload = runtime.read_bytes()
        runtime.write_bytes(payload[:-1]+b"!")
        with self.assertRaisesRegex(AssertionError,"SHA-256 changed"):
            self.verify_published_manifest()

    def test_many_worker_outputs_use_public_manifest_api_without_argv(self) -> None:
        self.publishable_config()
        for index in range(300):
            path=self.run/"results"/("worker_"+str(index)+"_"+"x"*90+".csv")
            path.write_text("particle_id\n1\n",encoding="utf-8")
        (self.run/"run_manifest.json").write_text("{}",encoding="utf-8")
        (self.run/"results/.private").write_text("private",encoding="utf-8")
        manifest = publish_fixture_manifest(self.run,"failed")
        outputs = [Path(record["path"]) for record in manifest["outputs"]]
        self.assertEqual(len([path for path in outputs if path.name.startswith("worker_")]),300)
        self.assertGreater(sum(len(str(path)) for path in outputs),32767)
        self.assertFalse(any(path.name in {"run_manifest.json","run_config.json",".private"} for path in outputs))
        with patch.object(sys,"argv",["verifier",str(self.run/"run_manifest.json"),"--require-status","failed"]):
            _canonical_manifest_verification.main(retention_api=_manifest_retention_api)

    def test_guarded_new_controller_identity_avoids_hash_and_rejects_external_override(self) -> None:
        external = self.run / "inputs/resolved_model.json"
        record = dict(path=str((self.field/"processor.pa0").resolve()), bytes=(self.field/"processor.pa0").stat().st_size, sha256="A"*64)
        with self.assertRaisesRegex(ValueError, "external published"):
            dispatch.prepare_request(self.run, record)
        self.config["native_field"].pop("source_manifest")
        target = self.run/"simion/processor.pa0"
        target.write_bytes(b"stopped new family")
        self.config["native_field"]["directory"] = str(target.parent)
        functional.write_json(external, self.config)
        record = dict(path=str(target.resolve()), bytes=target.stat().st_size, sha256=file_sha256(target))
        def guarded_hash(path):
            if Path(path).resolve() == target.resolve():
                raise AssertionError("duplicate PA hash")
            return file_sha256(path)
        with patch.object(dispatch, "file_sha256", side_effect=guarded_hash):
            result = dispatch.prepare_request(self.run, record)
        self.assertEqual(result["particle_count"], self.config["source"]["particle_count"])
        for invalid in (dict(record, path=str(self.field/"processor.pa0")), dict(record, bytes=0), dict(record, sha256="invalid")):
            with self.assertRaisesRegex(ValueError, "guarded native controller"):
                dispatch.prepare_request(self.run, invalid)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_initial_observation_prepare_dispatch_transports_live_guard_identity_without_duplicate_reads(self) -> None:
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        functional.write_json(self.run/"inputs/resolved_model.json", self.config)
        suffixes = ["#", "0", "-surf", *map(str, self.config["native_projection"]["electrode_ids"])]
        for suffix in suffixes:
            (self.run/"simion"/("processor.pa"+suffix)).write_bytes(("stopped "+suffix).encode())
        runner = PROJECT.parents[3]/"src/msplatform/adapters/simion/resources/evaluate_ion_processor.ps1"
        source = runner.read_text(encoding="utf-8")
        start = source.index("  $resolvedModel=Get-Content (Join-Path $run 'inputs/resolved_model.json')")
        block = source[start:source.index("  $iobPreparation=", start)]
        script = self.run/"guard_projection.ps1"
        script.write_text(r"""param($Repo,$Runner,$Run,$Python)
Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$null)
foreach($name in @('Enter-IonProcessorNativeFlightGuards','Complete-IonProcessorNativeFlightGuards')){
 $node=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true)
 Invoke-Expression $node.Extent.Text
}
$original=${function:Get-ImmutablePaSourceVerificationSha256};$script:reads=0
function Get-ImmutablePaSourceVerificationSha256 {param($Stream,$Length) $script:reads++;& $original -Stream $Stream -Length $Length}
function Invoke-PreparedPython {
 param($Arguments)
 foreach($record in $nativeFlightGuardContext.records){if(-not$record.stream.CanRead){throw 'prepare lost live guard'}}
 if($Arguments-notcontains'--native-pa0-record'){throw 'initial observation prepare omitted guarded identity'}
 & $Python @Arguments|Out-Host
 if($LASTEXITCODE-ne0){throw 'actual prepare CLI failed'}
}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 20|Set-Content $Path}
""" + block + r"""
$count=$nativeFlightGuardContext.records.Count
if($script:reads-ne$count){throw 'native family read more than once before dispatch'}
Complete-IonProcessorNativeFlightGuards -Context $nativeFlightGuardContext -VerificationPath (Join-Path $Run 'verification.json')
if($script:reads-ne$count-or$global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'close reread or leaked protection'}
'FORMAL_GUARDED_IDENTITY=PASS'
""", encoding="utf-8")
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script), str(PROJECT.parents[3]),
            str(runner), str(self.run), sys.executable], cwd=PROJECT.parents[3], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=30,
            env={**os.environ,"PYTHONPATH":os.pathsep.join(python_import_roots(PROJECT.parents[3])),"PYTHONNOUSERSITE":"1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("FORMAL_GUARDED_IDENTITY=PASS", result.stdout)

    def planning(self) -> tuple[dict,dict]:
        request=dispatch.prepare_request(self.run)
        initial=plan_simion_dispatch(request,[],available_memory_bytes=24*1024**3,total_physical_memory_bytes=48*1024**3)
        complete=plan_adaptive_followup(initial,3*1024**3,observed_cpu_percent=10,available_memory_bytes=20*1024**3,total_physical_memory_bytes=48*1024**3)
        return initial,complete

    def materialize(self,dispatch: dict) -> dict:
        plan=batch_plan_from_dispatch(dispatch)
        functional.write_json(self.run/"results/batches.json",plan)
        materialize_batches(self.run,self.run/"results/batches.json")
        return plan

    def test_materialization_integer_admission_and_old_entry_refuse_before_native_writer(self) -> None:
        from contextlib import redirect_stderr
        import io
        from msplatform.applications import ip_batch_materialization as application
        from msplatform.workflows.ion_processor import functional as remaining
        self.assertFalse((PROJECT.parents[3]/"src/msplatform/backends/simion/ip_batching.py").exists())
        initial, _ = self.planning()
        plan = batch_plan_from_dispatch(initial)
        plan_path = self.run / "results/invalid_materialization.json"
        original = (self.run / "run_config.json").read_bytes()
        invalid = []
        for field in ("index", "particle_id_min", "particle_id_max", "count", "simion_particle_id_offset"):
            for value in (True, 1.0, "1"):
                changed = copy.deepcopy(plan)
                changed["batches"][0][field] = value
                invalid.append((field, value, changed))
        for field, value in (("index", 0), ("simion_particle_id_offset", 1), ("particle_id_min", 0)):
            changed = copy.deepcopy(plan)
            changed["batches"][0][field] = value
            invalid.append((field, value, changed))
        invalid.append(("particle_count", 99, dict(plan, particle_count=99)))
        with patch.object(application, "materialize_native_batch_inputs") as native:
            for field, value, changed in invalid:
                functional.write_json(plan_path, changed)
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    application.materialize_batches(self.run, plan_path)
                native.assert_not_called()
                self.assertEqual((self.run / "run_config.json").read_bytes(), original)
        self.assertFalse(list(self.run.glob("simion_batch_*")))
        with patch.object(sys, "argv", ["old-worker", "materialize-batches", "--run", str(self.run)]), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as refused:
                remaining.main()
            self.assertEqual(refused.exception.code, 2)
        with patch.object(application, "materialize_batches", return_value={"workers": []}) as materialize:
            application.main(["--run", str(self.run), "--batch-plan", str(plan_path)])
            materialize.assert_called_once_with(self.run, plan_path)

    def test_public_initial_observation_replan_retains_live_first_inputs(self) -> None:
        initial,complete=self.planning()
        self.assertEqual(initial["waves"][0]["batches"][0]["count"],10)
        self.assertEqual(initial["estimation"]["observation_seconds"],45)
        self.materialize(initial)
        first=self.run/"simion_batch_0001"
        before=(first/"frozen_config.lua").read_bytes()
        (first/"events.csv").write_text("live worker sentinel",encoding="utf-8")
        plan=self.materialize(complete)
        self.assertEqual((first/"events.csv").read_text(),"live worker sentinel")
        self.assertEqual((first/"frozen_config.lua").read_bytes(),before)
        self.assertEqual(plan["batches"][0],initial["waves"][0]["batches"][0])
        for batch in plan["batches"]:
            folder=self.run/f"simion_batch_{batch['index']:04d}"
            self.assertEqual((folder/"processor.iob").read_bytes(),(self.run/"simion/processor.iob").read_bytes())
            relative=os.path.relpath(self.field/"processor.pa0",self.run/"simion")
            self.assertEqual((folder/relative).resolve(),(self.field/"processor.pa0").resolve())
            receipt=functional.read_json(folder/"batch_input.json")
            self.assertEqual(receipt["source_global_ids"],list(range(batch["particle_id_min"],batch["particle_id_max"]+1)))
            self.assertIn('[1]={t=0', (folder/"source_states.lua").read_text())
        changed=copy.deepcopy(plan);changed["batches"][0]["count"]+=1
        functional.write_json(self.run/"results/changed.json",changed)
        with self.assertRaises(ValueError):materialize_batches(self.run,self.run/"results/changed.json")

    def test_resource_identity_separates_source_and_coordinate_contract(self) -> None:
        initial=dispatch.prepare_request(self.run)["case_input_sha256"]
        self.config["source"]["species"]["mass_amu"]+=1
        self.save_config()
        changed=dispatch.prepare_request(self.run)["case_input_sha256"]
        self.assertNotEqual(initial,changed)
        self.config["coordinate_transform"]["translation_mm"][2]+=0.1
        self.save_config()
        self.assertNotEqual(changed,dispatch.prepare_request(self.run)["case_input_sha256"])
        before = dispatch.prepare_request(self.run)["case_input_sha256"]
        self.config["native_timing"]["primary_quench_us"] += .001
        self.save_config()
        self.assertNotEqual(before, dispatch.prepare_request(self.run)["case_input_sha256"])

    def test_trajectory_output_policy_is_frozen_in_worker_and_resource_identity(self) -> None:
        initial, _ = self.planning()
        before=dispatch.prepare_request(self.run)
        self.materialize(initial)
        self.assertEqual((self.run/"simion_batch_0001/voltage_waveforms.lua").read_bytes(),
                         (self.run/"simion/voltage_waveforms.lua").read_bytes())
        text=(self.run/"simion_batch_0001/frozen_config.lua").read_text()
        self.assertIn('["retain_trajectories"]=false', text)
        self.assertIn('["native_timing"]='+lua_literal(self.config["native_timing"]),text)
        profile=functional.read_json(self.run/"inputs/runtime_profiles.json")
        profile["profiles"][0]["retain_batch_trajectories"]=True
        functional.write_json(self.run/"inputs/runtime_profiles.json",profile)
        after=dispatch.prepare_request(self.run)
        self.assertNotEqual(before["case_input_sha256"],after["case_input_sha256"])
        self.assertNotEqual(before["field_loading_policy_id"],after["field_loading_policy_id"])

    def test_waveform_dependency_is_part_of_whole_unit_identity(self) -> None:
        before = dispatch.prepare_request(self.run)["case_input_sha256"]
        (self.run/"simion/voltage_waveforms.lua").write_bytes(b"changed frozen arithmetic")
        self.assertNotEqual(before, dispatch.prepare_request(self.run)["case_input_sha256"])

    def test_generated_template_lua_projects_actual_load_save_and_preserves_canonical_receipt(self) -> None:
        lua=Path(os.environ.get('SIMION_LUA_EXE') or shutil.which('lua') or shutil.which('lua5.1') or 'C:/Program Files/SIMION-2020/lua.exe')
        if not lua.is_file():self.skipTest('Standalone Lua interpreter unavailable')
        self.config['native_field']=dict(directory=str(self.run/'simion'),source_manifest=None)
        (self.run/'simion/processor.pa0').write_bytes(b'inert not PA')
        self.save_config();dispatch.prepare_request(self.run)
        helper=resource_path('native_run_path.lua')
        shutil.copyfile(helper,self.run/'simion/native_run_path.lua')
        target=self.run.parent/'execution'
        harness=self.run/'template_probe.lua'
        script_path=(self.run/'simion/build_batch_iobs.lua').as_posix()
        field=(target/'simion/processor.pa0').as_posix()
        harness.write_text('local expected='+json.dumps(field)+"\nlocal saved={}\nsimion={wb={instances={{pa={path=expected}}}}}\n"
          +"function simion.wb:load(path) assert(path:gsub(string.char(92),'/')=="+json.dumps((target/'simion/processor.iob').as_posix())+") end\n"
          +"function simion.wb:save(path) assert(path:gsub(string.char(92),'/'):find("+json.dumps(target.as_posix())+",1,true)==1);saved[#saved+1]=path end\n"
          +'dofile('+json.dumps(script_path)+")\nassert(#saved==100)\nprint('TEMPLATE_PROJECTION=PASS')\n",encoding='utf-8',newline='\n')
        result=subprocess.run([str(lua),str(harness)],cwd=self.run,env={**os.environ,'MASS_SPECTROMETRY_RUN_DIRECTORY':str(self.run),
          'MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY':str(target)},capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('TEMPLATE_PROJECTION=PASS',result.stdout)
        receipt=functional.read_json(self.run/'inputs/batch_iob_preparation.json')
        self.assertEqual(receipt['native_pa0_record']['path'],str((self.run/'simion/processor.pa0').resolve()))

    def test_local_native_field_requires_preflight_vendor_templates(self) -> None:
        self.config["native_field"]=dict(directory=str(self.run/"simion"),source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert local field")
        self.save_config()
        request=dispatch.prepare_request(self.run)
        meta=functional.read_json(self.run/"inputs/batch_iob_preparation.json")
        self.assertTrue(meta["requires_vendor_templates"])
        self.assertEqual(meta["template_count"],100)
        script=(self.run/"simion/build_batch_iobs.lua").read_text()
        self.assertEqual(script.count("wb:load("),1)
        self.assertEqual(script.count("wb:save("),100)
        self.assertNotIn("refine",script.lower())
        self.assertNotIn("fast_adjust",script)
        initial=plan_simion_dispatch(request,[])
        with self.assertRaisesRegex(ValueError,"receipt|template"):
            self.materialize(initial)
        # Inert template stands for the vendor-produced IOB only in this fixture.
        (self.run/"simion_batch_0001/processor.iob").write_bytes(b"native template fixture")
        self.materialize(initial)
        self.assertEqual((self.run/"simion_batch_0001/processor.iob").read_bytes(),b"native template fixture")

    def vendor_template_fixture(self) -> dict:
        self.config["native_field"] = dict(directory=str(self.run/"simion"), source_manifest=None)
        (self.run/"simion/processor.pa0").write_bytes(b"inert local native field")
        self.save_config()
        request = dispatch.prepare_request(self.run)
        folder = self.run/"simion_batch_0001"
        (folder/"processor.iob").write_bytes(b"vendor-rebased IOB fixture differs from canonical")
        for name in ("processor.lua", "processor.fly2"):
            canonical = self.run/"simion"/name
            if not canonical.exists():
                canonical.write_bytes(b"inert full master particle fixture")
            (folder/name).write_bytes(canonical.read_bytes())
        return plan_simion_dispatch(request, [])

    def test_vendor_save_three_file_template_is_verified_then_sliced(self) -> None:
        initial = self.vendor_template_fixture()
        folder = self.run/"simion_batch_0001"
        original_iob = (folder/"processor.iob").read_bytes()
        master_fly2 = (self.run/"simion/processor.fly2").read_bytes()
        self.materialize(initial)
        self.assertEqual((folder/"processor.iob").read_bytes(), original_iob)
        self.assertEqual((folder/"processor.lua").read_bytes(), (self.run/"simion/processor.lua").read_bytes())
        self.assertNotEqual((folder/"processor.fly2").read_bytes(), master_fly2)
        self.assertEqual((self.run/"simion/processor.fly2").read_bytes(), master_fly2)
        self.assertTrue((folder/"batch_input.json").is_file())
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            self.assertEqual((folder / name).read_bytes(), (self.run / "simion" / name).read_bytes())
            config = functional.read_json(self.run / "run_config.json")
            self.assertIn(str((folder / name).relative_to(self.run)), config["inputs"])

    def test_vendor_template_drift_or_unknown_file_is_rejected_before_overwrite(self) -> None:
        initial = self.vendor_template_fixture()
        folder = self.run/"simion_batch_0001"
        for name in ("processor.lua", "processor.fly2", "unexpected.txt"):
            with self.subTest(name=name):
                path = folder/name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(b"unapproved vendor companion fixture")
                with self.assertRaisesRegex(ValueError, "companion differs|without an immutable"):
                    self.materialize(initial)
                self.assertEqual(path.read_bytes(), b"unapproved vendor companion fixture")
                self.assertFalse((folder/"frozen_config.lua").exists())
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def populate(self,plan: dict) -> None:
        fields=["event","particle_id","reason","t_us","x_mm","y_mm","z_mm","vx_mm_us","vy_mm_us","vz_mm_us"]
        sample_fields=["particle_id",*fields[3:]]
        gas=self.config["baseline"]["gas"]
        expected=dict(gas_mass_amu=gas["mass_amu"],temperature_k=gas["temperature_k"],pressure_pa=0,
            sigma_m2=gas["cross_section_m2"],mean_free_path_mm=gas["mean_free_path_mm"],
            steps_per_mfp=self.config["numerics"]["hs1_steps_per_mfp"],
            random_seed=self.config["numerics"]["seed"]+1,mark_collisions=0,trace_level=0)
        for batch in plan["batches"]:
            folder=self.run/f"simion_batch_{batch['index']:04d}"
            rows=[];samples=[];seeds=[]
            for local in range(1,batch["count"]+1):
                global_id=batch["simion_particle_id_offset"]+local
                base=dict(particle_id=local,reason="none",t_us=0,x_mm=global_id,y_mm=0,z_mm=0,vx_mm_us=1,vy_mm_us=0,vz_mm_us=0)
                rows.extend([{**base,"event":"source"},{**base,"event":"terminal","t_us":10,"reason":"timeout"}])
                samples.append({key:base[key] for key in sample_fields})
                seeds.append(dict(particle_id=local,global_particle_id=global_id,seed=41+global_id))
            batch_csv.write_native_particle_csv(folder/"events.csv",fields,rows)
            batch_csv.write_native_particle_csv(folder/"samples.csv",sample_fields,samples)
            from msplatform.components.ion_processor.force_protocol import STEP_COLUMNS, IMPULSE_COLUMNS
            batch_csv.write_native_particle_csv(folder/"extraction_steps.csv", list(STEP_COLUMNS), [])
            batch_csv.write_native_particle_csv(folder/"extraction_impulses.csv", list(IMPULSE_COLUMNS), [])
            batch_csv.write_native_particle_csv(folder/"collision_rng_seeds.csv",["particle_id","global_particle_id","seed"],seeds)
            batch_csv.write_native_particle_csv(folder/"hs1_bound_parameters.csv",["phase",*expected],[dict(phase=phase,**expected) for phase in ("before_init","after_init")])
            (self.run/f"logs/flight_batch_{batch['index']:04d}.log").write_text(f"INERT FIXTURE\nION_PROCESSOR_END\nstatus,Fly completed. {batch['count']} splats, 2.19 seconds\n",encoding="utf-8")

    def test_public_merge_restores_full_ids_and_seed_audit(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        real_open = Path.open
        writes = []
        def track_open(path, *args, **kwargs):
            mode = args[0] if args else kwargs.get("mode", "r")
            if any(flag in mode for flag in ("w", "a", "x")):
                self.assertNotEqual(path.name, "events_id_first.csv")
                if path == self.run/"simion/events.csv":
                    writes.append(path)
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", track_open):
            result=merging.merge_batches(self.run,self.run/"results/batches.json")
        self.assertEqual(writes, [self.run/"simion/events.csv"])
        self.assertFalse(list(self.run.rglob("events_id_first.csv")))
        self.assertEqual(result["particle_count"],100)
        fields,events=batch_csv.read_native_particle_csv(self.run/"simion/events.csv")
        self.assertEqual(fields[0],"event")
        self.assertEqual([int(r["particle_id"]) for r in events if r["event"]=="terminal"],list(range(1,101)))
        _,seeds=batch_csv.read_native_particle_csv(self.run/"simion/collision_rng_seeds.csv")
        self.assertEqual([int(r["global_particle_id"]) for r in seeds],list(range(1,101)))
        self.assertEqual(len(batch_csv.read_native_particle_csv(self.run/"simion/hs1_bound_parameters.csv")[1]),2)

    def test_partial_replay_merges_archived_and_new_workers_with_original_ids(self) -> None:
        _, dispatch = self.planning()
        plan = self.materialize(dispatch)
        self.populate(plan)
        self.assertGreater(len(plan["batches"]), 1)
        functional.write_json(self.run/"results/simion_execution_batch_plan.json", plan)
        functional.write_json(self.run/"results/batch_input_validation_receipt.json", dict(role="fixture"))
        (self.run/"simion/native_field_samples.csv").write_text("field fixture\n", encoding="utf-8")
        first = plan["batches"][0]
        functional.write_json(self.run/"results/native_batch_completion_0001.json", dict(
            role="ion_processor_native_batch_completion", completed=True, exit_code=0, batch=first))
        merging.archive_merged_worker_csv(self.run, first)
        parent = Path(self.temp.name)/"parent"
        shutil.copytree(self.run, parent)
        functional.write_json(parent/"run_config.json", dict(run_id=parent.name))
        records = [_canonical_retention.file_record(path) for path in parent.rglob("*") if path.is_file() and path.name != "run_config.json"]
        manifest = dict(run_config=_canonical_retention.file_record(parent/"run_config.json"), inputs={}, outputs=records)
        functional.write_json(parent/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT,
            mode="native_electrode_functional", run_id=parent.name, status="failed", **manifest))
        before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        for folder in self.run.glob("simion_batch_*"):
            shutil.rmtree(folder)
        for path in (self.run/"results").iterdir():
            if path.is_file(): path.unlink()
        functional.write_json(self.run/"run_config.json", dict(inputs={}, parameters={}))
        with patch.object(continuation_app, "continuation_ancestry", return_value=[parent]), patch.object(continuation_app, "validate_continuation_science", return_value=(manifest, self.config)):
            continuation = continuation_app.prepare_partial_batch_replay(self.run, parent)
        self.assertEqual(continuation["reusable_unit_count"], 1)
        self.assertEqual(continuation["replay_unit_count"], len(plan["batches"])-1)
        restore_app.restore_reusable_batches(self.run)
        path = self.run/"results/simion_execution_batch_plan.json"
        functional.write_json(path, plan)
        materialize_batches(self.run, path)
        pending = dict(plan, batches=plan["batches"][1:])
        self.populate(pending)
        merged = merging.merge_batches(self.run, path)
        self.assertEqual(merged["particle_count"], 100)
        self.assertEqual([int(row["particle_id"]) for row in batch_csv.read_native_particle_csv(self.run/"simion/events.csv")[1] if row["event"] == "terminal"], list(range(1, 101)))
        self.assertFalse((self.run/"simion_batch_0001/processor.iob").exists())
        self.assertFalse((self.run/"simion_batch_0001/events.csv").exists())
        self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_injected_merge_preserves_original_sparse_ids_and_seeds_without_rebasing(self) -> None:
        _, complete = self.planning()
        plan = self.materialize(complete)
        self.populate(plan)
        original = [2+3*index for index in range(100)]
        self.config["injected_source"] = dict(particle_ids=original, mother_particle_count=120)
        self.save_config()
        for batch in plan["batches"]:
            folder = self.run/f"simion_batch_{batch['index']:04d}"
            for name in ("events.csv", "samples.csv", "collision_rng_seeds.csv"):
                fields, rows = batch_csv.read_native_particle_csv(folder/name)
                for row in rows:
                    pid = original[batch["simion_particle_id_offset"] + int(row["particle_id"]) - 1]
                    row["particle_id"] = pid
                    if name == "collision_rng_seeds.csv":
                        row.update(global_particle_id=pid, seed=self.config["numerics"]["seed"]+pid-1)
                batch_csv.write_native_particle_csv(folder/name, fields, rows)
        result = merging.merge_batches(self.run, self.run/"results/batches.json")
        self.assertEqual(result["particle_count"], 100)
        _, events = batch_csv.read_native_particle_csv(self.run/"simion/events.csv")
        self.assertEqual([int(row["particle_id"]) for row in events if row["event"] == "terminal"], original)
        _, seeds = batch_csv.read_native_particle_csv(self.run/"simion/collision_rng_seeds.csv")
        self.assertEqual([int(row["global_particle_id"]) for row in seeds], original)

    def test_merge_requires_unique_native_completion_and_matching_count(self) -> None:
        _, complete = self.planning()
        plan = self.materialize(complete)
        first = plan["batches"][0]
        count = first["count"]
        fact = f"status,Fly completed. {count} splats, 2.19 seconds\n"
        cases = [
            ("ION_PROCESSOR_END\n", "exactly one"),
            ("ION_PROCESSOR_END\n" + fact + fact, "exactly one"),
            (f"ION_PROCESSOR_END\nstatus,Fly completed. {count+1} splats, 2.19 seconds\n", "splats differ"),
            (fact, "completion sentinel"),
        ]
        for text, error in cases:
            with self.subTest(error=error, text=text):
                self.populate(plan)
                log = self.run/f"logs/flight_batch_{first['index']:04d}.log"
                log.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, error):
                    merging.merge_batches(self.run, self.run/"results/batches.json")
                self.assertFalse((self.run/"results/batch_merge_receipt.json").exists())

    def test_merge_rejects_missing_terminal_and_wrong_global_seed(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        folder=self.run/"simion_batch_0001"
        fields,events=batch_csv.read_native_particle_csv(folder/"events.csv")
        batch_csv.write_native_particle_csv(folder/"events.csv",fields,events[:-1])
        with self.assertRaisesRegex(ValueError,"close"):
            merging.merge_batches(self.run,self.run/"results/batches.json")
        self.populate(plan)
        fields,seeds=batch_csv.read_native_particle_csv(folder/"collision_rng_seeds.csv");seeds[0]["global_particle_id"]="99"
        batch_csv.write_native_particle_csv(folder/"collision_rng_seeds.csv",fields,seeds)
        with self.assertRaisesRegex(ValueError,"RNG"):
            merging.merge_batches(self.run,self.run/"results/batches.json")

    def test_force_csv_merge_rebases_only_particle_ids_and_preserves_protocol(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        expected=[]
        for batch in plan["batches"]:
            folder=self.run/f"simion_batch_{batch['index']:04d}"
            step={key:0 for key in STEP_COLUMNS}
            step.update(particle_id=1,step_index=2,start_t_us=7500,end_t_us=7500.01,pressure_pa=.2)
            batch_csv.write_native_particle_csv(folder/"extraction_steps.csv",list(STEP_COLUMNS),[step])
            impulses=[]
            for electrode in range(1,16):
                row={key:0 for key in IMPULSE_COLUMNS}
                row.update(particle_id=1,step_index=2,electrode_id=electrode,start_t_us=7500,end_t_us=7500.01,unit_integral_ex_us_per_mm=electrode*.001)
                impulses.append(row)
            batch_csv.write_native_particle_csv(folder/"extraction_impulses.csv",list(IMPULSE_COLUMNS),impulses)
            expected.append(batch["particle_id_min"])
        merging.merge_batches(self.run,self.run/"results/batches.json")
        fields,steps=batch_csv.read_native_particle_csv(self.run/"simion/extraction_steps.csv")
        self.assertEqual(tuple(fields),STEP_COLUMNS)
        self.assertEqual([int(r["particle_id"]) for r in steps],expected)
        self.assertTrue(all(r["step_index"]=="2" and r["start_t_us"]=="7500" for r in steps))
        fields,impulses=batch_csv.read_native_particle_csv(self.run/"simion/extraction_impulses.csv")
        self.assertEqual(tuple(fields),IMPULSE_COLUMNS)
        self.assertEqual([int(r["particle_id"]) for r in impulses],[pid for pid in expected for _ in range(15)])
        for offset in range(0,len(impulses),15):
            self.assertEqual([int(r["electrode_id"]) for r in impulses[offset:offset+15]],list(range(1,16)))
            self.assertAlmostEqual(float(impulses[offset+14]["unit_integral_ex_us_per_mm"]),.015)

    def test_force_csv_rejects_reordered_header_and_foreign_local_id(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        folder=self.run/"simion_batch_0001"
        for name,columns in (("extraction_steps.csv",STEP_COLUMNS),("extraction_impulses.csv",IMPULSE_COLUMNS)):
            with self.subTest(file=name,case="header"):
                swapped=list(columns);swapped[1],swapped[2]=swapped[2],swapped[1]
                batch_csv.write_native_particle_csv(folder/name,swapped,[])
                with self.assertRaisesRegex(ValueError,"force-audit header"):
                    merging.merge_batches(self.run,self.run/"results/batches.json")
                self.populate(plan)
            with self.subTest(file=name,case="foreign ID"):
                row={key:0 for key in columns};row["particle_id"]=plan["batches"][0]["count"]+1
                batch_csv.write_native_particle_csv(folder/name,list(columns),[row])
                with self.assertRaisesRegex(ValueError,"foreign batch force-audit ID"):
                    merging.merge_batches(self.run,self.run/"results/batches.json")
                self.populate(plan)
    def test_worker_archive_preserves_exact_bytes_and_all_loss_ids(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        originals = {}
        for batch in plan["batches"]:
            folder = self.run/f"simion_batch_{batch['index']:04d}"
            fields, events = batch_csv.read_native_particle_csv(folder/"events.csv")
            # Keep an explicit rejected/lost particle as well as every timeout.
            events[-1]["reason"] = "electrode_splat"
            batch_csv.write_native_particle_csv(folder/"events.csv", fields, events)
            for name in ("events.csv", "samples.csv", "extraction_steps.csv", "extraction_impulses.csv"):
                originals[(folder/name).relative_to(self.run).as_posix()] = (folder/name).read_bytes()
        merging.merge_batches(self.run,self.run/"results/batches.json")
        found = {}
        archives = list((self.run/"results").glob("merged_worker_csv_batch_*.zip"))
        self.assertEqual(len(archives), len(plan["batches"]))
        for archive in archives:
            with zipfile.ZipFile(archive) as bundle:
                self.assertIsNone(bundle.testzip())
                for name in bundle.namelist():
                    self.assertNotIn(name, found)
                    found[name] = bundle.read(name)
                    self.assertFalse((self.run/name).exists())
        self.assertEqual(found, originals)
        receipt = functional.read_json(self.run/"results/merged_worker_csv_archive_receipt.json")
        self.assertEqual(receipt["status"], "complete")
        self.assertEqual({name for batch in receipt["batches"] for name in batch["removed_files"]}, set(originals))
        _, events = batch_csv.read_native_particle_csv(self.run/"simion/events.csv")
        terminals = [row for row in events if row["event"] == "terminal"]
        self.assertEqual([int(row["particle_id"]) for row in terminals], list(range(1,101)))
        self.assertEqual(sum(row["reason"] == "electrode_splat" for row in terminals), len(plan["batches"]))
        for batch in plan["batches"]:
            folder=self.run/f"simion_batch_{batch['index']:04d}"
            for name in ("collision_rng_seeds.csv", "hs1_bound_parameters.csv", "batch_input.json", "processor.lua"):
                self.assertTrue((folder/name).is_file())

    def test_corrupt_worker_archive_cannot_remove_any_source(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        originals = {path: path.read_bytes() for path in self.run.glob("simion_batch_*/*.csv")}
        verifier = ip_continuation.verify_worker_csv_archive
        def corrupt_then_verify(archive: Path, records: list[dict]) -> None:
            # A structurally valid zip and valid CRC still must fail byte/SHA identity.
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                for record in records:
                    bundle.writestr(record["path"], b"corrupted evidence")
            verifier(archive, records)
        with patch.object(ip_continuation, "verify_worker_csv_archive", side_effect=corrupt_then_verify):
            with self.assertRaisesRegex(ValueError, "archive identity differs"):
                merging.merge_batches(self.run,self.run/"results/batches.json")
        for path, original in originals.items():
            self.assertEqual(path.read_bytes(), original)
        self.assertFalse(list((self.run/"results").glob("merged_worker_csv_batch_*_archive_plan.json")))

    def test_worker_archive_false_flag_preserves_plain_worker_csv(self) -> None:
        profile = functional.read_json(self.run/"inputs/runtime_profiles.json")
        profile["profiles"][0]["archive_merged_worker_csv"] = False
        functional.write_json(self.run/"inputs/runtime_profiles.json", profile)
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        merging.merge_batches(self.run,self.run/"results/batches.json")
        self.assertFalse(list((self.run/"results").glob("merged_worker_csv_batch_*.zip")))
        for batch in plan["batches"]:
            for name in ("events.csv", "samples.csv"):
                self.assertTrue((self.run/f"simion_batch_{batch['index']:04d}"/name).is_file())

    def test_worker_archive_removal_failure_preserves_archive_and_progress(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        remover = merging.remove_recorded_files
        def fail_after_one(root: Path, records: list[dict]):
            yield from remover(root, records[:1])
            raise OSError("injected removal interruption")
        with patch.object(merging, "remove_recorded_files", side_effect=fail_after_one):
            with self.assertRaisesRegex(OSError, "injected removal"):
                merging.merge_batches(self.run,self.run/"results/batches.json")
        archived = functional.read_json(self.run/"results/merged_worker_csv_batch_0001_archive_plan.json")
        receipt = functional.read_json(self.run/"results/merged_worker_csv_batch_0001_archive_receipt.json")
        self.assertEqual(receipt["status"], "removal_failed")
        self.assertEqual(receipt["removed_files"], [archived["source_files"][0]["path"]])
        ip_continuation.verify_worker_csv_archive(self.run/"results/merged_worker_csv_batch_0001.zip", archived["source_files"])
        for record in archived["source_files"][1:]:
            self.assertTrue((self.run/record["path"]).is_file())

    def test_worker_archive_removes_first_raw_before_second_sample_is_opened(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        first=self.run/f"simion_batch_{plan['batches'][0]['index']:04d}"
        second=self.run/f"simion_batch_{plan['batches'][1]['index']:04d}"/"samples.csv"
        real_open=Path.open
        merge_started=False
        observed=[]
        def tracked_open(path, *args, **kwargs):
            nonlocal merge_started
            if path == self.run/"simion/samples.csv":
                merge_started=True
            if merge_started and path == second:
                self.assertFalse((first/"samples.csv").exists())
                self.assertFalse((first/"events.csv").exists())
                self.assertTrue((self.run/"results/merged_worker_csv_batch_0001.zip").is_file())
                observed.append(True)
            return real_open(path, *args, **kwargs)
        with patch.object(Path, "open", tracked_open):
            merging.merge_batches(self.run,self.run/"results/batches.json")
        self.assertTrue(observed)

    def test_later_canonical_merge_failure_retains_earlier_archive_and_remaining_raw(self) -> None:
        _,complete=self.planning();plan=self.materialize(complete);self.populate(plan)
        original = (self.run/"simion_batch_0001/samples.csv").read_bytes()
        real_merge = merging.merge_rebased_particle_csvs
        def fail_later(sources, output):
            if output != self.run/"simion/samples.csv":
                return real_merge(sources, output)
            iterator = iter(sources)
            real_merge([next(iterator)], output)
            next(iterator)  # Archives the first consumed source before yielding the second.
            raise ValueError("injected later canonical merge failure")
        with patch.object(merging, "merge_rebased_particle_csvs", side_effect=fail_later):
            with self.assertRaisesRegex(ValueError, "later canonical"):
                merging.merge_batches(self.run,self.run/"results/batches.json")
        with zipfile.ZipFile(self.run/"results/merged_worker_csv_batch_0001.zip") as bundle:
            self.assertEqual(bundle.read("simion_batch_0001/samples.csv"), original)
        self.assertFalse((self.run/"simion_batch_0001/samples.csv").exists())
        self.assertTrue((self.run/"simion_batch_0002/samples.csv").exists())
        self.assertFalse((self.run/"results/batch_merge_receipt.json").exists())
        self.assertFalse((self.run/"results/merged_worker_csv_archive_receipt.json").exists())

    def test_worker_archive_policy_requires_explicit_frozen_boolean(self) -> None:
        profile = functional.read_json(self.run/"inputs/runtime_profiles.json")
        for value in (None, "true", 1):
            profile["profiles"][0]["archive_merged_worker_csv"] = value
            functional.write_json(self.run/"inputs/runtime_profiles.json", profile)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "must be boolean"):
                dispatch.prepare_request(self.run)
        del profile["profiles"][0]["archive_merged_worker_csv"]
        functional.write_json(self.run/"inputs/runtime_profiles.json", profile)
        with self.assertRaises(KeyError):
            dispatch.prepare_request(self.run)


if __name__=="__main__":unittest.main()
