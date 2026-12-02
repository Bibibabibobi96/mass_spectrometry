"""Exercise the shared calculation and Candidate's surviving guarded Fly action."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import copy
from types import SimpleNamespace
import unittest
from unittest import mock

from msplatform.compute.api import calculate
from msplatform.compute.oa_simion_detector import SimionDetectorAnalysisRequest
from msplatform.contracts.machine_contracts import load_json
from msplatform.io.manifest_records import file_record
from msplatform.workflows.oa_candidate.candidate_simion_stage import (
    analyze_n100_transport, execute_n100_flight,
)
from msplatform.workflows.oa_candidate.candidate_source_closure import freeze_candidate_source_closure

REPO = Path(__file__).resolve().parents[4]


def source(root: Path, count: int = 100) -> tuple[Path, Path]:
    ion, log = root / "source.ion", root / "logs/simion_n100.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    ion.write_text("1,524,1,0,0,0,0,0,5,1,0\n" * count, encoding="ascii")
    log.write_text("".join(f"TRACE: detector_crossing ion={i} t={30+i/100} x=0 y=0 z=500 r=0 zmax=600\n"
                           for i in range(1, count + 1)), encoding="utf-8")
    return ion, log


class CandidateN100TransportTests(unittest.TestCase):
    def test_public_calculation_matches_existing_cli_csv_bytes_without_native(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root, 3)
            old_csv, current_csv = root / "cli.csv", root / "direct.csv"
            command = [sys.executable, "-B", "-m", "msplatform.workflows.oa_tof_design.solver_diagnostics",
                "analyze-simion-log", "--log", str(log), "--ion-file", str(ion),
                "--mode", "candidate_n100_transport", "--distribution", "fixedN100",
                "--detector-radius-mm", "40", "--particle-csv", str(old_csv)]
            result = subprocess.run(command, cwd=REPO, env=dict(os.environ, PYTHONPATH=str(REPO / "src")),
                capture_output=True, text=True, check=True, timeout=30)
            with mock.patch("subprocess.Popen", side_effect=AssertionError("analysis launched a process")):
                diagnostics = calculate(SimionDetectorAnalysisRequest(log, ion, current_csv,
                    "candidate_n100_transport", "fixedN100", 40))
            self.assertEqual(diagnostics, json.loads(result.stdout))
            self.assertEqual(current_csv.read_bytes(), old_csv.read_bytes())
            self.assertEqual(diagnostics["MeanTofUs"], 29.02)
            self.assertFalse(diagnostics["ResolutionClaim"])

    def test_missing_duplicate_malformed_events_fail_before_particle_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root, 2)
            complete = log.read_text()
            output = root / "particles.csv"
            for bad in (complete.splitlines()[0] + "\n", complete + complete.splitlines()[0] + "\n",
                        "TRACE: detector_crossing malformed\n"):
                with self.subTest(log=bad):
                    log.write_text(bad)
                    with self.assertRaises(ValueError):
                        calculate(SimionDetectorAnalysisRequest(log, ion, output, "test", "fixed", 40))
                    self.assertFalse(output.exists())
            log.write_text(complete.splitlines()[0] + "\n")
            diagnostics = calculate(SimionDetectorAnalysisRequest(log, ion, output, "test", "fixed", 40, True))
            self.assertEqual(diagnostics["UnobservedParticleIds"], [2])

    def test_candidate_uses_exact_existing_guarded_flight_request_and_no_postprocess_on_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            log.unlink()
            iob = root / "simion/model.iob"
            iob.parent.mkdir()
            iob.write_text("inert")
            closure = {"code_root": str(root / "inputs/code"), "runtime": {"python_executable": sys.executable}}
            plan = dict(run_root=str(root), run_id="fixture", context_sha256="a" * 64,
                        store_capacity_session_path=str(root / "session.json"))
            managed = mock.Mock(side_effect=RuntimeError("guard rejected runtime"))
            with mock.patch("msplatform.workflows.oa_candidate.candidate_simion_stage.frozen_source_path",
                            return_value="frozen/run_candidate_flight.ps1"):
                with self.assertRaisesRegex(RuntimeError, "guard rejected"):
                    execute_n100_flight(plan, closure, simion_exe=sys.executable, iob=iob, ion=ion,
                        runtime_receipt=root / "runtime.json", runtime=SimpleNamespace(_run_managed_stage_command=managed))
            args = managed.call_args.args
            self.assertEqual(args[4], "oatof_candidate_flight_process_result")
            command = args[0]
            self.assertIn("-StoreCapacitySessionPath", command)
            self.assertEqual(command[command.index("-RepositoryRoot") + 1], closure["code_root"])
            request = load_json(root / "logs/candidate_n100_flight_request.json")
            self.assertEqual(request["argv"], ["--default-num-particles", "100", "--nogui", "fly",
                "--trajectory-quality", "8", "--retain-trajectories", "0", "--particles", str(ion.resolve()),
                "--adjustable", "trajectory_quality=8", "--adjustable", "trajectory_log_enable=1", str(iob.resolve())])
            self.assertEqual(request["context_sha256"], plan["context_sha256"])
            self.assertEqual(request["run_id"], plan["run_id"])
            self.assertEqual(request["cwd"], str(iob.parent.resolve()))
            self.assertFalse((root / "results/simion_particles.csv").exists())

    def test_native_request_uses_public_execution_projection_without_resolving_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            log.unlink()
            iob = root / "model.iob"
            iob.write_text("inert")
            alias = root.parent / (root.name + "-execution")
            plan = dict(run_root=str(root), run_id="fixture", context_sha256="a" * 64,
                        store_capacity_session_path=str(root / "session.json"))
            closure = {"code_root": str(root / "inputs/code"), "runtime": {"python_executable": sys.executable}}
            with mock.patch.dict(os.environ, MASS_SPECTROMETRY_RUN_DIRECTORY=str(root),
                                 MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY=str(alias)):
                with mock.patch("msplatform.workflows.oa_candidate.candidate_simion_stage.frozen_source_path",
                                return_value="frozen/run_candidate_flight.ps1"):
                    with self.assertRaisesRegex(RuntimeError, "stop"):
                        execute_n100_flight(plan, closure, simion_exe=sys.executable, iob=iob, ion=ion,
                            runtime_receipt=root / "runtime.json", runtime=SimpleNamespace(
                                _run_managed_stage_command=mock.Mock(side_effect=RuntimeError("stop"))))
            request = load_json(root / "logs/candidate_n100_flight_request.json")
            self.assertEqual(request["cwd"], str(alias))
            self.assertEqual(request["argv"][-1], str(alias / "model.iob"))
            self.assertEqual(request["stdout"], str(alias / "logs/simion_n100.log"))

    def test_real_frozen_calculation_preserves_source_and_binds_transport_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            original = (ion.read_bytes(), log.read_bytes())
            iob, contract = root / "model.iob", root / "geometry.json"
            iob.write_text("inert")
            contract.write_text("{}")
            closure = freeze_candidate_source_closure(root / "inputs/code", root / "artifacts",
                Path(sys.executable), science_root=REPO)
            def run(command, path, environment):
                result = subprocess.run(command, cwd=root, env=dict(os.environ, **environment),
                    capture_output=True, text=True, timeout=45)
                path.write_text(result.stdout + result.stderr)
                if result.returncode:
                    raise RuntimeError(result.stdout + result.stderr)
            kwargs = dict(iob=iob, ion=ion, contract=contract, particle_csv=root / "results/particles.csv",
                diagnostics=root / "results/diagnostics.json", summary=root / "results/summary.json",
                detector_radius_mm=40, runtime=SimpleNamespace(_run_command=run))
            (root / "results").mkdir()
            analyze_n100_transport({"run_root": str(root)}, closure, **kwargs)
            report = load_json(kwargs["summary"])
            self.assertEqual([report[key] for key in ("emitted", "crossed", "hit")], [100, 100, 100])
            self.assertEqual(report["trajectory_quality"], 8)
            self.assertEqual((ion.read_bytes(), log.read_bytes()), original)
            self.assertFalse(list((root / "inputs/code").rglob("*.pyc")))
            # The surviving, actually frozen technical action rejects an
            # unverified private runtime before it can acquire a flight lease.
            flight_root = root / "flight"
            flight_root.mkdir()
            flight_ion, flight_log = source(flight_root)
            flight_log.unlink()
            flight_iob = flight_root / "model.iob"
            flight_iob.write_text("inert")
            runtime_receipt = flight_root / "runtime.json"
            runtime_receipt.write_text('{"schema_version":1,"role":"unverified"}')
            def reject_unverified(command, log_path, *unused):
                result = subprocess.run(command, cwd=root,
                    env=dict(os.environ, MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(root / "host.sqlite3")),
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                log_path.write_text(result.stdout + result.stderr)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Flight request does not bind a verified private runtime", result.stderr)
                raise RuntimeError("actual frozen flight rejected unverified runtime")
            with self.assertRaisesRegex(RuntimeError, "actual frozen flight rejected"):
                execute_n100_flight(dict(run_root=str(flight_root), run_id="fixture",
                    context_sha256="a" * 64, store_capacity_session_path=str(root / "session.json")),
                    closure, simion_exe=sys.executable, iob=flight_iob, ion=flight_ion,
                    runtime_receipt=runtime_receipt,
                    runtime=SimpleNamespace(_run_managed_stage_command=reject_unverified))
            self.assertFalse((flight_root / "logs/simion_flight_completion.json").exists())
            missing = copy.deepcopy(closure)
            missing["sources"] = [row for row in missing["sources"]
                                  if row["source_id"] != "src/msplatform/compute/oa_simion_detector.py"]
            with self.assertRaisesRegex(ValueError, "missing or extra"):
                analyze_n100_transport({"run_root": str(root)}, missing, **kwargs)
            duplicate = copy.deepcopy(closure)
            duplicate["sources"].append(duplicate["sources"][0])
            with self.assertRaisesRegex(ValueError, "duplicate frozen"):
                analyze_n100_transport({"run_root": str(root)}, duplicate, **kwargs)
            mixed = copy.deepcopy(closure)
            old_id = "src/msplatform/adapters/simion/resources/run_n100_transport.ps1"
            old = root / "inputs/code" / old_id
            old.write_text("# inert historical source identity, never executed\n")
            mixed["sources"].append(dict(file_record(old, "required_evidence"), source_id=old_id))
            with self.assertRaisesRegex(ValueError, "both historical and current"):
                analyze_n100_transport({"run_root": str(root)}, mixed, **kwargs)
            old.unlink()
            current = root / "inputs/code/src/msplatform/compute/oa_simion_detector.py"
            current.write_text(current.read_text() + "\n# changed\n")
            with self.assertRaisesRegex(ValueError, "frozen candidate source changed"):
                analyze_n100_transport({"run_root": str(root)}, closure, **kwargs)
