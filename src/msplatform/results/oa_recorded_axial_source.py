"""Read the axial state selected by a recorded detector-blind source assessment."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np


def read_recorded_axial_source(assessment_path: Path) -> dict:
    """Decode the declared alive sample without interpreting detector outcomes.

    This is the existing recorded-assessment contract: it provides no file
    digest or writer-stop proof. Callers must acquire appropriate source
    identity and hold their source guard when such evidence is required.
    """
    assessment = json.loads(assessment_path.read_text(encoding="utf-8-sig"))
    if not isinstance(assessment, dict):
        raise ValueError(f"{assessment_path.name} must be a JSON object")
    if assessment.get("qualification") != "DETECTOR_BLIND_SOURCE_ONLY":
        raise ValueError("C2 requires a detector-blind C1 assessment")
    source_id = assessment.get("source_id")
    if not isinstance(source_id, str) or not source_id:
        raise ValueError("C1 source identifier is absent")
    sample = assessment.get("anchor", {}).get("time_series_sample_index")
    state_path = Path(assessment.get("state_table", {}).get("path", ""))
    if not state_path.is_file():
        raise ValueError("C1 state table is unavailable")
    degree = assessment.get("selected_model", {}).get("degree")
    if degree not in (1, 2):
        raise ValueError("C1 selected model degree is invalid")
    with state_path.open(encoding="utf-8-sig", newline="") as handle:
        rows = [row for row in csv.DictReader(handle)
                if int(row["sample_index"]) == sample
                and row["survival_status"].strip().lower() == "alive"]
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
    return {"source_id": source_id, "particle_ids": identifiers, "z_mm": z,
            "vz_m_per_s": vz, "degree": degree, "cohort_salt": salt}
