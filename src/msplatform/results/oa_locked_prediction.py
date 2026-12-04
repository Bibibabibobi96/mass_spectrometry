"""Strict recorded C4 declarations and held native summary decoding."""
from __future__ import annotations
import json
from pathlib import Path

DIRECTIONS = ("improve", "zero", "worsen")

def read_object(record):
    value = json.loads(Path(record["path"]).read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError("locked prediction member must be an object")
    return value

def read_locked_case(record):
    case = read_object(record)
    required = {"schema_version", "role", "case_id", "source_condition_id", "architecture", "cohort_salt", "mother_cohort_count", "minimum_detector_count", "prediction_score", "runs"}
    if set(case) != required or type(case["schema_version"]) is not int or case["schema_version"] != 2 or case["role"] != "oa_tof_locked_prediction_case":
        raise ValueError("unsupported current C4 locked-case identity or fields")
    scores, runs = case["prediction_score"], case["runs"]
    if not isinstance(scores, dict) or not isinstance(runs, dict) or set(scores) != set(DIRECTIONS) or set(runs) != set(DIRECTIONS):
        raise ValueError("C4 case requires exactly improve, zero, and worsen predictions and runs")
    if not all(isinstance(scores[name], (int, float)) for name in DIRECTIONS):
        raise ValueError("C4 prediction scores must be numeric and frozen before detector readout")
    if not float(scores["improve"]) < float(scores["zero"]) < float(scores["worsen"]):
        raise ValueError("C4 prediction score must preregister improve < zero < worsen")
    if int(case["mother_cohort_count"]) < 1 or int(case["minimum_detector_count"]) < 3:
        raise ValueError("C4 cohort counts are invalid")
    if any(not isinstance(runs[name], str) or not runs[name] or Path(runs[name]).name != runs[name] for name in DIRECTIONS):
        raise ValueError("C4 requires explicit run IDs, not source directories")
    return case

def read_locked_flight(source):
    summary = read_object(source.output("summary.json"))
    if type(summary.get("schema_version")) is not int or summary["schema_version"] != 3 or summary.get("role") != "rf_oatof_simion_single_flight_summary" or summary.get("status") != "success" or summary.get("resolution_time_basis") != "detector_time_minus_pulse_effective_time":
        raise ValueError("unsupported archived C4 flight summary identity/status/clock")
    return summary
