"""Launch the existing IP native field and whole-unit Fly implementation."""

from __future__ import annotations

import shutil
import json
from pathlib import Path
from typing import Any, Mapping

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.lua_serialization import lua_literal
from msplatform.io.manifest_records import freeze_file
from msplatform.io.manifest_records import file_record
from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.particle_source_wire import project_direct_velocity, render_standard_beams, render_source_states

OPERATION_ID = "evaluate_ion_processor"


def native_resource() -> Path:
    return native_resource_path("evaluate_ion_processor.ps1").resolve(strict=True)


def launch_native_evaluation(
    session, *, inputs: Mapping[str, Any], profile: Mapping[str, Any], launcher_record: Mapping[str, Any]
):
    frozen = freeze_file(
        Path(launcher_record["path"]),
        session.input_dir / "evaluate_ion_processor.ps1",
        retention_role="required_evidence",
    )
    if any(frozen[name] != launcher_record[name] for name in ("bytes", "sha256")):
        raise ValueError("Frozen IP native launcher differs from its admitted source")
    session.add_input("native_launcher", frozen)
    arguments = [
        "-NoLogo",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(launcher_record["path"]),
        "-RunId",
        session.run_id,
        "-PythonExe",
        str(session.context.python_executable),
        "-SimionExe",
        str(session.context.tools["simion"]),
        "-SourceProfile",
        inputs["source_profile"],
        "-ResourceProfileStoreRoot",
        inputs["resource_profile_store_root"],
    ]
    for name, option in (
        ("configuration_directory", "-ConfigurationDirectory"),
        ("native_field_run", "-NativeFieldRun"),
        ("replay_manifest", "-WholeUnitReplayManifest"),
    ):
        if inputs.get(name) is not None:
            arguments.extend((option, str(inputs[name])))
    receipt = session.run_process(
        OPERATION_ID,
        executable=session.context.powershell_executable,
        arguments=arguments,
        role="SIMION",
        stage=OPERATION_ID,
        limits=profile["limits"],
        immutable_input_records=(
            file_record(session.input_dir / "runtime_profiles.json", "required_evidence"),
            file_record(session.input_dir / "ion_processor_native_inputs.json", "required_evidence"),
            launcher_record,
            frozen,
        ),
    )
    if receipt["observation"]["exit_code"] != 0:
        raise RuntimeError("IP native calculation failed; see its frozen summary and logs")
    return receipt


def native_preparation_resources(provider: Path) -> dict[str, Any]:
    """Select the exact native programs and opaque ABI resources from one provider."""
    resources = provider / "adapters/simion/resources"
    return dict(programs=tuple(resources / ("ip_" + name) for name in
        ("runtime.lua", "build_workbench.lua", "probe_native_field.lua", "extraction_force_audit.lua")),
        dependencies=tuple(resources / name for name in
            ("rf_drive.lua", "voltage_waveforms.lua", "native_drive.lua", "scientific_event_csv.lua",
             "collision_hs1_gas.lua", "1_instance_seed.iob", "iob_seed_placeholder_01.pa0")),
        path_runtime=provider / "execution/resources/native_run_path.lua")


def render_prepared_configuration(config: Mapping[str, Any]) -> str:
    """Lower admitted IP facts to the unchanged native Lua table encoding."""
    return "return " + lua_literal(config) + "\n"


IP_BATCH_CONTROLS = ("processor.lua", "scientific_event_csv.lua", "collision_hs1.lua", "gas_field.lua", "collision_hs1_gas.lua", "native_drive.lua", "simion_rf_drive.lua", "voltage_waveforms.lua", "extraction_force_audit.lua", "processor.iob")


def materialize_native_batch_inputs(run: Path, batch: Mapping[str, Any],
                                    worker_config: Mapping[str, Any],
                                    particles: list[dict[str, Any]]) -> dict[str, Any]:
    """Lower admitted per-particle facts to one native sibling workbench."""
    folder = run / f"simion_batch_{batch['index']:04d}"
    template=folder/"processor.iob"
    is_template=not worker_config["native_field"].get("source_manifest")
    if folder.exists():
        allowed = {"processor.iob", "processor.lua", "processor.fly2"}
        if not is_template or not {path.name for path in folder.iterdir()} <= allowed:
            raise ValueError("batch directory exists without an immutable input receipt")
        # Official wb:save copies associated programs and particles along
        # with the relocated IOB. Only exact master controls may be
        # replaced by the immutable worker copy / canonical source slice.
        for name in ("processor.lua", "processor.fly2"):
            associated = folder / name
            if (associated.exists() or associated.is_symlink()) and (
                not associated.is_file() or associated.is_symlink()
                or associated.stat().st_nlink != 1
                or associated.resolve().parent != folder.resolve()
                or file_sha256(associated) != file_sha256(run/"simion"/name)
            ):
                raise ValueError("vendor batch template companion differs from canonical master: " + name)
    folder.mkdir(exist_ok=True)
    if is_template and not template.is_file():raise ValueError("native batch IOB template was not built before flight")
    # Same parent and depth as canonical simion: every relative IOB PA
    # reference resolves identically. No binary rewrite or vendor save.
    if folder.parent != (run/"simion").parent:
        raise ValueError("batch IOB must be a sibling of canonical IOB")
    for name in IP_BATCH_CONTROLS:
        if name == "processor.iob" and is_template:continue
        shutil.copyfile(run/"simion"/name, folder/name)
    beams, companions = [], []
    for particle in particles:
        state, beam = project_direct_velocity(particle_id=particle["local_id"], time_us=particle["arrival_time_us"],
            position_mm=particle["native_position_mm"], velocity_m_s=particle["native_velocity_m_s"],
            energy_ev=particle["energy_ev"], mass_amu=particle["mass_amu"], charge_state=particle["charge_state"],
            beam_position_mm=particle["project_position_mm"], beam_direction=particle["project_velocity_m_s"], weight=1, color=1)
        companions.append(state)
        beams.append(beam)
    (folder/"processor.fly2").write_text(render_standard_beams(beams), encoding="utf-8")
    (folder/"source_states.lua").write_text(render_source_states(companions), encoding="utf-8")
    (folder/"frozen_config.lua").write_text(render_prepared_configuration(worker_config), encoding="utf-8")
    return dict(directory=str(folder), iob_policy=("vendor_saved_absolute_PA_reference_template" if is_template
        else "byte_exact_sibling_copy_same_relative_PA_resolution"))


def render_batch_iob_templates(canonical_iob: Path, field: Path, destinations: list[str]) -> str:
    """Lower explicit workbench/PA members to the existing official load/save protocol."""
    canonical=json.dumps(str((canonical_iob).resolve()).replace("\\","/"))
    expected=json.dumps(str(field.resolve()).replace("\\","/").lower())
    script="local directory=assert(debug.getinfo(1,'S').source:sub(2):match('^(.*[/\\\\])'))\n"
    script+="local native_path=assert(loadfile(directory..'native_run_path.lua'))()\nlocal wb=simion.wb\nwb:load(native_path("+canonical+"))\n"
    script+="assert(wb.instances[1].pa.path:gsub(string.char(92),'/'):lower()==native_path("+expected+"):gsub(string.char(92),'/'):lower()"+",'batch template PA identity mismatch')\n"
    for target in destinations:script+="wb:save(native_path("+json.dumps(target)+"))\n"
    script+="print('ION_PROCESSOR_BATCH_IOB_TEMPLATES=PASS')\n"
    return script
