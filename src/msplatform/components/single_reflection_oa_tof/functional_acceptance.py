"""OA transport functional acceptance, independent of files and native execution."""
from __future__ import annotations

from typing import Any, Mapping


def assess_functional_transport(
    summary: Mapping[str, Any], *, particle_count: int,
    expected_particle_count: int, expected_trajectory_quality: int,
    source_sha256: str, particle_sha256: str,
    reference_source_sha256: str | None = None,
) -> dict[str, Any]:
    """Require the declared full cohort, sampling method and exact source identities.

    This checks a finite functional transport observation. It establishes neither
    particle-level cross-solver agreement nor instrument performance qualification.
    Caller-selected counts/quality retain their scientific scope; no resampling,
    filtering or inferred missing-particle recovery occurs here.
    """
    if (type(expected_particle_count) is not int or expected_particle_count <= 0
            or type(expected_trajectory_quality) is not int or expected_trajectory_quality <= 0):
        raise ValueError("functional acceptance requires explicit positive count and trajectory quality")
    if reference_source_sha256 is not None and reference_source_sha256.upper() != source_sha256.upper():
        raise RuntimeError("OA transport particle tables differ")
    identities = (source_sha256, particle_sha256)
    if any(len(value) != 64 or any(c not in "0123456789ABCDEF" for c in value.upper()) for value in identities):
        raise ValueError("functional acceptance requires SHA-256 source and particle identities")
    # Version 1 is frozen CSV evidence; current writers publish only the typed table.
    particle_member = "particle_table" if summary.get("schema_version") == 2 else "particle_csv"
    if summary.get("schema_version", 1) not in (1, 2):
        raise RuntimeError("OA transport evidence version is unsupported")
    if particle_member == "particle_table" and "particle_csv" in summary:
        raise RuntimeError("OA transport evidence has duplicate particle payloads")
    counts = (particle_count, summary.get("expected_particle_count"),
              *(summary.get(key) for key in ("emitted", "crossed", "hit")))
    if (summary.get("status") != "success"
            or any(type(value) is not int or value != expected_particle_count for value in counts)
            or type(summary.get("trajectory_quality")) is not int
            or summary.get("trajectory_quality") != expected_trajectory_quality
            or str(summary.get("ion", {}).get("sha256", "")).upper() != source_sha256.upper()
            or str(summary.get(particle_member, {}).get("sha256", "")).upper() != particle_sha256.upper()):
        raise RuntimeError("OA transport evidence is incomplete or changed")
    return {"status": "success", "source_sha256": source_sha256,
            **({"shared_particle_table_sha256": source_sha256} if reference_source_sha256 is not None else {}),
            "simion_transport_particles": expected_particle_count,
            "simion_transport_evidence_only": True,
            "comsol_simion_particle_level_comparison": "not_run"}
