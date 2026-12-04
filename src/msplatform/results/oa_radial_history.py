"""Read exact sealed radial predecessors; never produce or replay a flight."""
from __future__ import annotations
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import load_json
from msplatform.io.manifest_records import require_completed_terminal_publication

PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


RUN_ROLE = "oatof_radial_compaction_run_config"


LEGACY_FROZEN_INPUTS = (
    "campaign", "baseline", "solver_numerics", "mode", "reference_summary",
    "reference_particles",
    "candidate_runtime", "template_registration_config", "template_registration_summary",
    "template_registration_manifest", "template_registration_report", "template_iob", "template_con",
)


LAYOUT_MEMBER_INPUTS = {
    'iob': 'template_iob', 'con': 'template_con',
    'flight_tube_ground_pa0': 'template_flight_tube_ground_pa0',
    'reflectron_pa0': 'template_reflectron_pa0',
    'accelerator_pa0': 'template_accelerator_pa0',
    'detector_ground_pa0': 'template_detector_ground_pa0',
}
FROZEN_INPUTS = (*LEGACY_FROZEN_INPUTS[:6], 'layout_registration_manifest',
    'layout_structure_report', *LAYOUT_MEMBER_INPUTS.values())


HISTORICAL_ANALYSIS_ONLY_SOURCES = frozenset({
    "src/msplatform/workflows/oa_tof_design/solver_diagnostics.py",
    "src/msplatform/workflows/oa_tof_design/radial_analysis.py",
    "src/msplatform/applications/oa_solver_diagnostics.py",
    "src/msplatform/results/radial_detector_csv.py",
})


ANALYSIS_ONLY_SOURCES = frozenset({
    "src/msplatform/analysis/peak_metrics.py",
    "src/msplatform/analysis/detector_census.py",
    "src/msplatform/adapters/simion/detector_census.py",
    "src/msplatform/applications/oa_recorded_census.py",
    "src/msplatform/inputs/oa_simion_detector.py",
    "src/msplatform/analysis/oa_solver_diagnostics.py",
    "src/msplatform/adapters/simion/field_report.py",
    "src/msplatform/analysis/particle_state_comparison.py",
    "src/msplatform/applications/oa_radial_analysis.py",
    "src/msplatform/results/oa_radial_particles.py",
    "src/msplatform/analysis/spectra/__init__.py",
    "src/msplatform/analysis/spectra/widths.py",
})


def _same_flight_dependencies(current: dict[str, Any], parent: dict[str, Any]) -> bool:
    """Compare frozen inputs and all native dependencies, excluding pure analyzers."""
    if {k: v for k, v in current.items() if k != "sources"} != {
        k: v for k, v in parent.items() if k != "sources"
    }:
        return False
    current_sources = {name: value for name, value in current["sources"].items()
                       if name not in ANALYSIS_ONLY_SOURCES | HISTORICAL_ANALYSIS_ONLY_SOURCES}
    parent_sources = {name: value for name, value in parent["sources"].items()
                      if name not in ANALYSIS_ONLY_SOURCES | HISTORICAL_ANALYSIS_ONLY_SOURCES}
    return current_sources == parent_sources


def _read_parent(parent: Path, *, validate_run_id, verify_record, verify_oa_source_closure) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Accept only a published predecessor, never a live or historical bare directory."""
    parent = parent.resolve(strict=True)
    require_completed_terminal_publication(parent / "run_manifest.json")
    manifest = load_json(parent / "run_manifest.json")
    config = load_json(parent / "run_config.json")
    summary = load_json(parent / "summary.json")
    if (
        config.get("role") != RUN_ROLE or type(config.get("recovery_protocol_version")) is not int
        or config["recovery_protocol_version"] not in (1, 2)
        or config.get("project") != PROJECT_ID or config.get("run_id") != parent.name
        or manifest.get("role") != "simulation_run_manifest"
        or manifest.get("run_id") != parent.name or manifest.get("project") != PROJECT_ID
        or manifest.get("status") not in {"success", "failed", "interrupted"}
        or summary.get("role") != "oatof_radial_compaction_campaign_summary"
        or summary.get("run_id") != parent.name
        or summary.get("status") != manifest.get("status")
        or summary.get("writers_stopped") is not True
    ):
        raise ValueError("predecessor is not a published radial campaign with stopped writers")
    validate_run_id(parent.name)
    if Path(manifest["run_config"]["path"]).resolve() != parent / "run_config.json":
        raise ValueError("predecessor run_config path differs")
    verify_record("predecessor run_config", manifest["run_config"])
    bound = {Path(item["path"]).resolve(): item for item in manifest["outputs"]}
    summary_record = bound.get(parent / "summary.json")
    if summary_record is None:
        raise ValueError("predecessor summary is not manifest-bound")
    verify_record("predecessor summary", summary_record)
    frozen_inputs = LEGACY_FROZEN_INPUTS if config['recovery_protocol_version'] == 1 else (*FROZEN_INPUTS, 'layout_reference')
    for name in (*frozen_inputs, "recovery_context", "execution_source_closure"):
        record = manifest.get("inputs", {}).get(name)
        if not isinstance(record, dict) or Path(record["path"]).resolve() != Path(config["inputs"][name]).resolve():
            raise ValueError(f"predecessor frozen input is not bound: {name}")
        verify_record(f"predecessor {name}", record)
    if config['recovery_protocol_version'] == 2:
        if load_json(Path(config['inputs']['layout_reference'])) != config.get('layout_reference'):
            raise ValueError('predecessor frozen layout reference differs')
    verify_oa_source_closure(load_json(Path(config["inputs"]["execution_source_closure"])))
    return config, summary, manifest



CURRENT_INDEX_ROLE = 'oa_tof_radial_compaction_result_index'


def radial_result_index(*, summary, inputs, recovery_context, layout_reference, prepared_manifest, case_stages):
    """Encode a small scientific comparison index; it owns no execution or recovery."""
    from msplatform.io.manifest_records import validate_file_record
    if (not isinstance(summary,dict) or summary.get('status') not in {'success','failed','interrupted','cancelled'}
            or summary.get('role') != 'oatof_radial_compaction_campaign_summary'):
        raise ValueError('radial result index lacks its scientific outcome')
    for key,record in [*inputs.items(),*case_stages.items(),('prepared_manifest',prepared_manifest)]:
        value=validate_file_record(record,'radial result '+key)
        if not Path(value['path']).is_absolute():raise ValueError('radial result reference must be absolute')
    if (not isinstance(layout_reference,dict) or set(layout_reference)!={'manifest','product_id'}
            or not isinstance(recovery_context,dict)):
        raise ValueError('radial result index source identity differs')
    return dict(schema_version=2,role=CURRENT_INDEX_ROLE,project=PROJECT_ID,status=summary['status'],
        summary=summary,inputs=inputs,recovery_context=recovery_context,layout_reference=layout_reference,
        prepared_manifest=prepared_manifest,case_stages=case_stages)


def read_current_radial_result_index(manifest_record, *, inspect_run):
    """Read only an actual Store-published comparison and its exactly bound small index.

    This is not an alternate Run manifest or an executable campaign. The caller
    separately claims every selected native Stage before reuse.
    """
    import json
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import record_path,validate_file_record
    record=validate_file_record(manifest_record,'radial comparison Store manifest')
    path=record_path(record).resolve(strict=True)
    if not path.is_absolute() or path.name!='run_manifest.json':
        raise ValueError('current radial result requires its canonical Store manifest')
    with guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']):
        manifest=json.loads(path.read_text(encoding='utf-8-sig'))
        if (type(manifest.get('schema_version')) is not int or manifest['schema_version']!=1
                or manifest.get('execution_status') not in {'succeeded','failed','cancelled'}
                or Path(inspect_run(manifest.get('run_id'))).resolve()!=path.parent):
            raise ValueError('radial comparison is not its published Store owner')
        member='results/radial_result_index.json';identity=manifest.get('files',{}).get(member)
        if not isinstance(identity,dict):raise ValueError('radial comparison lacks its bound result index')
        index_path=path.parent/member
        with guarded_file_identity(index_path,expected_bytes=identity['bytes'],expected_sha256=identity['sha256']):
            document=json.loads(index_path.read_text(encoding='utf-8-sig'))
            required={'schema_version','role','project','status','summary','inputs','recovery_context',
                      'layout_reference','prepared_manifest','case_stages'}
            if (set(document)!=required or type(document.get('schema_version')) is not int
                    or document['schema_version']!=2 or document.get('role')!=CURRENT_INDEX_ROLE
                    or document.get('project')!=PROJECT_ID):
                raise ValueError('unsupported current radial scientific index')
            expected=radial_result_index(**{name:document[name] for name in
                ('summary','inputs','recovery_context','layout_reference','prepared_manifest','case_stages')})
            if expected!=document:raise ValueError('radial result index fields conflict')
            expected_execution='succeeded' if document['status']=='success' else 'cancelled' if document['status'] in {'interrupted','cancelled'} else 'failed'
            if manifest['execution_status']!=expected_execution:
                raise ValueError('radial scientific outcome conflicts with its Store publication')
            return document
