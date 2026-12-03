"""Explicit selection of sealed IP–prism observations for independent focus analysis."""
from __future__ import annotations
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class RecordedPrismFocusRequest:
    """One original sealed observation owner; this request never launches native work."""
    source_run: Path
    analysis_contract: Path | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_run", Path(self.source_run).resolve(strict=True))
        if self.analysis_contract is not None:
            object.__setattr__(self,"analysis_contract",Path(self.analysis_contract).resolve(strict=True))
        if not (self.source_run / "run_manifest.json").is_file():
            raise ValueError("recorded focus requires an explicit sealed source run")


    def validate_artifact_root(self, artifact_root: Path) -> Path:
        """Resolve output aliases and reject a Store under the immutable source before creation."""
        root=Path(artifact_root).resolve()
        if root.is_relative_to(self.source_run):
            raise ValueError("recorded focus Store must be outside the original source run")
        return root


def validate_recorded_focus_selector(contract: dict) -> None:
    """Validate only the explicit virtual-selector choices on unchanged recorded physics."""
    aperture = contract["aperture_comparison"]
    if set(aperture) != {"plane_names", "half_widths_mm", "center_x_mm", "center_y_mm", "slit_x_half_width_mm", "reference_case_id", "frame"}:
        raise ValueError("complete aperture comparison required")
    if aperture["frame"] not in {"global_z", "reference_normal"}:
        raise ValueError("aperture frame must be global_z or reference_normal")
    names = aperture["plane_names"]
    if not names or len(set(names)) != len(names) or not set(names) <= {p["name"] for p in contract["observation_planes"]}:
        raise ValueError("aperture plane names must identify recorded observation planes")
    widths = aperture["half_widths_mm"]
    if (not isinstance(widths, list) or not widths or len(set(widths)) != len(widths) or
            any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0 for v in widths)):
        raise ValueError("distinct positive aperture half widths required")
    for key in ("center_x_mm", "center_y_mm", "slit_x_half_width_mm"):
        value = aperture[key]
        if key == "slit_x_half_width_mm" and value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (key == "slit_x_half_width_mm" and value <= 0):
            raise ValueError("finite aperture centers and positive optional slit x half width required")
    if aperture["reference_case_id"] not in {row["case_id"] for row in contract["cases"]}:
        raise ValueError("aperture reference case not declared")
