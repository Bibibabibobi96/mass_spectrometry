"""Read exact recorded IP–prism focus observations, retaining original lifetimes and physics identity."""
from __future__ import annotations
import copy
import json
from pathlib import Path
import numpy as np
from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.results.ip_prism_records import read_particle_rows
from msplatform.results.ip_prism_contacts import _validate_lens_contacts
from msplatform.io.file_identity import file_sha256

def _load_case_events(run: Path, spec: dict, planes: list[dict]) -> dict:
    """Validate the complete source/event cohort without reading dense samples."""
    directory = run / spec["directory"]
    events = read_particle_rows(directory / "events.csv", states=True)
    births = phase_space.index_particle_rows([r for r in events if r["event"] == "birth"], "births")
    terminals = phase_space.index_particle_rows([r for r in events if r["event"] == "terminal"], "terminals")
    census = phase_space.index_particle_rows(read_particle_rows(run / spec["source_census_csv"]), "mother census")
    source = phase_space.index_particle_rows(read_particle_rows(run / spec["source_csv"]), "component source")
    if len(census) != spec["mother_count"] or len(births) != spec["source_count"] or births.keys() != terminals.keys() or births.keys() != source.keys() or not births.keys() <= census.keys():
        raise ValueError("Source/birth/terminal/mother census mismatch")
    phase_space.validate_recorded_source_projection([dict(births=births, case=spec)], source, spec["mass_u"])
    names = {p["name"] for p in planes}
    if any(r["event"] not in {"birth", "plane", "terminal"} or (r["event"] == "plane" and r["reason"] not in names) for r in events):
        raise ValueError("Unknown event or observation plane")
    by_plane = {p["name"]: phase_space.index_particle_rows([r for r in events if r["event"] == "plane" and r["reason"] == p["name"]], p["name"]) for p in planes}
    for p in planes:
        for row in by_plane[p["name"]].values():
            serial = 8*np.finfo(float).eps*max(1., abs(p["z_mm"]))
            if row["vz_mm_us"] >= 0 or abs(row["z_mm"]-p["z_mm"]) > serial:
                raise ValueError("Global plane coordinate/direction mismatch")
    if any(r["reason"] not in {"reached_exit", "solver_stop", "timeout", "lens_contact"} for r in terminals.values()):
        raise ValueError("Unknown terminal reason")
    _validate_lens_contacts(directory, terminals)
    if set(by_plane["p1_exit"]) != {i for i, r in terminals.items() if r["reason"] == "reached_exit"}:
        raise ValueError("Exit/terminal disagreement")
    for row in events:
        pid = row["particle_id"]
        if pid not in births or not births[pid]["t_us"] <= row["t_us"] <= terminals[pid]["t_us"]:
            raise ValueError("Event outside canonical particle lifetime")
    return dict(case=spec, births=births, terminals=terminals, planes=by_plane, census=census, events=events)


def _load_case(run: Path, spec: dict, planes: list[dict]) -> dict:
    cohort = _load_case_events(run, spec, planes)
    births, terminals, by_plane, census = (cohort[k] for k in ("births", "terminals", "planes", "census"))
    directory = run / spec["directory"]
    events = cohort["events"]
    samples = read_particle_rows(directory / "samples.csv", states=True)
    tracks, raw_tracks, overshoots = {}, {}, []
    for pid, birth in births.items():
        terminal = terminals[pid]
        observations = [r for r in samples if r["particle_id"] == pid]
        if any(r["t_us"] < birth["t_us"] for r in observations):
            raise ValueError("Sample before birth")
        late = [r for r in observations if r["t_us"] > terminal["t_us"]]
        for row in late:
            serial = 8*np.finfo(float).eps*max(abs(row["t_us"]), abs(terminal["t_us"]))
            delta = row["t_us"]-terminal["t_us"]
            bounded = (len(late) == 1 and terminal["reason"] == "reached_exit"
                       and row is observations[-1] and row["vz_mm_us"] < 0
                       and row["z_mm"] < terminal["z_mm"]
                       and delta <= spec["maximum_step_us"]+serial)
            overshoots.append(dict(row, case_id=spec["case_id"], terminal_t_us=terminal["t_us"],
                                   delta_after_terminal_us=delta, maximum_step_us=spec["maximum_step_us"],
                                   serialization_bound_us=serial, bounded_interpolation_halo=bounded,
                                   qualification="actual observation retained; excluded from canonical lifetime and normal crossings"))
        raw_tracks[pid] = sorted([birth, *observations, terminal], key=lambda r: r["t_us"])
        lifetime = [birth, *[r for r in observations if r["t_us"] <= terminal["t_us"]], terminal]
        lifetime.sort(key=lambda r: r["t_us"])
        tracks[pid] = list({r["t_us"]: r for r in lifetime}.values())
    for row in events:
        pid = row["particle_id"]
        if pid not in births or not births[pid]["t_us"] <= row["t_us"] <= terminals[pid]["t_us"]:
            raise ValueError("Event outside canonical particle lifetime")
    if any(r["particle_id"] not in births for r in samples):
        raise ValueError("Sample with unknown particle ID")
    return dict(case=spec, births=births, terminals=terminals, planes=by_plane, tracks=tracks,
                census=census, raw_tracks=raw_tracks, overshoots=overshoots)


def contour_projection_paths(resolved: dict) -> dict[str, Path]:
    """Locate the compiler's frozen per-source held-voltage projections.

    The producer assigns source_01 etc by first source_run occurrence. Absolute
    case directories retain the original producer's simion/case_XX location in
    recorded analysis. Paths locate evidence; their spelling is not physics.
    """
    source_order = list(dict.fromkeys(case["source_run"] for case in resolved["cases"]))
    paths = {}
    for index, source in enumerate(source_order, 1):
        roots = set()
        for case in resolved["cases"]:
            if case["source_run"] != source:
                continue
            directory = Path(case["directory"])
            if not directory.is_absolute() or directory.parent.name != "simion":
                raise ValueError("contour case directory must identify the absolute producer simion/case location")
            roots.add(directory.parent.parent)
        if len(roots) != 1:
            raise ValueError("one original contour producer required per frozen source")
        paths[source] = roots.pop()/"inputs/native_sources"/f"source_{index:02d}"/"provider_voltage_projection.json"
    return paths


def _comparison_identity(run: Path, resolved: dict, spec: dict) -> dict:
    """Compare actual frozen physics/source/pose, never labels or field paths.

    Historical frozen nine-case inputs predate the optional physical-aperture
    field; absence denotes no added plate and is independently represented by
    the actual CSG. No absent file or hash is replaced with a synthetic identity.
    """
    prepared = json.loads((run/Path(spec["directory"])/"geometry.json").read_text(encoding="utf-8-sig"))
    geometry = copy.deepcopy(prepared["geometry"])
    for aperture in geometry.get("aperture_electrodes", []):
        aperture.pop("grid_representation", None)
        # The longer axial GEM cutting tool removes coincident endcaps; it is
        # compiler metadata, not a change to the finite physical CSG hole.
        aperture.pop("gem_subtraction", None)
    projection = json.loads(contour_projection_paths(resolved)[spec["source_run"]].read_text(encoding="utf-8-sig"))
    identity = {key: spec[key] for key in ("distance_mm", "exit_z_mm", "delta_z_mm", "gap_mm",
        "source_epoch_us", "pulse_time_us", "mass_u", "charge_state", "source_count", "mother_count")}
    identity.update(source_sha256=file_sha256(run/Path(spec["source_csv"])),
                    census_sha256=file_sha256(run/Path(spec["source_census_csv"])),
                    source_registration=resolved["contract"]["source_registration"],
                    physical_aperture=spec.get("physical_aperture"), geometry=geometry,
                    prism_voltage_v=resolved["prism_voltage_v"],
                    electrode_collision_model=(resolved["contract"]["electrode_collision_model"]
                        if resolved["contract"]["schema_version"] == 6 else "native_pa"),
                    held_ip_voltage={key: projection[key] for key in ("values_v15", "evaluation_time_us", "basis")})
    return identity


def _numerical_case_pairs(run: Path, resolved: dict, cases: list[dict]) -> list[tuple[dict, dict]]:
    identities = [_comparison_identity(run, resolved, case["case"]) for case in cases]
    return [(first, second) for i, first in enumerate(cases) for j, second in enumerate(cases[i+1:], i+1)
            if identities[i] == identities[j]]
