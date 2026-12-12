from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.applications.oa_ideal_grid import MODE
from msplatform.adapters.simion.oa_ideal_grid import OPERATIONS
from msplatform.compute.oa_ideal_grid import NativeIdealGridCheckRequest, check_native_ideal_grid
from msplatform.results.oa_two_zone_runtime import read_two_zone_runtime
from msplatform.execution.owner import recover_store_stage


ROOT = Path(__file__).resolve().parents[4]
PROJECT = "single_reflection_oa_tof_mass_analyzer"


def published_runtime_fixture(root: Path, store, *, pending_family=False):
    """Publish small inert PA bytes through the actual current evaluation product writer."""
    from types import SimpleNamespace
    from tests.contracts.test_simion_layout_registration import registered_layout_fixture
    from msplatform.results.simion_layout_registration import read_layout_registration, OA_LAYOUT_KIND, layout_bundle_names
    from msplatform.applications.oa_two_zone_simion import _evaluation_publication
    from msplatform.applications.oa_simion_inputs import prepare_simion_inputs
    from msplatform.inputs.oa_simion_inputs import SimionInputsRequest
    from msplatform.adapters.simion.oa_component_pa import compile_component_pa_plan
    from msplatform.execution.manifest_publication import publish_run_manifest
    from msplatform.execution.retention import retention_api
    root.mkdir(parents=True)
    layout_path = registered_layout_fixture(root / 'layout', store, layout_kind=OA_LAYOUT_KIND)
    layout = read_layout_registration(json.loads(layout_path.read_text()), expected_layout_kind=OA_LAYOUT_KIND)
    with store.inplace_asset('native_stage', 'inert-current-oa-runtime') as (_asset_id, asset, _claim, seal):
        run = asset/'runs/20261202_120000__test__python__current-runtime'
        inputs, native, results = run/'inputs', run/'simion', run/'results'
        for path in (inputs,native,results):path.mkdir(parents=True,exist_ok=True)
        resolved = json.loads((ROOT/'src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json').read_text(encoding='utf-8-sig'))
        baseline = inputs/'baseline.json'
        shutil.copyfile(ROOT/'src/msplatform/components/single_reflection_oa_tof/config/baseline.json',baseline)
        resolved['inputs']['baseline_sha256'] = file_record(baseline)['sha256']
        contract = inputs/'resolved_contract.json';contract.write_text(json.dumps(resolved),encoding='utf8')
        plan = compile_component_pa_plan(resolved, repository_root=ROOT, simion_exe=Path(sys.executable))
        plan_path=inputs/'component_pa_plan.json';plan_path.write_text(json.dumps(plan),encoding='utf8')
        source=inputs/'source_N100.ion';source.write_text('0,524,1,0,0,0,0,0,5,1,0\n'*100,encoding='ascii')
        validation=inputs/'source_validation.json';validation.write_text(json.dumps(dict(seed=17,particle_count=100,source_sha256=file_record(source)['sha256'])),encoding='utf8')
        template=inputs/'template';template.mkdir()
        for key,name in layout_bundle_names(OA_LAYOUT_KIND).items():shutil.copyfile(layout.data_path(key),template/name)
        registration=template/'registration_manifest.json';shutil.copyfile(layout.manifest_location,registration)
        generated=prepare_simion_inputs(SimionInputsRequest(resolved,inputs/'prepared',17))
        for path in generated.values():shutil.copyfile(path,native/path.name)
        (native/'oatof_ideal_grounded.con').write_bytes(b'INERT private CON')
        iob=native/'oatof_ideal_grounded.iob';iob.write_bytes(b'INERT private four-slot IOB')
        components=[]
        for row in plan['components']:
            stem=row['stem']
            for suffix in ['.pa#',*('.pa'+str(index) for index in range(len(row['response_ids'])+1))]:
                (native/(stem+suffix)).write_bytes(('INERT private PA '+stem+suffix).encode())
            if not row['cacheable']:(native/(stem+'.pa-surf')).write_bytes(b'INERT fractional surface')
            components.append(dict(role=row['role'],controller_path=str(native/(stem+'.pa0'))))
        receipt=native/'simion_runtime_receipt.json'
        receipt.write_text(json.dumps(dict(schema_version=1,role='oatof_simion_private_runtime',status='verified',
            run_id=run.name,context_sha256='software-fixture',output_directory=str(native),
            component_plan_sha256=file_record(plan_path)['sha256'],simion_executable_sha256=file_record(Path(sys.executable))['sha256'],
            components=components,files=[file_record(path) for path in native.iterdir() if '.pa' in path.name],
            published_native_members_opened=False,canonical_iob_verified=True,execution_alias_removed=True,
            source_ion=file_record(source),source_ion_reused=True,iob=file_record(iob))),encoding='utf8')
        build_receipt = None
        if pending_family:
            from msplatform.applications import pa_family_store
            from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
            from msplatform.adapters.simion.standalone_pa_response_set import validate_standalone_pa_response_set
            from msplatform.io.file_identity import file_sha256
            component = next(row for row in plan['components'] if row['cacheable'])
            identity, names = component['identity'], component['expected_files']
            stem=component['stem']; exporter=results/'inert_export.lua'; exporter.write_text('-- INERT exporter',encoding='utf8')
            recipe={'schema_version':2,'source_location':'build_scratch','receipt_name':stem+'.standalone_responses.json',
                'exporter_path':str(exporter),'exports':[{'response_id':index,'source_name':f'{stem}.pa{index}',
                    'standalone_name':f'{stem}.response{index}.pa'} for index in component['response_ids']]}
            state = pa_family_store.advance_store_pa_family_transaction(store, identity, names,response_receipt=recipe)
            for name in names:
                if name == recipe['receipt_name']: continue
                (state.build_directory / name).write_bytes(('INERT ' + name).encode())
            for entry in recipe['exports']:
                (state.scratch_directory/entry['source_name']).write_bytes(('INERT '+entry['source_name']).encode())
            state = pa_family_store.advance_store_pa_family_transaction(store, identity, names)
            verifier, log = results/'inert_verifier.lua', results/'inert_verifier.log'
            verifier.write_text('-- INERT fixture', encoding='utf8'); log.write_text('INERT fixture', encoding='utf8')
            evidence = {'schema_version':1, 'role':'simion_pa_family_verification', 'status':'pass',
                'cache_key':canonical_pa_family_cache_key(identity), 'inventory_sha256':state.inventory_sha256,
                'solver_release':'SIMION 2020', 'verifier_path':str(verifier), 'verifier_sha256':file_sha256(verifier),
                'verification_output_path':str(log), 'verification_output_sha256':file_sha256(log)}
            ready = pa_family_store.advance_store_pa_family_transaction(store, identity, names, verification_evidence=evidence)
            family = json.loads((ready.generation_directory/'cache_manifest.json').read_text(encoding='utf8'))
            responses = validate_standalone_pa_response_set(ready.generation_directory,family,recipe['receipt_name'],
                expected_response_ids=component['response_ids'],verify_payload=False)
            original = json.loads(receipt.read_text(encoding='utf8'))
            row = next(item for item in original['components'] if item['role'] == component['role'])
            row.update(source='private_pending_standalone_responses', asset=dict(cache_key=ready.cache_key,
                generation_sha256=ready.generation_sha256, generation_directory=None,
                response_ids=component['response_ids'],source_raw=next(item for item in family['files'] if item['name']==stem+'.pa#'),
                source_responses=[dict(response_id=item.response_id,name=item.name,bytes=item.bytes,sha256=item.sha256) for item in responses]))
            build_receipt = native/'simion_runtime_build_receipt.json'
            build_receipt.write_text(json.dumps(original), encoding='utf8')
            row['source'] = 'published_standalone_responses'
            row['asset']['generation_directory'] = str(ready.generation_directory)
            original['source_build_receipt'] = file_record(build_receipt, 'required_evidence')
            receipt.write_text(json.dumps(original), encoding='utf8')
        named=dict(source=source,source_validation=validation,resolved_contract=contract,baseline=baseline,
            template_iob=template/'oa_layout.iob',template_con=template/'oa_layout.con',template_registration=registration,
            component_pa_plan=plan_path,native_iob=iob,native_runtime_receipt=receipt)
        for key,name in [('implementation','implementation.json'),('runtime_structure_report','canonical_iob_verification.txt'),
                ('build_summary','stage_summary.json'),('build_completion','build_completion.json'),
                ('flight_completion','flight_completion.json'),('particles','particles.csv'),('diagnostics','diagnostics.json'),('transport_summary','transport_summary.json')]:
            path=results/name;path.write_text('{}',encoding='utf8');named[key]=path
        session=SimpleNamespace(declare_file=lambda path,role:path,canonical_path=lambda path:path.resolve())
        publication=_evaluation_publication(session,named)
        config=run/'run_config.json';config.write_text(json.dumps(dict(schema_version=2,run_id=run.name,
            project=PROJECT,mode='oa_two_zone_simion',inputs={},artifact_retention=dict(policy_version=1,
                **{'class':'solver_review'},reason='explicitly inert runtime fixture'))),encoding='utf8')
        publish_run_manifest(config,'success',output_paths=[path for path in run.rglob('*') if path.is_file()],
            extra_fields=publication['manifest_extra_fields'],
            retention_api=lambda:(lambda path,*args,**kwargs:'solver_native_binary' if Path(path).name=='oatof_ideal_grounded.iob' else 'required_evidence',*retention_api()[1:]))
        seal()
    return dict(manifest=file_record(run/'run_manifest.json'),product_id='evaluation')


class ParameterizedGeometrySmokeStoreTests(unittest.TestCase):
    def test_current_runtime_reader_closes_all_native_and_gui_members(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            reference=published_runtime_fixture(root/'source',store)
            source=read_two_zone_runtime(reference)
            self.assertEqual(len(source.template_files),6)
            self.assertEqual(set(source.text_files), {'oatof_resolved.lua','oatof_ideal_grounded.lua',
                'oatof_ideal_grounded.fly2','oatof_ideal_grounded.con'})
            for name in ('accelerator.pa#','reflectron.pa#','flight_tube_ground.pa0','detector_ground.pa0'):
                self.assertIn(name,source.runtime_files)
            raw=Path(source.runtime_files['reflectron.pa1']['path'])
            original=raw.read_bytes();raw.write_bytes(b'changed runtime response')
            with self.assertRaises((ValueError,AssertionError,FileNotFoundError)):
                read_two_zone_runtime(reference)
            raw.write_bytes(original)
            raw.unlink()
            with self.assertRaises((ValueError,AssertionError,FileNotFoundError)):
                read_two_zone_runtime(reference)

    def test_publication_receipt_requires_manifest_bound_build_and_ready_family(self):
        import copy
        from types import SimpleNamespace
        from contextlib import ExitStack
        from functools import partial
        from msplatform.applications.pa_family_store import validate_ready_pa_publication
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); store = ArtifactStore(root/'store')
            reference = published_runtime_fixture(root/'source', store, pending_family=True)
            # Use public catalog lookup and sealed claims, not Store SQL.
            reader = SimpleNamespace(root=store.root, claim_with_records=store.claim_with_records,
                                     asset_id_at_path=store.asset_id_at_path)
            with self.assertRaisesRegex(ValueError, 'verified ready owner'):
                read_two_zone_runtime(reference)
            with ExitStack() as held:
                source = read_two_zone_runtime(reference,
                    ready_family_validator=partial(validate_ready_pa_publication, reader, held))
                original = Path(source.receipt['source_build_receipt']['path'])
                self.assertEqual(self.store_value(store, source.receipt), 'ready')
                before = next(item for item in json.loads(original.read_text())['components']
                              if item.get('source') == 'private_pending_standalone_responses')
                after = next(item for item in source.receipt['components'] if item['role'] == before['role'])
                component = next(item for item in source.component_plan['components'] if item['role'] == before['role'])
                mutations = []
                missing = copy.deepcopy(after); missing['asset']['source_responses'].pop(); mutations.append(missing)
                duplicate = copy.deepcopy(after); duplicate['asset']['source_responses'][0] = duplicate['asset']['source_responses'][-1]; mutations.append(duplicate)
                wrong_raw = copy.deepcopy(after); wrong_raw['asset']['source_raw']['name'] = 'wrong.pa#'; mutations.append(wrong_raw)
                wrong_role = copy.deepcopy(after); wrong_role['role'] = 'wrong'; mutations.append(wrong_role)
                for changed in mutations:
                    with ExitStack() as negative, self.assertRaises(ValueError):
                        validate_ready_pa_publication(reader, negative, before, changed, component)
                other = ArtifactStore(root/'other-store')
                with ExitStack() as negative, self.assertRaises(ValueError):
                    validate_ready_pa_publication(other, negative, before, after, component)
            original.write_text('{}', encoding='utf8')
            with ExitStack() as held, self.assertRaises((ValueError, AssertionError)):
                read_two_zone_runtime(reference,
                    ready_family_validator=partial(validate_ready_pa_publication, reader, held))

    @staticmethod
    def store_value(store, receipt):
        row = next(item for item in receipt['components'] if item.get('source') == 'published_standalone_responses')
        asset_path = Path(row['asset']['generation_directory']).parent.relative_to(store.root)
        return store.asset_status(store.asset_id_at_path(asset_path))['state']

    def test_current_check_rejects_different_executable_before_store_stage(self):
        from dataclasses import replace
        from msplatform.applications import oa_ideal_grid as application
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);reference,store,context=self.fixture(root)
            other=root/'different-simion.exe';other.write_bytes(b'INERT other executable identity')
            with mock.patch.object(application,'run_managed_stage') as stage:
                with self.assertRaisesRegex(ValueError,'executable differs'):
                    check_native_ideal_grid(context=replace(context,tools={'simion':other}),artifact_store=store,
                        **self.arguments(reference,'20261202_120000__test__python__wrong-tool'))
                stage.assert_not_called()
            with store._db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM run_execution').fetchone()[0],0)

    def test_direct_native_action_preserves_real_family_checks_and_crossing_parser(self):
        from types import SimpleNamespace
        from msplatform.applications import oa_ideal_grid as application
        from msplatform.adapters.simion.pa_family_validation import validate_family
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);store=ArtifactStore(root/'store')
            reference=published_runtime_fixture(root/'source',store)
            source=read_two_zone_runtime(reference)
            run=root/'direct-action'
            for name in ('inputs','logs','results'):(run/name).mkdir(parents=True,exist_ok=True)
            config=run/'run_config.json';config.write_text('{"inputs":{}}',encoding='utf8')
            session=SimpleNamespace(run_dir=run,artifact_run_dir=run,input_dir=run/'inputs',
                log_dir=run/'logs',result_dir=run/'results',run_config=config,file_roles={},
                context=SimpleNamespace(python_executable=Path(sys.executable)))
            session.declare_file=lambda path,role: (session.file_roles.__setitem__(str(path.resolve()),role) or path)
            session.add_input=lambda name,record:None
            observed=[]
            def operation(name,**kwargs):
                from msplatform.io.manifest_records import verify_record
                for record in kwargs['immutable_input_records']:verify_record('direct-operation',record)
                observed.append(name)
                output=run/'simion';output.mkdir(exist_ok=True)
                text=''
                if name.endswith('_build') and name != 'iob_build':
                    stem=name.removesuffix('_build')
                    count=(4+source.contract['rings']['accelerator_count'] if stem=='accelerator' else
                           4+source.contract['rings']['stage1_count']+source.contract['rings']['stage2_count'])
                    for suffix in ['.pa#',*('.pa'+str(index) for index in range(count+1))]:
                        (output/(stem+suffix)).write_bytes(b'INERT operation PA')
                    text='BUILD_TIMING: stage=gem2pa event=complete utc=2026-12-02T00:00:00Z wall_seconds=1\n'
                elif name.endswith('_family_validation'):
                    validate_family(Path(kwargs['arguments'][-3]),kwargs['arguments'][-2],int(kwargs['arguments'][-1]))
                elif name=='raw_pa_audit':Path(kwargs['arguments'][5]).write_text('{"status":"pass"}',encoding='utf8')
                elif name=='iob_build':(output/'native_ideal_grid_smoke.iob').write_bytes(b'INERT re-bound IOB')
                elif name=='single_particle_fly':
                    text='\n'.join('TRACE: native_grid_crossing grid='+key.replace(':',' direction=')
                        for key in ('grid1:forward','grid2:forward','entgrid:forward','entgrid:return','midgrid:forward','midgrid:return'))
                    text+='\nTRACE: detector_hit_entity ion=1 instance=4\n'
                index=OPERATIONS.index(name)+1
                (session.log_dir/f'operation_{index:04d}.stdout.log').write_text(text,encoding='utf8')
                (session.log_dir/f'operation_{index:04d}.stderr.log').write_text('',encoding='utf8')
            session.run_process=operation
            result=application._action(session,source=source,simion_executable=Path(sys.executable),limits={})
            self.assertEqual(observed,list(OPERATIONS))
            self.assertEqual(result['summary']['source_evaluation'],reference)
            self.assertEqual(result['summary']['status'],'success')
            for name in ('flight_tube_ground.pa0','detector_ground.pa0'):
                self.assertEqual((run/'simion'/name).read_bytes(),Path(source.runtime_files[name]['path']).read_bytes())

    def fixture(self, root: Path):
        store = ArtifactStore(root / 'store')
        reference = published_runtime_fixture(root / 'current_source', store)
        limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 500_000_000,
            "process_tree_working_set_bytes": 2_000_000_000,
            "minimum_system_available_memory_bytes": 100_000_000,
            "compact_final_retained_bytes": 100_000_000, "automatic_retry_count": 0}
        policy = root / "stage.json"
        policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
            "stages": {MODE: {"limits": limits, "artifact_retention": {"policy_version": 1,
                "class": "compact", "reason": None}}}}), encoding="utf-8")
        context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={"simion":Path(sys.executable)},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        return reference, store, context

    def arguments(self, reference, run_id: str):
        return dict(request=NativeIdealGridCheckRequest(reference), run_id=run_id,
                    committed_new_bytes=100_000_000)

    def transport(self, observed):
        original = RunSession.run_process
        def invoke(session, operation, **kwargs):
            observed.append((operation, list(kwargs["arguments"])))
            output = session.run_dir / "simion"
            output.mkdir(parents=True, exist_ok=True)
            script = "print('INERT_OPERATION=PASS')"
            if operation in {"accelerator_build", "reflectron_build"}:
                stem = operation.removesuffix("_build")
                (output / (stem + ".pa#")).write_bytes(b"INERT RAW PA")
                (output / (stem + ".pa0")).write_bytes(b"INERT CONTROLLER")
                script = "print('BUILD_TIMING: stage=gem2pa event=complete utc=2026-11-29T00:00:00Z wall_seconds=1')"
            elif operation == "raw_pa_audit":
                Path(kwargs["arguments"][5]).write_text('{"status":"pass"}\n', encoding="utf-8")
            elif operation == "iob_build":
                (output / "native_ideal_grid_smoke.iob").write_bytes(b"INERT IOB")
            elif operation == "single_particle_fly":
                lines = [
                    "TRACE: native_grid_crossing grid=grid1 direction=forward",
                    "TRACE: native_grid_crossing grid=grid2 direction=forward",
                    "TRACE: native_grid_crossing grid=entgrid direction=forward",
                    "TRACE: native_grid_crossing grid=entgrid direction=return",
                    "TRACE: native_grid_crossing grid=midgrid direction=forward",
                    "TRACE: native_grid_crossing grid=midgrid direction=return",
                    "TRACE: detector_hit_entity ion=1 instance=4",
                ]
                script = "print(" + repr("\n".join(lines)) + ")"
            return original(session, operation, executable=Path(sys.executable), arguments=["-c", script],
                role=kwargs["role"], stage=kwargs["stage"], limits=kwargs["limits"],
                immutable_input_records=kwargs["immutable_input_records"])
        return invoke

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_store_smoke_preserves_operations_receipts_and_parent_bytes(self):
        with tempfile.TemporaryDirectory(prefix="geometry-smoke-store-") as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            before = {Path(row["path"]):Path(row["path"]).read_bytes() for row in read_two_zone_runtime(reference).records.values()}
            observed = []
            with mock.patch.object(RunSession, "run_process", self.transport(observed)):
                result = check_native_ideal_grid(context=context, artifact_store=store,
                    **self.arguments(reference, "20261129_160000__test__simion__geometry-store"))
            self.assertEqual([name for name, _ in observed], list(OPERATIONS))
            run = Path(result["run_directory"])
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "success")
            self.assertTrue(summary["threshold_result_eligible"])
            crossing = json.loads((run / "simion/native_ideal_grid_crossing_receipt.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(crossing["crossings"], {"grid1:forward": 1, "grid2:forward": 1,
                "entgrid:forward": 1, "entgrid:return": 1, "midgrid:forward": 1, "midgrid:return": 1})
            self.assertEqual(store.asset_status(result["store_stage_asset_id"])["state"], "ready")
            store.inspect_run(result["store_run_id"])
            self.assertFalse((run / "simion/accelerator.pa#").exists())
            self.assertTrue((run / "simion/accelerator_builder.log").is_file())
            self.assertTrue((run / "simion/native_ideal_grid_stage_timing_receipt.json").is_file())
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            self.assertFalse((ROOT / "src/msplatform/adapters/simion/resources/run_parameterized_geometry_smoke.ps1").exists())
            verifier = (ROOT / "tools/repository/oatof_verify.ps1").read_text(encoding="utf-8")
            self.assertNotIn("msplatform.workflows.parameterized_geometry_smoke", verifier)
            self.assertNotIn("run_parameterized_geometry_smoke.ps1", verifier)

    def test_tampered_current_input_fails_before_any_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            target = read_two_zone_runtime(reference).source.data_path("native_iob")
            original = target.read_bytes()
            target.write_bytes(b"tampered")
            observed = []
            try:
                with mock.patch.object(RunSession, "run_process", self.transport(observed)), self.assertRaises(Exception):
                    check_native_ideal_grid(context=context, artifact_store=store,
                        **self.arguments(reference, "20261129_160100__test__simion__geometry-tamper"))
            finally:
                target.write_bytes(original)
            self.assertEqual(observed, [])
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 0)

    def test_missing_current_particle_input_fails_without_flight(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            target = read_two_zone_runtime(reference).source.data_path("source")
            original = target.read_bytes()
            target.unlink()
            observed = []
            try:
                # The sealed Store must reject incomplete input before acquiring a writer.
                with mock.patch.object(RunSession, "run_process", self.transport(observed)), \
                        self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                    check_native_ideal_grid(context=context, artifact_store=store,
                        **self.arguments(reference, "20261129_160200__test__simion__geometry-missing"))
                self.assertEqual(observed, [])
                with store._db() as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 0)
                self.assertFalse(target.exists())
            finally:
                target.write_bytes(original)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_publication_interruption_recovers_without_replaying_operations(self):
        with tempfile.TemporaryDirectory(prefix="geometry-smoke-recovery-") as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            observed = []
            original_replace = os.replace
            def interrupted(source, destination):
                if Path(source).is_relative_to(store.root / "work") and Path(destination).is_relative_to(store.root / "runs"):
                    raise OSError("GEOMETRY_SMOKE_PUBLICATION_SENTINEL")
                return original_replace(source, destination)
            with mock.patch.object(RunSession, "run_process", self.transport(observed)), \
                    mock.patch("msplatform.storage.store.os.replace", side_effect=interrupted), \
                    self.assertRaisesRegex(OSError, "GEOMETRY_SMOKE_PUBLICATION_SENTINEL"):
                check_native_ideal_grid(context=context, artifact_store=store,
                    **self.arguments(reference, "20261129_160300__test__simion__geometry-recovery"))
            with store._db() as db:
                store_run_id = db.execute("SELECT id FROM run_execution").fetchone()[0]
                asset_id = next(asset_id for asset_id, relative in db.execute("SELECT id,path FROM assets")
                    if any(path.parent.name == '20261129_160300__test__simion__geometry-recovery'
                           for path in (store.root/relative).rglob('summary.json')))
            recovered = recover_store_stage(context, artifact_store=store, project=PROJECT, modes={MODE},
                stage_asset_id=asset_id, store_run_id=store_run_id)
            self.assertTrue(recovered["run_recovered"])
            self.assertFalse(recover_store_stage(context, artifact_store=store, project=PROJECT, modes={MODE},
                stage_asset_id=asset_id, store_run_id=store_run_id)["run_recovered"])
            self.assertEqual([name for name, _ in observed], list(OPERATIONS))
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "ready")


if __name__ == "__main__":
    unittest.main()
