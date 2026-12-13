"""Derive coarse raw-PA native identity from already admitted MR geometry data."""
from __future__ import annotations

from importlib.resources import files
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
from msplatform.adapters.simion.native_system_geometry import build_analyzer_gem


def derive(contract: Mapping[str, Any], simion_executable: Path, simion_release: str, *, resolved_geometry: Mapping[str, Any], geometry_sources_sha256: str) -> tuple[dict[str, Any], str]:
    simion = contract["simion"]
    mesh = [float(value) for value in simion["component_mesh_mm_per_gu"]["analyzer"]]
    span = [float(value) for value in simion["analyzer_pa_span_mm"]]
    origin = [float(value) for value in simion["analyzer_pa_origin_mm"]]
    shape = [int(round(span[index] / mesh[index])) + 1 for index in range(3)]
    if mesh != [1.0, 1.0, 1.0] or origin != [-span[0] / 2.0, -162.0, -span[2] / 2.0]:
        raise ValueError("coarse analyzer must retain the full bilateral 1 mm domain")
    gem = build_analyzer_gem(contract, resolved_geometry=resolved_geometry)
    identity = {
        "geometry": {"role": "mrtof_symmetric_full_domain_coarse_raw", "grid_shape": shape},
        "gem": {"sha256": __import__("hashlib").sha256(gem.encode("utf-8")).hexdigest().upper()},
        "basis_namespace": {"artifact_role": "physical_raw_geometry_only"},
        "mesh": {"mm_per_gu": mesh},
        "grid_phase": {"analyzer_origin_mm": origin, "pa_span_mm": span},
        "surface": "none",
        "simion_identity": {"release": simion_release, "executable_sha256": file_sha256(simion_executable).upper()},
        "refine_policy": {"operation": "gem2pa_raw_geometry_only", "refine_performed": False},
        "builder_identity": {
            "geometry_sources_sha256": geometry_sources_sha256,
            "geometry_generator_sha256": file_sha256(Path(build_analyzer_gem.__code__.co_filename)).upper(),
            "gem2pa_runner_sha256": file_sha256(Path(str(files("msplatform") / "adapters/simion/resources/run_gem2pa.ps1"))).upper(),
        },
    }
    if math.prod(shape) <= 0:
        raise ValueError("coarse analyzer grid is empty")
    canonical_pa_family_cache_key(identity)
    return identity, gem
