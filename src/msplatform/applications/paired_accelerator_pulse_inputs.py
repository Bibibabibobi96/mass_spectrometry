"""Freeze the original recorded pulse cohort and hold its current static Store source."""
from __future__ import annotations
from contextlib import ExitStack, contextmanager
import json
import math
from pathlib import Path
from msplatform.adapters.comsol.paired_static_model_source import guard_paired_saved_model
from msplatform.adapters.simion.paired_static_identity import paired_static_pa_identity
from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
from msplatform.execution.owner import current_managed_native_store
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path
from msplatform.results.paired_static_cache import valid_cache_evidence
from msplatform.results.paired_static_field_source import read_current_paired_static_field_source
from msplatform.adapters.simion import trajectory_quality
from typing import Any
from msplatform.io.manifest_records import freeze_file
from msplatform.io.strict_json import load_json_object, require_number
from msplatform.contracts.particle_physics import AMU_KG
from msplatform.components.orthogonal_accelerator.finite_pulse import finite_pulse_condition


@contextmanager
def guard_current_static_field(store, manifest_record):
    path=record_path(manifest_record).resolve(strict=True)
    if not path.is_relative_to(store.root/'assets/native_stage'):
        raise ValueError('pulse requires an explicit current solved static owner in the same Store')
    with ExitStack() as held:
        parts=path.relative_to(store.root).parts
        if len(parts)<6:raise ValueError('current static Store identity differs')
        asset_id = store.asset_id_at_path(Path(*parts[:4]))
        if asset_id is None:
            raise ValueError('current static source has no registered Store asset')
        stage=held.enter_context(store.claim(asset_id))
        if not path.is_relative_to(stage):raise ValueError('current static producer claim differs')
        held.enter_context(guarded_file_identity(path,expected_bytes=manifest_record['bytes'],expected_sha256=manifest_record['sha256']))
        source=read_current_paired_static_field_source(manifest_record)
        model=held.enter_context(guard_paired_saved_model(store,path))
        for key in ('plan','model','solution'):
            if any(source[key][name]!=model[key][name] for name in ('path','bytes','sha256')):
                raise ValueError('current paired-static solved owner differs')
        cache_token,asset=held.enter_context(store.claim_token(source['asset_id']))
        verified=held.enter_context(store.claim_verified(source['asset_id']))
        if verified!=asset:raise ValueError('verified pulse field claim differs')
        if asset.relative_to(store.root).parts[:2]!=('assets','paired_oa_static_pa'):
            raise ValueError('pulse field asset is not the selected current paired-static PA')
        if (Path(source['field_record']['path']).resolve()!=asset/'paired_static_on.pa'
                or Path(source['cache_verification_record']['path']).resolve()!=asset/'verification.json'):
            raise ValueError('pulse field/proof is not inside the exact selected Store asset')
        for key in ('simion_receipt','cache_verification_record','field_record'):
            record=source[key]
            held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        proof=json.loads((asset/'verification.json').read_text(encoding='utf-8-sig'))
        identity=json.loads((asset/'identity.json').read_text(encoding='utf-8-sig'))
        plan=json.loads(Path(source['plan']['path']).read_text(encoding='utf-8-sig'))
        science=identity.get('identity',{})
        expected=paired_static_pa_identity(plan,gem_sha256=plan['native_geometry_compilation']['gem_record']['sha256'],
            simion_bytes=science.get('simion_identity',{}).get('executable_bytes'),
            simion_sha256=science.get('simion_identity',{}).get('executable_sha256'),builder_sha256=science.get('builder_identity',{}))
        if (identity!={'cache_key':source['cache_key'],'identity':expected}
                or canonical_pa_family_cache_key(expected)!=source['cache_key']
                or type(proof.get('schema_version')) is not int or proof['schema_version']!=1
                or proof.get('pa_sha256')!=source['field_record']['sha256']
                or not valid_cache_evidence(asset,validate_native_facts=validate_native_facts)):
            raise ValueError('current paired-static PA proof or common BVP identity differs')
        scope=current_managed_native_store()
        source.update(model_asset_id=model['asset_id'],claim_tokens=(model['claim_token'],cache_token))
        if scope is not None:
            if scope['store'] is not store:raise ValueError('pulse source Store differs from the managed parent')
            scope['required_source_assets'].update((source['asset_id'],model['asset_id']))
        yield source


def _freeze(record: dict, destination: Path, base: Path, *, retention_role: str | None = None) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    frozen = freeze_file(record_path(record, base_dir=base), destination, retention_role=retention_role)
    if any(frozen[key] != record.get(key) for key in ("bytes", "sha256")):
        raise ValueError(f"selected input identity differs: {destination.name}")
    return frozen


def select_current_prepulse_states(source, *, static_plan: dict, capture_time_us: float, discovery_pilot=None) -> dict:
    """Select the complete actually observed live mother at one declared time.

    The caller holds the published trajectory and its bound inputs. No detected
    outcome or interpolated endpoint may be used to manufacture a 6D state.
    """
    from msplatform.results.simion_trajectory import load_simion_trajectory, trajectory_source_frame, read_original_field_reference
    from msplatform.adapters.simion.model_types import CompiledPreparedModel
    from msplatform.adapters.simion.prepared_model import require_prepared_model
    from msplatform.contracts.particle_state import binary64_serialization_close

    from msplatform.io.component_particle_state_table import FORMAT
    from msplatform.io.simion_single_flight_facts import ROLE
    if ROLE not in source.data_records or (discovery_pilot is not None and ROLE not in discovery_pilot.data_records):
        raise ValueError("paired pulse requires manifest-bound single-flight facts")
    if source.product_schema_version != 2 or source.metadata.get("canonical_source_states_format") != FORMAT:
        raise ValueError("paired pulse requires current typed SIMION trajectory source states")
    loaded = load_simion_trajectory(source)
    collection, provenance = loaded['collection'], loaded['provenance']
    if (source.producer.get('status') != 'success' or source.metadata.get('particle_tracer') != 'simion'
            or collection.get('native_complete') is not True or collection.get('observation_complete') is False):
        raise ValueError('current trajectory observations are incomplete')
    if provenance.get('state_kind') != 'source_birth' or loaded['executed'] != loaded['mother']:
        raise ValueError('pre-pulse source requires the complete original birth cohort')
    compiled_model = CompiledPreparedModel(source.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    model = require_prepared_model(compiled_model)
    if (model['model_identity_sha256'] != collection['model_identity_sha256']
            or model['model_identity_sha256'] != static_plan['prepared_model_identity_sha256']):
        raise ValueError('trajectory and paired static model identities differ')
    model_clock = model['drive']['clock']
    if (model_clock['clock_epoch_id'] != loaded['clock'].clock_epoch_id
            or model_clock['authority_sha256'].upper() != loaded['clock'].authority_sha256.upper()):
        raise ValueError('trajectory clock differs from the prepared model')
    geometry = model['geometry']['frontend_geometry']
    oa = geometry['oa_instance_id']
    if (geometry.get('role') != 'simion_split_oa_tof_geometry' or oa != static_plan['oatof_instance_id']
            or trajectory_source_frame(loaded) != static_plan['coordinate_frame']
            or geometry['native_frame_id'] != static_plan['coordinate_frame']):
        raise ValueError('trajectory OA instance or source frame differs from the static field')
    observations = json.loads(source.data_path('observations').read_text(encoding='utf-8-sig'))
    discovery = observations.get('pulse_discovery')
    decision = None
    if discovery is None:
        if discovery_pilot is not None or collection.get('pulse_discovery') is not None:
            raise ValueError('timed source must not carry a discovery pilot')
        pulse = model['drive']['pulse']
    else:
        from msplatform.applications.native_tracing_admission import resolve_discovery_selection
        if (not isinstance(discovery, dict) or set(discovery) != {'phase', 'author', 'pilot'}
                or discovery['phase'] != 'selected' or discovery != collection.get('pulse_discovery')
                or discovery_pilot is None or discovery_pilot.reference != discovery['pilot']
                or discovery_pilot.verify_product_record() is None or discovery_pilot.producer.get('status') != 'success'):
            raise ValueError('selected discovery requires its explicitly held published pilot')
        field, _ = read_original_field_reference(source, loaded)
        checked = resolve_discovery_selection({**discovery, 'pilot': discovery_pilot}, compiled_model,
            field_manifest_record=field['manifest'], field_product_id=field['product_id'], provenance=provenance)
        if checked != collection.get('discovery_resolution') or checked['effective_pulse'] != collection.get('effective_flight', {}).get('pulse'):
            raise ValueError('published discovery resolution differs from its guarded pilot')
        decision, pulse = checked['decision'], checked['effective_pulse']
    if (pulse.get('mode') != 'timed' or type(capture_time_us) not in (int, float)
            or not math.isfinite(capture_time_us) or capture_time_us != pulse.get('time_us')):
        raise ValueError('capture time must equal the frozen effective timed pulse')
    if capture_time_us not in observations.get('observation_times_us', []):
        raise ValueError('pulse time was not a declared actual observation')
    states = {row['particle_id']: row for row in loaded['states']}
    original = {row['particle_id']: row for row in loaded['original']['mother_records']}
    for pid, row in states.items():
        mother = original[pid]
        if (row['instrument_time_us'] != row['particle_birth_time_us']
                or any(row[key] != mother[key] for key in ('particle_birth_time_us', 'mass_amu', 'charge_state', 'particle_weight'))
                or row['particle_weight'] != 1.):
            raise ValueError('pulse source requires the unchanged unit-weight original birth cohort')
    terminals = collection.get('native_terminals')
    if not isinstance(terminals, list) or len(terminals) != len(states):
        raise ValueError('native terminal coverage differs from the original cohort')
    terminal_by_id = {row['particle_id']: row for row in terminals}
    if len(terminal_by_id) != len(terminals) or set(terminal_by_id) != set(states):
        raise ValueError('native terminal identities differ from the original cohort')
    selected = [pid for pid in loaded['mother']
                if states[pid]['instrument_time_us'] <= capture_time_us < terminal_by_id[pid]['instrument_time_us']]
    if not selected:
        raise ValueError('no original particles are live at the pulse time')
    rows = {}
    for row in collection.get('native_shared_states', []):
        if row.get('candidate_time_us') != capture_time_us:
            continue
        pid = row.get('particle_id')
        if any(type(row.get(key)) not in (int, float) or not math.isfinite(row[key]) for key in (
                'instrument_time_us', 'x_mm', 'y_mm', 'z_mm', 'vx_mm_per_us',
                'vy_mm_per_us', 'vz_mm_per_us', 'kinetic_energy_eV')):
            raise ValueError('pulse-time observation requires finite actual 6D and energy')
        if pid not in selected or pid in rows or not binary64_serialization_close(row['instrument_time_us'], capture_time_us):
            raise ValueError('pulse-time observations contain duplicate or non-live particle IDs')
        rows[pid] = row
    if set(rows) != set(selected):
        raise ValueError('actual pulse-time observations do not cover the complete live cohort')
    if decision is not None:
        eligible = decision['selection']['selected']['eligible_ids']
        if (not eligible or len(eligible) != len(set(eligible)) or not set(eligible) <= set(selected)
                or decision['selection_uses_future_terminal_outcome'] is not False):
            raise ValueError('published winner differs from actual live pulse-time observations')
        bounds = decision['selection']['capture_bounds_native_mm']
        if any(not bounds[axis]['minimum_mm'] < rows[pid][axis + '_mm'] < bounds[axis]['maximum_mm']
               for pid in eligible for axis in 'xyz'):
            raise ValueError('actual winner state lies outside the admitted OA capture bounds')
        selected = list(eligible)
    return dict(rows=[rows[pid] for pid in selected], selected_particle_ids=selected,
                mother_particle_ids=loaded['mother'], states=states, clock=loaded['clock'], model=model,
                source_time_us=capture_time_us, effective_pulse=pulse, decision=decision)


def prepare(request_path: Path, output_dir: Path, *, trajectory_source, discovery_pilot=None, source_base_dir: Path | None = None) -> dict[str, Any]:
    """Prepare paired pulse inputs from one held current trajectory product."""
    from msplatform.assembly.models.oa_tof.split_fields import split_scalar_workpoints

    request_path = request_path.resolve(strict=True)
    source_base_dir = (source_base_dir or request_path.parent).resolve(strict=True)
    request = load_json_object(request_path)
    if (set(request) != {"schema_version", "role", "static_field_manifest", "source", "observation_times_us", "numerics"}
            or type(request["schema_version"]) is not int or request["schema_version"] != 2
            or request["role"] != "paired_accelerator_pulse_request"):
        raise ValueError("current paired pulse request required")
    source = request["source"]
    if (not isinstance(source, dict) or set(source) != {"trajectory", "instance_id", "frame_id", "capture_time_us"}
            or source["trajectory"] != trajectory_source.reference
            or trajectory_source.kind != "trajectory_result" or trajectory_source.verify_product_record() is None):
        raise ValueError("held published current trajectory source required")
    numerics = request["numerics"]
    if not isinstance(numerics, dict) or set(numerics) != {"maximum_step_us", "relative_tolerance", "absolute_tolerance", "simion_trajectory_quality"}:
        raise ValueError("explicit pulse numerical controls required")
    quality = numerics["simion_trajectory_quality"]
    trajectory_quality.validate_program_trajectory_quality(quality)
    numerics = {**{key: require_number(value, key, minimum=0.0, strict_minimum=True)
                    for key, value in numerics.items() if key != "simion_trajectory_quality"},
                "simion_trajectory_quality": quality}
    static_manifest_path = record_path(request["static_field_manifest"], base_dir=source_base_dir)
    static_source = read_current_paired_static_field_source(dict(request["static_field_manifest"], path=str(static_manifest_path)))
    static_plan = load_json_object(Path(static_source["plan"]["path"]))
    instance = static_plan["oatof_instance_id"]
    if (static_plan.get("schema_version") != 3 or static_plan["composition_plan"]["scope"]["instance_ids"] != [instance]
            or source["instance_id"] != instance or source["frame_id"] != static_plan["coordinate_frame"]):
        raise ValueError("current trajectory instance/frame differs from the OA-only static scope")
    selection = select_current_prepulse_states(trajectory_source, static_plan=static_plan,
        capture_time_us=source["capture_time_us"], discovery_pilot=discovery_pilot)
    model = selection["model"]
    geometry = model["geometry"]["frontend_geometry"]
    binding = geometry["electrode_bindings"][instance]
    target = static_plan["native_geometry_compilation"]["electrode_bindings"][instance]
    if binding != target:
        raise ValueError("current trajectory and static OA native slot identity differs")
    workpoints = split_scalar_workpoints(model["drive"])
    off = {str(label): workpoints["off"][(instance, group)] for group, label in binding.items()}
    on = {str(label): workpoints["on"][(instance, group)] for group, label in binding.items()}
    states = dict(off_voltages_v=off, operating_voltages_v=on,
                  pulse_voltage_policy_id=model["physics"].get("pulse_voltage_policy_id"))
    condition = finite_pulse_condition(states=states, source_binding=binding, target_binding=target,
        static_on_voltages_v=static_plan["static_on_electrode_voltages_v"], pulse=selection["effective_pulse"],
        source_time=source["capture_time_us"], observation_times_us=request["observation_times_us"])
    bounds = static_plan["numerical_domain"]["pa_bounds_mm"]
    if any(not bounds[f"{axis}_min"] < float(row[f"{axis}_mm"]) < bounds[f"{axis}_max"]
           for row in selection["rows"] for axis in "xyz"):
        raise ValueError("recorded source is outside the static numerical box")
    accelerator = static_plan['accelerator_geometry']
    lower, upper = accelerator['repeller_front_z_mm'], accelerator['grid1_z_mm']
    for row in selection['rows']:
        if not lower <= row['z_mm'] <= upper:
            raise ValueError(f"particle {row['particle_id']} is outside accelerator stage 1")
    output_dir = output_dir.resolve()
    inputs = output_dir / "inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    records = {"author_request": freeze_file(request_path, inputs / "request.json")}
    records["static_field_manifest"] = _freeze(request["static_field_manifest"], inputs / "static_manifest.json", source_base_dir)
    records["static_plan"] = _freeze(static_source["plan"], inputs / "static_plan.json", static_manifest_path.parent)
    records["simion_field_source"] = _freeze(static_source["simion_receipt"], inputs / "simion_field_source.json", static_manifest_path.parent)
    records["trajectory_manifest"] = _freeze(dict(trajectory_source.reference["manifest"], path=str(trajectory_source.manifest_location)),
                                               inputs / "trajectory_manifest.json", source_base_dir)
    for key in ("collection", "source_provenance", "compiled_model", "observations", "clock_authority", "instrument_epoch"):
        records["trajectory_" + key] = _freeze(dict(trajectory_source.data_records[key], path=str(trajectory_source.data_path(key))),
                                               inputs / ("trajectory_" + key + ".json"), source_base_dir)
    state_key = "canonical_source_states"
    records["trajectory_" + state_key] = _freeze(
        dict(trajectory_source.data_records[state_key], path=str(trajectory_source.data_path(state_key))),
        inputs / ("trajectory_" + state_key + ".parquet"), source_base_dir)
    from msplatform.io.simion_single_flight_facts import ROLE
    for prefix, producer in (("trajectory", trajectory_source), ("discovery_pilot", discovery_pilot)):
        if producer is not None:
            role_key = prefix + "_" + ROLE
            records[role_key] = _freeze(dict(producer.data_records[ROLE], path=str(producer.data_path(ROLE))),
                                        inputs / (role_key + ".parquet"), source_base_dir, retention_role="required_evidence")
    if discovery_pilot is not None:
        records["discovery_pilot_manifest"] = _freeze(dict(discovery_pilot.reference["manifest"], path=str(discovery_pilot.manifest_location)),
                                                       inputs / "discovery_pilot_manifest.json", source_base_dir)
        for key in ("collection", "observations", "compiled_model", "source_provenance"):
            records["discovery_pilot_" + key] = _freeze(dict(discovery_pilot.data_records[key], path=str(discovery_pilot.data_path(key))),
                inputs / ("discovery_pilot_" + key + ".json"), source_base_dir)
    from msplatform.components.orthogonal_accelerator.finite_pulse import admitted_pulse_source_rows
    from msplatform.io.paired_pulse_source_table import write_source_table
    metadata = admitted_pulse_source_rows(selection)
    source_table = write_source_table(output_dir / "source.parquet", metadata["rows"],
        frame_id=source["frame_id"], clock_epoch_id=selection["clock"].clock_epoch_id,
        source_time_us=source["capture_time_us"])
    mother_ids = selection["mother_particle_ids"]
    selected_ids = selection["selected_particle_ids"]
    birth_times = {str(pid): selection["states"][pid]["particle_birth_time_us"] for pid in mother_ids}
    plan = dict(schema_version=3, role="paired_accelerator_pulse_plan", static_plan=records["static_plan"],
        model=static_source["model"], source_table=source_table, particle_count=len(selected_ids),
        mass_amu=metadata["mass_amu"], mass_kg=metadata["mass_amu"] * AMU_KG, charge_state=metadata["charge_state"],
        source_time_us=source["capture_time_us"], pulse=dict(on_us=condition["on_us"], off_us=condition["off_us"]),
        observation_times_us=condition["observation_times_us"], numerics=numerics,
        off_electrode_voltages_v=condition["off_voltages_v"], clock_epoch_id=selection["clock"].clock_epoch_id,
        instrument_epoch_us=load_json_object(Path(records["trajectory_instrument_epoch"]["path"]))["instrument_time_us"],
        frame_id=source["frame_id"], source_instance_id=instance, original_mother_particle_ids=mother_ids,
        original_birth_times_us=birth_times, uncontinued_mother_particle_ids=sorted(set(mother_ids)-set(selected_ids)),
        selected_particle_ids=selected_ids, selection_basis=("detector_blind_discovery_winner" if selection["decision"] is not None
            else "all_actual_live_pulse_time_observations"),
        input_records=records, static_source={key: static_source[key] for key in ("manifest", "source_stage", "plan", "solution")},
        claim="preparation_only_no_native_particle_or_field_equivalence_qualification")
    with (output_dir / "paired_accelerator_pulse_plan.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(plan, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return plan
