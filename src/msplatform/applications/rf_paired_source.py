"""Generate and authenticate paired RF interface source artifacts."""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from msplatform.components.rf_multipole.interface_particle_source import (
    BUNDLE_ROLE, BUNDLE_VERSION, POINT_IDS, load_interface_point_specs,
)
from msplatform.components.rf_multipole.paired_particle_source_bundle import (
    generate_bundle, validate_bundle,
)

def generate_interface_bundle(
    source_family_path: Path,
    distribution_path: Path,
    resolved_path: Path,
    output_dir: Path,
    *,
    policy_path: Path,
    seed: int | None = None,
    particle_counts: Sequence[int] | None = None,
) -> dict[str, Any]:
    point_specs = load_interface_point_specs(source_family_path)
    return generate_bundle(
        source_family_path,
        distribution_path,
        resolved_path,
        output_dir,
        policy_path=policy_path,
        point_ids=POINT_IDS,
        point_specs=point_specs,
        bundle_role=BUNDLE_ROLE,
        bundle_version=BUNDLE_VERSION,
        seed=seed,
        particle_counts=particle_counts,
    )


def validate_interface_bundle(
    metadata_path: Path,
    source_family_path: Path,
    distribution_path: Path,
    resolved_path: Path,
    *,
    policy_path: Path,
) -> dict[str, Any]:
    point_specs = load_interface_point_specs(source_family_path)
    return validate_bundle(
        metadata_path,
        source_family_path,
        distribution_path,
        resolved_path,
        policy_path=policy_path,
        point_ids=POINT_IDS,
        point_specs=point_specs,
        bundle_role=BUNDLE_ROLE,
        bundle_version=BUNDLE_VERSION,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--particle-count-policy", type=Path, required=True)
    parser.add_argument("--source-family", type=Path, required=True)
    parser.add_argument("--distribution", type=Path, required=True)
    parser.add_argument("--resolved-design", type=Path, required=True)
    parser.add_argument("--seed", type=int)
    parser.add_argument(
        "--particle-count", type=int, action="append",
        help="Generate this positive-N paired source size; repeat for prefixes.",
    )
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--bundle-output-dir", type=Path)
    action.add_argument("--validate-bundle", type=Path)
    args = parser.parse_args()
    if args.validate_bundle is not None:
        if args.seed is not None:
            raise ValueError("bundle validation does not accept --seed")
        validate_interface_bundle(
            args.validate_bundle,
            args.source_family,
            args.distribution,
            args.resolved_design,
            policy_path=args.particle_count_policy,
        )
        print("STATUS=PASS BUNDLE_VALIDATION=true")
        return
    metadata = generate_interface_bundle(
        args.source_family,
        args.distribution,
        args.resolved_design,
        args.bundle_output_dir,
        policy_path=args.particle_count_policy,
        seed=args.seed,
        particle_counts=args.particle_count,
    )
    print(
        "STATUS=PASS "
        f"PARTICLES={metadata['policy']['statistical_count']} "
        f"SAMPLE_FAMILY_SHA256={metadata['sample_family_sha256']}"
    )


if __name__ == "__main__":
    main()
