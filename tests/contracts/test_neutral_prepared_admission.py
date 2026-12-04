"""Current raw and producer-sealed neutral SIMION model admission, without a solver."""
import copy
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import assembly_geometry, prepared_model
from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.applications.simion_operations import (
    _seal_neutral_geometry_for_publication, admit_published_neutral_layout,
)
from msplatform.capabilities import capabilities
from msplatform.components.geometry_members import assembly_geometry_members
from tests.contracts.test_simion_geometry_admission import current_neutral_numerics


class NeutralPreparedAdmissionTests(unittest.TestCase):
    def test_public_raw_admission_and_producer_sealed_validation_are_distinct(self):
        instrument, world, multi = current_neutral_numerics()
        for numerics, raw_id, sealed_id in (
            (world, 'c55e5ea640f15672dbdd4f83f9c6a61a68eca2647749b8ef6df277245b69bbab',
             '051f922757fc55bc1495b933d049bc3f458f86ae24a8dcbc28c2ef18350721d9'),
            (multi, 'f328807f8bdfdae173a8130c5ae6bd9996c66eeaf8cdf20fd43e0ab614151430',
             'ca33d957e4958159961392b9181151d5de50a39988d90819e328edec4778551d'),
        ):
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

                with patch.object(assembly_geometry, 'assembly_geometry_members',
                                  side_effect=AssertionError('raw adapter must not resolve an Assembly')):
                    public = capability()
                    self.assertEqual(public['contract_status'], 'accepted')
                    self.assertEqual(public['native_qualification'], 'not_granted')
                    self.assertEqual(compile_admitted_prepared_model(**args).document['model_identity_sha256'], raw_id)
                    with self.assertRaisesRegex(ValueError, 'requires admitted canonical plan and members'):
                        prepared_model.compile_prepared_model(**args)
                    with self.assertRaisesRegex(ValueError, 'requires admitted canonical plan and members'):
                        prepared_model.compile_prepared_model(**args, canonical_plan={}, admitted_neutral_members=members)
                    with self.assertRaises(ValueError):
                        prepared_model.compile_prepared_model(**args, canonical_plan=layout,
                                                              admitted_neutral_members=members[:-1])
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
                        return prepared_model._compile_static_world_published_model(
                            candidate, args['components_resolved'], drive=args['drive'], physics=args['physics'],
                            canonical_neutral_layout=canonical)

                    self.assertEqual(use_published(sealed).document['model_identity_sha256'], sealed_id)
                    with self.assertRaisesRegex(ValueError, 'admitted canonical plan'):
                        use_published(sealed, canonical=None)
                    bad_proof = copy.deepcopy(sealed)
                    bad_proof.frontend_geometry['producer_validated_members']['members'].pop()
                    with self.assertRaises(ValueError):
                        use_published(bad_proof)
