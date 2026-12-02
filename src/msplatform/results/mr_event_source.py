"""Read the source identity of a recorded MR SIMION event log."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract


SOURCE_COUNT_KEYS = {
    "center_fly2": "center_particle_count",
    "candidate_bunch_fly2": "candidate_bunch_particle_count",
    "mirror_internal_diagnostic_center_fly2": "center_particle_count",
    "mirror_internal_diagnostic_bunch_fly2": "candidate_bunch_particle_count",
    "accelerator_focus_center_fly2": "center_particle_count",
    "accelerator_focus_bunch_fly2": "candidate_bunch_particle_count",
    "first_prism_entry_center_fly2": "center_particle_count",
    "full_mrtof_center_fly2": "center_particle_count",
}
SOURCE_PROFILE_IDS = {
    "mirror_internal_diagnostic_center_fly2": "mirror_internal_diagnostic",
    "mirror_internal_diagnostic_bunch_fly2": "mirror_internal_diagnostic",
    "accelerator_focus_center_fly2": "accelerator_focus_diagnostic",
    "accelerator_focus_bunch_fly2": "accelerator_focus_diagnostic",
    "first_prism_entry_center_fly2": "first_prism_entry_diagnostic",
    "full_mrtof_center_fly2": "full_mrtof_center",
}


def _bound_input(root: Path, record: dict[str, Any]) -> Path:
    name = record.get("filename")
    if not isinstance(name, str) or Path(name).name != name:
        raise ValueError("prototype input must be a local filename")
    path = root / name
    if hashlib.sha256(path.read_bytes()).hexdigest() != record.get("sha256"):
        raise ValueError(f"prototype input identity changed: {name}")
    return path


def load_particle_source(input_manifest: Path, source_key: str) -> dict[str, Any]:
    """Resolve the selected frozen Fly2 and its contract-derived exact cohort."""
    manifest = json.loads(input_manifest.read_text(encoding="utf-8"))
    schema_version = manifest.get("schema_version")
    if schema_version not in (2, 3) or source_key not in SOURCE_COUNT_KEYS:
        raise ValueError("current prototype source manifest and explicit source key are required")
    contract_path = _bound_input(input_manifest.parent, manifest["derived_contract"])
    contract = json.loads(contract_path.read_text(encoding="utf-8"))
    record = manifest[source_key]
    source_path = _bound_input(input_manifest.parent, record)
    count_key = SOURCE_COUNT_KEYS[source_key]
    count = contract["particle_source"][count_key]
    if type(count) is not int or count <= 0:
        raise ValueError("source contract has invalid particle count")
    particle_ids = list(range(1, count + 1))
    identity = json.dumps(particle_ids, separators=(",", ":")).encode("utf-8")
    if (record.get("particle_count_contract_key") != count_key
            or type(record.get("particle_count")) is not int or record["particle_count"] != count
            or record.get("expected_particle_ids") != particle_ids
            or any(type(value) is not int for value in record.get("expected_particle_ids", []))
            or record.get("expected_particle_ids_sha256") != hashlib.sha256(identity).hexdigest()):
        raise ValueError("frozen particle identities differ from the source contract")
    target_k = resolve_drift_phase_contract(contract).target_period_ratio
    particle_source = contract.get("particle_source", {})
    species = particle_source.get("species") if isinstance(particle_source, dict) else None
    if not isinstance(species, dict):
        species = None
    elif not type(species.get("mass_th")) in (int, float) or not math.isfinite(
        float(species["mass_th"])
    ) or float(species["mass_th"]) <= 0.0:
        raise ValueError("source contract species mass must be finite and positive")
    if species is not None and (
        type(species.get("charge_e")) not in (int, float)
        or not math.isfinite(float(species["charge_e"]))
        or float(species["charge_e"]) == 0.0
    ):
        raise ValueError("source contract species charge must be finite and nonzero")
    axial_kinetic_energy_ev: float | None = None
    if schema_version == 2:
        if species is not None and (
            type(species.get("kinetic_energy_ev")) not in (int, float)
            or not math.isfinite(float(species["kinetic_energy_ev"]))
            or float(species["kinetic_energy_ev"]) <= 0.0
        ):
            raise ValueError("legacy source contract kinetic energy must be finite and positive")
        if species is not None:
            axial_kinetic_energy_ev = float(species["kinetic_energy_ev"])
    else:
        expected_profile = SOURCE_PROFILE_IDS.get(source_key)
        if expected_profile is None or record.get("source_profile_id") != expected_profile:
            raise ValueError("current frozen source does not bind its named source profile")
        profile = particle_source.get(expected_profile) if isinstance(particle_source, dict) else None
        if not isinstance(profile, dict):
            raise ValueError("current source contract omits the selected named profile")
        if expected_profile == "full_mrtof_center" and profile.get("publishable") is not True:
            raise ValueError("full MR-TOF center remains unpublished")
        if expected_profile == "mirror_internal_diagnostic":
            energy = profile.get("axial_kinetic_energy_ev")
        elif expected_profile in ("first_prism_entry_diagnostic", "full_mrtof_center"):
            energy = contract.get("prism_transport", {}).get("energy_partition", {}).get(
                "fast_reflection_kinetic_energy_ev"
            )
        else:
            energy = None
        if energy is not None:
            if type(energy) not in (int, float) or not math.isfinite(float(energy)) or float(energy) <= 0.0:
                raise ValueError("selected source profile axial energy must be finite and positive")
            axial_kinetic_energy_ev = float(energy)
    return {"expected_particle_ids": tuple(particle_ids), "target_k": target_k, "species": species,
            "axial_kinetic_energy_ev": axial_kinetic_energy_ev,
            "input_paths": (input_manifest, contract_path, source_path),
            "provenance": {"input_manifest_sha256": hashlib.sha256(input_manifest.read_bytes()).hexdigest(),
                           "source_key": source_key, "fly2_filename": source_path.name,
                           "fly2_sha256": record["sha256"],
                           "expected_particle_ids_sha256": record["expected_particle_ids_sha256"],
                           "derived_contract_sha256": manifest["derived_contract"]["sha256"]}}
