"""Real OA–MR Store composition, failure and publication recovery tests."""
from pathlib import Path
from contextlib import contextmanager
import json
import os
import shutil
import sys
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.applications import oa_mr as application
from msplatform.adapters.simion import oa_mr_transport as transport
from msplatform.compute.api import calculate
from msplatform.inputs.oa_mr import OaMrContinuousFlightRequest
from msplatform.io.manifest_records import file_record
from msplatform.execution.owner import recover_store_stage

PWSH = shutil.which("pwsh")
RUN_ID = "20261128_120000__test__simion__oa-mr-store"


class OaMrControllerExecutableTests(unittest.TestCase):
    def test_configured_simion_executable_reaches_controller_only_via_host_context(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "Non-default SIMION" / "simion.exe"
            request = {"repository_root": str(root)}
            sources = {}
            for name in ("request", "controller", "transport", "wire"):
                path = root / name
                path.write_text(name, encoding="utf-8")
                sources[name + "_record"] = file_record(path, "required_evidence")
            for name, tools in (("configured", {"simion": executable}),
                                ("unconfigured", {}), ("not a tool alias", {"simion_exe": executable})):
                with self.subTest(name=name):
                    context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                        powershell_executable=root / "pwsh", tools=tools, host_state_path=root / "host.sqlite3",
                        policy_path=root / "host-policy.json")
                    directory = root / name
                    directory.mkdir()
                    session = Mock(spec=RunSession)
                    session.context = context
                    session.input_dir = directory
                    session.run_id = RUN_ID
                    session.capacity_session = {}
                    native_work = directory / "native-work"
                    native_work.mkdir()
                    session.native_work_directory.return_value = native_work
                    session.writers_stopped = True

                    def stopped_controller(*args, **kwargs):
                        (native_work / "writers_stopped.json").write_text(json.dumps({
                            "schema_version": 1, "role": "oa_mr_private_writers_stopped",
                            "run_id": RUN_ID, "transport_sha256": "",
                        }), encoding="utf-8")
                        return {"observation": {"exit_code": 1}}

                    session.run_process.side_effect = stopped_controller
                    with (patch.object(transport, "_controller_arguments", return_value=["-DataPath", "science"]),
                          patch.object(application, "declare_stage_payload", return_value=[]),
                          self.assertRaisesRegex(RuntimeError, "scientific controller failed")):
                        application._execute(session, artifact_store=Mock(root=root), request=request,
                                             retention={}, committed_new_bytes=0, **sources)
                    session.run_process.assert_called_once()
                    launch = session.run_process.call_args.kwargs
                    self.assertEqual(launch["executable"], context.powershell_executable)
                    expected = ["-SimionExe", str(executable)] if "simion" in tools else []
                    self.assertEqual(launch["arguments"], ["-NoLogo", "-NoProfile", "-NonInteractive", "-File",
                        sources["controller_record"]["path"], "-RunId", RUN_ID, "-PythonExe",
                        str(context.python_executable), "-RepoRoot", str(root), "-DataPath", "science", *expected])
                    self.assertEqual(context.tools, tools)
                    self.assertEqual(request, {"repository_root": str(root)})
                    session.mark_native_work_writer_uncertain.assert_not_called()

    def test_private_stop_rejects_missing_or_foreign_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            session = Mock(spec=RunSession)
            session.run_id = RUN_ID
            session.writers_stopped = True
            for receipt in (None, {"schema_version": 1, "role": "oa_mr_private_writers_stopped",
                                   "run_id": "other", "transport_sha256": ""}):
                with self.subTest(receipt=receipt):
                    if receipt is not None:
                        (work / "writers_stopped.json").write_text(json.dumps(receipt), encoding="utf-8")
                    with self.assertRaises((FileNotFoundError, ValueError)):
                        application._confirm_private_stop(session, work, None)
                    session.mark_native_work_writer_uncertain.assert_called_once_with(True)
                    session.mark_native_work_writer_uncertain.reset_mock()


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows PowerShell 7 required")
class OaMrStoreExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="oa-mr-store-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert executable identity; never launched")
        self.context = ExecutionContext(workspace=self.root / "workspace",
            python_executable=Path(sys.executable), powershell_executable=Path(PWSH),
            tools={"simion": simion}, host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            execution_root=self.root / "aliases")
        self.script = self.root / "inert_oa_mr_controller.ps1"
        self.script.write_text(r"""param($RunId,$PythonExe,$RepoRoot,[string]$PrivateScalarTransportSha256='')
$ErrorActionPreference='Stop'
$run=$env:MASS_SPECTROMETRY_RUN_DIRECTORY
if((Split-Path -Leaf $run)-cne$RunId){throw 'run identity differs'}
if($env:MASS_SPECTROMETRY_OA_MR_CAPACITY_JSON-notmatch'active'){throw 'Store capacity missing'}
$result=Join-Path $run 'results/science.json'
[IO.File]::WriteAllText($result,'{"role":"inert_science","run_id":"'+$RunId+'"}')
$role=if($env:INERT_FAILURE){'mrtof_finite_3d_two_prism_voltage_trial'}else{'mrtof_finite_3d_two_prism_voltage_trial'}
$summary=@{schema_version=1;role=$role;status=$(if($env:INERT_FAILURE){'failed'}else{'success'});execution_status=$(if($env:INERT_FAILURE){'failed'}else{'completed'});scientific_result='not_evaluated'}
[IO.File]::WriteAllText((Join-Path $run 'summary.json'),($summary|ConvertTo-Json -Depth 20 -Compress))
$work=(Get-Location).ProviderPath
if($work -ne $env:MASS_SPECTROMETRY_OA_MR_PRIVATE_WORK){throw 'private work directory differs'}
$stopped=@{schema_version=1;role='oa_mr_private_writers_stopped';run_id=$RunId;transport_sha256=$PrivateScalarTransportSha256}
[IO.File]::WriteAllText((Join-Path $work 'writers_stopped.json'),($stopped|ConvertTo-Json -Compress))
if($env:INERT_FAILURE){exit 7}
""", encoding="utf-8")
        contract = self.root / "contract.json"
        shutil.copyfile(Path(application.__file__).parents[1] / 'components/multi_reflection_tof/config/mr_physical_model_v2.json', contract)
        self.request_path = self.root / "request.json"
        self.request = dict(run_id=RUN_ID, repository_root=str(self.root / "author"),
            accelerator_component_contract_path=str(self.root / "oa.json"),
            accelerator_geometry_profile_id="closed_two_zone_compact_mr_axial_r3_gap1_4mm",
            mirror_run_path=str(self.root / "mirror"), stripe_run_path=str(self.root / "stripe"),
            accelerator_provider_receipt_path=str(self.root / "provider.json"),
            composition_plan_path=str(self.root / "plan.json"),
            prism1_voltage_v=190.0, prism2_voltage_v=-186.0,
            native_corridor_bank_run_path=str(self.root / "bank"), contract_path=str(contract),
            retain_gui_workbench=False)
        self.request_path.write_text(json.dumps(self.request), encoding="utf-8")
        (self.root / "binding.json").write_text('{"mode": "native_static_pa"}', encoding="utf-8")
        for name in ("mirror", "stripe", "bank"):
            directory = self.root / name
            directory.mkdir(exist_ok=True)
            for filename in ("summary.json", "run_manifest.json"):
                (directory / filename).write_text("{}", encoding="utf-8")
        for name in ("plan.json", "provider-plan.json", "provider-campaign.json"):
            (self.root / name).write_text("{}", encoding="utf-8")
        provider_run = self.root / "provider-run"
        (provider_run / "results").mkdir(parents=True, exist_ok=True)
        (provider_run / "run_manifest.json").write_text("{}", encoding="utf-8")
        provider = provider_run / "results/provider.json"
        provider.write_text(json.dumps(dict(provider_plan=dict(path=str(self.root / "provider-plan.json")),
            resolved_campaign=dict(path=str(self.root / "provider-campaign.json")))), encoding="utf-8")
        self.request["accelerator_provider_receipt_path"] = str(provider)
        (self.root / "bank/results").mkdir()
        (self.root / "bank/results/pa_family_cache_publication.json").write_text(
            json.dumps(dict(generation_directory=str(self.root / "bank"))), encoding="utf-8")
        (self.root / "bank/cache_manifest.json").write_text(json.dumps(dict(files=[
            dict(name="mrtof_analyzer_corridor.pa#", bytes=16)])), encoding="utf-8")
        self.request_path.write_text(json.dumps(self.request), encoding="utf-8")
        family_dir = self.root/'native-family'
        family_dir.mkdir()
        family_members = []
        for index in range(9):
            member = family_dir/f'mrtof_analyzer_corridor.pa{index}'
            member.write_bytes(b'INERT_NOT_PA')
            family_members.append(file_record(member, 'solver_native_binary'))
            member.chmod(stat.S_IREAD)
        self.family_bytes = {Path(row['path']): Path(row['path']).read_bytes() for row in family_members}
        producer = self.root/'producer_manifest.json'; producer.write_text('{}')
        self.request['native_family_manifest'] = file_record(producer, 'required_evidence')
        receipt = self.root/'family_receipt.json'
        receipt.write_text(json.dumps(dict(runtime_receipt=dict(schema_version=1,
            role='mrtof_private_native_corridor_family', status='prepared', cache_key='a'*64,
            generation_sha256='b'*64, response_refine_performed=False, published_native_members_opened=False,
            controller_refine='solutions={0}', controller_path=str(family_dir/'mrtof_analyzer_corridor.pa0')))))
        self.family_binding = dict(producer_manifest=self.request['native_family_manifest'],
            family_receipt=file_record(receipt, 'required_evidence'), directory=str(family_dir),
            controller_path=str(family_dir/'mrtof_analyzer_corridor.pa0'), members=family_members,
            cache_key='a'*64, generation_sha256='b'*64)
        publication = self.root/'bank/results/pa_family_cache_publication.json'
        publication.write_text(json.dumps(dict(generation_directory=str(self.root/'bank'), cache_key='a'*64,
            generation_sha256='b'*64)))
        self.request_path.write_text(json.dumps(self.request), encoding='utf-8')
        self.calls = 0

    def invoke(self, *, failure=False, interrupt_publication=False, tamper_request=False, admit_family=True, admit_accelerator=True):
        real_run = RunSession.run_process
        def inert_process(session, operation_id, **kwargs):
            self.calls += 1
            self.assertEqual(operation_id, "oa_mr")
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("SIMION", "mrtof_flight"))
            arguments = list(kwargs["arguments"])
            self.assertEqual(arguments[:5], ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(self.script)])
            self.assertEqual(arguments[5:11], ["-RunId", RUN_ID, "-PythonExe", str(self.context.python_executable),
                                              "-RepoRoot", self.request["repository_root"]])
            expected = transport._controller_arguments(self.request)
            self.assertEqual(arguments[11:11+len(expected)], expected)
            options = arguments[11 + len(expected):]
            tool_option, tool_path, binding_option, binding_file = options[:4]
            self.assertEqual((tool_option, tool_path), ('-SimionExe', str(self.context.tools['simion'])))
            self.assertEqual(binding_option, '-NativeFamilyBindingPath')
            binding_path = Path(binding_file)
            self.assertEqual(binding_path.resolve(), (session.input_dir/'native_family_binding.json').resolve())
            binding = json.loads(binding_path.read_text())
            self.assertEqual(binding['producer_manifest'], self.request['native_family_manifest'])
            self.assertEqual(binding['members'], self.family_binding['members'])
            self.assertEqual(self.family_bytes, {path: path.read_bytes() for path in self.family_bytes})
            self.assertFalse(any(session.artifact_run_dir.rglob('*.pa0')))
            self.assertNotIn('-NativeRuntimeCheckpoint', arguments)
            if tamper_request:
                self.request_path.write_text(json.dumps(dict(self.request, prism1_voltage_v=191.0)), encoding="utf-8")
            environment = dict(kwargs.get("environment", {}))
            self.assertEqual(environment["MASS_SPECTROMETRY_OA_MR_ARTIFACT_STORE_ROOT"], str(self.store.root))
            self.assertNotIn("MASS_SPECTROMETRY_OA_MR_LEGACY_ARTIFACT_ROOT", environment)
            if failure:
                environment["INERT_FAILURE"] = "1"
            return real_run(session, operation_id, **dict(kwargs, arguments=arguments, environment=environment))
        clear_inherited_host = {name: "" for name in (
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE")}
        patches = [patch.dict(os.environ, clear_inherited_host),
                   patch.object(application, "_controller_path", return_value=self.script),
                   patch.object(RunSession, "run_process", new=inert_process)]
        @contextmanager
        def held_family(store, manifest, **expected):
            self.assertIs(store, self.store)
            self.assertEqual(manifest, self.request['native_family_manifest'])
            self.assertEqual(expected, dict(cache_key='a'*64, generation_sha256='b'*64))
            yield self.family_binding
        if admit_family:
            patches.append(patch('msplatform.applications.mr_native_family.hold_native_family', side_effect=held_family))
        if admit_accelerator:
            patches.append(patch.object(application, '_hold_native_accelerator', return_value=(None, None)))
        if interrupt_publication:
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(self.store.root / "work")
                        and Path(destination).is_relative_to(self.store.root / "runs")):
                    raise OSError("OA_MR_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            patches.append(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
        started = []
        try:
            for apply in patches:
                apply.start()
                started.append(apply)
            return calculate(OaMrContinuousFlightRequest(file_record(self.request_path, "required_evidence")),
                context=self.context, artifact_store=self.store)
        finally:
            for apply in reversed(started):
                apply.stop()

    def test_public_first_native_flight_holds_the_selected_oa_authorities(self):
        from msplatform.applications.oa_mr_runtime import _provider_accelerator_record
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.owner import run_managed_stage

        cache_key, generation = 'a' * 64, 'b' * 64
        family = dict(cache_key=cache_key, generation_sha256=generation)
        checkpoint_relative = 'results/accelerator_runtime_checkpoint.json'
        response = {}

        def publish(mode, run_suffix, action, operations):
            return run_managed_stage(self.context,
                descriptor=dict(project='orthogonal_accelerator', mode=mode, software=['Python 3.11']),
                run_id=f'20261128_12000{run_suffix}__test__python__oa-accelerator',
                artifact_store=self.store, payload={}, committed_new_bytes=32 * 1024**2,
                commitment_inputs=[file_record(self.request_path)],
                retention={'policy_version': 1, 'class': 'solver_review', 'reason': 'inert OA authority'},
                expected_operation_ids=operations, operation_dependencies={}, action=action,
                action_record=file_record(Path(__file__)), completion_api=no_particle_batch_completion_api)

        def payload(path):
            return dict(status='success', summary={}, output_paths=[path],
                required_output_paths=[path], retention_preserve_paths=[], manifest_extra_fields={})

        def build(session):
            records = []
            for i, data in enumerate((b'ORIGINAL', b'RESPONSE')):
                path = session.declare_file(session.input_dir / 'focus_runtime' /
                    f'orthogonal_accelerator_focus.pa{i}', 'solver_native_binary')
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(data)
                record = file_record(path, 'solver_native_binary')
                session.add_input(f'focus_runtime_pa{i}', record)
                records.append(record)
            # Only an inert Python process; this fixture needs the real ready-stage
            # Store/native writer receipt, not an asserted or mocked native proof.
            session.run_process('inert_build', executable=Path(sys.executable),
                arguments=['-c', 'print("inert OA PA fixture")'], role='GATE',
                stage='software_tests', limits=None)
            controller = Path(records[0]['path'])
            checkpoint = session.declare_file(session.artifact_run_dir / checkpoint_relative, 'required_evidence')
            checkpoint.write_text(json.dumps(dict(schema_version=2,
                role='orthogonal_accelerator_shared_runtime_checkpoint', status='prepared', **family,
                directory=str(controller.parent), controller_refine='solutions={0}', response_refine_performed=False,
                published_native_members_opened=False, members=[dict(name=Path(r['path']).name,
                    bytes=r['bytes'], sha256=r['sha256']) for r in records])), encoding='utf-8')
            response['pa'] = Path(records[1]['path'])
            response['checkpoint'] = checkpoint
            response['controller'] = controller
            return payload(checkpoint)

        def handoff(session):
            target = session.declare_file(session.result_dir / 'mrtof_runtime_receipt.json', 'required_evidence')
            checkpoint = file_record(response['checkpoint'])
            controller = response['controller']
            target.write_text(json.dumps(dict(role='orthogonal_accelerator_mrtof_runtime_receipt',
                status='published_standalone_response_bank', pa_family=family,
                standalone_response_bank=dict(generation_directory=str(controller.parent), response_ids=[1],
                    receipt_name='inert.json', published_native_members_opened=False),
                private_runtime_checkpoint=dict(checkpoint={k: checkpoint[k] for k in ('path', 'bytes', 'sha256')},
                    directory=str(controller.parent), controller_path=str(controller), member_count=2))),
                encoding='utf-8')
            response['receipt'] = target
            return payload(target)

        clean_host = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN='',
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID='', MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE='')
        with patch.dict(os.environ, clean_host):
            publish('component_focus_pa_build', 1, build, ('inert_build',))
            publish('component_focus_mr_handoff', 2, handoff, ())
        # The accepted trial has different release/plan bytes, but declares
        # the same PA family. Do not replace its independent authority.
        nominal = Path(self.request['accelerator_provider_receipt_path'])
        nominal.write_text(json.dumps(dict(json.loads(nominal.read_text(encoding='utf-8')),
            pa_family=family, trial_fixture='not the PA provider receipt')), encoding='utf-8')
        entries = []
        for role in ('global_fallback', 'detector'):
            manifest = self.root / f'{role}.json'
            manifest.write_text('{}', encoding='utf-8')
            pa = self.root / f'{role}.pa'
            pa.write_bytes(b'INERT')
            entries.append(dict(role=role, source_manifest_path=str(manifest),
                source_manifest_sha256=file_record(manifest)['sha256'], pa_path=str(pa),
                bytes=pa.stat().st_size, sha256=file_record(pa)['sha256']))
        bundle_path = self.root / 'bundle.json'
        bundle = dict(schema_version=1, role='mrtof_native_system_runtime_bundle', status='prepared',
            pa_copy_performed=False, pa_refine_performed=False, legacy_local_workbench_allowed=False,
            native_bank_identity=dict(cache_key=cache_key.upper(), generation_sha256=generation.upper()),
            components=[entries[0], _provider_accelerator_record(response['receipt']), entries[1]])
        bundle_path.write_text(json.dumps(bundle), encoding='utf-8')
        self.request['native_system_runtime_bundle_path'] = str(bundle_path)
        self.request_path.write_text(json.dumps(self.request), encoding='utf-8')

        # Python retains the producer claim and freezes the small authorities.
        # PA hashing/write exclusion is deferred to the real PowerShell helper;
        # test_oa_mr_runtime_guard_windows exercises that exact native-use boundary.
        transport_arguments = transport._controller_arguments
        def guarded_arguments(value):
            for authority in (response['checkpoint'], response['receipt'], self.request_path):
                before = authority.read_bytes()
                with self.assertRaises(PermissionError):
                    authority.write_bytes(b'TAMPERED')
                self.assertEqual(authority.read_bytes(), before)
            with self.store._db() as db:
                self.assertGreater(db.execute('SELECT COUNT(*) FROM claims').fetchone()[0], 0)
            self.assertEqual(response['pa'].read_bytes(), b'RESPONSE')
            return transport_arguments(value)
        with patch.object(transport, '_controller_arguments', new=guarded_arguments):
            result = self.invoke(admit_accelerator=False)
        self.assertEqual((result['status'], self.calls), ('success', 1))
        self.assertEqual(response['pa'].read_bytes(), b'RESPONSE')
        checkpoint = response['checkpoint']
        checkpoint.chmod(stat.S_IWRITE | stat.S_IREAD)
        original = checkpoint.read_bytes()
        changed = original.replace(b'prepared', b'TAMPERED', 1)
        self.assertEqual(len(changed), len(original))
        self.assertNotEqual(changed, original)
        checkpoint.write_bytes(changed)
        self.request['run_id'] = '20261128_120003__test__simion__oa-mr-tampered'
        self.request_path.write_text(json.dumps(self.request), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'incomplete or modified|SHA-256|checkpoint'):
            self.invoke(admit_accelerator=False)
        self.assertEqual(self.calls, 1)
        self.assertEqual(response['pa'].read_bytes(), b'RESPONSE')

    def test_real_store_success_and_repeat_recovery_without_native_rerun(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["run_id"], RUN_ID)
        self.assertEqual(self.calls, 1)
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        self.assertEqual(len(result["native_stage_asset_ids"]), 1)
        self.assertFalse(recover_store_stage(None, project="instrument_assembly", modes={application.MODE},
            artifact_store=self.store, store_run_id=result["store_run_id"])["run_recovered"])
        self.assertFalse(recover_store_stage(self.context, project="instrument_assembly", modes={application.MODE}, artifact_store=self.store,
            stage_asset_id=result["native_stage_asset_ids"][0])["stage_recovered"])
        self.assertEqual(self.calls, 1)
        with self.assertRaises(Exception):
            self.invoke()
        self.assertEqual(self.calls, 1)

    def test_interrupted_publication_rejects_tamper_then_replays_exact_run_once(self) -> None:
        with self.assertRaisesRegex(OSError, "OA_MR_PUBLICATION_SENTINEL") as caught:
            self.invoke(interrupt_publication=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("OA–MR Store run_id: "))
        status = self.store.run_status(store_id)
        self.assertEqual(status["publication_status"], "publishing")
        work = self.store.root / Path(status["work_path"])
        manifest = work / "run_manifest.json"
        original = manifest.read_bytes()
        try:
            manifest.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "missing or modified"):
                recover_store_stage(None, project="instrument_assembly", modes={application.MODE},
                    artifact_store=self.store, store_run_id=store_id)
        finally:
            manifest.write_bytes(original)
        self.assertTrue(recover_store_stage(None, project="instrument_assembly", modes={application.MODE},
            artifact_store=self.store, store_run_id=store_id)["run_recovered"])
        self.assertFalse(recover_store_stage(None, project="instrument_assembly", modes={application.MODE},
            artifact_store=self.store, store_run_id=store_id)["run_recovered"])
        self.assertEqual(self.calls, 1)

    def test_failed_stage_preserves_identity_and_never_becomes_success(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed|scientific controller failed") as caught:
            self.invoke(failure=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("OA–MR Store run_id: "))
        asset_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("OA–MR native stage asset_id: "))
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            state, reason = database.execute("SELECT state,failure FROM assets WHERE id=?",
                (asset_id,)).fetchone()
        self.assertEqual(state, "failed")
        self.assertTrue("scientific controller failed" in reason or "Observed process failed" in reason)
        self.assertFalse(recover_store_stage(self.context, project="instrument_assembly", modes={application.MODE}, artifact_store=self.store,
            stage_asset_id=asset_id)["stage_recovered"])
        self.assertEqual(self.calls, 1)

    def test_failed_stage_without_manifest_uses_only_registered_control_evidence(self) -> None:
        parent_id, _ = self.store.begin_run()
        with self.store.inplace_asset("native_stage", "failed-without-manifest") as (
                asset_id, path, claim, seal):
            run = path / "runs" / RUN_ID
            run.mkdir(parents=True, exist_ok=True)
            (run / "failure.json").write_text('{"status":"failed"}\n', encoding="utf-8")
            seal(failure_reason="controlled terminal failure without a manifest")
        with self.store._transaction() as database:
            database.execute("INSERT INTO native_bindings VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                ("failed-without-manifest", parent_id, "host-token", "host-state", "host-owner",
                 "host-file", application.OPERATION_ID, None, None, "complete", None))
            database.execute("INSERT INTO native_binding_controls VALUES(?,?,?)",
                ("failed-without-manifest", claim, "claim"))
        result = recover_store_stage(self.context, artifact_store=self.store,
            stage_asset_id=asset_id, project="instrument_assembly", modes={application.MODE})
        self.assertFalse(result["stage_recovered"])
        self.assertEqual(result["stage"]["state"], "failed")
        self.assertFalse((Path(result["stage"]["path"]) / "runs" / RUN_ID / "run_manifest.json").exists())
        self.assertEqual(self.calls, 0)

    def test_nested_request_rejects_a_different_store_before_dispatch(self) -> None:
        from msplatform.execution.owner import standalone_native_store
        parent_store = ArtifactStore(self.root / "parent-store")
        with self.assertRaisesRegex(ValueError, "active parent Store"):
            with standalone_native_store(parent_store, task_key="parent", budget=64 * 1024**2):
                self.invoke()
        self.assertEqual(self.calls, 0)

    def test_missing_request_fields_fail_before_controller(self) -> None:
        del self.request["mirror_run_path"]
        self.request_path.write_text(json.dumps(self.request), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "missing=.*mirror_run_path"):
            self.invoke()
        self.assertEqual(self.calls, 0)

    def test_retired_owner_parameters_are_not_a_compatibility_entry(self) -> None:
        for name in ("CapacityWorkflowSession", "NativeCorridorRuntimeSession", "ResumeFinalization",
                     "legacy_artifact_root", "native_runtime_checkpoint", "geometry_review_run_path"):
            with self.subTest(name=name):
                self.request[name] = {} if name != "ResumeFinalization" else True
                self.request_path.write_text(json.dumps(self.request), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "unknown=.*" + name):
                    self.invoke()
                self.assertEqual(self.calls, 0)
                self.request.pop(name)

    def test_missing_declared_input_fails_before_controller(self) -> None:
        (self.root / "plan.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.invoke()
        self.assertEqual(self.calls, 0)

    def test_request_tamper_after_admission_fails_closed(self) -> None:
        with self.assertRaises(PermissionError):
            self.invoke(tamper_request=True)
        self.assertEqual(self.calls, 1)

    def test_small_scientific_authorities_stay_write_protected(self) -> None:
        from contextlib import ExitStack
        for name in ("mirror", "stripe"):
            directory = self.root / name
            directory.mkdir(exist_ok=True)
            for filename in ("summary.json", "run_manifest.json"):
                (directory / filename).write_text("{}", encoding="utf-8")
        plan = self.root / "provider-plan.json"
        campaign = self.root / "provider-campaign.json"
        provider_run = self.root / "provider-run"
        (provider_run / "results").mkdir(parents=True, exist_ok=True)
        provider = provider_run / "results/provider.json"
        self.request["accelerator_provider_receipt_path"] = str(provider)
        for path in (plan, campaign):
            path.write_text("{}", encoding="utf-8")
        provider.write_text(json.dumps(dict(provider_plan=dict(path=str(plan)),
            resolved_campaign=dict(path=str(campaign)))), encoding="utf-8")
        for name in ("plan.json", "binding.json", "native-system.json", "bunch.json"):
            (self.root / name).write_text("{}", encoding="utf-8")
        (provider_run / "run_manifest.json").write_text("{}", encoding="utf-8")
        states, fly2 = self.root / "states.csv", self.root / "source.fly2"
        states.write_text("id", encoding="utf-8")
        fly2.write_bytes(b"inert")
        (self.root / "bunch.json").write_text(json.dumps(dict(
            state_table=dict(path=str(states)), fly2=dict(path=str(fly2)))), encoding="utf-8")
        self.request.update(native_system_runtime_bundle_path=str(self.root / "native-system.json"),
                            bunch_source_receipt_path=str(self.root / "bunch.json"))
        with ExitStack() as guards:
            application._guard_request_sources(guards, self.request)
            with self.assertRaises(PermissionError):
                plan.write_text("tampered", encoding="utf-8")
            with self.assertRaises(PermissionError):
                (self.root / "mirror/run_manifest.json").write_text("tampered", encoding="utf-8")
        plan.write_text("{}", encoding="utf-8")

    def test_controller_arguments_preserve_science_and_checkpoint_without_capacity_session(self) -> None:
        arguments = transport._controller_arguments(dict(self.request,
            retain_gui_workbench=True,
            inherited_host_resource_lease={"token": "parent", "inherited": True}))
        self.assertNotIn('-NativeRuntimeCheckpoint', arguments)
        self.assertNotIn('-NativeFamilyBindingPath', arguments)
        self.assertNotIn(str(self.request['native_family_manifest']), arguments)
        self.assertIn("-RetainGuiWorkbench", arguments)
        self.assertIn("-InheritedHostResourceLeaseJson", arguments)
        self.assertNotIn("CapacityWorkflowSession", arguments)
        self.assertNotIn("NativeCorridorRuntimeSession", arguments)

    def test_explicit_native_family_and_static_exclusion_fail_before_dispatch(self):
        original = dict(self.request)
        self.request.pop('native_family_manifest')
        self.request_path.write_text(json.dumps(self.request))
        with self.assertRaisesRegex(ValueError, 'explicit native_family_manifest'):
            self.invoke()
        self.request = dict(original, field_binding_path=str(self.root/'binding.json'))
        self.request_path.write_text(json.dumps(self.request))
        with self.assertRaisesRegex(ValueError, 'Static field binding'):
            self.invoke()
        self.request = original
        self.request_path.write_text(json.dumps(self.request))
        with self.assertRaisesRegex(ValueError, 'selected Store'):
            self.invoke(admit_family=False)
        self.assertEqual(self.calls, 0)

    def test_native_binding_and_execution_alias_refuse_wrong_member_or_target(self):
        source = application._controller_path().read_text(encoding='utf-8-sig')
        admission = source[source.index('  if($nativeFamilyBinding.cache_key'):source.index('  # Resolve the manifest-only system bundle')]
        alias = source[source.index('    $nativeFamilyExecutionAlias=New-RunExecutionAlias'):source.index('    $nativeRuntimeReceiptPath=', source.index('    $nativeFamilyExecutionAlias=New-RunExecutionAlias'))]
        runner = self.root/'binding_check.ps1'
        runner.write_text(r"""
param($Support,$Binding,$Aliases,$AliasTarget)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. $Support
$env:MASS_SPECTROMETRY_EXECUTION_ROOT=$Aliases
$nativeFamilyBinding=Get-Content -LiteralPath $Binding -Raw|ConvertFrom-Json -Depth 60
$nativeBankKey='"""+'a'*64+"'\n$nativeBankCache=@{generation_sha256='"+'b'*64+"'}\n"+r"""
function New-RunExecutionAlias {param($TargetDirectory) New-ManagedExecutionAlias -TargetDirectory $AliasTarget -ExecutionRoot $Aliases}
try {
"""+admission+alias+r"""
 'BINDING_AND_ALIAS=PASS'
} finally {
 if($null-ne(Get-Variable nativeFamilyExecutionAlias -ErrorAction SilentlyContinue)){
  Remove-ManagedExecutionAlias -ExecutionAlias $nativeFamilyExecutionAlias.execution_alias -TargetDirectory $AliasTarget
 }
}
""", encoding='utf-8')
        support = Path(application.__file__).parents[1]/'execution/resources/run_artifact_support.ps1'
        binding = dict(self.family_binding, runtime_receipt=json.loads((self.root/'family_receipt.json').read_text())['runtime_receipt'])
        other = self.root/'other-family'; other.mkdir()
        for name, changes, target, accepted in (
                ('valid', {}, binding['directory'], True),
                ('truncated', dict(members=binding['members'][:-1]), binding['directory'], False),
                ('bytes', dict(members=[dict(binding['members'][0], bytes=1), *binding['members'][1:]]), binding['directory'], False),
                ('member-alias', dict(members=[dict(binding['members'][0], path=str(other/'mrtof_analyzer_corridor.pa0')), *binding['members'][1:]]), binding['directory'], False),
                ('wrong-alias-target', {}, str(other), False)):
            with self.subTest(name=name):
                path = self.root/'check-binding.json';path.write_text(json.dumps(dict(binding, **changes)))
                result = subprocess.run([PWSH, '-NoProfile', '-File', str(runner), str(support), str(path),
                    str(self.root/'native-aliases'), target], cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
                diagnostic = result.stdout + result.stderr
                self.assertEqual(result.returncode == 0, accepted, diagnostic)
                expected = {
                    'valid': 'BINDING_AND_ALIAS=PASS',
                    'truncated': 'Admitted native family inventory differs',
                    'bytes': 'Admitted native family member seal differs',
                    'member-alias': 'Native family member escapes its admitted directory',
                    'wrong-alias-target': 'Native family execution alias targets another owner',
                }[name]
                self.assertIn(expected, diagnostic)
                self.assertEqual(self.family_bytes, {path: path.read_bytes() for path in self.family_bytes})

    def test_continuation_keeps_exact_frozen_family_for_noop_or_reflight(self):
        from contextlib import ExitStack
        parent = self.root/'predecessor'; (parent/'inputs').mkdir(parents=True)
        binding_path = parent/'inputs/native_family_binding.json'
        binding_path.write_text(json.dumps(self.family_binding))
        predecessor = parent/'run_manifest.json'
        predecessor.write_text(json.dumps(dict(inputs=dict(native_family_binding=file_record(binding_path, 'required_evidence')))))
        with patch.object(application, 'guard_current_continuation'):
            with ExitStack() as held:
                application._guard_continuation(held, parent, artifact_store=self.store, native_family_manifest=self.request['native_family_manifest'])
                with self.assertRaises(PermissionError): binding_path.write_text('{}')
            for broken in (dict(self.request['native_family_manifest'], sha256='0'*64),
                    dict(self.request['native_family_manifest'], path=str(self.root/'other-producer.json'))):
                with ExitStack() as held, self.assertRaisesRegex(ValueError, 'exact native family producer'):
                    application._guard_continuation(held, parent, artifact_store=self.store, native_family_manifest=broken)
            original = binding_path.read_bytes();binding_path.write_bytes(original+b' ')
            with ExitStack() as held, self.assertRaises(ValueError):
                application._guard_continuation(held, parent, artifact_store=self.store, native_family_manifest=self.request['native_family_manifest'])

    def test_common_recovery_requires_exact_identity(self) -> None:
        for options in ({"store_run_id": ""}, {"stage_asset_id": ""}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "exact"):
                recover_store_stage(self.context, artifact_store=self.store,
                    project="instrument_assembly", modes={application.MODE}, **options)


if __name__ == "__main__":
    unittest.main()
