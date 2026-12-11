"""Admit independent or raw neutral model geometry before native re-rendering."""
from __future__ import annotations

import copy
from dataclasses import asdict
import json
from typing import Any, Mapping

from msplatform.adapters.simion.model_types import CompiledPreparedModel, CompiledSimionGeometry
from msplatform.adapters.simion.prepared_model import (
    RF_IP_PHYSICS, _exact, _validate_timing, _validated_ip_schedule,
    compile_prepared_model, model_geometry, project_resolved_drive, require_prepared_model,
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


def _compile_rf_ip_model(compiled: CompiledSimionGeometry, components: Mapping[str, dict], *,
                         drive: Mapping[str, Any], physics: Mapping[str, Any]) -> CompiledPreparedModel:
    """Bind one explicit joint schedule to the exact public zero-epoch clock."""
    from msplatform.adapters.simion.electrode_projection import scientific_multipole_drive
    from msplatform.components.rf_multipole.drive import validate_multipole_groups

    geometry = compiled.frontend_geometry
    plan, maps = geometry['composition_plan'], geometry['electrode_bindings']
    selected = plan['scope']['instance_ids']
    rf = [n for n in selected if plan['components'][n]['component_id'] == 'rf_multipole_ion_optics']
    ip = [n for n in selected if plan['components'][n]['component_id'] == 'ion_processor']
    if len(selected) != 2 or len(rf) != 1 or len(ip) != 1 or set(components) != set(selected):
        raise ValueError('joint model requires exact RF and IP providers')
    rf, ip = rf[0], ip[0]
    if not isinstance(physics, Mapping) or dict(physics) != RF_IP_PHYSICS or geometry.get('boundary') != 'grounded_pa_faces':
        raise ValueError('RF–IP model requires its actual grounded-face BVP')
    _exact(drive, {'groups', 'clock', 'ip_schedule'}, 'RF–IP drive')
    _validate_timing(drive, requires_pulse=False)
    frozen = _validated_ip_schedule(drive['ip_schedule'], drive['clock'], compiled, components, selected, ip)
    expected = {rf: scientific_multipole_drive(components[rf], maps[rf])}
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
    document = json.loads(json.dumps(document, sort_keys=True, allow_nan=False))
    document['model_identity_sha256'] = canonical_json_sha256(document).lower()
    return CompiledPreparedModel(json.dumps(document, sort_keys=True, separators=(',', ':'), allow_nan=False))


def compile_admitted_prepared_model(compiled, components_resolved, *, drive, physics, split_facts=None):
    """Compile the same model with its application-owned mechanical admission."""
    if isinstance(compiled, CompiledSimionGeometry) and compiled.frontend_geometry.get('role') == 'simion_rf_ip_geometry':
        return _compile_rf_ip_model(compiled, components_resolved, drive=drive, physics=physics)
    if isinstance(compiled, CompiledSimionGeometry) and compiled.frontend_geometry.get('role') in {
            'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}:
        from msplatform.assembly.resolve_assembly import assembly_geometry_members

        geometry = compiled.frontend_geometry
        if 'producer_validated_members' in geometry:
            raise ValueError('published neutral model requires its producer admission')
        snapshot = copy.deepcopy(geometry['source_snapshot'])
        members = assembly_geometry_members(snapshot)
        return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics,
            split_facts=split_facts, canonical_plan=snapshot['composition_plan'], admitted_neutral_members=members)
    return compile_prepared_model(compiled, components_resolved, drive=drive, physics=physics,
                                  split_facts=split_facts, canonical_plan=_independent_canonical_plan(compiled))


def project_admitted_resolved_drive(compiled, components_resolved, *, clock, pulse=None):
    """Project independent RF defaults only from the same admitted geometry."""
    return project_resolved_drive(compiled, components_resolved, clock=clock, pulse=pulse,
                                  canonical_plan=_independent_canonical_plan(compiled))


def rebuild_split_tracing_model(model, *, split_facts):
    """Independently compile the selected split geometry and physical drive before tracing."""
    document = require_prepared_model(model)
    return compile_admitted_prepared_model(model_geometry(model), document['components_resolved'],
        drive=document['drive'], physics=document['physics'], split_facts=split_facts)
