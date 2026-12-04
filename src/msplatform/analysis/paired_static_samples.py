"""Validate one paired static common-point sample set."""

from pathlib import Path

import pandas as pd

from msplatform.analysis.field_comparison import merge_complete_samples
from msplatform.analysis.vector_comparison import _require_static_samples
from msplatform.io.paired_field_samples import POINTS, read_paired_field_samples, read_paired_native_wire, read_planned_field_points


def validate_samples(plan: dict, path: Path, *, representation: str = "csv") -> pd.DataFrame:
    """Compare explicit current or historical samples to the planned common points."""
    if representation == "parquet":
        actual = read_paired_field_samples(path, sampler="comsol", coordinate_frame=plan["coordinate_frame"])
    elif representation == "csv":
        actual = read_paired_native_wire(path, samples=True)
    else:
        raise ValueError("paired COMSOL sample representation differs")
    expected = read_planned_field_points(plan, Path(plan["sample_points"]["path"]))
    validate_common_points(expected, actual)
    return actual


def validate_native_wire_samples(points_path: Path, samples_path: Path) -> pd.DataFrame:
    """Read explicit private wire and validate the complete point inventory."""
    expected = read_paired_native_wire(points_path, samples=False)
    actual = read_paired_native_wire(samples_path, samples=True)
    validate_common_points(expected, actual)
    return actual


def validate_common_points(expected: pd.DataFrame, actual: pd.DataFrame) -> None:
    _require_static_samples(actual, 'native')
    columns = list(POINTS)
    merge_complete_samples(expected[columns], actual[columns], keys=columns,
                           left_label='prepared', right_label='native')
