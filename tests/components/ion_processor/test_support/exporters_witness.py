"""Decode the frozen IP witness without running the current force-budget code."""

import hashlib
import json
import math

_DOCUMENT_SHA256 = "c3359ae32d2900d3b120178e00bae0bb164054708cadd393e37eeb4d6ec268ca"


def decode_ip_exporters_witness(raw: bytes) -> dict:
    """Restore the frozen matrix from zero-based (row, column, value) entries."""
    witness = json.loads(raw)
    covariance = witness["force_budget"]["scientific_metadata"]["spatial_covariance"]
    sparse = covariance["matrix_m2_s2"]
    size = sparse["size"]
    if type(size) is not int or size != 258:
        raise ValueError("unexpected frozen IP covariance size")

    matrix = [[0.0] * size for _ in range(size)]
    previous = (-1, -1)
    for row, column, value in sparse["nonzero_entries"]:
        if (type(row) is not int or type(column) is not int
                or not (0 <= row < size and 0 <= column < size)
                or (row, column) <= previous
                or type(value) is not float or not math.isfinite(value) or value == 0.0):
            raise ValueError("invalid frozen IP covariance entry")
        matrix[row][column] = value
        previous = (row, column)
    covariance["matrix_m2_s2"] = matrix

    canonical = json.dumps(witness, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if hashlib.sha256(canonical.encode()).hexdigest() != _DOCUMENT_SHA256:
        raise ValueError("frozen IP exporters witness identity differs")
    return witness
