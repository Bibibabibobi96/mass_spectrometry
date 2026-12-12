"""Admit independent or raw neutral model geometry before native re-rendering."""
from __future__ import annotations

import copy
from dataclasses import asdict
from typing import Any, Mapping

from msplatform.adapters.simion.model_types import CompiledPreparedModel, CompiledSimionGeometry
from msplatform.adapters.simion.prepared_model import (
    PHYSICS, RF_IP_PHYSICS, RF_PHYSICS, _assemble_independent_model, _assemble_split_model,
    _authorities, _exact, _finite, _seal_prepared_model,
    _validate_timing, _compile_static_world_published_model, compile_prepared_model,
    model_geometry, require_prepared_model,
)
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.io.file_identity import canonical_json_sha256


def _independent_canonical_plan(compiled):
    """Rebuild the selected parent/scope; a frozen candidate plan is not its own authority."""
    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('prepared model requires compiled SIMION geometry')
    geometry = compiled.frontend_geometry
    providers = {
        'simion_independent_oa_geometry': 'orthogonal_accelerator',
        'simion_independent_rf_geometry': 'rf_multipole_ion_optics',
    }
    provider = providers.get(geometry.get('role'))
    if provider is None:
        return None
    plan = geometry['composition_plan']
    canonical = compile_assembly_layout(plan['composition'], plan['components'], local_scope=plan.get('local_scope'))
    if canonical != plan:
        raise ValueError('independent model plan differs from its canonical mechanical parent')
    selected = canonical['scope']['instance_ids']
    if not selected or any(canonical['components'][name]['component_id'] != provider for name in selected):
        raise ValueError('independent model geometry role does not match the selected providers')
    return canonical


def _validated_ip_schedule(schedule, clock, compiled, components, selected, ip):
    """Authenticate selected provider bytes around the component-owned schedule."""
    from msplatform.components.ion_processor.timing import validate_schedule_authority
    frozen = validate_schedule_authority(schedule, clock, components[ip])
    baseline = frozen['baseline']
    neutral = compiled.frontend_geometry.get('role') in {'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}
    snapshot = compiled.frontend_geometry['source_snapshot'] if neutral else None
    plan = snapshot['composition_plan'] if neutral else compiled.frontend_geometry['composition_plan']
    if neutral:
        if canonical_json_sha256({'baseline': baseline}).lower() != canonical_json_sha256(snapshot['components_source'][ip]).lower():
            raise ValueError('IP schedule baseline differs from selected physical authority')
        for name in selected:
            value = {'source': snapshot['components_source'][name], 'resolved': components[name],
                     'interface': plan['components'][name]}
            if compiled.provider_content_identities[name] != {'content_sha256': canonical_json_sha256(value).lower()}:
                raise ValueError('joint model provider identity differs')
    else:
        if canonical_json_sha256({'baseline':baseline}).lower() != compiled.provider_content_identities[ip]['source_content_sha256']:
            raise ValueError('IP schedule baseline differs from selected physical authority')
        for name in selected:
            identity = compiled.provider_content_identities[name]
            if identity['resolved_content_sha256'] != canonical_json_sha256(components[name]).lower() or identity['component_interface_sha256'] != canonical_json_sha256(plan['components'][name]).lower():
                raise ValueError('joint model provider identity differs')
    return frozen


def _admit_world_ip_schedule(schedule, clock, compiled, components, selected, ip, group_drives):
    """Validate the component schedule, frozen derivation and physical electrode indices."""
    schedule_input = copy.deepcopy(schedule)
    supplied_timing = schedule_input.pop('native_timing', None)
    frozen = _validated_ip_schedule(schedule_input, clock, compiled, components, selected, ip)
    if supplied_timing is not None and supplied_timing != frozen['native_timing']:
        raise ValueError('IP schedule native timing differs')
    electrodes = components[ip]['projection']['electrodes']
    expected = {row['name']: row['electrode_id'] for row in electrodes}
    actual = {name: row.get('schedule_index') for name, row in group_drives.items()
              if isinstance(row, Mapping) and row.get('kind') == 'ip_schedule'}
    if (len(expected) != len(electrodes) or actual != expected
            or any(type(index) is not int for index in actual.values())
            or len(set(expected.values())) != len(expected)):
        raise ValueError('IP schedule groups or indices differ from selected physical authority')
    return frozen


def compile_admitted_published_neutral_model(compiled, components, *, drive, physics, canonical_neutral_layout):
    """Compile the selected published geometry with owning schedule admission."""
    return _compile_static_world_published_model(compiled, components, drive=drive, physics=physics,
        canonical_neutral_layout=canonical_neutral_layout, admit_schedule=_admit_world_ip_schedule)


def _compile_rf_ip_model(compiled: CompiledSimionGeometry, components: Mapping[str, dict], *,
                         drive: Mapping[str, Any], physics: Mapping[str, Any]) -> CompiledPreparedModel:
    """Bind one explicit joint schedule to the exact public zero-epoch clock."""
    from msplatform.components.rf_multipole.drive import validate_multipole_groups
    from msplatform.assembly.connection import resolve_rf_ip_connection

    geometry = compiled.frontend_geometry
    plan, maps = geometry['composition_plan'], geometry['electrode_bindings']
    selected = plan['scope']['instance_ids']
    rf, ip = resolve_rf_ip_connection(plan)
    if set(components) != {rf, ip}:
        raise ValueError('joint model requires exact RF and IP providers')
    if not isinstance(physics, Mapping) or dict(physics) != RF_IP_PHYSICS or geometry.get('boundary') != 'grounded_pa_faces':
        raise ValueError('RF–IP model requires its actual grounded-face BVP')
    _exact(drive, {'groups', 'clock', 'ip_schedule'}, 'RF–IP drive')
    _validate_timing(drive, requires_pulse=False)
    frozen = _validated_ip_schedule(drive['ip_schedule'], drive['clock'], compiled, components, selected, ip)
    expected = _rf_groups(compiled, components, (rf,))
    validate_multipole_groups(drive['groups'], expected)
    electrodes = components[ip]['projection']['electrodes']
    if len(electrodes) != 15 or set(maps[ip]) != {row['name'] for row in electrodes}:
        raise ValueError('IP scientific groups differ from selected metal')
    rows = [dict(instance_id=rf, electrode_group_id=group,
                 native_targets=[dict(domain='parent', electrode_id=maps[rf][group])], **value)
            for group, value in drive['groups'][rf].items()]
    rows += [dict(instance_id=ip, electrode_group_id=row['name'], kind='ip_schedule',
                  schedule_index=row['electrode_id'], native_targets=[dict(domain='parent', electrode_id=maps[ip][row['name']])])
             for row in electrodes]
    if len({row['native_targets'][0]['electrode_id'] for row in rows}) != len(rows):
        raise ValueError('RF–IP model native labels are ambiguous')
    full_drive = dict(groups=copy.deepcopy(drive['groups']), clock=copy.deepcopy(drive['clock']), ip_schedule=frozen)
    document = dict(schema_version=1, role='compiled_prepared_simion_model', field_status='not_solved',
                    source_status='not_requested', native_frame_id=plan['assembly_frame_id'],
                    geometry=asdict(compiled), components_resolved=copy.deepcopy(dict(components)),
                    drive=full_drive, physics=copy.deepcopy(dict(physics)), native_drive_rows=rows)
    return _seal_prepared_model(document)


def _validated_mr_voltages(authority: Mapping[str, Any], resolved: dict, mapping: Mapping) -> dict:
    """Validate the actual candidate and project every MR scientific voltage."""
    from msplatform.components.multi_reflection_tof.drive import scientific_group_voltages

    values = scientific_group_voltages(authority, resolved)
    if set(values) != set(mapping):
        raise ValueError('MR voltage authority does not cover exact scientific groups')
    return values


def _admit_mr_model_assembly(compiled, components, *, expect_ip):
    """Reuse the actual physical Assembly authority for new models and cold replay."""
    from msplatform.assembly.models.oa_mr import resolve_mr_assembly_geometry
    from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
    from msplatform.contracts.machine_contracts import validate_composition_plan_contract

    plan = compiled.frontend_geometry['composition_plan']
    validate_composition_plan_contract(plan)
    selected = plan['scope']['instance_ids']
    if set(components) != set(selected) or set(compiled.components_resolved) != set(selected):
        raise ValueError('MR model selected component scope differs')
    upstream, mr, rf, is_ip, poses, _ = resolve_mr_assembly_geometry(
        plan, components, oa_members=iter_geometry_members)
    if is_ip != expect_ip:
        raise ValueError('MR model geometry role differs from its selected physical Assembly')
    return plan, upstream, mr, rf, poses


def _compile_oa_mr_model(compiled: CompiledSimionGeometry, components: Mapping[str, dict], *,
                        drive: Mapping[str, Any], physics: Mapping[str, Any]) -> CompiledPreparedModel:
    """Bind explicit OA waveform and MR physical voltages to three actual assets."""
    from msplatform.components.orthogonal_accelerator.drive import validate_oa_drive

    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('OA–MR requires compiled SIMION geometry')
    geo = compiled.frontend_geometry
    if geo.get('role') != 'simion_oa_mr_complete_geometry' or dict(physics) != RF_PHYSICS:
        raise ValueError('unsupported OA–MR geometry or physics')
    plan, oa, mr, _, poses = _admit_mr_model_assembly(compiled, components, expect_ip=False)
    for name in plan['scope']['instance_ids']:
        if compiled.provider_content_identities.get(name) != dict(
            resolved_content_sha256=canonical_json_sha256(components[name]).lower(),
            component_interface_sha256=canonical_json_sha256(plan['components'][name]).lower()):
            raise ValueError(f'{name}: stale model provider identity')
    asset_components = geo['asset_components']
    if set(compiled.frontend_gems) != {oa, mr+'_analyzer', mr+'_detector'}:
        raise ValueError('OA–MR requires its three complete geometry assets')
    if asset_components != {oa: oa, mr+'_analyzer': mr, mr+'_detector': mr}:
        raise ValueError('OA–MR asset component ownership differs')
    if geo['asset_poses'] != {name: poses[owner] for name, owner in asset_components.items()}:
        raise ValueError('OA–MR physical asset poses differ from Assembly')
    _exact(drive, {'clock', 'oa_groups', 'pulse', 'mr_authority'}, 'OA–MR drive')
    mappings = geo['electrode_bindings']
    oa_drive = dict(groups={oa: drive['oa_groups']}, clock=drive['clock'], pulse=drive['pulse'])
    _validate_timing(oa_drive, requires_pulse=validate_oa_drive(oa_drive, {oa: mappings[oa]}))
    values = _validated_mr_voltages(drive['mr_authority'], components[mr], mappings[mr])
    oa_group_ids = [row['electrode_group_id'] for row in plan['components'][oa]['component_electrodes']]
    native_rows = [dict(instance_id=oa, electrode_group_id=group,
                        native_targets=[dict(domain=oa, electrode_id=mappings[oa][group])],
                        **copy.deepcopy(drive['oa_groups'][group]))
                   for group in oa_group_ids]
    native_rows.extend(dict(instance_id=mr, electrode_group_id=group,
                            native_targets=[dict(domain=mr+('_detector' if group == 'detector' else '_analyzer'),
                                                 electrode_id=mappings[mr][group])], kind='static', voltage_v=value)
                       for group, value in values.items())
    targets = [(row['native_targets'][0]['domain'], row['native_targets'][0]['electrode_id']) for row in native_rows]
    if len(set(targets)) != len(targets):
        raise ValueError('OA–MR native targets alias within an asset')
    document = dict(schema_version=1, role='compiled_prepared_simion_model', field_status='not_solved',
                    source_status='not_requested', native_frame_id=plan['assembly_frame_id'],
                    geometry=asdict(compiled), components_resolved=copy.deepcopy(dict(components)),
                    drive=copy.deepcopy(dict(drive)), physics=copy.deepcopy(dict(physics)), native_drive_rows=native_rows)
    return _seal_prepared_model(document)


def _compile_ip_mr_model(compiled: CompiledSimionGeometry, components: Mapping[str, dict], *,
                        drive: Mapping[str, Any], physics: Mapping[str, Any]) -> CompiledPreparedModel:
    """Bind exact physical authorities and an explicit requested future BVP.

    Grounded PA faces are the caller's requested common-domain policy. The
    three local geometry assets do not establish or realize a coupled field.
    """
    if not isinstance(compiled, CompiledSimionGeometry):
        raise TypeError('IP–MR requires compiled SIMION geometry')
    geo=compiled.frontend_geometry
    if geo.get('role')!='simion_ip_mr_complete_geometry' or not isinstance(physics,Mapping) or dict(physics)!=RF_IP_PHYSICS:
        raise ValueError('IP–MR requires explicit requested grounded-face linear physics')
    plan, ip, mr, rf, poses = _admit_mr_model_assembly(compiled, components, expect_ip=True)
    selected = plan['scope']['instance_ids']
    if dict(components)!=compiled.components_resolved:
        raise ValueError('IP–MR resolved components differ from compiled geometry')
    expected_assets={ip:ip,mr+'_analyzer':mr,mr+'_detector':mr}
    if rf: expected_assets[rf]=rf
    if geo['asset_components']!=expected_assets or set(compiled.frontend_gems)!=set(expected_assets) or set(geo['numerical_domains'])!=set(expected_assets):
        raise ValueError('IP–MR requires its exact component-owned geometry assets')
    if geo['asset_poses'] != {name: poses[owner] for name, owner in expected_assets.items()}:
        raise ValueError('IP–MR physical asset poses differ from Assembly')
    _exact(drive,{'clock','ip_schedule','mr_authority'} | ({'groups'} if rf else set()),'IP–MR drive')
    _validate_timing(drive,requires_pulse=False)
    frozen=_validated_ip_schedule(drive['ip_schedule'],drive['clock'],compiled,components,selected,ip)
    mappings=geo['electrode_bindings']
    if set(mappings)!=set(selected): raise ValueError('IP–MR scientific component maps differ')
    if rf:
        from msplatform.components.rf_multipole.drive import validate_multipole_groups

        expected = _rf_groups(compiled, components, (rf,))
        validate_multipole_groups(drive['groups'],expected)
    electrodes=components[ip]['projection']['electrodes']
    if len(electrodes)!=15 or set(mappings[ip])!={row['name'] for row in electrodes}:
        raise ValueError('IP scientific groups differ from selected metal')
    values=_validated_mr_voltages(drive['mr_authority'],components[mr],mappings[mr])
    roles=geo['electrode_group_roles'][mr]
    expected_roles={row['electrode_group_id']:row['role'] for row in plan['components'][mr]['component_electrodes']}
    if roles!=expected_roles or set(roles)!=set(values): raise ValueError('MR scientific group roles differ')
    rows=[]
    if rf:
        rows.extend(dict(instance_id=rf,electrode_group_id=group,
                         native_targets=[dict(domain=rf,electrode_id=mappings[rf][group])],**value)
                    for group,value in drive['groups'][rf].items())
    rows.extend(dict(instance_id=ip,electrode_group_id=row['name'],kind='ip_schedule',schedule_index=row['electrode_id'],
               native_targets=[dict(domain=ip,electrode_id=mappings[ip][row['name']])]) for row in electrodes)
    rows.extend(dict(instance_id=mr,electrode_group_id=name,kind='static',voltage_v=value,
                     native_targets=[dict(domain=mr+('_detector' if roles[name]=='detector' else '_analyzer'),
                                          electrode_id=mappings[mr][name])]) for name,value in values.items())
    targets=[(row['native_targets'][0]['domain'],row['native_targets'][0]['electrode_id']) for row in rows]
    if any(type(eid) is not int or eid<=0 for _,eid in targets) or len(targets)!=len(set(targets)):
        raise ValueError('IP–MR native targets must be positive and distinct within each asset')
    full_drive=dict(clock=copy.deepcopy(drive['clock']),ip_schedule=frozen,mr_authority=copy.deepcopy(drive['mr_authority']))
    if rf: full_drive['groups']=copy.deepcopy(drive['groups'])
    document=dict(schema_version=1,role='compiled_prepared_simion_model',field_status='not_solved',source_status='not_requested',
        native_frame_id=plan['assembly_frame_id'],geometry=asdict(compiled),components_resolved=copy.deepcopy(dict(components)),
        drive=full_drive,physics=copy.deepcopy(dict(physics)),native_drive_rows=rows)
    return _seal_prepared_model(document)


def _rf_groups(compiled, components_resolved, selected):
    """Project RF drives only after the caller has bound geometry authority."""
    from msplatform.adapters.simion.rf_electrode_mapping import bind_admitted_electrode_groups
    from msplatform.components.rf_multipole.drive import scientific_multipole_drive
    from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology

    maps = compiled.frontend_geometry['electrode_bindings']
    groups = {}
    for instance in selected:
        resolved = components_resolved[instance]
        bind_admitted_electrode_groups(build_electrode_topology(resolved), maps[instance])
        groups[instance] = scientific_multipole_drive(resolved)
    return groups


def _compile_independent_rf_model(compiled, components, *, drive, physics):
    from msplatform.components.rf_multipole.drive import validate_multipole_groups

    selected = _authorities(compiled, components, canonical_plan=_independent_canonical_plan(compiled))
    if not isinstance(physics, Mapping) or dict(physics) != RF_PHYSICS:
        raise ValueError('independent component physics/boundary policy is unsupported')
    _exact(drive, {'groups', 'clock'}, 'independent RF model drive')
    _validate_timing(drive, requires_pulse=False)
    validate_multipole_groups(drive['groups'], _rf_groups(compiled, components, selected))
    return _assemble_independent_model(compiled, components, drive=drive, physics=physics)


def _admit_split_model(compiled, components, *, drive, physics, split_facts):
    """Authenticate split geometry and retain distinct scientific drive groups."""
    from msplatform.adapters.simion.split_compiler import compile_split_geometry
    from msplatform.components.orthogonal_accelerator.drive import validate_oa_drive
    from msplatform.components.rf_multipole.drive import validate_multipole_groups
    from msplatform.contracts.split_geometry import SplitGeometryFacts

    geometry = compiled.frontend_geometry
    oa, tof = geometry["oa_instance_id"], geometry["tof_instance_id"]
    domains = ["parent", *(["entrance_refinement"] if "entrance_refinement" in geometry["numerical_domains"] else [])]
    authors = {name: dict(cell_mm_xyz=geometry["numerical_domains"][name]["cell_mm_xyz"],
        pa_bounds_mm=geometry["numerical_domains"][name]["bounds_mm"],
        **({"guard_cells": geometry["numerical_domains"][name]["guard_cells"]} if name == "entrance_refinement" else {}))
        for name in domains}
    build = geometry["downstream_build_contract"]
    if not isinstance(split_facts, SplitGeometryFacts):
        raise ValueError("split prepared model requires upstream admitted physical facts")
    facts = split_facts.document
    if facts['plan'] != geometry['composition_plan'] or facts['components'] != components:
        raise ValueError("split prepared model facts differ from current scientific sources")
    canonical = compile_split_geometry(split_facts, numerics={"frontend_domains": authors,
        "geometry_build": build["simion_geometry_build"], "detector_marker": build["simion_detector_marker"],
        "electrode_group_native_ids": geometry["electrode_bindings"]})
    if asdict(canonical) != asdict(compiled):
        raise ValueError("split geometry differs from its authenticated scientific sources")
    if not isinstance(physics, Mapping) or dict(physics) != PHYSICS:
        raise ValueError("split model physics/boundary policy is unsupported")
    _exact(drive, {"groups", "pulse", "clock"}, "split model drive")
    rf = tuple(name for name in geometry["composition_plan"]["scope"]["instance_ids"] if name not in {oa, tof})
    _exact(drive["groups"], {oa, tof, *rf}, "split scientific instances")
    oa_drive = {"groups": {oa: drive["groups"][oa]}, "pulse": drive["pulse"], "clock": drive["clock"]}
    _validate_timing(oa_drive, requires_pulse=validate_oa_drive(oa_drive, {oa: geometry["electrode_bindings"][oa]}))
    if any((row["kind"] == "pulse" and row["off_voltage_v"] != 0.) or
           (row["kind"] == "static" and row["voltage_v"] != 0.) for row in drive["groups"][oa].values()):
        raise ValueError("selected OA policy requires all-zero OFF voltage")
    _exact(drive["groups"][tof], set(geometry["downstream_targets"]), "split TOF scientific groups")
    for group, row in drive["groups"][tof].items():
        _exact(row, {"kind", "voltage_v"}, f"{tof}.{group} drive")
        if row["kind"] != "static":
            raise ValueError("split downstream groups require static drives")
        voltage = _finite(row["voltage_v"], f"{tof}.{group} voltage")
        if group == "common_ground" and voltage != 0.:
            raise ValueError("split TOF common ground must remain zero")
    for instance in rf:
        validate_multipole_groups({instance: drive["groups"][instance]}, {instance: facts["rf_drives"][instance]})
    return _assemble_split_model(compiled, components, drive=drive, physics=physics, domains=domains, rf=rf)


def compile_admitted_prepared_model(compiled, components_resolved, *, drive, physics, split_facts=None):
    """Compile the same model with its application-owned mechanical admission."""
    if isinstance(compiled, CompiledSimionGeometry) and compiled.frontend_geometry.get('role') == 'simion_rf_ip_geometry':
        return _compile_rf_ip_model(compiled, components_resolved, drive=drive, physics=physics)
    role = compiled.frontend_geometry.get('role') if isinstance(compiled, CompiledSimionGeometry) else None
    if role == 'simion_split_oa_tof_geometry':
        return _admit_split_model(compiled, components_resolved, drive=drive, physics=physics, split_facts=split_facts)
    if role == 'simion_independent_rf_geometry':
        return _compile_independent_rf_model(compiled, components_resolved, drive=drive, physics=physics)
    if role == 'simion_independent_oa_geometry':
        from msplatform.components.orthogonal_accelerator.drive import validate_oa_drive

        _authorities(compiled, components_resolved, canonical_plan=_independent_canonical_plan(compiled))
        if not isinstance(physics, Mapping) or dict(physics) != RF_PHYSICS:
            raise ValueError('independent component physics/boundary policy is unsupported')
        pulsed = validate_oa_drive(drive, compiled.frontend_geometry['electrode_bindings'])
        _validate_timing(drive, requires_pulse=pulsed)
        return _assemble_independent_model(compiled, components_resolved, drive=drive, physics=physics)
    if role == 'simion_oa_mr_complete_geometry':
        return _compile_oa_mr_model(compiled, components_resolved, drive=drive, physics=physics)
    if role == 'simion_ip_mr_complete_geometry':
        return _compile_ip_mr_model(compiled, components_resolved, drive=drive, physics=physics)
    if role in {'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}:
        from msplatform.assembly.resolve_assembly import assembly_geometry_members

        geometry = compiled.frontend_geometry
        if 'producer_validated_members' in geometry:
            raise ValueError('published neutral model requires its producer admission')
        snapshot = copy.deepcopy(geometry['source_snapshot'])
        members = assembly_geometry_members(snapshot)
        return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics,
            canonical_plan=snapshot['composition_plan'], admitted_neutral_members=members,
            admit_schedule=_admit_world_ip_schedule)
    return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics)


def project_admitted_resolved_drive(compiled, components_resolved, *, clock, pulse=None):
    """Project independent RF defaults only from the same admitted geometry."""
    selected = _authorities(compiled, components_resolved, canonical_plan=_independent_canonical_plan(compiled))
    if compiled.frontend_geometry.get('role') == 'simion_independent_oa_geometry':
        raise ValueError('independent OA requires explicit caller-authored group drives; no voltage defaults exist')
    groups = _rf_groups(compiled, components_resolved, selected)
    if pulse is not None:
        raise ValueError('independent RF drive has no pulse component')
    return dict(groups=groups, clock=copy.deepcopy(dict(clock)))


def rebuild_split_tracing_model(model, *, split_facts):
    """Independently compile the selected split geometry and physical drive before tracing."""
    document = require_prepared_model(model)
    return compile_admitted_prepared_model(model_geometry(model), document['components_resolved'],
        drive=document['drive'], physics=document['physics'], split_facts=split_facts)
