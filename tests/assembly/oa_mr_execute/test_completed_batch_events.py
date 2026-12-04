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
            script = root / 'callback.ps1'
            script.write_text(r"""param($Root,$Python)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$python=$Python;$sourceRoot=$Root;$runConfig=Join-Path $Root config.json;$runDir=$Root;$resultDir=$Root
$checkpointOutputs=[Collections.Generic.List[string]]::new();$nativeOperations=[Collections.Generic.List[object]]::new();$batchRecords=@{}
function Invoke-ProjectPython {param([string[]]$Arguments) & $python @Arguments; if($LASTEXITCODE-ne 0){throw 'publisher failed'}}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 30|Set-Content -LiteralPath $Path}
function Write-VerifiedRunManifest {param($Python,$RepoRoot,$RunConfig,$Manifest,$Status,$Software,$Outputs) 'checkpoint'}
function Publish-MrtofFirstBatchAberration {param($Record)}
""" + callback + r"""
foreach($index in 1,2){
 $dir=Join-Path $Root ([string]$index)
 $batchRecords[$index]=[pscustomobject]@{runtime_dir=$dir;stdout=(Join-Path $dir log);private_event_wire=(Join-Path $dir wire.csv);offset=($index-1);count=1;scientific_event_output=[ordered]@{events_path=(Join-Path $dir events.parquet);format='mr_batch_events_parquet_v1';id_space='local_and_original_offset_v1'}}
 $spec=[pscustomobject]@{stdout=(Join-Path $dir log);stderr=(Join-Path $dir error);scheduler_batch=[pscustomobject]@{index=$index}}
 & $checkpointAction ([pscustomobject]@{specification=$spec;completed=$true;exit_code=0;root_process_id=1;root_process_started_at_utc_ticks=1})
}
""", encoding='utf-8')
            subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(root), sys.executable], check=True, cwd=REPO_ROOT, timeout=30)
            for index in (1, 2):
                result = json.loads((root / 'batches' / f'batch_{index:03d}' / 'owner_exit.json').read_text(encoding='utf-8-sig'))
                self.assertTrue(result['completed'])
                self.assertTrue(complete_native_batch(root / str(index) / 'log', 1, result['scientific_event_output']))
                self.assertNotIn(str(root / str(index) / 'wire.csv'), json.dumps(result))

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
