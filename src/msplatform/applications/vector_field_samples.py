"""Compose one comparison of explicit exported field tables using shared science and products."""
from __future__ import annotations

import json
from pathlib import Path
import pandas as pd

from msplatform.analysis.vector_comparison import compare_vector_field_samples
from msplatform.io.manifest_records import file_record
from msplatform.results.vector_field_comparison import write_vector_field_comparison
from msplatform.visualization.vector_field_samples import plot_vector_field_comparison


def compare_vector_sample_files(comsol: Path, simion: Path, *, output: Path, authority_path: Path | None = None) -> dict:
    if authority_path is not None:
        c = pd.read_csv(comsol, float_precision="round_trip", dtype={"point_id": str}, keep_default_na=False)
        s = pd.read_csv(simion, float_precision="round_trip", dtype={"point_id": str}, keep_default_na=False)
    else:
        c = pd.read_csv(comsol, float_precision="round_trip")
        s = pd.read_csv(simion, float_precision="round_trip")
    if authority_path is not None:
        from msplatform.analysis.field_comparison import compare_static_field_samples, validate_static_comparison_authority
        from msplatform.contracts.rigid_transform import RigidTransform
        from msplatform.io.strict_json import load_json_object
        authority = load_json_object(authority_path)
        validate_static_comparison_authority(authority)
        if any({"particle_id", "time_us"}.issubset(frame.columns) for frame in (c, s)):
            raise ValueError("static comparison rejects trajectory sample keys")
        frames = []
        for label, data in (("reference", c), ("candidate", s)):
            value = data.copy()
            statuses = authority[label]["status_by_point_id"]
            value["status"] = [statuses[str(point)] for point in value["point_id"]]
            frames.append(value)
        result = compare_static_field_samples(
            *frames, reference_metadata=authority["reference"]["metadata"],
            candidate_metadata=authority["candidate"]["metadata"],
            reference_transform=RigidTransform.from_contract(authority["reference"]["transform"]),
            candidate_transform=RigidTransform.from_contract(authority["candidate"]["transform"]),
            coordinate_tolerance_mm=authority["coordinate_tolerance_mm"])
        result = {"schema_version": 1, **result}
        output.mkdir(parents=True, exist_ok=True)
        (output / "static_field_comparison.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print("STATIC_FIELD_COMPARISON=DESCRIPTIVE_ONLY")
        return result
    merged, metrics = compare_vector_field_samples(c, s)
    if metrics["sample_contract"] == "static_point_id":
        display = metrics.pop("display")
        metrics["source_files"] = {"COMSOL": str(comsol.resolve()), "SIMION": str(simion.resolve())}
        metrics["display"] = display
    output.mkdir(parents=True, exist_ok=True)
    metrics["comparison_product"] = write_vector_field_comparison(output, merged,
        sample_contract=metrics["sample_contract"], source_records={
            "COMSOL": file_record(comsol.resolve()), "SIMION": file_record(simion.resolve())})
    (output / "accelerator_vector_field_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    plot_vector_field_comparison(merged, metrics, output / "accelerator_vector_field_comparison.png")
    print(f"VECTOR_FIELD_COMPARISON_STATUS={metrics['status']}")

    return metrics
