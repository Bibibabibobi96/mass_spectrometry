"""Read explicit OA transport products and apply the sole functional validator."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from msplatform.components.single_reflection_oa_tof.functional_acceptance import assess_functional_transport
from msplatform.contracts.machine_contracts import load_json
from msplatform.io.file_identity import file_sha256


@dataclass(frozen=True)
class TransportAcceptanceRequest:
    """Existing product references and explicit finite acceptance criteria."""

    transport_summary: Path
    source: Path
    particles: Path
    expected_particle_count: int
    expected_trajectory_quality: int
    reference_source: Path | None = None


def assess_transport_files(request: TransportAcceptanceRequest) -> dict[str, Any]:
    """Inspect without solver launch, product mutation or artifact publication."""
    source = Path(request.source)
    reference = Path(request.reference_source) if request.reference_source is not None else None
    source_bytes = source.read_bytes()
    particle_count = sum(1 for line in source_bytes.decode("utf-8").splitlines() if line.strip())
    return assess_functional_transport(
        load_json(Path(request.transport_summary)), particle_count=particle_count,
        expected_particle_count=request.expected_particle_count,
        expected_trajectory_quality=request.expected_trajectory_quality,
        source_sha256=sha256(source_bytes).hexdigest().upper(),
        particle_sha256=file_sha256(Path(request.particles)),
        reference_source_sha256=file_sha256(reference) if reference is not None else None)
