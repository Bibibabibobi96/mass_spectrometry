"""Read the axial state selected by a recorded detector-blind source assessment."""

from __future__ import annotations

from contextlib import contextmanager
from msplatform.io.manifest_records import guarded_input_records
import csv
import json
from pathlib import Path

import numpy as np


def _decode_recorded_axial_source(assessment_path: Path, state_path: Path) -> dict:
    """Decode original selected-alive axial data while the public holder is active."""
    assessment = json.loads(assessment_path.read_text(encoding="utf-8-sig"))
    if not isinstance(assessment, dict):
        raise ValueError(f"{assessment_path.name} must be a JSON object")
    if assessment.get("qualification") != "DETECTOR_BLIND_SOURCE_ONLY":
        raise ValueError("C2 requires a detector-blind C1 assessment")
    source_id = assessment.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("C1 source identifier is absent")
    sample = assessment.get("anchor", {}).get("time_series_sample_index")
    if type(sample) is not int or sample < 1:
        raise ValueError("archived sample must be explicit and positive")
    if not state_path.is_file():
        raise ValueError("C1 state table is unavailable")
    degree = assessment.get("selected_model", {}).get("degree")
    if type(degree) is not int or degree not in (1, 2):
        raise ValueError("C1 selected model degree is invalid")
    with state_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [
            row
            for row in csv.DictReader(handle)
            if int(row["sample_index"]) == sample and row["survival_status"].strip().lower() == "alive"
        ]
    if not rows:
        raise ValueError("C1 anchor has no alive axial source rows")
    identifiers = np.asarray([int(row["particle_id"]) for row in rows], dtype=np.int64)
    z = np.asarray([float(row["z_mm"]) for row in rows], dtype=float)
    vz = 1000.0 * np.asarray([float(row["vz_mm_per_us"]) for row in rows], dtype=float)
    if not np.isfinite(z).all() or not np.isfinite(vz).all():
        raise ValueError("C1 axial source contains non-finite values")
    salt = assessment.get("cohort", {}).get("salt")
    if not isinstance(salt, str) or not salt:
        raise ValueError("C1 cohort salt is absent")
    return {
        "source_id": source_id,
        "particle_ids": identifiers,
        "z_mm": z,
        "vz_m_per_s": vz,
        "degree": degree,
        "cohort_salt": salt,
    }


@contextmanager
def hold_recorded_axial_source(assessment_record, state_record):
    """Hold explicit old source bytes; return data, never current authorization.

    Original selected-alive axial projection is distinct from a complete six-state
    snapshot. Missing transverse states/species/clock are not synthesized here.
    """
    with guarded_input_records((assessment_record, state_record)):
        report = json.loads(Path(assessment_record["path"]).read_text(encoding="utf-8-sig"))
        if (
            type(report.get("schema_version")) is not int
            or report["schema_version"] != 1
            or report.get("role") != "oatof_paper1_c1_source_assessment"
            or report.get("state_table", {}).get("sha256", "").upper() != state_record["sha256"].upper()
        ):
            raise ValueError("archived axial assessment version, role or digest differs")
        value = _decode_recorded_axial_source(Path(assessment_record["path"]), Path(state_record["path"]))
        ids = value["particle_ids"]
        if (ids <= 0).any() or len(set(ids)) != len(ids):
            raise ValueError("archived axial IDs must be positive and unique")
        value.update(
            qualification="HISTORICAL_DATA_ONLY_UNAUTHENTICATED_WRITER",
            prospective_authority=False,
            assessment_record=assessment_record,
            state_record=state_record,
        )
        yield value
