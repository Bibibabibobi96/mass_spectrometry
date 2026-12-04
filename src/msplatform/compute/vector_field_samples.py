"""Compare explicitly selected field sample records and compose current products."""
from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    from msplatform.applications.vector_field_samples import compare_vector_sample_files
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
