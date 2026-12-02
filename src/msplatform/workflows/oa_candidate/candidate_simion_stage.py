"""Frozen SIMION Candidate construction and scientific completion checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.inputs import python_import_roots
from msplatform.compute.oa_acceptance import TransportAcceptanceRequest, assess_transport_files
from msplatform.contracts.particle_count_policy import validate_standard_particle_count
from msplatform.workflows.oa_candidate.candidate_source_closure import frozen_source_path, verify_candidate_source_closure

def _nonformal_template(stage: dict[str, Any], plan: dict[str, Any]) -> Path:
    if stage.get("status") == "blocked_requires_explicit_nonformal_template":
        raise RuntimeError("candidate SIMION stage is blocked until an explicit non-Formal template is frozen")
    record = stage.get("template_input")
    if not isinstance(record, dict):
        raise RuntimeError("candidate SIMION template input is missing")
    run_inputs = (Path(plan["run_root"]) / "inputs").resolve()
    if record.get("role") != "oa_tof_candidate_simion_layout_template":
        raise RuntimeError("candidate SIMION template has an unsupported role")
    files = record.get("files")
    if not isinstance(files, dict) or set(files) != {"iob", "con"}:
        raise RuntimeError("candidate SIMION template requires frozen IOB and CON records")
    verified: dict[str, Path] = {}
    for suffix, item in files.items():
        path = Path(item.get("path", "")).resolve() if isinstance(item, dict) else Path()
        if not path.is_file() or run_inputs not in path.parents:
            raise RuntimeError("candidate SIMION template must be a frozen run input")
        if sha256(path).lower() != str(item.get("sha256", "")).lower():
            raise RuntimeError("candidate SIMION template changed after freezing")
        prohibited = {"formal", "archive", "history"}
        if prohibited.intersection(part.lower() for part in path.parts):
            raise RuntimeError(
                "candidate SIMION template must not reference a Formal, archive, or history path"
            )
        if path.suffix.lower() != f".{suffix}":
            raise RuntimeError("candidate SIMION template file suffix is invalid")
        verified[suffix] = path
    if verified["iob"].with_suffix(".con").name != verified["con"].name or verified["iob"].parent != verified["con"].parent:
        raise RuntimeError("candidate SIMION IOB and CON template bundle names do not match")
    registration_run_id = str(record.get("registration_run_id", ""))
    registration_record = record.get("registration_manifest", {})
    registration_manifest = Path(str(registration_record.get("path", ""))).resolve()
    registration_sha = str(registration_record.get("sha256", ""))
    registration_document = load_json(registration_manifest)
    if (
        not registration_manifest.is_file()
        or run_inputs not in registration_manifest.parents
        or not registration_sha
        or sha256(registration_manifest).lower() != registration_sha.lower()
        or registration_document.get("run_id") != registration_run_id
        or registration_document.get("status") != "success"
    ):
        raise RuntimeError("candidate SIMION template registration evidence changed after preparation")
    return verified["iob"]

def execute_simion_stage(stage: dict[str, Any], plan: dict[str, Any], simion_exe: str, *, runtime: Any) -> dict[str, Any]:
    """Execute the declared frozen SIMION stage using owner-managed processes."""
    from .candidate_stage_execution import _powershell, _require_pass_report
    _run_managed_stage_command = runtime._run_managed_stage_command
    closure = plan.get("execution_source_closure")
    if closure is not None:
        verify_candidate_source_closure(closure)
    run_root = Path(plan["run_root"])
    logs = run_root / "logs"
    template = _nonformal_template(stage, plan)
    if closure is None:
        raise RuntimeError("candidate source closure is required")
    from .prepare_candidate_run import verify_prepared_particle_source
    verify_prepared_particle_source(plan)
    artifact_project_root = run_root.resolve().parent.parent
    arguments = [
        "-OutputDir",
        stage["output_dir"],
        "-ArtifactProjectRoot",
        str(artifact_project_root),
        "-RunId",
        plan["run_id"],
        "-ContractPath",
        stage["contract_path"],
        "-CandidateBaselinePath",
        stage["baseline_path"],
        "-CandidateTextDir",
        stage["text_dir"],
        "-SimionExe",
        simion_exe,
        "-DeferRunFinalization",
        "-TemplateIob",
        str(template),
        "-ParticleSeed",
        str(plan.get("run_instance", {}).get("particle_source_seed", "")),
        "-SourceIonPath", plan["candidate_inputs"]["candidate_particle_table"]["path"],
        "-StoreCapacitySessionPath", plan["store_capacity_session_path"],
        "-ComponentPlanPath", plan["component_plan_path"],
        "-CompletionPath", str(logs / "simion_build_completion.json"),
        "-ContextSha256", plan["context_sha256"],
        "-ParticleCount", "100",
    ]
    if plan.get("producer_handoff_path"):
        arguments.extend(["-ProducerHandoffPath", plan["producer_handoff_path"]])
    _run_managed_stage_command(
        _powershell(
            frozen_source_path(closure, "src/msplatform/adapters/simion/resources/build_oatof_simion_runtime.ps1"), arguments
        ),
        logs / "simion_build.log",
        plan, logs / "simion_build_completion.json", "oatof_component_build_completion",
    )
    iob = Path(stage["output_dir"]) / "oatof_ideal_grounded.iob"
    runtime_report = Path(stage["output_dir"]) / "build_logs" / "canonical_iob_verification.txt"
    _require_pass_report(runtime_report)
    summary = Path(stage["output_dir"]) / "stage_summary.json"
    if load_json(summary).get("status") != "success":
        raise RuntimeError("SIMION candidate stage summary did not pass")
    ion_n100 = Path(stage["output_dir"]) / "oatof_comsol_524amu_gaussian_N100.ion"
    if not ion_n100.is_file():
        raise RuntimeError(f"SIMION candidate N=100 particle table is missing: {ion_n100}")
    particle_count = sum(1 for line in ion_n100.read_text(encoding="utf-8").splitlines() if line.strip())
    validate_standard_particle_count(particle_count)
    if particle_count != 100:
        raise RuntimeError("oa-TOF candidate workflow requires the N=100 functional tier")
    resolved_contract = load_json(Path(stage["contract_path"]))
    detector_radius_mm = resolved_contract["simion_detector_marker"]["active_radius_mm"]
    particle_csv = run_root / "results" / "simion_particles.csv"
    diagnostics = run_root / "results" / "simion_transport_diagnostics.json"
    transport_summary = run_root / "results" / "simion_transport_summary.json"
    execute_n100_flight(
        plan, closure, simion_exe=simion_exe, iob=iob, ion=ion_n100,
        runtime_receipt=Path(stage["output_dir"]) / "simion_runtime_receipt.json",
        runtime=runtime,
    )
    analyze_n100_transport(
        plan, closure, iob=iob, ion=ion_n100, contract=Path(stage["contract_path"]),
        particle_csv=particle_csv, diagnostics=diagnostics, summary=transport_summary,
        detector_radius_mm=detector_radius_mm, runtime=runtime,
    )
    assess_transport_files(TransportAcceptanceRequest(
        transport_summary=transport_summary, source=ion_n100, particles=particle_csv,
        expected_particle_count=100, expected_trajectory_quality=8))
    return {
        "iob": str(iob),
        "ion_n100": str(ion_n100),
        "stage_summary": str(summary),
        "runtime_report": str(runtime_report),
        "transport_summary": str(transport_summary),
        "particle_csv": str(particle_csv),
        "transport_diagnostics": str(diagnostics),
    }


def execute_n100_flight(plan: dict, closure: dict, *, simion_exe: str, iob: Path,
                        ion: Path, runtime_receipt: Path, runtime: Any) -> None:
    """Use the existing guarded private-runtime action with the original N100/Q8 argv."""
    from .candidate_stage_execution import _powershell
    from msplatform.execution.run_paths import project_native_run_path
    def native(path: Path) -> str:
        return project_native_run_path(str(path.resolve()))
    logs = Path(plan["run_root"]) / "logs"
    particle_csv = Path(plan["run_root"]) / "results/simion_particles.csv"
    for path in (logs / "simion_n100.log", logs / "simion_n100.stderr.log",
                 logs / "simion_flight_completion.json", particle_csv,
                 Path(plan["run_root"]) / "results/simion_transport_diagnostics.json",
                 Path(plan["run_root"]) / "results/simion_transport_summary.json"):
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise RuntimeError(f"Refusing to overwrite SIMION transport output: {path}")
    for path in (Path(simion_exe), iob, ion):
        if not path.is_file():
            raise RuntimeError(f"Required SIMION transport input is missing: {path}")
    request_path = logs / "candidate_n100_flight_request.json"
    if request_path.exists():
        raise RuntimeError("Candidate N100 flight request already exists")
    write_json_atomic(request_path, {
        "schema_version": 1, "role": "oatof_candidate_flight_request",
        "executable": str(Path(simion_exe).resolve()),
        "argv": ["--default-num-particles", "100", "--nogui", "fly",
                 "--trajectory-quality", "8", "--retain-trajectories", "0",
                 "--particles", native(ion), "--adjustable", "trajectory_quality=8",
                 "--adjustable", "trajectory_log_enable=1", native(iob)],
        "cwd": native(iob.parent), "stdout": native(logs / "simion_n100.log"),
        "stderr": native(logs / "simion_n100.stderr.log"),
        "result_receipt": native(logs / "simion_flight_completion.json"),
        "warning_seconds": 1800, "context_sha256": plan["context_sha256"],
        "run_id": plan["run_id"], "case_id": "design_candidate", "mode": "native",
    })
    runtime._run_managed_stage_command(
        _powershell(frozen_source_path(closure, "src/msplatform/adapters/simion/resources/run_candidate_flight.ps1"), [
            "-ExecutionRequestPath", str(request_path), "-RuntimeReceiptPath", str(runtime_receipt),
            "-StoreCapacitySessionPath", plan["store_capacity_session_path"],
            "-PythonExe", closure["runtime"]["python_executable"],
            "-RepositoryRoot", str(closure["code_root"]),
        ]), logs / "simion_transport_launcher.log", plan,
        logs / "simion_flight_completion.json", "oatof_candidate_flight_process_result",
    )


def analyze_n100_transport(plan: dict, closure: dict, *, iob: Path, ion: Path, contract: Path,
                           particle_csv: Path, diagnostics: Path, summary: Path,
                           detector_radius_mm: float, runtime: Any) -> None:
    """Calculate from frozen source, then bind the existing finite-transport evidence."""
    from .candidate_comsol_stage import _FROZEN_PYTHON_BOOTSTRAP
    verify_candidate_source_closure(closure)
    if any(item.get("source_id", "").endswith("/run_n100_transport.ps1") for item in closure["sources"]):
        raise ValueError("SIMION analysis declares both historical and current transport producers")
    required = ("src/msplatform/compute/oa_simion_detector.py",
                "src/msplatform/compute/api.py", "src/msplatform/compute/__init__.py",
                "src/msplatform/adapters/simion/detector_census.py",
                "src/msplatform/analysis/detector_census.py")
    for source_id in required:
        frozen_source_path(closure, source_id)
    code_root = Path(closure["code_root"])
    payload = dict(log_path=str(Path(plan["run_root"]) / "logs/simion_n100.log"),
        ion_path=str(ion), particle_csv=str(particle_csv), mode="candidate_n100_transport",
        distribution="fixedN100", detector_radius_mm=detector_radius_mm)
    runtime._run_command([
        closure["runtime"]["python_executable"], "-I", "-B", "-c",
        _FROZEN_PYTHON_BOOTSTRAP +
        "import json\n"
        "from msplatform.compute.oa_simion_detector import SimionDetectorAnalysisRequest\n"
        "from msplatform.adapters.simion import detector_census\n"
        "from msplatform.compute.api import calculate\n"
        "check_frozen_core()\n"
        "data=json.loads(sys.argv[2])\n"
        "for key in ('log_path','ion_path','particle_csv'): data[key]=Path(data[key])\n"
        "result=calculate(SimionDetectorAnalysisRequest(**data))\n"
        "check_frozen_core()\n"
        "Path(sys.argv[3]).write_text(json.dumps(result,indent=2,allow_nan=False)+'\\n',encoding='utf-8')\n",
        str(code_root), json.dumps(payload), str(diagnostics),
    ], Path(plan["run_root"]) / "logs/simion_detector_analysis.log",
       {"PYTHONPATH": os.pathsep.join(python_import_roots(code_root)), "PYTHONDONTWRITEBYTECODE": "1"})
    census = load_json(diagnostics)
    if any(census.get(key) != 100 for key in ("Emitted", "Crossed", "Hit")):
        raise RuntimeError("SIMION N=100 transport census failed")
    def record(path: Path) -> dict:
        return {"path": str(path.resolve()), "sha256": sha256(path).upper()}
    write_json_atomic(summary, {
        "schema_version": 1, "role": "oa_tof_simion_n100_transport_summary", "status": "success",
        "expected_particle_count": 100, "trajectory_quality": 8,
        "detector_radius_mm": detector_radius_mm,
        "emitted": census["Emitted"], "crossed": census["Crossed"], "hit": census["Hit"],
        "iob": record(iob), "ion": record(ion), "resolved_contract": record(contract),
        "particle_csv": record(particle_csv), "diagnostics": record(diagnostics),
    })
