"""Plot recorded dual-cone SIMION trajectories without modifying source evidence."""
from __future__ import annotations
import json
import math
from collections import defaultdict
from importlib.resources import files
from pathlib import Path
from msplatform.adapters.simion.dual_cone_trajectory import trajectory_tracks, read_terminal_rows
from msplatform.analysis.dual_cone_trajectory import axial_reach_profile, classify_terminal_rows
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record


def _exclude_output(output, sources):
    for source in sources:
        if output.resolve() == source.resolve() or (
                output.exists() and source.exists() and output.samefile(source)):
            raise ValueError("projection output must not overwrite an input")


def run_projection(*, trajectory: Path, final_state: Path, output: Path, placement: Path | None,
                   geometry: Path | None = None, numerics: Path | None = None) -> Path:
    """Render explicitly selected historical raw evidence without changing it."""
    package = files("msplatform.components.dual_cone_tandem_quadrupole").joinpath("config")
    geometry = geometry or Path(str(package.joinpath("resolved_geometry.json")))
    numerics = numerics or Path(str(package.joinpath("simion_solver_numerics.json")))
    sources = [source for source in (trajectory, final_state, placement, geometry, numerics)
               if source is not None]
    _exclude_output(output, sources)
    records = [file_record(source) for source in dict.fromkeys(path.resolve(strict=True) for path in sources)]
    with guarded_input_records(records, output_paths=(output,)):
        from msplatform.adapters.simion.dual_cone_geometry import device_placement
        resolved = json.loads(geometry.read_text(encoding="utf-8"))
        pose = device_placement(resolved, json.loads(numerics.read_text(encoding="utf-8")),
                                None if placement is None else json.loads(placement.read_text(encoding="utf-8-sig")))
        tracks = trajectory_tracks(trajectory, pose)
        groups, missing = classify_terminal_rows(read_terminal_rows(final_state), set(tracks))
        return _render_projection(output, resolved, tracks, groups, missing, source_records=records)


def project_published_trajectory(*, manifest_path: Path, artifact_root: Path, output: Path) -> Path:
    """Render one current dual-cone Store trajectory from its sealed typed evidence."""
    from msplatform.adapters.simion.dual_cone_geometry import device_placement
    from msplatform.contracts.rigid_transform import FramedPosition
    from msplatform.execution.native_source_guard import guard_store_manifests, registered_store_stage
    from msplatform.io.manifest_records import sealed_manifest_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.particle_data import read_particle_data
    from msplatform.results.trajectory_product import read_trajectory_product, trajectory_particle_tracer
    from msplatform.storage import ArtifactStore

    root = artifact_root.resolve(strict=True)
    if not (root / ".msplatform-store").is_file() or not (root / "catalog.sqlite").is_file():
        raise ValueError("projection requires its existing owning ArtifactStore")
    if output.resolve().is_relative_to(root):
        raise ValueError("projection output must be outside its ArtifactStore")
    manifest = file_record(manifest_path.resolve(strict=True), "required_evidence")
    store = ArtifactStore(root)
    manifest_path, asset_id, stage = registered_store_stage(store, manifest)
    if stage[1] != "ready":
        raise ValueError("projection requires a ready dual-cone Store trajectory")
    with guard_store_manifests(store, [manifest]) as assets:
        if assets != (asset_id,):
            raise ValueError("projection trajectory differs from its Store owner")
        product = read_trajectory_product({"manifest": manifest, "product_id": "trajectory"})
        metadata = product.metadata
        if (product.product_schema_version != 2 or trajectory_particle_tracer(product) != "simion"
                or metadata.get("model") != "dual_cone_sds_gas_assisted_transport"):
            raise ValueError("projection requires a current dual-cone SIMION trajectory")

        receipt = load_json_object(product.data_path("preparation_receipt"))
        if (type(receipt.get("schema_version")) is not int
                or (receipt["schema_version"], receipt.get("role"), receipt.get("project_id"), receipt.get("mode"),
                    receipt.get("trajectory_authority"), receipt.get("collision_model")) != (
                    1, "dual_cone_simion_preparation_receipt", "dual_cone_tandem_quadrupole", "gas_assisted_transport",
                    "simion", "simion_official_collision_sds")):
            raise ValueError("projection requires the current frozen dual-cone preparation")
        closure_records = [manifest, product.data_record("preparation_receipt")]
        indexes = {}
        def prepared(name, filename):
            path = manifest_path.parent / "transport" / "input" / filename
            source = receipt["inputs"][name]
            signed = sealed_manifest_record(manifest_path, path, indexes=indexes)
            if (path.resolve(strict=True) != path or Path(source["frozen_path"]).resolve(strict=True) != path
                    or source["bytes"] != signed["bytes"] or source["sha256"].upper() != signed["sha256"].upper()):
                raise ValueError("projection preparation source differs from its sealed identity")
            closure_records.append({**signed, "path": str(path)})
            return path

        geometry = prepared("resolved_geometry", "resolved_geometry.json")
        numerics = prepared("simion_solver_numerics", "simion_solver_numerics.json")
        raw_pose = metadata.get("placement")
        if raw_pose is not None:
            pose_path = product.data_path("placement")
            closure_records.append(product.data_record("placement"))
            if load_json_object(pose_path) != raw_pose:
                raise ValueError("projection pose differs from its frozen identity")
        directory = manifest_path.parent / "results" / "particle_data"
        for name in ("initial_states.parquet", "terminal_states.parquet", "events.parquet", "trajectories.h5", "execution.json"):
            record = product.data_record("particle_data_" + name.replace(".", "_"))
            if Path(record["path"]).resolve(strict=True) != directory / name:
                raise ValueError("projection particle data differs from its sealed Store paths")
            closure_records.append(record)
        with guarded_input_records(closure_records, output_paths=(output,)):
            resolved = load_json_object(geometry)
            pose = device_placement(resolved, load_json_object(numerics), raw_pose)
            data = read_particle_data(directory)
            if (data["metadata"]["frame_id"] != pose.to_frame_id
                    or (raw_pose is not None and metadata.get("frame_id") != pose.to_frame_id)
                    or data["execution_status"] != "succeeded" or data["data_integrity"]["status"] != "complete"
                    or data["data_integrity"]["detector_observation"]["status"] != "not_requested"):
                raise ValueError("projection requires complete, frame-bound original transport without detector claims")
            if (metadata.get("mother_count"), metadata.get("execution_count")) != (
                    len(data["initial_states"]), len(data["terminal_states"])):
                raise ValueError("projection cohort differs from its Store trajectory")
            tracks = defaultdict(lambda: ([], []))
            inverse = pose.inverse()
            for pid, metres in zip(data["trajectories"]["particle_id"], data["trajectories"]["position_m"], strict=True):
                x, y, z = inverse.transform_position(
                    FramedPosition(inverse.from_frame_id, tuple(float(value) * 1000 for value in metres))
                ).coordinates_mm
                tracks[int(pid)][0].append(z)
                tracks[int(pid)][1].append(math.hypot(x, y))
            codes = []
            for terminal in data["terminal_states"]:
                prefix = "dual_cone_program_terminal_code="
                detail = terminal["detail"]
                code = detail.removeprefix(prefix) if isinstance(detail, str) and detail.startswith(prefix) else None
                if (code not in {"0", "1", "2"} or terminal["physical_outcome"] != "unknown"
                        or terminal["stop_reason"] != ("time_limit" if code == "2" else "normal")):
                    raise ValueError("projection terminal lacks its verified dual-cone Program code")
                codes.append({"ion_number": terminal["particle_id"], "splat": code})
            groups, missing = classify_terminal_rows(codes, set(tracks))
            return _render_projection(output, resolved, tracks, groups, missing, source_records=closure_records)


def _render_projection(output, resolved, tracks, groups, unsampled_terminal_count, *, source_records):
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.ticker import MaxNLocator

    geometry = resolved["geometry_mm"]
    stage_2_end = float(geometry["stage_2_round_quadrupole"]["downstream_flat_end_z_mm"])
    plate = geometry["downstream_aperture_plate"]
    plate_up = float(plate["upstream_face_z_mm"])
    plate_down = float(plate["downstream_face_z_mm"])
    endpoint = float(plate["downstream_observation_end_z_mm"])

    full_limits = (-2.0, endpoint)
    figure, axes = plt.subplots(3, 1, figsize=(11, 9.5), constrained_layout=True)
    for axis, limits in zip(axes[:2], [full_limits, (100.0, endpoint)]):
        for name, label, color, style in (
            ("arrived", "terminal plane", "#0072B2", "solid"),
            ("unknown", "unknown or missing final state", "#777777", "dotted"),
            ("timeout", "time limit", "#E69F00", "dashed"),
            ("coverage_loss", "gas-support loss", "#D55E00", "dashdot"),
        ):
            segments = [list(zip(*tracks[ion])) for ion in sorted(groups[name])]
            axis.add_collection(LineCollection(segments, colors=color, linestyles=style,
                alpha=0.32, linewidths=0.65, label=label))
        axis.axvline(stage_2_end, color="#555555", linestyle="--", linewidth=1.0)
        axis.axvspan(plate_up, plate_down, color="#756bb1", alpha=0.25)
        axis.axhline(float(plate["aperture_radius_mm"]), color="#756bb1",
                     linestyle=":", linewidth=1.0)
        axis.set_xlim(*limits)
        axis.set_ylim(bottom=0)
        axis.grid(alpha=0.2)
        axis.set_ylabel("radial distance r (mm)")
    axes[0].set_title(
        f"SIMION N2/SDS sampled trajectories (N={len(tracks)}; "
        f"terminal rows without tracks={unsampled_terminal_count}); "
        "physical wall loss is not separately identified"
    )
    axes[0].legend()
    axes[1].set_title(
        f"Downstream detail: rod end {stage_2_end:.12g} mm, aperture plate {plate_up:.12g}–{plate_down:.12g} mm"
    )
    reach_edges, reach_counts = axial_reach_profile(tracks, *full_limits)
    axes[2].stairs(reach_counts, reach_edges, color="#0072B2", linewidth=1.5)
    axes[2].axvline(stage_2_end, color="#555555", linestyle="--", linewidth=1.0)
    axes[2].axvspan(plate_up, plate_down, color="#756bb1", alpha=0.25)
    axes[2].set_xlim(*full_limits)
    axes[2].set_ylim(0, max(1, max(reach_counts, default=0)) * 1.05)
    axes[2].yaxis.set_major_locator(MaxNLocator(integer=True))
    axes[2].grid(alpha=0.2)
    axes[2].set_ylabel("ions reaching z, N")
    axes[2].set_title("Axial reach: unique ions with maximum sampled z at or beyond position")
    axes[2].set_xlabel("device z (mm)")
    try:
        for record in source_records:
            verify_record('projection input after reading', record)
        output.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(output, dpi=180)
    finally:
        plt.close(figure)
    return output.resolve()
