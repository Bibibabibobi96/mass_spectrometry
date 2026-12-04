"""Software-only tests for explicit GUI registration and current published layout reading."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import simion_layout_registration as app
from msplatform.applications import simion_layout_materialization as materializer
from msplatform.contracts.simion_layout import OA_LAYOUT_KIND, RF_LAYOUT_KIND
from msplatform.storage import ArtifactStore
from msplatform.compute.simion_layout_registration import SimionLayoutRegistrationRequest, register_simion_layout
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.execution.retention import retention_api
from msplatform.io.manifest_records import file_record
from msplatform.results.simion_layout_registration import (
    RF_REPORT_TOKENS, OA_REPORT_TOKENS,
    layout_bundle_names, read_layout_registration, validate_layout_registration, validate_structure_report,
)


class SimionLayoutRegistrationTests(unittest.TestCase):
    def fixture(self, root, layout_kind=RF_LAYOUT_KIND):
        project = root/'provider'
        gui = project/'scratch/gui'; gui.mkdir(parents=True)
        for filename in layout_bundle_names(layout_kind).values():
            (gui/filename).write_bytes(('inert GUI fixture '+filename).encode())
        names=layout_bundle_names(layout_kind)
        request = SimionLayoutRegistrationRequest(gui/names['iob'],gui/names['con'],project,True,layout_kind)
        return request

    def session(self, root, *, report_text=None, failure=None, layout_kind=RF_LAYOUT_KIND):
        run = root/'run'; run.mkdir()
        session = SimpleNamespace(run_dir=run, input_dir=run/'inputs', log_dir=run/'logs',
            context=SimpleNamespace(tools={'simion':Path(sys.executable)}), file_roles={}, calls=[])
        session.log_dir.mkdir()
        session.input_dir.mkdir()
        def declare(path, role):
            session.file_roles[str(path.resolve())] = role
            return path
        session.declare_file = declare
        session.canonical_path = lambda path: path.resolve()
        session.add_input = lambda name, record: None
        def process(operation, **kwargs):
            session.calls.append((operation, kwargs))
            report = Path(kwargs['environment'].get('MULTIPOLE_TEMPLATE_REPORT') or kwargs['environment']['OATOF_SIMION_IOB_REPORT'])
            self.assertEqual(session.file_roles[str(report.resolve())], 'required_evidence')
            report.write_text(report_text if report_text is not None else '\n'.join(RF_REPORT_TOKENS if layout_kind==RF_LAYOUT_KIND else OA_REPORT_TOKENS)+'\n',encoding='utf8')
            if failure is not None: raise failure
        session.run_process = process
        return session

    def test_explicit_gui_sources_reject_ambiguous_or_outside_scratch_before_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); request = self.fixture(root)
            sources = app.source_records(request)
            self.assertEqual(set(sources), {'iob','con','placeholder_pa0'})
            for confirmation in (False, None, 1, 'true'):
                with self.subTest(confirmation=confirmation), self.assertRaises(ValueError):
                    SimionLayoutRegistrationRequest(request.source_iob_path, request.source_con_path,
                                                   request.source_artifact_project_root,confirmation,RF_LAYOUT_KIND)
            outside = root/'provider/scratch-other'; outside.mkdir()
            for suffix in ('.iob','.con','.pa0'): (outside/('layout'+suffix)).write_bytes(b'outside')
            bad = SimionLayoutRegistrationRequest(outside/'layout.iob',outside/'layout.con',root/'provider',True,RF_LAYOUT_KIND)
            with patch.object(app,'run_managed_stage') as owner, self.assertRaisesRegex(ValueError,'scratch'):
                register_simion_layout(bad,context=None,artifact_store=object(),run_id='unused',committed_new_bytes=1)
            owner.assert_not_called()
            request.source_iob_path.with_suffix('.pa0').unlink()
            with self.assertRaises(FileNotFoundError): app.source_records(request)

    def test_application_selects_one_managed_inspection_without_private_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request=self.fixture(root)
            context=SimpleNamespace(tools={'simion':Path(sys.executable)})
            policy=root/'policy.json';policy.write_text('{}',encoding='utf8')
            stage={'artifact_retention':{},'limits':{}}
            with patch.object(app,'read_stage_policy',return_value=(stage,file_record(policy))), \
                    patch.object(app,'run_managed_stage',return_value={'status':'owner_fixture'}) as owner:
                result=register_simion_layout(request,context=context,artifact_store='store',run_id='explicit',committed_new_bytes=4096)
            self.assertEqual(result['status'],'owner_fixture')
            actual=owner.call_args.kwargs
            self.assertEqual(actual['expected_operation_ids'],('inspect_layout',))
            self.assertEqual(actual['artifact_store'],'store')
            self.assertIs(actual['payload']['physical_model'],False)
            self.assertEqual(actual['action_record']['path'],str(Path(app.__file__).resolve()))

    def test_explicit_layout_entries_check_only_the_selected_executable(self):
        from msplatform.compute.simion_layout_registration import SimionLayoutPlaceholderRequest, prepare_simion_layout_placeholders

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            requests = ((register_simion_layout, self.fixture(root)),
                        (prepare_simion_layout_placeholders, SimionLayoutPlaceholderRequest(OA_LAYOUT_KIND)))
            simion = root / 'simion.exe'
            other = {'comsol': root / 'comsol.exe', 'solidworks': root / 'sldworks.exe'}
            original_is_file = Path.is_file

            def is_selected_or_source(path):
                if path in other.values():
                    raise AssertionError('SIMION layout probed an unselected vendor')
                return original_is_file(path)

            def invoke(entrypoint, request, tools):
                return entrypoint(request, context=SimpleNamespace(tools=tools), artifact_store='store',
                                  run_id='explicit', committed_new_bytes=1024)

            policy = root / 'policy.json'
            policy.write_text('{}', encoding='utf-8')
            stage = {'artifact_retention': {}, 'limits': {}}
            with patch.object(Path, 'is_file', is_selected_or_source), \
                 patch.object(app, 'read_stage_policy', return_value=(stage, file_record(policy))), \
                 patch.object(app, 'run_managed_stage', return_value={'status': 'owner_fixture'}) as owner:
                for entrypoint, request in requests:
                    for selection in (other, dict(other, simion=simion), dict(other, simion=root)):
                        with self.subTest(entrypoint=entrypoint.__name__, tools=selection):
                            with self.assertRaisesRegex(FileNotFoundError, 'SIMION executable is missing'):
                                invoke(entrypoint, request, selection)
                owner.assert_not_called()
                simion.write_bytes(b'inert executable for selected-path admission')
                for entrypoint, request in requests:
                    self.assertEqual(invoke(entrypoint, request, dict(other, simion=simion))['status'], 'owner_fixture')
                self.assertEqual(owner.call_count, 2)

    def test_actual_action_copies_exact_gui_bytes_and_cold_product_needs_no_original_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request=self.fixture(root);sources=app.source_records(request)
            original={Path(record['path']):Path(record['path']).read_bytes() for record in sources.values()}
            inspector=app.native_resource_path('inspect_simion_layout_template.lua')
            session=self.session(root)
            result=app._action(session,sources=sources,inspector_source=file_record(inspector),layout_kind=RF_LAYOUT_KIND,limits={})
            operation,kwargs=session.calls[0]
            self.assertEqual(operation,'inspect_layout')
            self.assertEqual(kwargs['arguments'][:3],['--nogui','--noprompt','lua'])
            self.assertEqual(len(session.calls),1)
            self.assertNotIn('--programs',kwargs['arguments'])
            self.assertEqual(Path(kwargs['arguments'][3]).read_bytes(),inspector.read_bytes())
            product=result['manifest_extra_fields']['products']['layout']
            for name in sources:
                self.assertEqual(Path(product['data'][name]['path']).read_bytes(),original[Path(sources[name]['path'])])
            self.assertEqual(original,{path:path.read_bytes() for path in original})
            config=session.run_dir/'run_config.json'
            config.write_text(json.dumps(dict(schema_version=2,artifact_retention=dict(policy_version=1, **{'class':'solver_review'},reason='software-only registration fixture'),run_id='20261202_120000__build__simion__layout-fixture',
                project='rf_multipole_ion_optics',mode=app.MODE,inputs={})),encoding='utf8')
            publish_run_manifest(config,'success',output_paths=result['output_paths'],extra_fields=result['manifest_extra_fields'],
                retention_api=lambda: (lambda *args,**kwargs:'required_evidence', *retention_api()[1:]))
            reference=dict(manifest=file_record(session.run_dir/'run_manifest.json'),product_id='layout')
            for path in original: path.unlink()
            opened=read_layout_registration(reference,expected_layout_kind=RF_LAYOUT_KIND)
            self.assertEqual(opened.kind,'simion_layout_template')
            self.assertEqual(opened.data_path('iob').read_bytes(),original[request.source_iob_path])
            for mutate in ('version','physical','transform','source'):
                forged=deepcopy(product)
                if mutate=='version': forged['schema_version']=True
                elif mutate=='physical': forged['metadata']['physical_model']=True
                elif mutate=='transform': forged['metadata']['structural_contract']['transform']['scale']=True
                else: forged['metadata']['source_records']['iob']['sha256']='A'*64
                with self.subTest(mutate=mutate),self.assertRaises(ValueError):validate_layout_registration(forged,'success')
            opened.data_path('con').write_bytes(b'tampered')
            with self.assertRaises((ValueError,AssertionError)):read_layout_registration(reference,expected_layout_kind=RF_LAYOUT_KIND)

    def test_current_store_materialization_holds_and_copies_exact_product_without_archive_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            reference_path=registered_layout_fixture(root,store)
            reference=json.loads(reference_path.read_text())
            source=read_layout_registration(reference,expected_layout_kind=RF_LAYOUT_KIND)
            before={source.data_path(name):source.data_path(name).read_bytes() for name in ('iob','con','placeholder_pa0')}
            original=materializer.freeze_file
            protected=[]
            def freeze(source_path,destination,**kwargs):
                if source_path.name=='quad_monolithic.iob':
                    with self.assertRaises(PermissionError):source.data_path('con').unlink()
                    protected.append(True)
                return original(source_path,destination,**kwargs)
            with patch.object(materializer,'freeze_file',side_effect=freeze):
                result=materializer.materialize_layout(reference_path,root/'downstream',artifact_store=store)
            self.assertEqual(protected,[True])
            self.assertEqual(result['profile']['product_id'],'layout')
            self.assertNotIn('legacy_evidence_identity',result['profile'])
            for name in ('iob','con','placeholder_pa0'):
                self.assertEqual(Path(result[name]).read_bytes(),source.data_path(name).read_bytes())
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            cli = subprocess.run([sys.executable,'-I','-B','-m','msplatform.applications.simion_layout_materialization',
                '--reference',str(reference_path),'--store-root',str(store.root),'--destination',str(root/'downstream-cli')],
                cwd=root,capture_output=True,text=True,timeout=30)
            self.assertEqual(cli.returncode,0,cli.stdout+cli.stderr)
            self.assertEqual((root/'downstream-cli/quad_monolithic.iob').read_bytes(),source.data_path('iob').read_bytes())
            with self.assertRaises(FileExistsError):
                materializer.materialize_layout(reference_path,root/'downstream',artifact_store=store)
            with self.assertRaises(ValueError):
                materializer.materialize_layout(reference_path,root/'wrong-store-input',artifact_store=ArtifactStore(root/'other-store'))

    def test_archived_rf_registry_cannot_select_current_layout(self):
        repository = Path(__file__).resolve().parents[2]
        archived = repository / 'docs/history/projects/rf_multipole_ion_optics/frozen_inputs/simion_layout_template.json'
        from hashlib import sha256

        original = archived.read_bytes()
        self.assertEqual(sha256(original).hexdigest(),
                         'e122bebcd53907bcf5047e062d3f56ec1ac37ebc6c6b3c1d410f022582a46860')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / 'store')
            with self.assertRaises(ValueError):
                materializer.materialize_layout(archived, root / 'downstream', artifact_store=store)
            self.assertFalse((root / 'downstream').exists())
            entry = (
                "import runpy, sys; from pathlib import Path; "
                "root=Path(sys.argv.pop(1)).resolve(); sys.path.insert(0,str(root)); "
                "import msplatform; assert Path(msplatform.__file__).resolve().is_relative_to(root); "
                "runpy.run_module(sys.argv[1],run_name='__main__')"
            )
            old = subprocess.run([sys.executable, '-I', '-B', '-c', entry, str(repository/'src'),
                'msplatform.backends.simion.rf_layout_template', '--help'],
                cwd=root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(old.returncode, 0)
            self.assertIn('No module named', old.stderr)
        self.assertEqual(archived.read_bytes(), original)

    def test_oa_product_carries_all_four_current_pa_files_and_rejects_other_provider(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            reference_path=registered_layout_fixture(root,store,layout_kind=OA_LAYOUT_KIND)
            reference=json.loads(reference_path.read_text())
            product=read_layout_registration(reference,expected_layout_kind=OA_LAYOUT_KIND)
            self.assertEqual(set(product.data_records),{*layout_bundle_names(OA_LAYOUT_KIND),'structure_report'})
            self.assertEqual(product.metadata['structural_contract']['instance_count'],4)
            self.assertEqual(product.metadata['structural_contract']['inspection_scope'],'editable_slot_order_only')
            for name,filename in layout_bundle_names(OA_LAYOUT_KIND).items():
                self.assertEqual(product.data_path(name).name,filename)
                self.assertTrue(product.data_path(name).read_bytes())
            with self.assertRaisesRegex(ValueError,'provider'):
                read_layout_registration(reference,expected_layout_kind=RF_LAYOUT_KIND)

    def test_oa_inspector_is_structure_only_and_rejects_absolute_or_missing_slot_rows(self):
        for valid in (True,False):
            with self.subTest(valid=valid),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);request=self.fixture(root,OA_LAYOUT_KIND)
                sources=app.source_records(request)
                report='\n'.join(OA_REPORT_TOKENS)+'\n'
                if not valid:report=report.replace('INSTANCE_1=flight_tube_ground.pa0','INSTANCE_1=C:/archive/flight_tube_ground.pa0')
                session=self.session(root,report_text=report,layout_kind=OA_LAYOUT_KIND)
                inspector=app.native_resource_path('verify_iob_runtime_contract.lua')
                before={Path(row['path']):Path(row['path']).read_bytes() for row in sources.values()}
                def action():return app._action(session,sources=sources,inspector_source=file_record(inspector),layout_kind=OA_LAYOUT_KIND,limits={})
                if valid:
                    result=action()
                    self.assertNotIn('program_executed',result['summary'])
                    self.assertIs(result['summary']['program_load_verified'],False)
                    call=session.calls[0][1]
                    self.assertEqual(call['environment']['OATOF_SIMION_TEMPLATE_STRUCTURE_ONLY'],'1')
                    self.assertEqual(Path(call['arguments'][3]).read_bytes(),inspector.read_bytes())
                    self.assertEqual(len(call['immutable_input_records']),7)
                else:
                    with self.assertRaisesRegex(ValueError,'incomplete'):action()
                self.assertEqual(before,{path:path.read_bytes() for path in before})

    def test_oa_slot_report_allows_local_dot_paths_but_rejects_parent_or_ambiguous_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            report=Path(directory)/'report.txt'
            for name,accepted in ((r'.\flight_tube_ground.pa0',True),('flight_tube_ground.pa0',True),
                                  ('../flight_tube_ground.pa0',False),('C:/old/flight_tube_ground.pa0',False)):
                rows=[row.replace('INSTANCE_1=flight_tube_ground.pa0','INSTANCE_1='+name) for row in OA_REPORT_TOKENS]
                report.write_text('\n'.join(rows)+'\n',encoding='utf8')
                if accepted:validate_structure_report(report,layout_kind=OA_LAYOUT_KIND)
                else:
                    with self.assertRaises(ValueError):validate_structure_report(report,layout_kind=OA_LAYOUT_KIND)
            report.write_text('\n'.join(OA_REPORT_TOKENS)+'\nINSTANCE_1=flight_tube_ground.pa0\n',encoding='utf8')
            with self.assertRaises(ValueError):validate_structure_report(report,layout_kind=OA_LAYOUT_KIND)

    def test_oa_placeholder_seed_uses_one_managed_native_build_and_is_not_registered_layout(self):
        from msplatform.compute.simion_layout_registration import SimionLayoutPlaceholderRequest,prepare_simion_layout_placeholders
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);session=self.session(root)
            session.result_dir=session.run_dir/'results';session.result_dir.mkdir()
            def build(operation,**kwargs):
                self.assertEqual(operation,'build_layout_placeholders')
                self.assertEqual(kwargs['arguments'][:2],['--nogui','lua'])
                self.assertNotIn('refine',kwargs['arguments'])
                destination=Path(kwargs['arguments'][-1])
                for name in layout_bundle_names(OA_LAYOUT_KIND).values():
                    if name.endswith('.pa0'):(destination/name).write_bytes(b'explicit inert seed fixture')
                (session.log_dir/'operation_0001.stdout.log').write_text('OA_LAYOUT_PLACEHOLDERS=PASS\n',encoding='utf8')
            session.run_process=build
            resources={name:file_record(app.native_resource_path(filename)) for name,filename in
                (('builder','build_oa_layout_placeholders.lua'),('gem','oa_layout_placeholder.gem'))}
            result=app._placeholder_action(session,resources=resources,limits={})
            seed=result['manifest_extra_fields']['products']['layout_seed']
            self.assertEqual(seed['kind'],'geometry_artifact')
            self.assertIs(seed['metadata']['gui_registered'],False)
            self.assertEqual(len(seed['data']),4)
            with self.assertRaises(ValueError):validate_layout_registration(seed,'success')
            policy=root/'policy.json';policy.write_text('{}',encoding='utf8')
            with patch.object(app,'read_stage_policy',return_value=({'limits':{},'artifact_retention':{}},file_record(policy))), \
                    patch.object(app,'run_managed_stage',return_value={}) as owner:
                prepare_simion_layout_placeholders(SimionLayoutPlaceholderRequest(OA_LAYOUT_KIND),context=session.context,
                    artifact_store='store',run_id='explicit-seed',committed_new_bytes=1024)
            self.assertEqual(owner.call_args.kwargs['expected_operation_ids'],('build_layout_placeholders',))
            self.assertEqual(owner.call_args.kwargs['descriptor']['mode'],'simion_layout_placeholder_preparation')

    def test_original_oa_registration_rows_are_only_cold_read_and_never_rewritten(self):
        from msplatform.results.historical_oa_simion_template import read_historical_oa_template
        from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.candidate_fixtures import CandidateFixtures
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);project=root/'project'
            run=CandidateFixtures().registered_template_run(project)
            before={path:path.read_bytes() for path in root.rglob('*') if path.is_file()}
            history=read_historical_oa_template(run,project)
            self.assertEqual(history['registration_run'],run)
            self.assertEqual(before,{path:path.read_bytes() for path in before})
            with self.assertRaises(ValueError):
                read_layout_registration(dict(manifest=file_record(run/'run_manifest.json'),product_id='layout'),expected_layout_kind=OA_LAYOUT_KIND)

    def test_failed_or_incomplete_native_inspection_never_publishes_success(self):
        for fail in (False,True):
            with self.subTest(child_failure=fail),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);request=self.fixture(root);sources=app.source_records(request)
                failure=RuntimeError('actual native child failure') if fail else None
                session=self.session(root,report_text='STATUS=PASS\n',failure=failure)
                with self.assertRaises((RuntimeError,ValueError)) as raised:
                    app._action(session,sources=sources,inspector_source=file_record(app.native_resource_path(
                        'inspect_simion_layout_template.lua')),layout_kind=RF_LAYOUT_KIND,limits={})
                if fail:self.assertIs(raised.exception,failure)
                self.assertFalse((session.run_dir/'summary.json').exists())
                self.assertTrue((session.log_dir/'simion_layout_structure_report.txt').is_file())


def registered_layout_fixture(root,store,*,layout_kind=RF_LAYOUT_KIND):
    """Publish explicitly inert registration bytes, without starting a native process."""
    test = SimionLayoutRegistrationTests()
    request = test.fixture(root,layout_kind)
    sources = app.source_records(request)
    with store.inplace_asset('native_stage','inert-layout-registration') as (_asset_id,asset,_claim,seal):
        (asset/'runs').mkdir()
        session = test.session(asset/'runs',layout_kind=layout_kind)
        result = app._action(session,sources=sources,
            inspector_source=file_record(app.native_resource_path('inspect_simion_layout_template.lua' if layout_kind==RF_LAYOUT_KIND else 'verify_iob_runtime_contract.lua')),layout_kind=layout_kind,limits={})
        config=session.run_dir/'run_config.json'
        config.write_text(json.dumps(dict(schema_version=2,artifact_retention=dict(policy_version=1,
            **{'class':'solver_review'},reason='software-only registration fixture'),
            run_id='20261202_120000__build__simion__layout-fixture',project=result['manifest_extra_fields']['products']['layout']['metadata']['provider_project_id'],mode=app.MODE,inputs={})),encoding='utf8')
        publish_run_manifest(config,'success',output_paths=result['output_paths'],extra_fields=result['manifest_extra_fields'],
            retention_api=lambda: (lambda *args,**kwargs:'required_evidence', *retention_api()[1:]))
        seal()
    reference=dict(manifest=file_record(session.run_dir/'run_manifest.json'),product_id='layout')
    path=root/'layout_reference.json';path.write_text(json.dumps(reference),encoding='utf8')
    return path


if __name__ == '__main__':
    unittest.main()
