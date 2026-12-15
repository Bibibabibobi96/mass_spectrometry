"""Store-managed paired OA finite-pulse preparation, native execution and comparison."""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
from functools import partial
from importlib.resources import files
import argparse
import csv
import json
import math
import os
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import write_frozen_json
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_artifact_controls import current_native_artifact_scope, protect_native_controls
from msplatform.execution.native_source_guard import guard_store_manifests, store_manifest_asset
from msplatform.applications.paired_accelerator_pulse_inputs import guard_current_static_field, prepare
from msplatform.applications.simion_source_admission import guard_simion_native_source
from msplatform.io.manifest_records import record_path
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.run_session import RunSession
from msplatform.execution.stage_sources import declare_stage_payload
from msplatform.io.file_identity import canonical_json_sha256, guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan
from msplatform.execution.partitioning import batch_plan_from_dispatch
from msplatform.contracts.paired_pulse_identity import (
    pulse_source_identity, read_current_simion_field_receipt, record_fingerprint,
    simion_case_identity, simion_numerical_identity,
)

MODE = "paired_accelerator_pulse"
PHASE_IDS = tuple("pulse_" + name for name in ("prepare", "baseline", "replay", "comsol", "comparison"))
_RETENTION_REASON = (
    "Recorded OA finite pulse; preserve original sources, shared fields, raw particle "
    "solutions and negative evidence; no numerical or Formal qualification."
)


def _completion_policy():
    from msplatform.adapters.simion import native_completion
    return native_completion


def _read(path: Path) -> dict[str, Any]:
    value = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Paired pulse record must be a JSON object: {path}")
    return value


def _comparison_csv_rows(path: Path, columns: tuple[str, ...]):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError(f"CSV columns/units differ from the paired pulse contract: {path}")
        rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"CSV row width differs: {path}")
    yield from rows


def compare_paired_accelerator_pulse(plan_path: Path, comsol_csv: Path, simion_collection_path: Path,
                                    output_dir: Path, *, historical_csv: bool = False) -> dict[str, Any]:
    """Read explicit recorded inputs and publish the paired diagnostic products."""
    from msplatform.analysis.paired_accelerator_pulse import COMSOL_COLUMNS, compare_pulse_rows
    from msplatform.results.paired_pulse_differences import write_differences
    from msplatform.results.paired_pulse_observations import open_observation_report_batches

    plan = json.loads(plan_path.read_text(encoding="utf-8-sig"))

    if type(plan.get('schema_version')) is not int or plan['schema_version'] != 3 or 'source_csv' in plan or plan.get('role') != 'paired_accelerator_pulse_plan':
        raise ValueError('paired pulse plan identity differs')

    def source_rows():
        from msplatform.io.paired_pulse_source_table import read_source_table
        yield from read_source_table(plan["source_table"], frame_id=plan["frame_id"],
            clock_epoch_id=plan["clock_epoch_id"], source_time_us=plan["source_time_us"],
            expected_particle_ids=plan["selected_particle_ids"], base_dir=plan_path.parent)

    def simion_rows():
        record = file_record(simion_collection_path, "required_evidence")
        with open_observation_report_batches(record, batch_size=4096,
                expected_role="paired_accelerator_pulse_simion_collection") as (_, batches):
            for batch in batches:
                yield from batch.to_pylist()

    if historical_csv:
        comsol_rows = _comparison_csv_rows(comsol_csv, COMSOL_COLUMNS)
    else:
        from msplatform.io.paired_pulse_comsol_table import comparison_rows
        comsol_rows = comparison_rows(comsol_csv, plan, base_dir=plan_path.parent)
    with closing(simion_rows()) as observations:
        report, differences = compare_pulse_rows(plan, source_rows(), comsol_rows, observations)
    output_dir.mkdir(parents=True, exist_ok=True)
    report["differences_table"] = write_differences(output_dir / "paired_pulse_differences.parquet", differences)
    (output_dir / "paired_pulse_comparison.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return report


def _resource_records():
    package=Path(str(files('msplatform')))
    return [file_record(package/path,'required_evidence') for path in (
        'applications/resources/paired_pulse_phase.ps1',
        'adapters/simion/resources/paired_pulse_iob_verification.ps1',
        'adapters/simion/resources/run_paired_pulse_replay.ps1',
        'adapters/comsol/launcher/run_paired_pulse.ps1')]


def _budget(path: Path, committed_new_bytes: int) -> dict[str, Any]:
    budget = _read(path)
    limits = budget.get("limits")
    hosts = budget.get("host_budgets")
    required = {
        "wall_clock_seconds", "transient_run_directory_bytes", "process_tree_working_set_bytes",
        "minimum_system_available_memory_bytes", "compact_final_retained_bytes",
    }
    if (budget.get("committed_new_bytes") != committed_new_bytes
            or not isinstance(limits, dict) or not required <= set(limits)
            or any(type(limits[name]) is not int or limits[name] <= 0 for name in required)
            or not isinstance(hosts, dict) or not {"simion_flight", "comsol"} <= set(hosts)):
        raise ValueError("Paired pulse execution budget differs from the explicit Store commitment")
    return budget


def load_completed_pulse_stages(plan_path, predecessor_manifest, snapshot_manifest):
    """Compose published neutral bindings with the actual SIMION evidence decoder."""
    from types import SimpleNamespace
    from msplatform.adapters.simion import paired_pulse, native_completion
    from msplatform.execution import simion_dispatch
    from msplatform.execution.partitioning import batch_plan_from_dispatch
    native=SimpleNamespace(
        parse_fly_completed_line=native_completion.parse_fly_completed_line,
        require_one_fly_completion=native_completion.require_one_fly_completion,
        frontend_batch_completion_path=native_completion.frontend_batch_completion_path,
        validate_frontend_batch_completion=native_completion.validate_frontend_batch_completion,
        batch_plan_from_dispatch=batch_plan_from_dispatch,
        read_historical_dispatch_plan=simion_dispatch.read_historical_dispatch_plan,
        plan_recovered_initial_observation=simion_dispatch.plan_recovered_initial_observation,
        verify_case_records=paired_pulse.verify_case_records)
    from msplatform.results.paired_pulse_stages import load_completed_pulse_stages as read_stages
    return read_stages(plan_path, predecessor_manifest, snapshot_manifest, native=native)


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def _copy(record, destination):
    frozen=freeze_file(record_path(record), destination, retention_role=record.get('retention_role','required_evidence'))
    if any(frozen[key]!=record[key] for key in ('bytes','sha256')):
        raise ValueError('reused pulse evidence differs from its original publication')
    return frozen


def adopt_phase(run: Path, phase: str) -> dict:
    """Perform actual verified evidence projection for a completed phase, without native work."""
    from msplatform.execution.paired_pulse_worker import authenticate_phase
    import os
    spec=authenticate_phase(Path(os.environ['MASS_SPECTROMETRY_PAIRED_PULSE_PHASE_SPEC']),os.getppid())
    if not spec['adopt'] or spec['phase']!=phase or Path(spec['run_directory']).resolve()!=run.resolve():
        raise ValueError('reuse projection is not this admitted completed phase')
    stages=_read(run/'inputs/completed_pulse_stages.json')
    config=_read(run/'run_config.json')
    def bind(records):
        for record in records:
            config['inputs']['borrowed_pulse_'+str(len(config['inputs']))]=record
    if phase=='baseline':
        done=stages['simion_baseline']
        for key,name in (('collection','simion_pulse_baseline.json'),('samples','simion_pulse_baseline.parquet'),
                         ('dispatch','pulse.dispatch_plan.json')):
            _copy(done[key],run/'results'/name)
        workbench=_read(record_path(done['workbench']))
        _write(run/'results/pulse_workbench.json',workbench)
        bind([r for case in workbench['batches'] for r in [*case['control_records'],case['iob_reopen_record']]])
    elif phase=='replay':
        done=stages['simion_replay']
        _copy(done['comparison'],run/'results/simion_pulse_replay_comparison.json')
        _copy(done['samples'],run/'results/simion_pulse_default_replay.parquet')
    elif phase=='comsol':
        done=stages['particle_exports']
        from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire

        target = run/'comsol'/FILENAME
        target.parent.mkdir(exist_ok=True)
        if done['format'] == 'parquet':
            _copy(done['particles'], target)
            _copy(done['native_facts'], run/'comsol/paired_pulse_native_facts.json')
        elif done['format'] == 'historical_csv':
            for name in ('particles', 'initial', 'native_facts', 'plan'):
                verify_record('historical pulse '+name, done[name])
            original = record_path(done['plan'])
            original_plan = _read(original)
            original_birth = original_plan['source_csv']
            verify_record('historical pulse birth', original_birth, base_dir=original.parent)
            bind([dict(original_birth, path=str(record_path(original_birth, base_dir=original.parent)))])
            write_from_wire(record_path(done['particles']), target, original_plan,
                base_dir=original.parent, historical_initial=record_path(done['initial']))
            facts = _read(record_path(done['native_facts']))
            facts.update(schema_version=2, observation_table=record_fingerprint(file_record(target)),
                         historical_native_facts=record_fingerprint(done['native_facts']))
            _write(run/'comsol/paired_pulse_native_facts.json', facts)
        else:
            raise ValueError('unknown completed COMSOL pulse observation representation')
    else:
        raise ValueError('only a genuine completed native phase can be adopted')
    _write(run/'run_config.json',config)
    return dict(phase=phase,adopted=True,native_executed=False)


def _execute(session: RunSession, *, request_path, request_record, resource_records, dry_run,
             execution_budget_path, execution_budget_record, predecessor_manifest,
             predecessor_record, committed_new_bytes, caller_record) -> dict:
    import time
    started=time.monotonic();failure=None;active='prepare';phase_receipts={};completed={}
    private_work = None
    private_writer_uncertain = False
    scope=current_native_artifact_scope()
    resource=next(row for row in resource_records if Path(row['path']).name=='paired_pulse_phase.ps1')
    phases=['prepare'] if dry_run else ['prepare','baseline','replay','comsol','comparison']
    def phase(name, *, adopt=False):
        nonlocal private_writer_uncertain
        role='GATE' if name in {'prepare','comparison'} or adopt else ('COMSOL' if name=='comsol' else 'SIMION')
        stage='prepare' if name=='prepare' else ('postprocess' if role=='GATE' else ('solver' if name=='comsol' else 'flight'))
        spec=dict(schema_version=1,role_name='paired_pulse_managed_phase',phase=name,
            operation_id='pulse_'+name,mode='prepare' if dry_run else 'execute',adopt=adopt,
            role=role,stage=stage,run_id=session.run_id,run_directory=str(session.artifact_run_dir),
            store_root=str(scope['store'].root),store_run_id=scope['run_id'],request=str(request_path),
            repository_root=str(session.context.workspace),simion_exe=str(session.context.tools.get('simion','')),
            execution_budget=str(execution_budget_path) if execution_budget_path else '',
            predecessor_manifest=str(predecessor_manifest) if predecessor_manifest else '')
        path=session.input_dir/('pulse_'+name+'_phase.json');_write(path,spec)
        credential=file_record(path,'required_evidence');session.add_input('pulse_'+name+'_phase',credential)
        immutable=[credential,*resource_records,request_record,*([execution_budget_record] if execution_budget_record else [])]
        if predecessor_record:immutable.append(predecessor_record)
        launch = dict(executable=session.context.powershell_executable,
            arguments=['-NoLogo','-NoProfile','-NonInteractive','-File',resource['path'],
                       '-PhaseSpec',str(path),'-Python',str(session.context.python_executable)],
            role=role,stage=stage,limits={'transient_run_directory_bytes':committed_new_bytes},
            immutable_input_records=immutable,require_store_worker_ack=True)
        if name != 'comsol' or adopt:
            session.run_process('pulse_'+name, **launch)
            return
        from msplatform.adapters.comsol.paired_pulse import PRIVATE_WORK_ENV, validate_stopped_pulse_writer
        from msplatform.execution.processes import ProcessExecutionError

        assert private_work is not None
        primary = None
        try:
            session.run_process('pulse_'+name, **launch,
                environment={PRIVATE_WORK_ENV: str(private_work)}, run_in_native_work=True)
        except BaseException as error:
            primary = error
            raise
        finally:
            # Outer monitoring accounts for this Store's scratch. The delegated
            # launcher and phase must additionally prove their own release.
            if not isinstance(primary, ProcessExecutionError) or primary.receipt.get("not_started") is not True:
                private_writer_uncertain = True
                session.mark_native_work_writer_uncertain(True)
                try:
                    closeout = _read(session.result_dir/'paired_pulse_comsol_native_completion.json')
                    if (closeout.get('writer_completion_unknown') is not False
                            or closeout.get('host_release_unknown') is not False):
                        raise ValueError('COMSOL pulse phase closeout is unconfirmed')
                    validate_stopped_pulse_writer(session.artifact_run_dir/'logs/comsol_completion.json',
                                                  session.run_id)
                except Exception as status:
                    if primary is None:
                        raise
                    primary.add_note(f'Private COMSOL pulse writer unconfirmed: {status}')
                else:
                    session.mark_native_work_writer_uncertain(False)
                    private_writer_uncertain = False
    try:
        session.add_input('paired_pulse_request',_copy(request_record,session.input_dir/'store_request.json'))
        session.add_input('paired_pulse_calculation',caller_record)
        for name in phases:
            active=name
            if name=='prepare':
                phase(name)
                plan=session.input_dir/'pulse/paired_accelerator_pulse_plan.json'
                completed=dict(particle_model=None,particle_exports=None,simion_baseline=None,simion_replay=None,
                    simion_workbench=None,simion_dispatch=None,simion_field=None,partial_units=[],replay_partial_units=[])
                if predecessor_manifest is not None:
                    snapshot=session.input_dir/'predecessor_manifest.json';_copy(predecessor_record,snapshot)
                    completed=load_completed_pulse_stages(plan,predecessor_manifest,snapshot)
                    # Bind every original reused record, including flat original particle provenance.
                    def bind(value):
                        if isinstance(value,dict):
                            if {'path','bytes','sha256'}<=value.keys():
                                session.add_input('completed_parent_'+str(len(_read(session.run_config)['inputs'])),value)
                            else:
                                for item in value.values():bind(item)
                        elif isinstance(value,list):
                            for item in value:bind(item)
                    bind(completed)
                _write(session.input_dir/'completed_pulse_stages.json',completed)
                if not dry_run and completed.get('particle_exports') is None:
                    from msplatform.adapters.comsol.paired_pulse import materialize_comsol_task
                    frozen=_read(session.input_dir/'pulse_frozen_context.json')
                    saved=record_path(completed['particle_model']) if completed.get('particle_model') else None
                    private_work = session.native_work_directory()
                    task=materialize_comsol_task(plan,session.artifact_run_dir/'comsol',
                        Path(frozen['execution_root']),saved_particle_model=saved,private_work=private_work)
                    _write(session.input_dir/'pulse_comsol_task.json',task)
            else:
                key={'baseline':'simion_baseline','replay':'simion_replay','comsol':'particle_exports'}.get(name)
                phase(name,adopt=key is not None and completed.get(key) is not None)
    except BaseException as error:
        failure=error
        # The process receipt and full required-evidence log remain authoritative.
        # Also expose the original phase error when an outer CLI prints only the
        # common nonzero-exit exception, including failures before phase receipts.
        stderr=session.log_dir/f"operation_{phases.index(active)+1:04d}.stderr.log"
        if stderr.is_file():
            detail=stderr.read_text(encoding='utf-8-sig',errors='replace')
            if detail.strip():error.add_note('Paired pulse phase stderr: '+detail[-4096:])
        raise
    finally:
        try:
            for name in phases:
                path=session.result_dir/('paired_pulse_'+name+'_native_completion.json')
                if path.is_file():phase_receipts[name]=_read(path)
            native=[row for receipt in phase_receipts.values() for row in receipt['operations']]
            releases=[row for receipt in phase_receipts.values() for row in receipt['resource_releases']]
            unknown=private_writer_uncertain or any(row['writer_completion_unknown'] for row in phase_receipts.values())
            if active == 'comsol' and 'comsol' not in phase_receipts:
                unknown = True
            host_unknown=any(row['host_release_unknown'] for row in phase_receipts.values())
            plan_path=session.input_dir/'pulse/paired_accelerator_pulse_plan.json'
            plan=_read(plan_path) if plan_path.is_file() else None
            summary=dict(schema_version=1,role='paired_accelerator_pulse_summary',
                execution_status='host_release_unconfirmed' if host_unknown else 'writer_completion_unknown' if unknown else 'failed' if failure else 'completed',
                data_validity='incomplete' if failure else 'valid',scientific_result='NOT_EVALUATED' if failure else 'preparation_only' if dry_run else 'diagnostic_only',
                qualification='no_numerical_equivalence_GUI_or_Formal_qualification',dry_run=dry_run,
                particle_count=plan['particle_count'] if plan else None,native_executed=bool(native),
                reused_particle_solution=completed.get('particle_model') is not None,
                reused_simion_baseline=completed.get('simion_baseline') is not None,
                reused_simion_replay=completed.get('simion_replay') is not None,
                reused_particle_exports=completed.get('particle_exports') is not None,
                failure_stage=(phase_receipts.get(active,{}).get('failure_stage') or active) if failure else None,
                failure_reason=(phase_receipts.get(active,{}).get('failure_reason') or str(failure)) if failure else None,
                recovery_action='inspect_host_release' if host_unknown else 'inspect_writer_completion' if unknown else 'inspect_preserved_stage_evidence' if failure else 'none',
                secondary_errors=[item for row in phase_receipts.values() for item in row.get('secondary_errors',[])],
                phase_timings_seconds={key:value for phase,row in phase_receipts.items()
                    for key,value in row.get('phase_timings_seconds',{phase:row['elapsed_seconds']}).items()},
                total_elapsed_seconds=time.monotonic()-started,
                native_path_preparation={key:sum(row['native_path_preparation'][key] for row in phase_receipts.values()) for key in ('calls','elapsed_seconds','transport_bytes')})
            _write(session.result_dir/'paired_pulse_summary.json',summary)
            _write(session.result_dir/'paired_pulse_native_completion.json',dict(operations=native,resource_releases=releases))
            outputs=declare_stage_payload(session)
            if failure is not None:
                failure.failure_output_paths=outputs
                actual=phase_receipts.get(active,{})
                if actual.get('failure_reason'):
                    failure.add_note('Paired pulse scientific failure: '+actual['failure_reason'])
        except BaseException as secondary:
            if failure is None:raise
            failure.add_note('Paired pulse failure evidence selection failed: '+repr(secondary))
    return dict(status='success',summary=summary,output_paths=outputs,
        required_output_paths=[session.result_dir/'paired_pulse_summary.json',session.result_dir/'paired_pulse_native_completion.json'],
        retention_preserve_paths=[],manifest_extra_fields={})


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("Paired pulse Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("Paired pulse native stage asset_id: " + str(asset_id))


@contextmanager
def _hold_pulse_trajectory(store, reference, asset_ids: set[str]):
    if not isinstance(reference, dict) or set(reference) != {'manifest', 'product_id'}:
        raise ValueError('pulse requires an explicit current trajectory product')
    manifest = record_path(reference['manifest'])
    if not manifest.is_absolute() or store_manifest_asset(store, manifest) is None:
        raise ValueError('pulse requires a current trajectory product from the same Store')
    with guard_simion_native_source(reference, expected_kind='trajectory_result', expected_artifact_root=store.root,
                                    artifact_store=store, asset_ids=asset_ids) as source:
        yield source


def _hold_pulse_sources(guards: ExitStack, store, request: dict, asset_ids: set[str]):
    source_request = request.get('source')
    reference = source_request.get('trajectory') if isinstance(source_request, dict) else None
    source = guards.enter_context(_hold_pulse_trajectory(store, reference, asset_ids))
    discovery = load_json_object(source.data_path('observations')).get('pulse_discovery')
    if discovery is None:
        return source, None
    if not isinstance(discovery, dict) or discovery.get('phase') != 'selected':
        raise ValueError('pulse source requires the selected discovery trajectory')
    pilot = guards.enter_context(_hold_pulse_trajectory(store, discovery.get('pilot'), asset_ids))
    return source, pilot


def prepare_managed_pulse_phase(spec_path: Path, process_id: int, started: int, frozen_request: Path) -> dict:
    """Prepare only for the authenticated active Store phase and its exact request."""
    from msplatform.execution.paired_pulse_worker import authenticate_phase
    from msplatform.storage.store import ArtifactStore

    spec = authenticate_phase(spec_path, process_id, started)
    if spec['phase'] != 'prepare' or spec['adopt']:
        raise ValueError('current paired pulse preparation phase required')
    run = Path(spec['run_directory'])
    original = Path(spec['request'])
    if frozen_request.resolve(strict=True) != (run / 'inputs/request.json').resolve(strict=True):
        raise ValueError('paired pulse phase request lies outside its managed input')
    original_request = run / 'inputs/store_request.json'
    if frozen_request.read_bytes() != original_request.read_bytes():
        raise ValueError('paired pulse phase request differs from the frozen author input')
    store = ArtifactStore(spec['store_root'])
    with ExitStack() as guards:
        source, pilot = _hold_pulse_sources(guards, store, load_json_object(frozen_request), set())
        return prepare(frozen_request, run / 'inputs/pulse', trajectory_source=source, discovery_pilot=pilot,
                       source_base_dir=original.parent)


def execute_paired_accelerator_pulse(author_request, mode, predecessor, *, context: ExecutionContext, artifact_store: Any,
        caller_record, run_id: str, committed_new_bytes: int,
        solver_authorized: bool = False, execution_budget_path: Path | None = None) -> dict[str, Any]:
    """Run the paired pulse workflow under one explicit ArtifactStore reservation.

    The request, optional predecessor and execution budget remain byte guarded.
    Native execution requires explicit authorization and a matching positive budget.
    The returned mapping identifies the Store parent and native stage assets.
    """
    if mode not in {'prepare','execute'}:
        raise ValueError('pulse mode must explicitly be prepare or execute')
    dry_run=mode=='prepare'
    request_path=record_path(author_request)
    predecessor_manifest=record_path(predecessor) if predecessor is not None else None
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError("Paired pulse requires a positive Store budget")
    if type(dry_run) is not bool or type(solver_authorized) is not bool:
        raise ValueError("Paired pulse dry-run and native authorization must be boolean")
    if not dry_run and (not solver_authorized or execution_budget_path is None):
        raise ValueError("Native paired pulse execution requires SolverAuthorized and an explicit ExecutionBudgetPath")
    request_path = Path(request_path).resolve(strict=True)
    request_record = dict(author_request)
    execution_budget_path = (Path(execution_budget_path).resolve(strict=True)
                             if not dry_run and execution_budget_path is not None else None)
    execution_budget_record = (file_record(execution_budget_path, "required_evidence")
                               if execution_budget_path is not None else None)
    predecessor_manifest = Path(predecessor_manifest).resolve(strict=True) if predecessor_manifest else None
    predecessor_record = dict(predecessor) if predecessor is not None else None
    resource_records = _resource_records()
    commitment = [request_record, caller_record, *resource_records,
                  *([execution_budget_record] if execution_budget_record else []),
                  *([predecessor_record] if predecessor_record else [])]
    retention = {"policy_version": 1, "class": "solver_review", "reason": _RETENTION_REASON}
    scope = None
    with ExitStack() as guards:
        for record in commitment:
            path = Path(record["path"])
            guards.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"],
                                                       expected_sha256=record["sha256"]))
        if execution_budget_path is not None:
            _budget(execution_budget_path, committed_new_bytes)
        request = load_json_object(request_path)
        if type(request.get('schema_version')) is not int or request['schema_version'] != 2:
            raise ValueError('current paired pulse request required')
        trajectory_assets: set[str] = set()
        trajectory, pilot = _hold_pulse_sources(guards, artifact_store, request, trajectory_assets)
        if predecessor_manifest is not None:
            if store_manifest_asset(artifact_store, predecessor_manifest) is None:
                raise ValueError('paired pulse predecessor must be a terminal stage from the same Store')
            trajectory_assets.update(guards.enter_context(guard_store_manifests(artifact_store, (predecessor_record,))))
        for source in (trajectory, pilot):
            if source is not None:
                commitment.append(dict(source.reference['manifest'], path=str(source.manifest_location)))
        static_reference=dict(request["static_field_manifest"])
        static_reference['path']=str(record_path(static_reference,base_dir=request_path.parent))
        static_source=guards.enter_context(guard_current_static_field(artifact_store,static_reference))
        commitment.extend(static_source[key] for key in ('manifest','plan','solution','model','simion_receipt','cache_verification_record','field_record'))
        try:
            with standalone_native_store(artifact_store, task_key="paired-pulse:" + run_id,
                                         budget=committed_new_bytes) as scope:
                scope['required_source_assets'].update((static_source['asset_id'],static_source['model_asset_id']))
                scope['required_source_assets'].update(trajectory_assets)
                controls=current_native_artifact_scope()
                with protect_native_controls(artifact_store,run_id=controls['run_id'],
                        claim_ids=(*controls['claim_ids'],*static_source['claim_tokens']),
                        reservation_ids=controls['reservation_ids'],work_directory=controls['work_directory']):
                    try:
                        result = run_managed_stage(context, artifact_store=artifact_store,
                            descriptor=dict(project="instrument_assembly", mode=MODE,
                                            software=["Python 3.11", "PowerShell 7"] if dry_run else
                                                     ["SIMION 2020", "COMSOL 6.4", "MATLAB R2025b", "Python 3.11", "PowerShell 7"]),
                            run_id=run_id,
                            payload=dict(workflow=MODE, request=str(request_path), dry_run=dry_run,
                                         predecessor_manifest=str(predecessor_manifest) if predecessor_manifest else None),
                            committed_new_bytes=committed_new_bytes, commitment_inputs=commitment,
                            retention=retention, expected_operation_ids=PHASE_IDS[:1] if dry_run else PHASE_IDS,
                            operation_dependencies={} if dry_run else {b:(a,) for a,b in zip(PHASE_IDS,PHASE_IDS[1:])},
                            action=partial(_execute, request_path=request_path, request_record=request_record,
                                resource_records=resource_records, dry_run=dry_run,
                                execution_budget_path=execution_budget_path,execution_budget_record=execution_budget_record,
                                predecessor_manifest=predecessor_manifest,predecessor_record=predecessor_record,
                                committed_new_bytes=committed_new_bytes,caller_record=caller_record),
                            action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                            completion_api=_completion_policy, use_short_execution_path=True)
                        scope["reported_status"] = result["status"]
                    except BaseException as failure:
                        scope["reported_status"] = "failed"
                        _annotate_failure(failure, scope)
                        raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        return dict(result, run_id=run_id, store_run_id=scope["parent_run_id"],
                    store_run_path=str(scope["published_path"]), native_stage_asset_ids=list(scope["produced"]))



def _read_frozen_pulse_collection(records, prefix):
    """Admit one frozen compact collection and the exact declared typed member."""
    from msplatform.contracts.particle_source_provenance import execution_particle_ids
    from msplatform.io.manifest_records import guarded_input_records
    from msplatform.io.simion_single_flight_facts import ROLE
    from msplatform.results.simion_trajectory import (
        read_single_flight_collection_facts, require_current_simion_collection,
    )

    names = tuple(prefix + "_" + item for item in ("collection", "source_provenance", ROLE))
    if any(key not in records for key in names):
        raise ValueError("frozen paired pulse collection lacks its single-flight facts")
    collection_record, provenance_record, facts_record = (records[key] for key in names)
    with guarded_input_records((collection_record, provenance_record, facts_record)):
        collection = load_json_object(Path(collection_record["path"]))
        require_current_simion_collection(collection)
        provenance = load_json_object(Path(provenance_record["path"]))
        if record_fingerprint(collection["source_provenance_record"]) != record_fingerprint(provenance_record):
            raise ValueError("frozen pulse provenance differs from its collection")
        if provenance.get("schema_version") != 2 or provenance.get("state_kind") != "source_birth":
            raise ValueError("frozen paired pulse collection requires current original births")
        ids = execution_particle_ids(provenance, 0)
        if ids != provenance["mother_particle_ids"]:
            raise ValueError("frozen pulse observations require the complete original birth cohort")
        return read_single_flight_collection_facts(collection, ids, facts_record), provenance


def _read_pulse_source(plan: dict) -> tuple[dict, dict]:
    """Cold-check the prepared wire against the frozen, originally observed states."""
    records = plan['input_records']
    for key in ('trajectory_manifest', 'trajectory_canonical_source_states',
                'trajectory_compiled_model', 'trajectory_clock_authority',
                'trajectory_instrument_epoch', 'trajectory_observations'):
        verify_record(key, records[key])
    verify_record('pulse Cartesian source', plan['source_table'])
    collection, states = _read_frozen_pulse_collection(records, 'trajectory')
    selected_ids = plan['selected_particle_ids']
    observed = [row for row in collection['native_shared_states'] if row['candidate_time_us'] == plan['source_time_us']]
    recorded = {row['particle_id']: row for row in observed}
    discovery = collection.get('discovery_resolution')
    if discovery is not None:
        for key in ('manifest', 'observations', 'compiled_model'):
            verify_record('discovery pilot ' + key, records['discovery_pilot_' + key])
        _, pilot_states = _read_frozen_pulse_collection(records, 'discovery_pilot')
        if any(pilot_states[key] != states[key] for key in
               ('mother_particle_ids', 'mother_records', 'mother_fates', 'clock_authority_sha256')):
            raise ValueError('frozen pulse discovery pilot mother or clock differs')
        approved = discovery['decision']['selection']['selected']['eligible_ids']
        if approved != selected_ids:
            raise ValueError('frozen pulse discovery selection differs')
    elif set(recorded) != set(selected_ids):
        raise ValueError('frozen pulse observations do not cover the same original cohort')
    mother = states['mother_particle_ids']
    birth_times = {row['particle_id']: row['particle_birth_time_us'] for row in states['mother_records']}
    if (len(recorded) != len(observed) or not set(selected_ids) <= recorded.keys() or mother != plan['original_mother_particle_ids']
            or {str(pid): time for pid, time in birth_times.items()} != plan['original_birth_times_us']):
        raise ValueError('frozen pulse observations or original birth identities differ')
    from msplatform.io.paired_pulse_source_table import read_source_table
    rows = read_source_table(plan['source_table'], frame_id=plan['frame_id'],
        clock_epoch_id=plan['clock_epoch_id'], source_time_us=plan['source_time_us'],
        expected_particle_ids=selected_ids)
    if [int(row['particle_id']) for row in rows] != selected_ids:
        raise ValueError('Cartesian source table order/identity differs')
    source = {int(row['particle_id']): row for row in rows}
    for pid, row in source.items():
        state = recorded[pid]
        if (float(row['mass_amu']) != plan['mass_amu'] or int(row['charge_state']) != plan['charge_state']
                or float(row['kinetic_energy_eV']) != state['kinetic_energy_eV']):
            raise ValueError('Cartesian source species or energy differs from the frozen observation')
        for axis in 'xyz':
            position, velocity = float(row[f'{axis}_mm']), float(row[f'v{axis}_m_per_s'])
            if (not math.isfinite(position) or not math.isfinite(velocity) or position != state[f'{axis}_mm']
                    or velocity != state[f'v{axis}_mm_per_us'] * 1000):
                raise ValueError('Cartesian source 6D differs from the recorded state')
    return dict(selected_rows=[recorded[pid] for pid in selected_ids], original_birth_times_us=birth_times), source


_NATIVE_RUN_PATH_LUA = "src/msplatform/execution/resources/native_run_path.lua"


def _frozen_native_run_path(code_root: Path) -> Path:
    """Read from the same authoritative tree as the other native program inputs."""
    path = (code_root / _NATIVE_RUN_PATH_LUA).resolve()
    if not path.is_relative_to(code_root):
        raise ValueError("paired pulse native run path helper escapes the frozen code root")
    if not path.is_file():
        raise FileNotFoundError("paired pulse frozen native run path helper is missing")
    return path


def materialize_simion_batches(
    plan_path: Path, output_dir: Path, batches: list[list[int]], *,
    field_pa: Path, code_root: Path, seed_iob: Path, batch_indices: list[int] | None = None,
) -> list[dict]:
    """Write one Program/FLY2/IOB task per external explicit ID slice.

    IDs may be noncontiguous; no row is renumbered or resampled. Batches must
    be disjoint. The caller owns coverage with any reused completed batches.
    Source table and original recorded states are each read once for this call.
    """
    plan_path, code_root = plan_path.resolve(), code_root.resolve()
    plan = _read(plan_path)
    if type(plan.get('schema_version')) is not int or plan['schema_version'] != 3 or 'source_csv' in plan or plan.get('role') != 'paired_accelerator_pulse_plan':
        raise ValueError("current paired accelerator pulse plan required")
    static = _read(Path(plan["static_plan"]["path"]))
    field = read_current_simion_field_receipt(plan)
    baseline = Path(field["field_record"]["path"]).resolve()
    if field_pa.resolve() != baseline:
        raise ValueError("SIMION pulse requires the selected original baseline ON PA")
    if any(value != 0 for value in plan["off_electrode_voltages_v"].values()):
        raise ValueError("single-field pulse requires zero OFF voltages")
    selection, source = _read_pulse_source(plan)
    flattened = [value for batch in batches for value in batch]
    if (not batches or any(not batch for batch in batches) or any(type(value) is not int for value in flattened)
            or len(set(flattened)) != len(flattened) or not set(flattened) <= set(source)):
        raise ValueError("external batches must contain disjoint known particle IDs")
    from msplatform.adapters.simion.paired_pulse import render_simion_batches
    native_path_source = _frozen_native_run_path(code_root).read_text(encoding="utf-8-sig")
    return render_simion_batches(plan, static, selection, source, output_dir, batches,
        field_pa=baseline, code_root=code_root, seed_iob=seed_iob,
        native_path_source=native_path_source, batch_indices=batch_indices)




def plan_simion_replay_continuation(stages: dict, run: Path) -> dict | None:
    """Reuse only manifest-bound complete replay units from the fixed predecessor."""
    rows=stages.get('replay_partial_units',[])
    if not rows or not any(row['is_complete'] for row in rows):
        return None
    parent=Path(stages['manifest']['source_path']).parent
    directory=run.resolve()/'inputs/pulse_replay_continuation'
    units=[WholeUnitReplayUnit(row['key'],tuple(Path(p) for p in row['terminal_outputs']),row['is_complete']) for row in rows]
    plan=build_whole_unit_replay_plan(predecessor_run_dir=parent,output_dir=directory,units=units)
    return dict(plan=plan,plan_record=file_record(directory/'simion_whole_unit_replay_plan.json'))


def prepare_dispatch_request(run: Path,plan_path: Path,code_root: Path,field_pa: Path) -> dict:
    """Bind a request for the existing public scheduler/profile mechanism."""
    run,code_root=run.resolve(),code_root.resolve()
    plan=_read(plan_path);static=_read(Path(plan["static_plan"]["path"]))
    publication=read_current_simion_field_receipt(plan)
    member=publication["field_record"]
    if field_pa.resolve()!=Path(member["path"]).resolve():
        raise ValueError("dispatch field differs from frozen original ON field")
    code={name:record_fingerprint(file_record(code_root/name)) for name in (
        "src/msplatform/applications/paired_accelerator_pulse.py",
        "src/msplatform/contracts/paired_pulse_identity.py",
        "src/msplatform/io/paired_pulse_observation_table.py",
        "src/msplatform/adapters/simion/paired_pulse.py","src/msplatform/adapters/simion/particle_source_wire.py",
        "src/msplatform/adapters/simion/trajectory_quality.py",
        "src/msplatform/results/single_reflection_source.py",
        "src/msplatform/adapters/simion/resources/pulse_timing_hook.lua","src/msplatform/adapters/simion/resources/voltage_waveforms.lua",
        "src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua")}
    code[_NATIVE_RUN_PATH_LUA] = record_fingerprint(file_record(_frozen_native_run_path(code_root)))
    request=dict(solver="SIMION",field_kind="electrostatic",independent_particles=True,
                 particle_count=plan["particle_count"],trajectory_quality=plan["numerics"]["simion_trajectory_quality"],
                 frontend_cell_mm_xyz=static["native_geometry_compilation"]["grid"]["cell_mm_xyz"],
                 frontend_pa0_sha256=member["sha256"],workload_topology_id="paired_oa_one_ordinary_on_pa_v1",
                 field_loading_policy_id="readonly_on_pa_direct_off_zero_v1",
                 case_input_sha256=canonical_json_sha256(dict(physics=pulse_source_identity(plan),simion_numerics=simion_numerical_identity(plan),code=code)))
    path=run/"inputs/pulse_dispatch_request.json";write_frozen_json(path,request)
    return dict(dispatch_request_path=str(path),particle_count=plan["particle_count"],request=request)


def materialize_batches(run: Path,plan_path: Path,dispatch: dict, *,code_root: Path,field_pa: Path,seed_iob: Path,
                        materialize_case_ids: set[str] | None=None) -> dict:
    """Map public source-row intervals to original IDs; reuse existing controls."""
    run=run.resolve();plan=_read(plan_path)
    batch_plan=batch_plan_from_dispatch(dispatch) if dispatch.get("role")=="simion_repository_dispatch_plan" else dispatch
    if (batch_plan.get("role")!="simion_single_wave_particle_batch_plan" or batch_plan.get("particle_count")!=plan["particle_count"]
            or batch_plan.get("batch_count")!=len(batch_plan["batches"])):
        raise ValueError("public dispatch population differs from the frozen source")
    identity=simion_case_identity(plan);cases=[];seen=[];missing=[]
    for index,batch in enumerate(batch_plan["batches"],1):
        low,high=batch["particle_id_min"],batch["particle_id_max"]
        if (any(type(v) is not int for v in (low,high,batch["count"],batch["index"])) or batch["index"]!=index
                or not 1<=low<=high<=plan["particle_count"] or batch["count"]!=high-low+1):
            raise ValueError("invalid public source-row interval")
        seen.extend(range(low,high+1));ids=plan["selected_particle_ids"][low-1:high]
        directory=run/f"simion/pulse/batch_{index:04d}"
        receipt=directory/"case_metadata.json"
        name=f"batch_{index:04d}__rows_{low:06d}_{high:06d}"
        if materialize_case_ids is not None and name not in materialize_case_ids:
            continue
        if receipt.exists():
            case=_read(receipt)
            if case.get("case_id")!=name or case.get("expected_particle_ids")!=ids or case.get("input_identity")!=identity:
                raise ValueError("retained observed batch controls differ from current inputs")
            for record in case["control_records"]:
                verify_record("retained batch control",record)
            cases.append(case)
        else:
            missing.append((batch,ids,name,receipt))
    coverage=batch_plan.get("coverage","complete_population")
    if (seen!=sorted(set(seen)) or coverage not in ("complete_population","initial_observation_only")
            or coverage=="complete_population" and seen!=list(range(1,plan["particle_count"]+1))
            or coverage=="initial_observation_only" and (len(batch_plan["batches"])!=1 or seen!=list(range(1,len(seen)+1)))):
        raise ValueError("public batch coverage overlaps or omits its declared population")
    if missing:
        tasks=materialize_simion_batches(plan_path,run/"simion/pulse",[entry[1] for entry in missing],
             code_root=code_root,field_pa=field_pa,seed_iob=seed_iob,batch_indices=[entry[0]["index"] for entry in missing])
        for task,(batch,ids,name,receipt) in zip(tasks,missing,strict=True):
            paths=task["paths"];directory=Path(paths["paired_pulse.iob"]).parent
            case=dict(index=batch["index"],case_id=name,count=len(ids),expected_particle_ids=ids,source_row_range=[batch["particle_id_min"],batch["particle_id_max"]],
                simion_particle_id_offset=0,merge_offset=0,working_directory=str(directory),environment={},
                stdout=str(run/f"logs/pulse.{name}.stdout.log"),stderr=str(run/f"logs/pulse.{name}.stderr.log"),
                fly_arguments=["--nogui","--noprompt","fly",paths["paired_pulse.iob"]],
                iob_builder_arguments=["--nogui","--noprompt","lua",paths["build_iob.lua"],paths["build_spec.lua"],"build"],
                reopen_arguments=["--nogui","--noprompt","lua",paths["build_iob.lua"],paths["build_spec.lua"],"verify"],
                iob_path=paths["paired_pulse.iob"],receipt_path=str(receipt),paths=paths,input_identity=identity,
                control_records=[file_record(Path(paths[name])) for name in ("paired_pulse.lua","paired_pulse.fly2","build_iob.lua","build_spec.lua")])
            write_frozen_json(receipt,case);cases.append(case)
    return dict(schema_version=1,role="paired_accelerator_pulse_batch_materialization",coverage=coverage,
                scheduled_particle_ids=[plan["selected_particle_ids"][i-1] for i in seen],
                pending_particle_ids=[pid for i,pid in enumerate(plan["selected_particle_ids"],1) if i not in seen],
                batches=sorted(cases,key=lambda c:c["index"]),gui_case=None)


def materialize_simion_continuation(plan_path: Path,run: Path,stages: dict, *,code_root: Path,field_pa: Path,seed_iob: Path) -> dict | None:
    """Delegate immutable complete units to the sole public continuation planner."""
    if stages["simion_workbench"] is None:
        return None
    if stages["simion_baseline"] is not None:
        raise ValueError("complete baseline needs only its missing replay, not batch continuation")
    run=run.resolve();source=Path(stages["manifest"]["source_path"]).parent
    units=[WholeUnitReplayUnit(row["key"],tuple(Path(p) for p in row["terminal_outputs"]),row["is_complete"]) for row in stages["partial_units"]]
    directory=run/"inputs/pulse_continuation"
    planned=build_whole_unit_replay_plan(predecessor_run_dir=source,output_dir=directory,units=units)
    replay={row["key"] for row in planned["units"] if row["action"]=="replay"}
    parent_workbench=_read(record_path(stages["simion_workbench"]))
    dispatch=stages.get('recovered_dispatch') or _read(record_path(stages["simion_dispatch"]))
    dispatch_path=record_path(stages["simion_dispatch"])
    if stages.get('recovered_dispatch') is not None:
        dispatch_path=directory/'recovered_dispatch_plan.json'
        write_frozen_json(dispatch_path,dispatch)
    workbench=materialize_batches(run,plan_path,dispatch,code_root=code_root,field_pa=field_pa,seed_iob=seed_iob,materialize_case_ids=replay)
    units_by_key={unit['key']:unit for unit in planned['units']}
    workbench["batches"].extend({**case,'continuation_source':units_by_key[case['case_id']]}
        for case in parent_workbench["batches"] if case["case_id"] not in replay)
    workbench["batches"].sort(key=lambda case:case["index"])
    return dict(fixed_dispatch_plan_path=str(dispatch_path),
                continuation_plan_path=str(directory/"simion_whole_unit_replay_plan.json"),
                continuation_record=file_record(directory/"simion_whole_unit_replay_plan.json"),
                workbench=workbench,field=stages["simion_field"])


def main(argv=None) -> int:
    from msplatform.execution.paired_pulse_worker import authenticate_phase

    # Scheduler renderer actions inherit their PS owner's exact phase capability;
    # they cannot launch native processes or grant resources.
    path = os.environ.get('MASS_SPECTROMETRY_PAIRED_PULSE_PHASE_SPEC')
    if not path:
        raise ValueError('paired pulse renderer requires a managed phase capability')
    spec = authenticate_phase(Path(path), os.getppid())
    if spec['phase'] != 'baseline' or spec['adopt']:
        raise ValueError('renderer is admitted only by a real baseline phase')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare-dispatch', 'materialize-batches'))
    for name in ('run', 'plan', 'code-root', 'field-pa', 'seed-iob'):
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--phase', choices=('pulse',), required=True)
    parser.add_argument('--batch-plan', type=Path)
    args = parser.parse_args(argv)
    if args.run.resolve() != Path(spec['run_directory']).resolve():
        raise ValueError('renderer run differs from its Store phase')
    if args.action == 'prepare-dispatch':
        if args.batch_plan is not None:
            parser.error('prepare-dispatch does not consume a batch plan')
        result = prepare_dispatch_request(args.run, args.plan, args.code_root, args.field_pa)
    else:
        if args.batch_plan is None:
            parser.error('materialize-batches requires the public batch plan')
        dispatch = json.loads(args.batch_plan.read_text(encoding='utf-8-sig'))
        result = materialize_batches(args.run, args.plan, dispatch, code_root=args.code_root,
                                     field_pa=args.field_pa, seed_iob=args.seed_iob)
    print(json.dumps(result, allow_nan=False))
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
