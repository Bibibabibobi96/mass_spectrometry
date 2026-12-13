"""Prepare one run-bound IP scientific/native package without owning its Store lifecycle.

This private native-worker boundary freezes the selected installed provider and
explicit configuration; it neither refines fields nor flies or resamples ions.
"""
from __future__ import annotations

import argparse
import copy
from importlib.resources import files
import json
from pathlib import Path
from typing import Any, Sequence

from msplatform.execution.retention import classify_file
from msplatform.execution.inputs import enumerate_python_sources, python_import_roots
from msplatform.io.manifest_records import freeze_file
from msplatform.adapters.simion.workbench_seed import freeze_workbench_seed
from msplatform.adapters.simion.ip_evaluation import native_preparation_resources, render_prepared_configuration
from msplatform.inputs.ip_native_inputs import require_independent_ip_release, validate_native_config
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.components.ion_processor.gas_regions import project_ip_baseline
from msplatform.components.ion_processor.native_geometry import native_projection, _represent_selected_ip_design
from msplatform.components.ion_processor.timing import derive_native_timing
from msplatform.components.ion_processor.coordinates import to_project_position, to_project_vector
from msplatform.particle_release.release import generate_release_states
from msplatform.adapters.simion.particle_source_wire import project_direct_velocity, render_standard_beams, render_source_states
from msplatform.applications import ip_field_adoption as field_reference
from msplatform.components.ion_processor.coordinates import transform_from_config
from msplatform.components.ion_processor import observation_contracts

from msplatform.contracts.gas import BoxDomain
from msplatform.gas.field import prepare_gas_field
from msplatform.components.ion_processor.gas_regions import resolve_ip_environment
from msplatform.adapters.simion.gas_runtime import compile_gas_runtime
from msplatform.particle_release.release import materialize_release_from_file
from msplatform.adapters.simion.ip_geometry import render_gem
from msplatform.adapters.simion.collision_hs1 import adapt_hs1_for_repeat_fly
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.lua_serialization import lua_literal
from msplatform.execution.resources import resource_path
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record

FROZEN_SCIENTIFIC_BRIDGE_MODULES = (
    "src/msplatform/contracts/particle_physics.py",
    "src/msplatform/particle_release/release.py",
)

FROZEN_RUNTIME_MODULES = (
    "src/msplatform/execution/simion_dispatch.py",
    "src/msplatform/execution/resource_profile.py",
    "src/msplatform/execution/partitioning.py",
    "src/msplatform/adapters/simion/particle_batch_io.py",
)

PROJECT = "ion_processor"


def read_json(path: Path) -> dict[str, Any]:
    """Read one versioned UTF-8 JSON object."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, value: dict[str, Any]) -> None:
    """Write reproducible, finite JSON using LF."""
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def compile_source(config: dict[str, Any]) -> dict[str, Any]:
    """Compile the existing source/clock projection without vendor, seed or file writes.

    Independent local releases use the existing specification and deterministic sampler.
    """
    config = copy.deepcopy(config)
    if "physical_design_selection" in config:
        raise ValueError("supply physical selection explicitly, not through a prior output configuration")
    require_independent_ip_release(config)
    selected = validate_native_config(config)
    config["baseline"] = project_ip_baseline(config["gas_environment"], config["baseline"])
    states = generate_release_states(config["source"])
    config["native_timing"] = derive_native_timing(config["baseline"])
    beams, companions = [], []
    for ordinal, row in enumerate(states, 1):
        vx, vy, vz = (row[k] for k in ("vx_m_s", "vy_m_s", "vz_m_s"))
        energy = kinetic_energy_ev(row["mass_amu"], vx, vy, vz)
        arrival = 0
        x, y, z = to_project_position(config, [row["x_mm"], row["y_mm"], row["z_mm"]])
        direction = to_project_vector(config, [vx, vy, vz])
        state, beam = project_direct_velocity(particle_id=ordinal, time_us=arrival,
            position_mm=[row["x_mm"], row["y_mm"], row["z_mm"]], velocity_m_s=[vx, vy, vz], energy_ev=energy,
            mass_amu=row["mass_amu"], charge_state=row["charge_state"], beam_position_mm=[x, y, z],
            beam_direction=list(direction), weight=1, color=1)
        companions.append(state)
        beams.append(beam)
    config["extraction_force_audit"] = dict(schema_version=1, role="native_extraction_force_audit", start_reference="native_timing.primary_quench_us", field_basis_count=15, step_state_scope="actual_pre_and_post_HS1", integration="Hermite_composite_Simpson_5_vs_3")
    if selected is None:
        config["native_projection"] = native_projection(config["baseline"],config["numerics"])
    else:
        assert selected is not None
        config["native_projection"] = _represent_selected_ip_design(selected, baseline=config["baseline"],
            grid_mm=config["numerics"]["native_grid_mm"])
        config["physical_design_selection"] = {key: copy.deepcopy(selected[key]) for key in
            ("schema_version", "role", "baseline_sha256", "selection")}
    config["numerical_boundaries"] = observation_contracts.derive_numerical_boundaries(config["native_projection"])
    if any(row["x_mm"] <= config["numerical_boundaries"]["upstream_exit_x_mm"] for row in states):
        raise ValueError("source births must lie strictly inside the upstream numerical observation")
    return dict(config=config, states=states, fly2=render_standard_beams(beams),
                source_states=render_source_states(companions),
                clock_epoch_id="ion_processor_epoch_zero_v1")


def materialize_inputs(run: Path, config: dict[str, Any], *, configuration_files: dict[str, Path],
                       hs1_source: Path) -> dict[str, Any]:
    """Freeze explicit research/vendor authorities and unsolved native input files.

    No project defaults, repository lookup, seed, field adoption or run owner is used.
    Required resources and the official-source adapter are checked before output writes.
    """
    for key, validate in (("diagnostics", observation_contracts.validate_diagnostics_config),
                          ("field_diagnostics", observation_contracts.validate_field_diagnostics_config)):
        if key in config:
            validate(config[key])
    authorities = {name: Path(path) for name, path in configuration_files.items()}
    if not {"baseline", "gas_environment"}.issubset(authorities):
        raise ValueError("IP materialization requires baseline and gas environment authorities")
    frozen_author_bytes = {name: authorities[name].read_bytes() for name in ("baseline", "gas_environment")}
    config = dict(config)
    for name, data in frozen_author_bytes.items():
        document = json.loads(data.decode("utf-8-sig"))
        if name in config and config[name] != document:
            raise ValueError(f"IP research authority differs from supplied configuration: {name}")
        config[name] = document
    supplied_config = config
    compiled = compile_source(config)
    config = compiled["config"]
    projection = config["native_projection"]
    environment = resolve_ip_environment(supplied_config["gas_environment"], supplied_config["baseline"], domain=BoxDomain(
        projection["origin_mm"], projection["maximum_mm"], (True,)*3, (True,)*3))
    gas_spec = environment.fields[0]
    gas_lua = compile_gas_runtime(prepare_gas_field(gas_spec), placement=transform_from_config(config))
    native = {name: native_resource_path("ip_" + name) for name in
              ("runtime.lua", "build_workbench.lua", "probe_native_field.lua", "extraction_force_audit.lua")}
    native.update({name: native_resource_path(source) for name, source in
                   (("native_drive.lua", "native_drive.lua"),
                    ("scientific_event_csv.lua", "scientific_event_csv.lua"),
                    ("simion_rf_drive.lua", "rf_drive.lua"),
                    ("collision_hs1_gas.lua", "collision_hs1_gas.lua"),
                    ("voltage_waveforms.lua", "voltage_waveforms.lua"))})
    native["native_run_path.lua"] = resource_path("native_run_path.lua")
    required_authorities = {"baseline", "gas_environment", "numerics", "acceptance", "native_operating_point"}
    required_authorities.add("source")
    required_authorities.update(key for key in ("coordinate_transform", "diagnostics", "field_diagnostics") if key in config)
    if not required_authorities.issubset(authorities):
        raise ValueError("IP materialization missing explicit research authorities: " + ", ".join(sorted(required_authorities - authorities.keys())))
    missing = [str(path) for path in [*authorities.values(), Path(hs1_source), *native.values()] if not path.is_file()]
    if missing:
        raise ValueError("IP materialization required resource is missing: " + "; ".join(missing))
    for name, path in authorities.items():
        data = frozen_author_bytes[name].decode("utf-8-sig") if name in frozen_author_bytes else path.read_text(encoding="utf-8-sig")
        if name in supplied_config and json.loads(data) != supplied_config[name]:
            raise ValueError(f"IP research authority differs from supplied configuration: {name}")
    original = Path(hs1_source).read_text(encoding="utf-8")
    adapted = adapt_hs1_for_repeat_fly(original)
    inputs, solver = run / "inputs", run / "simion"
    inputs.mkdir(exist_ok=True)
    solver.mkdir(exist_ok=True)
    for name, source in authorities.items():
        destination = inputs / (name + ".json")
        if name in frozen_author_bytes:
            with destination.open("xb") as stream:
                stream.write(frozen_author_bytes[name])
        else:
            freeze_file(source, destination)
    materialize_release_from_file(inputs / "source.json", inputs / "release.parquet", inputs / "release_receipt.json")
    for name, source in native.items():
        freeze_file(source, solver / name)
    collision_original = freeze_file(Path(hs1_source), inputs / "collision_hs1_original.lua")
    (solver / "collision_hs1.lua").write_text(adapted, encoding="utf-8")
    def write_json(path: Path, value: dict[str, Any]) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    write_json(inputs / "collision_adapter.json", dict(schema_version=1, role="hs1_repeat_fly_lifecycle_adapter", original_sha256=collision_original["sha256"], adapted_sha256=file_sha256(solver / "collision_hs1.lua"), algorithm_changed=False, adapter_hooks=["reset_run_state", "bound_parameters"], bound_parameters_read_only=True, reason="Run-local lifecycle reset plus read-only audit of module-bound adjustables; SIMION 2020 forbids callback-time workbench imports"))
    write_json(inputs / "native_timing.json", config["native_timing"])
    write_json(inputs / "resolved_gas_environment.json", environment.to_dict())
    (solver / "processor.fly2").write_text(compiled["fly2"], encoding="utf-8")
    (solver / "source_states.lua").write_text(compiled["source_states"], encoding="utf-8")
    (solver / "processor.gem").write_text(render_gem(config["native_projection"]), encoding="utf-8")
    (solver / "gas_field.lua").write_text(gas_lua, encoding="utf-8", newline="\n")
    config["gas_runtime"] = dict(schema_version=1, field_id=gas_spec.field_id,
        query_frame_id=transform_from_config(config).to_frame_id,
        sampling_policy="legacy_callback_sampling_v1", source_kind=gas_spec.source.kind,
        assumptions=list(gas_spec.source.assumptions), runtime=file_record(solver / "gas_field.lua"))
    (solver / "frozen_config.lua").write_text("return " + lua_literal(config) + "\n", encoding="utf-8")
    config["particle_state_format"] = "ip_event_parquet_v1"
    write_json(inputs / "resolved_model.json", config)
    epoch_path = inputs / "instrument_epoch.json"
    write_json(epoch_path, {"instrument_time_us": config["baseline"]["clock"]["epoch_us"]})
    write_json(inputs / "clock_authority.json", dict(schema_version=1, role="canonical_clock_authority", clock_epoch_id="ion_processor_epoch_zero_v1", instrument_time_unit="us", canonical_time_basis="instrument_epoch_absolute_time", authority=dict(path="inputs/instrument_epoch.json", sha256=file_sha256(epoch_path), field="instrument_time_us"), solver_local_time_basis="elapsed_time_from_zero_us", adapter_materialization="instrument_time_us_equals_authority_epoch_plus_solver_elapsed_once", handoff_policy="preserve_instrument_time_us_and_clock_epoch_id", legacy_new_campaign_allowed=False))
    write_json(inputs / "clock_validation.json", validate_clock_authority(inputs / "clock_authority.json", run))
    return compiled


def enumerate_standalone_ip_sources(source_root: Path, *, resource_suffixes: tuple[str, ...]) -> list[str]:
    """Select the standalone IP worker, not a joined RF–IP Assembly."""
    selected = enumerate_python_sources(source_root, package_roots=("msplatform",),
        provider_root="msplatform", resource_suffixes=resource_suffixes, require_python_source=True)
    return [path for path in selected if not path.startswith("msplatform/components/rf_multipole/")]


def prepare(run: Path, project: Path, simion_dir: Path, native_field_run: Path | None = None,
            source_profile: str = "functional", configuration_directory: Path | None = None) -> None:
    """Freeze contracts, official HS1, RF kernel and shared release for one run."""
    repo = project.resolve(strict=True).parents[3]
    provider = Path(str(files("msplatform"))).resolve(strict=True)
    resource_root = provider.parent

    def installed_resource(relative: str) -> Path:
        path = Path(relative)
        if path.parts[:2] == ("src", "msplatform"):
            path = path.relative_to("src/msplatform")
        else:
            path = path.relative_to("msplatform")
        return provider / path

    configuration = configuration_directory.resolve() if configuration_directory is not None else project / "config"
    inputs, solver = run / "inputs", run / "simion"
    if source_profile not in {"functional", "exploration"}:
        raise ValueError("source_profile must be functional or exploration")
    config_files = {name: f"{name}.json" for name in
                    ("baseline", "gas_environment", "numerics", "source", "acceptance", "native_operating_point", "diagnostics", "field_diagnostics")}
    config_files["source"] = "source_exploration.json" if source_profile == "exploration" else "source.json"
    # Dynamic language inputs belong to the same runnable frozen package as Python.
    native = native_preparation_resources(provider)
    runtime_resources = list(native["programs"])
    runtime_resources.extend(installed_resource(relative) for relative in (
        "src/msplatform/execution/resources/artifact_retention.json",
        "src/msplatform/contracts/particle_count_policy.json",
        "src/msplatform/execution/resources/host_resource_policy.json"))
    runtime_resources.extend(native["dependencies"])
    runtime_resources.append(native["path_runtime"])
    core_sources = [resource_root / relative for relative in enumerate_standalone_ip_sources(
        resource_root, resource_suffixes=(".schema.json",))]
    runtime_resources.extend(path for path in core_sources if path.suffix != ".py")
    required_resources = [*runtime_resources, *(configuration / name for name in config_files.values()),
        simion_dir / "examples/collision_hs1/collision_hs1.lua"]
    missing = [str(path) for path in required_resources if not path.is_file()]
    if missing:
        raise ValueError("IP prepare required resource is missing: " + "; ".join(missing))
    config = {name: read_json(configuration / filename) for name, filename in config_files.items()
              if name not in {"baseline", "gas_environment"}}
    if (configuration / "coordinate_transform.json").is_file():
        config_files["coordinate_transform"] = "coordinate_transform.json"
        config["coordinate_transform"] = read_json(configuration / "coordinate_transform.json")
    elif configuration_directory is not None:
        raise ValueError("external configuration directory requires its explicit coordinate transform")
    selected_config_files = dict(config_files)
    config["source_profile"] = source_profile
    config["source_authority_file"] = config_files["source"]
    authorities = {name: configuration / filename for name, filename in config_files.items()}
    authorities.update({name: configuration / (name + ".json") for name in
                       ("geometry_sources", "source_parameter_sources", "component_matching_derivation")
                       if (configuration / (name + ".json")).is_file()})
    compiled = materialize_inputs(run, config, configuration_files=authorities,
        hs1_source=simion_dir / "examples/collision_hs1/collision_hs1.lua")
    config, states = compiled["config"], compiled["states"]
    write_json(inputs / "source_context.json", {
        "git_sha": "unavailable", "worktree_porcelain": "unavailable",
        "worktree_dirty": None, "origin": "installed_or_frozen_provider",
    })
    seed = freeze_workbench_seed(run, seed_path=installed_resource("src/msplatform/adapters/simion/resources/1_instance_seed.iob"),
        placeholder_path=installed_resource("src/msplatform/adapters/simion/resources/iob_seed_placeholder_01.pa0"))
    config["workbench_seed_path"] = seed["seed"]["frozen"]["path"]
    config["workbench_seed_records"] = seed
    config["native_field"]={"directory":str(solver),"source_manifest":None}
    external_inputs={}
    if native_field_run is not None:
        external_inputs = field_reference.bind_native_field(run, config, native_field_run)
    (solver / "frozen_config.lua").write_text(render_prepared_configuration(config), encoding="utf-8")
    write_json(inputs / "resolved_model.json", config)
    # These genuine downstream producers must join the root workflow snapshot;
    # scientific input compilation itself does not import plotting modules.
    from msplatform.applications import ip_diagnostics as diagnostics
    from msplatform.analysis import ip_field_diagnostics as field_diagnostics
    assert callable(diagnostics.export_diagnostics)
    assert callable(field_diagnostics.parse_field_samples)
    assert callable(diagnostics.export_field_diagnostics)
    from msplatform.applications import ip_batch_dispatch as dispatch
    from msplatform.execution import resource_profile
    from msplatform.analysis import ip_extraction_force_budget as extraction_force_budget
    from msplatform.components.ion_processor import force_geometry
    from msplatform.contracts import ip_force_protocol
    from msplatform.visualization import ip_extraction_force_budget as force_visualization
    from msplatform.analysis.population_moments import population_pair_moments
    from msplatform.analysis.beam_focus_diagnostics import prepare_focus_diagnostics
    from msplatform.io.figure_export import export_figures
    from msplatform.analysis.plane_crossings import iter_bounded_plane_crossings
    from msplatform.analysis.particle_census import partition_cohort
    assert resource_profile.PROFILE_ROLE == "simion_resource_profile"
    assert callable(dispatch.prepare_request)
    assert callable(extraction_force_budget.prepare_force_budget)
    assert callable(force_geometry.extraction_surfaces)
    assert ip_force_protocol.STEP_COLUMNS and ip_force_protocol.IMPULSE_COLUMNS
    assert callable(force_visualization.build_force_budget_figure)
    assert callable(diagnostics.export_force_budget)
    assert callable(population_pair_moments)
    assert callable(prepare_focus_diagnostics)
    assert callable(export_figures)
    assert callable(iter_bounded_plane_crossings)
    assert callable(partition_cohort)
    # Freeze the loaded repository source closure after shared source generation.
    # Solver inputs remain independent of an editable working tree.
    source_paths = {path for path in core_sources if path.suffix == ".py"}
    bridge_paths = [installed_resource(relative) for relative in enumerate_python_sources(
        resource_root,
        module_paths=tuple(relative.removeprefix("src/")
                           for relative in (*FROZEN_SCIENTIFIC_BRIDGE_MODULES, *FROZEN_RUNTIME_MODULES)))]
    source_paths.update(path for path in bridge_paths if path.suffix == ".py")
    runtime_resources = list(dict.fromkeys([*runtime_resources, *(path for path in bridge_paths if path.suffix != ".py")]))

    def frozen_relative(path: Path) -> Path:
        return Path("src") / path.relative_to(resource_root)
    # A module can have several import names; freeze each physical source once.
    code_root = (inputs / "code").resolve()
    code_records = []

    def freeze_execution_file(source, relative, *, retention_classifier=None):
        target = code_root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        record = freeze_file(source, target, retention_classifier=retention_classifier)
        code_records.append(dict(relative_path=relative.as_posix(), path=record["path"], sha256=record["sha256"]))

    for path in sorted(source_paths):
        freeze_execution_file(path, frozen_relative(path))
    for source in runtime_resources:
        freeze_execution_file(source, frozen_relative(source), retention_classifier=classify_file)
    # Preserve the selected author inputs at the package's normal project location.
    # An external candidate remains the authority; current repository defaults never fill it.
    configuration_resources = [(inputs / filename if name in {"baseline", "gas_environment"} else configuration / filename)
                               for name, filename in selected_config_files.items()]
    configuration_resources.extend(configuration / (name + ".json") for name in
        ("geometry_sources", "source_parameter_sources", "component_matching_derivation")
        if (configuration / (name + ".json")).is_file())
    for source in configuration_resources:
        freeze_execution_file(source, project.relative_to(repo) / "config" / source.name)
    # This is the freeze operation's original authority, not a rescan of whatever exists at launch.
    inventory = inputs / "analysis_code_inventory.json"
    with inventory.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(dict(schema_version=1, code_root=str(code_root), package_roots=python_import_roots(code_root),
                       files=code_records), stream, sort_keys=True, separators=(",", ":"), allow_nan=False)
        stream.write("\n")
    run_config = read_json(run / "run_config.json")
    run_config["inputs"] = {str(p.relative_to(run)).replace("/", "_"): str(p) for folder in (inputs, solver) for p in folder.rglob("*") if p.is_file()}
    run_config["inputs"].update(external_inputs)
    run_config["inputs"]["public_workbench_seed"]=config["workbench_seed_path"]
    run_config["parameters"] = dict(workflow="native_electrode_functional", actual_particle_count=len(states), qualification="unqualified_simplified_electrodes", canonical_state_frame="axial_z=x; transverse_x=z; transverse_y=y", clock_epoch_id="ion_processor_epoch_zero_v1", collision_model="official_SIMION_2020_HS1", rf_amplitude_convention="per_electrode_peak_to_peak_divided_by_two", source_handoff="same_cohort_no_reset", space_charge_enabled=False)
    if "coordinate_transform" in config:
        run_config["parameters"]["canonical_state_frame"] = transform_from_config(config).to_frame_id
        run_config["parameters"]["native_geometry_frame"] = transform_from_config(config).from_frame_id
    run_config["parameters"].update(source_profile=config["source_profile"], source_authority_file=config["source_authority_file"],
                                    configuration_directory=str(configuration.resolve()))
    write_json(run / "run_config.json", run_config)


def main(argv: Sequence[str] | None = None) -> None:
    """Private PS worker entry; public requests use the sole managed IP application."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--simion-dir", required=True, type=Path)
    parser.add_argument("--native-field-run", type=Path)
    parser.add_argument("--source-profile", choices=("functional", "exploration"), default="functional")
    parser.add_argument("--configuration-directory", type=Path)
    parser.add_argument("--project-root", type=Path)
    args = parser.parse_args(argv)
    project = args.project_root or Path(str(files("msplatform.components.ion_processor")))
    prepare(args.run, project, args.simion_dir, args.native_field_run,
            args.source_profile, args.configuration_directory)


if __name__ == "__main__":
    main()
