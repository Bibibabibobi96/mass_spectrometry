"""Exercise the shared calculation and Candidate's surviving guarded Fly action."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.compute.api import calculate
from msplatform.inputs.oa_simion_detector import SimionDetectorAnalysisRequest
from msplatform.contracts.machine_contracts import load_json
from msplatform.applications.oa_two_zone_simion import TwoZoneNativeInputs, _fly_n100
from msplatform.applications.oa_two_zone_simion import _freeze_implementation

REPO = Path(__file__).resolve().parents[4]


def source(root: Path, count: int = 100) -> tuple[Path, Path]:
    ion, log = root / "source.ion", root / "logs/simion_n100.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    ion.write_text("1,524,1,0,0,0,0,0,5,1,0\n" * count, encoding="ascii")
    log.write_text("".join(f"TRACE: detector_crossing ion={i} t={30+i/100} x=0 y=0 z=500 r=0 zmax=600\n"
                           for i in range(1, count + 1)), encoding="utf-8")
    return ion, log


class OaTwoZoneTransportTests(unittest.TestCase):
    def test_public_calculation_matches_summary_cli_without_native_or_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); ion, log = source(root, 3)
            before = {path:path.read_bytes() for path in (ion,log)}
            command = [sys.executable, "-B", "-m", "msplatform.cli",
                "oa-simion-census", "--log", str(log), "--ion-file", str(ion),
                "--mode", "functional_transport_n100", "--distribution", "fixedN100", "--detector-radius-mm", "40"]
            result = subprocess.run(command, cwd=REPO, env=dict(os.environ, PYTHONPATH=str(REPO / "src")),
                capture_output=True, text=True, check=True, timeout=30)
            with mock.patch("subprocess.Popen", side_effect=AssertionError("analysis launched a process")):
                current = calculate(SimionDetectorAnalysisRequest(log, ion, "functional_transport_n100", "fixedN100", 40))
            self.assertEqual(current["summary"], json.loads(result.stdout))
            self.assertEqual(current["summary"]["MeanTofUs"], 29.02)
            self.assertEqual(len(current["particles"]),3)
            self.assertFalse(current["summary"]["ResolutionClaim"])
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            self.assertFalse(list(root.glob("*.csv")))

    def test_missing_duplicate_malformed_events_fail_without_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); ion, log = source(root, 2); complete = log.read_text()
            for bad in (complete.splitlines()[0] + "\n", complete + complete.splitlines()[0] + "\n", "TRACE: detector_crossing malformed\n"):
                with self.subTest(log=bad):
                    log.write_text(bad)
                    with self.assertRaises(ValueError):
                        calculate(SimionDetectorAnalysisRequest(log, ion, "test", "fixed", 40))
                    self.assertFalse(list(root.glob("*.csv")))
            log.write_text(complete.splitlines()[0] + "\n")
            result = calculate(SimionDetectorAnalysisRequest(log, ion, "test", "fixed", 40, True))
            self.assertEqual(result["summary"]["UnobservedParticleIds"], [2])

    def _native_inputs(self,root,ion):
        runtime=root/'simion';runtime.mkdir(exist_ok=True)
        (runtime/'oatof_ideal_grounded.iob').write_text('inert')
        (runtime/'oatof_comsol_524amu_gaussian_N100.ion').write_bytes(ion.read_bytes())
        receipt=runtime/'runtime.json';receipt.write_text('{"schema_version":1,"role":"unverified"}')
        inputs=TwoZoneNativeInputs(root,'fixture','a'*64,root/'contract.json',root/'baseline.json',
            root/'text',root/'template.iob',ion,7,root/'plan.json',root/'session.json',
            root/'inputs/code',Path(sys.executable),Path(sys.executable))
        return inputs,receipt

    def test_current_adapter_uses_exact_guarded_n100_q8_request_and_rejection_stops(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);ion,log=source(root);log.unlink()
            inputs,receipt=self._native_inputs(root,ion)
            managed=mock.Mock(side_effect=RuntimeError('guard rejected runtime'))
            with self.assertRaisesRegex(RuntimeError,'guard rejected'):
                _fly_n100(inputs,receipt,managed)
            action,script,arguments,completion,role=managed.call_args.args
            self.assertEqual(action,'simion_flight')
            self.assertEqual(role,'oatof_managed_flight_process_result')
            self.assertEqual(script,inputs.source_root/'src/msplatform/applications/resources/run_oa_flight.ps1')
            self.assertEqual(arguments[arguments.index('-RepositoryRoot')+1],str(inputs.source_root))
            request=load_json(root/'logs/two_zone_flight_request.json')
            runtime_ion=root/'simion/oatof_comsol_524amu_gaussian_N100.ion'
            iob=root/'simion/oatof_ideal_grounded.iob'
            self.assertEqual(request['argv'],['--default-num-particles','100','--nogui','fly',
                '--trajectory-quality','8','--retain-trajectories','0','--particles',str(runtime_ion.resolve()),
                '--adjustable','trajectory_quality=8','--adjustable','trajectory_log_enable=1',str(iob.resolve())])
            self.assertEqual(request['context_sha256'],inputs.context_sha256)
            self.assertEqual(request['run_id'],inputs.run_id)
            self.assertFalse((root/'results/simion_particles.csv').exists())

    def test_existing_canonical_particles_stop_before_starting_flight(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            log.unlink()
            inputs, receipt = self._native_inputs(root, ion)
            particles = root / 'results' / 'simion_particles.parquet'
            particles.parent.mkdir(exist_ok=True)
            sentry = b'pre-existing canonical artifact'
            particles.write_bytes(sentry)
            managed = mock.Mock()
            with self.assertRaisesRegex(RuntimeError, r'Refusing to overwrite.+simion_particles[.]parquet'):
                _fly_n100(inputs, receipt, managed)
            managed.assert_not_called()
            self.assertEqual(particles.read_bytes(), sentry)
            self.assertFalse((root / 'logs' / 'two_zone_flight_request.json').exists())

    def test_native_request_uses_public_execution_projection_without_resolving_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);ion,log=source(root);log.unlink()
            inputs,receipt=self._native_inputs(root,ion)
            alias=root.parent/(root.name+'-execution')
            with mock.patch.dict(os.environ,MASS_SPECTROMETRY_RUN_DIRECTORY=str(root),
                    MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY=str(alias)):
                with self.assertRaisesRegex(RuntimeError,'stop'):
                    _fly_n100(inputs,receipt,mock.Mock(side_effect=RuntimeError('stop')))
            request=load_json(root/'logs/two_zone_flight_request.json')
            self.assertEqual(request['cwd'],str(alias/'simion'))
            self.assertEqual(request['argv'][-1],str(alias/'simion/oatof_ideal_grounded.iob'))
            self.assertEqual(request['stdout'],str(alias/'logs/simion_n100.log'))

    def test_real_current_frozen_analysis_and_actual_runtime_refusal_preserve_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);ion,log=source(root)
            original=ion.read_bytes(),log.read_bytes()
            (root/'inputs').mkdir()
            class SourceSession:
                input_dir=root/'inputs'
                def canonical_path(self,path): return Path(path).resolve()
                def declare_file(self,path,role): return Path(path).resolve()
                def add_inputs(self,records): self.records=list(records)
            session=SourceSession()
            code,records=_freeze_implementation(session)
            inventory=load_json(session.input_dir/'simion_implementation.json')
            registered={Path(record["path"]):record for record in records}
            for name in ('build_oatof_simion_runtime.ps1','pa_family_source_lease.ps1','run_oa_flight.ps1'):
                relative=f'msplatform/applications/resources/{name}'
                frozen=code/'src'/relative
                with self.subTest(frozen=name):
                    entry,=[row for row in inventory['files'] if row['relative_path']==relative]
                    self.assertEqual(Path(entry['path']),frozen.resolve())
                    self.assertEqual(entry['sha256'].lower(),registered[frozen.resolve()]['sha256'].lower())
                    self.assertEqual(frozen.read_bytes(),(REPO/'src'/relative).read_bytes())
            contract=root/'geometry.json';contract.write_text('{"simion_detector_marker":{"active_radius_mm":40}}')
            iob=root/'model.iob';iob.write_text('inert')
            results=root/'results';results.mkdir()
            particles,diagnostics,summary=(results/name for name in ('particles.parquet','diagnostics.json','summary.json'))
            bootstrap="import sys;from pathlib import Path;root=Path(sys.argv[1]).resolve();sys.path[:0]=[str(root/'src'),str(root)];from msplatform.applications.oa_two_zone_simion import analyze_transport;analyze_transport(*(Path(p) for p in sys.argv[2:]))"
            result=subprocess.run([sys.executable,'-I','-B','-c',bootstrap,str(code),str(log),str(ion),str(contract),
                str(particles),str(diagnostics),str(summary),str(iob)],cwd=root,capture_output=True,text=True,timeout=45)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            report=load_json(summary)
            self.assertEqual([report[key] for key in ('emitted','crossed','hit')],[100,100,100])
            self.assertEqual(report['trajectory_quality'],8)
            self.assertEqual((ion.read_bytes(),log.read_bytes()),original)
            self.assertFalse(list(code.rglob('*.pyc')))
            flight=root/'flight';flight.mkdir()
            flight_ion,flight_log=source(flight);flight_log.unlink()
            inputs,receipt=self._native_inputs(flight,flight_ion)
            from dataclasses import replace
            inputs=replace(inputs,source_root=code)
            def reject(action,script,arguments,completion,role):
                response=subprocess.run(['pwsh','-NoProfile','-File',str(script),*arguments],cwd=root,
                    env=dict(os.environ,MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(root/'PRIVATE_HOST.sqlite3'),
                        MASS_SPECTROMETRY_HOST_CONTEXT_JSON=json.dumps(dict(workspace=str(root),python_executable=sys.executable,
                            host_state_path=str(root/'PRIVATE_HOST.sqlite3'),
                            policy_path=str(code/'src/msplatform/execution/resources/host_resource_policy.json')))),
                    capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
                self.assertNotEqual(response.returncode,0)
                self.assertIn('Flight request does not bind a verified private runtime',response.stderr)
                raise RuntimeError('actual frozen flight rejected unverified runtime')
            with self.assertRaisesRegex(RuntimeError,'actual frozen flight rejected'):
                _fly_n100(inputs,receipt,reject)
            self.assertFalse((flight/'logs/simion_flight_completion.json').exists())
