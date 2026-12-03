"""One direct two-zone benchmark request and explicit physical/numerical author input."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from msplatform.io.strict_json import load_json_object
from msplatform.assembly.models.oa_tof.two_zone_benchmark import benchmark_rows
from msplatform.inputs.oa_ideal_numerics import parse_ideal_numerics


@dataclass(frozen=True)
class OaTwoZoneBenchmarkRequest:
    input_path: Path
    oracle_run_id: str
    budget_bytes: int = 64 * 1024 * 1024


def load_benchmark_input(path: Path):
    document = load_json_object(path)
    context = parse_ideal_numerics(document, require_three_zone=False)
    rows = benchmark_rows(document['domain'], document['reference_baseline'])
    return document, context, rows
