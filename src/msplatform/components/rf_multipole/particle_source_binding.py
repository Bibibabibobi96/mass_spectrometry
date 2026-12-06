"""Validate and resolve one consumed source from a governed paired bundle."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256 as sha256
from msplatform.components.rf_multipole.paired_particle_source_bundle import (
    load_declared_bundle_specification,
    validate_bundle,
)


def resolve_binding(
    metadata_path: Path,
    source_family_path: Path,
    distribution_path: Path,
    resolved_design_path: Path,
    operating_point_id: str,
    particle_count: int,
    consumed_representation: str,
    expected_consumed_path: Path,
    *,
    policy_path: Path,
) -> dict[str, Any]:
    bundle_specification = load_declared_bundle_specification(
        metadata_path,
        source_family_path,
    )
    metadata = validate_bundle(
        metadata_path,
        source_family_path,
        distribution_path,
        resolved_design_path,
        policy_path=policy_path,
        **bundle_specification,
    )
    if consumed_representation not in {"ion11", "canonical10"}:
        raise ValueError("consumed representation must be ion11 or canonical10")
    entries: dict[str, dict[str, Any]] = {}
    for entry in metadata["artifacts"]:
        if (
            entry["operating_point_id"] == operating_point_id
            and int(entry["particle_count"]) == particle_count
        ):
            entries[entry["representation"]] = entry
    if set(entries) != {"ion11", "canonical10"}:
        raise ValueError("paired source bundle lacks the requested representation pair")
    root = metadata_path.resolve().parent
    paths = {
        representation: (root / entry["relative_path"]).resolve()
        for representation, entry in entries.items()
    }
    consumed_path = paths[consumed_representation]
    if consumed_path != expected_consumed_path.resolve():
        raise ValueError("consumed particle table differs from its bundle artifact")
    canonical_entry = entries["canonical10"]
    return {
        "schema_version": 2,
        "role": "rf_quadrupole_paired_particle_source_binding",
        "canonical_table_format": metadata["canonical_table_format"],
        "canonical_states_sha256": canonical_entry["canonical_states_sha256"],
        "ordered_particle_ids_sha256": canonical_entry["ordered_particle_ids_sha256"],
        "bundle_metadata_path": str(metadata_path.resolve()),
        "bundle_metadata_sha256": sha256(metadata_path),
        "source_sample_family_sha256": metadata["sample_family_sha256"],
        "source_family_sha256": metadata["inputs"]["source_family_sha256"],
        "distribution_sha256": metadata["inputs"]["distribution_sha256"],
        "latent_sha256": metadata["latent_sha256"],
        "coordinate_mapping_version": metadata["coordinate_mapping_version"],
        "representation_equivalence": "PASS",
        "operating_point_id": operating_point_id,
        "particle_count": particle_count,
        "representation": consumed_representation,
        "consumed_path": str(consumed_path),
        "consumed_sha256": entries[consumed_representation]["sha256"],
        "ion11_path": str(paths["ion11"]),
        "ion11_sha256": entries["ion11"]["sha256"],
        "canonical10_path": str(paths["canonical10"]),
        "canonical10_sha256": entries["canonical10"]["sha256"],
        "n1000_parent": entries[consumed_representation]["n1000_parent"],
        "ion11_n1000_parent": entries["ion11"]["n1000_parent"],
        "canonical10_n1000_parent": entries["canonical10"]["n1000_parent"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--particle-count-policy", required=True, type=Path)
    parser.add_argument("--bundle-metadata", required=True, type=Path)
    parser.add_argument("--source-family", required=True, type=Path)
    parser.add_argument("--distribution", required=True, type=Path)
    parser.add_argument("--resolved-design", required=True, type=Path)
    parser.add_argument("--operating-point", required=True)
    parser.add_argument("--particle-count", required=True, type=int)
    parser.add_argument(
        "--consumed-representation",
        required=True,
        choices=("ion11", "canonical10"),
    )
    parser.add_argument("--expected-consumed", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = resolve_binding(
        args.bundle_metadata,
        args.source_family,
        args.distribution,
        args.resolved_design,
        args.operating_point,
        args.particle_count,
        args.consumed_representation,
        args.expected_consumed,
        policy_path=args.particle_count_policy,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(
        "RFQUAD_PAIRED_SOURCE_BINDING=PASS "
        f"POINT={result['operating_point_id']} N={result['particle_count']} "
        f"REPRESENTATION={result['representation']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
