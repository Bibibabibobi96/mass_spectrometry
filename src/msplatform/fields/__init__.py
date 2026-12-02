"""Declared static analytic fields for the reference particle tracer."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Protocol

import numpy as np
from numpy.typing import NDArray


class FieldProvider(Protocol):
    """A field evaluated in a declared frame and experiment-relative seconds."""
    capabilities: dict[str, object]

    def sample(self, position_m: NDArray[np.float64], time_s: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Return E (V/m), B (T); an absent field is not an implicit zero."""
        ...


def field_from_contract(field: Mapping[str, Any], frame_id: str) -> FieldProvider:
    """Validate one declared static SI field in its explicit coordinate frame."""
    if not isinstance(frame_id, str) or not frame_id:
        raise ValueError("field frame_id must be explicit")
    if not isinstance(field, Mapping) or not isinstance(field.get('kind'), str):
        raise ValueError("field_source must be a mapping with an explicit kind")
    if field['kind'] == 'uniform':
        if set(field) != {'kind', 'time_dependence', 'electric_field_v_m', 'magnetic_field_t'}:
            raise ValueError("uniform field has missing or unknown fields")
        if field['time_dependence'] != 'static':
            raise ValueError("uniform field must be static")
        return UniformField(_field_vector(field['electric_field_v_m'], 'electric_field_v_m'),
                            _field_vector(field['magnetic_field_t'], 'magnetic_field_t'))
    if field['kind'] == 'piecewise_uniform':
        selected = PiecewiseUniformField.from_dict(field)
        if selected.frame_id != frame_id:
            raise ValueError("piecewise field and recipe frames differ")
        return selected
    raise ValueError("unsupported field_source kind")


@dataclass(frozen=True)
class UniformField:
    """Spatially unbounded, prescribed and static uniform electric and magnetic fields."""
    electric_field_v_m: NDArray[np.float64]
    magnetic_field_t: NDArray[np.float64]

    @property
    def capabilities(self) -> dict[str, object]:
        return {"representation": "uniform", "electric": True, "magnetic": True,
                "time_dependence": "static", "coupling": "prescribed", "domain": "unbounded"}

    def sample(self, position_m: NDArray[np.float64], time_s: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Return the declared static field vectors in SI units."""
        return self.electric_field_v_m, self.magnetic_field_t


def _field_vector(value: Any, name: str) -> NDArray[np.float64]:
    if not isinstance(value, (tuple, list, np.ndarray)) or len(value) != 3:
        raise ValueError(f"{name} must have three components")
    if any(isinstance(item, (bool, np.bool_)) or not isinstance(item, (int, float, np.integer, np.floating)) for item in value):
        raise ValueError(f"{name} must contain finite numbers")
    vector = np.asarray(value, dtype=np.float64)
    if not np.all(np.isfinite(vector)):
        raise ValueError(f"{name} must contain finite values")
    return vector


@dataclass(frozen=True)
class FieldRegion:
    """One static field interval, lower-inclusive and upper-exclusive, in SI."""
    lower_m: float
    upper_m: float
    electric_field_v_m: NDArray[np.float64]
    magnetic_field_t: NDArray[np.float64]

    def __post_init__(self) -> None:
        if not math.isfinite(self.lower_m) or not math.isfinite(self.upper_m) or not self.lower_m < self.upper_m:
            raise ValueError("field region requires finite lower_m < upper_m")
        object.__setattr__(self, "electric_field_v_m", _field_vector(self.electric_field_v_m, "electric_field_v_m"))
        object.__setattr__(self, "magnetic_field_t", _field_vector(self.magnetic_field_t, "magnetic_field_t"))

    def to_dict(self) -> dict[str, Any]:
        return {"lower_m": self.lower_m, "upper_m": self.upper_m,
                "electric_field_v_m": self.electric_field_v_m.tolist(),
                "magnetic_field_t": self.magnetic_field_t.tolist()}


@dataclass(frozen=True)
class PiecewiseUniformField:
    """Static E/B intervals on one axis with an explicitly declared outside field."""
    frame_id: str
    model_id: str
    variant_id: str | None
    axis: int
    regions: tuple[FieldRegion, ...]
    outside_electric_field_v_m: NDArray[np.float64]
    outside_magnetic_field_t: NDArray[np.float64]

    def __post_init__(self) -> None:
        if not self.frame_id or not self.model_id or (self.variant_id is not None and not self.variant_id):
            raise ValueError("field frame/model identities are required and variant_id cannot be empty")
        if type(self.axis) is not int or self.axis not in (0, 1, 2):
            raise ValueError("piecewise field axis must be 0, 1 or 2")
        if not self.regions or any(not isinstance(region, FieldRegion) for region in self.regions):
            raise ValueError("piecewise field regions require explicit FieldRegion entries")
        ordered = tuple(sorted(self.regions, key=lambda region: region.lower_m))
        if self.regions != ordered or any(left.upper_m > right.lower_m for left, right in zip(ordered, ordered[1:])):
            raise ValueError("piecewise field regions must be ordered and nonoverlapping")
        object.__setattr__(self, "outside_electric_field_v_m",
                         _field_vector(self.outside_electric_field_v_m, "outside_electric_field_v_m"))
        object.__setattr__(self, "outside_magnetic_field_t",
                         _field_vector(self.outside_magnetic_field_t, "outside_magnetic_field_t"))

    @property
    def capabilities(self) -> dict[str, object]:
        return {"representation": "piecewise_uniform", "model_id": self.model_id,
                "electric": True, "magnetic": True, "time_dependence": "static",
                "coupling": "prescribed", "domain": "ordered_axis_intervals_plus_explicit_outside",
                "interval_boundaries": "lower_inclusive_upper_exclusive"}

    def sample(self, position_m: NDArray[np.float64], time_s: float) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        """Return the interval field or the explicitly declared outside field."""
        coordinate = float(position_m[self.axis])
        if not math.isfinite(coordinate) or not math.isfinite(time_s):
            raise ValueError("field sample position and time must be finite")
        for region in self.regions:
            if region.lower_m <= coordinate < region.upper_m:
                return region.electric_field_v_m, region.magnetic_field_t
        return self.outside_electric_field_v_m, self.outside_magnetic_field_t

    def to_dict(self) -> dict[str, Any]:
        """Return the complete versioned SI declaration used for identity checks."""
        return {"kind": "piecewise_uniform", "model_id": self.model_id, "variant_id": self.variant_id,
                "frame_id": self.frame_id, "time_dependence": "static", "axis": self.axis,
                "regions": [region.to_dict() for region in self.regions],
                "outside_electric_field_v_m": self.outside_electric_field_v_m.tolist(),
                "outside_magnetic_field_t": self.outside_magnetic_field_t.tolist()}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> PiecewiseUniformField:
        """Validate and construct a field from its exact serialized declaration."""
        required = {"kind", "model_id", "variant_id", "frame_id", "time_dependence", "axis", "regions",
                    "outside_electric_field_v_m", "outside_magnetic_field_t"}
        if not isinstance(value, Mapping) or set(value) != required:
            raise ValueError("piecewise field declaration has missing or unknown fields")
        if value["kind"] != "piecewise_uniform" or value["time_dependence"] != "static":
            raise ValueError("piecewise field must be static and explicitly typed")
        regions = value["regions"]
        if not isinstance(regions, list):
            raise ValueError("piecewise field regions must be a list")
        parsed = []
        for region in regions:
            if not isinstance(region, Mapping) or set(region) != {"lower_m", "upper_m", "electric_field_v_m", "magnetic_field_t"}:
                raise ValueError("piecewise field region has missing or unknown fields")
            parsed.append(FieldRegion(float(region["lower_m"]), float(region["upper_m"]),
                                      _field_vector(region["electric_field_v_m"], "region electric field"),
                                      _field_vector(region["magnetic_field_t"], "region magnetic field")))
        return cls(value["frame_id"], value["model_id"], value["variant_id"], value["axis"], tuple(parsed),
                   _field_vector(value["outside_electric_field_v_m"], "outside electric field"),
                   _field_vector(value["outside_magnetic_field_t"], "outside magnetic field"))
