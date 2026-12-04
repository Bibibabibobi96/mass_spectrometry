"""Read only the exact archived OA GUI registration evidence; never select a new run input."""
from pathlib import Path
from msplatform.contracts.machine_contracts import load_json, sha256


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _registered_template_source_path(value: object, label: str, record_name: str) -> Path:
    """Resolve one registered template source path without accepting a missing spelling."""
    if not isinstance(value, str) or not value:
        raise ValueError(f"candidate SIMION template {record_name} path is missing: {label}")
    try:
        return Path(value).resolve(strict=True)
    except (OSError, RuntimeError, ValueError) as error:
        raise ValueError(
            f"candidate SIMION template {record_name} path is missing or unresolvable: {label}"
        ) from error

def read_historical_oa_template(template_run: Path, artifact_project_root: Path) -> dict[str, Path]:
    """Read only one recorded historical GUI registration, preserving its original identity."""
    run_root = template_run.resolve()
    runs_root = (artifact_project_root / "runs").resolve()
    if not _inside(run_root, runs_root) or run_root.parent != runs_root:
        raise ValueError("candidate SIMION template must be a direct artifacts/runs registration run")
    paths = {
        "run_config": run_root / "run_config.json",
        "summary": run_root / "summary.json",
        "manifest": run_root / "run_manifest.json",
        "runtime_report": run_root / "simion_layout_runtime_report.txt",
    }
    if any(not path.is_file() for path in paths.values()):
        raise ValueError("candidate SIMION template registration evidence is incomplete")
    config = load_json(paths["run_config"])
    summary = load_json(paths["summary"])
    manifest = load_json(paths["manifest"])
    if (
        config.get("role") != "oa_tof_simion_candidate_layout_template_build"
        or config.get("project") != "single_reflection_oa_tof_mass_analyzer"
        or config.get("mode") != "candidate_layout_template_build"
        or config.get("run_id") != run_root.name
        or config.get("template_role") != "oa_tof_candidate_simion_layout_template"
    ):
        raise ValueError("candidate SIMION template registration has an unsupported identity")
    if (
        summary.get("role") != "oa_tof_simion_candidate_layout_template_build_summary"
        or summary.get("status") != "success"
        or not summary.get("runtime_structure_verified")
        or summary.get("particle_fly_executed")
        or summary.get("recorded_release_modified")
        or manifest.get("status") != "success"
        or manifest.get("run_id") != run_root.name
    ):
        raise ValueError("candidate SIMION template registration is not a successful structure-only run")
    report = paths["runtime_report"].read_text(encoding="utf-8", errors="replace")
    if not all(token in report for token in ("STATUS=PASS", "INSTANCE_COUNT=4", "TEMPLATE_STRUCTURE_ONLY=true")):
        raise ValueError("candidate SIMION template runtime evidence is incomplete")
    inputs = config.get("inputs", {})
    hashes = config.get("input_sha256", {})
    manifest_inputs = manifest.get("inputs", {})
    result = {"registration_run": run_root, "registration_manifest": paths["manifest"]}
    for label, suffix in (("source_iob", ".iob"), ("source_con", ".con")):
        path = _registered_template_source_path(inputs.get(label), label, "config")
        expected = str(hashes.get(label, ""))
        recorded = manifest_inputs.get(label, {})
        if not isinstance(recorded, dict):
            raise ValueError(f"candidate SIMION template manifest record is invalid: {label}")
        recorded_path = _registered_template_source_path(recorded.get("path"), label, "manifest")
        if path != recorded_path:
            raise ValueError(f"candidate SIMION template config and manifest paths differ: {label}")
        if path.suffix.lower() != suffix:
            raise ValueError(f"candidate SIMION template source suffix is invalid: {label}")
        if not expected:
            raise ValueError(f"candidate SIMION template config SHA-256 is missing: {label}")
        actual = sha256(path).lower()
        if actual != expected.lower():
            raise ValueError(f"candidate SIMION template source SHA-256 changed: {label}")
        if str(recorded.get("sha256", "")).lower() != expected.lower():
            raise ValueError(f"candidate SIMION template manifest SHA-256 differs: {label}")
        if any(segment in path.as_posix().lower().split("/") for segment in ("formal", "archive", "history")):
            raise ValueError("candidate SIMION template registration references a prohibited source path")
        result[label] = path
    if result["source_iob"].with_suffix(".con").name != result["source_con"].name:
        raise ValueError("candidate SIMION template registration bundle basenames do not match")
    return result
