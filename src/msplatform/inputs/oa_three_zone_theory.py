"""Explicit three-zone theory author admission and package source authority."""
from __future__ import annotations
from pathlib import Path
from contextlib import contextmanager, ExitStack
from typing import Any, Mapping
from importlib.resources import files
from msplatform.contracts.machine_contracts import load_json, validate_schema
from msplatform.io.file_identity import repository_text_sha256, guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record, record_path, require_completed_terminal_publication

CAMPAIGN_SCHEMA = "oatof_three_zone_solver_free_funnel.schema.json"

ACCELERATOR_AUTHORITY_PATHS = {
    "accelerator_two_zone_theory": "src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py",
    "accelerator_three_zone_theory": "src/msplatform/components/orthogonal_accelerator/three_zone_ideal_theory.py",
    "accelerator_geometry": "src/msplatform/components/orthogonal_accelerator/two_zone_geometry.py",
}

TOF_AUTHORITY_PATHS = {
    "three_zone_theory": "src/msplatform/components/single_reflection_oa_tof/three_zone_ideal_theory.py",
    "three_zone_root_solver": "src/msplatform/components/single_reflection_oa_tof/three_zone_ideal_root_solver.py",
}

DESIGN_AUTHORITY_PATHS = {
    "three_zone_oracle": "src/msplatform/assembly/models/oa_tof/three_zone_oracle.py",
    "baseline": "src/msplatform/components/single_reflection_oa_tof/config/baseline.json",
    "resolved_geometry": "src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json",
    "analysis_contract": "src/msplatform/components/single_reflection_oa_tof/config/analysis_contract.json",
    "two_zone_theory": "src/msplatform/assembly/models/oa_tof/accelerator_reflectron.py",
    "reflectron_theory": "src/msplatform/components/single_reflection_tof/reflectron_theory.py",
    "three_zone_numeric_execution": "src/msplatform/workflows/oa_tof_design/three_zone_theory_numeric_execution.py",
    "three_zone_experiment": "src/msplatform/workflows/oa_tof_design/three_zone_theory_experiment.py",
    "three_zone_cli": "src/msplatform/workflows/oa_tof_design/run_theory.py",
}

def theory_authority_path(relative_path: str, label: str) -> Path:
    relative = Path(relative_path)
    if relative.parts[:2] != ("src", "msplatform") or ".." in relative.parts:
        raise ValueError(f"{label} authority must be a package-relative source")
    path = Path(str(files("msplatform").joinpath(*relative.parts[2:]))).resolve()
    if not path.is_file():
        raise ValueError(f"{label} authority is missing: {path}")
    return path

def verify_theory_authority(record: Mapping[str, Any], label: str) -> Path:
    path = theory_authority_path(str(record["path"]), label)
    canonical = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    if len(canonical) != int(record["bytes"]):
        raise ValueError(f"{label} authority byte count differs")
    if repository_text_sha256(path) != str(record["sha256"]).upper():
        raise ValueError(f"{label} authority SHA-256 differs")
    return path

def load_three_zone_theory_campaign(campaign_path: Path) -> dict[str, Any]:
    """Load a campaign and fail closed on schema or authority drift."""

    campaign = load_json(campaign_path)
    validate_schema(campaign, CAMPAIGN_SCHEMA)
    if campaign["status"] != "authorized":
        raise ValueError("three-zone theory campaign is not an authorized execution contract")
    if campaign["stage_execution_mode"] != "single_stage_only":
        raise ValueError("three-zone theory campaign must remain single-stage-only")
    if campaign["solver_execution_allowed"]:
        raise ValueError("solver execution cannot be enabled in this workflow")
    for label, expected_path in ACCELERATOR_AUTHORITY_PATHS.items():
        record = campaign["authorities"].get(label)
        if record is None or record.get("path") != expected_path:
            raise ValueError(f"missing or invalid accelerator provider authority: {label}")
    for label, expected_path in TOF_AUTHORITY_PATHS.items():
        record = campaign["authorities"].get(label)
        if record is None or record.get("path") != expected_path:
            raise ValueError(f"missing or invalid TOF implementation authority: {label}")
    for label, expected_path in DESIGN_AUTHORITY_PATHS.items():
        record = campaign["authorities"].get(label)
        if ((label == "three_zone_oracle" and record is None)
                or (record is not None and record.get("path") != expected_path)):
            raise ValueError(f"missing or invalid design implementation authority: {label}")
    for label, record in campaign["authorities"].items():
        verify_theory_authority(record, label)
    return campaign


@contextmanager
def capture_ideal_selection(configuration_path: Path, run_manifest_path: Path, selected_result_path: Path):
    """Hold explicit successful theory evidence and each selected member before parsing."""
    with ExitStack() as held:
        manifest_record=file_record(run_manifest_path.resolve())
        supplied=file_record(configuration_path.resolve())
        for record in (manifest_record,supplied):
            held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        require_completed_terminal_publication(run_manifest_path)
        manifest=load_json(run_manifest_path)
        if (manifest.get('role')!='simulation_run_manifest' or manifest.get('status')!='success'
                or manifest.get('project')!='single_reflection_oa_tof_mass_analyzer' or manifest.get('mode')!='ideal_acceptance_theory'):
            raise ValueError('parent must be a successful ideal_acceptance_theory run')
        parent=run_manifest_path.resolve().parent
        paths={}
        records={}
        for name in ('experiment','reference_config'):
            record=manifest.get('inputs',{}).get(name)
            if not isinstance(record,dict):
                raise ValueError('parent manifest input is missing: '+name)
            path=record_path(record,base_dir=parent)
            try:
                held.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
            except ValueError as error:
                raise ValueError(f'parent {name}: {error}') from error
            verify_record(name,record,base_dir=parent)
            paths[name]=path;records[name]=file_record(path)
        verify_record('supplied configuration',dict(manifest['inputs']['experiment'],path=str(configuration_path.resolve())))
        selected_records=[record for record in manifest.get('outputs',[])
            if record_path(record,base_dir=parent)==selected_result_path.resolve()]
        if len(selected_records)!=1:
            raise ValueError('parent manifest must bind exactly one selected result')
        selected_record=selected_records[0]
        held.enter_context(guarded_file_identity(selected_result_path,expected_bytes=selected_record['bytes'],expected_sha256=selected_record['sha256']))
        verify_record('selected result',selected_record,base_dir=parent)
        compact=lambda record:{key:record[key] for key in ('path','bytes','sha256')}
        yield (load_json(paths['experiment']),load_json(paths['reference_config']),load_json(selected_result_path),
            compact(records['experiment']),compact(manifest_record),compact(file_record(selected_result_path.resolve())))
