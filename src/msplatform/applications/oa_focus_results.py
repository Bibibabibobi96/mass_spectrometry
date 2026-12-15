"""Admit an explicit sealed native focus source and publish independent scientific observation."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
import base64
from contextlib import ExitStack,contextmanager,nullcontext
import hashlib
import json

from msplatform.components.orthogonal_accelerator.focus_design import authenticated_focus_model_facts
from msplatform.applications.oa_focus_model import validate_focus_authority
from msplatform.applications.simion_tracing_plan import _birth_states
from msplatform.components.orthogonal_accelerator.focus_result import analyze_focus_result,analyze_recorded_focus_events
from msplatform.components.orthogonal_accelerator.focus_campaign import ComponentFocusError,_finite,validate_campaign,geometry_profile_identity
from msplatform.particle_release.release import validate_materialized_release
from msplatform.io.release_state_table import read_release_state_table
from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.oa_focus_events import read_observation_wire
from msplatform.execution.owner import publish_guarded_analysis
from msplatform.io.file_identity import guarded_file_identity
from msplatform.results.particle_data import read_particle_data
from msplatform.results.oa_focus import guard_focus_analysis, read_focus_source_projection, write_focus_observations

# These immutable native source members precede all versioned cold interpretation.
_NAMES = ('resolved.json','oa_focus_campaign.json','oa_focus_component_contract.json',
    'oa_focus_model.json','oa_focus_authority.json','oa_focus_source_packet.json',
    'initial_states.parquet','terminal_states.parquet',
    'events.parquet','trajectories.h5','execution.json')


@contextmanager
def hold_focus_trace(store, source_run_id: str):
    """Hold the stopped public OA trajectory and its authenticated focus observations."""
    with ExitStack() as stack:
        root = store.inspect_run(source_run_id)
        manifest_path = root / 'run_manifest.json'
        stack.enter_context(guarded_file_identity(manifest_path))
        manifest = json.loads(manifest_path.read_text(encoding='utf8'))
        if manifest.get('execution_status') != 'succeeded':
            raise ValueError('focus analysis requires a successful source run')
        records = manifest['files']
        for name in _NAMES:
            if name not in records:
                raise ValueError('focus source run lacks required evidence: ' + name)
            record = records[name]
            stack.enter_context(guarded_file_identity(root / name, expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
        # Recheck the Store's own indexed manifest after write-excluding all inputs.
        if store.inspect_run(source_run_id) != root:
            raise ValueError('focus source run identity changed')
        def load(name):
            return json.loads((root / name).read_text(encoding='utf8'))
        recorded=read_focus_source_projection((root/'resolved.json').read_bytes(),source_identity=records['resolved.json'])
        campaign, contract = (load(name) for name in _NAMES[1:3])
        model, authority, packet = (load(name) for name in _NAMES[3:6])
        snapshots = recorded['resource_snapshots']
        for name, record_name in (('oa_focus_campaign.json', 'campaign'),
                                  ('oa_focus_component_contract.json', 'component_contract')):
            payload = (root / name).read_bytes()
            snapshot = snapshots[name]
            record = authority[record_name]
            if (base64.b64decode(snapshot['bytes_base64'], validate=True) != payload
                    or snapshot['sha256'].upper() != records[name]['sha256'].upper()
                    or record['bytes'] != len(payload)
                    or record['sha256'].upper() != records[name]['sha256'].upper()):
                raise ValueError('focus original source identity differs from the sealed native input')
        projection = validate_focus_authority(authority, campaign=campaign,
            component_contract=contract, model_document=model)
        archived=recorded['archived_model_projection']
        # Archived author fields are data only; compare their exact content to the current composition.
        release=recorded['release']
        if (archived is not None and (archived['component_requests']!=projection['component_requests']
                or archived['assembly']!=projection['composition']
                or archived['geometry']!=projection['geometry_numerics']
                or archived['groups']!=projection['drive']['groups'])):
            raise ValueError('focus model or birth author differs from the sealed native input')
        if (release['release_spec']!=campaign['release_spec']
                or packet['realization']['spec']!=campaign['release_spec']):
            raise ValueError('focus model or birth author differs from the sealed native input')
        if (packet.get('clock') != release['clock']
                or packet.get('realization', {}).get('time_mapping', {}).get('instrument_origin_us') != release['instrument_origin_us']
                or any(row.get('species_id') != release['species_id']
                       or row.get('source_component_id') != release['source_component_id'] for row in packet['rows'])):
            raise ValueError('focus frozen birth packet identity differs from the sealed native input')
        weights = release.get('relative_weights')
        if any(row['particle_weight'] != (1. if weights is None else weights.get(str(row['particle_id'])))
               for row in packet['rows']):
            raise ValueError('focus frozen birth weights differ from the sealed native input')
        geometry = dict(model['geometry']['frontend_geometry'], native_frame_id=model['native_frame_id'])
        calculated, _, _ = _birth_states(packet, geometry)
        if archived is not None:
            # Only the explicitly archived source format used this independent witness.
            name = 'oa_focus_projected_birth_rows.json'
            record = records.get(name)
            if record is None:
                raise ValueError('archived focus source lacks required evidence: ' + name)
            stack.enter_context(guarded_file_identity(root/name, expected_bytes=record['bytes'],
                                                     expected_sha256=record['sha256']))
            if calculated != load(name):
                raise ValueError('focus projected birth rows differ from the original packet and model')
        data = read_particle_data(root)
        result = analyze_focus_result(data, campaign=campaign, geometry_profile=authority['geometry_profile'],
            authority=authority, projected_birth_rows=calculated,
            exit_surface_id="oa_focus_exit", focus_surface_id="oa_focus_plane")
        yield dict(data=data, result=result, campaign=campaign, authority=authority, model=model,
                   composition=projection['composition'], manifest_path=manifest_path,
                   birth_sha256=records['oa_focus_source_packet.json']['sha256'],
                   required_assets=tuple(manifest['required_assets']))


def publish_focus_analysis(*, store, source_run_id: str, budget_bytes: int,
                           exit_surface_id: str, focus_surface_id: str) -> dict:
    """Cold-read one completed focus run and publish its derived analysis.

    The originating run and exact original birth cohort remain the authority.
    No vendor process, re-sampling, or cache-derived native evidence is used.
    """
    if (exit_surface_id, focus_surface_id) != ('oa_focus_exit', 'oa_focus_plane'):
        raise ValueError('focus surfaces must match the native producer bindings')
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    with hold_focus_trace(store, source_run_id) as source:
        campaign, authority, model = (source[key] for key in ('campaign', 'authority', 'model'))
        manifest_path = source['manifest_path']
        result = source['result']
        facts = authenticated_focus_model_facts(campaign, authority['geometry_profile'], model,
            campaign_record=authority['campaign'], model_sha256=authority['model_sha256'],
            composition=source['composition'], clock=authority['clock'])
        # The selected scientific rows already live in the manifest-bound native event table.
        for key in ('selected_exit_states', 'selected_focus_states'):
            result['measurements'].pop(key)
        def materialize(work, _final_path):
            (work / 'model_facts.json').write_text(json.dumps(facts, ensure_ascii=False, allow_nan=False,
                indent=2, sort_keys=True) + '\n', encoding='utf8')
            (work / 'analysis.json').write_text(json.dumps(result, ensure_ascii=False, allow_nan=False,
                indent=2, sort_keys=True) + '\n', encoding='utf8')
            (work / 'provenance.json').write_text(json.dumps(dict(schema_version=1,
                role='oa_focus_analysis_provenance', source_run_id=source_run_id,
                source_manifest_sha256=hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
                exit_surface_id=exit_surface_id, focus_surface_id=focus_surface_id), indent=2) + '\n', encoding='utf8')

        _, run_id, published = publish_guarded_analysis(store, reserve_bytes=budget_bytes,
            prepare=nullcontext((materialize, ())), enforce_budget=True)
        return dict(run_id=run_id, path=str(published), source_run_id=source_run_id,
                    analysis=json.loads((store.inspect_run(run_id) / 'analysis.json').read_text(encoding='utf8')))


@contextmanager
def guard_focus_original_birth(*, store, analysis_run_id: str):
    """Hold the original focus birth packet and its verified native initial-state table.

    The same immutable birth may be used by a continuous consumer; terminal
    states are not converted into a new release.
    """
    with ExitStack() as stack:
        evidence=stack.enter_context(guard_focus_analysis(store=store,run_id=analysis_run_id))
        source=store.inspect_run(evidence['provenance']['source_run_id'])
        manifest=json.loads((source/'run_manifest.json').read_text(encoding='utf8'))
        names=('oa_focus_source_packet.json','oa_focus_model.json','oa_focus_campaign.json','initial_states.parquet')
        for name in names:
            record=manifest['files'].get(name)
            if record is None:
                raise ValueError('focus original birth evidence is incomplete')
            stack.enter_context(guarded_file_identity(source/name,expected_bytes=record['bytes'],
                                                      expected_sha256=record['sha256']))
        if store.inspect_run(evidence['provenance']['source_run_id'])!=source:
            raise ValueError('focus original birth run identity changed')
        packet,model,campaign=(json.loads((source/name).read_text(encoding='utf8')) for name in names[:-1])
        from msplatform.io.file_identity import canonical_json_sha256
        if (canonical_json_sha256(model)!=evidence['model_facts']['model_sha256']
                or manifest['files']['oa_focus_campaign.json']['sha256'].upper()!=evidence['model_facts']['campaign_sha256'].upper()
                or packet.get('realization',{}).get('spec')!=evidence['model_facts']['release_spec']):
            raise ValueError('focus original birth or model identity differs from analysis')
        geometry=dict(model['geometry']['frontend_geometry'],native_frame_id=model['native_frame_id'])
        projected,_,_=_birth_states(packet,geometry)
        # The analysis provenance binds this same manifest, under which the
        # native SI birth table was checked against the exact projected packet.
        yield dict(packet=packet,projected_birth_rows=projected,campaign=campaign,model_facts=evidence['model_facts'],
                   analysis=evidence['analysis'],provenance=evidence['provenance'])


def _load_campaign(path: Path, *, geometry_profile: dict[str, Any]) -> dict[str, Any]:
    """Read an explicitly supplied campaign against explicit profile content."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ComponentFocusError("component-focus campaign is unreadable") from error
    return validate_campaign(value, geometry_profile=geometry_profile)

def _source_rows(receipt_path: Path, campaign: dict[str, Any]) -> tuple[dict[int, dict[str, float]], dict[str, Any]]:
    try:
        receipt = validate_materialized_release(receipt_path)
        rows = read_release_state_table(Path(receipt["state_table"]["path"]))
    except ValueError as error:
        raise ComponentFocusError(f"common ion-release receipt validation failed: {error}") from error
    if receipt["release_spec"] != campaign["release_spec"]:
        raise ComponentFocusError("common ion-release specification differs from the component campaign")
    state_fields = ("x_mm", "y_mm", "z_mm", "vx_m_s", "vy_m_s", "vz_m_s")
    result = {int(row["particle_id"]): {
        **{key: _finite(row[key], f"source.{key}") for key in state_fields},
        "t_us": _finite(_finite(row["birth_time_s"], "source.birth_time_s") * 1.0e6, "source birth us"),
    } for row in rows}
    count = campaign["release_spec"]["particle_count"]
    if len(rows) != count or sorted(result) != list(range(1, count + 1)):
        raise ComponentFocusError("common ion-release particle identities differ from the component campaign")
    return result, receipt


def analyze(event_csv_path,release_receipt_path,campaign_path,*,geometry_profile, observations_path=None):
    """Interpret the native observation wire, optionally sealing the admitted typed product."""
    campaign=_load_campaign(campaign_path,geometry_profile=geometry_profile)
    sources,release=_source_rows(release_receipt_path,campaign)
    identity=dict(geometry_profile_sha256=geometry_profile_identity(geometry_profile),
        campaign_sha256=file_sha256(campaign_path).lower(),release_receipt_sha256=file_sha256(release_receipt_path).lower(),
        release_state_table_sha256=release['state_table']['sha256'])
    def observed_result(events, wire_sha256):
        return analyze_recorded_focus_events(events,sources,campaign,
            mother_particle_count=release['mother_particle_count'],geometry_profile=geometry_profile,
            identity=dict(identity,event_csv_sha256=wire_sha256))
    if observations_path is None:
        events, _ = read_observation_wire(event_csv_path, include_ordered=False)
        return observed_result(events, file_sha256(event_csv_path).lower())
    with guarded_file_identity(event_csv_path) as wire:
        wire_record=dict(path=str(Path(event_csv_path).resolve(strict=True)),
                         bytes=wire.bytes_count, sha256=wire.sha256)
        events, ordered=read_observation_wire(event_csv_path, expected_record=wire_record)
        result=observed_result(events, wire.sha256.lower())
        result["observation_product"]=write_focus_observations(observations_path, ordered,
            wire_sha256=wire.sha256.lower(), wire_bytes=wire.bytes_count)
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--events", required=True, type=Path)
    parser.add_argument("--observations", type=Path)
    parser.add_argument("--release-receipt", required=True, type=Path)
    parser.add_argument("--campaign", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--component-contract", required=True, type=Path)
    args = parser.parse_args()
    try:
        campaign = json.loads(args.campaign.read_text(encoding="utf-8"))
        profile = json.loads(args.component_contract.read_text(encoding="utf-8"))["geometry_profiles"][campaign["geometry_profile_id"]]
        result = analyze(args.events, args.release_receipt, args.campaign, geometry_profile=profile,
                         observations_path=args.observations)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"ACCELERATOR_COMPONENT_FOCUS_ANALYSIS=FAIL ERROR={error}")
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"ACCELERATOR_COMPONENT_FOCUS_ANALYSIS={'PASS' if result['status'] == 'candidate_complete' else 'INCOMPLETE'} PARTICLES={result['particle_count']} FOCUS={result['focus_particle_count']}")
    return 0 if result["status"] == "candidate_complete" else 1


if __name__=='__main__':
    raise SystemExit(main())
