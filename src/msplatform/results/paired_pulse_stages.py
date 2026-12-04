"""Published finite-pulse source identities and bound reuse candidates; no native execution."""
from __future__ import annotations
import json
from pathlib import Path
from msplatform.io.manifest_records import file_record, record_path, verify_record, require_completed_terminal_publication
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.contracts.particle_state import binary64_serialization_close

def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _fingerprint(record: dict) -> dict:
    if (type(record.get("bytes")) is not int or record["bytes"]<0
            or not isinstance(record.get("sha256"),str) or len(record["sha256"])!=64):
        raise ValueError("frozen pulse record lacks complete byte identity")
    return {key:record[key] for key in ("bytes","sha256")}


def _source_identity(plan: dict) -> dict:
    keys=("schema_version","role","particle_count","mass_amu","charge_state","source_time_us",
          "pulse","observation_times_us","off_electrode_voltages_v","clock_epoch_id",
          "instrument_epoch_us","frame_id","source_instance_id","original_mother_particle_ids",
          "original_birth_times_us","uncontinued_mother_particle_ids","selected_particle_ids","selection_basis")
    identity = {**{key:plan[key] for key in keys},"source_csv":_fingerprint(plan["source_csv"])}
    if plan['schema_version'] == 2:
        identity['trajectory'] = {key: _fingerprint(record) for key, record in plan['input_records'].items()
                                  if key.startswith(('trajectory_', 'discovery_pilot_'))}
    return identity


def _pulse_identity(plan: dict) -> dict:
    """The saved CPT model depends on its own field and solver controls."""
    return dict(source=_source_identity(plan),mass_kg=plan["mass_kg"],
                model=_fingerprint(plan["model"]),numerics={key:plan["numerics"][key] for key in (
                    "maximum_step_us","relative_tolerance","absolute_tolerance")})


def _simion_numerics(plan: dict) -> dict:
    return {key:plan["numerics"][key] for key in ("maximum_step_us","simion_trajectory_quality")}


def _current_field(plan: dict) -> dict:
    record=plan["input_records"].get("simion_field_source")
    if record is None:
        raise ValueError("current Store static field source required; historical cache publications are read-only")
    verify_record("pulse current SIMION field receipt",record)
    source=_read(Path(record["path"]))
    if (source.get("status")!="success" or not isinstance(source.get("field_record"),dict)
            or not isinstance(source.get("cache_verification_record"),dict) or not source.get("asset_id")):
        raise ValueError("current Store static field receipt differs")
    return source


def _simion_field_identity(plan: dict) -> dict:
    """Use the selected canonical member metadata, never a cache-directory lookup."""
    return _fingerprint(_current_field(plan)["field_record"])


def _case_identity(plan: dict) -> str:
    return canonical_json_sha256(dict(physics=_source_identity(plan),simion_numerics=_simion_numerics(plan),simion_field=_simion_field_identity(plan)))


def _validated_particle_source(source: dict) -> tuple[dict | None,dict | None]:
    """Verify the explicitly carried original producer, never traverse history."""
    if source.get("schema_version")!=1 or source.get("role")!="paired_accelerator_pulse_particle_source":
        raise ValueError("invalid original particle source receipt")
    for key in ("producer_manifest","producer_plan","solution"):
        verify_record("original particle "+key,source[key])
    manifest_path=record_path(source["producer_manifest"])
    require_completed_terminal_publication(manifest_path)
    producer=_read(manifest_path)
    if producer.get("project")!="instrument_assembly" or producer.get("status") not in ("success","failed","interrupted"):
        raise ValueError("original particle producer is not terminal")
    records=[*producer["inputs"].values(),*producer["outputs"]]
    for key in ("producer_plan","solution","model"):
        declared=source[key]
        matches=[r for r in records if record_path(r,base_dir=manifest_path.parent)==record_path(declared)]
        if not matches or any(_fingerprint(r)!=_fingerprint(declared) for r in matches):
            raise ValueError("original particle source is not producer-bound")
    original=_read(record_path(source["producer_plan"]))
    solution=_read(record_path(source["solution"]))
    if (solution.get("role")!="paired_accelerator_pulse_solution" or solution.get("status")!="solved_saved"
            or solution.get("solution_tag")!="sol_pulse" or Path(solution["plan_path"]).resolve()!=record_path(source["producer_plan"])
            or Path(solution["model_path"]).resolve()!=record_path(source["model"]) or source["model"].get("exists") is not True):
        raise ValueError("original particle solution fact differs from its source")
    return original,source


def load_completed_pulse_stages(plan_path: Path,predecessor_manifest: Path,snapshot_manifest: Path, *, native) -> dict:
    """Read actual optional completed stages, without native payload hashing.

    Each source claim is validated against its own frozen plan first. A
    changed dependency invalidates only its consumer; damaged evidence fails.
    Partial units remain inputs to the existing common continuation planner.
    """
    predecessor_manifest=predecessor_manifest.resolve()
    require_completed_terminal_publication(predecessor_manifest)
    if _fingerprint(file_record(predecessor_manifest))!=_fingerprint(file_record(snapshot_manifest)):
        raise ValueError("pulse parent manifest snapshot identity differs")
    manifest=_read(snapshot_manifest);base=predecessor_manifest.parent
    if manifest.get("role")!="simulation_run_manifest" or manifest.get("project")!="instrument_assembly" or manifest.get("mode")!="paired_accelerator_pulse" or manifest.get("status") not in ("success","failed","interrupted"):
        raise ValueError("terminal instrument_assembly pulse producer required")
    records=[*manifest["inputs"].values(),*manifest["outputs"]];verified=set()
    def bound(path: Path, *,verify: bool=True,optional: bool=False) -> dict | None:
        path=path.resolve();matches=[r for r in records if record_path(r,base_dir=base)==path]
        if not matches:
            if optional:
                return None
            raise ValueError(f"pulse source record not manifest-bound: {path}")
        if any(_fingerprint(r)!=_fingerprint(matches[0]) for r in matches):
            raise ValueError("pulse source record identities conflict")
        if verify and path not in verified:
            verify_record(path.name,matches[0],base_dir=base);verified.add(path)
        return matches[0]
    def published_log(declared: dict) -> dict:
        """Project only a log's stale transport path through this producer."""
        actual=bound(record_path(declared),optional=True)
        if actual is None:
            candidates=[*manifest["outputs"],*(r for key,r in manifest["inputs"].items() if key.startswith("completed_parent_"))]
            matches={record_path(r,base_dir=base):r for r in candidates
                     if r.get("exists") is True and _fingerprint(r)==_fingerprint(declared)}
            if len(matches)!=1:
                raise ValueError("published pulse log identity must bind exactly one canonical output or borrowed log")
            actual=bound(next(iter(matches)))
        if _fingerprint(actual)!=_fingerprint(declared):
            raise ValueError("published pulse log identity differs")
        return actual
    def reusable_observations(declared: dict, version: int) -> dict | None:
        from msplatform.results.paired_pulse_observations import open_observation_batches

        path = record_path(declared, base_dir=base)
        actual = bound(path)
        if _fingerprint(actual) != _fingerprint(declared):
            raise ValueError('published SIMION observation identity differs')
        if type(version) is int and version == 1 and path.suffix == '.csv':
            return None
        if type(version) is not int or version != 2 or path.suffix != '.parquet':
            raise ValueError('unknown paired SIMION observation table version or format')
        typed = dict(actual, path=str(path), format=declared.get('format'), rows=declared.get('rows'))
        with open_observation_batches(typed, batch_size=4096):
            pass
        return typed
    def completion_fact(phase: str, case: dict, stdout: Path) -> dict | None:
        expected=native.frontend_batch_completion_path(base,phase,case['case_id'])
        matches={record_path(r,base_dir=base) for r in records
                 if record_path(r,base_dir=base).name==expected.name
                 and record_path(r,base_dir=base).parent.name==phase
                 and record_path(r,base_dir=base).parent.parent.name=='frontend_batch_completion'}
        if len(matches)>1:
            raise ValueError('pulse batch completion has ambiguous manifest bindings')
        if not matches:
            return None
        path=next(iter(matches));fact=bound(path)
        native.validate_frontend_batch_completion(path,phase=phase,case_id=case['case_id'],
            stdout=stdout,count=case['count'],row_range=case['source_row_range'])
        return fact
    plans=[r for r in manifest["inputs"].values() if Path(r["path"]).name=="paired_accelerator_pulse_plan.json" and record_path(r,base_dir=base).is_relative_to(base)]
    if len(plans)!=1:
        raise ValueError("one published predecessor pulse plan required")
    old_plan_record=bound(record_path(plans[0],base_dir=base));previous=_read(record_path(old_plan_record))
    current=_read(plan_path)
    for record in (previous["source_csv"],previous["static_plan"]):
        actual=bound(record_path(record,base_dir=base))
        if _fingerprint(actual)!=_fingerprint(record):
            raise ValueError("predecessor pulse source/static metadata identity differs")
    verify_record("current static plan",current["static_plan"])
    result=dict(particle_model=None,particle_solution_fact=None,particle_source=None,particle_exports=None,simion_baseline=None,simion_replay=None,
                simion_workbench=None,simion_dispatch=None,simion_field=None,
                manifest=dict(file_record(snapshot_manifest),source_path=str(predecessor_manifest)),plan=old_plan_record,partial_units=[],replay_partial_units=[])
    original_source=None
    solution_record=bound(base/"comsol/paired_pulse_solution.json",optional=True)
    if solution_record is not None:
        solution=_read(record_path(solution_record))
        if (solution.get("schema_version")!=1 or solution.get("role")!="paired_accelerator_pulse_solution"
                or solution.get("status")!="solved_saved" or solution.get("solution_tag")!="sol_pulse"
                or Path(solution["plan_path"]).resolve()!=record_path(old_plan_record)):
            raise ValueError("declared saved particle solution does not bind its original plan")
        model=bound(Path(solution["model_path"]),verify=False)
        if model.get("exists") is not True:
            raise ValueError("saved native particle model record is absent")
        original_source=dict(schema_version=1,role="paired_accelerator_pulse_particle_source",
            producer_manifest=file_record(predecessor_manifest),producer_plan=old_plan_record,solution=solution_record,model=model)
        if _pulse_identity(previous)==_pulse_identity(current):
            result.update(particle_model=model,particle_solution_fact=solution_record,particle_source=original_source)
    else:
        receipt_record=bound(base/"inputs/completed_pulse_stages.json",optional=True)
        if receipt_record is not None:
            source=_read(record_path(receipt_record)).get("particle_source")
            if source is not None:
                original,original_source=_validated_particle_source(source)
                if _pulse_identity(original)==_pulse_identity(current):
                    result.update(particle_model=source["model"],particle_solution_fact=source["solution"],particle_source=source)
    native_record=bound(base/"comsol/paired_pulse_native_facts.json",optional=True)
    if native_record is not None:
        facts=_read(record_path(native_record))
        export_plan_record=bound(Path(facts["plan_path"]))
        export_plan=_read(record_path(export_plan_record))
        actual_times=facts.get("actual_observation_times_us")
        expected_times=export_plan["observation_times_us"]
        if (facts.get("role")!="paired_accelerator_pulse_native_facts" or facts.get("initial_complete") is not True
                or facts.get("particle_count")!=export_plan["particle_count"]
                or facts.get("observation_count")!=len(export_plan["observation_times_us"])
                or not isinstance(actual_times,list) or len(actual_times)!=len(expected_times)
                or any(not binary64_serialization_close(actual,expected) for actual,expected in zip(actual_times,expected_times,strict=True))):
            raise ValueError("declared completed particle export fact is invalid")
        particles=bound(base/"comsol/paired_pulse_particles.csv")
        initial=bound(base/"comsol/paired_pulse_initial.csv")
        if original_source is None:
            raise ValueError("completed particle exports lack their original solution source")
        if Path(facts["model_path"]).resolve()!=record_path(original_source["model"]):
            raise ValueError("particle exports name a different actual model")
        elif _pulse_identity(export_plan)==_pulse_identity(current):
            result["particle_exports"]=dict(particles=particles,initial=initial,native_facts=native_record,plan=export_plan_record)
    baseline_record=bound(base/"results/simion_pulse_baseline.json",optional=True)
    workbench_record=bound(base/"results/pulse_workbench.json",optional=True)
    dispatch_record=bound(base/"results/pulse.dispatch_plan.json",optional=True)
    if baseline_record is None and workbench_record is None:
        for record in manifest["outputs"]:
            if Path(record["path"]).name!="case_metadata.json":
                continue
            case=_read(record_path(bound(record_path(record))))
            log=bound(Path(case["stdout"]),verify=False,optional=True)
            if log is not None:
                with record_path(log).open(encoding="utf-8-sig") as stream:
                    if any(native.parse_fly_completed_line(line) is not None for line in stream):
                        raise ValueError("completed observed unit lacks fixed complete workbench; do not repeat it")
        return result
    previous_field=_simion_field_identity(previous)
    publication=_current_field(previous)
    field=dict(publication["field_record"],cache_key=publication["cache_key"],asset_id=publication["asset_id"],
               cache_verification_record=publication["cache_verification_record"])
    same_simion=(_source_identity(previous)==_source_identity(current) and _simion_numerics(previous)==_simion_numerics(current)
                 and previous_field==_simion_field_identity(current))
    if workbench_record is None or dispatch_record is None:
        raise ValueError("published pulse units require their workbench and fixed dispatch")
    workbench=_read(record_path(workbench_record))
    if workbench.get('coverage') in {'initial_observation_only','initial_formal_batch_only'}:
        provisional=bound(base/'results/pulse.provisional_dispatch_plan.json')
        dispatch=_read(record_path(provisional))
    else:
        dispatch=_read(record_path(dispatch_record))
    if dispatch.get('schema_version')==2:
        if workbench.get('coverage') not in {'initial_formal_batch_only','complete_population'}:
            raise ValueError('historical pulse observation coverage differs')
        dispatch=native.read_historical_dispatch_plan(dispatch)
    elif dispatch.get('schema_version')!=3:
        raise ValueError('pulse observation dispatch schema is unknown')
    elif workbench.get('coverage')=='initial_formal_batch_only':
        raise ValueError('current pulse workbench cannot use historical observation coverage')
    batch_plan=native.batch_plan_from_dispatch(dispatch)
    recovered_dispatch=None
    if batch_plan.get("coverage","complete_population")!="complete_population":
        provisional=bound(base/'results/pulse.provisional_dispatch_plan.json')
        initial=dispatch
        if len(workbench['batches'])!=1:
            raise ValueError('provisional pulse workbench must contain its single observed batch')
        first=workbench['batches'][0]
        receipt=native.frontend_batch_completion_path(base,'pulse',first['case_id'])
        bound(receipt)
        native.validate_frontend_batch_completion(receipt,phase='pulse',case_id=first['case_id'],
            stdout=Path(first['stdout']),count=first['count'],row_range=first['source_row_range'])
        recovered_dispatch=native.plan_recovered_initial_observation(initial,_read(receipt))
        batch_plan=native.batch_plan_from_dispatch(recovered_dispatch)
    if (batch_plan["particle_count"]!=previous["particle_count"] or
            (recovered_dispatch is None and len(workbench["batches"])!=batch_plan["batch_count"])):
        raise ValueError("published workbench differs from its fixed dispatch")
    for case,batch in zip(sorted(workbench["batches"],key=lambda c:c["index"]),batch_plan["batches"]):
        low,high=batch["particle_id_min"],batch["particle_id_max"]
        if (case["index"]!=batch["index"] or case["count"]!=batch["count"] or case["source_row_range"]!=[low,high]
                or case["expected_particle_ids"]!=previous["selected_particle_ids"][low-1:high]):
            raise ValueError("predecessor batch changed its original source-row identity")
    expected_identity=_case_identity(previous);complete_records=[]
    for case in workbench["batches"]:
        if case["input_identity"]!=expected_identity:
            raise ValueError("predecessor pulse case input identity differs")
        stdout=Path(case["stdout"]);log_record=bound(stdout,verify=False,optional=True)
        complete=False;artifacts=[]
        if log_record is not None:
            with stdout.open(encoding="utf-8-sig") as stream:
                lines=list(stream)
            if any(native.parse_fly_completed_line(line) is not None for line in lines):
                flight=native.require_one_fly_completion(lines)
                marker=f"PAIRED_ACCELERATOR_PULSE_CALLBACKS_COMPLETE particles={case['count']}"
                if flight.splats!=case["count"] or sum(line.strip()==marker for line in lines)!=1:
                    raise ValueError("declared completed native pulse batch has invalid census")
                fact=completion_fact('pulse',case,stdout)
                if fact is not None:
                    artifacts=[bound(stdout),*native.verify_case_records(case,bound),fact];complete=True
        if complete:
            complete_records.extend(artifacts)
        result["partial_units"].append(dict(key=case["case_id"],is_complete=complete,
            terminal_outputs=[str(record_path(r)) for r in artifacts] if complete else [str(stdout)]))
    if same_simion:
        result.update(simion_workbench=workbench_record,simion_dispatch=dispatch_record,simion_field=field)
        if recovered_dispatch is not None:
            result['recovered_dispatch']=recovered_dispatch
            for batch in batch_plan['batches'][1:]:
                low,high=batch['particle_id_min'],batch['particle_id_max']
                key=f"batch_{batch['index']:04d}__rows_{low:06d}_{high:06d}"
                result['partial_units'].append(dict(key=key,is_complete=False,terminal_outputs=[str(base/'logs'/f'{key}.missing')]))
        for case in workbench['batches']:
            stdout=Path(case.get('default_replay_stdout',base/'logs'/f"{case['case_id']}.replay.stdout.log"))
            log=bound(stdout,verify=False,optional=True)
            fact=completion_fact('pulse_replay',case,stdout) if log is not None else None
            complete=False;artifacts=[]
            if fact is not None:
                with stdout.open(encoding='utf-8-sig') as stream:
                    lines=list(stream)
                flight=native.require_one_fly_completion(lines)
                marker=f"PAIRED_ACCELERATOR_PULSE_CALLBACKS_COMPLETE particles={case['count']}"
                if flight.splats!=case['count'] or sum(line.strip()==marker for line in lines)!=1:
                    raise ValueError('declared completed pulse replay has invalid census')
                artifacts=[bound(stdout),fact,*native.verify_case_records(case,bound)];complete=True
            result['replay_partial_units'].append(dict(key=case['case_id'],is_complete=complete,
                terminal_outputs=[str(record_path(r)) for r in artifacts] if complete else [str(stdout)]))
    if baseline_record is not None:
        baseline=_read(record_path(baseline_record))
        if (baseline.get("role")!="paired_accelerator_pulse_simion_collection" or baseline.get("native_complete") is not True
                or baseline.get("phase")!="baseline" or baseline.get("particle_ids")!=previous["selected_particle_ids"]
                or baseline.get("physical_identity")!=_source_identity(previous) or baseline.get("simion_field_identity")!=previous_field
                or baseline.get("simion_numerics")!=_simion_numerics(previous)):
            raise ValueError("declared complete SIMION baseline evidence is invalid")
        sample_record=reusable_observations(baseline['samples'], baseline.get('schema_version'))
        baseline_logs=[published_log(record) for record in baseline["logs"]]
        if sample_record is not None and same_simion and all(unit["is_complete"] for unit in result["partial_units"]):
            result["simion_baseline"]=dict(collection=baseline_record,samples=sample_record,logs=baseline_logs,
                workbench=workbench_record,dispatch=dispatch_record,field=field,control_records=complete_records)
    replay_record=bound(base/"results/simion_pulse_replay_comparison.json",optional=True)
    if replay_record is not None:
        replay=_read(record_path(replay_record))
        if (baseline_record is None or replay.get("role")!="paired_accelerator_pulse_saved_default_comparison" or replay.get("passed") is not True
                or replay.get("differences")!=[] or replay.get("physical_identity")!=_source_identity(previous)
                or replay.get("simion_field_identity")!=previous_field or replay.get("simion_numerics")!=_simion_numerics(previous)):
            raise ValueError("published SIMION replay completion evidence is invalid")
        replay_samples=reusable_observations(replay['replay_samples'], replay.get('schema_version'))
        replay_logs=[published_log(record) for record in replay["logs"]]
        replay_facts=[]
        for case in workbench['batches']:
            fact=completion_fact('pulse_replay',case,Path(case['default_replay_stdout']))
            if fact is None:
                break
            replay_facts.append(fact)
        if replay_samples is not None and same_simion and result['simion_baseline'] is not None and len(replay_facts)==len(workbench['batches']):
            result["simion_replay"]=dict(comparison=replay_record,samples=replay_samples,logs=replay_logs,completion_facts=replay_facts)
    return result
