"""Compose one comparison of explicit exported field tables using shared science and products."""
from __future__ import annotations

import json
from pathlib import Path
import pandas as pd

from msplatform.analysis.vector_comparison import compare_vector_field_samples
from msplatform.io.manifest_records import file_record
from msplatform.results.vector_field_comparison import write_vector_field_comparison
from msplatform.visualization.vector_field_samples import plot_vector_field_comparison


def _read_vector_sample_file(path: Path, *, sampler: str, representation: str, use_string_ids: bool) -> pd.DataFrame:
    if representation == "parquet":
        from msplatform.io.paired_field_samples import read_paired_field_samples

        return read_paired_field_samples(path, sampler=sampler)
    if representation != "csv":
        raise ValueError(f"Unsupported {sampler} field sample representation: {representation}")
    options = {"dtype": {"point_id": str}, "keep_default_na": False} if use_string_ids else {}
    return pd.read_csv(path, float_precision="round_trip", **options)


def compare_vector_sample_files(comsol: Path, simion: Path, *, output: Path, authority_path: Path | None = None,
                                comsol_format: str = "csv", simion_format: str = "csv") -> dict:
    c = _read_vector_sample_file(comsol, sampler="comsol", representation=comsol_format,
                                 use_string_ids=authority_path is not None)
    s = _read_vector_sample_file(simion, sampler="simion", representation=simion_format,
                                 use_string_ids=authority_path is not None)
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


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("comsol", type=Path)
    parser.add_argument("simion", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--static-comparison-authority", type=Path)
    parser.add_argument("--comsol-format", choices=("csv", "parquet"), default="csv")
    parser.add_argument("--simion-format", choices=("csv", "parquet"), default="csv")
    args = parser.parse_args()
    compare_vector_sample_files(args.comsol, args.simion, output=args.output, authority_path=args.static_comparison_authority,
                                comsol_format=args.comsol_format, simion_format=args.simion_format)


if __name__ == "__main__":
    main()
