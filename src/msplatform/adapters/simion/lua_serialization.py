"""Serialize frozen scientific values into data-only Lua companions."""
from typing import Any
import json
import math
import re


def lua_literal(value: Any) -> str:
    """Serialize frozen JSON values into a data-only Lua companion."""
    if isinstance(value, dict):
        return "{" + ",".join("[" + json.dumps(k) + "]=" + lua_literal(v) for k, v in value.items()) + "}"
    if isinstance(value, list):
        return "{" + ",".join(map(lua_literal, value)) + "}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "nil"
    return json.dumps(value, allow_nan=False)


def _lua_vector(values: list[float]) -> str:
    return "{ " + ", ".join(f"{value:.17g}" for value in values) + " }"


def managed_scalar_groups(binding: dict[str, Any]) -> list[tuple[float | None, tuple[dict[str, Any], ...]]]:
    """Project the authoritative resolved term/window order; never read native files."""
    from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

    terms = binding.get("response_terms")
    if terms is None:
        declared = [(None, binding)]
    else:
        if not isinstance(terms, list) or not 2 <= len(terms) <= 5:
            raise ValueError("Managed scalar affine projection requires two to five resolved terms")
        declared = []
        for term in terms:
            component, coefficient = term["binding"], term["coefficient"]
            if (type(coefficient) not in (int, float) or not math.isfinite(coefficient)
                    or "response_terms" in component):
                raise ValueError("Managed scalar affine term is nested or has an invalid coefficient")
            declared.append((float(coefficient), component))
    groups = []
    shared_support = None
    for coefficient, component in declared:
        levels = (component, *component.get("refinement_windows", []))
        names = [window.get("name") for window in levels[1:]]
        if (any(not isinstance(name, str) or not name.strip() for name in names)
                or len(set(names)) != len(names)):
            raise ValueError("Managed scalar window names must be nonempty and unique")
        for level in levels:
            if (level.get("scalar_grid_format") != CARTESIAN_SCALAR_GRID_FORMAT
                    or level.get("scalar_grid_role") != "filled"):
                raise ValueError("Managed scalar groups must use canonical filled HDF5 throughout")
        support = [(level.get("name"), level.get("active_box_mm"), level["mask_sha256"])
                   for level in levels]
        if shared_support is not None and support != shared_support:
            raise ValueError("Managed scalar groups differ in ordered window or mask support")
        shared_support = support
        groups.append((coefficient, levels))
    if sum(len(levels) for _, levels in groups) > 1000:
        raise ValueError("Too many managed private scalar slots")
    return groups


def managed_scalar_slots(groups) -> list[dict[str, Any]]:
    """Stable content-only slots shared by the private writer and sealed Lua trial."""
    slots = []
    for term_index, (coefficient, levels) in enumerate(groups):
        for level_index, level in enumerate(levels):
            slots.append(dict(index=len(slots), term_index=term_index, level_index=level_index,
                              coefficient=coefficient, source_sha256=level["records"]["scalar_grid"]["sha256"],
                              mask_sha256=level["mask_sha256"]))
    return slots


def _scalar_field_lua_fields(binding: dict[str, Any], *, private_scalar_level: int | None = None) -> str:
    """Serialize one resolved scalar field without losing its numerical grid."""
    grid = binding["grid"]
    if binding.get("mode") == "native_static_pa":
        if private_scalar_level is not None:
            raise ValueError("Native PA cannot use a managed OA–MR private scalar level")
        voltages = binding.get("fast_adjust_voltages_v")
        boundary = binding.get("fast_adjust_boundary_record")
        native_adjust = ""
        if boundary is not None and voltages is None:
            raise ValueError("native boundary reference requires Fast Adjust voltages")
        if voltages is not None:
            if (not isinstance(voltages, list) or not 1 <= len(voltages) <= 127
                    or any(type(value) not in (int, float) or not math.isfinite(value) for value in voltages)
                    or not binding["sources"]["scalar_pa"].lower().endswith(".pa0")):
                raise ValueError("native in-memory Fast Adjust requires a PA0 and finite ordered voltages")
            native_adjust = ", fast_adjust_voltages_v = " + _lua_vector(voltages)
            if boundary is not None:
                from msplatform.io.manifest_records import validate_file_record

                path = validate_file_record(boundary, "native boundary reference")["path"]
                if not str(path).lower().endswith(".pa"):
                    raise ValueError("native boundary reference requires a standalone physical PA")
                native_adjust += ", fast_adjust_boundary_pa = " + json.dumps(str(path))
        return (f"mode = 'native_static_pa', scalar_pa = {json.dumps(binding['sources']['scalar_pa'])}, "
                f"origin_mm = {_lua_vector(grid['origin_mm'])}, pitch_mm = {_lua_vector(grid['pitch_mm'])}, "
                f"dimensions = {_lua_vector(grid['dimensions'])}, symmetry = 'x'"
                + (", consumer_view = 'x_symmetry_plane'" if binding.get("consumer_view") else "")
                + native_adjust)
    sheets = "{ " + ", ".join(
        "{ " + ", ".join(f"{key} = {sheet[key]}" for key in
                         ("component_electrode_id", "i_min", "i_max", "j_min", "j_max", "k")) + " }"
        for sheet in binding["ideal_sheet_projection"]
    ) + " }"
    if private_scalar_level is None:
        scalar = json.dumps(binding["sources"]["scalar_pa"], ensure_ascii=False)
        valid = json.dumps(binding["sources"]["valid_pa"], ensure_ascii=False)
    else:
        from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT

        if (type(private_scalar_level) is not int or not 0 <= private_scalar_level <= 999
                or binding.get("scalar_grid_format") != CARTESIAN_SCALAR_GRID_FORMAT
                or binding.get("scalar_grid_role") != "filled"
                or "response_terms" in binding):
            raise ValueError("Invalid managed OA–MR private scalar level")
        env = "(function(p) return assert(p and p ~= '' and p, 'Missing managed OA-MR scalar root') end)(os.getenv('MSPLATFORM_OA_MR_PRIVATE_SCALAR_ROOT'))"
        stem = f"/{private_scalar_level:03d}/"
        scalar = env + " .. " + json.dumps(stem + "field_v.pa")
        valid = env + " .. " + json.dumps(stem + "field_valid.pa")
    fields = (
        f"scalar_pa = {scalar}, valid_pa = {valid}, "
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


def lua_number(value: float) -> str:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Lua numeric value must be finite")
    return format(result, ".17g")

def lua_value(value: object) -> str:
    """Serialize a validated Python contract fragment as deterministic Lua."""
    if value is None:
        return "nil"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return lua_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=True)
    if isinstance(value, list):
        return "{" + ",".join(lua_value(item) for item in value) + "}"
    if isinstance(value, dict):
        items = []
        for key, item in value.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                raise ValueError(f"Lua contract key is not one identifier: {key!r}")
            items.append(f"{key}={lua_value(item)}")
        return "{" + ",".join(items) + "}"
    raise ValueError(f"unsupported Lua contract value: {type(value).__name__}")

def bind_native_wire_paths(text, paths, *, field=None):
    """Render native-only paths in an existing Lua projection of canonical records."""
    paths = {lua_value(str(canonical)): lua_value(str(private)) for canonical, private in paths.items()}
    if field is None:
        # Process exact Lua string literals, not path fragments or bare basenames.
        for canonical, private in paths.items():
            text = text.replace(canonical, private)
        return text
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", field) is None:
        raise ValueError("native wire field must be one Lua identifier")

    def project(match):
        if match[2] not in paths:
            raise ValueError(f"SIMION {field} is not bound to a private native wire")
        return match[1] + paths[match[2]]

    return re.sub(r'(?<![\w])(' + re.escape(field) + r'\s*=\s*)("(?:\\.|[^"\\])*")', project, text)
