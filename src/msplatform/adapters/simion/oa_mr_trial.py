"""SIMION Fly2 and operating-point Lua transport for admitted OA-MR trials."""
from __future__ import annotations
import json
import hashlib
import shutil
from pathlib import Path
from typing import Any
from msplatform.adapters.simion.lua_serialization import (
    _lua_vector, _scalar_field_lua_fields, _scalar_refinement_windows_lua,
    managed_scalar_groups, managed_scalar_slots,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value as _finite


def resolve_source_fly2(
    *, mass_th: float, charge_state: int, source_slow_energy_per_charge_v: float,
    focus_y_mm: float, release_z_mm: float,
    bunch_selection=None, bunch_source=None,
) -> str:
    """Select the bound Fly2, rendering a center source only when needed."""
    if bunch_selection is not None:
        return bunch_selection["fly2"]
    if bunch_source is not None:
        return Path(bunch_source["fly2"]["path"]).read_text(encoding="utf-8")
    return (
        "particles {\n  coordinates = 0,\n  standard_beam {\n"
        f"    n = 1,\n    tob = 0,\n    mass = {mass_th:.17g},\n    charge = {charge_state},\n"
        f"    ke = {source_slow_energy_per_charge_v * abs(charge_state):.17g},\n"
        "    cwf = 1,\n    color = 0,\n"
        "    direction = vector(0, 1, 0),\n"
        "    position = circle_distribution {\n"
        f"      center = vector(0, {focus_y_mm:.17g}, {release_z_mm:.17g}),\n"
        "      normal = vector(0, 0, -1),\n      radius = 0,\n      fill = true\n"
        "    }\n  }\n}\n"
    )


def native_corridor_priority_lua(cache_manifest: dict[str, Any] | None) -> str:
    """Render the existing role contract using only this frozen bank's channels."""
    groups = ""
    if cache_manifest is not None:
        try:
            recipes = cache_manifest["identity"]["basis_namespace"]["response_recipe"]["response_recipes"]
        except (KeyError, TypeError) as exc:
            raise ModelContractError("native bank manifest has no response recipes") from exc
        if not isinstance(recipes, list) or len(recipes) != 8:
            raise ModelContractError("native bank must declare eight response recipes")
        by_id, used = {}, set()
        for entry in recipes:
            if not isinstance(entry, dict):
                raise ModelContractError("native bank response recipe must be an object")
            local_id, physical = entry.get("local_id"), entry.get("physical_ids")
            if (type(local_id) is not int or not 1 <= local_id <= 8 or local_id in by_id
                    or not isinstance(physical, list) or not physical
                    or any(type(value) is not int or not 1 <= value <= 20 for value in physical)
                    or len(set(physical)) != len(physical) or used.intersection(physical)):
                raise ModelContractError("native bank response local IDs or physical groups are invalid or ambiguous")
            by_id[local_id] = physical
            used.update(physical)
        groups = "  corridor_voltage_groups = { " + ", ".join(_lua_vector(by_id[index]) for index in range(1, 9)) + " },\n"
    return (
        "-- Generated run-local Workbench priority contract; do not edit.\n"
        "return {\n  schema_version = 1,\n"
        "  role = 'mrtof_native_corridor_iob_priority_contract',\n"
        "  priority_rule = 'slot_order_is_only_a_build_contract; persisted_priority_is_accepted_only_after_wb_find_at_overlap_probes',\n"
        "  api_note = 'SIMION 2020 has no documented instance.priority setter in the supported Lua API; builder probes candidate fields and otherwise verifies actual winners with wb.find_at',\n"
        "  instances = {\n"
        "    { role = 'global_fallback', priority_number = 1 },\n"
        "    { role = 'native_corridor', priority_number = 2 },\n"
        "    { role = 'accelerator', priority_number = 3 },\n"
        "    { role = 'detector', priority_number = 4 },\n"
        "  },\n" + groups + "}\n"
    )



def write_trial_inputs(*, accelerator_pulse_mode, accelerator_pulse_requested, accelerator_pulse_off_time_us, accelerator_safe_exit_only, private_scientific_event_locators, project_execution_path, detector, endpoint_voltages, accelerator_exit_plane_project_z_mm, field_lua, fly2, fly2_path, low_field_aperture, low_field_reference, mirror_voltages, p1, p1_acceptance, p1_plane, p2, phase_contract, priority_lua, prism_regions, regions, ring_voltages, runtime_fast_adjust_enable, sidecar_path, simion, stripe_biases, target_k, timeout, trajectory_profile, trajectory_recording):
    """Write admitted scientific values into the exact native trial inputs."""
    accelerator_pulse_time_lua = (
        f"accelerator_pulse_off_time_us = {accelerator_pulse_off_time_us:.17g}, "
        if accelerator_pulse_off_time_us is not None else ""
    )
    exit_plane_lua = (
        "accelerator_exit_plane_project_z_mm = "
        f"{accelerator_exit_plane_project_z_mm:.17g}, "
        if accelerator_exit_plane_project_z_mm is not None else ""
    )
    scientific_directory = sidecar_path.parent.resolve()
    from msplatform.adapters.simion.resources import native_resource_path
    writer_source = native_resource_path("scientific_event_csv.lua")
    writer_path = scientific_directory / "scientific_event_csv.lua"
    reconciliation_source = native_resource_path("scientific_event_reconciliation.lua")
    reconciliation_path = scientific_directory / "scientific_event_reconciliation.lua"
    writer_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(writer_source, writer_path)
    shutil.copyfile(reconciliation_source, reconciliation_path)
    scientific_event_output = dict(events_path=str(scientific_directory / "mrtof_events.csv"),
        trajectory_path=str(scientific_directory / "mrtof_trajectory.csv") if trajectory_recording else None,
        csv_writer_path=str(writer_path), reconciliation_path=str(reconciliation_path),
        environment_required=private_scientific_event_locators,
        events_environment_variable="MRTOF_SCIENTIFIC_EVENTS_PATH",
        trajectory_environment_variable="MRTOF_SCIENTIFIC_TRAJECTORY_PATH")
    locator_path = sidecar_path.with_suffix(".obs.lua")
    def locator_value(key, value):
        if value is None: return "nil"
        if isinstance(value,bool): return str(value).lower()
        return json.dumps(project_execution_path(str(value)).replace(chr(92),"/") if key in {"events_path", "trajectory_path", "csv_writer_path", "reconciliation_path"} else str(value),ensure_ascii=False)
    locator_path.write_text("return {"+",".join(key+"="+locator_value(key, value) for key,value in scientific_event_output.items())+"}\n",encoding="utf-8",newline="\n")
    sidecar = (
        "-- Generated run-local finite-3D P1/P2 voltage trial; do not edit.\n"
        "local point_path=debug.getinfo(1,'S').source:sub(2)\n"
        "local scientific_output=assert(loadfile(point_path:gsub('%.lua$','.obs.lua')))()\n"
        f"return {{ schema_version = 2, role = 'mrtof_native_transport_controls', accelerator_provider = 'orthogonal_accelerator', scientific_event_output = scientific_output, "
        f"qualification = 'p1_p2_finite_3d_voltage_trial_only', mirror_voltages_v = {_lua_vector(mirror_voltages)}, "
        f"stripe_biases_v = {_lua_vector(stripe_biases)}, prism_voltages_v = {_lua_vector([p1, p2])}, "
        f"accelerator_voltages_v = {_lua_vector(endpoint_voltages)}, accelerator_ring_voltages_v = {_lua_vector(ring_voltages)}, "
        f"first_prism_l0 = {{ target_plane_z_mm = {p1_plane:.17g}, target_plane_x_mm = 0, target_plane_y_acceptance_mm = {_lua_vector([float(v) for v in p1_acceptance])} }}, "
        f"mirror_regions_project = {{ negative = {{ z_min_mm = {regions['negative'][0]:.17g}, z_max_mm = {regions['negative'][1]:.17g} }}, positive = {{ z_min_mm = {regions['positive'][0]:.17g}, z_max_mm = {regions['positive'][1]:.17g} }} }}, "
        f"prism_regions_project = {{ p1 = {{ y_min_mm = {prism_regions['p1'][0]:.17g}, y_max_mm = {prism_regions['p1'][1]:.17g}, z_min_mm = {prism_regions['p1'][2]:.17g}, z_max_mm = {prism_regions['p1'][3]:.17g} }}, p2 = {{ y_min_mm = {prism_regions['p2'][0]:.17g}, y_max_mm = {prism_regions['p2'][1]:.17g}, z_min_mm = {prism_regions['p2'][2]:.17g}, z_max_mm = {prism_regions['p2'][3]:.17g} }} }}, "
        f"p2_low_field_reference = {{ z_mm = {_finite(low_field_reference['reference_plane_project_z_mm'], 'P2 low-field reference z'):.17g}, x_min_mm = {_finite(low_field_aperture['x_mm'][0], 'P2 low-field x minimum'):.17g}, x_max_mm = {_finite(low_field_aperture['x_mm'][1], 'P2 low-field x maximum'):.17g}, y_min_mm = {_finite(low_field_aperture['y_mm'][0], 'P2 low-field y minimum'):.17g}, y_max_mm = {_finite(low_field_aperture['y_mm'][1], 'P2 low-field y maximum'):.17g} }}, "
        f"phase_origin_mirror_side = {phase_contract.origin_mirror_side}, return_mirror_side = {phase_contract.return_mirror_side}, "
        f"detector_box_mm = {_lua_vector([float(v) for v in detector['box']])}, detector_normal_project = '+z', "
        f"trajectory_quality = {float(trajectory_profile['trajectory_quality']):.17g}, maximum_step_us = {float(trajectory_profile['maximum_step_us']):.17g}, "
        f"trajectory_recording_enabled = {'true' if trajectory_recording else 'false'}, "
        f"trajectory_recording_mode = '{trajectory_recording['mode'] if trajectory_recording else 'every_step'}', "
        f"trajectory_recording_interval_us = {format(trajectory_recording['interval_us'], '.17g') if trajectory_recording and trajectory_recording['mode'] == 'fixed_interval' else 'nil'}, "
        f"full_path_timeout_us = {timeout:.17g}, nonaccelerator_scale = {_finite(simion['nonaccelerator_scale'], 'nonaccelerator scale'):.17g}, "
        f"target_drift_period_ratio = {target_k:.17g}, target_half_oscillation_count = {phase_contract.target_half_oscillation_count}, "
        f"runtime_fast_adjust_enable = {'true' if runtime_fast_adjust_enable else 'false'}, "
        f"accelerator_safe_exit_only = {'true' if accelerator_safe_exit_only else 'false'}, "
        f"{exit_plane_lua}"
        f"runtime_accelerator_field_gate_enable = {'true' if accelerator_pulse_requested else 'false'}, "
        f"accelerator_pulse_mode = '{accelerator_pulse_mode}', "
        f"{accelerator_pulse_time_lua}"
        f"{field_lua}"
        "flight_scope = 'complete_three_dimensional_static_return' }\n"
    )
    fly2_path.parent.mkdir(parents=True, exist_ok=True)
    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
    fly2_path.write_text(fly2, encoding="utf-8", newline="\n")
    sidecar_path.write_text(sidecar, encoding="utf-8", newline="\n")
    priority_path = sidecar_path.parent / "native_corridor_priority_contract.lua"
    priority_path.write_text(priority_lua, encoding="utf-8", newline="\n")
    return scientific_event_output, locator_path, priority_path, writer_path, reconciliation_path


def prepare_mirror_diagnostic_wire(*, binding, probe, trajectory_profile, maximum_flight_us,
                                   run_directory, native_run_path, workbench_directory=None):
    """Plan the regional bare-mirror diagnostic; caller authenticates held sources."""
    from pathlib import Path
    from msplatform.adapters.simion.lua_serialization import lua_value
    from msplatform.adapters.simion.particle_source_wire import render_standard_beams
    from msplatform.adapters.simion.resources import native_resource_path, structural_seed_path
    from msplatform.io.manifest_records import file_record
    import math
    import ntpath

    if binding.get('schema_version') != 1 or binding.get('role') != 'mrtof_paired_mirror_operating_field':
        raise ValueError('current composed mirror field binding required')
    voltages = binding.get('mirror_voltages_v')
    if not isinstance(voltages, (list, tuple)) or len(voltages) != 5 or any(
        isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in voltages
    ) or voltages[0] != 0:
        raise ValueError('five finite mirror voltages with grounded A required')
    if probe.get('status') != 'prepared' or probe.get('mirror_voltages_v') != list(voltages):
        raise ValueError('prepared probe must bind the same mirror voltages')
    probe_roles = {'mrtof_bare_mirror_real_field_period_probe': (2, 'period'),
                   'mrtof_native_simion_transverse_l1_probe': (1, 'native_l1')}
    role = probe_roles.get(probe.get('role'))
    if not role or probe.get('schema_version') != role[0]:
        raise ValueError('current period or native L1 probe required')
    quality, step, flight = (_finite(trajectory_profile['trajectory_quality'], 'quality'),
                             _finite(trajectory_profile['maximum_step_us'], 'maximum step'),
                             _finite(maximum_flight_us, 'maximum flight'))
    if min(quality, step, flight) <= 0:
        raise ValueError('positive flight controls required')
    windows = binding.get('refinement_windows')
    parent = binding.get('parent')
    if not isinstance(parent, dict) or not isinstance(windows, list) or not 1 <= len(windows) <= 9:
        raise ValueError('one parent and ordered refinement windows required')
    levels = [parent, *windows]
    if len({ntpath.normcase(ntpath.normpath(str(level.get('pa_path', '')))) for level in levels}) != len(levels):
        raise ValueError('regional PA paths must be unique')
    names = set()
    def scalar(level, window=False):
        path = level.get('pa_path')
        grid = level.get('grid')
        if not isinstance(path, str) or not Path(path).is_absolute() or not path.lower().endswith('.pa'):
            raise ValueError('absolute composed PA path required')
        if not isinstance(grid, dict):
            raise ValueError('complete regional grid required')
        origin, pitch, dims = (grid.get(k) for k in ('origin_mm', 'pitch_mm', 'dimensions'))
        if any(not isinstance(x, (list, tuple)) or len(x) != 3 for x in (origin, pitch, dims)):
            raise ValueError('regional grid triples required')
        if any(isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v) for v in [*origin,*pitch]) or any(v <= 0 for v in pitch) or any(type(v) is not int or v < 3 for v in dims) or origin[0] != 0:
            raise ValueError('invalid x-symmetric grid')
        value = dict(mode='native_static_pa', scalar_pa=path, origin_mm=origin, pitch_mm=pitch, dimensions=dims, symmetry='x')
        if window:
            name=level.get('name'); box=level.get('active_box_mm')
            if not isinstance(name,str) or not name or name in names or not isinstance(box,list) or len(box)!=3:
                raise ValueError('unique regional window and active box required')
            names.add(name)
            for i,axis in enumerate(box):
                if not isinstance(axis,(list,tuple)) or len(axis)!=2 or any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in axis) or axis[0]>=axis[1]:
                    raise ValueError('invalid active box')
                lower=(axis[0]-origin[i])/pitch[i]; upper=(axis[1]-origin[i])/pitch[i]
                if i==0: lower=0; upper=max(abs(axis[0]),abs(axis[1]))/pitch[0]
                if (i!=0 and math.floor(lower)-1<0) or math.ceil(upper)+1>=dims[i]:
                    raise ValueError('active box lacks gradient halo')
            value.update(name=name,active_box_mm=box)
        return value
    scalar_levels=[scalar(parent), *(scalar(w,True) for w in windows)]
    labels=[parent.get('level_label','parent'), *(w.get('level_label') for w in windows)]
    if any(not isinstance(v,str) or not v for v in labels) or len(set(labels))!=len(labels):
        raise ValueError('unique level labels required')
    for i,w in enumerate(windows):
        if w.get('parent_label') not in labels or w.get('parent_label') == labels[i+1]:
            raise ValueError('window parent must name a different declared level')
    if not isinstance(binding.get('geometry_record'),dict) or not isinstance(binding.get('materialization_receipts'),list) or len(binding['materialization_receipts'])!=len(levels):
        raise ValueError('geometry and one composition receipt per level required')
    particles=probe.get('particles')
    if not isinstance(particles,list) or not particles or [p.get('particle_id') for p in particles] != list(range(1,len(particles)+1)):
        raise ValueError('ordered complete probe particle IDs required')
    beams=[]
    for particle in particles:
        xyz=particle['position_project_mm']; direction=particle['direction_project']
        if len(xyz)!=3 or len(direction)!=3 or particle.get('time_of_birth_us')!=0:
            raise ValueError('explicit probe position, direction and epoch required')
        beams.append(dict(tob=0,mass=probe['particle_mass_th'],charge=probe['particle_charge_e'],
                          x=xyz[0],y=xyz[1],z=xyz[2],direction=direction,
                          ke=particle['energy_ev'] if role[1]=='native_l1' else particle['target_energy_ev'],cwf=1,color=0))
    root=Path(run_directory); wbroot=Path(workbench_directory or run_directory)
    iob=wbroot/'mirror_diagnostic.iob'; seed=root/'inputs'/'seed.iob'; spec_path=root/'inputs'/'regional_iob.lua'
    native_path=Path(native_run_path); wrapper=native_resource_path('build_tracing_iob.lua')
    slots=[0,*range(len(windows),0,-1)]
    rows=[]
    for index,level_index in enumerate(slots,1):
        field=scalar_levels[level_index]; origin=field['origin_mm']; pitch=field['pitch_mm']; dims=field['dimensions']
        rows.append(dict(role=labels[level_index],instance_index=index,priority_number=index,path=field['scalar_pa'],
                         grid=dict(zip(('nx','ny','nz'),dims),**dict(zip(('dx_mm','dy_mm','dz_mm'),pitch))),
                         rotation=[[1,0,0],[0,1,0],[0,0,1]],
                         placement=dict(x_mm=origin[0],y_mm=origin[1],z_mm=origin[2],az_deg=0,el_deg=0,rt_deg=0,scale=1)))
    boots=[str(seed.parent/f'iob_seed_placeholder_{i:02d}.pa0') for i in range(1,len(rows)+1)]
    spec=dict(schema_version=1,role='regional_static_tracing_iob',instances=rows,seed_iob=str(seed),
              output_iob=str(iob),bootstrap_paths=boots,response_fields=[])
    routing=dict(parent_index=1,windows=[dict(instance_index=slots.index(i),active_box_mm=windows[i-1]['active_box_mm']) for i in range(1,len(levels))])
    # Python slot offsets are zero-based; Lua WB indices are one-based.
    for row in routing['windows']: row['instance_index']+=1
    field=dict(scalar_levels[0],refinement_windows=scalar_levels[1:],
               collision_pa_path=parent['pa_path'],
               collision_geometry_pa_paths=[window['pa_path'] for window in windows])
    operating=dict(schema_version=1,role='mr_mirror_native_diagnostic',dynamics=dict(kinematics='nonrelativistic',relativity=0),
                   probe_kind=role[1],probe_contract=probe,trajectory_quality=quality,maximum_step_us=step,
                   maximum_flight_us=flight,static_field=field,instance_routing=routing)
    program=iob.with_suffix('.lua'); fly2=iob.with_suffix('.fly2'); seed_source=structural_seed_path(len(rows))
    materials={str(spec_path):'return '+lua_value(spec)+'\n',str(program.with_suffix('.operating_point.lua')):'return '+lua_value(operating)+'\n',str(fly2):render_standard_beams(beams)}
    copies={str(seed):str(seed_source),str(program):str(native_resource_path('mr_mirror_diagnostic.lua')),
            str(program.with_suffix('.scalar_field_adapter.lua')):str(native_resource_path('scalar_field_adapter.lua')),
            str(program.with_suffix('.native_terminal_recording.lua')):str(native_resource_path('native_terminal_recording.lua'))}
    args=lambda mode:['--nogui','--noprompt','lua',str(wrapper),str(spec_path),mode,str(native_path)]
    required=[binding['geometry_record'],*binding['materialization_receipts'],
              *(file_record(path,'required_evidence') for path in [seed_source, wrapper,
                native_resource_path('iob_core.lua'),native_path,
                native_resource_path('run_iob_flight.lua'),
                native_resource_path('mr_mirror_diagnostic.lua'),
                native_resource_path('scalar_field_adapter.lua'),
                native_resource_path('native_terminal_recording.lua')])]
    return dict(materializations=materials,source_copies=copies,required_sources=required,
                build_arguments=args('build'),verify_arguments=args('verify'),
                flight_arguments=['--nogui','--noprompt','lua',str(native_resource_path('run_iob_flight.lua')),str(iob)],
                workbench=str(iob),built_companions=[str(program),str(fly2),
                    str(program.with_suffix('.operating_point.lua')),
                    str(program.with_suffix('.scalar_field_adapter.lua')),
                    str(program.with_suffix('.native_terminal_recording.lua'))])


def _managed_scalar_fields_lua(binding: dict[str, Any]) -> str:
    """Emit the resolved coefficients and fixed slots, without private filesystem paths."""
    groups = managed_scalar_groups(binding)
    cursor = 0
    serialized = []
    for coefficient, levels in groups:
        root = _scalar_field_lua_fields(levels[0], private_scalar_level=cursor)
        windows = "{ " + ", ".join(
            "{ " + f"name = {json.dumps(window['name'], ensure_ascii=False)}, "
            + "active_box_mm = { " + ", ".join(_lua_vector(axis) for axis in window["active_box_mm"])
            + " }, " + _scalar_field_lua_fields(window, private_scalar_level=cursor + index) + " }"
            for index, window in enumerate(levels[1:], 1)
        ) + " }"
        cursor += len(levels)
        serialized.append(f"{root}, refinement_windows = {windows}")
    if groups[0][0] is None:
        return serialized[0]
    slots = managed_scalar_slots(groups)
    identity = hashlib.sha256(json.dumps(slots, sort_keys=True, separators=(",", ":"), allow_nan=False)
                              .encode("utf-8")).hexdigest()
    term_lua = ", ".join(
        "{ coefficient = " + f"{coefficient:.17g}, " + fields + " }"
        for (coefficient, _), fields in zip(groups, serialized, strict=True)
    )
    return f'typed_scalar_authority_sha256 = "{identity}", response_terms = {{ {term_lua} }}'


def render_static_field_lua(field_binding, *, typed_scalar, accelerator_voltages):
    """Render a validated static-field binding for the SIMION trial."""
    if typed_scalar:
        scalar_fields = _managed_scalar_fields_lua(field_binding)
        window_fragment = ""
    else:
        scalar_fields = _scalar_field_lua_fields(field_binding)
        windows = _scalar_refinement_windows_lua(field_binding.get("refinement_windows", []))
        window_fragment = f"refinement_windows = {windows}, "
    return (
        "static_field = { "
        f"{scalar_fields}, "
        f"collision_pa_path = {json.dumps(field_binding['instances'][1]['pa_path'], ensure_ascii=False)}, "
        f"{window_fragment}"
        f"accelerator_front_z_mm = {field_binding['accelerator_front_z_mm']:.17g}, "
        f"analyzer_voltages_v = {_lua_vector(field_binding['authority']['analyzer_electrode_voltages_v'])}, "
        f"accelerator_voltages_v = {_lua_vector(accelerator_voltages)} }}, "
    )
