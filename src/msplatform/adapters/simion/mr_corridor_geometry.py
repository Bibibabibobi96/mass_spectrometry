"""Emit the native full-flight corridor GEM from the resolved MR-TOF geometry.

The corridor is not a hand-maintained copy of one of the five local patches.
Its box, mesh and electrode namespace are derived from the same resolved
contract used by the analyser PA.  The emitted geometry keeps the physical
electrode IDs; the stream runner remaps those IDs to the dense native family
namespace before creating ``pa#``/``pa0``.
"""
from __future__ import annotations

import re
from pathlib import Path
from collections.abc import Mapping

from msplatform.adapters.simion.native_corridor_plan import derive_native_corridor_plan
from msplatform.adapters.simion.mr_geometry import _number, _analyzer_geometry_lines, resolve_mr_geometry as resolve_geometry
from msplatform.contracts.machine_contracts import ModelContractError


def build_native_corridor_gem(contract: Mapping, source_path: Path, *, accelerator_geometry_authority, physical_electrode_voltages_v: Mapping[int, float] | None=None, physical_to_local_electrode_id: Mapping[int, int] | None=None) -> str:
    """Return a corridor GEM clipped by SIMION's derived PA envelope."""
    plan = derive_native_corridor_plan(contract, accelerator_geometry_authority=accelerator_geometry_authority)
    box = tuple(float(value) for value in plan["box_project_mm"])
    mesh = tuple(float(value) for value in plan["mesh_mm_per_gu"])
    surface_mode = str(plan["surface_mode"])
    shape = tuple(int(value) for value in plan["grid_shape"])
    if len(box) != 6 or len(mesh) != 3 or len(shape) != 3:
        raise ModelContractError("native corridor plan has an invalid box, mesh or shape")
    if any(value <= 0 for value in mesh) or any(value < 2 for value in shape):
        raise ModelContractError("native corridor mesh and shape must be positive")
    resolved = resolve_geometry(contract, accelerator_geometry_authority=accelerator_geometry_authority)
    mapping = plan["physical_to_local_electrode_id"]
    required = {str(identifier) for identifier in range(1, 21)}
    if set(mapping) != required:
        raise ModelContractError("corridor physical-to-local map must cover analyser IDs 1..20")
    # GEM is emitted in the physical namespace.  Remapping is a separate,
    # explicit step so the canonical geometry remains auditable and reusable.
    lines = [
        "; MR-TOF native full-flight corridor: generated from resolved canonical geometry.",
        "; Physical IDs 1..20 are retained here; the stream runner remaps them to local IDs 1..8/0.",
        f"; contract={source_path.resolve()}",
        f"; corridor_box_project_mm={','.join(_number(value) for value in box)}",
        f"; mesh_mm_per_gu={','.join(_number(value) for value in mesh)}",
        f"; grid_shape={','.join(str(value) for value in shape)}",
        f"pa_define({shape[0]},{shape[1]},{shape[2]},planar,x,electrostatic,,{_number(mesh[0])},{_number(mesh[1])},{_number(mesh[2])},surface={surface_mode})",
        f"locate({_number(0.0 if box[0] == 0.0 else -box[0])},{_number(-box[1])},{_number(-box[2])}) {{",
    ]
    if physical_electrode_voltages_v is not None and physical_to_local_electrode_id is not None:
        raise ModelContractError("corridor GEM accepts voltages or local IDs, not both")
    replacement_values: Mapping[int, float | int] | None = physical_electrode_voltages_v
    if physical_to_local_electrode_id is not None:
        if set(physical_to_local_electrode_id) != set(range(1, 21)):
            raise ModelContractError("corridor local-ID map must cover physical IDs 1..20")
        if any(type(value) is not int or not 0 <= value <= 8 for value in physical_to_local_electrode_id.values()):
            raise ModelContractError("corridor local electrode IDs must be integers in 0..8")
        replacement_values = physical_to_local_electrode_id
    geometry_lines = _analyzer_geometry_lines(resolved)
    if replacement_values is not None:
        unknown = set(replacement_values) - set(range(1, 21))
        if unknown:
            raise ModelContractError(
                f"corridor replacement values contain unknown physical IDs: {sorted(unknown)}"
            )

        def replace_voltage(line: str) -> str:
            match = re.match(r"^(\s*)e\((\d+)\)(.*)$", line)
            if match is None:
                return line
            identifier = int(match.group(2))
            voltage = float(replacement_values.get(identifier, 0.0))
            if voltage != voltage or abs(voltage) == float("inf"):
                raise ModelContractError("corridor response voltage must be finite")
            return f"{match.group(1)}e({_number(voltage)}){match.group(3)}"

        geometry_lines = [replace_voltage(line) for line in geometry_lines]
    lines.extend(geometry_lines)
    lines.extend(("}", ""))
    return "\n".join(lines)
