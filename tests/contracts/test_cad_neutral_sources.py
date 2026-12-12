"""Store-only CAD sources: sealed historical inputs and neutral BRep."""
import importlib.util
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from zipfile import ZipFile

from msplatform.applications.cad_neutral_sources import _claim_neutral_step_sources, _publish_neutral_step_sources
from msplatform.io.manifest_records import file_record
from msplatform.storage.store import ArtifactStore


@skipUnless(importlib.util.find_spec('cadquery'), 'requires real neutral CAD')
class CadNeutralKernelTests(TestCase):
    def test_existing_body_verifies_placement_and_rejects_multiple_solids(self):
        import cadquery as cq
        from msplatform.adapters.cadquery.step import _exchange_shape, verify_neutral_step_body
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as directory:
            path = Path(directory) / 'neutral.step'
            body = cq.Workplane('XY').box(2, 4, 6).translate((5, 7, 9)).val()
            cq.exporters.export(body, str(path))
            verify_neutral_step_body(path, [4, 5, 6, 6, 9, 12])
            with self.assertRaisesRegex(ValueError, 'declared world placement'):
                verify_neutral_step_body(path, [0, 5, 6, 6, 9, 12])
            multiple = cq.Compound.makeCompound([body, body.translate((11, 0, 0))])
            cq.exporters.export(multiple, str(path))
            with self.assertRaisesRegex(ValueError, 'exactly one valid solid'):
                verify_neutral_step_body(path, [4, 5, 6, 17, 9, 12])
            member = {'shape': {'kind': 'sealed_neutral_step', 'source_id': 'selected'}}
            with self.assertRaisesRegex(ValueError, 'exactly one valid solid'):
                _exchange_shape(cq, member, {'selected': path})


@skipUnless(importlib.util.find_spec('cadquery'), 'requires real neutral CAD')
class CadNeutralSourceTests(TestCase):
    def assert_changed_bytes_rejected(self):
        if os.name == 'nt':
            return self.assertRaisesRegex(ValueError, 'guarded file byte count does not match the file record')
        return self.assertRaisesRegex(AssertionError, 'byte count changed')

    def setUp(self):
        import cadquery as cq
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.run = self.root/'historic'
        self.run.mkdir()
        step = self.root/'solid.step'
        cq.exporters.export(cq.Workplane('XY').box(2, 4, 6).translate((5, 7, 9)), str(step))
        self.member = 'electrodes/part.step'
        self.archive = self.run/'qualified.zip'
        with ZipFile(self.archive, 'w') as zipped:
            zipped.write(step, self.member)
        geometry = self.run/'geometry.json'
        geometry.write_text('{"frame_id":"instrument_world","pose":"world"}', encoding='utf-8')
        self.path = self.run/'run_manifest.json'
        self.path.write_text(json.dumps(dict(schema_version=2, role='simulation_run_manifest',
            status='success', run_id=self.run.name, inputs={'geometry':file_record(geometry, 'required_evidence')},
            outputs=[file_record(self.archive, 'solver_native_binary')])), encoding='utf-8')
        self.store = ArtifactStore(self.root/'cad-store')
        self.values = dict(source_manifest=file_record(self.path, 'required_evidence'),
            archive=self.archive.name, binding_files=['geometry.json'], frame_id='instrument_world',
            members={'body':dict(archive_member=self.member, world_bounds_mm=[4,5,6,6,9,12])},
            budget_bytes=1_000_000)

    def test_publish_claim_read_and_tamper_reject(self):
        asset_id = _publish_neutral_step_sources(self.store, **self.values)
        self.assertEqual(_publish_neutral_step_sources(self.store, **self.values), asset_id)
        self.assertEqual(list((self.store.root/'work').iterdir()), [])
        with _claim_neutral_step_sources(self.store, asset_id) as (descriptor, paths):
            self.assertEqual(descriptor['frame_id'], 'instrument_world')
            self.assertEqual(descriptor['placement'], 'as_recorded_world_mm')
            self.assertEqual(descriptor['members']['body']['archive_member'], self.member)
            self.assertEqual(descriptor['archive']['sha256'], file_record(self.archive)['sha256'])
            body = paths['body']
            frozen = descriptor['bindings']['geometry.json']['frozen']
            self.assertEqual(frozen['path'], 'bindings/0000.json')
            self.assertEqual(file_record(body.parent.parent/frozen['path'])['sha256'], frozen['sha256'])
        body.write_bytes(b'changed')
        with self.assert_changed_bytes_rejected():
            with _claim_neutral_step_sources(self.store, asset_id):
                pass

    def test_archive_seal_missing_member_wrong_pose_and_legacy_suffix_reject(self):
        for key, member, bounds, error in [
            ('missing','electrodes/missing.step',[4,5,6,6,9,12],'missing'),
            ('wrong_pose',self.member,[0,5,6,6,9,12],'declared world placement'),
            ('legacy','electrodes/something.sldprt',[4,5,6,6,9,12],'Invalid relative'),
            ('traversal','../part.step',[4,5,6,6,9,12],'Invalid relative'),
        ]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError,error):
                _publish_neutral_step_sources(self.store, **dict(self.values,
                    members={'body':dict(archive_member=member, world_bounds_mm=bounds)}))
        self.archive.write_bytes(b'replaced')
        with self.assert_changed_bytes_rejected():
            _publish_neutral_step_sources(self.store, **self.values)
        self.assertEqual(list((self.store.root/'work').iterdir()), [])
        with self.assertRaisesRegex(ValueError, 'Store asset identity'):
            with _claim_neutral_step_sources(self.store, str(self.archive)):
                pass

    def test_frozen_assembly_admission_checks_named_exact_closure(self):
        from msplatform.applications.cad_engineering import claim_frozen_cad_assembly
        from msplatform.compute.cad import FrozenCadAssembly

        partial = _publish_neutral_step_sources(self.store, **self.values)
        with self.assertRaisesRegex(ValueError, 'missing its exact neutral body closure'):
            with claim_frozen_cad_assembly(self.store, FrozenCadAssembly(partial, 'multi_reflection_tof')):
                pass

        exact = ('s1_electrode_11', 's1_electrode_12', 's2_electrode_13', 's2_electrode_14',
                 'central_ion_foil_ground')
        step_bytes = (self.root/'solid.step').read_bytes()
        self.archive.unlink()
        rows = {}
        with ZipFile(self.archive, 'w') as zipped:
            for key in exact:
                member = f'electrodes/{key}.step'
                zipped.writestr(member, step_bytes)
                rows[key] = dict(archive_member=member, world_bounds_mm=[4,5,6,6,9,12])
        manifest = json.loads(self.path.read_text(encoding='utf-8'))
        manifest['outputs'] = [file_record(self.archive, 'solver_native_binary')]
        self.path.write_text(json.dumps(manifest), encoding='utf-8')
        complete = _publish_neutral_step_sources(self.store, **dict(self.values, members=rows,
            source_manifest=file_record(self.path, 'required_evidence')))
        with self.assertRaisesRegex(ValueError, 'geometry evidences are incomplete'):
            with claim_frozen_cad_assembly(self.store, FrozenCadAssembly(complete, 'multi_reflection_tof')):
                pass

    def test_frozen_historical_owner_is_not_a_public_execution_identity(self):
        from msplatform.applications.cad_engineering import _owns_frozen_mr_geometry, claim_frozen_cad_assembly
        from msplatform.compute.cad import FrozenCadAssembly

        current = 'multi_reflection_tof'
        historical = 'parallel_mirror_dual_stripe_mr_tof'
        self.assertTrue(_owns_frozen_mr_geometry(current, current))
        self.assertTrue(_owns_frozen_mr_geometry(historical, current))
        self.assertFalse(_owns_frozen_mr_geometry('rf_multipole', current))
        with self.assertRaisesRegex(ValueError, 'Unknown frozen engineering geometry kind'):
            with claim_frozen_cad_assembly(self.store, FrozenCadAssembly('0'*32, historical)):
                pass

    def test_frozen_members_use_one_writer_and_fail_on_path_tamper_or_wrong_pose(self):
        from tests.contracts.test_support.cad_projection import export_assembly_step, inspect_assembly_step
        from msplatform.contracts.rigid_transform import RigidTransform
        asset_id = _publish_neutral_step_sources(self.store, **self.values)
        settings = dict(write_pcurves=True, precision_mode=0)
        frame = self.values['frame_id']
        identity = RigidTransform.identity(frame).to_contract()

        def member(name, instance, shape, role):
            return dict(instance_id=instance, member_id=name, electrode_group_id='test', shape=shape,
                source_refs=['fixture/'+name], transform=identity, representation_role=role,
                electrical_identity=dict(namespace=instance, electrode_id=1, voltage_v=0.))

        with _claim_neutral_step_sources(self.store, asset_id) as (source, paths):
            snapshot = dict(cad_target='frozen_engineering', neutral_source=dict(source,asset_id=asset_id),
                composition_plan=dict(assembly_frame_id=frame, components={'mr':{'component_id':'multi_reflection_tof'},
                                      'oa':{'component_id':'orthogonal_accelerator'}},
                                      scope=dict(instance_ids=['mr','oa'])),
                engineering_members=[
                    member('body','mr',dict(kind='sealed_neutral_step', source_id='body'),'physical_solid'),
                    member('grid','oa',dict(kind='box', center_mm=[5,7,9], size_mm=[4,6,0]),'ideal_surface'),
                ])
            step = self.root/'result.step'
            with self.assertRaisesRegex(ValueError, 'input closure differs'):
                export_assembly_step(snapshot, destination=step, representation='exchange_geometry', options=settings)
            with self.assertRaisesRegex(AssertionError, 'byte count changed'):
                export_assembly_step(snapshot, destination=step, representation='exchange_geometry', options=settings,
                                     neutral_paths={'body':self.archive})
            snapshot['engineering_members'][0]['transform'] = RigidTransform(
                frame,frame,((1,0,0),(0,1,0),(0,0,1)),(1,0,0)).to_contract()
            with self.assertRaisesRegex(ValueError, 'undeformed world placement'):
                export_assembly_step(snapshot, destination=step, representation='exchange_geometry',
                                     options=settings, neutral_paths=paths)
            snapshot['engineering_members'][0]['transform'] = identity
            proj = export_assembly_step(snapshot, destination=step, representation='exchange_geometry',
                                        options=settings, neutral_paths=paths)
            self.assertEqual([row['solid_count'] for row in proj['exported_members']], [1,0])
            report = dict(schema_version=1, role='owned_assembly_step_export', projection=proj)
            self.assertEqual(inspect_assembly_step(step, assembly=snapshot, export_report=report,
                neutral_paths=paths)['status'], 'consistent')
            self.assertEqual(list(self.root.glob('result*.step')), [step])

            # Reuse the real managed CAD action and worker; only the transport
            # process owner is inert in this portable test.
            from msplatform.applications.cad_execution import execute_cad_export
            from msplatform.io.manifest_records import verify_record
            from tests.contracts.test_cad_execution import InertSession

            run = self.root / 'owned_cad_run'
            run.mkdir()
            session = InertSession(run)
            from msplatform.applications.cad_projection import resolve_step_projection
            projection = resolve_step_projection(snapshot, representation='exchange_geometry', options=settings)
            answer = execute_cad_export(session, snapshot=snapshot, representation='exchange_geometry',
                                        projection=projection, options=settings, limits={'timeout_seconds': 20},
                                        neutral_sources=paths)
            product = answer['manifest_extra_fields']['products']['cad_geometry']
            self.assertEqual(product['metadata']['engineering_source_asset_id'], asset_id)
            self.assertEqual(list(session.result_dir.glob('*.step')), [session.result_dir / 'assembly.step'])
            self.assertEqual(set(product['data']) & {'neutral_body'}, {'neutral_body'})
            body = product['data']['neutral_body']
            verify_record('copied body', body)
            self.assertEqual(Path(body['path']).read_bytes(), paths['body'].read_bytes())
            self.assertEqual(inspect_assembly_step(Path(product['data']['step']['path']), assembly=snapshot,
                export_report=json.loads(Path(product['data']['report']['path']).read_text()),
                neutral_paths={'body': Path(body['path'])})['status'], 'consistent')
