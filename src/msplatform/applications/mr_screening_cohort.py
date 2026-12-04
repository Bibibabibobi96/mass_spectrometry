"""Validate the measured cohort selected by an MR screening request.

This leaf consumes already admitted run evidence. It does not publish a run,
select a source, recover a flight, or dispatch a solver.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object, require_number, require_positive_integer


def validate_cohort(summary: Mapping[str, Any], source: Mapping[str, Any], *,
                    particle_count: int, voltages_v: Sequence[float]) -> None:
    """Require the requested parent population, count, drives and static pulse.

    Original particle selection and terminal observations remain untouched;
    collection hard-stop and unknown-terminal decisions belong to their writer.
    """
    require_positive_integer(particle_count, "screening particle count")
    expected = [require_number(v, "screening voltage") for v in voltages_v]
    if len(expected) != 4:
        raise ValueError("screening requires four workpoint voltages")
    try:
        actual = [*summary["stripe_biases_v"], *summary["prism_voltages_v"]]
        actual = [require_number(v, "cohort voltage") for v in actual]
        count = require_positive_integer(summary["source_particle_count"], "cohort count")
        mother = require_positive_integer(summary["source_cohort"]["mother_particle_count"], "cohort mother count")
        source_mother = require_positive_integer(source["mother_particle_count"], "source mother count")
        parent_hash = summary["source_cohort"]["selection"]["parent_particle_states_sha256"]
        source_hash = source["particle_states_sha256"]
        static = summary["accelerator_pulse"]["mode"] == "static"
    except (KeyError, TypeError) as error:
        raise ValueError("screening cohort lacks its source or workpoint identity") from error
    if (count != particle_count or mother != source_mother or not isinstance(source_hash, str)
            or not source_hash or parent_hash != source_hash or actual != expected or not static):
        raise ValueError("Cohort run does not bind the requested source, workpoint voltages, and static accelerator mode.")


def validate_recorded_cohort(summary_path: Path, source_receipt_path: Path, *,
                             particle_count: int, voltages_v: Sequence[float],
                             config_path: Path | None = None,
                             field_binding_path: Path | None = None) -> None:
    """Check admitted cohort evidence, including the actual static field bytes.

    The caller holds its published-source guards. No evidence is rewritten.
    Passing a static binding requires the actual cohort configuration too.
    """
    validate_cohort(load_json_object(summary_path), load_json_object(source_receipt_path),
                    particle_count=particle_count, voltages_v=voltages_v)
    if field_binding_path is not None:
        if config_path is None:
            raise ValueError("static screening requires the actual cohort configuration")
        config = load_json_object(config_path)
        actual = config.get("inputs", {}).get("static_field_binding")
        if not isinstance(actual, str) or file_sha256(Path(actual)) != file_sha256(field_binding_path):
            raise ValueError("Cohort uses a different actual static field binding.")
