"""Decode the stopped COMSOL MATLAB little-endian scalar wire."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path


# Zero-filled reservation in COMSOL's private world-scalar MATLAB wire.
WORLD_SCALAR_WIRE_PREFIX_BYTES = 56


def scalar_wire_blocks(potential_record, validity_record, *, count, prefix_bytes, expected_valid_count):
    import numpy as np
    from msplatform.io.cartesian_scalar_grid import MAX_BLOCK_POINTS

    records = (potential_record, validity_record)
    paths = tuple(Path(record["path"]) for record in records)
    expected_size = prefix_bytes + 8 * count
    if any(not path.is_absolute() or path.is_symlink() or not path.is_file() or record.get("bytes") != expected_size
           for path, record in zip(paths, records)):
        raise ValueError("COMSOL scalar wire path or length differs")
    if paths[0].samefile(paths[1]):
        raise ValueError("COMSOL scalar wire files must be distinct")
    digests = (sha256(), sha256())
    valid_count = 0
    with paths[0].open("rb") as voltage, paths[1].open("rb") as validity:
        streams = (voltage, validity)
        for stream, digest in zip(streams, digests):
            prefix = stream.read(prefix_bytes)
            if prefix != bytes(prefix_bytes):
                raise ValueError("COMSOL scalar wire header placeholder differs")
            digest.update(prefix)
        for offset in range(0, count, MAX_BLOCK_POINTS):
            size = 8 * min(MAX_BLOCK_POINTS, count - offset)
            payloads = tuple(stream.read(size) for stream in streams)
            if any(len(payload) != size for payload in payloads):
                raise ValueError("COMSOL scalar wire is truncated")
            for digest, payload in zip(digests, payloads):
                digest.update(payload)
            values, mask = (np.frombuffer(payload, dtype="<f8") for payload in payloads)
            if not ((mask == 0.0) | (mask == 1.0)).all():
                raise ValueError("COMSOL scalar wire validity must contain only zero or one")
            valid_count += int(np.count_nonzero(mask))
            yield values, mask.astype("u1")
        if any(stream.read(1) for stream in streams):
            raise ValueError("COMSOL scalar wire has trailing bytes")
        for digest, record in zip(digests, records):
            if digest.hexdigest().upper() != str(record.get("sha256", "")).upper():
                raise ValueError("COMSOL scalar wire SHA-256 differs")
        if valid_count != expected_valid_count:
            raise ValueError("COMSOL scalar wire validity counts differ from the report")
