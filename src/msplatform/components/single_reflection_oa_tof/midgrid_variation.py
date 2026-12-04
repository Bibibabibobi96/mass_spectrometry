"""Validate the existing OA midgrid variation against its physical envelope."""
from typing import Any
from msplatform.contracts.machine_contracts import validate_schema


def validate_midgrid_axes(
    document: dict[str, Any],
    authorities: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    validate_schema(authorities["design_variable_catalog"], "design_variable_catalog.schema.json")
    axes = document["allowed_variation_axes"]
    axis_ids = [item["axis_id"] for item in axes]
    variable_ids = [item["variable_id"] for item in axes]
    if len(axis_ids) != len(set(axis_ids)) or len(variable_ids) != len(set(variable_ids)):
        raise ValueError("point table variation axes must have unique axis and variable IDs")
    if set(variable_ids) - {"reflectron_midgrid_voltage"}:
        raise ValueError("original two-zone structural evaluation supports only reflectron_midgrid_voltage")
    catalog = {
        item["variable_id"]: item
        for item in authorities["design_variable_catalog"]["variables"]
    }
    envelope_limits = {
        item["variable_id"]: item
        for item in authorities["optimization_envelope"]["design_variable_limits"]
    }
    result: dict[str, dict[str, Any]] = {}
    for axis in axes:
        definition = catalog.get(axis["variable_id"])
        if (
            definition is None
            or definition.get("compile_status") != "compiler_governed"
            or definition.get("unit") != axis["unit"]
        ):
            raise ValueError(f"point table axis is not compiler-governed: {axis['axis_id']}")
        limit = envelope_limits.get(axis["variable_id"])
        if (
            limit is None
            or limit["unit"] != axis["unit"]
            or limit["minimum"] > limit["reference_value"]
            or limit["reference_value"] > limit["maximum"]
            or limit["minimum"] < definition["minimum"]
            or limit["maximum"] > definition["maximum"]
        ):
            raise ValueError(
                f"point table axis lacks a valid narrow optimization envelope: {axis['axis_id']}"
            )
        result[axis["axis_id"]] = {
            **axis,
            "definition": definition,
            "envelope": limit,
        }
    return result
