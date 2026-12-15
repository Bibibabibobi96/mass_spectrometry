"""One real field-member worker under the caller's protected native Store scope.

The Store owns member claims, build publication, accounting and recovery. This
worker executes the requested native work and reports actual child observations;
it never creates a PA-family transaction, capacity lease or recovery journal.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
from typing import Any, Mapping

from msplatform.execution.context import ExecutionContext
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution.processes import ProcessExecutionError, run_observed_process, inherited_host_token
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.field_audit import audit_input_identity
from msplatform.adapters.simion.field_audit import render_audit_spec
from msplatform.adapters.simion.native_plans import operating_member_identity, plan_operating_member
from msplatform.adapters.simion.native_io import apply_native_io_mode


def _audit_plan(field_plan: dict, domain_id: str, member_id: str, identity: dict,
                native_plan) -> dict:
    """Project audit protocol from the same checked native member plan, no formulas."""
    domain = next(row for row in field_plan["field_design"]["domains"] if row["domain_id"] == domain_id)
    point = copy.deepcopy(next(row for row in field_plan["field_design"]["working_points"]
        if (row.get("working_point_id") or row["kind"]) == member_id))
    refine, export, _audit = native_plan.operations
    labels = sorted(int(key) for key in point["electrode_voltages_v"])
    point.update(path=export["outputs"][0], filename=Path(export["outputs"][0]).name,
                 voltage_argument=refine["arguments"][-2])
    result = dict(domain_id=domain_id, identity=identity,
        boundary_policy=domain["boundary_policy"],
        grid=[domain["dimensions"]["n"+axis] for axis in "xyz"] +
             [domain["cell_mm_xyz"][axis] for axis in "xyz"],
        physical_electrode_ids=labels, physical_samples=domain["physical_samples"], working_points=[point])
    raw = Path(refine["arguments"][4])
    expected = next(iter(native_plan.materializations.values()))
    if render_audit_spec(result, raw, Path(export["outputs"][0]).parent) != expected:
        raise ValueError("Member audit projection differs from the canonical native plan")
    return result


def _native_operation(context: ExecutionContext, operation: dict, *, executable: Path,
                      run_directory: Path, directory: Path, logs: Path,
                      limits: Mapping[str, Any], observations: list[dict],
                      allow_asynchronous_io: bool | None = None,
                      native_path_projection: dict | None = None,
                      immutable_input_records: tuple | list = ()) -> None:
    name = operation["operation_id"]
    stdout, stderr, usage = (logs / (name + suffix) for suffix in (".stdout.log", ".stderr.log", ".usage.json"))
    receipt = None
    primary = None
    try:
        arguments = operation["arguments"]
        environment = None
        if native_path_projection is not None:
            from msplatform.execution.run_paths import project_run_path
            persistent, execution = (native_path_projection[key] for key in ("artifact_run_dir", "run_dir"))
            arguments = [project_run_path(value, persistent, execution) for value in arguments]
            directory = Path(project_run_path(directory, persistent, execution))
            environment = dict(MASS_SPECTROMETRY_RUN_DIRECTORY=persistent,
                               MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY=execution)
        receipt = run_observed_process(context, executable=executable,
            arguments=apply_native_io_mode([str(executable), *arguments],
                allow_asynchronous_io=allow_asynchronous_io)[1:],
            working_directory=directory, run_directory=run_directory,
            stdout_path=stdout, stderr_path=stderr, usage_path=usage, role="SIMION",
            stage=operation["stage"], run_id=run_directory.name, limits=limits, operation_id=name,
            immutable_input_records=immutable_input_records,
            **({"environment": environment} if environment is not None else {}))
        release = receipt["host_release"]
        if release["inherited"] is not True or release["token"] != inherited_host_token(context, required=True):
            raise ValueError("Member child did not use its actual inherited host lease")
        if operation["success_marker"] not in stdout.read_text(encoding="utf-8-sig"):
            raise ValueError("Native member success marker is absent: " + name)
        if any(not Path(path).is_file() for path in operation["outputs"]):
            raise ValueError("Native member required output is absent: " + name)
    except BaseException as failure:
        primary = failure
        if isinstance(failure, ProcessExecutionError):
            receipt = failure.receipt
        raise
    finally:
        if receipt is not None:
            row = dict(operation_id=name, role="SIMION", stage=operation["stage"], receipt=receipt)
            observations.append(row)
            try:
                write_json_atomic(logs / (name + ".process.json"), row)
            except BaseException as secondary:
                if primary is None:
                    raise
                primary.add_note(f"Member child evidence preservation failed: {secondary!r}")


def _store_member_worker(context, request):
    """Run one already-admitted Store cache member under its inherited host lease."""
    parameters = request['parameters']
    logs = Path(parameters['log_directory'])
    logs.mkdir(parents=True, exist_ok=True)
    receipt_path = Path(parameters['receipt_path'])
    observations = []
    report = dict(schema_version=1, role='simion_field_member_worker', status='failed',
                  domain_id=parameters['domain_id'], member_id=parameters['member_id'],
                  native_operations=observations, native_count=0, accounting_deferred=False)
    primary = None
    try:
        inherited_host_token(context, required=True)
        for record in request['immutable_records']:
            verify_record('Store member input', record)
        tool = parameters['tool_identity']
        verify_record('member executable', dict(path=str(context.tools['simion']), exists=True,
            bytes=tool['simion_identity']['executable_bytes'],
            sha256=tool['simion_identity']['executable_sha256'], retention_role='required_evidence'))
        resources = {name: Path(path) for name, path in parameters['resources'].items()}
        for name in ('operating_builder', 'exporter'):
            if file_sha256(resources[name]) != tool['builder_identity'][name]:
                raise ValueError('Member builder source identity differs: ' + name)
        if parameters['disposition'] == 'miss':
            run_root = Path(parameters['run_directory'])
            scratch = Path(parameters['scratch_directory'])
            scratch.mkdir(parents=True, exist_ok=True)
            native_plan, identity = plan_operating_member(parameters['field_plan'],
                domain_id=parameters['domain_id'], member_id=parameters['member_id'],
                tool_identity=tool, raw_geometry_record=parameters['raw_geometry_record'],
                working_directory=scratch, payload_directory=scratch, resource_paths=resources,
                published_parent=parameters.get('published_parent'))
            if identity != parameters['identity']:
                raise ValueError('Store member physical identity differs')
            audit_plan = _audit_plan(parameters['field_plan'], parameters['domain_id'],
                                     parameters['member_id'], identity, native_plan)
            for path, text in native_plan.materializations.items():
                Path(path).write_text(text, encoding='utf8', newline='\n')
            raw = parameters['raw_geometry_record']
            parent = parameters.get('published_parent')
            source_records = [raw, *([parent['record']] if parent else [])]
            for index, operation in enumerate(native_plan.operations):
                operation_inputs = source_records if index == 0 else [
                    *source_records, file_record(Path(native_plan.operations[index-1]['outputs'][0]),
                                                  'solver_native_binary')]
                _native_operation(context, operation, executable=context.tools['simion'],
                    run_directory=run_root, directory=scratch, logs=logs, limits=parameters['limits'],
                    observations=observations, allow_asynchronous_io=parameters.get('allow_asynchronous_io'),
                    immutable_input_records=operation_inputs)
            audit_path = Path(native_plan.operations[2]['outputs'][0])
            audit = json.loads(audit_path.read_text(encoding='utf-8-sig'))
            if audit.get('status') != 'pass':
                raise ValueError('Native member audit did not pass')
            audit.update(audit_input_sha256=audit_input_identity(audit_plan),
                         audit_verifier_sha256=file_sha256(resources['verifier']))
            write_json_atomic(audit_path, audit)
            report.update(output_path=native_plan.operations[1]['outputs'][0], audit_path=str(audit_path))
        elif parameters['disposition'] != 'hit':
            raise ValueError('Store member disposition differs')
        report['status'] = 'success'
        return report
    except BaseException as failure:
        primary = failure
        report['exception'] = dict(type=type(failure).__name__, message=str(failure))
        raise
    finally:
        report['native_count'] = len(observations)
        try:
            write_json_atomic(receipt_path, report)
        except BaseException as secondary:
            if primary is None:
                raise
            primary.add_note(f'Store member receipt preservation failed: {secondary!r}')


def _store_member_key(identity, raw_identity):
    """Bind the actual raw PA bytes, not its temporary path, to the field solve."""
    from msplatform.io.file_identity import canonical_json_sha256
    return canonical_json_sha256(dict(schema_version=2, role='simion_pa_member_identity',
                                      identity=identity, raw_geometry=raw_identity))


def _store_cache_result(path, *, identity, key, filename, verifier, audit_identity, raw_identity):
    """Validate immutable Store payload, identity and current physical audit."""
    try:
        payload = json.loads((path/'member.json').read_text(encoding='utf8'))
        audit = json.loads((path/'audit.json').read_text(encoding='utf8'))
        if (payload.get('schema_version') != 1 or payload.get('cache_key') != key
                or payload.get('identity') != identity or payload.get('filename') != filename
                or payload.get('raw_geometry') != raw_identity
                or audit.get('status') != 'pass' or audit.get('audit_input_sha256') != audit_identity
                or audit.get('audit_verifier_sha256') != file_sha256(verifier)):
            return None
        return dict(record=file_record(path/filename, 'solver_native_binary'),
                    audit_record=file_record(path/'audit.json', 'required_evidence'))
    except (ValueError, OSError, KeyError):
        return None


def _run_store_member(session, *, operation_id, parameters, limits):
    """Use the existing parent Store, native controls and RunSession for a member."""
    import shutil
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope, protect_native_controls
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.execution.run_paths import project_run_path

    scope, controls = current_managed_native_store(), current_native_artifact_scope()
    if scope is None or controls is None or controls['store'] is not scope['store']:
        raise ValueError('Store field member requires its protected parent scope')
    store, lifetime = scope['store'], scope['lifetime']
    parameters = copy.deepcopy(dict(parameters))
    if parameters.get('raw_geometry_record') is None:
        raise ValueError('Store field member requires authenticated raw geometry')
    resources = {name: Path(path) for name, path in parameters['resources'].items()}
    identity = operating_member_identity(parameters['field_plan'], domain_id=parameters['domain_id'],
        member_id=parameters['member_id'], tool_identity=parameters['tool_identity'],
        published_parent=parameters.get('published_parent'))
    raw_identity = {name: parameters['raw_geometry_record'][name] for name in ('bytes', 'sha256')}
    key = _store_member_key(identity, raw_identity)
    store_key = 'simion-pa-member-v2:' + key
    filename = ('frontend' if parameters['domain_id'] == 'parent' else 'frontend_entrance_refinement') + '.' + parameters['member_id'] + '.pa'
    logs = session.log_dir/operation_id
    scratch = logs/'scratch'
    scratch.mkdir(parents=True, exist_ok=True)
    def project(record):
        return dict(record, path=project_run_path(record['path'], str(session.artifact_run_dir), str(session.run_dir)))
    raw = project(parameters['raw_geometry_record'])
    parent = parameters.get('published_parent')
    parent_claim_id = None
    if parent is not None:
        verify_record('Store parent member', parent['record'])
        selected_parent = lifetime.enter_context(store.claim_key('simion-pa-member-v2:' + parent['cache_key'], strict=True))
        if selected_parent is None or Path(parent['record']['path']).resolve().parent != selected_parent[1].resolve():
            raise ValueError('Store parent member is not the protected published asset')
        parent_claim_id, parent_path = lifetime.enter_context(store.claim_token(selected_parent[0]))
        if parent_path != selected_parent[1]:
            raise ValueError('Store parent member claim differs')
        parent_metadata = json.loads((parent_path/'member.json').read_text(encoding='utf8'))
        parent_audit = json.loads((parent_path/'audit.json').read_text(encoding='utf8'))
        if (parent_metadata.get('schema_version') != 1
                or parent_metadata.get('cache_key') != parent['cache_key']
                or _store_member_key(parent_metadata.get('identity'), parent_metadata.get('raw_geometry')) != parent['cache_key']
                or parent_metadata.get('filename') != Path(parent['record']['path']).name
                or parent_audit.get('status') != 'pass'
                or parent_audit.get('audit_verifier_sha256') != file_sha256(resources['verifier'])):
            raise ValueError('Store parent member identity or audit differs')
        local_parent = scratch/Path(parent['record']['path']).name
        shutil.copyfile(parent['record']['path'], local_parent)
        parent = dict(parent, record=dict(parent['record'], path=str(local_parent)))
        verify_record('private parent member', parent['record'])
    projected_resources = {name: Path(project_run_path(str(path), str(session.artifact_run_dir), str(session.run_dir)))
                           for name, path in resources.items()}
    native_plan, actual_identity = plan_operating_member(parameters['field_plan'], domain_id=parameters['domain_id'],
        member_id=parameters['member_id'], tool_identity=parameters['tool_identity'], raw_geometry_record=raw,
        working_directory=scratch, payload_directory=scratch, resource_paths=projected_resources,
        published_parent=parent)
    if actual_identity != identity:
        raise ValueError('Store member native identity differs')
    audit_id = audit_input_identity(_audit_plan(parameters['field_plan'], parameters['domain_id'],
                                                  parameters['member_id'], identity, native_plan))
    hit = lifetime.enter_context(store.claim_or_produce(store_key))
    claim_id = None
    if hit is not None:
        asset_id, asset_path = hit
        claim_id, protected_path = lifetime.enter_context(store.claim_token(asset_id))
        if protected_path != asset_path:
            raise ValueError('Store member claim path differs')
        payload = _store_cache_result(asset_path, identity=identity, key=key, filename=filename,
                                      verifier=resources['verifier'], audit_identity=audit_id, raw_identity=raw_identity)
    else:
        payload = None
    if hit is not None and payload is None:
        raise ValueError('Sealed field member lacks matching native verification')
    disposition = 'hit' if payload is not None else 'miss'
    receipt = session.declare_file(session.result_dir/(operation_id+'.json'), 'required_evidence')
    request_path = session.declare_file(session.input_dir/(operation_id+'.json'), 'required_evidence')
    context = {name: str(getattr(session.context, name)) for name in
        ('workspace','python_executable','powershell_executable','host_state_path','policy_path','execution_root')}
    context['tools'] = {name: str(path) for name,path in session.context.tools.items()}
    worker_parameters = dict(parameters, identity=identity, disposition=disposition,
        raw_geometry_record=raw, published_parent=parent, resources={k:str(v) for k,v in projected_resources.items()},
        log_directory=str(logs), scratch_directory=str(scratch), run_directory=str(session.artifact_run_dir),
        receipt_path=str(receipt), limits=dict(limits))
    source_records = [parameters['raw_geometry_record'], *[file_record(path, 'required_evidence') for path in resources.values()]]
    if parent is not None:
        source_records.append(file_record(session.canonical_path(parent['record']['path']), 'solver_native_binary'))
        session.declare_file(parent['record']['path'], 'solver_native_binary')
    if payload is not None:
        source_records.extend([payload['record'], payload['audit_record']])
    write_json_atomic(request_path, dict(schema_version=1, transport='store_member_v1', context=context,
        parameters=worker_parameters, immutable_records=source_records))
    request_record = file_record(session.canonical_path(request_path), 'required_evidence')
    session.add_input(operation_id+'_request', request_record)
    try:
        with protect_native_controls(store, run_id=controls['run_id'],
                claim_ids=(*controls['claim_ids'], *([parent_claim_id] if parent_claim_id is not None else []),
                           *([claim_id] if claim_id is not None else [])),
                reservation_ids=controls['reservation_ids'], work_directory=controls['work_directory']):
            session.run_process(operation_id, executable=session.context.python_executable,
                arguments=['-I','-B','-X','utf8','-m',__name__,str(request_path)],
                role='SIMION', stage='pa_refine', limits=limits,
                immutable_input_records=[request_record, *source_records])
        report = json.loads(Path(receipt).read_text(encoding='utf-8-sig'))
        if report.get('request') != request_record:
            raise ValueError('Store member receipt is not bound to the frozen request')
        if report.get('status') != 'success':
            raise ValueError('Store field member did not complete')
        scope['account'](session._store_stage_directory)
        if disposition == 'miss':
            temporary = store.new_work()
            try:
                output = Path(report['output_path'])
                shutil.copyfile(output, temporary/filename)
                shutil.copyfile(report['audit_path'], temporary/'audit.json')
                (temporary/'member.json').write_text(json.dumps(dict(schema_version=1, cache_key=key,
                    identity=identity, filename=filename, raw_geometry=raw_identity), sort_keys=True)+'\n', encoding='utf8')
                scope['account'](temporary)
                asset_id, asset_path = lifetime.enter_context(store.put_asset_claimed('simion_pa_member',
                    store_key, temporary))
                payload = _store_cache_result(asset_path, identity=identity, key=key, filename=filename,
                                              verifier=resources['verifier'], audit_identity=audit_id, raw_identity=raw_identity)
                if payload is None:
                    raise ValueError('New Store member audit or payload differs')
                output.unlink()
                working = scratch/'working.pa0'
                if working.is_file():
                    working.unlink()
            except BaseException:
                if temporary.exists():
                    store.discard_work(temporary)
                raise
        report.update(cache_key=key, cache_disposition=disposition, generation_directory=str(asset_path),
                      record=payload['record'], audit_record=payload['audit_record'],
                      newly_accounted_cache_bytes=(sum(path.stat().st_size for path in asset_path.rglob('*')
                                                       if path.is_file()) if disposition == 'miss' else 0))
        write_json_atomic(receipt, report)
        return report
    finally:
        for path in session.canonical_path(logs).rglob('*'):
            if path.is_file():
                session.declare_file(path, 'solver_native_binary' if path.suffix.lower() in {'.pa','.pa0'}
                                     else 'required_evidence')


def run_member(session, *, operation_id: str, parameters: Mapping[str, Any],
               limits: Mapping[str, Any]) -> dict:
    """Launch one member only inside its declared parent Store operation."""
    if operation_id not in session.expected_operation_ids or not operation_id.replace("_", "").isalnum():
        raise ValueError("Field worker requires its declared simple operation identity")
    from msplatform.execution.owner import current_managed_native_store
    if current_managed_native_store() is None:
        raise ValueError("Field worker requires the managed native Store scope")
    legacy = {"cache_root", "producer_run_config", "capacity_lease_id", "capacity_lease_owner",
              "capacity_session", "reserved_run_payload_bytes", "producer_handoff", "cache_selection",
              "frozen_field_source", "source_audit_record", "published_pin_reason", "gem_geometry_record",
              "raw_geometry_path", "run_directory", "log_directory", "receipt_path", "limits"}
    overlap = sorted(legacy & set(parameters))
    if overlap:
        raise ValueError("Store field member rejects legacy producer parameters: " + ", ".join(overlap))
    return _run_store_member(session, operation_id=operation_id, parameters=parameters, limits=limits)


def main() -> None:
    """Private installed transport for exactly one frozen Store member request."""
    if len(sys.argv) != 2:
        raise ValueError("Field member requires exactly one frozen request path")
    request_path = Path(sys.argv[1]).resolve(strict=True)
    with guarded_file_identity(request_path) as identity:
        request = json.loads(request_path.read_text(encoding="utf-8-sig"))
        fields = {"schema_version", "transport", "context", "parameters", "immutable_records"}
        if (set(request) != fields or request.get("schema_version") != 1
                or request.get("transport") != "store_member_v1"):
            raise ValueError("Field member requires a store_member_v1 request")
        parameters = request["parameters"]
        run = Path(parameters["run_directory"]).resolve(strict=True)
        logs = Path(parameters["log_directory"]).resolve()
        scratch = Path(parameters["scratch_directory"]).resolve()
        receipt = Path(parameters["receipt_path"]).resolve()
        if (not request_path.is_relative_to(run/"inputs") or not logs.is_relative_to(run/"logs")
                or not scratch.is_relative_to(logs) or not receipt.is_relative_to(run/"results")):
            raise ValueError("Store member paths escape the owning run")
        primary = None
        try:
            _store_member_worker(ExecutionContext(**request["context"]), request)
        except BaseException as failure:
            primary = failure
            raise
        finally:
            try:
                report = json.loads(receipt.read_text(encoding="utf8"))
                report["request"] = dict(path=str(request_path), exists=True, bytes=identity.bytes_count,
                    sha256=identity.sha256, retention_role="required_evidence")
                write_json_atomic(receipt, report)
            except BaseException as secondary:
                if primary is None:
                    raise
                primary.add_note(f"Store worker request binding failed: {secondary!r}")


def _run_rebias_operations(session, *, reflectron_plan, rebias_plan, rebias_base, by_path, copied,
                           resources, records, downstream_plan, limits, allow_asynchronous_io):
    """Compose the owned operating PA and separately reopen the downstream inputs."""
    target = session.declare_file(reflectron_plan['carrier_path'], 'solver_native_binary')
    base = by_path[str(session.canonical_path(rebias_base))]
    response_records = [by_path[str(session.canonical_path(path))] for path in reflectron_plan['response_paths']]
    args = [str(session.context.tools['simion']), '--nogui', '--noprompt', 'lua',
            str(resources['compose_standalone_pa.lua']), str(rebias_base), str(reflectron_plan['carrier_path'])]
    for response, response_path in zip(rebias_plan['responses'], reflectron_plan['response_paths'], strict=True):
        args.append(str(response_path)+','+format(response['coefficient'], '.17g'))
    args = apply_native_io_mode(args, allow_asynchronous_io=allow_asynchronous_io)
    session.run_process('compose_reflectron', executable=session.context.tools['simion'], arguments=args[1:],
        role='SIMION', stage='prepare', limits=limits,
        immutable_input_records=[records['resource_compose_standalone_pa.lua'], base, *response_records])
    ordinal = session.expected_operation_ids.index('compose_reflectron') + 1
    if b'STANDALONE_PA_COMPOSITION=PASS' not in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes():
        raise ValueError('reflectron composition completion marker is absent')
    composed = file_record(session.canonical_path(target), 'solver_native_binary')
    by_path[str(session.canonical_path(target))] = composed
    copied.append(composed)
    audit_operation = downstream_plan.operations[-1]
    planned_audit_spec = Path(audit_operation['arguments'][-1])
    audit_spec = session.declare_file(planned_audit_spec, 'required_evidence')
    audit_spec.parent.mkdir(parents=True, exist_ok=True)
    audit_spec.write_text(downstream_plan.materializations[str(planned_audit_spec)], encoding='utf-8', newline='\n')
    audit_output = session.declare_file(audit_operation['outputs'][0], 'required_evidence')
    spec_record = file_record(session.canonical_path(audit_spec), 'required_evidence')
    session.add_input('rebias_audit_spec', spec_record)
    audit_args = apply_native_io_mode([str(session.context.tools['simion']), *audit_operation['arguments']],
                                      allow_asynchronous_io=allow_asynchronous_io)
    session.run_process('audit_rebiased_downstream', executable=session.context.tools['simion'],
        arguments=audit_args[1:], role='SIMION', stage='prepare', limits=limits,
        immutable_input_records=[records['resource_audit_downstream_fields.lua'], spec_record, *copied])
    ordinal = session.expected_operation_ids.index('audit_rebiased_downstream') + 1
    if b'DOWNSTREAM_NATIVE_AUDIT=PASS' not in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes():
        raise ValueError('rebiased downstream audit completion marker is absent')
    return file_record(session.canonical_path(audit_output), 'required_evidence')



def run_field_workbench_operations(session, *, plan, executable, frozen, resource_names,
                                   immutable_input_records, limits, allow_asynchronous_io):
    """Run the declared native field IOB build/reopen graph under its existing owner."""
    for operation in plan.operations:
        arguments = [str(frozen/Path(value).name) if Path(value).name in resource_names else value for value in operation['arguments']]
        argv = apply_native_io_mode([str(executable),*arguments], allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation['operation_id'], executable=executable, arguments=argv[1:],
            role=operation['role'], stage=operation['stage'], limits=limits,
            immutable_input_records=immutable_input_records)
        ordinal = session.expected_operation_ids.index(operation['operation_id'])+1
        if operation['success_marker'].encode() not in (session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes():
            raise ValueError('field workbench actual completion marker is absent')


def run_rf_field_lua(session, *, operation_id, script, arguments, stage, limits,
                     allow_asynchronous_io, immutable_input_records=None):
    """Invoke a declared RF/static field Lua operator under the existing session."""
    executable = session.context.tools['simion']
    argv = apply_native_io_mode([str(executable), '--nogui', '--noprompt', 'lua', str(script),
                                *map(str, arguments)], allow_asynchronous_io=allow_asynchronous_io)
    options = dict(role='SIMION', stage=stage, limits=limits)
    if immutable_input_records is not None:
        options['immutable_input_records'] = immutable_input_records
    session.run_process(operation_id, executable=executable, arguments=argv[1:], **options)


def plan_assembly_background_workpoints(*, raw_geometry_record: Mapping[str, Any],
        projection_mask_record: Mapping[str, Any], source_identity: Mapping[str, Any],
        origin_mm: list[float] | tuple[float, ...],
        workpoint_voltages_v: Mapping[str, Mapping[int, float]], output_directory: Path,
        operating_builder: Path, convergence_v: float | None = None,
        native_surface_record: Mapping[str, Any] | None = None,
        parent_workpoints: Mapping[str, Mapping[str, Any]] | None = None,
        parent_origin_mm: list[float] | tuple[float, ...] | None = None,
        parent_source_identity: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Plan named operating solves from one frozen raw geometry.

    Without parents these are field-only full-domain Neumann solves. Explicit
    same-condition parents instead supply artificial Dirichlet boundaries for
    a local PA; its original physical surfaces remain intact. Neither mode
    installs a workbench or qualifies collision behavior/cold solved fields.
    """
    import math
    from msplatform.io.file_identity import canonical_json_sha256

    names = set(workpoint_voltages_v)
    if names == {'off', 'on'}:
        ordered = ('off', 'on')
    elif ('bias' in names and len(names) > 1
          and names == {'bias', *(f'response-{index:03d}' for index in range(1, len(names)))}):
        ordered = ('bias', *(f'response-{index:03d}' for index in range(1, len(names))))
    else:
        raise ValueError('Assembly requires off/on or bias with contiguous response workpoints')
    vectors = {}
    for name in ordered:
        values = workpoint_voltages_v[name]
        if (not values or any(type(key) is not int for key in values)
                or set(values) != set(range(1, len(values) + 1))):
            raise ValueError('Background native IDs must be contiguous positive integers')
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values.values()):
            raise ValueError('Background workpoint voltages must be finite')
        vectors[name] = [values[key] for key in range(1, len(values) + 1)]
    if len({len(vector) for vector in vectors.values()}) != 1:
        raise ValueError('Assembly workpoint native ID coverage differs')
    if (len(origin_mm) != 3 or any(type(value) not in (int, float) or not math.isfinite(value)
                                 for value in origin_mm)):
        raise ValueError('Background origin must contain three finite mm values')
    if convergence_v is not None and (type(convergence_v) not in (int, float)
            or not math.isfinite(convergence_v) or convergence_v <= 0):
        raise ValueError('Background convergence must be finite and positive')
    sources = dict(raw_geometry=dict(raw_geometry_record), projection_mask=dict(projection_mask_record),
                   operating_builder=file_record(operating_builder, 'required_evidence'))
    raw = Path(raw_geometry_record['path'])
    if not raw.is_absolute() or not str(raw).endswith('.pa#'):
        raise ValueError('Background raw geometry requires an absolute .pa# path')
    if native_surface_record is not None:
        if Path(native_surface_record['path']) != raw.with_suffix('.pa-surf'):
            raise ValueError('Background fractional surface must accompany the same raw PA')
        sources['native_surface'] = dict(native_surface_record)
    if not source_identity:
        raise ValueError('Background requires its frozen source cohort identity')
    parents = None
    if any(value is not None for value in (parent_workpoints, parent_origin_mm, parent_source_identity)):
        if (parent_workpoints is None or parent_origin_mm is None
                or parent_source_identity != source_identity):
            raise ValueError('Local operating PA requires the same frozen parent source identity')
        if set(parent_workpoints) != names:
            raise ValueError('Local operating PA requires the same named parent workpoints')
        if (len(parent_origin_mm) != 3 or any(type(value) not in (int, float)
                or not math.isfinite(value) for value in parent_origin_mm)):
            raise ValueError('Parent origin must contain three finite mm values')
        parents = copy.deepcopy(dict(parent_workpoints))
        parent_paths = set()
        for name, row in parents.items():
            if set(row) not in ({'record'}, {'record', 'native_surface_record'}):
                raise ValueError('Parent requires its exact solved PA and optional surface record')
            parent = Path(row['record']['path'])
            if not parent.is_absolute() or parent.suffix != '.pa0':
                raise ValueError('Parent operating PA requires an absolute .pa0 path')
            key = str(parent.resolve()).casefold()
            if key in parent_paths or key == str(raw.resolve()).casefold():
                raise ValueError('Local operating PA requires distinct directed parent workpoints')
            parent_paths.add(key)
            if ('native_surface_record' in row and
                    Path(row['native_surface_record']['path']) != parent.with_suffix('.pa-surf')):
                raise ValueError('Parent fractional surface must accompany its solved PA')
    root = Path(output_directory)
    if not root.is_absolute():
        raise ValueError('Background output directory must be absolute')
    origin = ','.join(format(value, '.17g') for value in origin_mm)
    parent_origin = ','.join(format(value, '.17g') for value in parent_origin_mm) if parents else origin
    prefix = 'local_operating' if parents else 'background_field_only'
    operation_prefix = 'solve_local_' if parents else 'solve_background_'
    operations = []
    for name in ordered:
        output = root / (prefix + '_' + name + '.pa0')
        parent_path = str(parents[name]['record']['path']) if parents else 'zero_neumann'
        arguments = [str(raw), str(output), parent_path, parent_origin, origin,
                     ','.join(format(value, '.17g') for value in vectors[name])]
        if convergence_v is not None:
            arguments.append(format(convergence_v, '.17g'))
        operations.append(dict(operation_id=operation_prefix + name, arguments=arguments,
            output=str(output), optional_surface=str(output.with_suffix('.pa-surf'))))
    identity = dict(schema_version=1, role='simion_assembly_background_field_only',
        boundary_policy='native_zero_neumann', source_identity=copy.deepcopy(dict(source_identity)),
        sources=sources, origin_mm=list(origin_mm), native_voltages_v=vectors,
        refine_convergence_v=convergence_v, collision_installation='forbidden',
        cold_solved_pa_verification='not_performed')
    if parents:
        identity.update(role='simion_assembly_local_operating',
            boundary_policy='same_condition_parent_dirichlet', parent_workpoints=parents,
            parent_origin_mm=list(parent_origin_mm),
            parent_source_identity=copy.deepcopy(dict(parent_source_identity)),
            collision_installation='original_local_surfaces_not_yet_qualified')
    return dict(identity=identity, identity_sha256=canonical_json_sha256(identity),
                operations=operations, report_path=str(root/(prefix + '.json')))


def run_assembly_background_workpoints(session: Any, *, plan: Mapping[str, Any],
        limits: Mapping[str, Any], allow_asynchronous_io: bool | None) -> dict[str, Any]:
    """Run the admitted background or parent-bound local Refines.

    Parent PAs and fractional surfaces are guarded read-only child inputs;
    the Lua builder only samples parents and never saves them. A successful
    Refine is not a cold solved-field audit or permission to Fly.
    """
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.io.file_identity import canonical_json_sha256

    if current_managed_native_store() is None:
        raise ValueError('Background solves require the managed native Store scope')
    identity = plan['identity']
    if canonical_json_sha256(identity) != plan['identity_sha256']:
        raise ValueError('Background plan identity changed')
    expected = plan_assembly_background_workpoints(
        raw_geometry_record=identity['sources']['raw_geometry'],
        projection_mask_record=identity['sources']['projection_mask'],
        source_identity=identity['source_identity'], origin_mm=identity['origin_mm'],
        workpoint_voltages_v={name: dict(enumerate(values, 1))
                              for name, values in identity['native_voltages_v'].items()},
        output_directory=Path(plan['report_path']).parent,
        operating_builder=Path(identity['sources']['operating_builder']['path']),
        convergence_v=identity['refine_convergence_v'],
        native_surface_record=identity['sources'].get('native_surface'),
        parent_workpoints=identity.get('parent_workpoints'),
        parent_origin_mm=identity.get('parent_origin_mm'),
        parent_source_identity=identity.get('parent_source_identity'))
    if expected != plan:
        raise ValueError('Background native plan differs from frozen identity')
    operations = plan['operations']
    if tuple(row['operation_id'] for row in operations) != tuple(session.expected_operation_ids):
        raise ValueError('Background solves differ from admitted operations')
    sources = identity['sources']
    for name, record in sources.items():
        verify_record('background ' + name, record)
    raw = Path(sources['raw_geometry']['path'])
    if raw.with_suffix('.pa-surf').exists() != ('native_surface' in sources):
        raise ValueError('Background fractional surface closure differs')
    parent_records = []
    for name, row in identity.get('parent_workpoints', {}).items():
        for label, record in row.items():
            verify_record('local parent ' + name + ' ' + label, record)
            parent_records.append(record)
        parent = Path(row['record']['path'])
        if parent.with_suffix('.pa-surf').exists() != ('native_surface_record' in row):
            raise ValueError('Parent fractional surface closure differs')
    destinations = [Path(row[key]) for row in operations for key in ('output', 'optional_surface')]
    report_path = Path(plan['report_path'])
    builder = session.input_dir/'native_sources'/'build_dirichlet_patch_operating_pa.lua'
    frozen_plan = session.input_dir/('local_workpoints.json' if parent_records else 'background_workpoints.json')
    destinations.extend((report_path, builder, frozen_plan))
    if len(set(destinations)) != len(destinations):
        raise ValueError('Background destinations overlap')
    for path in destinations:
        if not session.canonical_path(path).is_relative_to(session.artifact_run_dir):
            raise ValueError('Background output escapes its owning run')
        if path.exists():
            raise FileExistsError('Background refuses existing destination: ' + str(path))
    builder.parent.mkdir(parents=True, exist_ok=True)
    builder_record = freeze_file(Path(sources['operating_builder']['path']), builder,
                                 retention_role='required_evidence')
    session.declare_file(builder, 'required_evidence')
    session.add_input('background_operating_builder', builder_record)
    session.declare_file(frozen_plan, 'required_evidence')
    write_json_atomic(frozen_plan, dict(plan), allow_nan=False)
    plan_record = file_record(session.canonical_path(frozen_plan), 'required_evidence')
    session.add_input('background_workpoints', plan_record)
    records = []
    for ordinal, operation in enumerate(operations, 1):
        output = session.declare_file(operation['output'], 'solver_native_binary')
        surface = session.declare_file(operation['optional_surface'], 'solver_native_binary')
        output.parent.mkdir(parents=True, exist_ok=True)
        run_rf_field_lua(session, operation_id=operation['operation_id'], script=builder,
            arguments=operation['arguments'], stage='pa_refine', limits=limits,
            allow_asynchronous_io=allow_asynchronous_io,
            immutable_input_records=[*sources.values(), *parent_records, builder_record, plan_record])
        stdout = session.log_dir/f'operation_{ordinal:04d}.stdout.log'
        if b'DIRICHLET_PATCH_OPERATING_PA=PASS' not in stdout.read_bytes():
            raise ValueError('Background Refine completion marker missing')
        record = file_record(session.canonical_path(output), 'solver_native_binary')
        if not record.get('exists') or record.get('bytes', 0) <= 0:
            raise ValueError('Background solved field-only PA missing or empty')
        if surface.exists() != ('native_surface' in sources):
            raise ValueError('Background solved fractional surface closure differs')
        row = dict(workpoint=operation['operation_id'].rsplit('_', 1)[1], record=record)
        if surface.exists():
            row['native_surface_record'] = file_record(session.canonical_path(surface), 'solver_native_binary')
        records.append(row)
    result = dict(status='success', identity=copy.deepcopy(identity),
                  identity_sha256=plan['identity_sha256'])
    result['local_operating_workpoints' if parent_records else 'field_only_workpoints'] = records
    session.declare_file(report_path, 'required_evidence')
    write_json_atomic(report_path, result, allow_nan=False)
    return result


if __name__ == "__main__":
    main()
