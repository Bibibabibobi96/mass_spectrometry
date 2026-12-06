"""Decode the frozen IP witness without running the current force-budget code."""

from copy import deepcopy
import hashlib
import json
import math

_DOCUMENT_SHA256 = "c3359ae32d2900d3b120178e00bae0bb164054708cadd393e37eeb4d6ec268ca"

_DIAGNOSTICS = ("general_diagnostics",)
_ROLES = _DIAGNOSTICS + ("roles",)
_DIAGNOSTIC_ROLES = ("stage_phase_space", "cooling_stage_energy", "population_evolution")


def _diagnostic_role_paths(*suffix: str) -> tuple[tuple[str, ...], ...]:
    return tuple(_ROLES + (role,) + suffix for role in _DIAGNOSTIC_ROLES)


# Only these deliberately null projections may be restored. Other scientific
# nulls remain untouched. Replacing existing entries preserves key order.
_PROJECTIONS = (
    (("packet_extracted", "outcome"), ("packet_extracted", "statistics"),
     ("packet_extracted", "scientific_metadata", "cohort")),
    (_DIAGNOSTICS + ("outcome",), _DIAGNOSTICS + ("jsons", "diagnostics_summary.json")),
    (("force_budget", "inputs", "simion/events.csv"), ("sections", "inputs", "simion/events.csv")),
    _diagnostic_role_paths("sources"),
    _diagnostic_role_paths("metadata", "snapshot_census"),
    *(
        (_DIAGNOSTICS + ("outcome", key), *_diagnostic_role_paths("metadata", key))
        for key in ("exit_efficiencies", "classification_semantics")
    ),
)


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate frozen IP witness key: {key}")
        result[key] = value
    return result


def _at(document, path):
    for key in path:
        document = document[key]
    return document


def _restore_projections(witness: dict) -> None:
    for source, *targets in _PROJECTIONS:
        value = _at(witness, source)
        for path in targets:
            parent = _at(witness, path[:-1])
            if path[-1] not in parent or parent[path[-1]] is not None:
                raise ValueError(f"missing or shadowed frozen IP witness projection: {'/'.join(path)}")
            parent[path[-1]] = deepcopy(value)


def _decode_covariance(sparse: dict, expected_size: int) -> list[list[float]]:
    size = sparse["size"]
    if type(size) is not int or size != expected_size:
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
    return matrix


def decode_ip_exporters_witness(raw: bytes) -> dict:
    """Restore repeated views and both sparse zero-based covariance matrices."""
    witness = json.loads(raw, object_pairs_hook=_unique_object)
    _restore_projections(witness)
    metadata = witness["force_budget"]["scientific_metadata"]
    for field, size in (("spatial_covariance", 258), ("covariance", 54)):
        record = metadata[field]
        record["matrix_m2_s2"] = _decode_covariance(record["matrix_m2_s2"], size)

    canonical = json.dumps(witness, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if hashlib.sha256(canonical.encode()).hexdigest() != _DOCUMENT_SHA256:
        raise ValueError("frozen IP exporters witness identity differs")
    return witness
