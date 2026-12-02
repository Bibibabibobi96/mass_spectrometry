"""Compare explicitly selected field sample records and compose current products."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import pandas as pd

from msplatform.analysis.vector_comparison import compare_vector_field_samples
from msplatform.io.manifest_records import file_record
from msplatform.results.vector_field_comparison import write_vector_field_comparison
from msplatform.visualization.vector_field_samples import plot_vector_field_comparison


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("comsol", type=Path)
    parser.add_argument("simion", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--static-comparison-authority", type=Path)
    args = parser.parse_args()
    if args.static_comparison_authority is not None:
        c = pd.read_csv(args.comsol, float_precision="round_trip", dtype={"point_id": str}, keep_default_na=False)
        s = pd.read_csv(args.simion, float_precision="round_trip", dtype={"point_id": str}, keep_default_na=False)
    else:
        c = pd.read_csv(args.comsol, float_precision="round_trip")
        s = pd.read_csv(args.simion, float_precision="round_trip")
    if args.static_comparison_authority is not None:
        from msplatform.analysis.field_comparison import compare_static_field_samples, validate_static_comparison_authority
        from msplatform.contracts.rigid_transform import RigidTransform
        from msplatform.io.strict_json import load_json_object
        authority = load_json_object(args.static_comparison_authority)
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
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "static_field_comparison.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        print("STATIC_FIELD_COMPARISON=DESCRIPTIVE_ONLY")
        return
    merged, metrics = compare_vector_field_samples(c, s)
    if metrics["sample_contract"] == "static_point_id":
        display = metrics.pop("display")
        metrics["source_files"] = {"COMSOL": str(args.comsol.resolve()), "SIMION": str(args.simion.resolve())}
        metrics["display"] = display
    args.output.mkdir(parents=True, exist_ok=True)
    metrics["comparison_product"] = write_vector_field_comparison(args.output, merged,
        sample_contract=metrics["sample_contract"], source_records={
            "COMSOL": file_record(args.comsol.resolve()), "SIMION": file_record(args.simion.resolve())})
    (args.output / "accelerator_vector_field_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    plot_vector_field_comparison(merged, metrics, args.output / "accelerator_vector_field_comparison.png")
    print(f"VECTOR_FIELD_COMPARISON_STATUS={metrics['status']}")


if __name__ == "__main__":
    main()
