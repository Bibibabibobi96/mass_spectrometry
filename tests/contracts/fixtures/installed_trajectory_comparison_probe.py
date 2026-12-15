"""Installed trajectory comparison through the real public result API."""
import copy
import json
import pathlib
from unittest.mock import patch

from msplatform.applications import simion_operations as simion_api
from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import file_record


def run(fixture, root, round_id, installed_find_spec, comparison_mother_records):
    # Reuse the repository's manifest-bound comparison fixture as plain data.
    # All identities/records below are newly bound to consumer-owned small files.
    comparison = fixture['comparison']
    comparison_root = root/('comparison_fixture_' + round_id)
    comparison_root.mkdir()
    def comparison_write(name, value):
        path = comparison_root/name
        path.write_text(json.dumps(value),encoding='utf-8')
        return file_record(path)
    comparison_write('clock_authority.json',comparison['authority'])
    (comparison_root/'instrument_epoch_v1.json').write_bytes(bytes.fromhex(comparison['epoch_hex']))
    clock_records = dict(clock_authority=file_record(comparison_root/'clock_authority.json'),
        instrument_epoch=file_record(comparison_root/'instrument_epoch_v1.json'))
    from msplatform.contracts.clock import ClockIdentity
    from inspect import signature as installed_signature
    assert installed_find_spec('msplatform.assembly.handoff') is None
    assert installed_find_spec('msplatform.contracts.particle_mother') is not None
    assert installed_find_spec('msplatform.particle_release.birth_admission') is not None
    assert 'source_reference' not in installed_signature(simion_api.trace_particles).parameters
    assert installed_find_spec('msplatform.assembly.ip_mr_handoff') is None
    assert installed_find_spec('msplatform.adapters.simion.native_source_guard') is None
    assert installed_find_spec('msplatform.applications.simion_source_admission') is not None
    clock = ClockIdentity(comparison['authority']['clock_epoch_id'],comparison['authority']['authority']['sha256'])
    provenance = copy.deepcopy(comparison['historical_provenance'])
    mother_records = comparison_mother_records(comparison['mother_records'])
    assert provenance['mother_records'] == list(mother_records.values())
    provenance['clock_records'] = clock_records
    data = dict(clock_records)
    data['source_provenance'] = comparison_write('source_provenance.json',provenance)
    data['canonical_source_states'] = comparison_write('canonical_source_states.json',comparison['states'])
    field_manifest = comparison_write('field_manifest.json',{'role':'software_field_identity_fixture'})
    field_reference = dict(manifest=field_manifest,product_id='fields')
    data['field_reference'] = comparison_write('field_reference.json',field_reference)
    collection = comparison['collection']
    collection['source_provenance_record'] = data['source_provenance']
    collection['field_reference'] = field_reference
    collection.pop('original_mother',None)  # Only the sealed author provenance carries the mother in current results.
    collection['schema_version'] = 2
    for event in collection['canonical_events']: event.update(x_mm=1.,y_mm=2.,z_mm=3.)
    data['collection'] = comparison_write('collection.json',collection)
    comparison_manifest = dict(schema_version=2,role='simulation_run_manifest',status='failed',inputs={},
        outputs=list(data.values()),products={'trajectory':dict(schema_version=1,kind='trajectory_result',status='complete',
            metadata=dict(backend='simion',clock=dict(clock_epoch_id=clock.clock_epoch_id,authority_sha256=clock.authority_sha256),
                          model_identity_sha256='B'*64),data=data)})
    comparison_run = comparison_root/'publication';comparison_run.mkdir()
    publish_terminal_state(comparison_run,{'status':'failed'},comparison_manifest)
    comparison_ref = dict(manifest=file_record(comparison_run/'run_manifest.json'),product_id='trajectory')
    comparison_v2_run = comparison_root/'current-publication';comparison_v2_run.mkdir()
    comparison_v2_manifest = copy.deepcopy(comparison_manifest)
    comparison_v2 = comparison_v2_manifest['products']['trajectory']
    comparison_v2['schema_version'] = 2
    comparison_v2['metadata']['particle_tracer'] = comparison_v2['metadata'].pop('backend')
    from msplatform.io.component_particle_state_table import FORMAT as comparison_state_format, write_component_particle_states
    comparison_v2['metadata']['canonical_source_states_format'] = comparison_state_format
    comparison_typed_state_path = comparison_root/'canonical_source_states.parquet'
    write_component_particle_states(comparison_typed_state_path, comparison['states'])
    comparison_typed_state = file_record(comparison_typed_state_path)
    comparison_old_state = comparison_v2['data']['canonical_source_states']
    comparison_v2['data']['canonical_source_states'] = comparison_typed_state
    comparison_v2_manifest['outputs'] = [
        comparison_typed_state if record == comparison_old_state else record for record in comparison_v2_manifest['outputs']
    ]

    publish_terminal_state(comparison_v2_run,{'status':'failed'},comparison_v2_manifest)
    comparison_v2_ref = dict(manifest=file_record(comparison_v2_run/'run_manifest.json'),product_id='trajectory')
    with patch('subprocess.Popen',side_effect=AssertionError('comparison launched tool')), \
         patch.object(pathlib.Path,'mkdir',side_effect=AssertionError('comparison created workspace')), \
         patch.object(pathlib.Path,'write_text',side_effect=AssertionError('comparison wrote data')):
        from importlib.util import find_spec
        from msplatform.compute.api import calculate as installed_compute
        from msplatform.compute.trajectory_analysis import TrajectoryAnalysisRequest, TrajectoryComparisonRequest
        from msplatform.results.trajectory_product import read_trajectory_product
        assert installed_find_spec('msplatform.backends.simion.trajectory_analysis') is None
        assert installed_find_spec('msplatform.backends.simion.trajectory_comparison') is None
        installed_trajectory_v1 = read_trajectory_product(comparison_ref)
        installed_trajectory_v2 = read_trajectory_product(comparison_v2_ref)
        assert installed_trajectory_v1.product_schema_version == 1 and installed_trajectory_v2.product_schema_version == 2
        assert installed_trajectory_v1.metadata['backend'] == installed_trajectory_v2.metadata['particle_tracer'] == 'simion'
        assert 'backend' not in installed_trajectory_v2.metadata and 'particle_tracer' not in installed_trajectory_v1.metadata
        described = installed_compute(TrajectoryComparisonRequest(installed_trajectory_v1,
            installed_trajectory_v2, selection=comparison['selection'],
            method=dict(schema_version=1,kind='event_time_position')))
        analyzed = installed_compute(TrajectoryAnalysisRequest(comparison_v2_ref, selection=comparison['selection'],
            method=dict(schema_version=1,kind='time_peak',settings=None,
                time_reference=dict(clock_epoch_id=clock.clock_epoch_id,authority_sha256=clock.authority_sha256,
                                    instrument_time_us=20.))))
    assert analyzed['status']=='analysis_completed' and analyzed['selected_particle_ids']==[7,99,123]
    assert described['status']=='comparison_completed' and described['matched_particle_ids']==[7,99,123]
    assert described['coverage']['left']['denominator_count']==4
    assert all(pair['right_minus_left']['instrument_time_us']==0. and
               pair['right_minus_left']['position_components_mm']==[0.,0.,0.] for pair in described['pairs'])
    assert described['scientific_qualification']=='not_granted' and 'velocity' in described['unavailable_quantities']
    print('INSTALLED_PUBLIC_COMPARISON=PASS')
    return described, mother_records
