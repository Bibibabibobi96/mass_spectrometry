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


def fill_invalid_scalar_hdf5(raw_grid_record: Mapping[str, Any], output_grid_path: str | Path,
                              *, grid: Mapping[str, Any], raw_mask_sha256: str,
                              classifier_factory: Callable[[], _Classifier],
                              chunk_nodes: int = 65536) -> dict[str, Any]:
    """Derive one HDF5 grid from the protected raw record, without making a raw copy."""
    from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid, write_cartesian_scalar_grid
    from msplatform.io.manifest_records import guarded_input_records, validate_file_record

    raw = dict(validate_file_record(raw_grid_record, 'raw Cartesian scalar grid'))
    source = Path(raw['path'])
    target = Path(output_grid_path).absolute()
    if (not source.is_absolute() or source.resolve(strict=True) != source
            or source.suffix != '.h5' or target.suffix != '.h5'):
        raise ValueError('scalar HDF5 fill requires explicit canonical HDF5 input and output')
    if source == target.resolve() or target.exists() or target.is_symlink():
        raise ValueError('scalar HDF5 output must be new and distinct from its raw input')

    filled = 0
    classifier = classifier_factory()

    with guarded_input_records([raw], output_paths=[target]) as verify_raw:
        def blocks():
            nonlocal filled
            offset = 0
            invalid_count = 0
            for values, mask in iter_cartesian_scalar_grid(source, grid=grid, sample_role='raw',
                                                           block_points=chunk_nodes,
                                                           expected_mask_sha256=raw_mask_sha256):
                invalid_count += len(mask) - int(mask.sum())
                decisions = classifier.classify(_invalid_nodes(mask, offset=offset, grid=grid))
                for _ in _fill_interiors(values, mask, offset=offset, decisions=decisions):
                    filled += 1
                yield values, mask
                offset += len(values)
            if sum(classifier.counts.values()) != invalid_count or classifier.counts.get('interior', 0) != filled:
                raise ValueError('scalar support raw mask accounting differs')
            verify_raw()

        mask_sha256 = write_cartesian_scalar_grid(target, grid=grid, sample_role='filled',
                                                  blocks=blocks(), block_points=chunk_nodes)
    return dict(status='success', filled_conductor_count=filled, classifications=dict(classifier.counts),
                nodes=math.prod(grid['dimensions']), qualification=False, raw_grid=raw,
                raw_mask_sha256=raw_mask_sha256, mask_sha256=mask_sha256)


def fill_invalid_scalar_pa(potential_path: str | Path, mask_path: str | Path,
                           output_potential_path: str | Path, output_mask_path: str | Path,
                           *, grid: Mapping[str, Any], classifier_factory: Callable[[], _Classifier],
                           chunk_nodes: int = 65536,
                           write_labels_path: str | Path | None = None,
                           read_labels_path: str | Path | None = None) -> dict[str, Any]:
    """Fill strict conductor interiors into two new scalar PAs; caller guards inputs.

    The caller binds the classifier to the verified grid and workpoint. A fresh
    classifier keeps each fill or reuse count independent.

    Grid positions/pitches are in mm and group potentials in volts; chunk size is
    an engineering memory bound. Inputs are immutable verified samples.
    The caller owns exclusive private staging and publishes only after success.
    Failed calls may leave newly created partial staging files for that owner.
    The PA pair is not a field qualification or a native geometry change.
    """
    import os
    import csv
    from dataclasses import replace
    from pathlib import Path
    from contextlib import ExitStack
    import numpy as np
    from msplatform.adapters.simion.collision_pa import COLLISION_NOTREFINABLE_FLAG, collision_pa_header
    from msplatform.adapters.simion.standalone_pa_composition import HEADER, _read_block

    if type(chunk_nodes) is not int or chunk_nodes < 1:
        raise ValueError('chunk_nodes must be a positive integer')
    paths = [Path(p).absolute() for p in (potential_path, mask_path, output_potential_path, output_mask_path)]
    if any(p.suffix.lower() != '.pa' for p in paths):
        raise ValueError('scalar inputs and outputs require .pa')
    identities = [p.resolve() for p in paths]
    if len(set(identities)) != 4:
        raise ValueError('input and output paths must be distinct')
    for p in paths:
        if p.with_suffix('.pa-surf').exists():
            raise ValueError('scalar PA sidecars are unsupported')
    for out in paths[2:]:
        if out.exists() or out.is_symlink():
            raise ValueError('output exists')
        if not out.parent.is_dir():
            raise ValueError('output parent must exist')
    if os.path.samefile(paths[0], paths[1]):
        raise ValueError('input paths refer to the same file')
    if write_labels_path is not None and read_labels_path is not None:
        raise ValueError('cannot write and read labels together')
    classifier = classifier_factory()
    group_keys = classifier.group_keys
    group_ordinals = {key: index for index, key in enumerate(group_keys)}
    hp, hm = [collision_pa_header(p) for p in paths[:2]]
    if any(h.mode != -2 or h.symmetry != 1 or h.raw_mirror != COLLISION_NOTREFINABLE_FLAG for h in (hp,hm)):
        raise ValueError('expected non-refinable 3D planar scalar PAs')
    if hp.grid_identity != hm.grid_identity:
        raise ValueError('potential and mask grids differ')
    if ((hp.nx,hp.ny,hp.nz) != tuple(grid['dimensions']) or
            (hp.dx_mm,hp.dy_mm,hp.dz_mm) != tuple(grid['pitch_mm'])):
        raise ValueError('PA header differs from explicit world grid')
    if not all(math.isfinite(2*h.max_voltage) for h in (hp,hm)):
        raise ValueError('PA voltage encoding range overflows')
    if hm.max_voltage < 1:
        raise ValueError('mask range cannot encode one')
    with ExitStack() as stack:
        label_writer = None
        label_reader = None
        next_label = None
        previous_label = 0
        if write_labels_path is not None:
            label_file = stack.enter_context(Path(write_labels_path).open('x', encoding='utf-8', newline=''))
            label_writer = csv.writer(label_file, lineterminator='\n')
            label_writer.writerow(('index', 'group_ordinals_v2'))
        if read_labels_path is not None:
            label_file = stack.enter_context(Path(read_labels_path).open('r', encoding='utf-8', newline=''))
            label_reader = csv.reader(label_file)
            if next(label_reader, None) != ['index', 'group_ordinals_v2']:
                raise ValueError('prepared support CSV header differs')
            def read_label():
                nonlocal previous_label
                row = next(label_reader, None)
                if row is None: return None
                if len(row) != 2:
                    raise ValueError('invalid prepared support label')
                numbers = [row[0], *row[1].split(';')]
                if any(not x.isascii() or not x.isdecimal() or str(int(x)) != x for x in numbers):
                    raise ValueError('invalid prepared support label')
                index = int(numbers[0]); ordinals = [int(x) for x in numbers[1:]]
                if (not previous_label < index <= hp.node_count or not ordinals
                        or ordinals != sorted(set(ordinals)) or any(n >= len(group_keys) for n in ordinals)):
                    raise ValueError('prepared support labels must be ordered and in range')
                previous_label = index
                return index, ordinals
            next_label = read_label()
        source_p, source_m = [stack.enter_context(p.open('rb')) for p in paths[:2]]
        dest_p, dest_m = [stack.enter_context(p.open('xb')) for p in paths[2:]]
        for src,dst in ((source_p,dest_p),(source_m,dest_m)):
            header=src.read(HEADER.size)
            if len(header)!=HEADER.size:raise ValueError('truncated PA header')
            dst.write(header)
        offset=0; filled=0; maximum=hp.max_voltage
        while offset < hp.node_count:
            count=min(chunk_nodes,hp.node_count-offset)
            values, flags=_read_block(source_p,count,hp)
            mask, mask_flags=_read_block(source_m,count,hm)
            if np.any(flags) or np.any(mask_flags):raise ValueError('scalar PA electrode flags are forbidden')
            if not np.all((mask==0)|(mask==1)):raise ValueError('scalar mask must be binary')
            if label_reader is None:
                decisions = classifier.classify(_invalid_nodes(mask, offset=offset, grid=grid))
            else:
                def prepared_decisions():
                    nonlocal next_label
                    while next_label is not None and next_label[0] <= offset + count:
                        index, ordinals = next_label
                        local = index - offset - 1
                        if local < 0 or mask[local] != 0:
                            raise ValueError('prepared label points to a valid or earlier node')
                        decision = next(classifier.classify([_grid_node(index, grid)]))
                        groups = [group_keys[ordinal] for ordinal in ordinals]
                        if decision['classification'] != 'interior' or decision['groups'] != groups:
                            raise ValueError('prepared support group set differs from geometry')
                        yield decision
                        next_label = read_label()
                decisions = prepared_decisions()
            for row in _fill_interiors(values, mask, offset=offset, decisions=decisions):
                maximum=max(maximum,abs(row['voltage_v']))
                if not math.isfinite(2*maximum):raise ValueError('filled voltage encoding range overflows')
                filled+=1
                if label_writer is not None:
                    label_writer.writerow((row['index'], ';'.join(str(group_ordinals[group]) for group in row['groups'])))
            values.astype('<f8',copy=False).tofile(dest_p)
            mask.astype('<f8',copy=False).tofile(dest_m)
            offset+=count
        if next_label is not None:
            raise ValueError('prepared label extends beyond grid')
        if label_writer is not None:
            label_file.flush(); os.fsync(label_file.fileno())
        dest_p.seek(0);dest_p.write(replace(hp,max_voltage=maximum).pack())
        for dst in (dest_p,dest_m):dst.flush();os.fsync(dst.fileno())
    return {'status':'success','filled_conductor_count':filled,'classifications':dict(classifier.counts),
            'nodes':hp.node_count,'qualification':False}
