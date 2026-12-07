"""Fill invalid scalar grid nodes from verified conductor interiors."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any, Protocol


class _Classifier(Protocol):
    @property
    def group_keys(self) -> tuple[tuple[str, str], ...]: ...

    @property
    def counts(self) -> Mapping[str, int]: ...

    def classify(self, invalid_nodes: Iterable[Mapping[str, Any]]) -> Iterator[dict[str, Any]]: ...


def _grid_node(index: int, grid: Mapping[str, Any]) -> dict[str, Any]:
    nx, ny, _ = grid['dimensions']
    n = index - 1
    ijk = (n % nx, (n // nx) % ny, n // (nx * ny))
    origin, pitch = grid['origin_mm'], grid['pitch_mm']
    return {'index': index, 'world_mm': [origin[i] + pitch[i] * ijk[i] for i in range(3)]}


def _invalid_nodes(mask, *, offset: int, grid: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
    import numpy as np

    for local in np.flatnonzero(mask == 0):
        yield _grid_node(offset + int(local) + 1, grid)


def _fill_interiors(values, mask, *, offset: int, decisions: Iterable[Mapping[str, Any]]):
    for row in decisions:
        if row['classification'] == 'interior':
            local = row['index'] - offset - 1
            if not 0 <= local < len(mask) or mask[local] != 0:
                raise ValueError('conductor decision points outside the current invalid nodes')
            values[local] = row['voltage_v']
            mask[local] = 1
            yield row


PREPARED_SCALAR_LABEL_FORMAT = 'scalar_conductor_group_ordinals_v1'


def _prepared_label_schema():
    import pyarrow as pa

    return pa.schema([
        pa.field('index', pa.int64(), nullable=False),
        pa.field('group_ordinals', pa.list_(pa.field('element', pa.int32(), nullable=False)), nullable=False),
    ], metadata={b'msplatform.format': PREPARED_SCALAR_LABEL_FORMAT.encode('ascii')})


def fill_invalid_scalar_hdf5(raw_grid_record: Mapping[str, Any], output_grid_path: str | Path,
                              *, grid: Mapping[str, Any], raw_mask_sha256: str,
                              classifier_factory: Callable[[], _Classifier],
                              chunk_nodes: int = 65536,
                              write_labels_path: Path | None = None,
                              read_labels_record: Mapping[str, Any] | None = None,
                              prior_classifications: Mapping[str, int] | None = None) -> dict[str, Any]:
    """Fill one protected HDF5 grid; optionally stage sparse reusable labels."""
    from contextlib import ExitStack
    from tempfile import TemporaryDirectory
    from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid, write_cartesian_scalar_grid
    from msplatform.io.file_identity import publish_new_file
    from msplatform.io.manifest_records import guarded_input_records, validate_file_record

    raw = dict(validate_file_record(raw_grid_record, 'raw Cartesian scalar grid'))
    source = Path(raw['path'])
    target = Path(output_grid_path).absolute()
    if (not source.is_absolute() or source.resolve(strict=True) != source
            or source.suffix != '.h5' or target.suffix != '.h5'):
        raise ValueError('scalar HDF5 fill requires explicit canonical HDF5 input and output')
    if source == target.resolve() or target.exists() or target.is_symlink():
        raise ValueError('scalar HDF5 output must be new and distinct from its raw input')
    if write_labels_path is not None and read_labels_record is not None:
        raise ValueError('cannot write and read labels together')
    if (read_labels_record is None) != (prior_classifications is None):
        raise ValueError('prepared label reuse requires its original classification accounting')
    labels_target = None
    if write_labels_path is not None:
        labels_target = Path(write_labels_path).absolute()
        if (labels_target.suffix != '.parquet' or labels_target.parent != target.parent
                or labels_target.exists() or labels_target.is_symlink()):
            raise ValueError('prepared labels need a new Parquet path beside the filled grid')
    labels_source = None
    records = [raw]
    if read_labels_record is not None:
        label_record = dict(validate_file_record(read_labels_record, 'prepared scalar labels'))
        labels_source = Path(label_record['path'])
        if labels_source.suffix != '.parquet' or labels_source.resolve(strict=True) != labels_source:
            raise ValueError('prepared labels require canonical Parquet input')
        records.append(label_record)
        if not isinstance(prior_classifications, Mapping) or any(
                not isinstance(key, str) or type(value) is not int or value < 0
                for key, value in prior_classifications.items()):
            raise ValueError('prepared support classification accounting differs')

    filled = 0
    classifier = classifier_factory()
    group_keys = classifier.group_keys
    ordinals = {key: index for index, key in enumerate(group_keys)}
    schema = _prepared_label_schema() if labels_source is not None or labels_target is not None else None
    outputs = [target, *([labels_target] if labels_target is not None else [])]
    with guarded_input_records(records, output_paths=outputs) as verify_inputs, ExitStack() as stack:
        grid_output = target
        label_writer = None
        if labels_target is not None:
            import pyarrow as pa
            import pyarrow.parquet as pq

            staging = Path(stack.enter_context(TemporaryDirectory(prefix='.scalar-fill-', dir=target.parent)))
            grid_output = staging / target.name
            labels_output = staging / labels_target.name
            label_writer = pq.ParquetWriter(labels_output, schema)
        label_iterator = None
        next_label = None
        if labels_source is not None:
            from contextlib import closing
            from msplatform.io.scientific_parquet import iter_rows

            label_iterator = stack.enter_context(closing(iter_rows(labels_source, schema)))
            next_label = next(label_iterator, None)
        previous = 0

        def prepared_decisions(mask, offset):
            nonlocal next_label, previous
            while next_label is not None:
                index, groups = next_label['index'], next_label['group_ordinals']
                if (type(index) is not int or not previous < index <= math.prod(grid['dimensions'])
                        or not isinstance(groups, list) or not groups
                        or any(type(n) is not int or not 0 <= n < len(group_keys) for n in groups)
                        or groups != sorted(set(groups))):
                    raise ValueError('prepared support labels must be ordered and in range')
                if index > offset + len(mask):
                    break
                local = index - offset - 1
                if local < 0 or mask[local] != 0:
                    raise ValueError('prepared label points to a valid or earlier node')
                decision = next(classifier.classify([_grid_node(index, grid)]))
                if decision['classification'] != 'interior' or decision['groups'] != [group_keys[n] for n in groups]:
                    raise ValueError('prepared support group set differs from geometry')
                yield decision
                previous = index
                next_label = next(label_iterator, None)

        def blocks():
            nonlocal filled
            offset = 0
            invalid_count = 0
            for values, mask in iter_cartesian_scalar_grid(source, grid=grid, sample_role='raw',
                                                           block_points=chunk_nodes,
                                                           expected_mask_sha256=raw_mask_sha256):
                invalid_count += len(mask) - int(mask.sum())
                decisions = (classifier.classify(_invalid_nodes(mask, offset=offset, grid=grid))
                             if label_iterator is None else prepared_decisions(mask, offset))
                rows = []
                for row in _fill_interiors(values, mask, offset=offset, decisions=decisions):
                    filled += 1
                    if label_writer is not None:
                        rows.append(dict(index=row['index'], group_ordinals=[ordinals[key] for key in row['groups']]))
                if rows:
                    label_writer.write_table(pa.Table.from_pylist(rows, schema=schema))
                yield values, mask
                offset += len(values)
            if next_label is not None:
                raise ValueError('prepared label extends beyond grid')
            counts = classifier.counts if prior_classifications is None else prior_classifications
            if (sum(counts.values()) != invalid_count or counts.get('interior', 0) != filled
                    or classifier.counts.get('interior', 0) != filled):
                raise ValueError('scalar support raw mask accounting differs')
            verify_inputs()

        try:
            mask_sha256 = write_cartesian_scalar_grid(grid_output, grid=grid, sample_role='filled',
                                                      blocks=blocks(), block_points=chunk_nodes)
        finally:
            if label_writer is not None:
                label_writer.close()
        if labels_target is not None:
            publish_new_file(grid_output, target)
            try:
                publish_new_file(labels_output, labels_target)
            except BaseException:
                target.unlink()
                raise
    classifications = classifier.counts if prior_classifications is None else prior_classifications
    return dict(status='success', filled_conductor_count=filled, classifications=dict(classifications),
                nodes=math.prod(grid['dimensions']), qualification=False, raw_grid=raw,
                raw_mask_sha256=raw_mask_sha256, mask_sha256=mask_sha256)
