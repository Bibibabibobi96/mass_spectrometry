"""Compile admitted scalar binding data to SIMION Lua and composition plans.

This transport adapter keeps exact wire formatting and generator identities;
it does not load source binding descriptors or authorize a field source.
"""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.resources import native_resource_path as simion_native_resource_path


def _lua_vector(values: list[float]) -> str:
    return "{ " + ", ".join(f"{value:.17g}" for value in values) + " }"


def _scalar_field_lua_fields(binding: dict[str, Any]) -> str:
    """Serialize one resolved scalar field without losing its numerical grid."""
    grid = binding["grid"]
    if binding.get("mode") == "native_static_pa":
        return (f"mode = 'native_static_pa', scalar_pa = {json.dumps(binding['sources']['scalar_pa'])}, "
                f"origin_mm = {_lua_vector(grid['origin_mm'])}, pitch_mm = {_lua_vector(grid['pitch_mm'])}, "
                f"dimensions = {_lua_vector(grid['dimensions'])}, symmetry = 'x'"
                + (", consumer_view = 'x_symmetry_plane'" if binding.get("consumer_view") else ""))
    sheets = "{ " + ", ".join(
        "{ " + ", ".join(f"{key} = {sheet[key]}" for key in
                         ("component_electrode_id", "i_min", "i_max", "j_min", "j_max", "k")) + " }"
        for sheet in binding["ideal_sheet_projection"]
    ) + " }"
    fields = (
        f"scalar_pa = {json.dumps(binding['sources']['scalar_pa'], ensure_ascii=False)}, "
        f"valid_pa = {json.dumps(binding['sources']['valid_pa'], ensure_ascii=False)}, "
        f"origin_mm = {_lua_vector(grid['origin_mm'])}, "
        f"pitch_mm = {_lua_vector(grid['pitch_mm'])}, ideal_sheet_projection = {sheets}"
    )
    if "response_terms" in binding:
        fields += ", response_terms = { " + ", ".join(
            "{ coefficient = " + f"{term['coefficient']:.17g}, "
            + _scalar_field_lua_fields(term["binding"]) + ", refinement_windows = "
            + _scalar_refinement_windows_lua(term["binding"].get("refinement_windows", [])) + " }"
            for term in binding["response_terms"]
        ) + " }"
    return fields


def _scalar_refinement_windows_lua(windows: list[dict[str, Any]]) -> str:
    """Preserve ordered takeover boxes and each field's actual assets in Lua."""
    return "{ " + ", ".join(
        "{ " + f"name = {json.dumps(window['name'], ensure_ascii=False)}, "
        + "active_box_mm = { " + ", ".join(_lua_vector(axis) for axis in window["active_box_mm"])
        + " }, " + _scalar_field_lua_fields(window) + " }" for window in windows
    ) + " }"


def compile_sampling_request(binding_a: dict[str, Any], binding_b: dict[str, Any],
                             samples_csv: Path, output_csv: Path) -> str:
    """Compile caller-coordinate samples and two resolved bindings to read-only Lua.

    Samples use the common name,x_mm,y_mm,z_mm protocol; no fields are loaded here.
    The caller owns physical equivalence and acceptance limits for the comparison.
    """
    samples, names = [], set()
    with samples_csv.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != ["name", "x_mm", "y_mm", "z_mm"]:
            raise ValueError("sample CSV header must be name,x_mm,y_mm,z_mm")
        for row in reader:
            name = row["name"]
            if not name or name in names or any(c in name for c in ',"\r\n') or None in row:
                raise ValueError("sample names must be unique nonempty unquoted CSV identifiers")
            xyz = [float(row[axis]) for axis in ("x_mm", "y_mm", "z_mm")]
            if not all(math.isfinite(value) for value in xyz):
                raise ValueError("sample coordinates must be finite mm values")
            samples.append("{ name = " + json.dumps(name, ensure_ascii=False)
                           + ", position_mm = " + _lua_vector(xyz) + " }")
            names.add(name)
    if not samples:
        raise ValueError("sample CSV contains no samples")
    fields = ["{ " + _scalar_field_lua_fields(binding) + ", refinement_windows = "
              + _scalar_refinement_windows_lua(binding.get("refinement_windows", [])) + " }"
              for binding in (binding_a, binding_b)]
    adapter = simion_native_resource_path("scalar_field_adapter.lua")
    return ("return { schema_version = 1, adapter = " + json.dumps(adapter.as_posix())
            + ", output_csv = " + json.dumps(output_csv.resolve().as_posix())
            + ", a = " + fields[0] + ", b = " + fields[1]
            + ", samples = { " + ", ".join(samples) + " } }\n")


def compile_composition_plan(binding: dict[str, Any], source: Path, output_directory: Path,
                             *, _checking_sealed_outputs: bool = False) -> dict[str, Any]:
    """Plan the public standalone composer; never open, copy or hash PA payloads."""
    from msplatform.backends.simion.operating_pa_cache import file_content_identity

    terms = binding.get("response_terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 5:
        raise ValueError("composition requires baseline and one to four resolved response axes")
    composer = simion_native_resource_path("compose_standalone_pa.lua")
    return _compile_composition_plan(
        binding, source, output_directory, composer_path=str(composer),
        implementation_sha256=str(file_content_identity(composer)["sha256"]),
        _checking_sealed_outputs=_checking_sealed_outputs,
    )


def _compile_composition_plan(binding: dict[str, Any], source: Path, output_directory: Path,
                              *, composer_path: str, implementation_sha256: str,
                              _checking_sealed_outputs: bool = False) -> dict[str, Any]:
    """Assemble one plan from explicit generator provenance; never open the generator."""
    from msplatform.backends.simion.operating_pa_cache import (
        content_identity_from_verified_record, file_content_identity,
        operating_pa_group_identity, LINEAR_BASIS_ALGORITHM_ID, LINEAR_BASIS_ALGORITHM_FORMAT_VERSION,
    )
    terms = binding.get("response_terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 5:
        raise ValueError("composition requires baseline and one to four resolved response axes")
    groups = [[term["binding"], *term["binding"].get("refinement_windows", [])] for term in terms]
    if len({len(group) for group in groups}) != 1:
        raise ValueError("composition window counts differ")
    members, commands = [], []
    for index, levels in enumerate(zip(*groups, strict=True)):
        name = "field_v.pa" if index == 0 else f"window-{index:03d}_v.pa"
        output = output_directory.resolve() / name
        paths = [Path(level["sources"]["scalar_pa"]).resolve() for level in levels]
        if output in paths or (output.exists() and not _checking_sealed_outputs):
            raise ValueError("composition output must be new and cannot overwrite an input")
        contents = [content_identity_from_verified_record(
            {key: level["records"]["scalar_pa"][key] for key in ("bytes", "sha256")}, path=path)
            for level, path in zip(levels, paths, strict=True)]
        coefficients = [float(term["coefficient"]) for term in terms]
        # Public composer starts with A; these are whole-point scale factors,
        # not unit-voltage electrode responses or linear trajectory predictions.
        coefficients[0] -= 1.0
        responses = [{"coordinate": f"whole_point_{n}_scale", "content": content,
                      "basis_normalization_v": 1.0, "applied_voltage_delta_v": coefficient}
                     for n, content, coefficient in zip(("A_correction", "B", "C", "D", "E")[:len(terms)], contents, coefficients, strict=True)]
        members.append(dict(output_name=name, base_pa=contents[0], responses=responses,
                            target_voltage_vector_v=binding["authority"]["analyzer_electrode_voltages_v"]))
        commands.append(dict(name=levels[0].get("name", "base"), output_name=name,
            expected_bytes=contents[0]["bytes"],
            support=dict(grid={key: levels[0]["grid"][key] for key in ("origin_mm", "pitch_mm", "dimensions")},
                         active_box_mm=levels[0].get("active_box_mm"),
                         ideal_sheet_projection=levels[0]["ideal_sheet_projection"],
                         valid_mask={key: levels[0]["records"]["valid_pa"][key] for key in ("bytes", "sha256")}),
            argv=[composer_path, str(paths[0]), str(output),
                  *[f"{path},{coefficient:.17g}" for path, coefficient in zip(paths, coefficients, strict=True)]]))
    return dict(schema_version=1, role="mrtof_fixed_scalar_composition_plan",
                response_binding=str(source.resolve()), source_identity=file_content_identity(source),
                output_directory=str(output_directory.resolve()), commands=commands,
                operating_pa_identity=operating_pa_group_identity(
                    members, algorithm_id=LINEAR_BASIS_ALGORITHM_ID,
                    algorithm_format_version=LINEAR_BASIS_ALGORITHM_FORMAT_VERSION,
                    implementation_sha256=implementation_sha256, pa_format_version=2020),
                authority=binding["authority"], response_weight_l1_norm=binding["response_weight_l1_norm"],
                qualification="exploratory_materialization_only__no_direct_field_or_gui_qualification")
