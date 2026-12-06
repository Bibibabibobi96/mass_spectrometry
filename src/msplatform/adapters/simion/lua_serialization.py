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
