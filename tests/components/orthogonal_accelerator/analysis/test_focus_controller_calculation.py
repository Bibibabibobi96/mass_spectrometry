from __future__ import annotations

from contextlib import contextmanager
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import oa_focus_controller as app
from msplatform.compute.api import calculate
from msplatform.compute.oa_focus import FocusControllerRequest
from msplatform.inputs.oa_focus import current_focus_runtime_records
from msplatform.io.manifest_records import file_record, verify_record
from tests.components.orthogonal_accelerator.analysis import test_focus_flight_calculation as fixture


class FocusControllerCalculationTests(unittest.TestCase):
    def setUp(self):fixture.FocusFlightCalculationTests.setUp(self)

    def test_independent_controller_and_explicit_private_runtime_use_same_owner(self):
        stage=dict(limits=dict(transient_run_directory_bytes=100),artifact_retention={})
        for private,mode in ((False,'focus_controller'),(True,'component_focus_pa_build')):
            with self.subTest(private=private),patch.object(app,'read_stage_policy',return_value=(stage,{})),patch.object(app,'run_managed_stage',return_value={'status':'success'}) as submit:
                request=FocusControllerRequest(self.request.campaign,(.25,.25,.1),materialize_private_runtime=private)
                result=calculate(request,context=SimpleNamespace(),artifact_store=self.store,run_id='explicit')
            self.assertEqual(result['status'],'success')
            self.assertIs(submit.call_args.kwargs['artifact_store'],self.store)
            self.assertEqual(submit.call_args.kwargs['descriptor']['mode'],mode)
            self.assertEqual(submit.call_args.kwargs['expected_operation_ids'],['focus_controller'])
        with patch.object(app,'read_stage_policy',return_value=(stage,{})),patch.object(app,'run_managed_stage') as submit,self.assertRaisesRegex(ValueError,'enrolled policy'):
            calculate(request,context=SimpleNamespace(),artifact_store=self.store,run_id='bad',committed_new_bytes=101)
        submit.assert_not_called()

class SealedFocusRuntimeCheckpointTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def test_private_runtime_metadata_survives_execution_alias_removal(self):
        alias = self.root / 'alias'
        canonical = self.root / 'canonical'
        basename = 'orthogonal_accelerator_focus.pa'
        for root in (alias, canonical):
            (root / 'inputs/focus_runtime').mkdir(parents=True)
            (root / 'results').mkdir()
            for index in range(2):
                (root / 'inputs/focus_runtime' / f'{basename}{index}').write_bytes(f'INERT_{index}'.encode())
        generation = self.root / 'bank'
        generation.mkdir()
        (generation / 'focus_manifest.json').write_text('{}')

        def canonical_path(path):
            return canonical / Path(path).relative_to(alias)

        session = SimpleNamespace(result_dir=alias / 'results', artifact_root=self.root / 'store',
            artifact_run_dir=canonical, canonical_path=canonical_path, declare_file=lambda path, role: path)
        records = [file_record(alias / 'inputs/focus_runtime' / f'{basename}{index}', 'solver_native_binary')
                   for index in range(2)]

        @contextmanager
        def materialize(*args, **kwargs):
            yield dict(controller=records[0], members=records)

        result = dict(legacy_cache_key='key', generation_sha256='generation', asset_id='asset',
                      asset_directory=str(generation), cache_disposition='miss')
        with patch.object(app, 'materialize_focus_runtime', side_effect=materialize):
            app._publish_runtime_projection(session, result=result, plan={'electrode_count': 1},
                                            plan_bytes=b'{}', resources={})
        checkpoint = json.loads((alias / 'results/accelerator_runtime_checkpoint.json').read_text())
        publication = json.loads((alias / 'results/component_focus_pa_result.json').read_text())
        self.assertEqual(checkpoint['schema_version'], 2)
        self.assertEqual(checkpoint['directory'], str(canonical / 'inputs/focus_runtime'))
        self.assertEqual(checkpoint['members'], [
            dict(name=f'{basename}{i}', bytes=record['bytes'], sha256=record['sha256'])
            for i, record in enumerate(records)])
        self.assertEqual(publication['runtime_controller_path'], str(canonical / 'inputs/focus_runtime' / f'{basename}0'))
        self.assertEqual(publication['runtime_checkpoint_path'], str(canonical / 'results/accelerator_runtime_checkpoint.json'))
        self.assertNotIn(str(alias), json.dumps(publication))


    def test_reused_runtime_is_the_same_sealed_producer_and_not_size_only(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = SimpleNamespace(root=root)
            producer = root / 'assets/native_stage/aa/asset/runs/original'
            family = producer / 'inputs/focus_runtime'
            family.mkdir(parents=True)
            (producer / 'results').mkdir()
            origin = producer / 'results/accelerator_runtime_checkpoint.json'
            manifest_path = producer / 'run_manifest.json'
            manifest_path.write_text('{}', encoding='utf-8')
            records = []
            for index, data in enumerate((b'ORIGINAL', b'RESPONSE')):
                target = family / f'orthogonal_accelerator_focus.pa{index}'
                target.write_bytes(data)
                records.append(file_record(target, 'solver_native_binary'))
            names = [Path(record['path']).name for record in records]
            document = dict(schema_version=2, role='orthogonal_accelerator_shared_runtime_checkpoint',
                status='prepared', cache_key='key', generation_sha256='generation', directory=str(family),
                members=[dict(name=name, bytes=record['bytes'], sha256=record['sha256'])
                         for name, record in zip(names, records, strict=True)],
                controller_refine='solutions={0}', response_refine_performed=False,
                published_native_members_opened=False)
            origin.write_text(json.dumps(document), encoding='utf-8')
            forwarded = root / 'forwarded.json'
            forwarded.write_bytes(origin.read_bytes())
            origin_record = file_record(origin, 'required_evidence')
            manifest = dict(project='orthogonal_accelerator', mode='component_focus_pa_build',
                            outputs=[origin_record], inputs={f'focus_runtime_pa{i}': record
                                                             for i, record in enumerate(records)})

            @contextmanager
            def checked_hold(selected_store, selected_manifest):
                # Portable fixture of the native Store claim boundary; selected files are real.
                self.assertIs(selected_store, store)
                self.assertEqual(Path(selected_manifest['path']), manifest_path)
                def hold(entries, **_):
                    for entry in entries:
                        verify_record('sealed Focus test input', entry)
                yield manifest, hold

            parameters = dict(cache_key='key', generation_sha256='generation', electrode_count=1)
            with patch('msplatform.execution.native_source_guard.guard_ready_store_evidence', side_effect=checked_hold):
                with app.hold_focus_runtime_checkpoint(store, forwarded, **parameters) as (path, selected):
                    self.assertEqual(path, origin)
                    self.assertEqual(selected, tuple(records))
                pa1 = family / names[1]
                pa1.write_bytes(b'TAMPERED')  # same length and same name as held original
                self.assertEqual(pa1.stat().st_size, records[1]['bytes'])
                with self.assertRaisesRegex(AssertionError, 'SHA-256 changed'):
                    with app.hold_focus_runtime_checkpoint(store, forwarded, **parameters):
                        self.fail('tampered native input was admitted')
                forged = dict(document, members=[*document['members'][:1],
                    dict(name=names[1], bytes=pa1.stat().st_size,
                         sha256=file_record(pa1, 'solver_native_binary')['sha256'])])
                forwarded.write_text(json.dumps(forged), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'sealed producer output'):
                    with app.hold_focus_runtime_checkpoint(store, forwarded, **parameters):
                        self.fail('re-signing a mutable local file conferred producer authority')

            with self.assertRaisesRegex(ValueError, 'version-2 checkpoint'):
                current_focus_runtime_records(dict(document, schema_version=1), owner_run=producer, **parameters)


if __name__=='__main__':unittest.main()
