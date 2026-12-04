"""Materialize current Store-owned CFD data as the existing SDS runtime wire."""
from contextlib import ExitStack
from pathlib import Path

from msplatform.inputs.sds_collision_source import SDSCollisionSourceRequest
from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record
from msplatform.io.strict_json import parse_json_object
from msplatform.results.gas_field import read_gas_field


def convert_sds_collision_source(request: SDSCollisionSourceRequest, *, artifact_store):
    """Hold the explicit current source through conversion; publish no synthetic run."""
    if not isinstance(request, SDSCollisionSourceRequest):
        raise TypeError('expected SDSCollisionSourceRequest')
    source_path = request.source_reference_path.resolve(strict=True)
    interface_path = request.interface_path.resolve(strict=True)
    source_record = file_record(source_path, 'required_evidence')
    interface_record = file_record(interface_path, 'required_evidence')
    with ExitStack() as stack:
        for path, record in ((source_path, source_record), (interface_path, interface_record)):
            stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
        reference = parse_json_object(source_path.read_bytes(), source=str(source_path))
        if set(reference) != {'manifest', 'product_id'}:
            raise ValueError('SDS source requires one explicit current ArtifactReference')
        manifest = record_path(validate_file_record(reference['manifest'], 'SDS source manifest'))
        if (not manifest.is_absolute() or not manifest.resolve(strict=True).is_relative_to(
                artifact_store.root / 'assets' / 'native_stage')):
            raise ValueError('SDS conversion requires a current gas_field in the selected Store')
        selected = stack.enter_context(guard_native_source(reference, expected_kind='gas_field',
            expected_artifact_root=artifact_store.root, artifact_store=artifact_store))
        if selected.metadata.get('legacy_manifest') or selected.metadata.get('backend') != 'comsol':
            raise ValueError('SDS conversion requires a current COMSOL gas_field product')
        opened = read_gas_field(selected.reference)
        interface = parse_json_object(interface_path.read_bytes(), source=str(interface_path))
        output = request.output_dir.resolve()
        if output.is_relative_to(artifact_store.root):
            raise ValueError('ephemeral SDS outputs must be outside the immutable Store')
        for path in (source_path, interface_path, *(Path(value) for value in selected.data_locations.values()), manifest):
            if path in (output / 'gas_field_runtime.lua', output / 'gas_field_manifest.json'):
                raise ValueError('SDS output would overwrite a selected scientific source')
        runtime, receipt = output / 'gas_field_runtime.lua', output / 'gas_field_manifest.json'
        field, metadata = prepare_cfd_gas_field(opened.data, interface=interface,
            producer_reference=opened.artifact.reference, source_records=opened.artifact.data_records)
        materialize_gas_runtime(field, runtime, receipt, manifest_metadata=metadata)
        return dict(manifest=receipt, runtime=file_record(runtime, 'required_evidence'),
                    manifest_record=file_record(receipt, 'required_evidence'))
