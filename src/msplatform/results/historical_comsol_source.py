"""Read stopped OA Candidate COMSOL evidence without changing its failed status."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.results.historical_run import HistoricalRun


class _OaFailedHistoricalRun(HistoricalRun):
    def output(self, relative: str):
        if Path(relative).suffix.lower() == '.mph':
            if self.manifest.get('mode') != 'design_candidate':
                raise ValueError('OA cold child cannot claim an original model')
            context_record = super().output(relative + '.postprocess.json')
            context = json.loads(Path(context_record['path']).read_text(encoding='utf-8-sig'))
            if (context.get('schema_version') != 1 or context.get('role') != 'oatof_saved_particle_solution'):
                raise ValueError('OA saved model context identity differs')
            save_state = context.get('model_save_state')
            if save_state is None:
                report = super().output('logs/comsol_build.txt')
                if ('STATUS=PASS' not in Path(report['path']).read_text(encoding='utf-8-sig').splitlines()
                        or any(item['observation']['returncode'] != 0 for item in self.native_operations)):
                    raise ValueError('OA saved model lacks successful final-save evidence')
            elif save_state not in {'raw_complete', 'gui_update_complete'}:
                raise ValueError('OA saved model final-save state is unknown')
            record = super().output(relative)
            if context.get('saved_model_bytes') != record['bytes']:
                raise ValueError('OA saved model byte count differs from context')
            return record
        return super().output(relative)


@contextmanager
def guard_oa_failed_historical_run(manifest_record: Mapping[str, Any], *,
        writer_validator: Callable[..., None]) -> Iterator[_OaFailedHistoricalRun]:
    """Protect a stopped historical OA Candidate or its COMSOL cold child.

    This is a read-only evidence guard, not a successful owner or scientific
    qualification. Callers hold each actually consumed input/output until done.
    The execution layer supplies its sole stopped-writer validator explicitly.
    """
    from msplatform.io.manifest_records import require_completed_terminal_publication
    record = validate_file_record(manifest_record, 'OA historical manifest')
    path = record_path(record)
    if not path.is_absolute() or path.name != 'run_manifest.json':
        raise ValueError('OA historical manifest identity differs')
    root = path.parent.resolve(strict=True)
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        require_completed_terminal_publication(path)
        manifest = json.loads(path.read_text(encoding='utf-8-sig'))
        project = 'single_reflection_oa_tof_mass_analyzer'
        mode = manifest.get('mode')
        if (manifest.get('role') != 'simulation_run_manifest' or manifest.get('status') != 'failed'
                or manifest.get('project') != project or mode not in {'design_candidate', 'candidate_comsol_postprocess'}
                or manifest.get('run_id') != root.name):
            raise ValueError('OA historical failed owner identity differs')
        config_record = validate_file_record(manifest.get('run_config'), 'OA historical run config')
        if record_path(config_record, base_dir=root) != root/'run_config.json':
            raise ValueError('OA historical config path differs')
        stack.enter_context(guarded_file_identity(root/'run_config.json', expected_bytes=config_record['bytes'],
                                                   expected_sha256=config_record['sha256']))
        config = json.loads((root/'run_config.json').read_text(encoding='utf-8-sig'))
        if config.get('run_id') != root.name or config.get('project') != project or config.get('mode') != mode:
            raise ValueError('OA historical run config identity differs')
        source = _OaFailedHistoricalRun(root, manifest, config, stack)
        request_record = source.input('execution_request')
        request = json.loads(Path(request_record['path']).read_text(encoding='utf-8-sig'))
        package = request.get('package', {})
        if (request.get('schema_version') != 1 or request.get('role') != 'run_artifact_workflow_request'
                or package.get('run_id') != root.name or package.get('project') != project or package.get('mode') != mode):
            raise ValueError('OA historical execution request identity differs')
        completion_record = source.output('results/execution_completion.json')
        completion = json.loads(Path(completion_record['path']).read_text(encoding='utf-8-sig'))
        def same(left, right):
            return all(left.get(key) == right.get(key) for key in ('path', 'bytes', 'sha256', 'exists'))
        if (completion.get('schema_version') != 1 or completion.get('role') != 'run_artifact_workflow_completion'
                or completion.get('run_id') != root.name or completion.get('project') != project
                or completion.get('status') != 'failed' or not same(completion.get('execution_request', {}), request_record)
                or not same(completion.get('run_config', {}), config_record)):
            raise ValueError('OA historical public completion differs')
        writer = completion['writer_completion']
        writer_validator(writers_stopped=True, expected_operation_ids=tuple(x['operation_id'] for x in writer['operations']),
            operations=writer['operations'], resource_releases=writer['resource_releases'],
            powershell_owner=True, require_process_identity=False)
        receipt_name = 'comsol_build_completion.json' if mode == 'design_candidate' else 'cold_postprocess_completion.json'
        native_record = source.output('logs/'+receipt_name)
        native = json.loads(Path(native_record['path']).read_text(encoding='utf-8-sig'))
        if (native.get('schema_version') != 1 or native.get('role') != 'comsol_launcher_completion'
                or native.get('run_id') != root.name or not isinstance(native.get('operations'), list)
                or not native['operations']):
            raise ValueError('OA historical native completion differs')
        release_id = Path(receipt_name).stem
        operations = [{'operation_id': release_id+'.'+item['operation_id'],
            'observation': item['observation'], 'resource_release_id': release_id} for item in native['operations']]
        releases = [{'release_id': release_id, 'completion_receipt': native}]
        writer_validator(writers_stopped=True, expected_operation_ids=tuple(x['operation_id'] for x in operations),
            operations=operations, resource_releases=releases, powershell_owner=True, require_process_identity=True)
        for item in operations:
            matching = [entry for entry in writer['operations'] if entry['operation_id'] == item['operation_id']]
            if (len(matching) != 1 or matching[0]['resource_release_id'] != release_id
                    or any(matching[0]['observation'].get(key) != item['observation'].get(key)
                           for key in ('exit_confirmed','returncode'))
                    or any(key in matching[0]['observation'] and matching[0]['observation'][key] != item['observation'].get(key)
                           for key in ('process_id','process_started_at_utc_ticks'))):
                raise ValueError('OA historical native operation is not bound by public completion')
        if releases[0] not in writer['resource_releases']:
            raise ValueError('OA historical native host release is not bound by public completion')
        source.native_operations = operations
        yield source


def read_sealed_two_zone_extraction_validation(report):
    """Interpret a report only after its published product/member source guard is held.

    Original sealed unversioned reports retain their recorded marker. This does
    not admit them as a current extraction request or current native output.
    """
    if not isinstance(report,dict):
        raise ValueError('sealed two-zone extraction report must be an object')
    if 'schema_version' not in report and 'role' not in report and 'two_zone_model_validation' not in report:
        marker=report.get('candidate_model_validation')
    elif (type(report.get('schema_version')) is int and report['schema_version']==2
            and report.get('role')=='oa_tof_two_zone_saved_extraction' and 'candidate_model_validation' not in report):
        marker=report.get('two_zone_model_validation')
    else:
        raise ValueError('unsupported sealed two-zone extraction report identity')
    if (marker!='passed' or report.get('parent_model_saved') is not False
            or any(type(report.get(key)) is not int or report[key]!=0 for key in ('native_particle_solve_count','native_field_solve_count'))
            or any(type(report.get(key)) is not int or report[key]!=100 for key in ('nP','nDet'))):
        raise ValueError('sealed two-zone extraction validation differs')
    return dict(particle_count=report['nP'],detected_particle_count=report['nDet'],
        native_particle_solve_count=0,native_field_solve_count=0,parent_model_saved=False)


def read_sealed_two_zone_context_identity(context):
    """Read recorded identity only while its sealed model/context source guard is held.

    Version 1 preserves the original label verbatim. It cannot authorize a fresh
    solve or GUI write; those paths require the current version 2 identity.
    """
    if not isinstance(context, dict) or type(context.get('schema_version')) is not int:
        raise ValueError('sealed two-zone context identity differs')
    if context['schema_version'] == 1:
        if context.get('role') != 'oatof_saved_particle_solution' or 'native_mode' in context:
            raise ValueError('sealed original two-zone context identity differs')
    elif context['schema_version'] == 2:
        if (context.get('role') != 'oa_tof_two_zone_saved_particle_solution'
                or context.get('native_mode') != 'oa_two_zone_comsol'
                or context.get('label') != 'OaTwoZoneN100'):
            raise ValueError('sealed current two-zone context identity differs')
    else:
        raise ValueError('unsupported sealed two-zone context version')
    return {'schema_version': context['schema_version'], 'role': context['role']}

def read_historical_detector_records(source, *, request_output, events_output, analysis_contract_input, geometry_input):
    """Select all actually consumed records while the caller holds its source guard."""
    return {"request": source.output(request_output), "events": source.output(events_output),
            "analysis_contract": source.input(analysis_contract_input), "geometry": source.input(geometry_input)}


def read_extracted_detector_records(artifact, reference):
    """Decode an already held native historical export; never start extraction."""
    if (artifact.metadata.get("scope") != "saved_solution_read_only"
            or artifact.metadata.get("native_particle_solve_count") != 0
            or artifact.metadata.get("native_field_solve_count") != 0
            or set(artifact.data_records) != {"events", "request", "report", "geometry", "analysis_contract", "saved_context"}):
        raise ValueError("historical detector export product differs")
    report = json.loads(artifact.data_path("report").read_text(encoding="utf-8-sig"))
    read_sealed_two_zone_extraction_validation(report)
    if (Path(str(report.get("model_path", ""))).resolve() != Path(artifact.metadata["source_model"]["path"]).resolve()
            or Path(str(report.get("raw_detector_events_path", ""))).resolve() != artifact.data_path("events")
            or Path(str(report.get("analysis_request_path", ""))).resolve() != artifact.data_path("request")):
        raise ValueError("historical detector export report differs")
    context = json.loads(artifact.data_path("saved_context").read_text(encoding="utf-8-sig"))
    if (context.get("schema_version") != 1 or context.get("role") != "oatof_saved_particle_solution"
            or type(context.get("particle_count")) is not int or context["particle_count"] != 100):
        raise ValueError("saved detector context does not establish the original cohort")
    records = {name: dict(artifact.data_records[name], path=str(artifact.data_path(name)))
               for name in ("request", "events", "analysis_contract", "geometry")}
    return records, {"native_validation_report.json": artifact.data_path("report"),
                     "original_saved_context.json": artifact.data_path("saved_context")}, {
        "reference": reference, "metadata": artifact.metadata,
        "source_execution_status": artifact.metadata["source_execution_status"],
        "extraction_execution_status": "succeeded", "expected_mother_count": context["particle_count"]}


def read_failed_extracted_detector_records(manifest, hold, *, manifest_record, events_record, request_record,
                                           launcher_validator):
    """Classify only explicitly held stopped export data, retaining its real failure."""
    from msplatform.results.historical_comsol_request import validate_detector_cohort
    if (manifest.get("status") != "failed" or manifest.get("project") != "single_reflection_oa_tof_mass_analyzer"
            or manifest.get("mode") != "saved_detector_extraction"):
        raise ValueError("failed detector evidence is not a failed cold extraction")
    hold([events_record, request_record])
    launchers = [row for row in manifest["outputs"] if Path(row["path"]).name == "cold_extraction.launcher.json"]
    if len(launchers) != 1:
        raise ValueError("failed cold launcher completion is missing or ambiguous")
    hold(launchers)
    launcher_validator(record_path(launchers[0]), manifest["run_id"])
    events = record_path(events_record)
    request_path = record_path(request_record)
    validate_detector_cohort(events, request_path)
    inputs = manifest.get("inputs", {})
    required = ("execution_request", "source_manifest", "source_model", "saved_context",
                "geometry", "analysis_contract")
    if any(name not in inputs for name in required):
        raise ValueError("failed cold extraction source identity is incomplete")
    saved_context = json.loads(record_path(inputs["saved_context"]).read_text(encoding="utf-8-sig"))
    if (saved_context.get("schema_version") != 1 or saved_context.get("role") != "oatof_saved_particle_solution"
            or type(saved_context.get("particle_count")) is not int or saved_context["particle_count"] != 100):
        raise ValueError("failed cold source does not establish the original cohort")
    execution_record = validate_file_record(inputs["execution_request"], "cold execution request")
    execution = json.loads(record_path(execution_record).read_text(encoding="utf-8-sig"))
    entrypoint = _failed_cold_execution_entrypoint(execution, manifest.get("run_id"))
    # The stopped-stage guard holds all local manifest-bound inputs; explicitly
    # require the frozen action itself to be a member rather than an arbitrary path.
    hold([entrypoint])
    completions = [row for row in manifest["outputs"] if Path(row["path"]).name == "execution_completion.json"]
    if len(completions) != 1:
        raise ValueError("failed cold completion is missing or ambiguous")
    hold(completions)
    completion = json.loads(record_path(completions[0]).read_text(encoding="utf-8-sig"))
    if completion.get("status") != "failed" or not completion.get("exception"):
        raise ValueError("failed cold completion does not retain its error")
    records = {"events": events_record, "request": request_record,
               "analysis_contract": inputs["analysis_contract"], "geometry": inputs["geometry"]}
    return records, {"failed_execution_completion.json": record_path(completions[0]),
                     "cold_launcher_completion.json": record_path(launchers[0])}, {
        "source_execution_status": "failed", "source_manifest": manifest_record,
        "expected_mother_count": saved_context["particle_count"],
        "source_model": inputs["source_model"], "failure": completion["exception"]}


def read_failed_historical_detector_records(child, producer, *, child_manifest, producer_manifest,
                                            events_output, request_output, analysis_contract_input, geometry_input, child_records=None):
    """Read exact failed historical science consensus under both admitted owner guards."""
    from msplatform.results.historical_comsol_request import validate_detector_cohort
    expected = producer_manifest
    if child.manifest.get("mode") == "design_candidate":
        actual = validate_file_record(child_manifest, "failed original producer manifest")
        if (record_path(actual) != record_path(expected) or actual["bytes"] != expected["bytes"]
                or actual["sha256"].lower() != expected["sha256"].lower()):
            raise ValueError("direct historical CSV requires its own producer manifest")
        direct_events = child.output(events_output)
        direct_request = child.output(request_output)
        validate_detector_cohort(Path(direct_events["path"]), Path(direct_request["path"]))
        completion_record = child.output("results/execution_completion.json")
        completion = json.loads(Path(completion_record["path"]).read_text(encoding="utf-8-sig"))
        return read_historical_detector_records(child, request_output=request_output, events_output=events_output,
            analysis_contract_input=analysis_contract_input, geometry_input=geometry_input), {
                "failed_execution_completion.json": Path(completion_record["path"])}, {
                "source_execution_status": "failed", "source_manifest": child_manifest,
                "failure": completion.get("exception")}
    if child.manifest.get("mode") != "candidate_comsol_postprocess":
        raise ValueError("historical CSV must be from its stopped postprocess child")
    if child_records is None:
        raise ValueError("historical child selection must be verified before reading its producer")
    selection_record, selection, events_record, request_record, completion_record, completion = child_records
    if producer is None:
        raise ValueError("historical child requires its guarded original producer")
    if producer.manifest.get("mode") != "design_candidate":
        raise ValueError("historical science owner is not its original design producer")
    selected_geometry = validate_file_record(selection.get("inputs", {}).get("contract_path"),
                                             "selected historical geometry")
    original_geometry = producer.input(geometry_input)
    if (record_path(selected_geometry) != record_path(original_geometry)
            or selected_geometry["bytes"] != original_geometry["bytes"]
            or selected_geometry["sha256"].lower() != original_geometry["sha256"].lower()):
        raise ValueError("historical child geometry differs from its producer")
    context_count = None
    extra_context = {}
    if selection.get("context_record") is not None:
        selected_context = validate_file_record(selection["context_record"], "selected saved context")
        context_path = record_path(selected_context)
        if not context_path.is_relative_to(producer.root):
            raise ValueError("historical saved context escapes its producer")
        original_context = producer.output(context_path.relative_to(producer.root).as_posix())
        if (record_path(selected_context) != record_path(original_context)
                or selected_context["bytes"] != original_context["bytes"]
                or selected_context["sha256"].lower() != original_context["sha256"].lower()):
            raise ValueError("historical child saved context differs from its producer")
        context = json.loads(Path(original_context["path"]).read_text(encoding="utf-8-sig"))
        if (context.get("schema_version") != 1 or context.get("role") != "oatof_saved_particle_solution"
                or type(context.get("particle_count")) is not int or context["particle_count"] != 100):
            raise ValueError("historical saved context does not establish the original cohort")
        context_count = context["particle_count"]
        extra_context["original_saved_context.json"] = Path(original_context["path"])
    records = {"events": events_record, "request": request_record,
               "analysis_contract": producer.input(analysis_contract_input), "geometry": producer.input(geometry_input)}
    return records, {"postprocess_source_selection.json": Path(selection_record["path"]),
                     "original_producer_manifest.json": record_path(producer_manifest),
                     "failed_execution_completion.json": Path(completion_record["path"]), **extra_context}, {
        "source_execution_status": "failed", "source_manifest": child_manifest,
        "expected_mother_count": context_count, "original_producer_manifest": producer_manifest,
        "source_model": selection.get("model_record"), "failure": completion.get("exception")}

def read_failed_historical_child_records(child, producer_manifest, *, events_output, request_output):
    """Verify child selection and raw evidence before the producer guard is entered."""
    from msplatform.results.historical_comsol_request import validate_detector_cohort
    expected = producer_manifest
    selection_record = child.input("postprocess_source_selection")
    selection = json.loads(Path(selection_record["path"]).read_text(encoding="utf-8-sig"))
    def same_manifest(value):
        identity = validate_file_record(value, "selected original producer manifest")
        return (record_path(identity) == record_path(expected) and identity["bytes"] == expected["bytes"]
                and identity["sha256"].lower() == expected["sha256"].lower())
    if not same_manifest(selection.get("manifest_record")):
        raise ValueError("historical child does not bind the explicit original producer")
    for name in ("science_reference", "source_reference", "export_source_reference"):
        reference = selection.get(name)
        if not isinstance(reference, dict) or not same_manifest(reference.get("manifest_record")):
            raise ValueError("historical child source references disagree")
    events_record = child.output(events_output)
    request_record = child.output(request_output)
    validate_detector_cohort(Path(events_record["path"]), Path(request_record["path"]))
    completion_record = child.output("results/execution_completion.json")
    completion = json.loads(Path(completion_record["path"]).read_text(encoding="utf-8-sig"))
    return selection_record, selection, events_record, request_record, completion_record, completion

def _failed_cold_execution_entrypoint(execution, run_id):
    """Decode only manifest-held stopped cold requests using the sole stage wire codec."""
    from msplatform.contracts.stage_wire import request_stage_action
    package, prepared = request_stage_action(execution)
    if (package.get("project") != "single_reflection_oa_tof_mass_analyzer" or package.get("mode") != "saved_detector_extraction"
            or package.get("run_id") != run_id
            or execution.get("payload", {}).get("action") != "reextract_oatof_saved_solution"
            or execution.get("expected_operation_ids") != ["reextract_saved_detector"]):
        raise ValueError("failed cold execution request differs")
    entrypoint = prepared.get("entrypoint")
    original = prepared.get("source_entrypoint")
    entrypoint = validate_file_record(entrypoint, "frozen cold action")
    original = validate_file_record(original, "original cold action")
    if (Path(original["path"]).name != "historical_detector_extraction.py"
            or entrypoint["bytes"] != original["bytes"]
            or entrypoint["sha256"].lower() != original["sha256"].lower()):
        raise ValueError("failed cold action source identity differs")
    return entrypoint
