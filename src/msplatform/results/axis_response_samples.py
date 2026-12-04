"""Read exact historical and typed reflectron axis-response observations."""
from __future__ import annotations
import csv
from contextlib import contextmanager, ExitStack
import json
from pathlib import Path
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.file_identity import guarded_file_identity
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.io.manifest_records import validate_file_record

FILENAME = 'axis_response_samples.parquet'
KIND = 'axis_response_samples'

def _names(count):
    if type(count) is not int or count < 1:
        raise ValueError('axis response count must be a positive integer')
    return ['x_mm', *['basis_'+str(i)+'_V' for i in range(1,count+1)]]

def _schema(count):
    names=_names(count)
    metadata={'schema_version':2,'kind':KIND,'position_unit':'mm','samples_unit':'V','response_count':count}
    return pa.schema([pa.field(name,pa.float64(),nullable=False) for name in names],
        metadata={b'msplatform':json.dumps(metadata,sort_keys=True,allow_nan=False).encode()})

def _validate(array, count):
    if (array.ndim != 2 or array.shape[1] != count+1 or array.shape[0] == 0
            or not np.isfinite(array).all() or array[0,0] != 0 or np.any(np.diff(array[:,0]) <= 0)):
        raise ValueError('axis samples must be nonempty, finite and strictly ordered from zero')
    return array

def _read_csv(path, count):
    with Path(path).open(newline='',encoding='utf-8-sig') as stream:
        reader=csv.reader(stream)
        if next(reader,None) != _names(count):
            raise ValueError('axis sample columns differ from ordered response IDs')
        rows=list(reader)
    if not rows or any(len(row)!=count+1 for row in rows):
        raise ValueError('axis samples are empty or incomplete')
    try: array=np.asarray([[float(value) for value in row] for row in rows],dtype=np.float64)
    except (TypeError,ValueError) as error: raise ValueError('axis samples must be numerical') from error
    return _validate(array,count)

def write_axis_response_samples(native_csv, destination, *, count):
    """Convert one native exchange into the single typed canonical sample table."""
    array=_read_csv(native_csv,count)
    table=pa.Table.from_arrays([pa.array(array[:,i],type=pa.float64()) for i in range(count+1)],schema=_schema(count))
    pq.write_table(table,Path(destination))

def _open_typed(samples, held, batch_size):
    if samples.product_schema_version != 2 or set(samples.data_records) != {'axis_parquet'}:
        raise ValueError('typed axis-response product requires schema 2 and its canonical member')
    meta=samples.metadata
    if meta.get('position_unit') != 'mm' or meta.get('samples_unit') != 'V' or meta.get('basis_normalization_v') != 10000.0:
        raise ValueError('axis response product units or normalization differ')
    binding=meta.get('binding')
    responses=binding.get('responses') if isinstance(binding,dict) else None
    if (not isinstance(responses,list) or not responses or
            any(not isinstance(row,dict) or type(row.get('response_id')) is not int or row['response_id'] != index
                for index,row in enumerate(responses,1))):
        raise ValueError('axis response binding requires ordered integer response IDs')
    count=len(responses)
    record=samples.data_records['axis_parquet']; path=samples.data_locations['axis_parquet']
    held.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
    parquet=pq.ParquetFile(path)
    if not parquet.schema_arrow.equals(_schema(count),check_metadata=True):
        raise ValueError('typed axis-response schema, units or nullability differs')
    previous=None; rows=0
    for batch in parquet.iter_batches(batch_size=batch_size):
        if any(batch.column(i).null_count for i in range(batch.num_columns)):
            raise ValueError('axis response observations cannot be null')
        values=np.column_stack([batch.column(i).to_numpy() for i in range(batch.num_columns)])
        if not np.isfinite(values).all() or (previous is None and (len(values)==0 or values[0,0]!=0)) or (previous is not None and values[0,0]<=previous) or np.any(np.diff(values[:,0])<=0):
            raise ValueError('axis samples must be nonempty, finite and strictly ordered from zero')
        previous=values[-1,0]; rows+=len(values)
    if rows==0: raise ValueError('axis samples are empty')
    return parquet

@contextmanager
def open_axis_response_batches(record, *, batch_size):
    """Guard manifest/table, validate all observations, then stream export batches."""
    if type(batch_size) is not int or batch_size <= 0: raise ValueError('positive batch_size required')
    manifest=validate_file_record(record,'axis-response manifest')
    with ExitStack() as held:
        held.enter_context(guarded_file_identity(manifest['path'],expected_bytes=manifest['bytes'],expected_sha256=manifest['sha256']))
        samples=open_artifact({'manifest':manifest,'product_id':'axis'},expected_kind=KIND)
        parquet=_open_typed(samples,held,batch_size)
        yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)

def read_axis_response_table(reference):
    """Read authenticated v2 typed observations."""
    samples=open_artifact(reference,expected_kind=KIND)
    with ExitStack() as held:
        parquet=_open_typed(samples,held,65536)
        return parquet.read()

def read_axis_response_samples(samples: OpenedArtifact, *, count: int):
    """Read exact v1 historical CSV or v2 typed data with the same fit semantics."""
    if samples.product_schema_version == 1 and set(samples.data_records)=={'axis_csv'}:
        record=samples.data_records['axis_csv'];path=samples.data_locations['axis_csv']
        with guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']):
            return _read_csv(path,count)
    if samples.product_schema_version == 2:
        table=read_axis_response_table(samples)
        if table.num_columns != count+1: raise ValueError('axis response count differs from binding')
        return np.column_stack([table[name].to_numpy() for name in table.column_names])
    raise ValueError('unsupported axis-response product schema or members')
