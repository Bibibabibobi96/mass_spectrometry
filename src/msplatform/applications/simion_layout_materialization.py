"""Materialize an explicitly selected current layout into an existing RF run package."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path
from msplatform.results.simion_layout_registration import read_layout_registration
from msplatform.storage import ArtifactStore


def materialize_layout(reference_path: Path, destination: Path, *, artifact_store) -> dict:
    """Hold the selected Store product while freezing its verified native bundle."""
    reference_path = reference_path.resolve(strict=True)
    destination = destination.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError('layout materialization requires an empty caller-owned directory')
    with guarded_file_identity(reference_path):
        reference = json.loads(reference_path.read_text(encoding='utf-8-sig'))
        if not isinstance(reference, dict) or set(reference) != {'manifest', 'product_id'}:
            raise ValueError('layout selection requires an explicit current artifact reference')
        manifest = record_path(reference['manifest']).resolve(strict=True)
        if not manifest.is_relative_to(artifact_store.root/'assets/native_stage'):
            raise ValueError('current RF layout must be an explicitly published Store registration product')
        with guard_native_source(reference, expected_kind='simion_layout_template',
                expected_artifact_root=artifact_store.root, artifact_store=artifact_store) as source:
            source = read_layout_registration(source,expected_layout_kind='rf_multipole_single_pa')
            destination.mkdir(parents=True, exist_ok=True)
            reference_copy = destination/'layout_reference.json'
            freeze_file(reference_path, reference_copy, retention_role='required_evidence')
            manifest_copy = destination/'registration_run_manifest.json'
            freeze_file(source.manifest_location, manifest_copy, retention_role='required_evidence')
            bundle = {}
            for name, suffix in (('iob','.iob'), ('con','.con'), ('placeholder_pa0','.pa0')):
                path = destination/('quad_monolithic'+suffix)
                frozen = freeze_file(source.data_path(name), path, retention_role='required_evidence')
                expected = source.data_records[name]
                if any(frozen[key] != expected[key] for key in ('bytes','sha256')):
                    raise ValueError('registered layout changed while materializing: ' + name)
                bundle[name] = file_record(path, 'required_evidence')
            profile = dict(schema_version=1, role='current_multipole_simion_layout_selection',
                product_id=source.product_id, provider_project_id=source.metadata['provider_project_id'],
                producer_run_id=source.producer['run_id'], reference_sha256=file_record(reference_path)['sha256'],
                run_manifest=source.reference['manifest'], bundle=bundle)
            resolution = destination/'resolution.json'
            write_json_atomic(resolution, profile)
            return dict(resolution=str(resolution), profile=profile, reference=str(reference_copy),
                registration_manifest=str(manifest_copy), **{name:record['path'] for name,record in bundle.items()})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', required=True, type=Path)
    parser.add_argument('--store-root', required=True, type=Path)
    parser.add_argument('--destination', required=True, type=Path)
    args=parser.parse_args()
    materialize_layout(args.reference,args.destination,artifact_store=ArtifactStore(args.store_root))


if __name__ == '__main__':
    main()
