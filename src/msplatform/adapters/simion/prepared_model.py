"""Compile an explicit physical drive into an unsolved SIMION model snapshot.

No paths, particles, time-step settings or native actions are needed. Geometry
and provider snapshots are authenticated before deriving the sole electrical
projection consumed by both the saved Lua model and field preparation.
"""
from __future__ import annotations

import copy
from dataclasses import asdict
import json
import math
from typing import Any, Mapping

from msplatform.contracts.ip_schedule import resolve_ip_schedule_authorities
from msplatform.contracts.clock import validate_drive_clock
from msplatform.contracts.pulse import validate_pulse_timing
from msplatform.contracts.electrode_sources import validate_contact_voltages
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from .lua_serialization import lua_value


RF_PHYSICS = dict(field_model='external_electrostatic_linear', boundary_policy='native_zero_neumann')
RF_IP_PHYSICS = dict(field_model='external_electrostatic_linear', boundary_policy='grounded_pa_faces')

PHYSICS = dict(field_model='external_electrostatic_linear', boundary_policy='native_zero_neumann',
    pulse_voltage_policy_id='all_accelerator_electrodes_zero_before_pulse_v1')


def _exact(value: Any, fields: set[str], label: str) -> None:
    if not isinstance(value, Mapping) or set(value) != fields:
        raise ValueError(f'{label} fields differ')


def _finite(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError(f'{label} must be finite')
    return float(value)


def validate_independent_geometry(compiled: CompiledSimionGeometry, components: Mapping[str, dict], *, canonical_plan) -> tuple:
    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('prepared model requires compiled SIMION geometry')
    geometry = compiled.frontend_geometry
    plan = geometry['composition_plan']
    if geometry.get('role') in {'simion_independent_oa_geometry', 'simion_independent_rf_geometry'}:
        if not isinstance(canonical_plan, Mapping) or canonical_plan != plan:
            raise ValueError('independent model requires its admitted canonical plan')
    if geometry.get('role') == 'simion_independent_oa_geometry':
        from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators
        selected = plan['scope']['instance_ids']
        if not isinstance(components, Mapping) or set(components) != set(selected):
            raise ValueError('model providers differ from selected independent OA scope')
        actual = compile_independent_accelerators(dict(composition_plan=plan,
            components_resolved=copy.deepcopy(dict(components))), numerics=dict(
                component_domains={name: dict(cell_mm_xyz=domain['cell_mm_xyz'], pa_bounds_mm=domain['bounds_mm'],
                    **({key: domain[key] for key in ('symmetry', 'surface')} if 'symmetry' in domain else {}))
                    for name, domain in geometry['numerical_domains'].items()},
                electrode_group_native_ids=geometry['electrode_bindings']), canonical_plan=canonical_plan)
        if asdict(actual) != asdict(compiled):
            raise ValueError('independent OA geometry differs from its canonical providers')
        return selected
    if geometry.get('role') == 'simion_independent_rf_geometry':
        from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles
        selected = plan['scope']['instance_ids']
        if not isinstance(components, Mapping) or set(components) != set(selected):
            raise ValueError('model providers differ from selected independent RF scope')
        snapshots = copy.deepcopy(compiled.components_resolved)
        snapshots.update(copy.deepcopy(dict(components)))
        actual = compile_independent_multipoles(dict(composition_plan=plan, components_resolved=snapshots),
            numerics=dict(component_domains={name: dict(cell_mm_xyz=domain['cell_mm_xyz'])
                for name, domain in geometry['numerical_domains'].items()},
                electrode_group_native_ids=geometry['electrode_bindings']), canonical_plan=canonical_plan)
        if asdict(actual) != asdict(compiled):
            raise ValueError('independent RF geometry differs from its canonical providers')
        return selected
    raise ValueError('legacy composite prepared-model production is retired; use independent components')


def validate_model_timing(drive: Mapping[str, Any], *, requires_pulse: bool = True, static_only: bool = False) -> None:
    validate_drive_clock(drive['clock'])
    # This native model implements omega*t+phase only at the existing zero anchor.
    if drive['clock']['phase_reference_instrument_time_us'] != 0. and not static_only:
        raise ValueError('this SIMION model adapter supports phase reference instrument time 0 only')
    if requires_pulse:
        validate_pulse_timing(drive['pulse'])





def _compile_static_raw_model(compiled, components, *, drive, physics, canonical_plan, admitted_neutral_members, admit_schedule):
    """Bind a workpoint to the exact upstream-admitted raw neutral geometry."""
    from msplatform.adapters.simion import generic_geometry

    geometry = compiled.frontend_geometry
    if 'producer_validated_members' in geometry:
        raise ValueError('published neutral model requires its producer admission')
    snapshot = geometry['source_snapshot']
    multi = geometry['role'] == 'simion_neutral_multi_domain_collision_geometry'
    if not multi and components != snapshot['components_resolved']:
        raise ValueError('static world model providers differ from the source snapshot')
    if (not isinstance(canonical_plan, Mapping) or canonical_plan != snapshot['composition_plan']
            or not isinstance(admitted_neutral_members, tuple) or not admitted_neutral_members):
        raise ValueError('raw neutral model requires admitted canonical plan and members')
    if multi:
        render = generic_geometry._compile_multi_from_members
        numerics = generic_geometry._multi_numerics(geometry)
        message = 'multi-domain geometry differs from canonical source'
    else:
        render = generic_geometry._compile_generic_from_members
        numerics = generic_geometry._neutral_numerics(geometry)
        message = 'static world geometry differs from its canonical source snapshot'
    if render(copy.deepcopy(snapshot), numerics=numerics, members=admitted_neutral_members) != compiled:
        raise ValueError(message)
    return _finish_static_world_model(compiled, components, drive=drive, physics=physics, admit_schedule=admit_schedule)


def _compile_static_world_published_model(compiled, components, *, drive, physics, canonical_neutral_layout, admit_schedule=None):
    """Consume a producer-validated projection after the public artifact check."""
    from msplatform.adapters.simion.generic_geometry import validate_published_neutral_geometry, validate_published_multi_domain_geometry
    if compiled.frontend_geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry':
        validate_published_multi_domain_geometry(compiled, canonical_neutral_layout=canonical_neutral_layout)
    else:
        validate_published_neutral_geometry(compiled, canonical_neutral_layout=canonical_neutral_layout)
    return _finish_static_world_model(compiled, components, drive=drive, physics=physics, admit_schedule=admit_schedule)





def _finish_static_world_model(compiled, components, *, drive, physics, admit_schedule):
    geometry = compiled.frontend_geometry
    if components != geometry['source_snapshot']['components_resolved']:
        raise ValueError('static world model providers differ from the source snapshot')
    if not isinstance(physics, Mapping) or dict(physics) != RF_PHYSICS:
        raise ValueError('static world model requires linear zero-Neumann physics')
    if not isinstance(drive, Mapping) or not {'groups','clock'} <= set(drive) or set(drive)-{'groups','clock','pulse','ip_schedule','ip_schedules'}:
        raise ValueError('world model drive requires explicit groups and clock')
    if not isinstance(drive['groups'], Mapping): raise ValueError('world model groups must be a mapping')
    rows_all = [row for group in drive['groups'].values() if isinstance(group, Mapping) for row in group.values()]
    dynamic = any(isinstance(row, Mapping) and row.get('kind') in {'rf','pulse','ip_schedule'} for row in rows_all)
    has_pulse = any(isinstance(row, Mapping) and row.get('kind') == 'pulse' for row in rows_all)
    scheduled = {instance for instance, group in drive['groups'].items() if isinstance(group, Mapping)
                 and any(isinstance(row, Mapping) and row.get('kind') == 'ip_schedule' for row in group.values())}
    single = 'ip_schedule' in drive
    multiple = 'ip_schedules' in drive
    authorities = resolve_ip_schedule_authorities(drive, scheduled)
    if authorities and not callable(admit_schedule):
        raise ValueError('scheduled world model requires application schedule admission')
    frozen_schedules = {
        instance: admit_schedule(schedule, drive['clock'], compiled, components,
            geometry['source_snapshot']['composition_plan']['scope']['instance_ids'],
            instance, drive['groups'][instance])
        for instance, schedule in authorities.items()
    }
    if has_pulse != ('pulse' in drive): raise ValueError('pulse timing must match world drive groups')
    validate_model_timing(drive, requires_pulse=has_pulse, static_only=not dynamic)
    multi = geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry'
    mappings = [(f'domain_{i:02d}', geometry['domains'][name]['electrode_mapping'])
                for i,name in enumerate(geometry['domain_order'],1)] if multi else [('world',geometry['electrode_mapping'])]
    groups = {}
    for domain,mapping in mappings:
        for row in mapping:
            groups.setdefault(row['instance_id'], {}).setdefault(row['electrode_group_id'], []).append(dict(domain=domain,electrode_id=row['native_id']))
    _exact(drive['groups'], set(groups), 'static world drive instances')
    rows = []
    for instance, bindings in groups.items():
        _exact(drive['groups'][instance], set(bindings), 'static world drive groups')
        for group, targets in bindings.items():
            value = drive['groups'][instance][group]
            if not isinstance(value, Mapping): raise ValueError('world group drive must be a mapping')
            kind = value.get('kind')
            fields = {'static': {'kind','voltage_v'}, 'pulse': {'kind','off_voltage_v','on_voltage_v'},
                      'rf': {'kind','waveform','frequency_hz','phase_rad','rf_amplitude_v','polarity','common_mode_v','dc_v'},
                      'ip_schedule': {'kind','schedule_index'}}
            if kind not in fields: raise ValueError('unsupported world group drive kind')
            _exact(value, fields[kind], 'world group voltage')
            for key in fields[kind]-{'kind','waveform'}: _finite(value[key], 'world '+key)
            if kind == 'rf' and (value['waveform'] not in {'sine','cosine'} or value['frequency_hz'] <= 0 or value['rf_amplitude_v'] < 0 or value['polarity'] not in {-1,1}):
                raise ValueError('unsupported RF waveform, frequency, amplitude or polarity')
            rows.append(dict(instance_id=instance, electrode_group_id=group,
                native_targets=copy.deepcopy(targets), **copy.deepcopy(dict(value))))
    contacts = [contact for name in geometry['domain_order'] for contact in geometry['domains'][name].get('contact_obligations', [])] if multi else geometry.get('contact_obligations', [])
    validate_contact_voltages(contacts, drive['groups'])
    normalized_drive = copy.deepcopy(dict(drive))
    if single: normalized_drive['ip_schedule'] = frozen_schedules[next(iter(scheduled))]
    if multiple: normalized_drive['ip_schedules'] = frozen_schedules
    document = dict(schema_version=1, role='compiled_prepared_simion_model', field_status='not_solved',
        source_status='not_requested', native_frame_id=geometry['source_snapshot']['composition_plan']['composition']['assembly_frame_id'] if multi else geometry['domain']['frame_id'], geometry=asdict(compiled),
        components_resolved=copy.deepcopy(dict(components)), drive=normalized_drive,
        physics=copy.deepcopy(dict(physics)), native_drive_rows=rows)
    document = json.loads(json.dumps(document, sort_keys=True, allow_nan=False))
    document['model_identity_sha256'] = canonical_json_sha256(document).lower()
    return CompiledPreparedModel(json.dumps(document, sort_keys=True, separators=(',', ':'), ensure_ascii=False))



def _assemble_split_model(compiled, components, *, drive, physics, domains, rf):
    """Lower the application-admitted drives into the exact SIMION targets."""
    geometry = compiled.frontend_geometry
    oa, tof = geometry["oa_instance_id"], geometry["tof_instance_id"]
    targets = geometry["downstream_targets"]
    oa_targets = {group: [dict(domain=name, electrode_id=label) for name in domains]
                  for group, label in geometry["electrode_bindings"][oa].items()}
    all_targets = {oa: oa_targets, tof: targets}
    carrier, rf_groups = {}, {}
    for instance in rf:
        all_targets[instance] = {group: [dict(domain=name, electrode_id=label) for name in domains]
                                 for group, label in geometry["electrode_bindings"][instance].items()}
        rf_groups[instance] = {}
        for group, row in drive["groups"][instance].items():
            label = geometry["electrode_bindings"][instance][group]
            carrier[label] = row["voltage_v"] if row["kind"] == "static" else row["common_mode_v"] + row["dc_v"]
            if row["kind"] == "rf":
                rf_groups[instance][label] = 1 if row["polarity"] == 1 else 2
    rows = [dict(instance_id=instance, electrode_group_id=group, native_targets=all_targets[instance][group],
                 **drive["groups"][instance][group])
            for instance in sorted(drive["groups"]) for group in sorted(drive["groups"][instance])]
    on = {label: (drive["groups"][oa][group]["on_voltage_v"] if drive["groups"][oa][group]["kind"] == "pulse"
                  else drive["groups"][oa][group]["voltage_v"]) for group, label in geometry["electrode_bindings"][oa].items()}
    downstream = copy.deepcopy(compiled)
    downstream_voltages = {}
    for group, members in targets.items():
        for member in members:
            target = member["domain"], member["electrode_id"]
            if target in downstream_voltages:
                raise ValueError("duplicate downstream SIMION electrode target")
            downstream_voltages[target] = drive["groups"][tof][group]["voltage_v"]
    # The detector target participates in drive binding, but has no GEM voltage row.
    downstream_voltages.pop(("detector", 1), None)
    for spec in downstream.downstream_specs:
        if spec["role"] == "detector":
            continue
        for row in spec["template_variables"]["component"]["electrodes"]:
            target = spec["role"], row["local_electrode_id"]
            if target not in downstream_voltages:
                raise ValueError("missing downstream SIMION electrode target")
            row["voltage_v"] = downstream_voltages.pop(target)
    if downstream_voltages:
        raise ValueError("unbound downstream SIMION electrode target")
    contract = downstream.frontend_geometry["downstream_build_contract"]
    contract["electrodes_v"]["midgrid"] = drive["groups"][tof]["reflectron_midgrid"]["voltage_v"]
    contract["electrodes_v"]["backplate"] = drive["groups"][tof]["reflectron_backplate"]["voltage_v"]
    document = dict(schema_version=1, role="compiled_prepared_simion_model", field_status="not_solved",
        source_status="not_requested", geometry=asdict(compiled), components_resolved=copy.deepcopy(dict(components)),
        drive=copy.deepcopy(dict(drive)), physics=copy.deepcopy(dict(physics)), native_drive_rows=rows,
        electrical_projection=dict(carrier=carrier, rf_groups=rf_groups, accelerator_on=on), downstream_geometry=asdict(downstream))
    document = json.loads(json.dumps(document, sort_keys=True, allow_nan=False))
    document["model_identity_sha256"] = canonical_json_sha256(document).lower()
    return CompiledPreparedModel(json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False))

def compile_prepared_model(compiled: CompiledSimionGeometry, components_resolved: Mapping[str, dict], *,
                           drive: Mapping[str, Any], physics: Mapping[str, Any],
                           canonical_plan=None, admitted_neutral_members=None, admit_schedule=None,
                           canonical_neutral_layout=None) -> CompiledPreparedModel:
    """Return a complete physical-drive snapshot, not a solved/published artifact."""
    if compiled.frontend_geometry.get("role") == "simion_split_oa_tof_geometry":
        raise ValueError("split prepared model requires application drive admission")
    if compiled.frontend_geometry.get('role') in {'simion_neutral_world_collision_geometry',
                                                 'simion_neutral_multi_domain_collision_geometry'}:
        if canonical_neutral_layout is not None:
            if canonical_plan is not None or admitted_neutral_members is not None:
                raise ValueError('published neutral model cannot use raw geometry admission')
            return _compile_static_world_published_model(compiled, components_resolved, drive=drive,
                physics=physics, canonical_neutral_layout=canonical_neutral_layout, admit_schedule=admit_schedule)
        return _compile_static_raw_model(compiled, components_resolved, drive=drive, physics=physics,
            canonical_plan=canonical_plan, admitted_neutral_members=admitted_neutral_members, admit_schedule=admit_schedule)
    if compiled.frontend_geometry.get('role') in {'simion_ip_mr_complete_geometry', 'simion_oa_mr_complete_geometry'}:
        raise ValueError('joint MR prepared model requires application admission')
    if compiled.frontend_geometry.get('role') == 'simion_independent_rf_geometry':
        raise ValueError('independent RF prepared model requires application drive admission')
    if compiled.frontend_geometry.get('role') == 'simion_independent_oa_geometry':
        raise ValueError('independent OA prepared model requires application drive admission')
    raise ValueError('legacy composite prepared-model production is retired; use independent components')


def _assemble_independent_model(compiled, components_resolved, *, drive, physics):
    """Encode admitted scientific drive rows using the exact native target labels."""
    mappings = compiled.frontend_geometry['electrode_bindings']
    rows = [dict(instance_id=instance, electrode_group_id=group,
            native_targets=[dict(domain=instance, electrode_id=mappings[instance][group])], **value)
            for instance, groups in drive['groups'].items() for group, value in groups.items()]
    document = dict(schema_version=1, role='compiled_prepared_simion_model',
        field_status='not_solved', source_status='not_requested',
        native_frame_id=compiled.frontend_geometry['composition_plan']['assembly_frame_id'],
        geometry=asdict(compiled), components_resolved=copy.deepcopy(dict(components_resolved)),
        drive=copy.deepcopy(dict(drive)), physics=copy.deepcopy(dict(physics)), native_drive_rows=rows)
    return _seal_prepared_model(document)


def compile_admitted_drive(compiled, components_resolved, *, drive, physics,
                           split_domains=None, split_rf=None, native_instances=None, mr_voltages=None):
    """Encode an application-admitted drive into the SIMION model contract."""
    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('prepared model requires compiled SIMION geometry')
    geometry = compiled.frontend_geometry
    role = geometry.get('role')
    if role in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry'}:
        if split_domains is not None or split_rf is not None or native_instances is not None or mr_voltages is not None:
            raise ValueError('independent model received another native layout')
        return _assemble_independent_model(compiled, components_resolved, drive=drive, physics=physics)
    if role == 'simion_split_oa_tof_geometry':
        if split_domains is None or split_rf is None or native_instances is not None or mr_voltages is not None:
            raise ValueError('split model needs its admitted native domains')
        return _assemble_split_model(compiled, components_resolved, drive=drive, physics=physics,
                                     domains=split_domains, rf=split_rf)
    if role not in {'simion_rf_ip_geometry', 'simion_oa_mr_complete_geometry',
                    'simion_ip_mr_complete_geometry'} or not isinstance(native_instances, Mapping):
        raise ValueError('model needs an admitted joint native drive')
    if split_domains is not None or split_rf is not None:
        raise ValueError('joint model received split native domains')
    maps = geometry['electrode_bindings']
    native_rows = []
    rf, ip, mr, oa = (native_instances.get(name) for name in ('rf', 'ip', 'mr', 'oa'))
    if role == 'simion_rf_ip_geometry':
        if set(native_instances) != {'rf', 'ip'} or mr_voltages is not None:
            raise ValueError('RF–IP model requires its admitted component identities')
        native_rows.extend(dict(instance_id=rf, electrode_group_id=group,
            native_targets=[dict(domain='parent', electrode_id=maps[rf][group])], **value)
            for group, value in drive['groups'][rf].items())
        native_rows.extend(dict(instance_id=ip, electrode_group_id=row['name'], kind='ip_schedule',
            schedule_index=row['electrode_id'], native_targets=[dict(domain='parent', electrode_id=maps[ip][row['name']])])
            for row in components_resolved[ip]['projection']['electrodes'])
    elif role == 'simion_oa_mr_complete_geometry':
        if set(native_instances) != {'oa', 'mr'} or not isinstance(mr_voltages, Mapping):
            raise ValueError('OA–MR model requires its admitted component identities and voltages')
        groups = [row['electrode_group_id'] for row in geometry['composition_plan']['components'][oa]['component_electrodes']]
        native_rows.extend(dict(instance_id=oa, electrode_group_id=group,
            native_targets=[dict(domain=oa, electrode_id=maps[oa][group])], **copy.deepcopy(drive['oa_groups'][group]))
            for group in groups)
        native_rows.extend(dict(instance_id=mr, electrode_group_id=group,
            native_targets=[dict(domain=mr+('_detector' if group == 'detector' else '_analyzer'),
                                 electrode_id=maps[mr][group])], kind='static', voltage_v=value)
            for group, value in mr_voltages.items())
    else:
        if set(native_instances) != ({'ip', 'mr', 'rf'} if rf else {'ip', 'mr'}) or not isinstance(mr_voltages, Mapping):
            raise ValueError('IP–MR model requires its admitted component identities and voltages')
        if rf:
            native_rows.extend(dict(instance_id=rf, electrode_group_id=group,
                native_targets=[dict(domain=rf, electrode_id=maps[rf][group])], **value)
                for group, value in drive['groups'][rf].items())
        native_rows.extend(dict(instance_id=ip, electrode_group_id=row['name'], kind='ip_schedule',
            schedule_index=row['electrode_id'], native_targets=[dict(domain=ip, electrode_id=maps[ip][row['name']])])
            for row in components_resolved[ip]['projection']['electrodes'])
        roles = geometry['electrode_group_roles'][mr]
        native_rows.extend(dict(instance_id=mr, electrode_group_id=group,
            native_targets=[dict(domain=mr+('_detector' if roles[group] == 'detector' else '_analyzer'),
                                 electrode_id=maps[mr][group])], kind='static', voltage_v=value)
            for group, value in mr_voltages.items())
    targets = [(row['native_targets'][0]['domain'], row['native_targets'][0]['electrode_id']) for row in native_rows]
    duplicate = len(targets) != len(set(targets))
    if role == 'simion_rf_ip_geometry' and duplicate:
        raise ValueError('RF–IP model native labels are ambiguous')
    if role == 'simion_oa_mr_complete_geometry' and duplicate:
        raise ValueError('OA–MR native targets alias within an asset')
    if role == 'simion_ip_mr_complete_geometry' and (duplicate or any(type(eid) is not int or eid <= 0 for _, eid in targets)):
        raise ValueError('IP–MR native targets must be positive and distinct within each asset')
    document = dict(schema_version=1, role='compiled_prepared_simion_model',
        field_status='not_solved', source_status='not_requested',
        native_frame_id=geometry['composition_plan']['assembly_frame_id'],
        geometry=asdict(compiled), components_resolved=copy.deepcopy(dict(components_resolved)),
        drive=copy.deepcopy(dict(drive)), physics=copy.deepcopy(dict(physics)),
        native_drive_rows=copy.deepcopy(native_rows))
    return _seal_prepared_model(document)


def _seal_prepared_model(document: dict) -> CompiledPreparedModel:
    """Encode an admitted model using the existing canonical SIMION document."""
    document = json.loads(json.dumps(document, sort_keys=True, allow_nan=False))
    document['model_identity_sha256'] = canonical_json_sha256(document).lower()
    return CompiledPreparedModel(json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False))


def require_prepared_model(model: CompiledPreparedModel) -> dict:
    """Check serialized identity before any pure consumer uses its private view."""
    if not isinstance(model, CompiledPreparedModel):
        raise TypeError('field preparation requires a CompiledPreparedModel')
    document = model.document
    identity = document.pop('model_identity_sha256', None)
    if canonical_json_sha256(document).lower() != identity:
        raise ValueError('prepared model identity differs')
    if document.get('role') != 'compiled_prepared_simion_model' or document.get('field_status') != 'not_solved':
        raise ValueError('prepared model kind/status differs')
    document['model_identity_sha256'] = identity
    return document


def render_model_configuration(model: CompiledPreparedModel) -> str:
    """Save the actual Lua consumer input; it contains no particles or field paths."""
    document = require_prepared_model(model)
    configuration = dict(schema_version=1, role='simion_model_drive',
        model_identity_sha256=document['model_identity_sha256'], clock=document['drive']['clock'],
        groups=document['native_drive_rows'])
    if 'native_frame_id' in document:
        configuration['native_frame_id'] = document['native_frame_id']
    if 'ip_schedule' in document['drive']:
        configuration['ip_schedule'] = copy.deepcopy(document['drive']['ip_schedule'])
    if 'ip_schedules' in document['drive']:
        configuration['ip_schedules'] = copy.deepcopy(document['drive']['ip_schedules'])
    if 'pulse' in document['drive']:
        configuration['pulse'] = document['drive']['pulse']
    return 'return ' + lua_value(configuration) + '\n'


def model_geometry(model: CompiledPreparedModel, *, downstream_drive: bool = False) -> CompiledSimionGeometry:
    """Restore the typed geometry view from the verified portable JSON snapshot."""
    document = require_prepared_model(model)
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_ip_mr_complete_geometry':
        raise ValueError('IP–MR continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_oa_mr_complete_geometry':
        raise ValueError('OA–MR continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_rf_ip_geometry':
        raise ValueError('RF–IP continuous tracing is not supported')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_independent_rf_geometry':
        raise ValueError('independent RF fields/tracing require a separately validated fractional field protocol')
    if downstream_drive and document['geometry']['frontend_geometry'].get('role') == 'simion_independent_oa_geometry':
        raise ValueError('independent OA fields/tracing require a separately validated field protocol')
    values = document['downstream_geometry' if downstream_drive else 'geometry']
    values['downstream_specs'] = tuple(values['downstream_specs'])
    return CompiledSimionGeometry(**values)
