"""RF borrowed-family ownership: tiny software fixtures, not native qualification."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.applications.simion_source_admission import guard_simion_native_source
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from tests.contracts.test_support.rf_ip_inert_field import prepare_inert_field
from msplatform.adapters.simion.prepared_model import RF_IP_PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model


@unittest.skipUnless(os.name == 'nt' and os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'), 'shared Windows host ledger required')
class RfFamilyGuardTests(unittest.TestCase):
    def test_borrowed_family_producer_held_and_mismatch_rejected(self):
        from tests.contracts.test_joint_ip_model import JointIpModelTests
        case=JointIpModelTests(methodName='runTest');case.setUp()
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            model=compile_admitted_prepared_model(case.compiled,case.compiled.components_resolved,drive=case.drive,physics=RF_IP_PHYSICS)
            reference, _, _, store=prepare_inert_field(root,model,case.compiled)
            original=open_artifact(reference,expected_kind='field_bundle')
            bindings=original.metadata['native_assets']; keys={'field_native_receipts'}
            for row in bindings.values(): keys.update(row['family']);keys.add(row['surface_witnesses'])
            with store.inplace_asset('native_stage','reused-rf-family',run_id='20261127_130000__test__python__reused-rf') as (selected_id,asset,_,seal):
                run=asset/'runs'/'20261127_130000__test__python__reused-rf';run.mkdir(parents=True)
                config=run/'run_config.json';config.write_text(json.dumps({'schema_version':1,'run_id':run.name,
                    'project':'fixture','mode':'software','inputs':{}}),encoding='utf-8')
                data={};outputs=[]
                for key, record in original.data_records.items():
                    if key in keys: data[key]=record
                    else:
                        target=run/(key+'.dat');target.write_bytes(original.data_path(key).read_bytes())
                        data[key]=file_record(target,record.get('retention_role'));outputs.append(target)
                document=build_run_manifest(config,'success',output_paths=outputs)
                document['outputs']=[data[key] for key in data if key not in keys]
                document['inputs'].update({key:data[key] for key in keys})
                metadata=dict(original.metadata,family_producer_reference=reference,fields_reused=True,refine_calls=0)
                document['products']={'fields':{'schema_version':1,'kind':'field_bundle','status':'complete',
                                               'metadata':metadata,'data':data}}
                manifest=run/'run_manifest.json';manifest.write_text(json.dumps(document),encoding='utf-8')
                selected={'manifest':file_record(manifest),'product_id':'fields'}
                seal()
            producer_path=original.manifest_location
            with guard_simion_native_source(selected,expected_kind='field_bundle',expected_artifact_root=root/'study'/'artifacts',artifact_store=store):
                store.collect(10**8)
                self.assertTrue(producer_path.is_file())
                with self.assertRaises(PermissionError): original.data_path(next(iter(keys))).unlink()
            with store._db() as db:
                self.assertEqual(db.execute('SELECT state FROM assets WHERE id=?',(selected_id,)).fetchone()[0],'ready')
            bad_id='20261127_130001__test__python__wrong-family'
            with store.inplace_asset('native_stage','wrong-rf-family',run_id=bad_id) as (_,asset,_,seal):
                bad_run=asset/'runs'/bad_id;bad_run.mkdir(parents=True)
                config=bad_run/'run_config.json';config.write_text(json.dumps({'schema_version':1,'run_id':bad_id,
                    'project':'fixture','mode':'software','inputs':{}}),encoding='utf-8')
                bad=build_run_manifest(config,'success',output_paths=[])
                bad['products']={'fields':{'schema_version':1,'kind':'field_bundle','status':'complete',
                    'metadata':dict(metadata,native_assets={'wrong':next(iter(bindings.values()))}), 'data':data}}
                bad_manifest=bad_run/'run_manifest.json';bad_manifest.write_text(json.dumps(bad),encoding='utf-8')
                bad_reference={'manifest':file_record(bad_manifest),'product_id':'fields'}
                seal()
            with self.assertRaisesRegex(ValueError,'producer closure differs'):
                with guard_simion_native_source(bad_reference,expected_kind='field_bundle',expected_artifact_root=root/'study'/'artifacts',artifact_store=store):
                    self.fail('wrong family binding accepted')
            from contextlib import nullcontext
            from unittest.mock import patch
            with (patch.object(store, 'claim_verified', return_value=nullcontext(bad_run.parent.parent)),
                    patch('msplatform.execution.native_source_guard.shared_process_file_lock', return_value=nullcontext())):
                with self.assertRaisesRegex(ValueError, 'backend-specific source guard'):
                    with guard_native_source(bad_reference,expected_kind='field_bundle',expected_artifact_root=root/'study'/'artifacts',artifact_store=store):
                        self.fail('generic guard accepted a SIMION family')
            original.data_path(next(iter(keys))).write_bytes(b'tampered')
            with self.assertRaises((OSError,ValueError)):
                with guard_simion_native_source(selected,expected_kind='field_bundle',expected_artifact_root=root/'study'/'artifacts',artifact_store=store):
                    self.fail('damaged borrowed source accepted')


class SimionSourceAdmissionTests(unittest.TestCase):
    def _publish(self, store, run_id, metadata, *, producer_data=None, bad_receipt=False):
        from msplatform.execution.terminal_publication import publish_terminal_state

        with store.inplace_asset('native_stage', run_id, run_id=run_id) as (asset_id, asset, _, seal):
            run = asset / 'runs' / run_id
            run.mkdir(parents=True)
            if producer_data is None:
                receipt = [{'operation_id': 'refine_parent', 'observation': {
                    'exit_confirmed': not bad_receipt, 'returncode': 0,
                    'process_id': 11, 'process_started_at_utc_ticks': 22}}]
                payloads = {'carrier': b'INERT FIELD', 'witness': b'INERT WITNESS',
                            'field_native_receipts': json.dumps(receipt).encode()}
                data = {}
                for name, payload in payloads.items():
                    path = run / (name + '.dat')
                    path.write_bytes(payload)
                    data[name] = file_record(path, 'required_evidence')
                inputs, outputs = {}, list(data.values())
            else:
                data = producer_data
                inputs, outputs = data, []
            config = run / 'run_config.json'
            config.write_text(json.dumps(dict(schema_version=1, run_id=run_id, project='fixture',
                mode='software', inputs={})), encoding='utf8')
            manifest = dict(schema_version=2, role='simulation_run_manifest', run_id=run_id,
                project='fixture', mode='software', status='success', inputs=inputs, outputs=outputs,
                run_config=file_record(config, 'required_evidence'), products={'fields': dict(
                    schema_version=1, kind='field_bundle', status='complete', metadata=metadata, data=data)})
            publish_terminal_state(run, {'status': 'success'}, manifest)
            seal()
        return {'manifest': file_record(run / 'run_manifest.json'), 'product_id': 'fields'}, asset_id, data

    def _metadata(self):
        return dict(backend='simion', field_status='available', spatial_identity={'fixture': 'same'},
            field_representation='producer_owned_rf_fractional_family',
            native_assets={'parent': {'carrier': 'carrier', 'family': ['carrier'], 'surface_witnesses': 'witness'}})

    def test_exact_borrowed_store_assets_and_wrong_closure_rejected(self):
        from msplatform.storage import ArtifactStore
        from msplatform.io.manifest_records import record_path

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / 'store')
            metadata = self._metadata()
            producer, first, data = self._publish(store, '20261204_010210__test__python__family-source', metadata)
            consumer, second, _ = self._publish(store, '20261204_010211__test__python__family-borrow',
                dict(metadata, family_producer_reference=producer), producer_data=data)
            admitted = set()
            with guard_simion_native_source(consumer, expected_kind='field_bundle', expected_artifact_root=store.root,
                                           artifact_store=store, asset_ids=admitted) as opened:
                self.assertEqual(admitted, {first, second})
                self.assertEqual(opened.data_path('carrier'), record_path(data['carrier']))
                self.assertEqual(opened.data_path('carrier').read_bytes(), b'INERT FIELD')
            bad, _, _ = self._publish(store, '20261204_010212__test__python__wrong-spatial-identity',
                dict(metadata, spatial_identity={'fixture': 'wrong'}, family_producer_reference=producer), producer_data=data)
            with self.assertRaisesRegex(ValueError, 'producer closure differs'):
                with guard_simion_native_source(bad, expected_kind='field_bundle', expected_artifact_root=store.root,
                                               artifact_store=store):
                    self.fail('mismatched producer was admitted')

    def test_unsuccessful_refine_proof_cannot_be_borrowed(self):
        from msplatform.storage import ArtifactStore

        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / 'store')
            metadata = self._metadata()
            producer, _, data = self._publish(store, '20261204_010220__test__python__incomplete-refine', metadata, bad_receipt=True)
            consumer, _, _ = self._publish(store, '20261204_010221__test__python__borrow-incomplete-refine',
                dict(metadata, family_producer_reference=producer), producer_data=data)
            with self.assertRaisesRegex(ValueError, 'lacks successful Refine receipts'):
                with guard_simion_native_source(consumer, expected_kind='field_bundle', expected_artifact_root=store.root,
                                               artifact_store=store):
                    self.fail('unsuccessful Refine receipt was admitted')
