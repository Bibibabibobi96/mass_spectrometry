"""Resolve exact original births from one frozen particle release contract."""
from pathlib import Path

from msplatform.io.manifest_records import file_record

RECORDED_BIRTH_RESOURCE = "recorded_birth.parquet"


def realize_particle_release(release, *, resource_root=None):
    return _realize_particle_release(release, resource_root=resource_root)


def _realize_particle_release(release, *, resource_root=None, recorded_birth_snapshot=None):
    from msplatform.particle_release import sample_release
    if release["role"] == "canonical_mass_scan_request":
        from msplatform.particle_release.authoring import prepare_mass_scan
        return prepare_mass_scan(release)
    if release["role"] == "canonical_recorded_birth_request":
        from msplatform.contracts.clock import ClockIdentity
        from msplatform.particle_release.authoring import _load_recorded_release
        expected = release["source_record"]
        record = expected
        if recorded_birth_snapshot is None:
            if resource_root is None:
                raise ValueError("recorded birth requires the frozen resource directory")
            record = file_record(Path(resource_root) / RECORDED_BIRTH_RESOURCE)
            if record["bytes"] != expected["bytes"] or record["sha256"].upper() != expected["sha256"].upper():
                raise ValueError("recorded birth snapshot differs from its frozen source")
        species = release["species"]
        packet = _load_recorded_release(record, clock=ClockIdentity(**release["clock"]), snapshot=recorded_birth_snapshot,
            frame_id=release["frame_id"], source_component_id=release["source_component_id"],
            species_id=release["species_id"], species_kind=species["species_kind"],
            relative_weights=release["relative_weights"], instrument_origin_us=release["instrument_origin_us"],
            expected_particle_ids=release["particle_ids"])
        if any(row["mass_amu"] != species["mass_amu"] or row["charge_state"] != species["charge_state"]
               for row in packet["rows"]):
            raise ValueError("recorded birth rows differ from the explicit species")
        return [packet]
    return [sample_release(release)]


def particle_document(particles):
    return particles.to_dict() if hasattr(particles, "to_dict") else particles
