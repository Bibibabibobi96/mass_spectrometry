"""Published neutral model admission distinguishes a cold read from a new run."""
import copy
from dataclasses import asdict
from importlib.resources import files
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import prepared_model
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.applications import operations, simion_operations as simion
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.applications.collision_sources import verify_neutral_collision_sources
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from tests.contracts.test_simion_geometry_admission import current_neutral_numerics


class ReachedNextPlanningBoundary(Exception):
    """This suite does not launch the managed or vendor process."""


def publish_fixture(root, subject, kind, metadata, payloads, *, mode='geometry_only'):
    run = root/('20261204_120000__test__simion__'+subject)
    run.mkdir()
    config = run/'run_config.json'
    config.write_text(json.dumps(dict(schema_version=1, run_id=run.name, project='instrument_assembly',
                                      mode=mode, inputs={})), encoding='utf8')
    paths, records = [], {}
    for key, (filename, contents) in payloads.items():
        path = run/filename
        path.write_bytes(contents)
        paths.append(path)
        records[key] = file_record(path)
    product = dict(schema_version=1, kind=kind, status='complete', metadata=metadata, data=records)
    manifest = build_run_manifest(config, 'success', output_paths=paths,
                                  extra_fields=dict(products=dict(fixture=product)))
    published = run/'run_manifest.json'
    published.write_text(json.dumps(manifest), encoding='utf8')
    return dict(manifest=file_record(published), product_id='fixture')


def model_payload(model, filenames, clock_files):
    data = {'compiled_model': ('compiled_model.json', json.dumps(model.document).encode())}
    data.update(clock_files)
    for labels in filenames.values():
        for key in labels.values():
            data[key] = (key, b'inert software fixture; never executed or interpreted as a PA')
    return data


class NeutralNativeExecutionAdmissionTests(unittest.TestCase):
    def test_current_native_entries_keep_cold_read_but_reject_raw_and_forged_proof(self):
        design, world, multi = current_neutral_numerics()
        package = files('msplatform.examples')
        contract = package.joinpath('instrument_clock_authority_v1.json')
        authority = package.joinpath('instrument_epoch_v1.json')
        original = json.loads(contract.read_text(encoding='utf8'))
        clocks = dict(clock_authority=(contract.name, contract.read_bytes()),
                      instrument_epoch=(authority.name, authority.read_bytes()))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            context = SimpleNamespace(tools={'simion':Path(sys.executable)}, execution_root=root)
            stage = dict(runtime={}, limits={'transient_run_directory_bytes': 100000}, artifact_retention={})
            with (patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, {})),
                  patch('msplatform.execution.owner.run_managed_stage',
                        side_effect=AssertionError('no actual native execution in fixture')) as owner,
                  patch('msplatform.adapters.simion.tool_paths.available_simion_2020_executable',
                        return_value=Path(sys.executable)) as viewer_probe,
                  patch.object(simion, '_native_store_scope',
                               side_effect=ReachedNextPlanningBoundary) as native_scope,
                  patch('msplatform.applications.neutral_sampled_fields.prepare_neutral_sampled_inputs',
                        side_effect=ReachedNextPlanningBoundary) as scalar_planner):
                for slots, request in ((1,world),(2,multi)):
                    raw_geometry = compile_admitted_simion_geometry(design,numerics=request)
                    sealed = simion._seal_neutral_geometry_for_publication(raw_geometry)
                    for label, geometry in (('unsealed', raw_geometry), ('current', sealed),
                                            ('forged', copy.deepcopy(sealed))):
                        with self.subTest(slots=slots, source=label):
                            graph = geometry.frontend_geometry
                            groups = {}
                            for domain in graph.get('domains',{'world':graph}).values():
                                for row in domain['electrode_mapping']:
                                    groups.setdefault(row['instance_id'],{})[row['electrode_group_id']] = dict(
                                        kind='static',voltage_v=0.)
                            drive = dict(groups=groups, clock=dict(clock_epoch_id=original['clock_epoch_id'],
                                authority_sha256=original['authority']['sha256'],phase_reference_instrument_time_us=0.))
                            components = design.components_resolved
                            if label == 'unsealed':
                                model = compile_admitted_prepared_model(
                                    geometry,components,drive=drive,physics=prepared_model.RF_PHYSICS)
                            else:
                                model = prepared_model._compile_static_world_published_model(
                                    sealed,components,drive=drive,physics=prepared_model.RF_PHYSICS,
                                    canonical_neutral_layout=simion.admit_published_neutral_layout(sealed))
                            if label == 'forged':
                                document = model.document
                                document['geometry']['frontend_geometry']['producer_validated_members']['members'].pop()
                                graph['producer_validated_members']['members'].pop()
                                document.pop('model_identity_sha256')
                                document['model_identity_sha256'] = canonical_json_sha256(document).lower()
                                model = CompiledPreparedModel(json.dumps(document))
                            files_by_domain = {name:dict(raw_geometry=name+'.pa#',fractional_surface=name+'.pa-surf',
                                surface_witnesses=name+'.csv') for name in graph.get('domain_order',['world'])}
                            subject = f'geometry-{slots}-{label}'
                            geom_ref = publish_fixture(root,subject,'geometry_artifact',
                                dict(backend='simion',geometry_materialized=True,field_status='not_solved',
                                     source_status='not_requested'),
                                dict(compiled_geometry=('compiled_geometry.json',json.dumps(asdict(geometry)).encode())))
                            model_ref = publish_fixture(root,'model-'+subject,'prepared_model',
                                dict(backend='simion',geometry_materialized=True,drive_configured=True,
                                     field_status='not_solved',source_status='not_requested',native_assets=files_by_domain),
                                model_payload(model,files_by_domain,clocks),mode='prepared_model')
                            field_ref = publish_fixture(root,'field-'+subject,'field_bundle',
                                dict(backend='simion',field_status='available',source_status='not_requested',
                                     model_identity_sha256=model.document['model_identity_sha256'],
                                     clock=model.document['drive']['clock'],
                                     field_representation=('neutral_sampled_basis_with_collision_geometry' if slots == 1
                                         else 'neutral_multi_sampled_basis_with_collision_geometry')),
                                model_payload(model,{},clocks),mode='fields_only')
                            for ref, kind in ((geom_ref,'geometry_artifact'),(model_ref,'prepared_model'),
                                              (field_ref,'field_bundle')):
                                self.assertEqual(open_artifact(ref,expected_kind=kind).reference,ref)
                            scalar = dict(geometry_artifact=geom_ref,operator='explicit inert test',samples={})
                            if label == 'current':
                                with self.assertRaises(ReachedNextPlanningBoundary):
                                    simion.solve_fields(model_ref,numerics={},context=context,scalar_field_basis=scalar)
                                if slots == 1:
                                    with self.assertRaises(ReachedNextPlanningBoundary):
                                        simion.solve_fields(model_ref,numerics=dict(refine_policy='vendor_default'),
                                                            context=context)
                            else:
                                reason = 'producer-validated member projection' if label == 'unsealed' else 'canonical|projection|member'
                                with self.assertRaisesRegex(ValueError,reason):
                                    simion.solve_fields(model_ref,numerics={},context=context,scalar_field_basis=scalar)
                                with self.assertRaisesRegex(ValueError,reason):
                                    simion.solve_fields(model_ref,numerics=dict(refine_policy='vendor_default'),context=context)
                                if label == 'unsealed':
                                    with self.assertRaisesRegex(ValueError,reason):
                                        verify_neutral_collision_sources(model,geom_ref)
                                    with self.assertRaisesRegex(ValueError,'requires compiled SIMION geometry'):
                                        simion.build_geometry(geom_ref,context=context,artifact_store=object())
                            with patch('msplatform.applications.neutral_sampled_fields.admit_neutral_sampled_tracing_fields',
                                       side_effect=ReachedNextPlanningBoundary):
                                call = lambda: simion.trace_particles(field_ref,{},propagation={},observations={},
                                                                      numerics={},context=context)
                                if label == 'current':
                                    with self.assertRaises(ReachedNextPlanningBoundary):
                                        call()
                                else:
                                    with self.assertRaisesRegex(ValueError,reason):
                                        call()
                            with self.assertRaisesRegex(ValueError,'viewing is not supported for neutral collision geometry'):
                                operations.open_model(model_ref,application='simion',context=context,artifact_store=object())
                self.assertEqual(scalar_planner.call_count,2)
                native_scope.assert_called_once()
                owner.assert_not_called()
                viewer_probe.assert_not_called()
