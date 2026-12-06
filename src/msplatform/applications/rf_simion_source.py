"""Admit canonical RF source data and render it for SIMION."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from msplatform.components.rf_multipole.source_validation import load_validated_source
from msplatform.components.rf_multipole.interface_geometry import transport_numerical_domain
from msplatform.adapters.simion.rf_source_projection import render_canonical_rows
from msplatform.adapters.simion.rf_ion11_source import render_ion11_fly2, render_ion11_source_states


def render_canonical_source(
    particles: Path,
    resolved_design: Path,
    *,
    source_family_path: Path | None = None,
    operating_point_id: str | None = None,
    expected_source_family_sha256: str | None = None,
    canonical_table_format: str | None = None,
    expected_paired_table_sha256: str | None = None,
    recorded_source_receipt_path: Path | None = None,
    expected_recorded_receipt_sha256: str | None = None,
    expected_kinetic_energy_ev: float | None = None,
    volume_snapshot_receipt_path: Path | None = None,
    release_spec_path: Path | None = None,
    release_receipt_path: Path | None = None,
    particle_id_min: int | None = None,
    particle_id_max: int | None = None,
    simion_particle_id_offset: int = 0,
) -> tuple[str, str, int]:
    """Project canonical particles into the SIMION workbench frame."""
    resolved = json.loads(resolved_design.read_text(encoding="utf-8-sig"))
    metadata, rows = load_validated_source(
        particles,
        resolved,
        source_family_path=source_family_path,
        operating_point_id=operating_point_id,
        expected_source_family_sha256=expected_source_family_sha256,
        canonical_table_format=canonical_table_format,
        expected_paired_table_sha256=expected_paired_table_sha256,
        recorded_source_receipt_path=recorded_source_receipt_path,
        expected_recorded_receipt_sha256=expected_recorded_receipt_sha256,
        expected_kinetic_energy_ev=expected_kinetic_energy_ev,
        volume_snapshot_receipt_path=volume_snapshot_receipt_path,
        release_spec_path=release_spec_path,
        release_receipt_path=release_receipt_path,
    )
    domain = transport_numerical_domain(resolved)
    rectangular = resolved["geometry_mm"]["enclosure"]["model"] == "rectangular_reference_enclosure_v1"
    return render_canonical_rows(
        rows, mass_amu=float(metadata["mass_amu"]), charge=int(resolved["particle_source"]["charge_state"]),
        transverse_origin_mm=0.0 if rectangular else float(domain["radius_mm"]),
        axial_shift_mm=0.0 if rectangular else -float(domain["z_min_mm"]),
        particle_id_min=particle_id_min, particle_id_max=particle_id_max,
        simion_particle_id_offset=simion_particle_id_offset,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sources = parser.add_mutually_exclusive_group(required=True)
    sources.add_argument("--particles", type=Path)
    sources.add_argument("--ion-table", type=Path)
    parser.add_argument("--resolved-design", type=Path)
    parser.add_argument("--source-family", type=Path)
    parser.add_argument("--operating-point")
    parser.add_argument("--expected-source-family-sha256")
    parser.add_argument("--canonical-table-format")
    parser.add_argument("--expected-paired-table-sha256")
    parser.add_argument("--recorded-source-receipt", type=Path)
    parser.add_argument("--expected-recorded-receipt-sha256")
    parser.add_argument("--expected-kinetic-energy-ev", type=float)
    parser.add_argument("--volume-snapshot-receipt", type=Path)
    parser.add_argument("--release-spec", type=Path)
    parser.add_argument("--release-receipt", type=Path)
    parser.add_argument("--particle-id-min", type=int)
    parser.add_argument("--particle-id-max", type=int)
    parser.add_argument("--simion-particle-id-offset", type=int, default=0)
    parser.add_argument("--fly2", required=True, type=Path)
    parser.add_argument("--source-states-lua", required=True, type=Path)
    args = parser.parse_args()
    if args.ion_table is not None and any(value is not None for value in (
        args.canonical_table_format, args.expected_paired_table_sha256,
        args.recorded_source_receipt, args.expected_recorded_receipt_sha256,
    )):
        parser.error("--ion-table does not accept canonical table authority")
    sources = (args.particles, args.ion_table, args.resolved_design, args.source_family,
               args.volume_snapshot_receipt, args.release_spec, args.release_receipt, args.recorded_source_receipt)
    for output, others in ((args.fly2, (*sources, args.source_states_lua)),
                           (args.source_states_lua, sources)):
        target = output.resolve()
        if any(source is not None and (target == source.resolve()
                or target.exists() and source.exists() and target.samefile(source)) for source in others):
            parser.error(f"SIMION source output aliases an input or the other output: {output}")
    args.fly2.parent.mkdir(parents=True, exist_ok=True)
    args.source_states_lua.parent.mkdir(parents=True, exist_ok=True)
    if args.ion_table is not None:
        if args.resolved_design is not None:
            parser.error("--ion-table does not accept --resolved-design")
        options = dict(particle_id_min=args.particle_id_min, particle_id_max=args.particle_id_max)
        args.fly2.write_text(render_ion11_fly2(args.ion_table, **options), encoding="ascii")
        args.source_states_lua.write_text(render_ion11_source_states(args.ion_table, **options), encoding="ascii")
        print("RFQUAD_SIMION_SOURCE=PASS FORMAT=ion11")
        return 0
    if args.resolved_design is None:
        parser.error("--particles requires --resolved-design")
    fly, states, count = render_canonical_source(
        args.particles,
        args.resolved_design,
        source_family_path=args.source_family,
        operating_point_id=args.operating_point,
        expected_source_family_sha256=args.expected_source_family_sha256,
        canonical_table_format=args.canonical_table_format,
        expected_paired_table_sha256=args.expected_paired_table_sha256,
        recorded_source_receipt_path=args.recorded_source_receipt,
        expected_recorded_receipt_sha256=args.expected_recorded_receipt_sha256,
        expected_kinetic_energy_ev=args.expected_kinetic_energy_ev,
        volume_snapshot_receipt_path=args.volume_snapshot_receipt,
        release_spec_path=args.release_spec,
        release_receipt_path=args.release_receipt,
        particle_id_min=args.particle_id_min,
        particle_id_max=args.particle_id_max,
        simion_particle_id_offset=args.simion_particle_id_offset,
    )
    args.fly2.write_text(fly, encoding="ascii")
    args.source_states_lua.write_text(states, encoding="ascii")
    print(f"MULTIPOLE_SIMION_SOURCE=PASS FORMAT=canonical PARTICLES={count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
