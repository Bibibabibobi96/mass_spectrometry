"""Encode an admitted reflectron response axis into the native Lua sampling stage."""
from __future__ import annotations
import math
from pathlib import Path
from msplatform.adapters.simion.model_types import NativeStagePlan
from msplatform.adapters.simion import native_plan_primitives
from msplatform.adapters.simion.lua_serialization import lua_value


def plan_axis_sampling(binding: dict, *, expected_grid, maximum_x_mm, sampling_directory: Path, exporter_resource: Path):
    """Keep the explicit original range, response order, paths and completion marker."""
    if (isinstance(maximum_x_mm, bool) or not isinstance(maximum_x_mm, (int, float))
            or not math.isfinite(maximum_x_mm) or maximum_x_mm < 0
            or maximum_x_mm > (expected_grid['nx'] - 1) * expected_grid['dx_mm']):
        raise ValueError("explicit sampling range must lie within the response grid")
    root, exporter = native_plan_primitives.native_ascii_path(sampling_directory), native_plan_primitives.native_ascii_path(exporter_resource)
    paths = [str(native_plan_primitives.native_ascii_path(Path(row['path']))) for row in binding['responses']]
    # The managed operation resolves this wire name in its private working directory.
    spec, output = root/'response_axis.lua', 'response_axis.csv'
    contents = 'return ' + lua_value(dict(responses=paths, output=str(output),
        maximum_x_mm=maximum_x_mm, grid=dict(expected_grid), symmetry=binding['symmetry'])) + '\n'
    operation = native_plan_primitives.operation('sample_reflectron_responses', 'prepare',
        ['lua', str(exporter), str(spec)], [str(output)], 'AXIS_BASIS_EXPORT=PASS')
    return NativeStagePlan({str(spec): contents}, (), (operation,), (str(output),))
