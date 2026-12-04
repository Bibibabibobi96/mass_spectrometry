"""Small explicit sealed historical COMSOL records; no current native producer."""
import json
from pathlib import Path
from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.adapters.simion.native_completion import retention_api as _manifest_retention_api

REPO_ROOT=Path(__file__).resolve().parents[5]
PROJECT_ROOT=REPO_ROOT/"src/msplatform/components/single_reflection_oa_tof"


def postprocess_source_fixture(directory, *, unknown=False, cold=False, comsol_bytes=None, retain_model=False, save_state="raw_complete", legacy_save_complete=False, solution_times=None, resolved_alias=False, request_record_transform=None):
    """Producer-shaped small records; no vendor process or model is fabricated."""
    import csv
    from tests.test_support.historical_capacity_witness import record_historical_object
    from msplatform.execution.manifest_publication import publish_run_manifest
    from msplatform.execution.completion import append_native_stage_completion
    artifact = directory / "artifacts"
    parent = artifact / "projects" / "single_reflection_oa_tof_mass_analyzer" / "runs/20261031_121000__sim__comsol__postprocess-parent"
    for name in ("inputs", "results", "logs"):
        (parent / name).mkdir(parents=True)
    physical = parent / "inputs/candidate_resolved_geometry.json"
    physical.write_bytes((PROJECT_ROOT / "config/resolved_geometry.json").read_bytes())
    analysis_contract = parent / "inputs/analysis_contract.json"
    analysis_contract.write_bytes((PROJECT_ROOT / "config/analysis_contract.json").read_bytes())
    source = parent / "inputs/source.ion"
    source.write_text("\n".join("0,524,1,0,0,0,0,0,1,1,1" for _ in range(100))+"\n", encoding="utf-8")
    budget = parent / "inputs/candidate_runtime.json"
    budget.write_bytes((REPO_ROOT / "docs/history/projects/single_reflection_oa_tof_mass_analyzer/frozen_inputs/candidate_runtime.json").read_bytes())
    if comsol_bytes is not None:
        budget_document=load_json(budget)
        budget_document["artifact_capacity"]["comsol_bytes"]=comsol_bytes
        budget.write_text(json.dumps(budget_document),encoding="utf-8")
    events = parent / "results/comsol_detector_events_Fixture.csv"
    with events.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["Ion","TofUs","XMm","YMm","Hit","Status","Event","DetectorRadiusMm","X0Mm","Y0Mm","Z0Mm"])
        for index in range(100):
            writer.writerow([index+1,40+index*.00001,0,0,True,"detector_hit","crossing",0,0,0,0])
    analysis = parent / "results/comsol_detector_events_Fixture.analysis_request.json"
    analysis.write_text(json.dumps({"schema_version":1,"role":"oatof_comsol_detector_events_analysis_request",
        "solver":"COMSOL","label":"Fixture","nominal_mass_Da":524,"raw_events_csv":str(events),
        "analysis_output_dir":str(parent / "results/analysis"),"event_extraction":"solver_native_detector_crossing_or_freeze",
        "aggregate_metrics_owner":"python_reference_analysis"}), encoding="utf-8")
    native = parent / "logs/comsol_build_completion.json"
    native.write_text(json.dumps({"schema_version":1,"role":"comsol_launcher_completion","run_id":parent.name,
        "operations":[{"operation_id":"launcher-attempt-1","observation":{"exit_confirmed":not unknown,"returncode":0,"process_id":111,"process_started_at_utc_ticks":222}}],
        "host_release":{"inherited":False,"token":"fixture-released","result":{"status":"released","token":"fixture-released"},"error":None}}), encoding="utf-8")
    writer = {"operations":[],"resource_releases":[]}
    append_native_stage_completion(writer,native,role="comsol_launcher_completion",run_id=parent.name)
    completion = parent / "results/execution_completion.json"
    completion.write_text(json.dumps({"writer_completion":writer}), encoding="utf-8")
    config = {"schema_version":2,"run_id":parent.name,"project":"single_reflection_oa_tof_mass_analyzer","mode":"design_candidate",
        "project_root":str(PROJECT_ROOT),"inputs":{"candidate_resolved_geometry.json":str(physical),
        "candidate_particle_table":str(source),"candidate_runtime.json":str(budget)},
        "artifact_retention":{"policy_version":1,"class":"compact","reason":None},
        "capacity_ledger_lifecycle":{"schema_version":1,"enabled":True,"artifact_root":str(artifact),
                                     "light_evidence_budget_bytes":67108864}}
    config["inputs"]["analysis_contract"] = str(analysis_contract)
    if cold or retain_model:
        config["artifact_retention"]={"policy_version":1,"class":"solver_review",
            "reason":"Opaque saved-input metadata fixture retained for cold admission tests; no vendor opens it."}
    if resolved_alias:
        config["inputs"]["simion_candidate_input_001"] = str(physical)
    config_path = parent / "run_config.json"
    from msplatform.execution.retention import file_record
    request_path = parent / "inputs/execution_request.json"
    request_path.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_request",
        "package":{"project":"single_reflection_oa_tof_mass_analyzer","run_id":parent.name,"mode":"design_candidate"}}),encoding="utf-8")
    config["inputs"]["execution_request"] = str(request_path)
    config_path.write_text(json.dumps(config),encoding="utf-8")
    request_record = file_record(request_path)
    if request_record_transform is not None:
        request_record = request_record_transform(request_record)
    completion.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_completion",
        "project":"single_reflection_oa_tof_mass_analyzer","run_id":parent.name,"status":"failed","writer_completion":writer,
        "execution_request":request_record,"run_config":file_record(config_path)}),encoding="utf-8")
    outputs = [events,analysis,native,completion]
    if cold or retain_model:
        # Opaque three-byte admission fixture, never opened by a vendor tool.
        # It proves metadata/capacity transport, not a physically solved model.
        if cold:
            events.unlink();analysis.unlink()
        model=parent/"comsol/model.mph";model.parent.mkdir();model.write_bytes(b"MPH")
        context=model.with_suffix(".mph.postprocess.json")
        context.write_text(json.dumps({"schema_version":1,"role":"oatof_saved_particle_solution",
            "solution_tag":"sol2","dataset_tag":"pdset1","solution_times_s":[0,1e-6] if solution_times is None else solution_times,
            "particle_count":100,"saved_model_bytes":3,"timing":{},"expected_tof":1e-6,
            "fine_tstep":1e-9,"Tsim":1e-6,"detector_z_mm":0,"detector_x_mm":0,
            "detector_radius_mm":1,"flight_length_mm":1,"accelerator_exit_mm":0,
            "contract_path":str(physical),"source_path":str(source)}),encoding="utf-8")
        context_document=load_json(context)
        if save_state is not None:
            context_document["model_save_state"]=save_state
        context.write_text(json.dumps(context_document),encoding="utf-8")
        if retain_model:
            context_document=load_json(context)
            context_document.update(solution_times_s=[0,80e-6],expected_tof=40e-6,Tsim=80e-6)
            context.write_text(json.dumps(context_document),encoding="utf-8")
        outputs=[model,context,native,completion] + ([events,analysis] if retain_model else [])
    if legacy_save_complete:
        report=parent/"logs/comsol_build.txt"
        report.write_text("STATUS=PASS\n",encoding="utf-8")
        outputs.append(report)
    publish_run_manifest(config_path,"failed",output_paths=outputs, retention_api=_manifest_retention_api)
    initialize_capacity_ledger(artifact,objects=[])
    record_historical_object(artifact,path=parent,object_class="light_evidence",bytes_count=sum(
        path.stat().st_size for path in parent.rglob("*") if path.is_file()),owner="single_reflection_oa_tof_mass_analyzer")
    return artifact,parent,config_path,outputs


def cold_export_failed_child_fixture(directory, *, unknown=False, wrong_source=False, normal_phase=False, resolved_alias=False, science_alias_conflict=False):
    """Small stopped-cold-export producer fixture; this executes no solver."""
    from tests.test_support.historical_capacity_witness import record_historical_object
    from msplatform.execution.retention import file_record
    from msplatform.execution.manifest_publication import publish_run_manifest
    from msplatform.execution.completion import append_native_stage_completion
    artifact,science,_,_=postprocess_source_fixture(directory,retain_model=normal_phase,resolved_alias=resolved_alias)
    # This fixture knows the original owner explicitly. It authors sealed
    # historical records, never runs a selector or an executable workflow.
    manifest = file_record(science / "run_manifest.json")
    source = {
        "manifest_record": manifest,
        "science_reference": {"manifest_record": manifest},
        "source_reference": {"manifest_record": manifest},
        "export_source_reference": {"manifest_record": manifest},
        "inputs": {
            "contract_path": file_record(science / "inputs/candidate_resolved_geometry.json"),
            "source_path": file_record(science / "inputs/source.ion"),
        },
        "budget_record": file_record(science / "inputs/candidate_runtime.json"),
        "model_record": file_record(science / "comsol/model.mph") if normal_phase else None,
        "context_record": file_record(science / "comsol/model.mph.postprocess.json") if normal_phase else None,
        "exports": {
            "events": file_record(science / "results/comsol_detector_events_Fixture.csv"),
            "request": file_record(science / "results/comsol_detector_events_Fixture.analysis_request.json"),
        },
        "parent": str(science),
    }
    if science_alias_conflict:
        path=science/"run_manifest.json";manifest=load_json(path)
        manifest["inputs"]["simion_candidate_input_001"]["sha256"]="0"*64
        path.write_text(json.dumps(manifest),encoding="utf-8")
        record=file_record(path)
        source["manifest_record"]=record
        for key in ("source_reference","science_reference","export_source_reference"):
            source[key]={"manifest_record":record}
    if wrong_source:
        source["inputs"]["source_path"]=source["budget_record"]
    child=artifact/"projects"/"single_reflection_oa_tof_mass_analyzer"/"runs/20261031_123000__analysis__comsol__cold-export-failed"
    for name in ("inputs","logs","results"):
        (child/name).mkdir(parents=True)
    source_path=child/"inputs/postprocess_source_selection.json"
    source_path.write_text(json.dumps(source),encoding="utf-8")
    request=child/"inputs/execution_request.json"
    request.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_request",
        "package":{"project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"mode":"candidate_comsol_postprocess"}}),encoding="utf-8")
    config={"schema_version":2,"project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"mode":"candidate_comsol_postprocess",
        "project_root":str(PROJECT_ROOT),"inputs":{"execution_request":str(request),"postprocess_source_selection":str(source_path)},
        "provenance":{"science_reference":source["science_reference"]},
        "artifact_retention":{"policy_version":1,"class":"compact","reason":None},
        "capacity_ledger_lifecycle":{"schema_version":1,"enabled":True,"artifact_root":str(artifact),"light_evidence_budget_bytes":67108864}}
    if normal_phase:
        config["mode"]="design_candidate"
        request_document=load_json(request);request_document["package"]["mode"]="design_candidate"
        request.write_text(json.dumps(request_document),encoding="utf-8")
    config_path=child/"run_config.json"
    config_path.write_text(json.dumps(config),encoding="utf-8")
    events=child/"results/comsol_detector_events_Fixture.csv"
    events.write_bytes(Path(source["exports"]["events"]["path"]).read_bytes())
    analysis=child/"results/comsol_detector_events_Fixture.analysis_request.json"
    document=load_json(Path(source["exports"]["request"]["path"]))
    document.update(raw_events_csv=str(events),analysis_output_dir=str(child/"results/analysis"))
    analysis.write_text(json.dumps(document),encoding="utf-8")
    native=child/"logs/cold_postprocess_completion.json"
    receipt=load_json(science/"logs/comsol_build_completion.json")
    receipt["run_id"]=child.name
    receipt["operations"][0]["observation"]["exit_confirmed"]=not unknown
    native.write_text(json.dumps(receipt),encoding="utf-8")
    writer={"operations":[],"resource_releases":[]}
    append_native_stage_completion(writer,native,role="comsol_launcher_completion",run_id=child.name)
    if normal_phase:
        phase_records={}
        for phase in ("native","export","analysis","sync"):
            path=child/"inputs"/(phase+"_implementation.json")
            path.write_text(json.dumps({"software_fixture_phase":phase}),encoding="utf-8")
            config["inputs"]["comsol_phase_"+phase]=str(path)
            phase_records[phase]={"status":"pending","owner_manifest_input":None,"outputs":{}}
        owner_name="comsol_native_source_manifest"
        config["inputs"][owner_name]=str(science/"run_manifest.json")
        phase_records["native"]={"owner_manifest_input":owner_name,"outputs":{
            "model":file_record(science/"comsol/model.mph"),"build_report":file_record(science/"logs/comsol_build_completion.json")}}
        phase_records["export"]={"owner_manifest_input":None,"outputs":{"analysis_request":file_record(analysis),"raw_events":file_record(events)}}
        config["provenance"]["comsol_phases"]=phase_records
        config_path.write_text(json.dumps(config),encoding="utf-8")
    completion=child/"results/execution_completion.json"
    completion.write_text(json.dumps({"schema_version":1,"role":"run_artifact_workflow_completion",
        "project":"single_reflection_oa_tof_mass_analyzer","run_id":child.name,"status":"failed","execution_request":file_record(request),
        "run_config":file_record(config_path),"writer_completion":writer,
        "summary":{"status":"failed","scope":"comsol_postprocessing_only","source_identity_verified":True},
        "exception":{"type":"RuntimeError","message":"ANALYSIS_FAILED_AFTER_EXPORT"}}),encoding="utf-8")
    publish_run_manifest(config_path,"failed",output_paths=[events,analysis,native,completion], retention_api=_manifest_retention_api)
    record_historical_object(artifact,path=child,object_class="light_evidence",bytes_count=sum(
        path.stat().st_size for path in child.rglob("*") if path.is_file()),owner="single_reflection_oa_tof_mass_analyzer")
    return artifact,science,child,events
