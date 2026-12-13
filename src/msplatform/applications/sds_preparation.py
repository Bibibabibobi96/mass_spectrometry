"""Prepare declared SDS physical controls, without a solver or execution owner."""
from __future__ import annotations
from contextlib import ExitStack, contextmanager
import hashlib
from importlib.resources import files
from typing import Any
from msplatform.io.manifest_records import freeze_file
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.contracts.particle_physics import REFERENCE_DATASET_SHA256, kinetic_energy_ev
from msplatform.particle_release.release import generate_release_states
from msplatform.particle_release.source_rows import transform_source_rows
from msplatform.adapters.simion.particle_source_wire import render_standard_beams, render_source_states
from msplatform.adapters.simion import dual_cone_geometry, dual_cone_grid
from msplatform.adapters.simion.dual_cone_geometry import render_gem
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.applications.sds_runtime_source import _load, validate_runtime_manifest
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from msplatform.inputs.sds_preparation import C0InputPreparationRequest, SDSUniformInputPreparationRequest
from msplatform.adapters.simion.dual_cone_input_files import SDS_FILES, _render_run_config
from msplatform.adapters.simion.dual_cone_grid import device_to_workbench_offsets
from msplatform.adapters.simion.dual_cone_geometry import device_placement, compile_geometry_grid
from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
from msplatform.assembly.dual_cone_source_placement import source_placement
from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
    project_dual_cone_flow_science, project_dual_cone_transport_science, resolve_dual_cone_conditions,
    require_sds_positive_ion,
)
from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import parse_json_object


@contextmanager
def _inputs(request, artifact_store):
    paths = {name: value.resolve(strict=True) for name, value in vars(request).items()
             if value is not None and name not in {"output_dir", "collision_sds_dir"}}
    if isinstance(request, SDSUniformInputPreparationRequest):
        root = request.collision_sds_dir.resolve(strict=True)
        for name in SDS_FILES:
            if not (root / name).is_file():
                raise ValueError("SIMION official collision_sds closure is incomplete: " + name)
            paths["sds_" + name] = root / name
    output = request.output_dir.resolve()
    if artifact_store is not None and output.is_relative_to(artifact_store.root):
        raise ValueError("pure preparation output must be outside the immutable Store")
    if any(path.is_relative_to(output) for path in paths.values()):
        raise ValueError("preparation output must not contain a selected input")
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise FileExistsError("preparation requires an absent or empty output directory: " + str(output))
    with ExitStack() as stack:
        for path in paths.values():
            record = file_record(path, "required_evidence")
            stack.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"],
                                                      expected_sha256=record["sha256"]))
        yield paths


def _document(path, role):
    result = parse_json_object(path.read_bytes(), source=str(path))
    if result.get("role") != role:
        raise ValueError("unexpected contract role: " + str(path))
    return result


def _values(request, paths):
    resolved = _document(paths["resolved_path"], "dual_cone_tandem_quadrupole_resolved_geometry")
    numerics = _document(paths["numerics_path"], "dual_cone_simion_solver_numerics")
    science_author = _document(paths["science_path"], "dual_cone_simion_ion_transport_science")
    interface = _document(paths["interface_path"], "dual_cone_simion_gas_field_interface")
    environment_bytes = paths["environment_path"].read_bytes()
    conditions = resolve_dual_cone_conditions(parse_json_object(environment_bytes,
        source=str(paths["environment_path"])), resolved)
    science = project_dual_cone_transport_science(science_author, conditions)
    if science.get("trajectory_authority") != "simion":
        raise ValueError("SIMION must remain the trajectory authority")
    for name in ("sample_interval_us", "maximum_step_us"):
        value = numerics["trajectory"].get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("SIMION trajectory " + name + " must be explicit, positive and finite")
    placement = (parse_json_object(paths["placement_path"].read_bytes(), source=str(paths["placement_path"]))
                 if request.placement_path is not None else None)
    if placement is not None:
        placement = device_placement(resolved, numerics, placement).to_contract()
    return dict(output_dir=request.output_dir, resolved=resolved, numerics=numerics, science=science,
        interface=interface, conditions=conditions, environment_bytes=environment_bytes,
        resolved_path=paths["resolved_path"], numerics_path=paths["numerics_path"],
        science_path=paths["science_path"], interface_path=paths["interface_path"], placement=placement,
        gas_science_path=None, gas_science=None, source_spec_path=None, gas_field_manifest=None,
        validated_gas=None, validated_sds_root=None, producer=None, gas_field=None, gas_metadata=None,
        materialize_geometry=True, model_projection=None, source_to_device=None, source_world=None,
        source_registration=None, simion_exe=request.simion_exe)


def prepare_collisionless_inputs(request: C0InputPreparationRequest, *, artifact_store=None):
    """Retain the existing conservative C0 GEM and fixed device-local single ion."""
    if not isinstance(request, C0InputPreparationRequest):
        raise TypeError("expected C0InputPreparationRequest")
    with _inputs(request, artifact_store) as paths:
        values = _values(request, paths)
        grid = compile_geometry_grid(values["resolved"], values["numerics"])
        offsets = device_to_workbench_offsets(values["numerics"])
        for axis, local, offset in zip("xyz", (0., 0., -1.), offsets, strict=True):
            if not 0 <= local + offset <= (grid["n" + axis] - 1) * grid["d" + axis + "_mm"]:
                raise ValueError("C0 source lies outside the explicit PA grid")
        return _materialize_preparation(**values, mode="c0_gem_smoke", physical_model="collisionless_c0")


def prepare_uniform_inputs(request: SDSUniformInputPreparationRequest, *, artifact_store=None):
    """Derive the explicit uniform-rear control from current author facts."""
    if not isinstance(request, SDSUniformInputPreparationRequest):
        raise TypeError("expected SDSUniformInputPreparationRequest")
    with _inputs(request, artifact_store) as paths:
        values = _values(request, paths)
        gas_author = _document(paths["gas_science_path"], "dual_cone_axisymmetric_gas_flow_science_contract")
        gas_science = (project_dual_cone_flow_science(gas_author, values["conditions"])
                       if values["conditions"]["outlet_pressure_pa"] > 0 else gas_author)
        source = _document(paths["source_spec_path"], "repository_particle_release")
        require_sds_positive_ion(source)
        registration = (parse_json_object(paths["source_to_device_path"].read_bytes(),
                        source=str(paths["source_to_device_path"])) if request.source_to_device_path else None)
        if values["placement"] is not None or registration is not None:
            values["placement"] = device_placement(values["resolved"], values["numerics"], values["placement"]).to_contract()
            world, local = source_placement(source, device_placement(values["resolved"], values["numerics"], values["placement"]),
                                            source_to_device=registration)
            values.update(source_world=world, source_registration=local)
        field, metadata = prepare_uniform_rear_gas_field(
            _document(paths["uniform_spec_path"], "dual_cone_uniform_rear_gas_field"),
            interface=values["interface"], environment_author=json.loads(values["environment_bytes"]),
            geometry=values["resolved"],
            **{name + "_record": file_record(paths[key], "required_evidence") for name, key in (
                ("environment", "environment_path"), ("geometry", "resolved_path"),
                ("spec", "uniform_spec_path"), ("interface", "interface_path"))})
        output = request.output_dir.resolve()
        output.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="sds-uniform-wire-", dir=output) as temporary:
            runtime, manifest_path = Path(temporary) / "field.lua", Path(temporary) / "manifest.json"
            manifest = materialize_gas_runtime(field, runtime, manifest_path, manifest_metadata=metadata)
            values.update(gas_science_path=paths["gas_science_path"], gas_science=gas_science,
                source_spec_path=paths["source_spec_path"], source_to_device=registration,
                gas_field_manifest=manifest_path, validated_gas=(manifest, runtime),
                validated_sds_root=request.collision_sds_dir.resolve(strict=True))
            return _materialize_preparation(**values, mode="gas_assisted_transport",
                                            physical_model="prescribed_uniform_rear_sds",
                                            uniform_spec_path=paths["uniform_spec_path"])

def read_sds_source_states(source_spec_path: Path) -> tuple[list[dict], dict]:
    """Derive exact author-frame states and receipt from the frozen release."""
    spec = _load(source_spec_path, "repository_particle_release")
    rows = generate_release_states(spec)
    ordered_ids = [row["particle_id"] for row in rows]
    return rows, {
        "schema_version": 1,
        "role": "sds_source_release_receipt",
        "status": "generated",
        "frame_id": spec["frame_id"],
        "particle_count": len(rows),
        "mother_particle_count": spec["mother_particle_count"],
        "release_spec": spec,
        "release_spec_sha256": canonical_json_sha256(spec),
        "state_identity": {
            "ordered_particle_ids_sha256": canonical_json_sha256(ordered_ids),
            "canonical_states_sha256": canonical_json_sha256(rows),
        },
    }


def _materialize_gas_source(
    *,
    frozen: Path,
    solver: Path,
    resolved: dict[str, Any],
    gas_science: dict[str, Any],
    numerics: dict[str, Any],
    source_spec_path: Path,
    placement=None,
    source_world=None,
    source_registration=None,
) -> tuple[Path, Path, dict[str, Any]]:
    spec = _load(source_spec_path, "repository_particle_release")
    geometry = spec["geometry"]
    radius = float(geometry["radius_mm"])
    z_max = float(geometry["center_mm"][2]) + 0.5 * float(geometry["height_mm"])
    first_cone = resolved["geometry_mm"]["first_cone"]
    plenum_radius = float(gas_science["geometry_proxy"]["upstream_plenum_radius_mm"])
    from msplatform.contracts.rigid_transform import RigidTransform
    if (source_world is None) != (source_registration is None):
        raise ValueError("resolved source transforms must be supplied together")
    world = (RigidTransform.from_contract(source_world) if isinstance(source_world, dict) else source_world)
    registration = (RigidTransform.from_contract(source_registration)
                    if isinstance(source_registration, dict) else source_registration)
    # Keep the historical author-cylinder constraints in their original frame.
    if registration is None or (registration.rotation == ((1.,0.,0.),(0.,1.,0.),(0.,0.,1.))
                                and registration.translation_mm == (0.,0.,0.)):
        if radius > plenum_radius:
            raise ValueError("cylindrical source radius exceeds the upstream plenum")
        if z_max >= float(first_cone["aperture_reference_z_mm"]):
            raise ValueError("cylindrical source must remain upstream of the first cone inside the PA")

    source_receipt = frozen / "cylindrical_particle_source_receipt.json"
    source_rows, receipt = read_sds_source_states(source_spec_path)
    source_receipt.write_text(json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    offset_x, offset_y, offset_z = device_to_workbench_offsets(numerics)
    beams: list[dict[str, Any]] = []
    states: list[dict[str, Any]] = []
    projected = transform_source_rows(source_rows, world) if registration is not None else None
    local_rows = transform_source_rows(source_rows, registration) if registration is not None else None
    from msplatform.adapters.simion.dual_cone_geometry import compile_geometry_grid
    grid = compile_geometry_grid(resolved, numerics)
    for index, row in enumerate(source_rows):
        local = [float(local_rows[index]["position_"+axis+"_mm"]) if local_rows is not None else float(row[axis+"_mm"]) for axis in "xyz"]
        if (math.hypot(local[0], local[1]) > plenum_radius
                or local[2] >= float(first_cone["aperture_reference_z_mm"])):
            raise ValueError("projected source is outside the device-local upstream plenum")
        for axis, value, offset in zip("xyz", local, (offset_x, offset_y, offset_z), strict=True):
            if not 0. <= value + offset <= (grid["n"+axis]-1)*grid["d"+axis+"_mm"]:
                raise ValueError("projected source lies outside the PA-local grid")
        vx, vy, vz = (float(row[name]) for name in ("vx_m_s", "vy_m_s", "vz_m_s"))
        mass = float(row["mass_amu"])
        energy = kinetic_energy_ev(mass, vx, vy, vz)
        x = offset_x + float(row["x_mm"])
        y = offset_y + float(row["y_mm"])
        z = offset_z + float(row["z_mm"])
        tob = float(row["birth_time_s"]) * 1e6
        if projected is not None:
            target = projected[index]
            x, y, z = (float(target["position_"+axis+"_mm"]) for axis in "xyz")
            vx, vy, vz = (float(target["velocity_"+axis+"_m_s"]) for axis in "xyz")
            tob = float(target["instrument_time_us"])
            energy = float(target["kinetic_energy_eV"])
        beams.append(
            {
                "tob": format(tob, ".15g"),
                "mass": format(mass, ".15g"),
                "charge": int(row["charge_state"]),
                "x": format(x, ".15g"),
                "y": format(y, ".15g"),
                "z": format(z, ".15g"),
                "direction": tuple(format(value, ".15g") for value in (vx, vy, vz)),
                "ke": format(energy, ".15g"),
                "cwf": 1,
                "color": 3,
            }
        )
        states.append(
            {
                "particle_id": int(row["particle_id"]),
                "t": tob,
                "x": x,
                "y": y,
                "z": z,
                "vx": vx / 1000.0,
                "vy": vy / 1000.0,
                "vz": vz / 1000.0,
                "ke": energy,
            }
        )
    fly2 = solver / "gas_source.fly2"
    states_path = solver / "gas_source_states.lua"
    fly2.write_text(render_standard_beams(beams), encoding="utf-8")
    states_path.write_text(render_source_states(states), encoding="utf-8")
    return fly2, states_path, receipt, [row["particle_id"] for row in source_rows]

def _materialize_preparation(
    *, output_dir,
    mode,
    resolved,
    numerics,
    science,
    interface,
    conditions,
    environment_bytes,
    resolved_path,
    numerics_path,
    science_path,
    interface_path,
    gas_science_path,
    gas_science,
    source_spec_path,
    gas_field_manifest,
    validated_gas,
    validated_sds_root,
    producer,
    gas_field,
    gas_metadata,
    materialize_geometry,
    model_projection,
    placement,
    source_to_device,
    source_world,
    source_registration,
    simion_exe,
    physical_model=None,
    uniform_spec_path=None,
    native_exchange_dir=None,
):
    """Write the finite declared wire/receipt closure from already admitted values."""
    program = native_resource_path("dual_cone_gas_assisted_transport.lua")
    rf_kernel = native_resource_path("rf_drive.lua")
    output_dir = output_dir.resolve()
    frozen = output_dir / "input"
    solver = output_dir / "solver" / "simion"
    frozen.mkdir(parents=True, exist_ok=True)
    solver.mkdir(parents=True, exist_ok=True)
    (output_dir / "results").mkdir(parents=True, exist_ok=True)
    gem = solver / "dual_cone_tandem.gem"
    if materialize_geometry:
        gem.write_text(render_gem(resolved, numerics), encoding="utf-8")
    inputs: dict[str, Any] = {
        "resolved_geometry": freeze_file(resolved_path, frozen / "resolved_geometry.json"),
        "simion_solver_numerics": freeze_file(numerics_path, frozen / "simion_solver_numerics.json"),
        "ion_transport_science": freeze_file(science_path, frozen / "ion_transport_science.json"),
        "gas_field_interface": freeze_file(interface_path, frozen / "gas_field_interface.json"),
        "rf_drive_kernel": freeze_file(rf_kernel, solver / "simion_rf_drive.lua"),
        "simion_program": freeze_file(program, solver / "gas_assisted_transport.lua"),
    }
    environment_frozen = frozen / "gas_environment.json"
    with environment_frozen.open("xb") as stream:
        stream.write(environment_bytes)
    inputs["gas_environment"] = {"path": str(environment_frozen.resolve()), "sha256": hashlib.sha256(environment_bytes).hexdigest()}
    for name in ("nitrogen.json", "sds_model.json", "reference.json", "nitrogen_transport_300k.json"):
        source = Path(str(files("msplatform").joinpath("physics/data/" + name)))
        inputs["physics_" + name] = freeze_file(source, frozen / ("physics_" + name))
    if (inputs["physics_nitrogen.json"]["sha256"].lower() != conditions["species_data"]["dataset_sha256"]
            or inputs["physics_sds_model.json"]["sha256"].lower() != conditions["collision_model"]["dataset_sha256"]
            or inputs["physics_nitrogen_transport_300k.json"]["sha256"].lower() != conditions["transport_data"]["dataset_sha256"]
            or inputs["physics_reference.json"]["sha256"].upper() != REFERENCE_DATASET_SHA256):
        raise ValueError("frozen physical datasets differ from the imported authorities")
    transport_view = frozen / "ion_transport_science_resolved.json"
    transport_view.write_text(json.dumps(science, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    inputs["ion_transport_science_resolved"] = {"path": str(transport_view.resolve()), "sha256": file_sha256(transport_view)}

    for name, value in (("placement", placement), ("source_to_device", source_to_device)):
        if value is not None:
            value = value.to_contract() if hasattr(value, "to_contract") else value
            path = frozen / (name + ".json")
            path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            inputs[name] = {"path": str(path), "sha256": file_sha256(path)}
    if materialize_geometry:
        inputs["gem"] = {"path": str(gem), "sha256": file_sha256(gem)}
    if model_projection is not None:
        from msplatform.adapters.simion.dual_cone_model_projection import render_model_stage_configuration

        configuration = solver / "model_drive_configuration.lua"
        configuration.write_text(render_model_stage_configuration(model_projection), encoding="utf-8")
        inputs["model_drive_configuration"] = {"path": str(configuration), "sha256": file_sha256(configuration)}
        for name in ("model_drive.lua", "pulse_timing_hook.lua", "voltage_waveforms.lua"):
            inputs["model_resource_" + name] = freeze_file(native_resource_path(name), solver / name)
    if mode == "c0_gem_smoke":
        source = science["ion"]
        offset_x, offset_y, offset_z = device_to_workbench_offsets(numerics)
        center_x, center_y, z_source = offset_x, offset_y, offset_z - 1.0
        smoke_direction = None
        if placement is not None:
            from msplatform.contracts.rigid_transform import FramedPosition, FramedVector
            transform = device_placement(resolved, numerics, placement)
            center_x, center_y, z_source = transform.transform_position(FramedPosition(transform.from_frame_id, (0,0,-1))).coordinates_mm
            smoke_direction = transform.transform_vector(FramedVector(transform.from_frame_id, (1,0,0))).components
        fly2 = solver / "c0_smoke.fly2"
        fly2.write_text(
            render_standard_beams(
                [
                    {
                        "tob": 0.0,
                        "mass": source["mass_amu"],
                        "charge": source["charge_state"],
                        "x": center_x,
                        "y": center_y,
                        "z": z_source,
                        "ke": source["source_kinetic_energy_ev"],
                        **({"az": 0.0, "el": 0.0} if smoke_direction is None else {"direction": smoke_direction}),
                        "cwf": 1.0,
                        "color": 1,
                    }
                ]
            ),
            encoding="utf-8",
        )
        states = solver / "source_states.lua"
        states.write_text(
            render_source_states(
                [
                    {
                        "particle_id": 1,
                        "t": 0.0,
                        "x": center_x,
                        "y": center_y,
                        "z": z_source,
                        "vx": 0.0,
                        "vy": 0.0,
                        "vz": 0.0,
                        "ke": source["source_kinetic_energy_ev"],
                    }
                ]
            ),
            encoding="utf-8",
        )
        inputs["particle_fly2"] = {"path": str(fly2), "sha256": file_sha256(fly2)}
        inputs["source_states"] = {"path": str(states), "sha256": file_sha256(states)}

    if mode == "gas_assisted_transport":
        if producer is not None:
            paths = producer.data_locations
            gas_field_manifest = frozen / "compiled_gas_field_manifest.json"
            from msplatform.adapters.simion.gas_runtime import materialize_gas_runtime
            materialize_gas_runtime(gas_field, solver / "compiled_gas_field.lua", gas_field_manifest,
                manifest_metadata=gas_metadata)
            validated_gas = validate_runtime_manifest(gas_field_manifest, interface)
            inputs["gas_producer_manifest"] = freeze_file(
                Path(producer.reference["manifest"]["path"]), frozen / "gas_producer_manifest.json"
            )
            for name in ("science", "numerics", "geometry"):
                inputs["gas_producer_" + name] = freeze_file(paths[name], frozen / ("gas_producer_" + name + ".json"))
        assert validated_gas is not None and validated_sds_root is not None
        assert gas_field_manifest is not None
        manifest, runtime = validated_gas
        inputs["collision_sds_binding"] = freeze_file(
            native_resource_path("collision_sds_binding.lua"), solver / "collision_sds_binding.lua"
        )
        if physical_model is None:
            inputs["gas_field_manifest"] = freeze_file(gas_field_manifest, frozen / "gas_field_manifest.json")
        else:
            # This freshly derived runtime has no independent input identity.
            # Bind its one retained native copy, not a deleted temporary path.
            manifest = dict(manifest, runtime_lua=dict(path=str((solver / "gas_field_runtime.lua").resolve()),
                                                       sha256=file_sha256(runtime)))
            if uniform_spec_path is not None:
                spec_copy = frozen / "uniform_rear_gas_field.json"
                inputs["uniform_rear_gas_spec"] = freeze_file(uniform_spec_path, spec_copy)
            destination = frozen / "gas_field_manifest.json"
            destination.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
            inputs["gas_field_manifest"] = {"path": str(destination), "sha256": file_sha256(destination)}
        inputs["gas_field_runtime"] = freeze_file(
            runtime,
            solver / "gas_field_runtime.lua",
            # Embedded gas lookup data is required evidence, not a native solver payload.
            retention_classifier=lambda _path, **_metadata: "required_evidence",
        )
        (solver / "collision_sds").mkdir()
        inputs["simion_official_collision_sds"] = {
            name: freeze_file(validated_sds_root / name, solver / "collision_sds" / name) for name in SDS_FILES
        }
        inputs["gas_field_manifest_identity"] = manifest
        frozen_source_spec = frozen / "cylindrical_particle_source.json"
        inputs["cylindrical_particle_source_spec"] = freeze_file(source_spec_path, frozen_source_spec)
        source_fly2, source_states, source_receipt, source_particle_ids = _materialize_gas_source(
            frozen=frozen,
            solver=solver,
            resolved=resolved,
            gas_science=gas_science,
            numerics=numerics,
            source_spec_path=frozen_source_spec,
            source_world=source_world, source_registration=source_registration,
        )
        inputs["gas_flow_science"] = freeze_file(gas_science_path, frozen / "gas_flow_science.json")
        inputs["cylindrical_particle_source_receipt"] = {
            "path": str((frozen / "cylindrical_particle_source_receipt.json").resolve()),
            "sha256": file_sha256(frozen / "cylindrical_particle_source_receipt.json"),
            "identity": source_receipt,
        }
        inputs["particle_fly2"] = {"path": str(source_fly2), "sha256": file_sha256(source_fly2)}
        inputs["source_states"] = {"path": str(source_states), "sha256": file_sha256(source_states)}

    if mode != "gas_assisted_transport":
        source_particle_ids = [1]

    run_config = solver / "run_config.lua"
    run_config.write_text(
        _render_run_config(
            mode=mode,
            science=science,
            numerics=numerics,
            resolved=resolved,
            solver=solver,
            model_projection=model_projection,
            placement=placement,
            gas_runtime_metadata=manifest if mode == "gas_assisted_transport" else None,
            source_particle_ids=source_particle_ids,
            native_exchange_dir=native_exchange_dir,
        ),
        encoding="utf-8",
    )
    inputs["simion_run_config"] = {"path": str(run_config), "sha256": file_sha256(run_config)}
    if simion_exe is not None:
        executable = simion_exe.resolve(strict=True)
        identity = {
            "geometry": {"resolved_geometry_sha256": inputs["resolved_geometry"]["sha256"]},
            "gem": {"sha256": inputs["gem"]["sha256"]},
            "basis_namespace": "dual_cone_tandem",
            "mesh": numerics["pa"]["cell_mm_xyz"],
            "grid_phase": {"workbench_origin_mm": list(device_to_workbench_offsets(numerics))},
            "surface": numerics["pa"]["surface_enhancement"],
            "simion_identity": {"executable_sha256": file_sha256(executable)},
            "refine_policy": numerics["pa"]["refine_policy"],
            "builder_identity": {"geometry_compiler_sha256": file_sha256(Path(dual_cone_geometry.__file__).resolve()),
                                 "grid_projection_sha256": file_sha256(Path(dual_cone_grid.__file__).resolve())},
        }
        identity_path = frozen / "pa_cache_identity.json"
        identity_path.write_text(json.dumps(identity, indent=2) + "\n", encoding="utf-8")
        inputs["pa_cache_identity"] = {"path": str(identity_path), "sha256": file_sha256(identity_path)}

    # The project receipt retains its existing four-field frozen-input shape.
    # Map the shared API record here rather than maintaining a second copier.
    frozen_records = [record for record in inputs.values() if "source_path" in record]
    frozen_records.extend(inputs.get("simion_official_collision_sds", {}).values())
    for record in frozen_records:
        record["frozen_path"] = record.pop("path")
        del record["exists"]

    receipt = {
        "schema_version": 1,
        "role": "dual_cone_simion_preparation_receipt",
        "project_id": science["project_id"],
        "mode": mode,
        "trajectory_authority": "simion",
        "collision_model": "none" if mode == "c0_gem_smoke" else "simion_official_collision_sds",
        "qualified_evidence": False,
        "inputs": inputs,
    }
    if physical_model is not None:
        receipt["schema_version"] = 2
        receipt["role"] = "sds_input_preparation_receipt"
        receipt["physical_model"] = physical_model
        del receipt["mode"]
    receipt_path = output_dir / "preparation_receipt.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt

def prepare_saved_fly_files(
    output_dir: Path, *, resolved_path: Path, numerics_path: Path, science_path: Path,
    interface_path: Path, gas_science_path: Path, environment_path: Path, source_spec_path: Path,
    admitted_gas, gas_field, gas_metadata, collision_sds_dir: Path, model_projection,
    native_exchange_dir: Path | None = None,
    placement=None, source_to_device=None,
    source_world=None, source_registration=None,
):
    """Prepare only a validated saved model's current CFD/SDS source wire.

    The application holds the selected producer and frozen input records through
    this call and native consumption. No raw-runtime, GEM, cache or solver option
    is admitted here.
    """
    from msplatform.adapters.simion.dual_cone_model_projection import plan_geometry_stage
    from msplatform.applications.dual_cone_native import require_model_projection
    from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import (
        resolve_dual_cone_conditions, project_dual_cone_transport_science, project_dual_cone_flow_science,
        require_sds_positive_ion,
    )
    model_projection = require_model_projection(model_projection)
    resolved = _load(resolved_path, "dual_cone_tandem_quadrupole_resolved_geometry")
    numerics = _load(numerics_path, "dual_cone_simion_solver_numerics")
    if plan_geometry_stage(resolved=resolved, numerics=numerics)["projection"] != model_projection["geometry"]:
        raise ValueError("source preparation differs from the selected saved geometry")
    science_author = _load(science_path, "dual_cone_simion_ion_transport_science")
    interface = _load(interface_path, "dual_cone_simion_gas_field_interface")
    gas_science_author = _load(gas_science_path, "dual_cone_axisymmetric_gas_flow_science_contract")
    if not Path(environment_path).is_absolute():
        raise ValueError("dual-cone gas environment requires an absolute author path")
    environment_bytes = Path(environment_path).read_bytes()
    conditions = resolve_dual_cone_conditions(json.loads(environment_bytes), resolved)
    science = project_dual_cone_transport_science(science_author, conditions)
    if science.get("trajectory_authority") != "simion":
        raise ValueError("SIMION must remain the trajectory authority")
    if science["electric_field"] != model_projection["electric_field"]:
        raise ValueError("source preparation drive differs from the selected saved model")
    for name in ("maximum_time_us", "sample_interval_us", "maximum_step_us"):
        value = numerics["trajectory"].get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError("SIMION trajectory " + name + " must be explicit, positive and finite")
    producer = admitted_gas.artifact
    if gas_metadata["source"]["producer_reference"] != producer.reference:
        raise ValueError("prepared gas field differs from the admitted gas product")
    if producer.metadata.get("legacy_manifest") or producer.metadata.get("backend") != "comsol":
        raise ValueError("source preparation requires an admitted current COMSOL gas product")
    for name, path in (("geometry", resolved_path), ("science_author", gas_science_path)):
        if file_sha256(path).upper() != producer.data_records[name]["sha256"].upper():
            raise ValueError("Gas producer " + name + " differs from selected transport inputs")
    if conditions["outlet_pressure_pa"] <= 0:
        raise ValueError("published CFD gas requires positive outlet pressure")
    gas_science = project_dual_cone_flow_science(gas_science_author, conditions)
    source = _load(source_spec_path, "repository_particle_release")
    require_sds_positive_ion(source)
    placement = model_projection.get("placement") if placement is None else placement
    if placement is not None or source_to_device is not None:
        placement = device_placement(resolved, numerics, placement).to_contract()
        if source_world is None or source_registration is None:
            raise ValueError("resolved source transforms are required for placed source")
    validated_sds_root = collision_sds_dir.resolve(strict=True)
    missing = [name for name in SDS_FILES if not (validated_sds_root / name).is_file()]
    if missing:
        raise ValueError("SIMION official collision_sds closure is incomplete: " + ", ".join(missing))
    return _materialize_preparation(
        output_dir=output_dir, mode="gas_assisted_transport", resolved=resolved, numerics=numerics,
        science=science, interface=interface, conditions=conditions, environment_bytes=environment_bytes,
        resolved_path=resolved_path, numerics_path=numerics_path, science_path=science_path,
        interface_path=interface_path, gas_science_path=gas_science_path, gas_science=gas_science,
        source_spec_path=source_spec_path, gas_field_manifest=None, validated_gas=None,
        validated_sds_root=validated_sds_root, producer=producer, gas_field=gas_field, gas_metadata=gas_metadata,
        materialize_geometry=False, model_projection=model_projection, placement=placement,
        source_to_device=source_to_device, source_world=source_world,
        source_registration=source_registration, simion_exe=None, native_exchange_dir=native_exchange_dir)
