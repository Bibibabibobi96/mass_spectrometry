"""Software-only tests for completed OA–MR batch event publication."""
import csv
import json
from pathlib import Path
import subprocess
import shutil
import sys
import tempfile
import unittest

from msplatform.adapters.simion.mr_observations import complete_native_batch, read_scientific_events
from msplatform.applications.mr_batch_events import merge_declared_batches

REPO_ROOT = Path(__file__).resolve().parents[3]


class CompletedBatchEventsTests(unittest.TestCase):
    def test_publish_merge_and_reject_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log, wire, out, declaration = [root / name for name in ('batch.log', 'wire.csv', 'events.parquet', 'declaration.json')]
            log.write_text('status,Fly completed. 2 splats\nIOB_FLIGHT: PASS iob=inert.iob\n')
            columns = ['kind', 'ion', 'splat', 't_us', 'turns', 'x_mm', 'y_mm', 'z_mm', 'vx_mm_us', 'vy_mm_us', 'vz_mm_us', 'central_crossings']
            with wire.open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=columns)
                writer.writeheader()
                for ion in (1, 2):
                    writer.writerow(dict.fromkeys(columns, '0') | {'kind': 'terminal', 'ion': str(ion), 't_us': '1.25'})
            command = [sys.executable, '-m', 'msplatform.applications.mr_batch_events', 'publish', '--log', str(log), '--wire', str(wire), '--output', str(out), '--declaration', str(declaration), '--offset', '6', '--count', '2']
            subprocess.run(command, check=True, cwd=REPO_ROOT, timeout=30)
            data = json.loads(declaration.read_text())
            self.assertTrue(complete_native_batch(log, 2, data))
            subprocess.run(command, check=True, cwd=REPO_ROOT, timeout=30)
            merged = root / 'merged.log'
            receipt = root / 'merge.json'
            result = merge_declared_batches(batches=[(log, 6, 2)], declarations=[data], particle_count=2, particle_id_min=7, output_path=merged, receipt_path=receipt)
            events, _, _ = read_scientific_events(merged, scientific_event_output=result['scientific_event_output'])
            self.assertEqual([row['ion'] for row in events], [7, 8])
            self.assertFalse(list(root.glob('merge.events.csv')))
            wire.unlink()
            self.assertTrue(complete_native_batch(log, 2, data))
            out.write_bytes(out.read_bytes() + b'x')
            self.assertFalse(complete_native_batch(log, 2, data))

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_real_completion_callback_for_first_and_regular_batch(self):
        source = (Path(__file__).resolve().parents[3] / "src/msplatform/applications/resources/oa_mr_continuous_stage.ps1").read_text(encoding="utf-8")
        callback = source[source.index("    $checkpointAction={"):source.index("    $prepareRemaining={")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in (1, 2):
                batch = root / str(index)
                batch.mkdir()
                (batch / 'log').write_text('status,Fly completed. 1 splats\nIOB_FLIGHT: PASS iob=inert.iob\n')
                (batch / 'error').write_text('')
                (batch / 'wire.csv').write_text('kind,ion,splat,t_us,turns,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us,central_crossings\nterminal,1,1,2,0,0,0,0,0,0,0,0\n')
                (batch / 'trajectory_wire.csv').write_text(
                    'ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n'
                    '1,birth,0,0,0,0,0,0,0\n1,terminal,2,0,0,0,0,0,0\n')
            script = root / 'callback.ps1'
            script.write_text(r"""param($Root,$Python)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$python=$Python;$sourceRoot=$Root;$runConfig=Join-Path $Root config.json;$runDir=$Root;$resultDir=$Root
$checkpointOutputs=[Collections.Generic.List[string]]::new();$nativeOperations=[Collections.Generic.List[object]]::new();$batchRecords=@{}
function Invoke-ProjectPython {param([string[]]$Arguments) & $python @Arguments; if($LASTEXITCODE-ne 0){throw 'publisher failed'}}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 30|Set-Content -LiteralPath $Path}
function Write-VerifiedRunManifest {param($Python,$RepoRoot,$RunConfig,$Manifest,$Status,$Software,$Outputs) $Outputs|ConvertTo-Json -AsArray|Set-Content -LiteralPath (Join-Path $Root checkpoint_members.json); 'checkpoint'}
function Publish-MrtofFirstBatchAberration {param($Record)}
""" + callback + r"""
foreach($index in 1,2){
 $dir=Join-Path $Root ([string]$index)
 $batchRecords[$index]=[pscustomobject]@{runtime_dir=$dir;stdout=(Join-Path $dir log);private_event_wire=(Join-Path $dir wire.csv);private_trajectory_wire=(Join-Path $dir trajectory_wire.csv);offset=($index-1);count=1;scientific_event_output=[ordered]@{events_path=(Join-Path $dir events.parquet);trajectory_path=(Join-Path $dir oa_mr_batch_trajectory.parquet);format='mr_batch_events_parquet_v1';id_space='local_and_original_offset_v1'}}
 $spec=[pscustomobject]@{stdout=(Join-Path $dir log);stderr=(Join-Path $dir error);scheduler_batch=[pscustomobject]@{index=$index}}
 & $checkpointAction ([pscustomobject]@{specification=$spec;completed=$true;exit_code=0;root_process_id=1;root_process_started_at_utc_ticks=1})
}
""", encoding='utf-8')
            subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(root), sys.executable], check=True, cwd=REPO_ROOT, timeout=30)
            from msplatform.io.mr_batch_trajectory import FORMAT, read_trajectory
            members = {Path(item) for item in json.loads(
                (root / 'checkpoint_members.json').read_text(encoding='utf-8-sig'))}
            for index in (1, 2):
                result = json.loads((root / 'batches' / f'batch_{index:03d}' / 'owner_exit.json').read_text(encoding='utf-8-sig'))
                self.assertTrue(result['completed'])
                self.assertTrue(complete_native_batch(root / str(index) / 'log', 1, result['scientific_event_output']))
                self.assertNotIn(str(root / str(index) / 'wire.csv'), json.dumps(result))
                science = result['scientific_event_output']
                trajectory = science['trajectory_record']
                self.assertEqual(trajectory['format'], FORMAT)
                self.assertEqual(Path(trajectory['path']), root / str(index) / 'oa_mr_batch_trajectory.parquet')
                self.assertIn(Path(trajectory['path']), members)
                wire = root / str(index) / 'trajectory_wire.csv'
                self.assertNotIn(str(wire), json.dumps(result))
                self.assertNotIn(wire, members)
                wire.unlink()
                self.assertEqual([(row['ion'], row['phase']) for row in read_trajectory(trajectory)],
                                 [(index, 'birth'), (index, 'terminal')])

    def test_continuation_reads_sealed_table_and_rejects_bad_identity(self):
        from msplatform.applications.mr_batch_continuation import build_continuation_plan
        from msplatform.io.manifest_records import file_record
        from tests.components.multi_reflection_tof.analysis.test_mrtof_batch_continuation import MrtofBatchContinuationTests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = MrtofBatchContinuationTests()._fixture(root)
            log = parent / 'logs/native_two_prism_flight__batch01.log'
            wire = root / 'wire.csv'
            wire.write_text('kind,ion,splat,t_us,turns,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us,central_crossings\nterminal,1,1,1,0,0,0,0,0,0,0,0\n')
            target = parent / 'results/batches/batch_001/events.parquet'
            declaration = root / 'declaration.json'
            subprocess.run([sys.executable, '-m', 'msplatform.applications.mr_batch_events', 'publish', '--log', str(log), '--wire', str(wire), '--output', str(target), '--declaration', str(declaration), '--offset', '0', '--count', '1'], check=True, cwd=REPO_ROOT, timeout=30)
            exit_path = target.parent / 'owner_exit.json'
            exit_value = json.loads(exit_path.read_text())
            exit_value['scientific_event_output'] = json.loads(declaration.read_text())
            exit_path.write_text(json.dumps(exit_value))
            manifest_path = parent / 'run_manifest.json'
            manifest = json.loads(manifest_path.read_text())
            manifest['outputs'] = [r for r in manifest['outputs'] if r['path'] != str(exit_path)] + [file_record(exit_path), file_record(target)]
            manifest_path.write_text(json.dumps(manifest))
            wire.unlink()
            plan = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current, output_dir=root/'cold')
            self.assertEqual([x['action'] for x in plan['batches']], ['reuse', 'replay'])
            original_exit = exit_path.read_bytes()
            exit_value['scientific_event_output']['id_space'] = 'historical_unknown'
            exit_path.write_text(json.dumps(exit_value))
            manifest['outputs'] = [r for r in manifest['outputs'] if r['path'] != str(exit_path)] + [file_record(exit_path)]
            manifest_path.write_text(json.dumps(manifest))
            wrong = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current, output_dir=root/'wrong_id')
            self.assertEqual([x['action'] for x in wrong['batches']], ['replay', 'replay'])
            exit_path.write_bytes(original_exit)
            manifest['outputs'] = [r for r in manifest['outputs'] if r['path'] != str(exit_path)] + [file_record(exit_path)]
            manifest_path.write_text(json.dumps(manifest))
            target.write_bytes(target.read_bytes() + b'x')
            plan = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current, output_dir=root/'tampered')
            self.assertEqual([x['action'] for x in plan['batches']], ['replay', 'replay'])

    def test_typed_trajectory_recovers_without_wire_and_rejects_corrupt_checkpoint(self):
        from msplatform.analysis.mr_observations import extract_trajectory_samples
        from msplatform.applications.mr_batch_continuation import build_continuation_plan
        from msplatform.execution.retention import classify_file
        from msplatform.io.manifest_records import file_record
        from msplatform.io.mr_batch_trajectory import read_trajectory
        from tests.components.multi_reflection_tof.analysis.test_mrtof_batch_continuation import MrtofBatchContinuationTests

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent, current = MrtofBatchContinuationTests()._fixture(root)
            manifest_path = parent / "run_manifest.json"
            manifest = json.loads(manifest_path.read_text())
            for cfg in (parent / "run_config.json", current):
                trial_path = Path(json.loads(cfg.read_text())["inputs"]["trial_materialization"])
                trial = json.loads(trial_path.read_text())
                trial["trajectory_recording"] = {"schema_version": 1, "mode": "fixed_interval",
                    "interval_us": 0.25, "retention_class": "solver_review", "reason": "software", "output_budget_bytes": 1024}
                trial_path.write_text(json.dumps(trial))
                if cfg != current:
                    manifest["inputs"]["trial_materialization"] = file_record(trial_path)

            batches = []
            declarations = []
            paths = []
            expected_rows = []
            for index, offset, count in ((1, 0, 1), (2, 1, 2)):
                log = parent / "logs" / f"native_two_prism_flight__batch{index:02d}.log"
                log.write_text(f"status,Fly completed. {count} splats\nIOB_FLIGHT: PASS iob=inert.iob\n")
                run_batch = parent / "results" / "batches" / f"batch_{index:03d}"
                run_batch.mkdir(parents=True, exist_ok=True)
                event_wire = root / f"event_wire_{index}.csv"
                event_wire.write_text("kind,ion,splat,t_us,turns,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us,central_crossings\n"
                    + "".join(f"terminal,{ion},0,1,0,0,0,0,0,0,0,0\n" for ion in range(1, count + 1)))
                trajectory_wire = root / f"trajectory_wire_{index}.csv"
                # Sparse acquisition retains birth and terminal even with no intermediate bucket.
                trajectory_wire.write_text("ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n"
                    + "".join(f"{ion},birth,0,{ion},0,0,0,0,0\n{ion},terminal,1,{ion},0,0,0,0,0\n"
                              for ion in range(1, count + 1)))
                for local in range(1, count+1):
                    expected_rows.extend([(local+offset, "birth", 0., float(local)),
                                          (local+offset, "terminal", 1., float(local))])
                event_path = run_batch / "events.parquet"
                trajectory_path = run_batch / "oa_mr_batch_trajectory.parquet"
                receipt = root / f"publish_{index}.json"
                subprocess.run([sys.executable, "-m", "msplatform.applications.mr_batch_events", "publish",
                    "--log", str(log), "--wire", str(event_wire), "--output", str(event_path),
                    "--declaration", str(receipt), "--offset", str(offset), "--count", str(count),
                    "--trajectory-wire", str(trajectory_wire), "--trajectory-output", str(trajectory_path)],
                    check=True, cwd=REPO_ROOT, timeout=30)
                event_wire.unlink()
                trajectory_wire.unlink()
                declaration = json.loads(receipt.read_text())
                owner = run_batch / "owner_exit.json"
                owner.write_text(json.dumps({"schema_version": 1, "role": "simion_batch_owner_exit",
                    "batch_index": index, "completed": True, "exit_code": 0, "scientific_event_output": declaration}))
                manifest["outputs"] = [r for r in manifest["outputs"] if Path(r["path"]) not in {owner, log}]
                manifest["outputs"] += [file_record(owner), file_record(log), file_record(event_path),
                                        file_record(trajectory_path, "dense_trajectory")]
                batches.append((log, offset, count))
                declarations.append(declaration)
                paths.append(trajectory_path)
                self.assertEqual(classify_file(trajectory_path), "dense_trajectory")
            manifest_path.write_text(json.dumps(manifest))

            plan = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current,
                output_dir=root / "cold")
            self.assertEqual([batch["action"] for batch in plan["batches"]], ["reuse", "reuse"])
            self.assertTrue(all(any(Path(record["path"]) == path for record in batch["terminal_outputs"])
                                for batch, path in zip(plan["batches"], paths, strict=True)))
            sealed = {item: item.read_bytes() for item in parent.rglob("*") if item.is_file()}

            log = root / "merged.log"
            receipt = root / "batch_log_merge_receipt.json"
            merged = merge_declared_batches(batches=batches, declarations=declarations,
                particle_count=3, particle_id_min=1, output_path=log, receipt_path=receipt)
            record = merged["scientific_event_output"]["trajectory_record"]
            self.assertEqual(classify_file(Path(record["path"])), "dense_trajectory")
            self.assertEqual([(r["ion"], r["phase"], r["t_us"], r["x_mm"]) for r in read_trajectory(record)],
                             expected_rows)
            extracted = extract_trajectory_samples(log_path=log, output_path=root / "must_not_exist.csv",
                receipt_path=root / "trajectory_receipt.json", recording_config=trial["trajectory_recording"],
                scientific_event_output=merged["scientific_event_output"])
            self.assertEqual(extracted["samples_per_particle"], {1: 2, 2: 2, 3: 2})
            self.assertFalse((root / "must_not_exist.csv").exists())
            self.assertEqual({item: item.read_bytes() for item in sealed}, sealed)

            first = paths[0]
            # A same-size modification detects the content lock/hash, not just size changes.
            first.write_bytes(b"X" + first.read_bytes()[1:])
            result = build_continuation_plan(predecessor_run_dir=parent, current_run_config=current,
                output_dir=root / "corrupt")
            self.assertEqual([batch["action"] for batch in result["batches"]], ["replay", "reuse"])
            rejected_path = root / "corrupt_merge.json"
            with self.assertRaisesRegex((ValueError, AssertionError), "SHA-256"):
                merge_declared_batches(batches=batches, declarations=declarations, particle_count=3,
                    particle_id_min=1, output_path=root / "corrupt.log", receipt_path=rejected_path)
            self.assertFalse(rejected_path.exists())
            self.assertFalse((root / "corrupt_merge.trajectory.parquet").exists())

    def test_headless_single_flight_uses_bound_typed_output_without_native_wires(self):
        from msplatform.applications.oa_mr_trial import analyze_trial
        from msplatform.io.mr_batch_trajectory import read_trajectory

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            trial_path = root / "materialized_trial.json"
            log = root / "closed_native.log"
            event_wire = root / "private.events.csv"
            trajectory_wire = root / "private.trajectory.csv"
            events = root / "particle_events.parquet"
            trajectory = root / "oa_mr_single_trajectory.parquet"
            publication = root / "single_flight_science_receipt.json"
            contract = root / "frozen_trajectory_config.json"
            config = dict(schema_version=1, mode="fixed_interval", interval_us=.25,
                          retention_class="solver_review", reason="software", output_budget_bytes=1024)
            contract.write_text(json.dumps(dict(simion=dict(trajectory_recording=config))))
            trial = dict(schema_version=1, role="mrtof_finite_3d_two_prism_voltage_trial",
                status="materialized", source_cohort=None, source_expected_particle_ids=[1],
                source_particle_count=1, source_position_project_mm=[0., -55., 0.],
                source_slow_kinetic_energy_per_charge_v=5., source_direction_project=[0., 1., 0.],
                source_clock_basis="instrument_global_us", source_time_of_birth_us=.75,
                particle_mass_th=524., charge_state=1, prism_voltages_v=[0., 0.],
                target_drift_period_ratio=25.5, target_half_oscillation_count=51,
                target_positive_mirror_turn_y_mm=0., target_low_field_tangent_ratio_vy_over_vz=.5,
                trajectory_recording=config,
                scientific_event_output={"events_path": str(root / "not_a_declared_result.csv"),
                                         "environment_required": True})
            trial_path.write_text(json.dumps(trial))
            log.write_text("status,Fly completed. 1 splats\nIOB_FLIGHT: PASS iob=inert.iob\n")
            event_wire.write_text("kind,ion,splat,t_us,turns,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us,central_crossings\n"
                                  "terminal,1,-1,1.25,0,1,2,3,4,5,6,0\n")
            trajectory_wire.write_text("ion,phase,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n"
                                       "1,birth,0.75,0,-55,0,0,1,0\n1,terminal,1.25,1,2,3,4,5,6\n")
            before = {path: path.read_bytes() for path in (trial_path, log, contract)}
            subprocess.run([sys.executable, "-m", "msplatform.applications.mr_batch_events", "publish",
                "--log", str(log), "--wire", str(event_wire), "--output", str(events),
                "--declaration", str(publication), "--offset", "0", "--count", "1",
                "--single-trial", str(trial_path), "--trajectory-wire", str(trajectory_wire),
                "--trajectory-output", str(trajectory)], check=True, cwd=REPO_ROOT, timeout=30)
            event_wire.unlink()
            trajectory_wire.unlink()
            observation = analyze_trial(log_path=log, trial_receipt_path=trial_path,
                output_path=root / "observation.json", scientific_event_receipt=publication)
            self.assertEqual(observation["source_release_state"]["time_us"], .75)
            self.assertEqual(observation["event_counts"], {"terminal": 1})
            terminal, = observation["terminal_events"]
            self.assertEqual((terminal["ion"], terminal["t_us"], terminal["splat"]), (1, 1.25, -1))
            self.assertEqual([terminal[k] for k in ("x_mm", "y_mm", "z_mm",
                                                   "vx_mm_us", "vy_mm_us", "vz_mm_us")], [1, 2, 3, 4, 5, 6])
            trajectory_receipt = root / "trajectory_receipt.json"
            cli = [sys.executable, "-m", "msplatform.analysis.mr_observations", "extract-trajectory",
                   "--log", str(log), "--output", str(trajectory), "--receipt", str(trajectory_receipt),
                   "--contract", str(contract), "--trial-receipt", str(trial_path),
                   "--scientific-event-receipt", str(publication)]
            subprocess.run(cli, check=True, cwd=REPO_ROOT, timeout=30)
            payload = json.loads(trajectory_receipt.read_text())
            self.assertEqual(payload["samples_per_particle"], {"1": 2})
            self.assertEqual([(r["ion"], r["phase"], r["t_us"]) for r in read_trajectory(payload["trajectory_record"])],
                             [(1, "birth", .75), (1, "terminal", 1.25)])
            self.assertEqual(list(root.glob("*.csv")), [])
            self.assertEqual({path: path.read_bytes() for path in before}, before)

            bad_observation = root / "invalid_observation.json"
            with self.assertRaisesRegex(ValueError, "requires its typed scientific receipt"):
                analyze_trial(log_path=log, trial_receipt_path=trial_path, output_path=bad_observation)
            sealed_receipt = publication.read_bytes()
            fake = json.loads(sealed_receipt)
            fake["role"] = "mrtof_rebased_batch_log_merge"
            publication.write_text(json.dumps(fake))
            with self.assertRaisesRegex(ValueError, "single-flight scientific receipt is invalid"):
                analyze_trial(log_path=log, trial_receipt_path=trial_path, output_path=bad_observation,
                              scientific_event_receipt=publication)
            result = subprocess.run(cli, cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("single-flight scientific receipt is invalid", result.stderr)
            publication.write_bytes(sealed_receipt)
            contract.write_text(json.dumps(dict(simion=dict(trajectory_recording=dict(config, interval_us=.5)))))
            result = subprocess.run(cli, cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("recording differs from its frozen trial", result.stderr)
            contract.write_bytes(before[contract])
            self.assertFalse(bad_observation.exists())
            dat = trial_path.read_bytes()
            trial_path.write_bytes(dat.replace(b"instrument_global_us", b"different_clock_____"))
            with self.assertRaisesRegex((ValueError, AssertionError), "SHA-256|byte count"):
                analyze_trial(log_path=log, trial_receipt_path=trial_path, output_path=bad_observation,
                              scientific_event_receipt=publication)
            self.assertFalse(bad_observation.exists())
            trial_path.write_bytes(dat)

            log.write_bytes(before[log].replace(b"inert.iob", b"other.iob"))
            with self.assertRaisesRegex(AssertionError, "SHA-256"):
                analyze_trial(log_path=log, trial_receipt_path=trial_path, output_path=bad_observation,
                              scientific_event_receipt=publication)
            self.assertFalse(bad_observation.exists())
            log.write_bytes(before[log])

            # A declared table cannot fall back to a plausible leftover wire.
            (root / "not_a_declared_result.csv").write_text("kind,ion\nterminal,1\n")
            events.unlink()
            with self.assertRaises((ValueError, AssertionError, OSError)):
                analyze_trial(log_path=log, trial_receipt_path=trial_path, output_path=bad_observation,
                              scientific_event_receipt=publication)
            self.assertFalse(bad_observation.exists())

            trajectory.write_bytes(b"X" + trajectory.read_bytes()[1:])
            trajectory_receipt.unlink()
            failed = subprocess.run(cli, cwd=REPO_ROOT, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("SHA-256", failed.stderr)
            self.assertFalse(trajectory_receipt.exists())

    def test_reserved_field_and_existing_schema_rejected(self):
        from msplatform.io.mr_batch_events import write_batch_events
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'events.parquet'
            with self.assertRaisesRegex(ValueError, 'reserved'):
                write_batch_events(path, [dict(kind='terminal', ion=1, original_particle_id=99)], offset=0, count=1)
            original = [dict(kind='terminal', ion=1, t_us=2.0)]
            write_batch_events(path, original, offset=0, count=1)
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'schema'):
                write_batch_events(path, [dict(kind='terminal', ion=1, t_us=2.0, status='extra')], offset=0, count=1)
            self.assertEqual(path.read_bytes(), before)

    def test_unfinished_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            log, wire, out = root/'log', root/'wire.csv', root/'events.parquet'
            log.write_text('incomplete\n')
            wire.write_text('kind,ion\nterminal,1\n')
            process = subprocess.run([sys.executable, '-m', 'msplatform.applications.mr_batch_events', 'publish', '--log', str(log), '--wire', str(wire), '--output', str(out), '--declaration', str(root/'declaration.json'), '--offset', '0', '--count', '1'], capture_output=True, cwd=REPO_ROOT, timeout=30)
            self.assertNotEqual(process.returncode, 0)
            self.assertFalse(out.exists())


if __name__ == '__main__':
    unittest.main()
