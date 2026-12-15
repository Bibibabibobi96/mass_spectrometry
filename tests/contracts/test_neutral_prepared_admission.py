"""Current raw and producer-sealed neutral SIMION model admission, without a solver."""
import copy
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import prepared_model
from msplatform.assembly import factory
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.applications.simion_operations import (
    _seal_neutral_geometry_for_publication, admit_published_neutral_layout,
)
from msplatform.capabilities import capabilities
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.assembly.factory import assembly_geometry_members
from tests.contracts.test_simion_geometry_admission import current_neutral_numerics


class NeutralPreparedAdmissionTests(unittest.TestCase):
    def test_public_raw_admission_and_producer_sealed_validation_are_distinct(self):
        instrument, world, multi = current_neutral_numerics()
        for numerics in (world, multi):
            with self.subTest(representation=numerics['representation']):
                raw = compile_admitted_simion_geometry(instrument, numerics=numerics)
                groups = {}
                g = raw.frontend_geometry
                for domain in g.get('domains', {'world': g}).values():
                    for row in domain['electrode_mapping']:
                        groups.setdefault(row['instance_id'], {})[row['electrode_group_id']] = dict(
                            kind='static', voltage_v=-2)
                args = dict(compiled=raw, components_resolved=instrument.components_resolved,
                    drive=dict(groups=groups, clock=dict(clock_epoch_id='epoch', authority_sha256='a'*64,
                                                       phase_reference_instrument_time_us=0)),
                    physics=prepared_model.RF_PHYSICS)
                sealed = _seal_neutral_geometry_for_publication(raw)
                layout = admit_published_neutral_layout(sealed)
                members = assembly_geometry_members(g['source_snapshot'])

                def capability(**overrides):
                    return capabilities(dict(schema_version=1, operation='prepare_model',
                                             arguments=dict(args, **overrides)))

                with patch.object(factory, 'assembly_geometry_members',
                                  wraps=assembly_geometry_members) as member_projection:
                    public = capability()
                    self.assertEqual(public['contract_status'], 'accepted')
                    self.assertEqual(public['native_qualification'], 'not_granted')
                    admitted = compile_admitted_prepared_model(**args).document
                    self.assertEqual(compile_admitted_prepared_model(**args).document, admitted)
                    raw_id = admitted.pop('model_identity_sha256')
                    self.assertEqual(raw_id, canonical_json_sha256(admitted).lower())
                    self.assertEqual(admitted['geometry']['frontend_geometry'], raw.frontend_geometry)
                    self.assertEqual(admitted['geometry']['frontend_gems'], raw.frontend_gems)
                    self.assertEqual(admitted['drive'], args['drive'])
                    self.assertEqual(admitted['physics'], args['physics'])
                    self.assertEqual(len(admitted['native_drive_rows']), 16)
                    self.assertTrue(all(row['voltage_v'] == -2 for row in admitted['native_drive_rows']))
                    calls_after_admission = member_projection.call_count
                    self.assertGreater(calls_after_admission, 0)
                    with self.assertRaisesRegex(ValueError, 'requires admitted canonical plan and members'):
                        prepared_model.compile_prepared_model(**args)
                    with self.assertRaisesRegex(ValueError, 'requires admitted canonical plan and members'):
                        prepared_model.compile_prepared_model(**args, canonical_plan={}, admitted_neutral_members=members)
                    with self.assertRaises(ValueError):
                        prepared_model.compile_prepared_model(**args, canonical_plan=layout,
                                                              admitted_neutral_members=members[:-1])
                    self.assertEqual(member_projection.call_count, calls_after_admission)
                    self.assertEqual(capability(canonical_plan=layout)['contract_status'], 'rejected')
                    self.assertEqual(capability(admitted_neutral_members=members)['contract_status'], 'rejected')

                    wrong_gem, wrong_source = copy.deepcopy(raw), copy.deepcopy(raw)
                    wrong_gem.frontend_gems[next(iter(wrong_gem.frontend_gems))] += '-- changed'
                    wrong_source.frontend_geometry['source_snapshot']['components_source'].pop('left')
                    self.assertIn('canonical source', capability(compiled=wrong_gem)['reason']['message'])
                    self.assertIn('source/resolved coverage', capability(compiled=wrong_source)['reason']['message'])
                    self.assertEqual(capability(compiled=sealed)['reason']['message'],
                                     'published neutral model requires its producer admission')

                    def use_published(candidate, *, canonical=layout):
                        return prepared_model.compile_prepared_model(
                            candidate, args['components_resolved'], drive=args['drive'], physics=args['physics'],
                            canonical_neutral_layout=canonical)

                    calls_before_published = member_projection.call_count
                    with self.assertRaisesRegex(ValueError, 'cannot use raw geometry admission'):
                        prepared_model.compile_prepared_model(sealed, args['components_resolved'],
                            drive=args['drive'], physics=args['physics'], canonical_neutral_layout=layout,
                            canonical_plan=layout, admitted_neutral_members=members)
                    published = use_published(sealed).document
                    sealed_id = published.pop('model_identity_sha256')
                    self.assertEqual(sealed_id, canonical_json_sha256(published).lower())
                    self.assertNotEqual(sealed_id, raw_id)
                    proof = published['geometry']['frontend_geometry'].pop('producer_validated_members')
                    self.assertEqual(proof, sealed.frontend_geometry['producer_validated_members'])
                    self.assertEqual(published, admitted)
                    with self.assertRaisesRegex(ValueError, 'published neutral model requires its producer admission'):
                        use_published(sealed, canonical=None)
                    bad_proof = copy.deepcopy(sealed)
                    bad_proof.frontend_geometry['producer_validated_members']['members'].pop()
                    with self.assertRaises(ValueError):
                        use_published(bad_proof)
                    self.assertEqual(member_projection.call_count, calls_before_published)
