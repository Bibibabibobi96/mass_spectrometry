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
from msplatform.adapters.simion import lua_serialization as _lua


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
                           + ", position_mm = " + _lua._lua_vector(xyz) + " }")
            names.add(name)
    if not samples:
        raise ValueError("sample CSV contains no samples")
    fields = ["{ " + _lua._scalar_field_lua_fields(binding) + ", refinement_windows = "
              + _lua._scalar_refinement_windows_lua(binding.get("refinement_windows", [])) + " }"
              for binding in (binding_a, binding_b)]
    adapter = simion_native_resource_path("scalar_field_adapter.lua")
    return ("return { schema_version = 1, adapter = " + json.dumps(adapter.as_posix())
            + ", output_csv = " + json.dumps(output_csv.resolve().as_posix())
            + ", a = " + fields[0] + ", b = " + fields[1]
            + ", samples = { " + ", ".join(samples) + " } }\n")


def compile_composition_plan(binding: dict[str, Any], source: Path, output_directory: Path,
                             *, _checking_sealed_outputs: bool = False) -> dict[str, Any]:
    """Plan the public standalone composer; never open, copy or hash PA payloads."""
    from msplatform.adapters.simion.pa_identity import file_content_identity

    terms = binding.get("response_terms")
    if not isinstance(terms, list) or not 2 <= len(terms) <= 5:
        raise ValueError("composition requires baseline and one to four resolved response axes")
    composer = simion_native_resource_path("compose_standalone_pa.lua")
    return _compile_composition_plan(
        binding, source, output_directory, composer_path=str(composer),
        implementation_sha256=str(file_content_identity(composer)["sha256"]),
        _checking_sealed_outputs=_checking_sealed_outputs,
    )


def validate_sealed_composition_plan(binding: dict[str, Any], source: Path, plan: dict[str, Any],
                                     run_directory: Path) -> tuple[dict[str, Any], list[Path]]:
    """Validate a sealed composer's original identity and all published output commands."""
    from msplatform.adapters.simion.pa_identity import canonical_operating_pa_identity

    identity = canonical_operating_pa_identity(plan.get("operating_pa_identity"))
    commands = plan.get("commands")
    if not isinstance(commands, list) or not commands:
        raise ValueError("sealed composition commands must be a nonempty list")
    generator_paths = []
    for command in commands:
        argv = command.get("argv") if isinstance(command, dict) else None
        if (not isinstance(argv, list) or len(argv) < 3
                or any(not isinstance(value, str) for value in argv) or not argv[0].strip()):
            raise ValueError("sealed composition command argv is invalid")
        generator_paths.append(argv[0])
    if any(path != generator_paths[0] for path in generator_paths):
        raise ValueError("sealed composition generator locations differ")
    expected = _compile_composition_plan(
        binding, source, Path(plan["output_directory"]), composer_path=generator_paths[0],
        implementation_sha256=identity["synthesis"]["implementation_sha256"],
        _checking_sealed_outputs=True,
    )
    for key in ("schema_version", "role", "response_binding", "source_identity",
                "authority", "response_weight_l1_norm", "qualification"):
        if plan.get(key) != expected[key]:
            raise ValueError(f"sealed composition plan source or identity differs: {key}")
    if identity != expected["operating_pa_identity"]:
        raise ValueError("sealed composition scientific operating identity differs")
    if len(commands) != len(expected["commands"]):
        raise ValueError("sealed composition level count differs")
    outputs = []
    for actual, wanted in zip(commands, expected["commands"], strict=True):
        output = Path(plan["output_directory"]) / wanted["output_name"]
        if not output.resolve().is_relative_to(run_directory.resolve()):
            raise ValueError("composition output must belong to its successful run")
        if any(actual.get(key) != wanted[key] for key in ("name", "output_name", "expected_bytes", "support")):
            raise ValueError("sealed composition output metadata differs")
        argv = list(wanted["argv"]); argv[2] = str(output.resolve())
        if actual.get("argv") != argv:
            raise ValueError("sealed composer command differs")
        outputs.append(output)
    return identity, outputs


def _compile_composition_plan(binding: dict[str, Any], source: Path, output_directory: Path,
                              *, composer_path: str, implementation_sha256: str,
                              _checking_sealed_outputs: bool = False) -> dict[str, Any]:
    """Assemble one plan from explicit generator provenance; never open the generator."""
    from msplatform.adapters.simion.pa_identity import (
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
