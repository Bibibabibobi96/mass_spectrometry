"""Atomic, bounded-memory Parquet streaming for caller-owned table schemas."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import publish_new_file


_BLOCK_ROWS = 32_768


def publish_rows(path: Path, schema: pa.Schema, rows: Iterable[dict]) -> None:
    """Publish one complete, new scientific table without replacing a result."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".parquet-", suffix=".partial",
                                     delete=False) as stream:
        temporary = Path(stream.name)
    try:
        remaining = iter(rows)
        with pq.ParquetWriter(temporary, schema) as writer:
            while block := list(islice(remaining, _BLOCK_ROWS)):
                writer.write_table(pa.Table.from_pylist(block, schema=schema))
        publish_new_file(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def iter_rows(path: Path, schema: pa.Schema) -> Iterator[dict]:
    """Read only the caller's exact versioned schema and preserve row order."""
    with pq.ParquetFile(path) as table:
        if not table.schema_arrow.equals(schema, check_metadata=True):
            raise ValueError(f"scientific Parquet schema differs: {Path(path).name}")
        for block in table.iter_batches(batch_size=_BLOCK_ROWS):
            yield from block.to_pylist()


@contextmanager
def open_batches(path: Path, schema: pa.Schema, *, rows: int, batch_size: int,
                 mismatch_message: str) -> Iterator[Iterator[pa.RecordBatch]]:
    """Keep the validated batch iterator and its file inside the caller's guard."""
    with pq.ParquetFile(path) as table:
        if not table.schema_arrow.equals(schema, check_metadata=True) or table.metadata.num_rows != rows:
            raise ValueError(mismatch_message)
        batches = table.iter_batches(batch_size=batch_size)
        try:
            yield batches
        finally:
            batches.close()
