"""Typed stationary samples and exact read-only native/historical member decoding."""
from __future__ import annotations
import csv
import json
from contextlib import contextmanager
from dataclasses import asdict
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path
from typing import Any, Mapping
from msplatform.contracts import rf_stationary_samples as _contract

_SCHEMA = pa.schema([(name, pa.string() if index < 3 else pa.float64())
                     for index, name in enumerate(_contract.FIELD_OUTPUT_COLUMNS)])
_METADATA = dict(schema_version=1, role='multipole_stationary_field_samples',
                 field_cases=list(_contract.FIELD_CASES), units=_contract.SAMPLE_UNITS)


def _validate_parquet_schema(schema):
    if (not schema.equals(_SCHEMA,check_metadata=False)
            or json.loads((schema.metadata or {}).get(b'msplatform',b'{}')) != _METADATA):
        raise _contract.StationaryFieldContractError('stationary Parquet schema or metadata differs')


def _read_parquet_rows(path: Path):
    with pq.ParquetFile(path) as parquet:
        _validate_parquet_schema(parquet.schema_arrow)
        return tuple(row for batch in parquet.iter_batches(batch_size=65536) for row in batch.to_pylist())


def _v3_table(path: Path, document):
    from msplatform.io.manifest_records import validate_file_record
    expected = {'schema_version','role','status','field_cases','columns','units','point_count','row_count','table'}
    _contract._require_exact_keys(document, expected, 'stationary sample index')
    if (type(document['schema_version']) is not int or document['schema_version'] != 3
            or document['role'] != 'multipole_stationary_field_sample_validation'
            or document['status'] != 'PASS' or document['field_cases'] != list(_contract.FIELD_CASES)
            or document['columns'] != list(_contract.FIELD_OUTPUT_COLUMNS) or document['units'] != _contract.SAMPLE_UNITS
            or type(document['point_count']) is not int or document['point_count'] <= 0
            or type(document['row_count']) is not int or document['row_count'] != 2*document['point_count']):
        raise _contract.StationaryFieldContractError('stationary sample index contract differs')
    member = document['table']
    _contract._require_exact_keys(member, {'path','bytes','sha256'}, 'stationary table')
    if member['path'] != 'stationary_field_samples.parquet':
        raise _contract.StationaryFieldContractError('stationary table requires exact relative basename')
    target = (path.parent/member['path']).resolve(strict=True)
    if target.parent != path.parent.resolve():
        raise _contract.StationaryFieldContractError('stationary table escapes index directory')
    record = validate_file_record(dict(member,path=str(target),exists=True,retention_role='required_evidence'),'stationary table')
    return target, record


@contextmanager
def open_stationary_batches(index_record, *, batch_size=65536):
    """Export only a verified v3 product; all scientific checks precede any batch."""
    from contextlib import ExitStack
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import validate_file_record
    from msplatform.io.strict_json import load_json_object
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError('batch_size must be a positive integer')
    record = validate_file_record(index_record,'stationary index')
    path = Path(record['path']).resolve(strict=True)
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        document = load_json_object(path)
        target, table_record = _v3_table(path,document)
        guards.enter_context(guarded_file_identity(target,expected_bytes=table_record['bytes'],expected_sha256=table_record['sha256']))
        with pq.ParquetFile(target) as parquet:
            _validate_parquet_schema(parquet.schema_arrow)
            rows = (row for batch in parquet.iter_batches(batch_size=batch_size) for row in batch.to_pylist())
            records = (_contract._record_from_row(row,number) for number,row in enumerate(rows,start=2))
            point_count,row_count = _contract._validate_paired_field_cases(records)
            if row_count != document['row_count'] or point_count != document['point_count']:
                raise _contract.StationaryFieldContractError('stationary sample index point coverage differs')
            yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)


def validate_stationary_output_authority(authority: Mapping[str, Any], input_path: Path) -> None:
    """Require native output rows to match every authorized point and status."""
    _contract._validate_stationary_records_authority(authority, load_stationary_field_output_csv(input_path))

def _stationary_member_rows(paths: Mapping[str | None, Path]) -> tuple[dict[str, str], ...]:
    rows = []
    for field_case, path in paths.items():
        encoding = 'utf-8-sig' if field_case is not None else 'utf-8'
        with path.open(encoding=encoding, newline='') as handle:
            reader = csv.DictReader(handle)
            if tuple(reader.fieldnames or ()) != _contract.FIELD_OUTPUT_COLUMNS:
                raise _contract.StationaryFieldContractError('field output columns or column order differ from the canonical contract')
            for row in reader:
                if None in row or any((value is None for value in row.values())):
                    raise _contract.StationaryFieldContractError('field output row fields differ')
                if field_case is not None and row['field_case'] != field_case:
                    raise _contract.StationaryFieldContractError('stationary member field_case differs')
                rows.append(row)
    return tuple(rows)

def load_stationary_field_output_rows(path: Path) -> tuple[dict[str, str], ...]:
    """Read exact native members or an issued merged CSV without field coercion.

    Authority comparisons decide invalid field support themselves. Ordinary
    readers still apply the existing finite typed-record parser afterwards.
    """
    path = Path(path)
    if path.suffix.lower() == '.parquet':
        return _read_parquet_rows(path)
    if path.suffix.lower() != '.json':
        return _stationary_member_rows({None: path})
    from contextlib import ExitStack
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import validate_file_record
    document = load_json_object(path)
    if document.get('schema_version') == 3:
        from msplatform.io.manifest_records import file_record
        with open_stationary_batches(file_record(path)) as (_, batches):
            return tuple(row for batch in batches for row in batch.to_pylist())
    _contract._require_exact_keys(document, {'schema_version', 'role', 'status', 'field_cases', 'columns', 'units', 'point_count', 'row_count', 'members'}, 'stationary sample index')
    if type(document['schema_version']) is not int or document['schema_version'] != 2 or document['role'] != 'multipole_stationary_field_sample_validation' or (document['status'] != 'PASS') or (document['field_cases'] != list(_contract.FIELD_CASES)) or (document['columns'] != list(_contract.FIELD_OUTPUT_COLUMNS)) or (document['units'] != _contract.SAMPLE_UNITS) or (type(document['point_count']) is not int) or (document['point_count'] <= 0) or (type(document['row_count']) is not int) or (document['row_count'] != 2 * document['point_count']):
        raise _contract.StationaryFieldContractError('stationary sample index contract differs')
    members = _contract._require_mapping(document['members'], 'stationary members')
    _contract._require_exact_keys(members, set(_contract.FIELD_CASES), 'stationary members')
    paths = {}
    with ExitStack() as guards:
        for case in _contract.FIELD_CASES:
            member = _contract._require_mapping(members[case], 'stationary member')
            _contract._require_exact_keys(member, {'path', 'bytes', 'sha256'}, 'stationary member')
            if member['path'] != f'stationary_field_samples__{case}.csv':
                raise _contract.StationaryFieldContractError('stationary member requires its exact relative basename')
            target = (path.parent / member['path']).resolve(strict=True)
            if target.parent != path.parent.resolve():
                raise _contract.StationaryFieldContractError('stationary member escapes its index directory')
            record = validate_file_record(dict(member, path=str(target), exists=True, retention_role='required_evidence'), 'stationary ' + case)
            guards.enter_context(guarded_file_identity(target, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
            paths[case] = target
        rows = _stationary_member_rows(paths)
    if len(rows) != document['row_count'] or len({row['sample_id'] for row in rows}) != document['point_count']:
        raise _contract.StationaryFieldContractError('stationary sample index point coverage differs')
    return rows

def write_stationary_field_product(native_paths: Mapping[str | None, Path], authority: Mapping[str, Any], table_path: Path) -> dict:
    """Validate complete native observations, then publish exactly one typed table."""
    from msplatform.io.manifest_records import file_record
    if set(native_paths) not in ({None}, set(_contract.FIELD_CASES)):
        raise _contract.StationaryFieldContractError('stationary native members differ')
    records = _contract._validated_stationary_records(_stationary_member_rows(native_paths))
    _contract._validate_stationary_records_authority(authority,records)
    schema = _SCHEMA.with_metadata({b'msplatform':json.dumps(_METADATA,sort_keys=True).encode('utf-8')})
    table_path = Path(table_path)
    if table_path.name != 'stationary_field_samples.parquet' or table_path.exists():
        raise ValueError('stationary product requires a new canonical table path')
    try:
        with pq.ParquetWriter(table_path,schema) as writer:
            for offset in range(0,len(records),65536):
                writer.write_table(pa.Table.from_pylist([asdict(row) for row in records[offset:offset+65536]],schema=schema))
    except BaseException:
        table_path.unlink(missing_ok=True)
        raise
    record = file_record(table_path,'required_evidence')
    return dict(schema_version=3,role='multipole_stationary_field_sample_validation',status='PASS',
        field_cases=list(_contract.FIELD_CASES),columns=list(_contract.FIELD_OUTPUT_COLUMNS),units=dict(_contract.SAMPLE_UNITS),
        point_count=len({row.sample_id for row in records}),row_count=len(records),
        table=dict(path=table_path.name,bytes=record['bytes'],sha256=record['sha256']))

def load_stationary_field_output_csv(path: Path) -> tuple[_contract.StationaryFieldRecord, ...]:
    """Load and validate complete two-case rows from the index or merged CSV.

    Required columns are exact.  ``(field_case, sample_id)`` is the unique
    output key; both cases must contain the same spatial IDs, regions, and
    coordinates.  All potential and electric-field values must be finite.
    """
    return _contract._validated_stationary_records(load_stationary_field_output_rows(path))
