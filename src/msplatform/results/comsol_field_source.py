"""Read and authenticate sealed COMSOL field and recovery evidence."""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import ContractError
from msplatform.contracts.stage_wire import request_stage_action
from msplatform.io.manifest_records import require_completed_terminal_publication, validate_file_record, verify_record
from msplatform.io.strict_json import load_json_object

from msplatform.contracts.field_solution import validate_field_solution_metadata


def resolve_model_source_manifests(source: Any, *, writer_validator=None) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Authenticate owned/borrowed model provenance without opening the model.

    Captured stopped-writer sources require the consuming owner to supply its
    existing completion validator; this reader never starts or owns execution.
    """
    current = dict(source.reference['manifest'], path=str(source.manifest_location))
    verify_record('field solution manifest', current)
    require_completed_terminal_publication(Path(current['path']))
    published = load_json_object(Path(current['path']))
    model = source.data_records['model']
    outputs = published.get('outputs')
    inputs = published.get('inputs')
    if not isinstance(outputs, list) or not isinstance(inputs, dict):
        raise ValueError('field solution manifest inputs or outputs differ')
    count = sum(record == model for record in outputs)
    if count == 1:
        if 'captured_model' in inputs or 'borrowed_solution' in inputs:
            raise ValueError('field solution model ownership is ambiguous')
        return current, None
    if count == 0 and 'captured_model' in inputs:
        return current, _co_resident_recovery_origin(source, published, model, writer_validator=writer_validator)
    if count != 0 or inputs.get('borrowed_solution') != model:
        raise ValueError('field solution borrowed model binding differs')
    origin = validate_file_record(inputs.get('failed_manifest'), 'borrowed model producer manifest')
    path = Path(origin['path'])
    if not path.is_absolute():
        raise ValueError('borrowed model producer manifest must be absolute')
    verify_record('borrowed model producer manifest', origin)
    require_completed_terminal_publication(path)
    producer = load_json_object(path)
    if (producer.get('role') != 'simulation_run_manifest' or producer.get('status') != 'failed'
            or not isinstance(producer.get('outputs'), list)
            or sum(record == model for record in producer['outputs']) != 1):
        raise ValueError('borrowed model is not an exact failed producer output')
    return current, origin

def _co_resident_recovery_origin(source: Any, published: Mapping[str, Any], model: Mapping[str, Any], *, writer_validator) -> dict[str, Any]:
    """Bind a stopped-writer capture to its failed producer and successful cold reopen.

    The original failed manifest does not claim an output hash for the MPH;
    the captured record belongs to the later guarded recovery boundary.
    """
    if writer_validator is None:
        raise ValueError("co-resident recovery requires the writer completion validator")

    inputs = published['inputs']
    if ('borrowed_solution' in inputs or inputs.get('captured_model') != model
            or model.get('retention_role') != 'solver_native_binary'
            or published.get('role') != 'simulation_run_manifest' or published.get('status') != 'success'
            or published.get('mode') != 'pulse_basis_recovery'):
        raise ValueError('co-resident captured model binding differs')
    products = published.get('products')
    if not isinstance(products, Mapping) or set(products) != {'background', 'on'}:
        raise ValueError('co-resident recovered products are ambiguous')
    product_id = source.reference.get('product_id')
    if product_id not in products:
        raise ValueError('co-resident selected product differs')
    for name in ('background', 'on'):
        product = products[name]
        metadata = product.get('metadata', {})
        if (product.get('kind') != 'field_solution' or product.get('status') != 'complete'
                or metadata.get('scope') != 'co_resident_stationary_workpoint'
                or metadata.get('co_resident_workpoint') != name
                or validate_field_solution_metadata(product.get('schema_version'), metadata) != 'comsol' or metadata.get('field_status') != 'solved'
                or metadata.get('native_reopen_verified') is not True
                or metadata.get('identity_basis') != 'identity_captured_after_failed_python_validation'
                or product.get('data', {}).get('model') != model
                or product.get('data', {}).get('solve_pulse_basis') != inputs.get('captured_compute_report')):
            raise ValueError('co-resident recovered product binding differs')
    if products[product_id]['metadata'] != source.metadata or products[product_id]['data']['model'] != source.data_records['model']:
        raise ValueError('selected recovered product identity differs')
    request = validate_file_record(inputs.get('execution_request'), 'basis recovery request')
    verify_record('basis recovery request', request)
    request_doc = load_json_object(Path(request['path']))
    stage, _ = request_stage_action(request_doc)
    if (Path(request['path']).parent.parent != Path(source.manifest_location).parent
            or stage.get('run_id') != published.get('run_id')):
        raise ValueError('co-resident recovery request owner differs')
    cold = products['background']['data'].get('reopen_pulse_basis')
    if (cold != products['on']['data'].get('reopen_pulse_basis')
            or sum(record == cold for record in published['outputs']) != 1):
        raise ValueError('co-resident cold reopen output binding differs')
    cold = validate_file_record(cold, 'co-resident cold reopen')
    verify_record('co-resident cold reopen', cold)
    payload = request_doc.get('payload', {})
    origin = validate_file_record(inputs.get('failed_manifest'), 'borrowed model producer manifest')
    path = Path(origin['path'])
    if not path.is_absolute():
        raise ValueError('borrowed model producer manifest must be absolute')
    verify_record('borrowed model producer manifest', origin)
    require_completed_terminal_publication(path)
    producer = load_json_object(path)
    refs = request_doc.get('capacity', {}).get('source_references', [])
    if (payload.get('action') != 'recover_assembly_pulse_basis'
            or payload.get('identity_basis') != 'identity_captured_after_failed_python_validation'
            or not isinstance(payload.get('identity_captured_at_utc'), str)
            or payload.get('failed_run_id') != producer.get('run_id')
            or not isinstance(refs, list) or sum(ref.get('manifest_record') == origin for ref in refs) != 1
            or producer.get('role') != 'simulation_run_manifest' or producer.get('status') != 'failed'
            or not isinstance(producer.get('outputs'), list)):
        raise ValueError('co-resident failed producer identity differs')
    completion_records = [record for record in producer['outputs']
                          if Path(record.get('path', '')).name == 'execution_completion.json']
    if len(completion_records) != 1:
        raise ValueError('co-resident failed producer completion is ambiguous')
    completion_record = validate_file_record(completion_records[0], 'failed producer completion')
    verify_record('failed producer completion', completion_record)
    completion = load_json_object(Path(completion_record['path']))
    report = validate_file_record(inputs.get('captured_compute_report'), 'captured compute report')
    verify_record('captured compute report', report)
    roles = completion.get('file_roles', {})
    if (completion.get('status') != 'failed' or completion.get('run_id') != producer.get('run_id')
            or roles.get(model['path']) != 'solver_native_binary'
            or roles.get(report['path']) != 'required_evidence'
            or Path(model['path']).parent != path.parent
            or Path(report['path']).parent != path.parent / 'results'):
        raise ValueError('co-resident failed producer file authority differs')
    writer = completion.get('writer_completion', {})
    observed = writer_validator(writers_stopped=True, expected_operation_ids=('solve_pulse_basis',),
        operations=writer.get('operations', []), resource_releases=writer.get('resource_releases', []))
    if len(observed['operations']) != 1 or observed['operations'][0]['observation']['returncode'] != 0:
        raise ValueError('co-resident failed producer native writer did not exit successfully')
    return origin


def validate_field_solution_source(source: Any, *, readback_validator) -> Mapping[str, Any]:
    """Check sealed workpoint/product joins using the vendor readback validator.

    The callback validates only COMSOL stored-solution semantics. Product,
    selected-workpoint and voltage provenance remain authenticated here.
    """
    metadata = source.metadata
    if (validate_field_solution_metadata(source.product_schema_version, metadata) != 'comsol'
            or metadata.get('scope') not in {'single_stationary_workpoint', 'co_resident_stationary_workpoint'}
            or metadata.get('field_status') != 'solved' or metadata.get('native_reopen_verified') is not True):
        raise ContractError('verified COMSOL stationary field_solution required')
    observed = metadata.get('solution')
    if not isinstance(observed, Mapping):
        raise ValueError('saved solution readback required')
    readback_validator(observed, study_tag=observed.get('study_tag'),
                               solution_tag=observed.get('solution_tag'), dataset_tag=observed.get('dataset_tag'))
    if metadata['scope'] == 'co_resident_stationary_workpoint':
        name = metadata.get('co_resident_workpoint')
        if name not in {'background', 'on'}:
            raise ValueError('co-resident workpoint selection must be explicit')
        report = load_json_object(source.data_path('reopen_pulse_basis'))
        off, on = report.get('off_solution'), report.get('on_solution')
        if not isinstance(off, Mapping) or not isinstance(on, Mapping):
            raise ValueError('cold reopen must report both native solutions')
        for item in (off, on):
            readback_validator(item, study_tag=item.get('study_tag'),
                                       solution_tag=item.get('solution_tag'), dataset_tag=item.get('dataset_tag'))
        if (report.get('operation') != 'reopen' or report.get('compute_calls') != 0
                or not report.get('mesh_identity') or not report.get('vacuum_domains') or not report.get('group_keys')
                or off['solution_tag'] == on['solution_tag'] or off['dataset_tag'] == on['dataset_tag']
                or observed != (off if name == 'background' else on)):
            raise ValueError('selected co-resident solution differs from cold reopen')
        request = load_json_object(source.data_path('request'))
        rows = request.get('group_voltages')
        if not isinstance(rows, list):
            raise ValueError('co-resident workpoint group voltages are missing')
        keys = [row['instance_id'] + '/' + row['electrode_group_id'] for row in rows]
        values = [row['voltage_v'] for row in rows]
        native_keys = report['group_keys']
        native_values = report['off_voltages_v' if name == 'background' else 'on_voltages_v']
        if isinstance(native_keys, str):
            native_keys = [native_keys]
        if type(native_values) in (int, float):
            native_values = [native_values]
        if keys != native_keys or values != native_values:
            raise ValueError('selected co-resident voltages differ from cold reopen')
        selected = load_json_object(source.data_path('reopen_solution'))
        if selected.get('co_resident_workpoint') != name or selected.get('solution') != observed:
            raise ValueError('selected workpoint readback differs from the co-resident solution')
    return observed
