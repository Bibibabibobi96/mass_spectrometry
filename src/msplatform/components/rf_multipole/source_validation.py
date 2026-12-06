"""Validate a canonical multipole particle source and freeze its physical metadata."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.transport_interface import transport_observations, transport_numerical_domain
from msplatform.contracts.particle_state import CANONICAL_SOURCE_COLUMNS
from msplatform.io.file_identity import file_sha256
from msplatform.io.rf_transport_source import read_recorded_rf_source
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table

COLUMNS = list(CANONICAL_SOURCE_COLUMNS)
ENERGY_BOUND_TOLERANCE_EV = 2e-9


def load_release_spec(path: Path, resolved: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate a complete planar release authority without generating states."""
    from msplatform.particle_release.release import validate_release_spec
    from msplatform.particle_release.mt19937_disk_cone_rf_phase import STRATEGY

    data = path.read_bytes()
    spec = json.loads(data.decode("utf-8-sig"))
    validate_release_spec(spec)
    if spec["geometry"]["shape"] != "disk" or spec["sampling"]["strategy"] != STRATEGY:
        raise ValueError("multipole release requires the registered filled-cone disk/RF strategy")
    if spec["particle_count"] != spec["mother_particle_count"]:
        raise ValueError("multipole release must declare its complete mother population")
    if resolved is not None:
        if spec["frame_id"] != resolved["coordinate"]["coordinate_id"]:
            raise ValueError("release frame differs from the native multipole coordinate frame")
        if spec["geometry"]["center_mm"][2] != transport_observations(resolved)["release_plane_z_mm"]:
            raise ValueError("release plane differs from resolved design")
        if spec["species"]["charge_state"] != resolved["particle_source"]["charge_state"]:
            raise ValueError("release charge differs from resolved design")
        if spec["sampling"]["rf_frequency_hz"] != resolved["drive"]["frequency_Hz"]:
            raise ValueError("release RF phase frequency differs from resolved design")
        _validate_energy(
            0, spec["sampling"]["kinetic_energy_ev"], resolved["particle_source"]["energy_model"], operating_point=False
        )
    return spec, {"path": str(path.resolve()), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest().upper()}


def materialize_source_release(
    spec_path: Path, source_path: Path, receipt_path: Path, resolved: dict[str, Any]
) -> None:
    """Generate once from the frozen authority; never overwrite a run input."""
    from msplatform.particle_release.release import materialize_release

    if source_path.exists() or receipt_path.exists():
        raise ValueError("refuse to overwrite a materialized source release")
    spec, record = load_release_spec(spec_path, resolved)
    materialize_release(spec, source_path, receipt_path, spec_record=record)


def _load_operating_point(
    source_family_path: Path | None,
    operating_point_id: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, str | None]:
    if (source_family_path is None) != (operating_point_id is None):
        raise ValueError("source-family operating-point binding requires both path and point ID")
    if source_family_path is None:
        return None, None, None
    family_bytes = source_family_path.read_bytes()
    family_sha256 = hashlib.sha256(family_bytes).hexdigest().upper()
    family = json.loads(family_bytes.decode("utf-8-sig"))
    if (
        family.get("schema_version") != 1
        or not isinstance(family.get("operating_points"), dict)
        or operating_point_id not in family["operating_points"]
    ):
        raise ValueError("source-family operating-point binding is invalid")
    point = family["operating_points"][operating_point_id]
    required = {"mass_amu", "charge_state", "kinetic_energy_eV"}
    if not isinstance(point, dict) or not required.issubset(point):
        raise ValueError("source-family operating point is incomplete")
    return family, point, family_sha256


def _validate_energy(
    particle_id: int,
    energy_ev: float,
    energy_model: dict[str, Any],
    *,
    operating_point: bool,
) -> None:
    if operating_point:
        distribution = energy_model.get("distribution")
        if distribution == "fixed":
            expected_energy = float(energy_model["value"])
            if not math.isfinite(expected_energy) or expected_energy < 0:
                raise ValueError("source-family fixed energy must be finite and nonnegative")
            if not math.isclose(energy_ev, expected_energy, rel_tol=1e-9, abs_tol=1e-12):
                raise ValueError(f"particle {particle_id} kinetic energy differs from operating point")
            return
        if distribution == "uniform":
            minimum = float(energy_model["min"])
            maximum = float(energy_model["max"])
            if not math.isfinite(minimum) or not math.isfinite(maximum) or minimum < 0 or maximum < minimum:
                raise ValueError("source-family uniform energy bounds must be finite, nonnegative, and ordered")
        else:
            raise ValueError("source-family operating-point energy model is unsupported")
    elif energy_model["kind"] == "monoenergetic":
        expected_energy = float(energy_model["kinetic_energy_eV"])
        if not math.isclose(energy_ev, expected_energy, rel_tol=1e-9, abs_tol=1e-12):
            raise ValueError(f"particle {particle_id} kinetic energy differs from resolved design")
        return
    else:
        minimum = float(energy_model["minimum_energy_eV"])
        maximum = float(energy_model["maximum_energy_eV"])
    if energy_ev < minimum - ENERGY_BOUND_TOLERANCE_EV or energy_ev > maximum + ENERGY_BOUND_TOLERANCE_EV:
        authority = "operating point" if operating_point else "resolved closed interval"
        raise ValueError(f"particle {particle_id} kinetic energy is outside the {authority}")


def _load_volume_snapshot_receipt(path: Path | None, source_sha256: str, *,
                                  expected_receipt_sha256: str | None = None) -> dict[str, Any] | None:
    """Validate the immutable authority for a non-planar ion-source snapshot.

    The legacy source contract is intentionally plane/mono-energy only.  A
    volume source is accepted only when its generator receipt is explicitly
    bound to the exact source table; this prevents arbitrary non-planar data from
    weakening the normal entrance-plane gate.
    """
    if path is None:
        return None
    try:
        raw = path.read_bytes()
        if expected_receipt_sha256 is not None and hashlib.sha256(raw).hexdigest().upper() != expected_receipt_sha256:
            raise ValueError("recorded RF physical volume receipt SHA-256 differs")
        receipt = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("volume-source receipt is not readable JSON") from exc
    # Earlier immutable volume receipts remain CSV evidence, never a second
    # authoring API. New materialization uses the version2 particle contract.
    identity = {
        1: ("continuous_axial_volume_ion_beam_source", "independent_spatial_velocity_ion_source_snapshot_v1", "ion_source_volume_cylinder_v1"),
        2: ("continuous_axial_volume_particle_beam_source", "independent_spatial_velocity_particle_source_snapshot_v2", "particle_source_volume_cylinder_v2"),
    }
    if not isinstance(receipt, dict) or (
        (receipt.get("role"), receipt.get("method"), receipt.get("source_region_model"))
        != identity.get(receipt.get("schema_version"))
        or receipt.get("source_frame_id") != "multipole_cartesian_z_axis_v1"
        or receipt.get("phase_space_assumption")
        != "spatial_density_and_velocity_distribution_are_independent; no_z_vz_correlation_prescribed"
    ):
        raise ValueError("volume-source receipt identity differs")
    source = receipt.get("particle_source")
    geometry = receipt.get("geometry_mm")
    energy = receipt.get("kinetic_energy_eV")
    velocity = receipt.get("velocity_distribution")
    if not all(isinstance(value, dict) for value in (source, geometry, energy, velocity)):
        raise ValueError("volume-source receipt is incomplete")
    if (
        source.get("sha256") != source_sha256
        or source.get("particle_count") != receipt.get("particle_count")
        or receipt.get("primary_table_time_semantics") != "all_rows_are_states_at_snapshot_time_s"
        or velocity.get("components") != "independent_gaussian_with_positive_vz_truncation"
    ):
        raise ValueError("volume-source receipt does not bind the source table")
    required_geometry = {"center_x_mm", "center_y_mm", "center_z_mm", "radius_mm", "axial_length_mm"}
    if not required_geometry.issubset(geometry):
        raise ValueError("volume-source geometry is incomplete")
    for name in required_geometry:
        if not isinstance(geometry[name], (int, float)) or not math.isfinite(float(geometry[name])):
            raise ValueError("volume-source geometry is not finite")
    if float(geometry["radius_mm"]) <= 0 or float(geometry["axial_length_mm"]) <= 0:
        raise ValueError("volume-source geometry must be positive")
    for name in ("minimum", "maximum", "mean"):
        if not isinstance(energy.get(name), (int, float)) or not math.isfinite(float(energy[name])):
            raise ValueError("volume-source energy statistics are invalid")
    if float(energy["minimum"]) < 0 or float(energy["maximum"]) < float(energy["minimum"]):
        raise ValueError("volume-source energy bounds are invalid")
    return receipt


def _comsol_source_domain(resolved: dict[str, Any]) -> dict[str, Any]:
    """Read the actual solver outer volume, not the mesh working region."""
    domain = transport_numerical_domain(resolved)
    radius, low, high = (float(domain[name]) for name in ("radius_mm", "z_min_mm", "z_max_mm"))
    if not all(math.isfinite(value) for value in (radius, low, high)) or radius <= 0 or low >= high:
        raise ValueError("COMSOL numerical_domain bounds are invalid")
    enclosure = resolved["geometry_mm"]["enclosure"]["model"]
    if enclosure not in ("bare", "cylindrical_grounded_shell", "rectangular_reference_enclosure_v1"):
        raise ValueError("COMSOL source domain enclosure is unsupported")
    return dict(shape="box" if enclosure == "rectangular_reference_enclosure_v1" else "cylinder",
                radius_mm=radius, z_min_mm=low, z_max_mm=high)


def load_validated_source(
    path: Path,
    resolved: dict[str, Any],
    *,
    source_family_path: Path | None = None,
    operating_point_id: str | None = None,
    expected_source_family_sha256: str | None = None,
    expected_kinetic_energy_ev: float | None = None,
    volume_snapshot_receipt_path: Path | None = None,
    phase_proof_path: Path | None = None,
    phase_baseline_path: Path | None = None,
    phase_reference_path: Path | None = None,
    phase_reference_relationship: str | None = None,
    release_spec_path: Path | None = None,
    release_receipt_path: Path | None = None,
    solver: str | None = None,
    canonical_table_format: str | None = None,
    expected_paired_table_sha256: str | None = None,
    recorded_source_receipt_path: Path | None = None,
    expected_recorded_receipt_sha256: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate current release Parquet or a separately selected frozen source authority."""
    if solver not in (None, "comsol", "simion"):
        raise ValueError("particle-source solver is unsupported")
    if resolved.get("role") != "multipole_resolved_design_do_not_edit":
        raise ValueError("particle source requires a multipole resolved design")
    comsol_domain = _comsol_source_domain(resolved) if solver == "comsol" else None
    paired_table = canonical_table_format is not None or expected_paired_table_sha256 is not None
    if paired_table and (
        canonical_table_format != RELEASE_STATE_TABLE_FORMAT
        or not isinstance(expected_paired_table_sha256, str)
        or len(expected_paired_table_sha256) != 64
        or any(c not in "0123456789ABCDEF" for c in expected_paired_table_sha256.upper())
        or source_family_path is None
        or operating_point_id is None
        or any(value is not None for value in (release_spec_path, release_receipt_path,
               volume_snapshot_receipt_path, phase_proof_path, phase_baseline_path,
               phase_reference_path, phase_reference_relationship, expected_kinetic_energy_ev))
    ):
        raise ValueError("paired state table requires an explicit format, SHA-256, and source-family authority")
    recorded = recorded_source_receipt_path is not None or expected_recorded_receipt_sha256 is not None
    if recorded and (
        recorded_source_receipt_path is None or expected_recorded_receipt_sha256 is None
        or paired_table or any(value is not None for value in (
            release_spec_path, release_receipt_path, phase_proof_path, phase_baseline_path,
            phase_reference_path, phase_reference_relationship,
        ))
    ):
        raise ValueError("recorded RF source requires its exact receipt and cannot combine source authorities")
    phase_proof = None
    if (phase_proof_path is None) != (phase_baseline_path is None):
        raise ValueError('matched source requires both phase proof and baseline')
    if phase_reference_path is not None and phase_proof_path is None:
        raise ValueError('phase reference requires a matched-source proof')
    if phase_reference_relationship is not None and phase_reference_path is None:
        raise ValueError('phase reference relationship requires a reference source')
    if phase_proof_path is not None:
        if any(value is not None for value in (volume_snapshot_receipt_path, release_spec_path,
                                               release_receipt_path, expected_kinetic_energy_ev)):
            raise ValueError('matched-source proof cannot be combined with volume, release or an energy override')
        from msplatform.components.rf_multipole.phase_matched_source import read_phase_matched_source
        from msplatform.io.manifest_records import file_record
        phase_proof = read_phase_matched_source(file_record(path), file_record(phase_proof_path),
            file_record(phase_baseline_path),
            n1000_reference_record=file_record(phase_reference_path) if phase_reference_path is not None else None,
            reference_relationship=phase_reference_relationship,
            expected_frequency_hz=resolved['drive']['frequency_Hz'])
        expected_kinetic_energy_ev = phase_proof.get('kinetic_energy_scaling', {}).get('target_kinetic_energy_eV')
    if (release_spec_path is None) != (release_receipt_path is None):
        raise ValueError("release source requires both frozen spec and receipt")
    release = None
    if release_spec_path is not None:
        if any(
            value is not None
            for value in (
                source_family_path,
                operating_point_id,
                expected_source_family_sha256,
                expected_kinetic_energy_ev,
                volume_snapshot_receipt_path,
            )
        ):
            raise ValueError("release spec cannot be combined with another source authority or transform")
        release, spec_record = load_release_spec(release_spec_path, resolved)
    recorded_receipt = None
    if recorded:
        recorded_receipt, rows = read_recorded_rf_source(path, recorded_source_receipt_path,
            expected_receipt_sha256=expected_recorded_receipt_sha256)
        source_sha256 = recorded_receipt["particle_source"]["sha256"]
    else:
        source_bytes = path.read_bytes()
        source_sha256 = hashlib.sha256(source_bytes).hexdigest().upper()
    if paired_table and source_sha256 != expected_paired_table_sha256.upper():
        raise ValueError("paired state-table SHA-256 differs from its frozen bundle")
    if release is not None:
        receipt = json.loads(release_receipt_path.read_text(encoding="utf-8-sig"))
        table = receipt.get("state_table", {})
        if (
            receipt.get("schema_version") != 2
            or receipt.get("role") != "repository_particle_release"
            or receipt.get("status") != "materialized"
            or receipt.get("release_spec") != release
            or receipt.get("source_spec") != spec_record
            or Path(str(table.get("path", ""))).resolve() != path.resolve()
            or table.get("sha256") != source_sha256
            or table.get("bytes") != len(source_bytes)
            or table.get("columns") != COLUMNS
            or receipt.get("particle_count") != release["particle_count"]
        ):
            raise ValueError("release receipt does not bind the frozen spec and actual source table")
    if recorded:
        origin = recorded_receipt["recorded_origin"]
        physical_volume = origin.get("volume_snapshot_receipt")
        if (physical_volume is None) != (volume_snapshot_receipt_path is None):
            raise ValueError("recorded RF source requires its explicit physical volume receipt only for volume mode")
        volume_receipt = _load_volume_snapshot_receipt(volume_snapshot_receipt_path, origin["source_sha256"],
            expected_receipt_sha256=physical_volume["sha256"] if physical_volume is not None else None)
        if volume_receipt is not None and (volume_receipt["schema_version"] != 1
                or volume_receipt["particle_count"] != recorded_receipt["particle_source"]["particle_count"]):
            raise ValueError("recorded RF physical volume authority differs from its original population")
    else:
        volume_receipt = _load_volume_snapshot_receipt(volume_snapshot_receipt_path, source_sha256)
    if volume_receipt is not None and (source_family_path is not None or expected_kinetic_energy_ev is not None):
        raise ValueError("volume-source receipt cannot be combined with an energy override")
    _, operating_point, source_family_sha256 = _load_operating_point(source_family_path, operating_point_id)
    if expected_source_family_sha256 is not None:
        if source_family_sha256 is None:
            raise ValueError("expected source-family SHA-256 requires a source family")
        if source_family_sha256 != expected_source_family_sha256.upper():
            raise ValueError("source-family SHA-256 differs from the frozen runner input")
    source_plane = float(transport_observations(resolved)["release_plane_z_mm"])
    expected_charge = int(resolved["particle_source"]["charge_state"])
    energy_model = (
        operating_point["kinetic_energy_eV"]
        if operating_point is not None
        else resolved["particle_source"]["energy_model"]
    )
    if expected_kinetic_energy_ev is not None:
        expected_kinetic_energy_ev = float(expected_kinetic_energy_ev)
        if not math.isfinite(expected_kinetic_energy_ev) or expected_kinetic_energy_ev <= 0.0:
            raise ValueError("expected kinetic energy must be finite and positive")
        if operating_point is not None:
            raise ValueError("campaign source-energy override cannot replace an operating point")
        energy_model = {
            "kind": "monoenergetic",
            "kinetic_energy_eV": expected_kinetic_energy_ev,
        }
    expected_mass = (
        float(operating_point["mass_amu"])
        if operating_point is not None
        else float(release["species"]["mass_amu"])
        if release is not None
        else None
    )
    if operating_point is not None and int(operating_point["charge_state"]) != expected_charge:
        raise ValueError("source-family operating-point charge differs from resolved design")
    current_volume = volume_receipt is not None and volume_receipt["schema_version"] == 2
    uses_typed_table = recorded or paired_table or release is not None or current_volume
    if uses_typed_table and not recorded:
        rows = read_release_state_table(path)
        if file_sha256(path).upper() != source_sha256:
            raise ValueError("release receipt state table changed during validation")
    elif not uses_typed_table:
        if path.suffix == ".parquet":
            raise ValueError("Parquet source requires an explicit current release, paired bundle or volume receipt")
        with io.StringIO(source_bytes.decode("utf-8-sig"), newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames != COLUMNS:
                raise ValueError(f"canonical particle source columns differ: {reader.fieldnames}")
            rows = list(reader)
    if not rows:
        raise ValueError("canonical particle source is empty")
    # Sample size is a run-control choice.  The source boundary only needs a
    # non-empty, fully identified particle table; formal evidence applies its
    # own standard-N qualification separately.
    validate_positive_particle_count(len(rows))
    particle_ids: set[int] = set()
    masses: set[float] = set()
    energies: list[float] = []
    for row in rows:
        particle_id = int(row["particle_id"])
        if particle_id in particle_ids:
            raise ValueError(f"duplicate particle_id: {particle_id}")
        particle_ids.add(particle_id)
        values = [float(row[name]) for name in COLUMNS[1:-1]]
        if not all(math.isfinite(value) for value in values):
            raise ValueError(f"particle {particle_id} contains a non-finite value")
        if comsol_domain is not None:
            x, y, z = (float(row[name]) for name in ("x_mm", "y_mm", "z_mm"))
            low, high, radius = (comsol_domain[name] for name in ("z_min_mm", "z_max_mm", "radius_mm"))
            if not low <= z <= high:
                raise ValueError(f"COMSOL source particle {particle_id} outside numerical_domain: z_mm={z!r} not in [{low!r}, {high!r}]")
            radial_inside = (abs(x) <= radius and abs(y) <= radius if comsol_domain["shape"] == "box"
                             else x*x + y*y <= radius*radius)
            if not radial_inside:
                raise ValueError(f"COMSOL source particle {particle_id} outside numerical_domain: x_mm={x!r}, y_mm={y!r}, {comsol_domain['shape']} radius/half_width_mm={radius!r}")
        mass = float(row["mass_amu"])
        charge = int(row["charge_state"])
        if mass <= 0 or charge == 0:
            raise ValueError(f"particle {particle_id} has invalid mass or charge")
        if expected_mass is not None and mass != expected_mass:
            raise ValueError(
                f"particle {particle_id} mass differs from "
                + ("release spec" if release is not None else "operating point")
            )
        if charge != expected_charge:
            raise ValueError(f"particle {particle_id} charge differs from resolved design")
        if volume_receipt is None:
            if abs(float(row["z_mm"]) - source_plane) > 1e-12:
                raise ValueError(f"particle {particle_id} source plane differs from resolved design")
        else:
            geometry = volume_receipt["geometry_mm"]
            dx = float(row["x_mm"]) - float(geometry["center_x_mm"])
            dy = float(row["y_mm"]) - float(geometry["center_y_mm"])
            half_length = float(geometry["axial_length_mm"]) / 2.0
            if (
                dx * dx + dy * dy > float(geometry["radius_mm"]) ** 2 + 1e-12
                or abs(float(row["z_mm"]) - float(geometry["center_z_mm"])) > half_length + 1e-12
                or float(row["birth_time_s"]) != float(volume_receipt["snapshot_time_s"])
            ):
                raise ValueError(f"particle {particle_id} differs from the authorized source volume")
        if float(row["birth_time_s"]) < 0:
            raise ValueError(f"particle {particle_id} has a negative source clock")
        energy_ev = kinetic_energy_ev(
            mass,
            *(float(row[name]) for name in ("vx_m_s", "vy_m_s", "vz_m_s")),
        )
        if volume_receipt is None:
            _validate_energy(
                particle_id,
                energy_ev,
                energy_model,
                operating_point=operating_point is not None,
            )
        elif not (
            float(volume_receipt["kinetic_energy_eV"]["minimum"]) - ENERGY_BOUND_TOLERANCE_EV
            <= energy_ev
            <= float(volume_receipt["kinetic_energy_eV"]["maximum"]) + ENERGY_BOUND_TOLERANCE_EV
        ):
            raise ValueError(f"particle {particle_id} energy differs from the authorized source volume")
        energies.append(energy_ev)
        masses.add(mass)
    if release is not None and len(rows) != release["particle_count"]:
        raise ValueError("materialized source population differs from frozen release spec")
    if len(masses) != 1:
        raise ValueError("canonical particle source contains multiple masses")
    if particle_ids != set(range(1, len(rows) + 1)):
        raise ValueError("canonical particle IDs must be contiguous from 1 through N")
    metadata = {
        "schema_version": 1,
        "role": "multipole_canonical_particle_source_metadata",
        "source_sha256": source_sha256,
        "source_storage_format": RELEASE_STATE_TABLE_FORMAT if uses_typed_table else "csv",
        "parent_resolved_design_sha256": resolved["resolved_sha256"],
        "particle_count": len(rows),
        "mass_amu": masses.pop(),
        "charge_state": expected_charge,
        "source_plane_z_mm": source_plane if volume_receipt is None else None,
        "source_volume_snapshot": volume_receipt is not None,
        "energy_model": (energy_model if volume_receipt is None else volume_receipt["velocity_distribution"]),
        "energy_model_authority": (
            "continuous_axial_volume_source_receipt"
            if volume_receipt is not None
            else "phase_matched_source_proof"
            if phase_proof is not None
            else "explicit_kinetic_energy_constraint"
            if expected_kinetic_energy_ev is not None
            else "resolved_design_or_operating_point"
        ),
        "operating_point_binding": (
            {
                "operating_point_id": operating_point_id,
                "source_family_sha256": source_family_sha256,
            }
            if source_family_path is not None
            else None
        ),
        "sample_energy_statistics_eV": {
            "minimum": min(energies),
            "maximum": max(energies),
            "mean": sum(energies) / len(energies),
        },
        "energy_validation_tolerance_eV": ENERGY_BOUND_TOLERANCE_EV,
    }
    if recorded:
        metadata["recorded_source_receipt_sha256"] = expected_recorded_receipt_sha256
        metadata["recorded_origin"] = recorded_receipt["recorded_origin"]
    if phase_proof is not None:
        metadata['phase_matched_source'] = {
            'proof_sha256': hashlib.sha256(phase_proof_path.read_bytes()).hexdigest().upper(),
            'baseline_source_sha256': phase_proof['baseline_source_sha256'],
            'derived_source_sha256': phase_proof['derived_source_sha256'],
            'baseline_frequency_Hz': phase_proof['baseline_frequency_Hz'],
            'candidate_frequency_Hz': phase_proof['candidate_frequency_Hz'],
            'target_kinetic_energy_eV': expected_kinetic_energy_ev,
            'rf_phase_invariance': phase_proof['rf_phase_invariance'],
            'n1000_reference_sha256': phase_proof['particle_count_policy'].get('n1000_reference_sha256'),
        }
        if 'reference_verification' in phase_proof:
            metadata['phase_matched_source']['reference_verification'] = phase_proof['reference_verification']
    if comsol_domain is not None:
        metadata["comsol_domain_validation"] = dict(status="inside_declared_numerical_domain", particle_count=len(rows), **comsol_domain)
    return metadata, rows


def validate_source(
    path: Path,
    resolved: dict[str, Any],
    **options: Any,
) -> dict[str, Any]:
    """Return source metadata; validation options match load_validated_source."""
    return load_validated_source(path, resolved, **options)[0]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--solver", choices=("comsol", "simion"))
    parser.add_argument("--resolved-design", required=True, type=Path)
    parser.add_argument("--source-family", type=Path)
    parser.add_argument("--operating-point")
    parser.add_argument("--expected-source-family-sha256")
    parser.add_argument("--canonical-table-format", choices=(RELEASE_STATE_TABLE_FORMAT,))
    parser.add_argument("--expected-paired-table-sha256")
    parser.add_argument("--recorded-source-receipt", type=Path)
    parser.add_argument("--expected-recorded-receipt-sha256")
    parser.add_argument("--expected-kinetic-energy-ev", type=float)
    parser.add_argument("--volume-snapshot-receipt", type=Path)
    parser.add_argument("--phase-proof", type=Path)
    parser.add_argument("--phase-baseline", type=Path)
    parser.add_argument("--phase-reference", type=Path)
    parser.add_argument("--phase-reference-relationship", choices=("prefix", "same_source", "same_particle_ids"))
    parser.add_argument("--release-spec", type=Path)
    parser.add_argument("--release-receipt", type=Path)
    parser.add_argument("--materialize-release", action="store_true")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    resolved = json.loads(args.resolved_design.read_text(encoding="utf-8-sig"))
    if args.materialize_release:
        if args.release_spec is None or args.release_receipt is None:
            parser.error("materialize-release requires the frozen release spec and output receipt")
        if any(
            value is not None
            for value in (
                args.source_family,
                args.operating_point,
                args.expected_source_family_sha256,
                args.canonical_table_format,
                args.expected_paired_table_sha256,
                args.recorded_source_receipt,
                args.expected_recorded_receipt_sha256,
                args.expected_kinetic_energy_ev,
                args.volume_snapshot_receipt,
                args.phase_proof,
                args.phase_baseline,
                args.phase_reference,
                args.phase_reference_relationship,
            )
        ):
            parser.error("release spec cannot be combined with another source authority or transform")
        materialize_source_release(args.release_spec, args.source, args.release_receipt, resolved)
    from msplatform.io.manifest_records import file_record, guarded_input_records
    read_paths = [args.source, args.resolved_design, args.source_family, args.volume_snapshot_receipt,
                  args.release_spec, args.release_receipt, args.phase_proof, args.phase_baseline,
                  args.phase_reference, args.recorded_source_receipt]
    with guarded_input_records([file_record(path) for path in read_paths if path is not None],
                               output_paths=(args.output,)):
        metadata = validate_source(
            args.source,
            resolved,
            solver=args.solver,
            source_family_path=args.source_family,
            operating_point_id=args.operating_point,
            expected_source_family_sha256=args.expected_source_family_sha256,
            canonical_table_format=args.canonical_table_format,
            expected_paired_table_sha256=args.expected_paired_table_sha256,
            recorded_source_receipt_path=args.recorded_source_receipt,
            expected_recorded_receipt_sha256=args.expected_recorded_receipt_sha256,
            expected_kinetic_energy_ev=args.expected_kinetic_energy_ev,
            volume_snapshot_receipt_path=args.volume_snapshot_receipt,
            phase_proof_path=args.phase_proof,
            phase_baseline_path=args.phase_baseline,
            phase_reference_path=args.phase_reference,
            phase_reference_relationship=args.phase_reference_relationship,
            release_spec_path=args.release_spec,
            release_receipt_path=args.release_receipt,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(f"MULTIPOLE_CANONICAL_SOURCE=PASS PARTICLES={metadata['particle_count']} SHA256={metadata['source_sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
