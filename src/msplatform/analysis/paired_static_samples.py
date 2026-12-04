"""Validate one paired static common-point sample set."""

from pathlib import Path

import pandas as pd

from msplatform.analysis.field_comparison import merge_complete_samples
from msplatform.analysis.vector_comparison import _require_static_samples
from msplatform.io.paired_field_samples import POINTS, read_paired_native_wire


def validate_samples(plan: dict, path: Path) -> None:
    """Validate only an explicitly selected legacy/native CSV sample set."""
    actual = pd.read_csv(path, float_precision='round_trip')
    expected = pd.read_csv(plan['sample_points']['path'], float_precision='round_trip')
    validate_common_points(expected, actual)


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
