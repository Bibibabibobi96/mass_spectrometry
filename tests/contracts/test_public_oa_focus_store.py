"""One public OA focus Store chain; vendor leaves are inert, not SIMION evidence."""
import copy
from contextlib import nullcontext
import hashlib
import json
import os
from dataclasses import replace
from functools import partial
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.tracing_author import read_trace_author
from msplatform.compute.trace_input import calculate_trace_input
from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input


class PublicOaFocusStoreTests(unittest.TestCase):
    def test_focus_submission_keeps_typed_owner_and_worker_status(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from msplatform import cli
        from msplatform.applications.oa_focus_submission import _main
        from msplatform.execution.context import execution_context_from_record
        from msplatform.compute import oa_focus as public_types
        from msplatform.inputs import oa_focus_request as input_types

        routes = (
            ("oa-focus-controller", "oa_focus_controller.build_focus_controller", "FocusControllerRequest",
             {"campaign": {"sha256": "campaign"}, "mesh_mm_per_gu": [1, 2, 3]}, None),
            ("oa-focus-flight", "oa_focus_flight.fly_focus", "FocusFlightRequest", {}, None),
            ("oa-focus-adjustment", "oa_focus_adjustment.adjust_focus", "FocusAdjustmentRequest",
             {"initial_flight_manifest": {"sha256": "initial"}}, "trial_run_prefix"),
            ("oa-focus-field-contrast", "oa_focus_field_contrast.contrast_focus_fields", "FocusFieldContrastRequest",
             {"native_flight_manifest": {"sha256": "native"}}, "contrast_run_prefix"),
            ("oa-focus-mr-handoff", "oa_focus_handoff.publish_focus_handoff", "FocusMrHandoffRequest",
             {"accepted_flight_manifest": {"sha256": "accepted"}}, None),
        )
        temporary = tempfile.TemporaryDirectory(prefix="oa-focus-submit-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        request_path, store_path, host_path, output = (
            root / name for name in ("frozen request.json", "store root", "frozen host.json", "result file.json")
        )
        host_path.write_text(json.dumps({key: str(root / key) for key in
            ("workspace", "python_executable", "powershell_executable", "host_state_path", "policy_path")}),
            encoding="utf-8")
        expected_context = execution_context_from_record(host_path)
        for command, owner, name, inputs, prefix in routes:
            with self.subTest(command=command):
                request_type = getattr(input_types, name)
                if name != "FocusFlightRequest":
                    self.assertIs(getattr(public_types, name), request_type)
                record = {} if name == "FocusControllerRequest" else {
                    "pa_build_manifest": {"sha256": "bank"}, "runtime_controller": "held runtime.pa0",
                    "campaign": {"sha256": "campaign"}, "release_spec": {"sha256": "release"},
                }
                record.update(inputs)
                request_path.write_text(json.dumps(record), encoding="utf-8")
                expected_inputs = dict(record)
                if "runtime_controller" in expected_inputs:
                    expected_inputs["runtime_controller"] = Path(expected_inputs["runtime_controller"])
                if "mesh_mm_per_gu" in expected_inputs:
                    expected_inputs["mesh_mm_per_gu"] = tuple(expected_inputs["mesh_mm_per_gu"])
                keys = {prefix: "condition prefix"} if prefix else {}
                argv = [command, str(request_path), str(store_path), str(host_path), "child-id", str(output)]
                public = [command, "--request", str(request_path), "--artifact-root", str(store_path),
                          "--host-context", str(host_path), "--run-id", "child-id", "--output", str(output)]
                if prefix:
                    argv += [keys[prefix]]
                    public += ["--" + prefix.replace("_", "-"), keys[prefix]]
                with patch("msplatform.applications." + owner) as stage:
                    for status, code in (("success", 0), ("failed", 1), ("interrupted", 1), ("cancelled", 1),
                                         ("unknown", 2)):
                        payload = {"status": status, "manifest": {"path": "结果.json"}}
                        stage.return_value = payload
                        for entry in (_main, cli.main):
                            stage.reset_mock()
                            with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                                try:
                                    actual = entry(argv if entry is _main else public)
                                except SystemExit as error:
                                    actual = error.code
                            self.assertEqual(actual, code, err.getvalue())
                            self.assertEqual(json.loads(out.getvalue()), payload)
                            if code == 2:
                                self.assertIn("unsupported execution status", err.getvalue())
                            stage.assert_called_once()
                            actual_store = stage.call_args.kwargs["artifact_store"]
                            self.assertEqual(actual_store.root, store_path.resolve())
                            stage.assert_called_once_with(request_type(**expected_inputs), context=expected_context,
                                                          artifact_store=actual_store, run_id="child-id", **keys)
                            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), payload)
                    stage.side_effect = ValueError("foreign Store source")
                    output.unlink()
                    with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                        self.assertEqual(_main(argv), 2)
                    self.assertEqual(out.getvalue(), "")
                    self.assertIn("foreign Store source", err.getvalue())
                    self.assertFalse(output.exists())

    def test_inert_geometry_uses_selected_run_outputs_and_private_work(self):
        import subprocess
        from msplatform.adapters.simion.geometry_plan import plan_geometry_build
        from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
        from msplatform.adapters.simion.prepared_model import model_geometry
        from msplatform.adapters.simion.resources import STRUCTURAL_SEEDS
        from msplatform.adapters.simion.surface_wire import close_surface_capture
        from msplatform.applications.oa_focus_model import build_focus_model
        from msplatform.io.manifest_records import file_record
        from msplatform.io.simion_surface_samples import read_surface_samples
        from tests.contracts.test_support.oa_focus_inert import run_leaf

        root = Path(__file__).resolve().parents[2] / 'src/msplatform/components/orthogonal_accelerator'
        campaign = root / 'config/two_zone_component_focus_campaign.json'
        contract = root / 'component_contract.json'
        author, document = (json.loads(path.read_text(encoding='utf-8')) for path in (campaign, contract))
        model = build_focus_model(author, component_contract=document, campaign_record=file_record(campaign),
            contract_record=file_record(contract), geometry_profile=document['geometry_profiles'][author['geometry_profile_id']],
            mesh_mm_per_gu=[.25, .25, .1], clock=dict(clock_epoch_id='focus_test', authority_sha256='A'*64,
                                                      phase_reference_instrument_time_us=0.))['model']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run, scratch = root/'governed run', root/'private work'
            run.mkdir()
            scratch.mkdir()
            size, sha = STRUCTURAL_SEEDS[1]
            plan = plan_geometry_build(model_geometry(model), run_directory=run,
                seed_record=dict(path=str(root/'seed.iob'), bytes=size, sha256=sha),
                native_path_resource=root/'paths.lua')
            operation = next(row for row in plan.operations if row['operation_id']=='geometry_oa')
            raw, canonical, state = map(Path, operation['outputs'])
            args = operation['arguments']
            spec = Path(args[-1])
            wire = scratch/"selected wire's path.csv"
            for path in (raw, canonical, spec):
                path.parent.mkdir(parents=True, exist_ok=True)
            spec.write_text(bind_native_wire_paths(plan.materializations[str(spec)], {canonical: wire},
                                                  field='surface_witnesses'), encoding='utf-8')

            def inert_child(_context, **request):
                self.assertEqual(request['run_directory'], run)
                self.assertEqual(request['working_directory'], scratch)
                return subprocess.run([request['executable'], *request['arguments']], cwd=scratch,
                                      check=True, capture_output=True, text=True, timeout=20)

            result = run_leaf(inert_child, None, arguments=args, working_directory=scratch, run_directory=run)
            self.assertIn(operation['success_marker'], result.stdout)
            self.assertEqual(raw.read_bytes(), b'INERT_RAW_NOT_PA')
            observed = json.loads(state.read_text(encoding='utf-8'))
            self.assertEqual((observed['mode'], observed['pitch'], observed['offset_nodes']), ('empty', [.25,.25,.1], 0))
            self.assertFalse(canonical.exists())
            close_surface_capture(wire, canonical)
            self.assertEqual(read_surface_samples(canonical), [(0, 0, 0, None, None, None)])
            self.assertEqual(list(scratch.iterdir()), [wire])
            self.assertFalse(list(run.rglob('*.csv')))

    @patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN':''})
    def test_public_focus_store_owner_chain_and_cold_analysis(self):
        from tests.contracts.test_execution_runtime import NormalOwnerTests
        from tests.contracts.test_support.oa_focus_inert import run_leaf
        from msplatform.execution.capacity_ledger import initialize_capacity_ledger
        from msplatform.execution import run_session
        from msplatform.storage import ArtifactStore
        from msplatform.compute.api import calculate
        from msplatform.compute.oa_focus import FocusTraceAnalysisRequest
        with (nullcontext(tempfile.mkdtemp(prefix='oa-focus-store-inert-', dir=os.environ['OA_FOCUS_TEST_EVIDENCE_ROOT']))
              if os.environ.get('OA_FOCUS_TEST_EVIDENCE_ROOT') else tempfile.TemporaryDirectory(prefix='oa-focus-store-inert-')) as directory:
            root=Path(directory); helper=NormalOwnerTests(); context=helper._context(root)
            capacity=root/'capacity.json';capacity.write_text(json.dumps(helper._policy()))
            binary=root/'inert-simion.exe';binary.write_bytes(b'INERT_NOT_SIMION')
            plane=root/'examples/test_plane/testplanelib.lua';plane.parent.mkdir(parents=True)
            plane.write_text('-- INERT TestPlane fixture',encoding='utf-8')
            stage=dict(limits=dict(wall_clock_seconds=120,transient_run_directory_bytes=128*1024**2,
                process_tree_working_set_bytes=1024**3,minimum_system_available_memory_bytes=1,
                compact_final_retained_bytes=128*1024**2,automatic_retry_count=0),
                artifact_retention=dict(policy_version=1,**{'class':'solver_review'},reason='inert OA focus'))
            stages={name:copy.deepcopy(stage) for name in ('build_geometry','prepare_model','solve_fields','trace')}
            stages['solve_fields']['limits']['reserved_run_payload_bytes']=0
            policy=root/'stages.json';policy.write_text(json.dumps(dict(schema_version=1,role='execution_stage_policy',stages=stages)))
            context=replace(context,capacity_policy_path=capacity,stage_policy_path=policy,tools={'simion':binary})
            artifact_root=context.workspace/'artifacts';artifact_root.mkdir(parents=True);initialize_capacity_ledger(artifact_root,objects=[])
            author,_,_=make_focus_native_input(root/'author')
            # Explicit synthetic small cohort; only this test's campaign copy is changed.
            campaign=author.parent/'focus_campaign.json';payload=json.loads(campaign.read_text())
            payload['release_spec']['particle_count']=3
            raw=(json.dumps(payload,indent=2)+'\n').encode();campaign.write_bytes(raw)
            native_input=json.loads(author.read_text())
            native_input['model_input_sources']['oa_focus_campaign']['sha256']=hashlib.sha256(raw).hexdigest()
            author.write_text(json.dumps(native_input,indent=2)+'\n',encoding='utf8')
            actual=run_session.run_observed_process
            with patch('msplatform.applications.simion_tracing_execution.windows_binary_version',return_value='inert'), \
                 patch('msplatform.execution.run_session.run_observed_process',side_effect=partial(run_leaf,actual)) as observed:
                result=calculate_trace_input(author,context=context,artifact_root=root/'store',reserve_bytes=256*1024**2)
                before=observed.call_count
                repeated=calculate_trace_input(author,context=context,artifact_root=root/'store',reserve_bytes=256*1024**2)
                self.assertEqual(observed.call_count,before)
                self.assertTrue(all(row['reused'] for row in repeated['provenance']['stages'].values()))
            self.assertEqual(result['run_state']['execution_status'],'succeeded')
            self.assertEqual(repeated['run_state']['execution_status'],'succeeded')
            published = Path(result['run_path'])
            self.assertEqual(json.loads((published / 'summary.json').read_bytes()), result['summary'])
            self.assertEqual(set(json.loads((published / 'analysis.json').read_bytes())), {'species', 'calibration_analysis'})
            store=ArtifactStore(root/'store')
            report=calculate(FocusTraceAnalysisRequest(result['run_id'],64*1024**2),artifact_store=store)
            self.assertIsNotNone(report)
            self.assertEqual(read_trace_author(author).to_dict()['resolved_release']['release_spec']['particle_count'],3)
