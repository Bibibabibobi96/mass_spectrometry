"""Admit and publish one exact OA response-bank focus flight through Store."""
from __future__ import annotations
import argparse
from typing import Any,Mapping
from msplatform.particle_release.release import validate_materialized_release
from msplatform.io.release_state_table import read_release_state_table
from msplatform.components.orthogonal_accelerator.focus_source import project_focus_source
from msplatform.adapters.simion.oa_focus_source import write_focus_source

from contextlib import ExitStack
from functools import partial
from dataclasses import replace
import math
import time
import json
from importlib.resources import files
from pathlib import Path
from tempfile import mkdtemp

from msplatform.adapters.simion.oa_focus_flight import flight_arguments
from msplatform.applications.oa_focus_model import prepare_focus_plan
from msplatform.particle_release.release import validate_release_spec
from msplatform.adapters.simion.native_completion import retention_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.manifest_verification import verify_run_manifest
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity,file_sha256
from msplatform.io.manifest_records import file_record, record_path, verify_record, validate_file_record
from msplatform.execution.recorded_file_removal import write_json_atomic


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _hold(stack, record):
    record = validate_file_record(record, 'OA focus flight source')
    if not Path(record['path']).is_absolute():
        raise ValueError('OA focus source identity requires an absolute recorded path')
    path = record_path(record).resolve(strict=True)
    verify_record('OA focus flight source', record)
    stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
    return path


def _bound(stack, manifest, root, path):
    path = path.resolve(strict=True)
    matches = [r for r in manifest['outputs'] if record_path(r, base_dir=root) == path]
    if len(matches) != 1:
        raise ValueError('Focus PA source output is not uniquely manifest-bound: '+str(path))
    return _hold(stack, dict(matches[0], path=str(path)))


def _admit(stack, request):
    parent = _hold(stack, request.pa_build_manifest)
    if parent.name != 'run_manifest.json':
        raise ValueError('Focus flight requires the exact PA producer manifest')
    manifest = _read(parent)
    if manifest.get('status') not in ('success', 'checkpoint'):
        raise ValueError('Focus PA source is neither successful nor a retained checkpoint')
    verify_run_manifest(parent, require_status=manifest['status'],
        require_project='orthogonal_accelerator', require_mode='component_focus_pa_build', retention_api=retention_api)
    root = parent.parent
    result_path = _bound(stack, manifest, root, root/'results/component_focus_pa_result.json')
    plan_path = _bound(stack, manifest, root, root/'results/component_focus_pa_plan.json')
    result = _read(result_path)
    if (result.get('role') != 'orthogonal_accelerator_component_focus_pa_result'
            or result.get('status') != 'published' or result.get('action_required') != 'complete'):
        raise ValueError('Focus flight requires a published response bank')
    checkpoint = _bound(stack, manifest, root, Path(result['runtime_checkpoint_path']))
    saved = _read(checkpoint)
    controller = Path(request.runtime_controller).resolve(strict=True)
    if (controller != Path(result['runtime_controller_path']).resolve(strict=True)
            or controller != Path(saved['directory']).resolve(strict=True)/'orthogonal_accelerator_focus.pa0'
            or saved.get('cache_key') != result['cache_key']
            or saved.get('generation_sha256') != result['generation_sha256']):
        raise ValueError('Focus private runtime differs from its manifest-bound checkpoint')
    generation = Path(result['generation_directory']).resolve(strict=True)
    if controller.is_relative_to(generation):
        raise ValueError('Focus flight refuses a runtime inside the published response bank')
    count = _read(plan_path)['electrode_count']
    expected = {f'orthogonal_accelerator_focus.pa{i}' for i in range(count+1)}
    members = saved.get('members', [])
    if (len(members) != len(expected) or {r['name'] for r in members} != expected
            or {p.name for p in controller.parent.iterdir() if p.is_file()} != expected):
        raise ValueError('Focus private runtime inventory differs from its checkpoint')
    if any((controller.parent/r['name']).stat().st_size != r['bytes'] for r in members):
        raise ValueError('Focus private runtime size differs from its checkpoint')
    campaign = _hold(stack, request.campaign)
    release = _hold(stack, request.release_spec)
    release_value = _read(release)
    validate_release_spec(release_value)
    if release_value['particle_count'] != 100 or release_value['frame_id'] != 'orthogonal_accelerator_exit_origin_v1':
        raise ValueError('Focus flight requires the original N=100 exit-origin release')
    contract_path = _hold(stack, dict(manifest['inputs']['component_contract'],
        path=str(record_path(manifest['inputs']['component_contract'], base_dir=root))))
    campaign_value = _read(campaign)
    campaign_value['release_spec'] = release_value
    plan = _read(plan_path)
    derived = prepare_focus_plan(campaign_value, campaign_path=campaign,
        geometry_profile=_read(contract_path)['geometry_profiles'][campaign_value['geometry_profile_id']],
        mesh_mm_per_gu=plan['numerical_domain']['mesh_mm_per_gu'])
    if any(derived[key] != plan[key] for key in ('geometry_profile_id', 'electrode_count', 'layout', 'numerical_domain')):
        raise ValueError('Focus flight campaign differs from the published PA geometry or numerical domain')
    return parent, controller, campaign, release, [file_record(p, 'required_evidence')
        for p in (parent, result_path, plan_path, checkpoint, contract_path, campaign, release)]


def _declare(session, paths):
    for path in paths:
        session.declare_file(path, 'solver_native_binary' if path.suffix.lower() in {
            '.pa', '.pa#', '.iob', '.fly2'} or '.pa' in path.name.lower() else 'required_evidence')



def _copy_focus_flight_runtime(session, records, *, limits):
    """Receive one authenticated family and give the vendor only stage-owned copies."""
    if sum(record['bytes'] for record in records) >= limits['transient_run_directory_bytes']:
        raise ValueError('Focus flight private runtime exceeds its existing stage budget')
    directory = session.input_dir / 'focus_flight_runtime'
    directory.mkdir(parents=True, exist_ok=False)
    for index, record in enumerate(records):
        source = record_path(record)
        path = directory / source.name
        session.declare_file(path, 'solver_native_binary')
        copied = freeze_file(source, path, retention_role='solver_native_binary')
        if any(copied[key] != record[key] for key in ('bytes', 'sha256')):
            raise ValueError('Focus flight private copy differs from the sealed runtime input')
        # Bind the admitted source, not the vendor's potentially writable copy.
        session.add_input(f'focus_runtime_source_pa{index}', record)
        session._account_store_growth(None)
    return directory / Path(records[0]['path']).name


def _run_native_flight(session, *, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict], role: str, launcher_record: dict) -> None:
    frozen = freeze_file(script, session.input_dir/'component_focus_flight_action.ps1', retention_role='required_evidence')
    if any(frozen[key] != launcher_record[key] for key in ('bytes', 'sha256')):
        raise ValueError('Frozen focus launcher differs from admitted source')
    session.add_input('focus_flight_launcher', frozen)
    transport = session.declare_file(session.input_dir/'action_transport.json', 'required_evidence')
    write_json_atomic(transport, dict(schema_version=1, role='oa_focus_store_action_transport',
        package=dict(run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
            input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
            run_config=str(session.run_config), summary=str(session.run_dir/'summary.json'))))
    session.add_input('action_transport', file_record(transport, 'required_evidence'))
    session.run_process('action', executable=session.context.powershell_executable, arguments=flight_arguments(script=script, transport=transport, arguments=arguments),
        role=role, stage='flight', limits=limits,
        immutable_input_records=[file_record(script, 'required_evidence'),
            file_record(transport, 'required_evidence'), frozen, *source_records])


def _execute(session, *, arguments, limits, records, script, launcher_record, implementation_records,
             runtime_records):
    session.add_input('focus_pa_producer_manifest', records[0])
    frozen_code = []
    for index, record in enumerate(implementation_records):
        target = session.declare_file(session.input_dir/'focus_flight_code'/f'{index}_{Path(record["path"]).name}', 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        frozen = freeze_file(Path(record['path']), target, retention_role='required_evidence')
        if any(frozen[key] != record[key] for key in ('bytes', 'sha256')):
            raise ValueError('Frozen focus implementation differs from admitted source')
        session.add_input('focus_flight_code_'+str(index), frozen)
        frozen_code.append(frozen)
    records = [*records, *frozen_code]
    try:
        controller = _copy_focus_flight_runtime(session, runtime_records, limits=limits)
        private_wire_dir = Path(mkdtemp(prefix='oa-focus-native-wire-')).resolve()
        if private_wire_dir.is_relative_to(session.artifact_run_dir.resolve()):
            private_wire_dir.rmdir()
            raise ValueError('Focus native wire directory must be outside the published run')
        arguments = dict(arguments, RuntimeControllerPath=controller,
                         EventsWire=private_wire_dir/'events.csv')
        _run_native_flight(session, script=script, arguments=arguments, limits=limits,
            source_records=records, role='SIMION', launcher_record=launcher_record)
        publication_path = session.artifact_run_dir/'results/action_publication.json'
        publication = _read(publication_path)
        if publication.get('role') != 'oa_focus_action_publication' or not isinstance(publication.get('outputs'), list):
            raise ValueError('focus action did not publish its explicit output list')
        outputs = [session.canonical_path(path) for path in publication['outputs']]+[publication_path]
        required = {session.canonical_path(path) for path in (session.result_dir/'focus_observations.parquet',
                    session.log_dir/'focus_fly_process.json', session.log_dir/'focus.stderr.log')}
        if not required <= set(outputs) or any(
                path.name == 'component_focus.events.csv' for path in outputs):
            raise ValueError('Focus action must publish typed observations and actual Fly stop evidence')
        _declare(session, outputs)
        return dict(status='success', summary=_read(session.artifact_run_dir/'summary.json'),
            output_paths=outputs, required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        summary_path = session.artifact_run_dir/'summary.json'
        outputs = [summary_path] if summary_path.is_file() else []
        for name in ('results', 'simion'):
            root = session.artifact_run_dir/name
            if root.is_dir():
                outputs.extend(p for p in root.rglob('*') if p.is_file() and
                    p.name not in {'execution_completion.json', 'component_focus.events.csv'})
        outputs.extend(path for path in (session.log_dir/'focus.log', session.log_dir/'focus.stderr.log',
                                        session.log_dir/'focus_fly_process.json') if path.is_file())
        outputs = list(dict.fromkeys(outputs))
        _declare(session, outputs)
        failure.failure_output_paths = outputs
        raise


def fly_focus(request, *, context, artifact_store, run_id):
    if request.field_mode not in ('native', 'zone1_ideal', 'zone2_ideal', 'full_ideal'):
        raise ValueError('Focus flight field_mode is unsupported')
    from msplatform.applications.oa_focus_controller import hold_focus_runtime_checkpoint

    stage, policy = read_stage_policy(context, 'oa_focus_flight')
    with guard_store_manifests(artifact_store, [request.pa_build_manifest]), ExitStack() as stack:
        parent, controller, campaign, release, records = _admit(stack, request)
        result = _read(parent.parent / 'results/component_focus_pa_result.json')
        plan = _read(parent.parent / 'results/component_focus_pa_plan.json')
        _, runtime_records = stack.enter_context(hold_focus_runtime_checkpoint(artifact_store,
            Path(result['runtime_checkpoint_path']), cache_key=result['cache_key'],
            generation_sha256=result['generation_sha256'], electrode_count=plan['electrode_count']))
        if controller != Path(runtime_records[0]['path']):
            raise ValueError('Focus flight controller differs from its sealed runtime')
        script = Path(str(files('msplatform.applications').joinpath(
            'resources/component_focus_flight_action.ps1'))).resolve(strict=True)
        launcher_record = file_record(script, 'required_evidence')
        _hold(stack, launcher_record)
        from msplatform.adapters.simion import oa_focus_flight as native_flight
        implementation_records = [file_record(path, 'required_evidence') for path in
            (Path(__file__).resolve(), Path(native_flight.__file__).resolve(),
             script.with_name('focus_python.ps1').resolve(strict=True),
             Path(str(files('msplatform.execution').joinpath(
                 'resources/resource_process_support.ps1'))).resolve(strict=True))]
        for record in implementation_records:
            _hold(stack, record)
        arguments = dict(RunId=run_id, PABuildRunPath=parent.parent,
            CampaignPath=campaign, ReleaseSpecPath=release, FieldMode=request.field_mode,
            WorkspaceRoot=context.workspace, ArtifactRoot=artifact_store.root,
            PythonExe=context.python_executable, SimionExe=context.tools['simion'])
        result = run_managed_stage(context, descriptor=dict(project='orthogonal_accelerator',
            mode='component_focus_flight', software=['SIMION 2020', 'Python 3.11']), run_id=run_id,
            payload=dict(store_managed=True, field_mode=request.field_mode),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'],
            commitment_inputs=[policy, launcher_record, *records, *implementation_records], retention=stage['artifact_retention'],
            expected_operation_ids=['action'], operation_dependencies={},
            action=partial(_execute, arguments=arguments, limits=stage['limits'], records=records,
                script=script, launcher_record=launcher_record, implementation_records=implementation_records,
                runtime_records=runtime_records),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
            artifact_store=artifact_store)
        manifest = result.get('manifest')
        if manifest:
            result = dict(result, run_directory=str(Path(manifest['path']).parent))
        return result


def _flight_analysis(stack, manifest_record, *, campaign_record, release_record, plan_record, pa_manifest_record, expected_field_mode="native"):
    manifest_path = _hold(stack, manifest_record)
    verify_run_manifest(manifest_path, require_project='orthogonal_accelerator',
        require_mode='component_focus_flight', retention_api=retention_api)
    manifest = _read(manifest_path)
    config = _read(record_path(manifest['run_config'], base_dir=manifest_path.parent))
    if config.get('parameters', {}).get('field_mode') != expected_field_mode:
        raise ValueError('Focus adjustment requires the actual declared native field mode')
    producer = manifest.get('inputs', {}).get('focus_pa_producer_manifest')
    if (not isinstance(producer, dict) or record_path(producer, base_dir=manifest_path.parent) != record_path(pa_manifest_record)
            or any(str(producer.get(key, '')).lower() != str(pa_manifest_record[key]).lower() for key in ('bytes', 'sha256'))):
        raise ValueError('Focus adjustment flight PA producer identity differs')
    for name, expected in (('campaign_template.json', campaign_record),
                           ('release_spec.json', release_record), ('component_focus_pa_plan.json', plan_record)):
        record = manifest.get('inputs', {}).get(name)
        if not isinstance(record, dict) or any(str(record.get(key, '')).lower() != str(expected[key]).lower()
                for key in ('bytes', 'sha256')):
            raise ValueError('Focus adjustment flight input identity differs: '+name)
    analysis = _bound(stack, manifest, manifest_path.parent, manifest_path.parent/'results/focus_analysis.json')
    return manifest_path, analysis


def flight_context_before_deadline(session, *, index, deadline):
    remaining=math.floor(deadline-time.monotonic())
    if remaining<=0:
        raise TimeoutError('OA focus scientific operation wall-clock budget exhausted')
    policy,record=read_stage_policy(session.context,'oa_focus_flight')
    document=_read(Path(record['path']))
    document['stages']['oa_focus_flight']['limits']['wall_clock_seconds']=min(remaining,policy['limits']['wall_clock_seconds'])
    target=session.declare_file(session.input_dir/f'trial_{index}_stage_policy.json','required_evidence')
    write_json_atomic(target,document)
    session.add_input('trial_policy_'+str(index),file_record(target))
    return replace(session.context,stage_policy_path=target)


def _load_rows(receipt: Mapping[str, Any], particle_count: int) -> list[dict[str, Any]]:
    table = Path(str(receipt["state_table"]["path"]))
    rows = read_release_state_table(table)
    if len(rows) != particle_count:
        raise ValueError("release table count differs from campaign")
    for expected, row in enumerate(rows, 1):
        if int(row["particle_id"]) != expected:
            raise ValueError("release IDs must be contiguous")
    return rows

def materialize_focus_source(
    receipt_path: Path,
    campaign_path: Path,
    provider_plan_path: Path,
    fly2_path: Path,
    source_states_path: Path,
    resolved_projection: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write one run-local FLY2/source-state pair after physical source validation."""
    receipt = validate_materialized_release(receipt_path)
    campaign = json.loads(campaign_path.read_text(encoding="utf-8"))
    spec = campaign["release_spec"]
    if receipt["release_spec"] != spec:
        raise ValueError("common release differs from component campaign")
    mapping=resolved_projection if resolved_projection is not None else campaign['simion_projection']
    try:
        plan=json.loads(provider_plan_path.read_text(encoding='utf-8'))
        plan['numerical_domain'];plan['layout']
    except (OSError,KeyError,TypeError,json.JSONDecodeError) as error:
        raise ValueError('provider focus plan is unreadable') from error
    rows=_load_rows(receipt,int(spec['particle_count']))
    prepared=project_focus_source(rows,spec=spec,projection=mapping,provider_plan=plan)
    hashes=write_focus_source(prepared,fly2_path=fly2_path,source_states_path=source_states_path)
    return {
        "schema_version": 1,
        "role": "orthogonal_accelerator_component_focus_simion_projection",
        "status": "materialized",
        "mapping": mapping,
        "provider_plan_sha256": file_sha256(provider_plan_path),
        "provider_source_exit_interval_mm": prepared["provider_source_exit_interval_mm"],
        "particle_count": len(prepared["beams"]),
        "release_receipt_sha256": file_sha256(receipt_path),
        "release_state_table_sha256": receipt["state_table"]["sha256"],
        "fly2_sha256": hashes["fly2_sha256"],
        "source_states_sha256": hashes["source_states_sha256"],
    }

def main_source() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release-receipt", required=True, type=Path)
    parser.add_argument("--campaign", required=True, type=Path)
    parser.add_argument("--provider-plan", required=True, type=Path)
    parser.add_argument("--resolved-projection", type=Path)
    parser.add_argument("--fly2", required=True, type=Path)
    parser.add_argument("--source-states", required=True, type=Path)
    parser.add_argument("--receipt", required=True, type=Path)
    arguments = parser.parse_args()
    try:
        projection = (json.loads(arguments.resolved_projection.read_text(encoding="utf-8"))
                      if arguments.resolved_projection else None)
        result = materialize_focus_source(arguments.release_receipt, arguments.campaign, arguments.provider_plan,
                             arguments.fly2, arguments.source_states, projection)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"ACCELERATOR_COMPONENT_FOCUS_SOURCE=FAIL ERROR={error}")
        return 1
    arguments.receipt.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"ACCELERATOR_COMPONENT_FOCUS_SOURCE=PASS PARTICLES={result['particle_count']}")
    return 0


if __name__=='__main__':
    raise SystemExit(main_source())
