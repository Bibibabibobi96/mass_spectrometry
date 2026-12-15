"""Current OA/MR geometry and GEM compilation; exact-K alone is a software stub.

No PA, solver, Store or field qualification is produced by these tests.
"""
from __future__ import annotations

import copy
from contextlib import ExitStack, nullcontext, contextmanager
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications.mr_geometry_admission import resolve_mr_geometry
from msplatform.applications import mr_initial_field as initial
from msplatform.applications import mr_native_field as native
from msplatform.applications import mr_operating_point as operating
from msplatform.applications import mr_field_execution as fields
from msplatform.applications.mr_condition_sources import MIRROR_GEOMETRY_INPUTS
from msplatform.applications.mr_field_execution import plan_focused_mirror_sampling
from msplatform.applications.mr_operating_point import hold_focused_mirror_sources
from msplatform.applications.oa_focus_model import derive_focus_pa
from msplatform.components.orthogonal_accelerator.two_zone_geometry import load_geometry_profile
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import file_record
from tests.components.multi_reflection_tof.analysis.test_mr_provider_trial_transport import _plans, REPO
from tests.components.multi_reflection_tof.test_support.mr_geometry_inputs import geometry_authority


class PairedMirrorResponseFieldTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        _, composition, _ = _plans()
        model_path = REPO / 'src/msplatform/components/multi_reflection_tof/config/mr_physical_model_v2.json'
        contract_path = REPO / 'src/msplatform/components/orthogonal_accelerator/component_contract.json'
        model = read_current_physical_model(model_path).document
        authority = geometry_authority(model)
        campaign = REPO / 'src/msplatform/components/orthogonal_accelerator/config/two_zone_component_focus_campaign.json'
        profile_id = json.loads(campaign.read_text(encoding='utf-8'))['geometry_profile_id']
        self.assertEqual(profile_id, authority['geometry_profile_id'])
        provider = derive_focus_pa(campaign, geometry_profile=load_geometry_profile(profile_id),
                                   mesh_mm_per_gu=[0.25, 0.25, 0.1])
        geometry = resolve_mr_geometry(model, accelerator_geometry_authority=authority)
        solids = [s['box'] for key in ('mirror_electrodes', 'mirror_ground_shields', 'mirror_e_closures')
                  for s in geometry[key]]
        self.assertTrue(solids)
        # Numerical bounds for a software-only fixture, enclosing all actual mirror solids.
        # The three local grids are small; no field array is allocated here.
        xmax = math.ceil(max(4, *(max(abs(b[0]), abs(b[3])) for b in solids))) + 4
        ymin = math.floor(min(-4, *(b[1] for b in solids))) - 4
        zmin = math.floor(min(-4, *(b[2] for b in solids))) - 4
        ymax = math.ceil(max(4, *(b[4] for b in solids))) + 4
        zmax = math.ceil(max(4, *(b[5] for b in solids))) + 4
        self.paths = {}
        for key, value in (('composition_plan', composition), ('oa_provider_plan', provider),
                           ('exact_k_manifest', {'software_stub': 'no sealed exact-K source'})):
            path = self.root / (key + '.json')
            path.write_text(json.dumps(value), encoding='utf-8')
            self.paths[key] = path
        self.request = {'schema_version': 1, 'role': 'mr_initial_bare_mirror_field_request',
            'physical_model': file_record(model_path.resolve()),
            'oa_component_contract': file_record(contract_path.resolve()),
            **{name: file_record(path.resolve()) for name, path in self.paths.items()},
            'oa_geometry_profile_id': profile_id, 'diagnostic_ground_oa_detector': True,
            'grid': {'parent': {'box_mm': [0, ymin, zmin, xmax, ymax, zmax], 'pitch_mm': [0.5, 1, 1]},
                'windows': [
                    {'name': 'a', 'box_mm': [0, -2, -2, 2, 2, 2], 'pitch_mm': [0.04, 0.2, 0.04],
                     'active_box_mm': [[-0.4, 0.4], [-0.4, 0.4], [-0.4, 0.4]], 'parent_label': 'parent'},
                    {'name': 'b', 'box_mm': [0, -2, -2, 2, 2, 2], 'pitch_mm': [0.04, 0.2, 0.04],
                     'active_box_mm': [[-0.4, 0.4], [-0.4, 0.4], [-0.4, 0.4]], 'parent_label': 'parent'},
                    {'name': 'c', 'box_mm': [0, -2, -2, 2, 2, 2], 'pitch_mm': [0.25, 0.25, 0.1],
                     'active_box_mm': [[-0.5, 0.5], [-0.5, 0.5], [-0.5, 0.5]], 'parent_label': 'parent'}]},
            'surface_allowance_bytes_per_level': 1024 * 1024,
            'refine_iteration_budget': {'maximum_iterations_per_level': 5000},
            'resource_budget': {'memory_bytes': 8 * 1024**3},
            'resource_limits': {'automatic_retry_count': 0}}
        # A=0 is a nonphysical software stub, never an admitted Store source.
        selected = SimpleNamespace(design=SimpleNamespace(electrode_voltages_v=[0., -100., -200., -300., -400.]))
        self.loader = patch.object(initial, 'load_managed_exact_k_operating_point', return_value=selected)
        self.loader.start()
        self.addCleanup(self.loader.stop)

    def test_registered_transport_selector_admits_only_exact_ready_request(self):
        path = self.root / "runs" / "sealed"
        request_path = path / "inputs" / "request.json"
        request_path.parent.mkdir(parents=True)
        wanted = dict(role="mr_geometry_transport_field_request", analyzer_voltages_v=[202., 0.])
        request_path.write_text(json.dumps(wanted), encoding="utf-8")
        request_record = file_record(request_path)
        records = {"runs/sealed/inputs/request.json": request_record,
                   "runs/sealed/run_manifest.json": {}, "runs/sealed/results/field_binding.json": {}}
        assets = [dict(state="failed", asset_id="failed"), dict(state="ready", asset_id="ready")]
        def claim(identity):
            self.assertEqual(identity, "ready")
            return nullcontext((self.root, records))
        store = SimpleNamespace(list_assets=lambda **scope: self._transport_assets(scope, assets),
                                claim_with_records=claim)
        stage = "msplatform.applications.mr_condition_sources.registered_native_manifest_record"
        with (ExitStack() as held, patch(stage, return_value="registered") as register,
              patch.object(fields, "hold_transport_field", return_value="binding") as admit):
            for mismatch in (dict(wanted, analyzer_voltages_v=[203., 0.]), dict(wanted, role="old")):
                self.assertIsNone(fields._hold_registered_transport_field(held, store, request=mismatch))
            register.assert_not_called()
            admit.assert_not_called()
            self.assertEqual(fields._hold_registered_transport_field(held, store, request=wanted),
                             ("registered", "binding"))
            admit.assert_called_once_with(held, store, path / "run_manifest.json", request=wanted)
            request_path.write_text(json.dumps(dict(wanted, analyzer_voltages_v=[203., 0.])), encoding="utf-8")
            with self.assertRaises((OSError, ValueError)):
                fields._hold_registered_transport_field(held, store, request=wanted)

    def _transport_assets(self, scope, assets):
        self.assertEqual(scope, dict(scope="multi-reflection-tof", kind="native_stage"))
        return assets

    def test_transport_recovery_uses_the_sealed_first_prism_authorities(self):
        import base64
        from importlib.resources import files
        from unittest.mock import Mock
        from msplatform.adapters.simion import two_zone_electrodes
        from msplatform.applications import mr_condition_sources
        from msplatform.applications import mr_geometry_admission

        design = operating.Design('assembly', 'conditions')
        drift = operating.Workpoint('drift', design, operating.Step.DRIFT_PERIOD, 'mirror')
        first = operating.Workpoint('first', design, operating.Step.FIRST_PRISM, drift.run_id)
        oa_root = self.root / 'oa'
        oa_root.mkdir()
        clock = {'clock_epoch_id': 'epoch', 'authority_sha256': 'clock'}
        source = {'author.json': {'drive': {'groups': {'source': {'repeller': {'kind': 'static', 'voltage_v': 5.}}}}},
                  'oa_focus_model.json': {'native_drive_rows': [
                      {'electrode_group_id': 'repeller', 'native_targets': [{'electrode_id': 2}]}]},
                  'oa_focus_source_packet.json': {'clock': clock}}
        snapshots = {}
        for name in ('instrument_clock_authority_v1.json', 'instrument_epoch_v1.json'):
            data = files('msplatform').joinpath('examples', name).read_bytes()
            import hashlib
            snapshots[name] = {'sha256': hashlib.sha256(data).hexdigest(),
                               'bytes_base64': base64.b64encode(data).decode('ascii')}
        source['resolved.json'] = {'resource_snapshots': snapshots}
        records = {}
        for name, value in source.items():
            path = oa_root / name
            path.write_text(json.dumps(value), encoding='utf-8')
            record = file_record(path)
            records[name] = {'bytes': record['bytes'], 'sha256': record['sha256']}
        (oa_root / 'run_manifest.json').write_text(json.dumps({'files': records}), encoding='utf-8')
        composition = self.root / 'transport-composition.json'
        composition.write_text(json.dumps({'components': {'oa': {'component_id': 'orthogonal_accelerator'}},
                                           'scope': {'instance_ids': ['oa']}}), encoding='utf-8')
        plan = dict(physical_model=self.request['physical_model'],
                    oa_component_contract=self.request['oa_component_contract'],
                    oa_geometry_profile_id=self.request['oa_geometry_profile_id'],
                    composition_plan=file_record(composition))
        plan_path = self.root / 'transport-request.json'
        plan_path.write_text(json.dumps(plan), encoding='utf-8')
        source_record = file_record(plan_path)
        collision_path = self.root / 'collision.json'
        collision_path.write_text('{}', encoding='utf-8')
        collision = file_record(collision_path)
        field_path = self.root / 'field.json'
        frozen_field = {'source_request': source_record, 'analyzer_voltages_v': [1.], 'detector_voltage_v': 0.}
        field_path.write_text(json.dumps(frozen_field), encoding='utf-8')
        field_record = file_record(field_path)
        producer = file_record(self.root / 'run-manifest.json') if (self.root / 'run-manifest.json').exists() else collision
        request_path = self.root / 'execution-request.json'
        drive = {'groups': {'oa': {'repeller': {'kind': 'static', 'voltage_v': 5.}}}, 'clock': clock}
        from msplatform.io.file_identity import canonical_json_sha256
        physical_sha = canonical_json_sha256(dict(field_request=frozen_field, drive=drive))
        payload = {'action': 'trace_prism_transport', 'drive': drive, 'collision_carrier': collision,
                   'propagation': {'scope': 'continuous_assembly'}, 'numerics': {'trajectory_quality': 8},
                   'plane_tolerance_mm': 1e-8, 'physical_sha256': physical_sha}
        request_path.write_text(json.dumps({'payload': payload, 'capacity': {'source_references': [
            {'manifest_record': producer}, {'manifest_record': collision}]}}), encoding='utf-8')
        first_record = {'path': str(self.root / 'first-manifest.json')}
        trajectory = SimpleNamespace(reference={'manifest': first_record},
                                     metadata={'clock': clock, 'physical_source_sha256': physical_sha})
        sources = {'source_request': source_record, 'source_record': file_record(oa_root / 'oa_focus_source_packet.json')}
        def stage(_stack, _store, record, *, mode, ready):
            self.assertTrue(ready)
            if mode == 'mr_prism_transport':
                return record, {'inputs': {'execution_request': {'path': str(request_path)}}}, None, None, None
            self.assertEqual(mode, 'native_static_field_provider')
            return record, {'inputs': {'request': field_record}}, None, None, lambda records: None

        groups = {'grounded_enclosure': {'local_pa_electrode_id': 1, 'component_electrode_id': 1},
                  'repeller': {'local_pa_electrode_id': 2, 'component_electrode_id': 2},
                  'grid_supports': [], 'rings': []}
        authority = {'accelerator_requirements': {}, 'geometry_profile': {}}
        with (patch.object(operating, '_hold_workpoint_result', return_value=nullcontext((first, trajectory))),
              patch.object(operating, 'hold_published_workpoint', return_value=nullcontext(drift)),
              patch.object(fields, 'hold_prism_transport_sources', return_value=nullcontext(sources)),
              patch.object(mr_condition_sources, 'enter_native_stage', side_effect=stage),
              patch.object(mr_geometry_admission, 'read_accelerator_geometry_authority', return_value=authority),
              patch.object(two_zone_electrodes, 'resolve_closed_two_zone_electrodes',
                           return_value=SimpleNamespace(to_dict=lambda: groups)),
              patch.object(fields, 'transport_field_requests', return_value={'steady': frozen_field})):
            with fields.transport_from_first_prism(Mock(), first, None) as result:
                self.assertEqual(result['oa_electrodes'], {'repeller': 2})
                self.assertEqual(result['drive'], drive)
                self.assertEqual(result['field_request'], {'analyzer_voltages_v': [1.], 'detector_voltage_v': 0.})
                self.assertNotIn('max_plane_records', result)
            payload['drive'] = {'groups': {}, 'clock': clock}
            request_path.write_text(json.dumps({'payload': payload, 'capacity': {'source_references': [
                {'manifest_record': producer}, {'manifest_record': collision}]}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'original field or drive'):
                with fields.transport_from_first_prism(Mock(), first, None):
                    self.fail('changed drive was admitted')

    def test_transport_fly_uses_prepared_iob_and_common_publication(self):
        from msplatform.applications import simion_tracing_execution as shared

        binary = self.root / "fixture.exe"
        iob = self.root / "fixture.iob"
        for path in (binary, iob):
            path.write_bytes(path.name.encode())
        from struct import pack
        from msplatform.adapters.simion.standalone_pa_composition import PaHeader

        scratch = self.root / "private"
        scratch.mkdir()
        carrier, raw = self.root / "world.pa", scratch / "world.pa#"
        head = PaHeader(-2, 1, 100., 3, 3, 2, 1, 1., 1., 1.).pack()
        carrier.write_bytes(head + pack("<18d", 0., 225., 0., 0., 217., *([0.] * 13)))
        raw.write_bytes(carrier.read_bytes())
        definition = file_record(raw, "solver_native_binary")
        mounted = dict(source_record=file_record(carrier, "solver_native_binary"), x_mirror=True,
                       placement=dict(x_mm=0., y_mm=0., z_mm=0.), grid=dict(dx_mm=1., dy_mm=1., dz_mm=1.))
        member = dict(instance_id="mr", electrode_group_id="detector", member_id="detector")
        contacts = {1: (mounted, definition, dict(electrode_mapping=[dict(member, native_id=25)], members=[member]))}
        sealed_iob = file_record(iob, "solver_native_binary")
        calls, bound = [], {}
        ids = ("build_tracing_iob", "verify_tracing_iob", "fly")
        def child(name, **args):
            calls.append((name, args))
            (self.root / "operation_0003.stdout.log").write_bytes(b"synthetic test receipt")
        session = SimpleNamespace(run_id="transport-test", context=SimpleNamespace(tools={"simion": binary}),
            expected_operation_ids=ids, log_dir=self.root, canonical_path=Path, run_process=child,
            input_dir=self.root, declare_file=lambda path, role: path, add_inputs=bound.update)
        plan = dict(rows=[dict(particle_id=42)], native_source_rows=[{"native_row": 42}],
                    flight={}, observations={}, source_provenance={"software_fixture": 42})
        payload = dict(prepared=dict(program="-- pulse", observations={}), trace_plan=plan,
                       geometry=dict(native_frame_id="instrument"), drive=dict(clock={}), physical_sha="fixture",
                       geometry_identity={}, source_identity={}, limits={}, allow_asynchronous_io=None, collision_product={})
        publisher = SimpleNamespace(data_integrity={"status": "synthetic"})

        def capture(*args, contact_attribution, **kwargs):
            contact = dict(instance=1, x_mm=-1., y_mm=0., z_mm=0.)
            self.assertEqual(contact_attribution(contact),
                             dict(component_id="mr", electrode_id="detector", native_entity_id="25"))
            self.assertIsNone(contact_attribution(dict(contact, instance=2)))
            self.assertIsNone(contact_attribution(dict(contact, y_mm=1.)))
            return publisher, "test"
        with (patch.object(fields, "prepare_transport_workbench", return_value=(iob, [sealed_iob, definition], contacts)) as prepare,
              patch.object(shared, "collect_tracing_logs", create=True, return_value={}) as collect,
              patch.object(shared, "_publish_split_particle_data", side_effect=capture) as publish,
              patch.object(shared, "_publish_tracing_collection", create=True, return_value={}) as publish_facts):
            result = fields.execute_transport_pulse(session, **payload)
            self.assertEqual([name for name, _ in calls], ["fly"])
            self.assertIn(str(iob), calls[0][1]["arguments"])
            self.assertEqual(set(bound), {"source_provenance", "tracing_protocol"})
            self.assertEqual(prepare.call_args.kwargs["borrowed"][-2:], tuple(bound.values()))
            self.assertEqual(calls[0][1]["immutable_input_records"], [sealed_iob, definition, *bound.values()])
            self.assertNotIn(definition, bound.values())
            self.assertEqual(json.loads(Path(bound["source_provenance"]["path"]).read_text(encoding="utf-8")),
                             plan["source_provenance"])
            self.assertEqual(json.loads(Path(bound["tracing_protocol"]["path"]).read_text(encoding="utf-8"))
                             ["terminal_evidence"]["native_run"], session.run_id)
            self.assertEqual(result["manifest_extra_fields"]["products"]["trajectory"]["data"]["source_provenance"],
                             bound["source_provenance"])
            self.assertIn('native_run="transport-test"', prepare.call_args.args[1]["program"])
            self.assertEqual(prepare.call_args.kwargs["source_rows"], plan["native_source_rows"])
            self.assertEqual(collect.call_args.kwargs["batches"][0]["build_metadata"]["terminal_evidence"]["native_run"],
                             "transport-test")
            self.assertIs(publish.call_args.args[1], plan)
            self.assertEqual(publish_facts.call_args.kwargs["execution_ids"], [42])
            self.assertEqual(result["summary"]["native_calls"], len(ids))
            self.assertEqual(result["summary"]["refine_calls"], 0)

    def test_prism_transport_uses_one_managed_store_stage_and_no_fake_detector(self):
        from msplatform.adapters.simion.tracing_collection import read_native_events

        binary, source, author, off, on = (self.root / name for name in (
            "simion.exe", "births.json", "field_request.json", "off.json", "on.json"))
        for path in (binary, source, off, on):
            path.write_text("{}", encoding="utf-8")
        source.write_text(json.dumps({"rows": [{"particle_id": 91}]}), encoding="utf-8")
        author.write_text(json.dumps({key:self.request[key] for key in
                                     ("physical_model", "composition_plan")}), encoding="utf-8")
        context = SimpleNamespace(tools={"simion": binary})
        design = operating.Design("assembly", "inputs")
        drift = operating.Workpoint("drift", design, operating.Step.DRIFT_PERIOD, "mirror")
        checkpoint = self.root / "checkpoint"
        checkpoint.mkdir()
        store, parent = SimpleNamespace(inspect_run=lambda run: self.root,
            begin_run=lambda *, scope, operation: ("first-prism", checkpoint), run_writer=lambda run: nullcontext(),
            mark_running=lambda run: None), {}
        (self.root / "run_manifest.json").write_text('{}', encoding="utf-8")
        (self.root / "drift_period.json").write_text(json.dumps(dict(reference_particle_id=91,
            oa_focus_run="oa-focus", voltages_v=[-8, 17, 22, 31], stripe_seed_biases_v=[14, 15],
            reference_state={"charge_state": 1}, births_sha256=file_record(source)["sha256"])),
            encoding="utf-8")
        stage = dict(limits={"transient_run_directory_bytes": 700}, artifact_retention={}, runtime={})
        policy = file_record(author)
        refs = [file_record(off), file_record(on)]
        collision_manifest = self.root / "collision.json"
        collision_manifest.write_text("{}", encoding="utf-8")
        collision_reference = file_record(collision_manifest)
        session = SimpleNamespace(run_dir=self.root, result_dir=self.root / "results",
                                  native_work_directory=lambda: self.root / "scratch")
        options = dict(artifact_store=store, drift=drift, field_manifests={"off": off}, focused_input_asset="focus",
                       field_request={"source_request": file_record(author), "analyzer_voltages_v":[2.]*20},
                       oa_electrodes={}, source_record=file_record(source),
                       drive={"pulse": {"mode": "timed", "time_us": 80., "width_us": 5.}},
                       clock_records={}, propagation={}, numerics={},
                       plane_tolerance_mm=1e-8)
        with self.assertRaisesRegex(ValueError, "explicitly approved"):
            fields.trace_prism_transport(context, **options)
        with self.assertRaisesRegex(ValueError, "only for a steady P2"):
            fields.trace_prism_transport(context, approved_native=True, **options,
                trial_prism_biases_v=(120., -120.), steady_prism_bank=lambda *args: self.fail("pulse bank"))
        entry = dict(particle_id=91, surface_id="second_prism_entry", time_s=81e-6)
        post_prism = dict(reference_time_s=82e-6, turn_time_s=87e-6,
                          tangent_ratio_vy_over_vz=.07, positive_mirror_turn_y_mm=1.5)
        product = dict(metadata={})
        traced = dict(status="success", required_output_paths=["fixture"], manifest_extra_fields={
            "products":{"trajectory": product}})
        field_geometry = dict(stripe_slot=[-2., -10., -110., 2., 390., 110.],
                              two_prism_low_field_reference_section=dict(
            axis="z", open_project_z_interval_mm=[12., 18.], reference_plane_project_z_mm=15.,
            transit_aperture_project_mm=dict(x_mm=[-1, 1], y_mm=[0, 2])))
        field_pair = (dict(geometry=field_geometry), object())
        calls = []
        trial_pair, stripe_pair, p2_checkpoint, detector_checkpoint = None, None, None, None
        te1_expected = None
        expected_plane_records = 32
        def solve_fields(*args, **kwargs):
            self.assertEqual(kwargs["field_manifests"], {"off": off})
            self.assertEqual(kwargs["focused_input_asset"], "focus")
            s1, s2 = stripe_pair or (14., 15.)
            mirror = te1_expected or [0., -8., 17., 22., 31.]
            self.assertEqual(kwargs["field_request"]["analyzer_voltages_v"], [
                *mirror, *mirror, s1, s1, s2, s2, 2.,
                *(trial_pair or (-37., 2.)), 2., 2., 2.])
            if detector_checkpoint is not None:
                self.assertEqual(kwargs["field_request"]["detector_voltage_v"], -300.)
            calls.append("solve_missing")
            return {"off": off, "on": on}
        def open_fields(*args, **kwargs):
            self.assertEqual(kwargs["field_manifests"], {"off": off, "on": on})
            calls.append("field_proof")
            return field_pair
        def open_store(*args, **kwargs):
            self.assertEqual(calls, ["field_proof"] if detector_checkpoint is not None and te1_expected is None
                             else ["solve_missing", "field_proof"])
            calls.append("store")
            return nullcontext(parent)
        def owner(ctx, **spec):
            self.assertIs(ctx, context)
            self.assertEqual(spec["source_references"], [{"manifest_record": row} for row in (*refs, collision_reference)])
            self.assertEqual(spec["operation_dependencies"]["fly"], ["verify_tracing_iob"])
            self.assertEqual(spec["expected_operation_ids"][0], "build_tracing_iob")
            self.assertEqual({row["max_records"] for row in
                              planner.call_args.kwargs["observations"]["plane_observations"]}, {expected_plane_records})
            self.assertIs(spec["action"](session), traced)
            expected = dict(second_prism_entry=entry, drift_workpoint="drift",
                            prism_biases_v=list(trial_pair or (-37., 2.)), post_prism_observation=post_prism)
            if detector_checkpoint is not None:
                expected.pop("second_prism_entry")
                expected.pop("post_prism_observation")
                expected["particle_data_integrity"] = detector_integrity
                expected.update(source_stripe_workpoint=detector_checkpoint.run_id,
                                detector_particle_ids=[810, 91, 825],
                                stripe_physical_sha256=receipt["physical_source_sha256"],
                                te1_coordinate=0., mirror_voltages_v=[0., -8., 17., 22., 31.])
                if te1_expected is not None:
                    expected.update(te1_coordinate=.5, mirror_voltages_v=te1_expected)
                    self.assertNotEqual(spec["payload"]["physical_sha256"], receipt["physical_source_sha256"])
            elif stripe_pair is not None:
                expected.update(stripe_biases_v=list(stripe_pair), source_second_prism=p2_checkpoint.run_id,
                                transport_field_manifests={"off": str(off), "on": str(on)})
            self.assertEqual(product["metadata"], expected)
            if detector_checkpoint is not None:
                product["metadata"]["physical_source_sha256"] = spec["payload"]["physical_sha256"]
            return dict(status="success", manifest=refs[0])
        @contextmanager
        def mock_collision_product():
            with (patch.object(fields, "_transport_collision_inputs", return_value=({}, {})),
                  patch("msplatform.applications.simion_tracing_execution.hold_world_collision_carrier",
                        return_value=({}, {"manifest": collision_reference})),
                  patch.object(operating, "hold_transport_trajectory",
                               return_value=(SimpleNamespace(metadata=product["metadata"]), "native-trajectory"))):
                yield

        with (patch.object(operating, "hold_published_workpoint", return_value=nullcontext(drift)) as reopened,
              patch("msplatform.components.multi_reflection_tof.prism_handoff.first_prism_seed", return_value=SimpleNamespace(prism_bias_v=-37.)) as seed,
              patch.object(operating, "hold_focused_mirror_sources", return_value=(design, {})) as held_geometry,
              patch("msplatform.execution.stage_policy.read_stage_policy", return_value=(stage, policy)),
              patch("msplatform.execution.owner.standalone_native_store", side_effect=open_store) as scope,
              patch("msplatform.applications.mr_condition_sources.registered_native_manifest_record", side_effect=refs) as registered,
              patch("msplatform.applications.simion_tracing_plan.plan_assembly_pulse_trace",
                    return_value={"rows": [{"particle_id": 91}]}) as planner,
              patch.object(fields, "run_managed_stage", side_effect=owner) as managed,
              patch.object(fields, "solve_transport_fields", side_effect=solve_fields),
              patch.object(fields, "hold_transport_fields", side_effect=open_fields),
              mock_collision_product(),
              patch.object(fields, "plan_transport_pulse", return_value={}) as prepare,
              patch.object(fields, "execute_transport_pulse", return_value=traced) as fly,
              patch.object(operating, "read_prism_transport_observations", return_value=(entry, post_prism)) as measure,
              patch.object(operating, "hold_first_prism_trajectory",
                           return_value=(SimpleNamespace(metadata=product["metadata"]), "native-trajectory")) as read,
              patch.object(operating, "publish_workpoint", return_value="first-prism") as publish):
            different_source = dict(options["source_record"], sha256="b"*64)
            with self.assertRaisesRegex(ValueError, "requires the original OA birth packet"):
                fields.trace_prism_transport(context, approved_native=True,
                    **dict(options, source_record=different_source))
            scope.assert_not_called()
            self.assertEqual(fields.trace_prism_transport(context, approved_native=True, **options), "first-prism")
            scope.assert_called_once_with(store, task_key="mr-prism-transport", budget=700)
            self.assertEqual(parent["reported_status"], "success")
            self.assertEqual(held_geometry.call_args.kwargs["run"], "oa-focus")
            self.assertEqual(seed.call_args.args[0]["reference_particle_id"], 91)
            self.assertEqual(options["field_request"]["analyzer_voltages_v"], [2.]*20)
            self.assertNotIn("detector_instance", planner.call_args.kwargs["geometry"])
            observed = planner.call_args.kwargs["observations"]["plane_observations"]
            actual_planes, = planner.call_args.kwargs["geometry"]["passive_observation_planes"].values()
            self.assertEqual(set(actual_planes), {row["surface_id"] for row in observed})
            self.assertIs(fly.call_args.kwargs["geometry"], prepare.call_args.kwargs["trace_geometry"])
            self.assertIs(prepare.call_args.kwargs["scalar_fields"], field_pair)

            phase_origin = prepare.call_args.kwargs["mirror_turn"]
            self.assertEqual(phase_origin["particle_id"], 91)
            self.assertEqual(phase_origin["frame_id"], planner.call_args.kwargs["geometry"]["native_frame_id"])
            self.assertEqual(actual_planes["p2_low_field_reference"].center_mm[2], 15.)
            self.assertEqual(phase_origin["arm_aperture_mm"], {"x_mm": [-1, 1], "y_mm": [0, 2]})
            self.assertIn("mirror_cycle_counter.lua", prepare.call_args.kwargs["native_sources"])
            self.assertEqual(measure.call_args.args[0], session.result_dir / "particle_data")
            self.assertEqual(measure.call_args.kwargs["reference_particle_id"], 91)
            reference = {"manifest": refs[0], "product_id": "trajectory"}
            self.assertEqual(read.call_args.args[2], reference)
            self.assertEqual(read.call_args.kwargs, {"drift_run": "drift"})
            publish.assert_called_once_with(store, checkpoint, design, operating.Step.FIRST_PRISM, drift,
                run_id="first-prism", required_assets=("native-trajectory",), request_run_id=None)
            self.assertEqual(json.loads((checkpoint / "first_prism.json").read_text()), {"trajectory": reference})
            self.assertEqual([p.name for p in checkpoint.iterdir()], ["first_prism.json"])
            calls.clear()
            trial_pair = (-25., 27.)
            expected_plane_records = 98
            registered.side_effect = refs
            bounds_path = "msplatform.components.multi_reflection_tof.two_prism_transport.two_prism_initial_search_bounds"
            with patch(bounds_path, return_value=((-60., -1.), (1., 60.))):
                with self.assertRaisesRegex(ValueError, "exceed the declared initial search window"):
                    fields.trace_prism_transport(context, approved_native=True, trial_prism_biases_v=(5., 27.), **options)
                self.assertEqual(calls, [])
                trial = fields.trace_prism_transport(context, approved_native=True, trial_prism_biases_v=trial_pair, **options)
            self.assertEqual(trial["observation"], post_prism)
            self.assertEqual(trial["prism_biases_v"], list(trial_pair))
            self.assertEqual(trial["trajectory_asset_id"], "native-trajectory")
            prior = managed.call_args.kwargs
            seed_request = self.root / "seed_execution_request.json"
            replay_manifest = {"inputs": {"execution_request": file_record(author) | {"path": str(seed_request)}}}
            archival_request = dict(payload=prior["payload"], capacity=dict(
                source_references=prior["source_references"], commitment_inputs=prior["commitment_inputs"]))
            seed_request.write_text(json.dumps(archival_request), encoding="utf-8")
            replay_product = SimpleNamespace(metadata=dict(product["metadata"],
                physical_source_sha256=prior["payload"]["physical_sha256"]),
                data_records={"particle_data_execution_json": policy},
                data_path=lambda name: session.result_dir / "particle_data" / "execution.json")
            with (patch("msplatform.applications.mr_condition_sources.enter_native_stage",
                        return_value=(None, replay_manifest, None, None, lambda *args, **kwargs: None)),
                  patch.object(operating, "hold_first_prism_trajectory",
                               return_value=(replay_product, "native-trajectory")),
                  patch(bounds_path, return_value=((-60., -1.), (1., 60.)))):
                calls.clear()
                registered.side_effect = [*refs, *refs]
                actual = fields.trace_prism_transport(context, approved_native=True, **options,
                    trial_prism_biases_v=trial_pair, recorded_trial_reference=trial["trajectory"])
                self.assertEqual(actual, trial)
                self.assertEqual(calls, ["field_proof"])
                calls.clear()
                registered.side_effect = [*refs, *refs]
                with self.assertRaisesRegex(ValueError, "resolved current transport request"):
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(options, propagation={"end_policy": {"maximum_particle_age_us": 50.}}),
                        trial_prism_biases_v=trial_pair, recorded_trial_reference=trial["trajectory"])
                self.assertEqual(calls, ["field_proof"])

            # The same entry consumes the ready steady family without any field solve.
            calls.clear()
            product["metadata"].clear()
            baseline = dict(field_pair[0], records={"scalar_pa": refs[0], "surface": None},
                            sources={"scalar_pa": str(off), "surface": None}, refinement_windows=[])
            family = dict(asset_id="current-bank", cache_key="B"*64, generation_sha256="A"*64,
                regions=[dict(scalar_pa=refs[1], surface=None, boundary=refs[0], members=[refs[1]])])
            steady_options = dict(options, drive={"groups": {}}, field_manifests={},
                                  field_request=dict(options["field_request"], detector_voltage_v=0.))
            def register_phase(request, **_):
                return {"steady": request}
            def hold_bank(candidate, oa, *, required_generation):
                self.assertIn(required_generation, (None, "A"*64))
                vector = dict(zip(map(str, range(20)), candidate["analyzer_voltages_v"], strict=True))
                first = dict(vector, **{"15": vector["15"] - 1.})
                second = dict(vector, **{"16": vector["16"] - 1.})
                return family, refs[0], baseline, candidate, [vector, first, second]
            def steady_owner(_context, **spec):
                self.assertEqual(spec["source_references"], [{"manifest_record": row} for row in (refs[0], collision_reference)])
                self.assertEqual(spec["payload"]["regional_voltage_family"]["generation_sha256"], "A"*64)
                self.assertIs(spec["action"](session), traced)
                return dict(status="success", manifest=refs[0])
            with ExitStack() as bank_stubs:
                for stub in (
                    patch.object(fields, "transport_field_requests", side_effect=register_phase),
                    patch.object(fields, "solve_transport_fields", side_effect=AssertionError("candidate field solve")),
                    patch.object(fields, "hold_transport_fields", side_effect=AssertionError("candidate disk PA")),
                    patch(bounds_path, return_value=((-60., -1.), (1., 60.))),
                    patch.object(operating, "hold_first_prism_trajectory",
                                 side_effect=lambda *a, **k: (SimpleNamespace(metadata=product["metadata"]), "steady-trace")),
                ):
                    bank_stubs.enter_context(stub)
                steady_stage = bank_stubs.enter_context(patch.object(fields, "run_managed_stage", side_effect=steady_owner))
                steady_scope = bank_stubs.enter_context(patch("msplatform.execution.owner.standalone_native_store",
                                                              return_value=nullcontext({})))
                steady_run = fields.trace_prism_transport(context, approved_native=True, **steady_options,
                    trial_prism_biases_v=trial_pair, steady_prism_bank=hold_bank)
                steady_scope.assert_called_once_with(store, task_key="mr-prism-transport", budget=700,
                                                   required_assets=("current-bank",))
                binding, = prepare.call_args.kwargs["scalar_fields"]
                self.assertEqual(binding["fast_adjust_voltages_v"], [10000., 0., 0.])
                self.assertEqual(binding["fast_adjust_boundary_record"], refs[0])
                self.assertEqual(baseline["records"]["scalar_pa"], refs[0])
                self.assertEqual(product["metadata"]["regional_voltage_family"],
                                 steady_stage.call_args.kwargs["payload"]["regional_voltage_family"])
                self.assertEqual(steady_run["observation"], post_prism)

                spec = steady_stage.call_args.kwargs
                steady_recorded = dict(payload=spec["payload"], capacity=dict(
                    source_references=spec["source_references"], commitment_inputs=spec["commitment_inputs"]))
                seed_request.write_text(json.dumps(steady_recorded), encoding="utf-8")
                product["metadata"]["physical_source_sha256"] = spec["payload"]["physical_sha256"]
                bank_stubs.enter_context(patch("msplatform.applications.mr_condition_sources.enter_native_stage",
                    return_value=(None, replay_manifest, None, None, lambda *args, **kwargs: None)))
                bank_stubs.enter_context(patch.object(operating, "hold_first_prism_trajectory",
                    return_value=(SimpleNamespace(metadata=product["metadata"], data_records={},
                                                   data_path=lambda name: session.result_dir / "particle_data" / name),
                                  "steady-trace")))
                registered.side_effect = [refs[0], refs[0]]
                actual = fields.trace_prism_transport(context, approved_native=True, **steady_options,
                    trial_prism_biases_v=trial_pair, steady_prism_bank=hold_bank,
                    recorded_trial_reference=steady_run["trajectory"])
                self.assertEqual(actual, steady_run)
                steady_stage.assert_called_once()
                steady_scope.assert_called_once()
                family["cache_key"] = "C"*64
                with self.assertRaisesRegex(ValueError, "resolved current transport request"):
                    fields.trace_prism_transport(context, approved_native=True, **steady_options,
                        trial_prism_biases_v=trial_pair, steady_prism_bank=hold_bank,
                        recorded_trial_reference=steady_run["trajectory"])
                steady_stage.assert_called_once()

            product["metadata"].clear()
            product["metadata"].update(replay_product.metadata)
            product["metadata"].pop("physical_source_sha256")
            calls.clear()
            registered.side_effect = refs
            measure.return_value = (entry, None)
            with (patch(bounds_path, return_value=((-60., -1.), (1., 60.))),
                  self.assertRaisesRegex(ValueError, "did not observe") as incomplete):
                fields.trace_prism_transport(context, approved_native=True, trial_prism_biases_v=trial_pair, **options)
            self.assertEqual(incomplete.exception.failure_output_paths, ["fixture"])
            publish.assert_called_once()
            calls.clear()
            registered.side_effect = refs
            measure.return_value = (entry, post_prism)
            p1_checkpoint = operating.Workpoint("p1", design, operating.Step.FIRST_PRISM, drift.run_id)
            p2_checkpoint = operating.Workpoint("p2", design, operating.Step.SECOND_PRISM, p1_checkpoint.run_id)
            reopened.side_effect = lambda _, run: nullcontext(drift if run == drift.run_id else p1_checkpoint)
            model = read_current_physical_model(self.request["physical_model"]["path"]).document
            from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract
            drift_document = self.root / "drift_period.json"
            recorded = json.loads(drift_document.read_text(encoding="utf-8"))
            recorded.update(stripe_seed_biases_v=[-200., 250.], axial_energy_per_charge_v=4000.,
                            target_tangent_ratio_vy_over_vz=.07,
                            target_period_ratio=resolve_drift_phase_contract(model).target_period_ratio)
            drift_document.write_text(json.dumps(recorded), encoding="utf-8")
            stripe_pair = (-210., 275.)
            stripe_trial = dict(options, stripe_workpoint=p2_checkpoint, trial_stripe_biases_v=stripe_pair)
            with self.assertRaisesRegex(ValueError, "requires a sealed second prism"):
                fields.trace_prism_transport(context, approved_native=True, trial_stripe_biases_v=stripe_pair, **options)
            with patch.object(operating, "hold_return_stripe_entry", side_effect=ValueError("missing P2 evidence")):
                with self.assertRaisesRegex(ValueError, "missing P2 evidence"):
                    fields.trace_prism_transport(context, approved_native=True, **stripe_trial)
            self.assertEqual(calls, [])
            typed = [dict(event_kind=kind, particle_id=91, time_s=t, position_m=[0., y, 0.],
                          velocity_m_s=[0., vy, 0.], crossing_direction=direction)
                     for kind, t, y, vy, direction in (("mr_phase_origin", 87e-6, 0., 1., 0),
                     ("mr_central_plane", 89e-6, .3, 1., -1), ("mr_first_slow_turn", 90e-6, .38, 0., 0),
                     ("mr_target_k", 95e-6, .001, -1., 0))]
            with patch.object(operating, "hold_return_stripe_entry",
                              return_value=nullcontext((p2_checkpoint, entry, trial_pair, 1.))):
                with self.assertRaisesRegex(ValueError, "canonical sealed P2 phase-origin target"):
                    fields.trace_prism_transport(context, approved_native=True, **stripe_trial)
            self.assertEqual(calls, [])
            with (patch.object(operating, "hold_return_stripe_entry",
                               return_value=nullcontext((p2_checkpoint, entry, trial_pair, 0.))),
                  patch.object(operating, "_read_prism_particle_data", return_value=dict(events=typed))):
                with self.assertRaisesRegex(ValueError, "exceed the declared search envelope"):
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(stripe_trial, trial_stripe_biases_v=(210., 275.)))
                self.assertEqual(calls, [])
                result = fields.trace_prism_transport(context, approved_native=True, **stripe_trial)
            self.assertEqual(result["stripe_biases_v"], list(stripe_pair))
            self.assertEqual(result["prism_biases_v"], list(trial_pair))
            self.assertTrue(prepare.call_args.kwargs["mirror_turn"]["observe_stripe_phase"])
            self.assertAlmostEqual(result["observation"]["Stripe_target_phase_y_minus_origin_mm"], 1.)
            self.assertEqual(result["observation"]["first_slow_turn_signature"]["phase_key"],
                             dict(fast_turn_numbers=[0, 1], direction_z=-1, sampled_vy_signs=[1, -1]))
            publish.assert_called_once()
            from msplatform.contracts.rigid_transform import PlaneSurface
            from msplatform.io.file_identity import canonical_json_sha256
            detector_checkpoint = operating.Workpoint("stripe", design, operating.Step.STRIPE_FOCUS, p2_checkpoint.run_id)
            triplet = [810, 91, 825]
            source.write_text(json.dumps({"rows": [{"particle_id": pid} for pid in triplet]}), encoding="utf-8")
            recorded["births_sha256"] = file_record(source)["sha256"]
            drift_document.write_text(json.dumps(recorded), encoding="utf-8")
            detector_request = dict(options["field_request"], detector_voltage_v=-300.)
            applied_field = dict(detector_request, analyzer_voltages_v=[
                0., -8, 17, 22, 31, 0., -8, 17, 22, 31, *([stripe_pair[0]] * 2), *([stripe_pair[1]] * 2), 2.,
                *trial_pair, 2., 2., 2.])
            selection = dict(options, source_record=file_record(source), field_request=detector_request,
                             detector_workpoint=detector_checkpoint, detector_particle_ids=triplet)
            receipt = dict(stripe_biases_v=list(stripe_pair),
                           transport_field_manifests={"off": str(off), "on": str(on)},
                           physical_source_sha256=canonical_json_sha256(dict(field_request=applied_field, drive=options["drive"])))
            reopened.side_effect = lambda _, run: nullcontext(
                {drift.run_id: drift, p1_checkpoint.run_id: p1_checkpoint, p2_checkpoint.run_id: p2_checkpoint}[run])
            native_plane = PlaneSurface(phase_origin["frame_id"], (0., 0., -20.), (0., 0., 1.))
            calls.clear()
            detector_integrity = dict(detector_observation=dict(status="complete", missing_particle_ids=[]))
            product["metadata"].clear()
            product["metadata"]["particle_data_integrity"] = detector_integrity
            registered.side_effect = refs
            measure.reset_mock()
            with (patch.object(operating, "_hold_workpoint_result", return_value=nullcontext(
                       (detector_checkpoint, SimpleNamespace(metadata=receipt)))),
                  patch.object(operating, "hold_return_stripe_entry",
                       return_value=nullcontext((p2_checkpoint, entry, trial_pair, 0.))),
                  patch.object(fields, "_transport_detector_plane", return_value=(
                      dict(surface_id="detector_active_face", member_id="detector"), native_plane))):
                with self.assertRaisesRegex(ValueError, "exactly the admitted z triplet"):
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(selection, detector_particle_ids=[91, 810, 825]))
                with self.assertRaisesRegex(ValueError, "exact sealed Stripe field and drive"):
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(selection, field_request=dict(detector_request, detector_voltage_v=-301.)))
                with self.assertRaisesRegex(ValueError, "exact stopped Stripe fields"):
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(selection, field_manifests={"off": on}))
                self.assertEqual(calls, [])
                detector_integrity["detector_observation"].update(status="incomplete", missing_particle_ids=[810])
                with self.assertRaisesRegex(ValueError, r"TE1 detector observation.*\[810\]") as incomplete:
                    fields.trace_prism_transport(context, approved_native=True,
                        **dict(selection, field_manifests={}))
                self.assertEqual(incomplete.exception.failure_output_paths, ["fixture"])
                calls.clear()
                registered.side_effect = refs
                detector_integrity["detector_observation"].update(status="complete", missing_particle_ids=[])
                result = fields.trace_prism_transport(context, approved_native=True,
                    **dict(selection, field_manifests={}))
            self.assertEqual(result["detector_particle_ids"], triplet)
            measure.assert_not_called()
            bound = fly.call_args.kwargs["contact_detector"]
            self.assertEqual(bound["observation_ids"], {pid: f"detector_active_face:{pid}" for pid in triplet})
            selected = [row for row in planner.call_args.kwargs["observations"]["plane_observations"]
                        if row["surface_id"] == "detector_active_face"]
            self.assertEqual([row["particle_id"] for row in selected], triplet)
            self.assertTrue(all(row["schema_version"] == 3 for row in selected))
            def verify_te1():
                nonlocal te1_expected, expected_plane_records
                mirror_point = operating.Workpoint("mirror", design, operating.Step.MIRROR, "oa-focus")
                reopened.side_effect = lambda _, run: nullcontext({drift.run_id: drift, p1_checkpoint.run_id: p1_checkpoint,
                    p2_checkpoint.run_id: p2_checkpoint, mirror_point.run_id: mirror_point}[run])
                mirror_document = self.root / "mirror.json"
                def mirror_bounds(b_hi):
                    mirror_document.write_text(json.dumps(dict(fit_options=dict(bounds={
                        "mirror_B": [-10., b_hi], "mirror_C": [0., 40.], "mirror_D": [0., 40.], "mirror_E": [29., 40.]}))), encoding="utf-8")
                mirror_bounds(-7.9)
                direction = dict(mirror_voltages_v=[0., -8, 17, 22, 31], te1_delta_b_to_e_v=[.5, -.4, 0., .2])
                calls.clear()
                product["metadata"].clear()
                product["metadata"]["particle_data_integrity"] = detector_integrity
                registered.side_effect = refs
                with (patch.object(operating, "_hold_workpoint_result", return_value=nullcontext(
                           (detector_checkpoint, SimpleNamespace(metadata=receipt)))),
                      patch.object(operating, "hold_return_stripe_entry",
                           return_value=nullcontext((p2_checkpoint, entry, trial_pair, 0.))),
                      patch.object(operating, "detector_mirror_direction", return_value=direction) as te1,
                      patch("msplatform.components.multi_reflection_tof.physical_model.derive_mirror_voltage_bounds",
                            return_value=([-20., -20., -20., 25.], [50., 50., 50., 50.])),
                      patch.object(fields, "_transport_detector_plane", return_value=(
                          dict(surface_id="detector_active_face", member_id="detector"), native_plane))):
                    with self.assertRaisesRegex(ValueError, "one authored fine step"):
                        fields.trace_prism_transport(context, approved_native=True, detector_te1=1.1, **selection)
                    te1.assert_not_called()
                    with self.assertRaisesRegex(ValueError, "working voltage bounds"):
                        fields.trace_prism_transport(context, approved_native=True, detector_te1=.5, **selection)
                    mirror_bounds(-7.)
                    te1.return_value = dict(direction, mirror_voltages_v=[0., -8, 17, 22, 32])
                    with self.assertRaisesRegex(ValueError, "does not bind the selected drift"):
                        fields.trace_prism_transport(context, approved_native=True, detector_te1=.5, **selection)
                    self.assertEqual(calls, [])
                    te1.return_value = direction
                    te1_expected = [0., -7.75, 16.8, 22., 31.1]
                    expected_plane_records = 57
                    result = fields.trace_prism_transport(context, approved_native=True, detector_te1=.5,
                                                          max_plane_records=57, **selection)
                self.assertEqual(result["mirror_voltages_v"], te1_expected)
                self.assertEqual(result["te1_coordinate"], .5)

            verify_te1()
            publish.assert_called_once()
        log = self.root / "native.log"
        log.write_text("TRACE: detector_crossing ion=1 t=1 x=0 y=0 z=0\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "no bound detector"):
            read_native_events([log], 1., [91], [1], detector_instance=None)

    def test_prism_fit_uses_two_observables_and_only_measured_voltage_pairs(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from msplatform.applications import mr_operating_point as operating

        design = operating.Design("assembly", "conditions")
        drift = operating.Workpoint("drift", design, operating.Step.DRIFT_PERIOD, "mirror")
        first_prism = operating.Workpoint("first", design, operating.Step.FIRST_PRISM, drift.run_id)
        model = read_current_physical_model(self.request["physical_model"]["path"]).document
        (self.root / "physical_model.json").write_text(json.dumps(model), encoding="utf-8")
        drift_result = self.root / "drift_period.json"
        drift_record = dict(reference_state=dict(charge_state=1), target_tangent_ratio_vy_over_vz=.27)
        drift_result.write_text(json.dumps(drift_record), encoding="utf-8")
        store = Mock()
        store.inspect_run.return_value = self.root
        store.claim_verified.return_value = nullcontext(self.root)
        options = dict(artifact_store=store, first_prism=first_prism,
            turn_y_tolerance_mm=.10, angle_tolerance_degrees=.01,
            maximum_trials=6, approved_native=True)
        origin_y = model["dual_stripe_l0"]["theory_function_coordinate_registration"]["function_y_zero_project_y_mm"]
        requested = []

        def trace(context, *, trial_prism_biases_v, **inputs):
            p1, p2 = trial_prism_biases_v
            self.assertIs(inputs["drift"], drift)
            self.assertTrue(inputs["approved_native"])
            prefix = options.get("recorded_trials", ())
            index = len(requested)
            self.assertEqual(inputs.get("recorded_trial_reference"), prefix[index] if index < len(prefix) else None)
            requested.append((p1, p2))
            return {"trajectory": len(requested), "trajectory_asset_id": "sealed", "prism_biases_v": [p1, p2],
                    "observation": {
                "positive_mirror_turn_y_mm": origin_y + 2.4*(p1-139.) + .15*(p2+139.25),
                "tangent_ratio_vy_over_vz": .27 + .001*(p1-139.) - .003*(p2+139.25),
            }}

        with (patch.object(operating, "hold_published_workpoint",
                           side_effect=lambda _store, run: nullcontext({"drift": drift, "first": first_prism}[run])),
              patch.object(operating, "second_prism_seed", return_value=(140., SimpleNamespace(prism_bias_v=-140.)))
              as seed,
              patch.object(operating, "publish_second_prism_workpoint", return_value="sealed-fit") as publish,
              patch.object(fields, "trace_prism_transport", side_effect=trace) as measured):
            drift_result.write_text(json.dumps(dict(drift_record, target_tangent_ratio_vy_over_vz=None)),
                                    encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "positive Mirror-Stripe target"):
                fields.fit_prism_transport(SimpleNamespace(), **options)
            measured.assert_not_called()
            drift_result.write_text(json.dumps(drift_record), encoding="utf-8")
            options["recorded_trials"] = [{"manifest": {"sha256": marker * 64}, "product_id": "trajectory"}
                                          for marker in ("a", "b")]
            with self.assertRaisesRegex(ValueError, "within the total trial budget"):
                fields.fit_prism_transport(SimpleNamespace(), **dict(options, maximum_trials=1))
            measured.assert_not_called()
            self.assertEqual(fields.fit_prism_transport(SimpleNamespace(), **options), "sealed-fit")
            seed.assert_called_once_with(store, first_prism)
            self.assertEqual(requested[:2], [(140., -140.), (141.4, -140.)])
            self.assertNotIn("recorded_trial_reference", measured.call_args_list[2].kwargs)
            self.assertEqual(publish.call_args.args, (store, first_prism))
            self.assertAlmostEqual(publish.call_args.kwargs["targets"]["signed_low_field_angle_degrees"], 15.109575122340466)
            pair = requested[publish.call_args.kwargs["trajectory_reference"] - 1]
            self.assertAlmostEqual(pair[0], 139., places=2)
            self.assertAlmostEqual(pair[1], -139.25, places=2)
            self.assertEqual(len(requested), len(set(requested)))

            requested.clear()
            continuation = dict(continuation_run_id='a' * 32, continuation_stamp='20261212_101500')
            ids = [fields._prism_continuation_trial_id(continuation['continuation_run_id'],
                    continuation['continuation_stamp'], index) for index in range(1, 7)]
            store.native_run_status.side_effect = lambda run_id: {'state': 'ready'} if run_id in ids[:2] else None
            options.pop('recorded_trials')
            automatic = []

            def automatic_trace(context, *, trial_prism_biases_v, **inputs):
                index = len(automatic)
                automatic.append(inputs['continuation_trial_run_id'])
                self.assertEqual(inputs.get('recorded_trial_reference'),
                                 {'manifest': ids[index], 'product_id': 'trajectory'} if index < 2 else None)
                p1, p2 = trial_prism_biases_v
                requested.append((p1, p2))
                return {'trajectory': len(requested), 'trajectory_asset_id': 'sealed', 'prism_biases_v': [p1, p2],
                        'observation': {'positive_mirror_turn_y_mm': origin_y + 2.4*(p1-139.) + .15*(p2+139.25),
                                        'tangent_ratio_vy_over_vz': .27 + .001*(p1-139.) - .003*(p2+139.25)}}

            def recover(_held, _store, run_id):
                return {'manifest': run_id, 'product_id': 'trajectory'} if run_id in ids[:2] else None

            with (patch.object(fields, '_recover_prism_continuation_trial', side_effect=recover),
                  patch.object(operating, 'publish_second_prism_workpoint', return_value='sealed-fit')):
                measured.side_effect = automatic_trace
                self.assertEqual(fields.fit_prism_transport(SimpleNamespace(), **dict(options, **continuation)),
                                 'sealed-fit')
            self.assertEqual(automatic, ids[:len(automatic)])

            store.native_run_status.side_effect = lambda _run_id: None
            measured.side_effect = trace
            with patch.object(operating, "publish_second_prism_workpoint", return_value="sealed-fit") as measure_only:
                for cap, expected in ((1, 1), (2, 2), (3, 3), (4, 4)):
                    with self.subTest(measured_cap=cap):
                        requested.clear()
                        self.assertEqual(fields.fit_prism_transport(SimpleNamespace(), **dict(
                            options, **continuation, maximum_trials=cap,
                            turn_y_tolerance_mm=None, angle_tolerance_degrees=None)), "sealed-fit")
                        self.assertEqual(len(requested), expected)
                        self.assertEqual(len(requested), len(set(requested)))
                        self.assertEqual(measure_only.call_args.kwargs["trajectory_reference"], expected)
                        self.assertIsNone(measure_only.call_args.kwargs["tolerances"])
            requested.clear()
            with self.assertRaisesRegex(ValueError, "paired positive finite criteria"):
                fields.fit_prism_transport(SimpleNamespace(), **dict(
                    options, **continuation, turn_y_tolerance_mm=None))
            self.assertEqual(requested, [])
            with patch.object(fields, "trace_prism_transport", side_effect=ValueError("incomplete native trace")):
                with self.assertRaisesRegex(ValueError, "incomplete native trace"):
                    fields.fit_prism_transport(SimpleNamespace(), **dict(options, **continuation,
                        turn_y_tolerance_mm=None, angle_tolerance_degrees=None))
            store.native_run_status.side_effect = lambda run_id: {'state': 'ready'} if run_id == ids[1] else None
            measured.reset_mock()
            with self.assertRaisesRegex(ValueError, 'gap in its exact trial stages'):
                fields.fit_prism_transport(SimpleNamespace(), **dict(options, **continuation))
            measured.assert_not_called()
            store.native_run_status.side_effect = None
            measured.side_effect = trace
            options['recorded_trials'] = [{'manifest': {'sha256': marker * 64}, 'product_id': 'trajectory'}
                                          for marker in ('a', 'b')]

            requested.clear()
            steady = dict(options, drive={"groups": {}}, oa_electrodes={},
                          focused_input_asset="focused")
            family = ({"generation_sha256": "sealed-current"},)
            def bank_trace(context, *, trial_prism_biases_v, steady_prism_bank, **inputs):
                generation = "sealed-current" if inputs.get("recorded_trial_reference") else None
                self.assertIs(steady_prism_bank({}, "oa", required_generation=generation), family)
                return trace(context, trial_prism_biases_v=trial_prism_biases_v, **inputs)
            with patch.object(fields, "_hold_steady_prism_voltage_family", return_value=family) as bank:
                measured.side_effect = bank_trace
                self.assertEqual(fields.fit_prism_transport(SimpleNamespace(), **steady), "sealed-fit")
                self.assertGreater(len(requested), 2)
                bank.assert_called_once()
                self.assertEqual(bank.call_args.kwargs["required_generation"], "sealed-current")
                self.assertIs(bank.call_args.kwargs["first"], first_prism)
                requested.clear()
                bank.reset_mock()
                stopped = {"inventory_sha256": "proof"}
                self.assertEqual(fields.fit_prism_transport(
                    SimpleNamespace(), **dict(steady, stopped_regional_source=stopped)), "sealed-fit")
                self.assertIs(bank.call_args.kwargs["stopped_source"], stopped)
                self.assertEqual(bank.call_args.kwargs["seed"], (140., -140.))
                requested.clear()
                measured.side_effect = trace
                self.assertEqual(fields.fit_prism_transport(SimpleNamespace(), **dict(steady, drive={"pulse": {}})),
                                 "sealed-fit")
                bank.assert_called_once()
                self.assertFalse(any("steady_prism_bank" in call.kwargs for call in measured.call_args_list[-len(requested):]))
            requested.clear()
            measured.reset_mock()
            with self.assertRaisesRegex(ValueError, "no budget for a complete measured proposal"):
                fields.fit_prism_transport(SimpleNamespace(), **dict(options, maximum_trials=3))
            self.assertEqual(measured.call_count, 3)
            requested.clear()
            measured.reset_mock()

            def farther_target(context, *, trial_prism_biases_v, **inputs):
                trial = trace(context, trial_prism_biases_v=trial_prism_biases_v, **inputs)
                trial["observation"]["positive_mirror_turn_y_mm"] += 20.
                return trial

            measured.side_effect = farther_target
            with self.assertRaisesRegex(ValueError, "no budget for a complete measured proposal"):
                fields.fit_prism_transport(SimpleNamespace(), **options)
            self.assertEqual(len(requested), 6)
            self.assertEqual(requested[:3], [(140., -140.), (141.4, -140.), (140.,-141.4)])
            accepted_centers = [requested[0], *requested[3:]]
            for center, candidate in zip(accepted_centers[:-1], accepted_centers[1:], strict=True):
                for before, after in zip(center, candidate, strict=True):
                    self.assertLessEqual(abs(after - before), .01 * max(abs(before), 1.) + 1.e-12)
                self.assertTrue(all(before != after for before, after in zip(center, candidate, strict=True)))
            self.assertEqual(len(set(requested)), len(requested))
            measured.side_effect = lambda context, *, trial_prism_biases_v, **inputs: {
                "prism_biases_v": list(trial_prism_biases_v),
                "observation": {
                "positive_mirror_turn_y_mm": origin_y + trial_prism_biases_v[0] - 130.,
                "tangent_ratio_vy_over_vz": .27,
            }}
            with self.assertRaisesRegex(ValueError, "do not independently control"):
                fields.fit_prism_transport(SimpleNamespace(), **options)

            measured.side_effect = None
            measured.return_value = {"observation": {}, "prism_biases_v": [141., -140.]}
            with self.assertRaisesRegex(ValueError, "different voltage pair"):
                fields.fit_prism_transport(SimpleNamespace(), **options)
            self.assertEqual(publish.call_count, 4)

            measured.return_value = {"trajectory": "seed", "prism_biases_v": [140., -140.],
                "observation": {"positive_mirror_turn_y_mm": origin_y, "tangent_ratio_vy_over_vz": .27}}
            with self.assertRaisesRegex(ValueError, "prefix extends beyond the accepted solution"):
                fields.fit_prism_transport(SimpleNamespace(), **options)
            self.assertEqual(publish.call_count, 4)
            options["recorded_trials"] = options["recorded_trials"][:1]

            # Use two-sided angle, not a symmetric window on the tangent ratio.
            import math
            angle = math.degrees(math.atan(.27))
            measured.side_effect = None
            for sign in (-1, 1):
                for margin in (-1.e-9, 1.e-9):
                    trial_ratio = math.tan(math.radians(angle + sign * (.01 + margin)))
                    measured.reset_mock()
                    measured.return_value = {"trajectory": "seed", "prism_biases_v": [140., -140.],
                        "observation": {"positive_mirror_turn_y_mm": origin_y, "tangent_ratio_vy_over_vz": trial_ratio}}
                    if margin < 0:
                        self.assertEqual(fields.fit_prism_transport(SimpleNamespace(),
                            **dict(options, maximum_trials=1)), "sealed-fit")
                    else:
                        with self.assertRaisesRegex(ValueError, "no budget for a complete measured proposal"):
                            fields.fit_prism_transport(SimpleNamespace(), **dict(options, maximum_trials=1))
                    self.assertEqual(measured.call_count, 1)

    def test_prism_fit_counts_historical_flights_without_reusing_their_measurements(self):
        from unittest.mock import Mock
        from msplatform.applications import mr_condition_sources

        design = operating.Design('assembly', 'conditions')
        drift = operating.Workpoint('drift', design, operating.Step.DRIFT_PERIOD, 'mirror')
        first = operating.Workpoint('first', design, operating.Step.FIRST_PRISM, drift.run_id)
        model = read_current_physical_model(self.request['physical_model']['path']).document
        (self.root / 'physical_model.json').write_text(json.dumps(model), encoding='utf-8')
        (self.root / 'drift_period.json').write_text(json.dumps(dict(
            reference_state=dict(charge_state=1), target_tangent_ratio_vy_over_vz=.27,
            reference_particle_id=1)), encoding='utf-8')
        (self.root / 'run_manifest.json').write_text('{}', encoding='utf-8')
        birth = self.root / 'birth.json'
        birth.write_text('{}', encoding='utf-8')
        clock = self.root / 'clock.json'
        clock.write_text('{}', encoding='utf-8')
        old_clock = self.root / 'old-runtime' / 'clock.json'
        old_clock.parent.mkdir()
        old_clock.write_text('{}', encoding='utf-8')
        author = self.root / 'author.json'
        author.write_text(json.dumps(dict(composition_plan=self.request['composition_plan'],
                                          physical_model=self.request['physical_model'])), encoding='utf-8')
        source = file_record(author)
        birth_record, clock_record = file_record(birth), file_record(clock)
        drift_manifest = file_record(self.root / 'run_manifest.json')
        commitments = [source, self.request['composition_plan'], self.request['physical_model'],
                       birth_record, clock_record, drift_manifest]
        shared_source = file_record(self.root / 'run_manifest.json')
        controls = dict(action='trace_prism_transport', drive={'groups': {}}, propagation={}, numerics={},
                        plane_tolerance_mm=1e-8, reference_particle_id=1, mirror_turn={'frame_id': 'mr'})
        references, requests = [], {}
        for index in range(11):
            request = self.root / f'prior-{index}.json'
            recorded_inputs = (commitments if index == 0 else
                               [file_record(old_clock) if record is clock_record else record
                                for record in commitments])
            request.write_text(json.dumps(dict(payload=controls, capacity=dict(
                commitment_inputs=recorded_inputs, source_references=[dict(manifest_record=shared_source)]))),
                encoding='utf-8')
            reference = dict(manifest=dict(path=str(request)), product_id='trajectory')
            references.append(reference)
            requests[str(request)] = request
        original = SimpleNamespace(reference=references[0], metadata={'clock': {'clock_epoch_id': 'clock'}})
        trajectories = {str(self.root / f'prior-{i}.json'): SimpleNamespace(metadata={
            'clock': {'clock_epoch_id': 'clock'}, 'prism_biases_v': [130. + i, -140.]})
                        for i in range(1, 11)}
        store = Mock()
        store.inspect_run.return_value = self.root
        store.claim_verified.return_value = nullcontext(self.root)
        options = dict(artifact_store=store, first_prism=first, maximum_trials=20, approved_native=True,
            turn_y_tolerance_mm=.10, angle_tolerance_degrees=.01, historical_trials=references[1:],
            initial_voltages_v=(145., -140.), field_request={'source_request': source}, source_record=birth_record,
            clock_records={'epoch': clock_record}, drive=controls['drive'], propagation=controls['propagation'],
            numerics=controls['numerics'], plane_tolerance_mm=controls['plane_tolerance_mm'])
        origin_y = model['dual_stripe_l0']['theory_function_coordinate_registration']['function_y_zero_project_y_mm']

        def enter(_stack, _store, record, **_kwargs):
            request = requests[record['path']]
            return record, {'inputs': {'execution_request': {'path': str(request)}}}, None, None, None

        def history(_held, _store, reference, **_kwargs):
            return trajectories[reference['manifest']['path']], 'historical-asset'

        with (patch.object(operating, 'hold_published_workpoint',
                           side_effect=lambda _store, run: nullcontext({'drift': drift, 'first': first}[run])),
              patch.object(operating, '_hold_workpoint_result', return_value=nullcontext((first, original))),
              patch.object(operating, 'hold_first_prism_trajectory', side_effect=history),
              patch.object(mr_condition_sources, 'enter_native_stage', side_effect=enter),
              patch.object(operating, 'second_prism_seed', return_value=(140., SimpleNamespace(prism_bias_v=-140.))),
              patch.object(operating, 'publish_second_prism_workpoint', return_value='sealed') as publish,
              patch.object(fields, 'trace_prism_transport', return_value=dict(trajectory='new',
                  prism_biases_v=[145., -140.], observation=dict(positive_mirror_turn_y_mm=origin_y,
                                                               tangent_ratio_vy_over_vz=.27))) as trace):
            self.assertEqual(fields.fit_prism_transport(None, **options), 'sealed')
            self.assertEqual(trace.call_count, 1)
            self.assertEqual(trace.call_args.kwargs['trial_prism_biases_v'], (145., -140.))
            self.assertEqual(publish.call_args.kwargs['trajectory_reference'], 'new')
            trace.reset_mock()
            spent = {'manifest': {'path': str(self.root / 'failed' / 'run_manifest.json')},
                     'voltages_v': [145., -140.]}
            def fresh_trace(_context, *, trial_prism_biases_v, **_kwargs):
                return dict(trajectory='fresh', prism_biases_v=list(trial_prism_biases_v),
                            observation=dict(positive_mirror_turn_y_mm=origin_y, tangent_ratio_vy_over_vz=.27))
            with (patch.object(fields, '_hold_spent_prism_trial',
                    return_value=(spent['manifest']['path'], (145., -140.), 'F' * 64)) as charge,
                  patch.object(fields, '_prism_trial_field', return_value=({}, 'E' * 64))):
                trace.side_effect = fresh_trace
                for _ in range(2):
                    self.assertEqual(fields.fit_prism_transport(None, **dict(options, spent_trials=[spent])), 'sealed')
                    self.assertEqual(trace.call_args.kwargs['trial_prism_biases_v'], (142.5, -140.))
                self.assertEqual(charge.call_count, 2)
                trace.reset_mock()
                with patch.object(fields, '_prism_trial_field', side_effect=lambda pair, *_:
                        ({}, ('F' if tuple(pair) == (142.5, -140.) else 'E') * 64)):
                    self.assertEqual(fields.fit_prism_transport(None, **dict(options, spent_trials=[spent])), 'sealed')
                    self.assertEqual(trace.call_args.kwargs['trial_prism_biases_v'], (141.25, -140.))
                trace.reset_mock()
                with self.assertRaisesRegex(ValueError, 'exhausted'):
                    fields.fit_prism_transport(None, **dict(options, spent_trials=[spent], maximum_trials=11))
                trace.assert_not_called()
                with self.assertRaisesRegex(ValueError, 'already included'):
                    fields.fit_prism_transport(None, **dict(options, spent_trials=[spent, spent]))
                trace.assert_not_called()

                continuation = dict(continuation_run_id='a' * 32, continuation_stamp='20261212_101500')
                failed_id = fields._prism_continuation_trial_id('a' * 32, '20261212_101500', 12)
                store.native_run_status.side_effect = lambda run_id: {'state': 'failed'} if run_id == failed_id else None
                with patch.object(fields, '_recover_prism_continuation_trial',
                                  side_effect=ValueError('native Fly already failed; flight is charged')):
                    for _ in range(2):
                        with self.assertRaisesRegex(ValueError, 'already failed'):
                            fields.fit_prism_transport(None, **dict(options, spent_trials=[spent], **continuation))
                        trace.assert_not_called()
                store.native_run_status.side_effect = None
                trace.reset_mock()
                store.native_run_status.return_value = None
                trace.side_effect = RuntimeError('Stopped Fly had no complete observation')
                with patch.object(fields, '_recover_prism_continuation_trial', return_value=None):
                    with self.assertRaisesRegex(RuntimeError, 'no complete observation'):
                        fields.fit_prism_transport(None, **dict(options, spent_trials=[spent], **continuation))
                self.assertEqual(trace.call_count, 1)
                self.assertEqual(trace.call_args.kwargs['continuation_trial_run_id'], failed_id)
                trace.reset_mock()
                trace.side_effect = None
                trace.return_value = dict(trajectory='new', prism_biases_v=[145., -140.],
                    observation=dict(positive_mirror_turn_y_mm=origin_y, tangent_ratio_vy_over_vz=.27))
            with self.assertRaisesRegex(ValueError, 'already flown'):
                fields.fit_prism_transport(None, **dict(options, initial_voltages_v=(131., -140.)))
            trace.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'exhausted'):
                fields.fit_prism_transport(None, **dict(options, maximum_trials=10))
            trace.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'starting voltage pair'):
                fields.fit_prism_transport(None, **dict(options, initial_voltages_v=None))
            with self.assertRaisesRegex(ValueError, 'voltage pairs must be unique'):
                fields.fit_prism_transport(None, **dict(options, historical_trials=references[1:2] * 2))
            with self.assertRaisesRegex(ValueError, 'within the total trial budget'):
                fields.fit_prism_transport(None, **dict(options, maximum_trials=9))
            trace.assert_not_called()
            trajectories[str(self.root / 'prior-1.json')].metadata['clock'] = {'clock_epoch_id': 'other'}
            with self.assertRaisesRegex(ValueError, 'source or clock'):
                fields.fit_prism_transport(None, **options)
            trace.assert_not_called()

    def test_exact_prism_continuation_uses_store_state_and_sealed_identity(self):
        from unittest.mock import Mock
        from msplatform.applications import mr_condition_sources

        run_id = fields._prism_continuation_trial_id('a' * 32, '20261212_101500', 11)
        self.assertEqual(run_id, '20261212_101500__sim__simion__p2-' + 'a' * 32 + '-11')
        for args in (('A' * 32, '20261212_101500', 1), ('a' * 32, 'invalid', 1),
                     ('a' * 32, '20261212_101500', 0)):
            with self.assertRaises(ValueError):
                fields._prism_continuation_trial_id(*args)

        root = self.root / 'asset'
        stage = root / 'runs' / run_id
        stage.mkdir(parents=True)
        manifest_path = stage / 'run_manifest.json'
        manifest_path.write_text('{}', encoding='utf-8')
        request = stage / 'execution_request.json'
        request.write_text(json.dumps({'payload': {'continuation_trial_run_id': run_id,
            'continuation_trial_voltages_v': [140., -140.]}}), encoding='utf-8')
        completion = stage / 'results' / 'execution_completion.json'
        completion.parent.mkdir()
        completion.write_text(json.dumps({'writer_completion': {'operations': [
            {'operation_id': 'fly'}]}}), encoding='utf-8')
        manifest = {'inputs': {'execution_request': {'path': str(request)}},
                    'outputs': [file_record(completion)]}
        store = Mock()
        status = {'path': root, 'state': 'ready'}
        store.native_run_status.return_value = status
        with (ExitStack() as held, patch.object(mr_condition_sources, 'enter_native_stage',
                return_value=(file_record(manifest_path), manifest, None, None, None)),
              patch.object(mr_condition_sources, 'registered_native_manifest_record',
                return_value=file_record(manifest_path))):
            result = fields._recover_prism_continuation_trial(held, store, run_id)
            self.assertEqual(result['product_id'], 'trajectory')
            self.assertEqual(result['manifest']['path'], str(manifest_path))
            status['state'] = 'failed'
            with self.assertRaisesRegex(ValueError, 'already failed after native Fly'):
                fields._recover_prism_continuation_trial(held, store, run_id)
            completion.write_text(json.dumps({'writer_completion': {'operations': [
                {'operation_id': 'verify_tracing_iob'}]}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'failed before native Fly'):
                fields._recover_prism_continuation_trial(held, store, run_id)
            status['state'] = 'publishing'
            with self.assertRaisesRegex(ValueError, 'not stopped and sealed'):
                fields._recover_prism_continuation_trial(held, store, run_id)
            status['state'] = 'ready'
            request.write_text(json.dumps({'payload': {'continuation_trial_run_id': 'other'}}), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'sealed continuation identity'):
                fields._recover_prism_continuation_trial(held, store, run_id)

    def test_exact_prism_continuation_rejects_concurrent_native_stage_identity(self):
        from concurrent.futures import ThreadPoolExecutor
        from msplatform.storage import ArtifactStore

        store = ArtifactStore(self.root / 'continuation-store')
        run_id = fields._prism_continuation_trial_id('a' * 32, '20261212_101500', 11)

        def reserve_duplicate():
            other = ArtifactStore(store.root)
            with other.inplace_asset('native_stage', 'concurrent', run_id=run_id):
                self.fail('Duplicate native trial identity was admitted')

        with store.inplace_asset('native_stage', 'first', run_id=run_id):
            with ExitStack() as held, self.assertRaisesRegex(ValueError, 'not stopped and sealed'):
                fields._recover_prism_continuation_trial(held, store, run_id)
            with ThreadPoolExecutor(max_workers=1) as executor:
                with self.assertRaisesRegex(FileExistsError, 'native run identity already exists'):
                    executor.submit(reserve_duplicate).result(timeout=30)

    def test_spent_prism_flight_requires_stopped_fly_and_exact_native_settings(self):
        from unittest.mock import Mock
        from msplatform.adapters.simion import standalone_pa_response_set
        from msplatform.applications import mr_condition_sources, pa_family_store

        source = self.root / 'source.json'
        geometry = self.root / 'geometry.json'
        model = self.root / 'model.json'
        births = self.root / 'births.json'
        clock = self.root / 'clock.json'
        drift_manifest = self.root / 'run_manifest.json'
        for path in (geometry, model, births, clock, drift_manifest):
            path.write_text('{}', encoding='utf-8')
        source.write_text(json.dumps({'composition_plan': file_record(geometry),
                                     'physical_model': file_record(model)}), encoding='utf-8')
        source_record, birth_record, clock_record = map(file_record, (source, births, clock))
        commitments = [source_record, file_record(geometry), file_record(model), birth_record,
                       file_record(drift_manifest), clock_record]
        field_source = file_record(geometry)
        controls = dict(drive={'groups': {}}, propagation={}, numerics={}, plane_tolerance_mm=1e-8)
        inputs = dict(**controls, field_request={'source_request': source_record},
                      source_record=birth_record, clock_records={'epoch': clock_record}, oa_electrodes={})
        payload = dict(**controls, action='trace_prism_transport', reference_particle_id=1,
                       physical_sha256='F' * 64, regional_voltage_family={
                           'cache_key': 'A' * 64, 'generation_sha256': 'B' * 64, 'settings_v': [1., 2., 3.]})
        stage = self.root / 'failed-stage'
        stage.mkdir()
        request = stage / 'execution_request.json'
        completion = stage / 'results' / 'execution_completion.json'
        completion.parent.mkdir()
        manifest_path = stage / 'run_manifest.json'
        manifest_path.write_text('{}', encoding='utf-8')
        def save():
            request.write_text(json.dumps({'payload': payload, 'capacity': dict(commitment_inputs=commitments,
                source_references=[dict(manifest_record=field_source)])}), encoding='utf-8')
        save()
        completion.write_text(json.dumps({'writer_completion': {'operations': [dict(
            operation_id='fly', observation={'exit_confirmed': True})]}}), encoding='utf-8')
        manifest = dict(inputs={'execution_request': file_record(request)}, outputs=[file_record(completion)])
        baseline = dict(capacity={'source_references': [dict(manifest_record=field_source)]})
        generation = {'identity': {'geometry': {'authority': {'source': 'same'},
                                                'baseline_sha256': field_source['sha256']},
                                   'basis_namespace': {'phase': 'steady', 'axes': ['15', '16'],
                                      'voltages': [{'0': 0., '1': 0.}, {'0': 1., '1': 0.},
                                                   {'0': 0., '1': 1.}]}}}
        store = Mock()
        store.inspect_run.return_value = self.root
        drift = SimpleNamespace(run_id='drift')
        attempt = {'manifest': file_record(manifest_path), 'voltages_v': [145., -140.]}
        def enter(_held, _store, record, **kwargs):
            self.assertFalse(kwargs['ready'])
            return record, manifest, None, None, lambda *args, **kw: None

        with (ExitStack() as held, patch.object(mr_condition_sources, 'enter_native_stage', side_effect=enter),
              patch.object(pa_family_store, 'hold_store_pa_family_generation',
                           return_value=nullcontext(('asset', stage, generation))),
              patch.object(fields, '_prism_trial_field', return_value=({}, 'F' * 64)),
              patch.object(fields, 'transport_field_requests', return_value={'steady': {
                  'source': 'same', 'analyzer_voltages_v': [145., -140.]}}),
              patch.object(standalone_pa_response_set, 'affine_native_voltages', return_value=[1., 2., 3.])):
            result = fields._hold_spent_prism_trial(held, store, attempt, drift=drift,
                drift_result={'reference_particle_id': 1}, trace_inputs=inputs, first_request=baseline)
            self.assertEqual(result[1:], ((145., -140.), 'F' * 64))
            payload['regional_voltage_family']['settings_v'][0] = 9.
            save()
            with self.assertRaisesRegex(ValueError, 'native voltage settings'):
                fields._hold_spent_prism_trial(held, store, attempt, drift=drift,
                    drift_result={'reference_particle_id': 1}, trace_inputs=inputs, first_request=baseline)
            payload['regional_voltage_family']['settings_v'][0] = 1.
            payload['physical_sha256'] = 'E' * 64
            save()
            with self.assertRaisesRegex(ValueError, 'frozen physical source'):
                fields._hold_spent_prism_trial(held, store, attempt, drift=drift,
                    drift_result={'reference_particle_id': 1}, trace_inputs=inputs, first_request=baseline)
            payload['physical_sha256'] = 'F' * 64
            save()
            completion.write_text(json.dumps({'writer_completion': {'operations': [dict(
                operation_id='verify_tracing_iob', observation={'exit_confirmed': True})]}}), encoding='utf-8')
            manifest['outputs'] = [file_record(completion)]
            with self.assertRaisesRegex(ValueError, 'no confirmed stopped native Fly'):
                fields._hold_spent_prism_trial(held, store, attempt, drift=drift,
                    drift_result={'reference_particle_id': 1}, trace_inputs=inputs, first_request=baseline)

    def test_prism_triangles_slots_and_shield_clearance_use_the_current_design(self):
        model = read_current_physical_model(self.request["physical_model"]["path"]).document
        authority = geometry_authority(model)
        baseline = resolve_mr_geometry(model, accelerator_geometry_authority=authority)
        variant = copy.deepcopy(model)

        def scale(points, factor):
            center = [sum(point[i] for point in points)/3 for i in range(2)]
            return [[center[i] + factor*(point[i] - center[i]) for i in range(2)] for point in points]

        for electrode, factor in zip(variant["prisms"]["electrodes"], (.92, .86), strict=True):
            polygons = []
            for flat in electrode["polygons_yz_mm"]:
                points = scale(list(zip(flat[::2], flat[1::2], strict=True)), factor)
                polygons.append([value for point in points for value in point])
            electrode["polygons_yz_mm"] = polygons
        shields = {row["station"]: row for row in variant["prisms"]["ground_shields"]}
        slot = shields["accelerator_exit"]["rectangular_slots_mm"][0]["box"]
        slot[0], slot[3] = -2.6, 2.6
        shields["central_ground_left"]["cross_aperture"]["x_mm"] = [-1.6, 1.6]
        for shield in shields.values():
            shield["prism_clearance_polygon_yz_mm"] = scale(shield["prism_clearance_polygon_yz_mm"], 1.01)

        geometry = resolve_mr_geometry(variant, accelerator_geometry_authority=authority)
        for before, after in zip(baseline["prism_electrodes"], geometry["prism_electrodes"], strict=True):
            self.assertNotEqual(before["parts"], after["parts"])
        for before, after in zip(baseline["prism_ground_shields"], geometry["prism_ground_shields"], strict=True):
            self.assertEqual(after["prism_clearance_polygon_yz_mm"], shields[after["station"]]["prism_clearance_polygon_yz_mm"])
            self.assertNotEqual(before["prism_clearance_polygon_yz_mm"], after["prism_clearance_polygon_yz_mm"])
        actual = {row["station"]: row["beam_channel_x_mm"] for row in geometry["prism_ground_shields"]}
        self.assertEqual(actual, {"accelerator_exit": [-2.6, 2.6], "central_ground_left": [-1.6, 1.6]})
        self.assertEqual(geometry["two_prism_low_field_reference_section"]["transit_aperture_project_mm"]["x_mm"],
                         [-1.6, 1.6])

        # Zero clearance (the two triangles touch) still rejects.
        exact_triangle = variant["prisms"]["electrodes"][0]["polygons_yz_mm"][0]
        shields["accelerator_exit"]["prism_clearance_polygon_yz_mm"] = [list(point) for point in
            zip(exact_triangle[::2], exact_triangle[1::2], strict=True)]
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            resolve_mr_geometry(variant, accelerator_geometry_authority=authority)

    def test_p2_observer_uses_resolved_reference_interval_and_current_mirror_bounds(self):
        from copy import deepcopy
        from msplatform.inputs.mr_physical_model import read_current_physical_model

        model = read_current_physical_model(self.request["physical_model"]["path"]).document
        field = dict(two_prism_low_field_reference_section=dict(
            axis="z", open_project_z_interval_mm=[9., 11.], reference_plane_project_z_mm=10.,
            transit_aperture_project_mm=dict(x_mm=[-1, 1], y_mm=[0, 2])))
        first_plane, first = operating.second_prism_phase_origin_observation(
            model, field, frame_id="fixture", reference_particle_id=691)
        modified = deepcopy(model)
        modified["mirror"]["electrode_thicknesses_mm"][-1] += 11.
        field["two_prism_low_field_reference_section"].update(
            open_project_z_interval_mm=[10., 18.], reference_plane_project_z_mm=14.)
        second_plane, second = operating.second_prism_phase_origin_observation(
            modified, field, frame_id="fixture", reference_particle_id=691)
        self.assertEqual((first_plane.center_mm[2], second_plane.center_mm[2]), (10., 14.))
        self.assertAlmostEqual(second["mirror_regions"]["positive"]["z_max_mm"] -
                               first["mirror_regions"]["positive"]["z_max_mm"], 11.)
        self.assertAlmostEqual(second["mirror_regions"]["negative"]["z_min_mm"] -
                               first["mirror_regions"]["negative"]["z_min_mm"], -11.)
        self.assertEqual(second["target_half_oscillation_count"], first["target_half_oscillation_count"])
        field["two_prism_low_field_reference_section"]["reference_plane_project_z_mm"] = 18.
        with self.assertRaisesRegex(ValueError, 'resolved P2 reference section'):
            operating.second_prism_phase_origin_observation(
                modified, field, frame_id="fixture", reference_particle_id=691)

    def test_passive_plane_uses_the_existing_accepted_step_reader(self):
        from msplatform.adapters.simion.tracing_observations import read_plane_observations

        name = "negative_mirror_entrance"
        frame = "mr"
        definition = dict(schema_version=3, observation_id=name, source_instance_id="mr",
                          surface_id=name, particle_id=91, max_records=2)
        plane = dict(frame_id=frame, center_mm=[0., 0., -2.], normal=[0., 0., 1.])
        row = dict(observation_id=name, ion=1, particle_id=91, direction="inward", occurrence=1,
                   method="accepted_step_linear_interpolation", instrument_time_us=81,
                   step_start_instrument_time_us=80, step_end_instrument_time_us=82,
                   signed_distance_before_mm=1, signed_distance_after_mm=-1)
        for axis in "xyz":
            key = axis + "_mm"
            row[key] = -2 if axis == "z" else 0
            row["step_start_" + key] = -1 if axis == "z" else 0
            row["step_end_" + key] = -3 if axis == "z" else 0
            key = "v" + axis + "_mm_per_us"
            row[key] = row["step_start_" + key] = row["step_end_" + key] = -1 if axis == "z" else 0
        path = self.root / "one-crossing.log"
        path.write_text("PLANE_OBSERVATION_V1: " + " ".join(f"{k}={v}" for k, v in row.items()), encoding="utf-8")
        options = dict(plane_authority={name: plane}, native_frame_id=frame)
        result = read_plane_observations([path], [91], [1], [definition], **options)
        self.assertEqual(result["rows"][0]["z_mm"], -2.)
        with self.assertRaisesRegex(ValueError, "did not come from its declared particle"):
            read_plane_observations([path], [91], [1], [dict(definition, particle_id=92)], **options)
        with self.assertRaisesRegex(ValueError, "detector.*authority"):
            read_plane_observations([path], [91], [1], [dict(definition, schema_version=2)], **options)
        plane["center_mm"][-1] = -3.
        with self.assertRaisesRegex(ValueError, "passive plane step bracket"):
            read_plane_observations([path], [91], [1], [definition], **options)

    def test_measured_focus_updates_the_assembly_gap_without_moving_mr(self):
        original = json.loads(self.paths['composition_plan'].read_text(encoding='utf-8'))
        source_file = self.root / 'composition_plan.json'
        oa = next(row for row in original['composition']['instances']
                  if row['component_id'] == 'orthogonal_accelerator')
        mr = next(row for row in original['composition']['instances']
                  if row['component_id'] == 'multi_reflection_tof')
        edge = original['connection_checks'][0]
        transform = copy.deepcopy(oa['transform'])
        transform['translation_mm'] = [value + 2.0 * outward for value, outward in
            zip(transform['translation_mm'], edge['upstream_outward_normal'], strict=True)]
        focus_file = self.root / 'oa_focus.json'
        focus_file.write_text(json.dumps(dict(oa_pose=transform)), encoding='utf-8')
        design = operating.Design('geometry', 'inputs')
        point = operating.Workpoint('oa-focus', design, operating.Step.OA_FOCUS, None)
        inputs = self.root / 'inputs'
        inputs.mkdir()
        store = SimpleNamespace(inspect_run=lambda _: self.root, claim_verified=lambda asset:
                                nullcontext(inputs if asset == design.conditions_asset_id else self.root))
        with patch.object(operating, 'hold_published_workpoint', side_effect=lambda *_: nullcontext(point)):
            from msplatform.assembly.resolve_assembly import compile_assembly_layout
            scoped = compile_assembly_layout(original['composition'], original['components'], local_scope={
                'instance_ids': [oa['instance_id']],
                'research_scope': 'Standalone OA, no MR selected',
                'boundary_assumptions': 'Only the accelerator is selected',
            })
            self.assertEqual(scoped['scope']['connection_ids'], [])
            source_file.write_text(json.dumps(scoped), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'requires a full parent assembly'):
                operating.resolve_focused_assembly(store, point)
            source_file.write_text(json.dumps(original), encoding='utf-8')
            fitted = operating.resolve_focused_assembly(store, point)
            self.assertEqual(fitted['components'], original['components'])
            self.assertIn(mr, fitted['composition']['instances'])
            self.assertAlmostEqual(fitted['connection_checks'][0]['gap_mm'], edge['gap_mm'] - 2.0)
            self.assertEqual(json.loads(source_file.read_text(encoding='utf-8')), original)
            changed = self.root / 'focused_composition_plan.json'
            changed.write_text(json.dumps(fitted), encoding='utf-8')
            (self.root / 'run_manifest.json').write_text('{}', encoding='utf-8')
            sources = {'composition_plan': file_record(changed)}
            for key in ('physical_model', 'numerical_contract', 'oa_component_contract', 'oa_provider_plan'):
                source = inputs / (key + '.json')
                source.write_text('{}', encoding='utf-8')
                sources[key] = file_record(source)
            with ExitStack() as held:
                self.assertEqual(hold_focused_mirror_sources(held, store, sources, run=point.run_id)[0], design)
            with ExitStack() as held, self.assertRaisesRegex(ValueError, 'sealed OA focus inputs'):
                hold_focused_mirror_sources(held, store, dict(sources, physical_model=file_record(changed)), run=point.run_id)
            with ExitStack() as held, self.assertRaisesRegex(ValueError, 'differs from the measured OA mount'):
                hold_focused_mirror_sources(held, store, dict(sources, composition_plan=file_record(source_file)), run=point.run_id)
            request = dict(self.request, role='mr_geometry_mirror_response_field_request',
                           response_groups=['B', 'C', 'D', 'E'], basis_normalization_v=10000.,
                           numerical_contract=self.request['physical_model'], maximum_committed_new_bytes=10**14)
            request['resource_limits'] = dict(
                automatic_retry_count=0, wall_clock_seconds_by_solver={"simion": 300},
                transient_run_directory_bytes=2**40, process_tree_working_set_bytes=2**32,
                minimum_system_available_memory_bytes=2**30, compact_final_retained_bytes=2**38)
            request.pop('exact_k_manifest')
            before = initial.compile_geometry_mirror_responses(request)['plans']['B']['candidate_authority']
            focused_request = dict(request, composition_plan=file_record(changed))
            after = initial.compile_geometry_mirror_responses(focused_request)
            origin = after['plans']['B']['candidate_authority']['assembly']['accelerator_iob_origin_mm']
            delta = [a - b for a, b in zip(origin, before['assembly']['accelerator_iob_origin_mm'], strict=True)]
            for actual, expected in zip(delta, edge['upstream_outward_normal'], strict=True):
                self.assertAlmostEqual(actual, 2.0 * expected)
            author = self.root / 'request.json'
            author.write_text(json.dumps(focused_request), encoding='utf-8')
            member = native.compile_request(dict(schema_version=1, role='mr_mirror_response_member_request',
                                                  source_request=file_record(author), response_group='B'))
            self.assertEqual(member['levels'], after['plans']['B']['levels'])
            self.assertEqual(member['candidate_authority'], after['plans']['B']['candidate_authority'])
            self.assertFalse(member['fly_authorized'])
            oa_drive = {row['component_electrode_id']: 0. for row in before['component_voltages_v']
                        if row['component_namespace'] == 'accelerator'}
            repeller = before['assembly']['accelerator_resolved_electrodes']['repeller']['component_electrode_id']
            oa_drive[repeller] = 123.25
            voltages = [0.] * 20
            voltages[1] = voltages[6] = 345.125
            voltages[15] = 55.375
            flight_plan = initial.compile_geometry_transport_field(focused_request, analyzer_voltages_v=voltages,
                oa_voltages_v=oa_drive, detector_voltage_v=21.875)
            self.assertEqual(flight_plan['candidate_authority']['analyzer_electrode_voltages_v'], voltages)
            self.assertEqual(flight_plan['candidate_authority']['assembly']['accelerator_iob_origin_mm'], origin)
            self.assertEqual(flight_plan['window_labels'], member['window_labels'])
            self.assertFalse(flight_plan['diagnostic_ground_oa_detector'])
            for value in ('123.25', '345.125', '55.375', '21.875'):
                self.assertIn(value, flight_plan['levels']['parent']['gem'])
            self.assertFalse(flight_plan['fly_authorized'])
            from msplatform.adapters.simion.native_system_geometry import build_static_c0_gem
            from msplatform.components.multi_reflection_tof.assembly_interface import project_electrode_groups

            groups = project_electrode_groups(flight_plan["resolved_geometry"])
            with self.assertRaisesRegex(ValueError, "unique ordered physical electrode groups"):
                build_static_c0_gem(
                    flight_plan["resolved_geometry"], flight_plan["candidate_authority"],
                    flight_plan["levels"]["parent"], boundary_mode="grounded_enclosure",
                    collision_electrode_groups=(groups[0], (groups[1][0], groups[1][0])),
                )
            occupied, occupancy = build_static_c0_gem(
                flight_plan["resolved_geometry"], flight_plan["candidate_authority"], flight_plan["levels"]["parent"],
                boundary_mode="grounded_enclosure", collision_electrode_groups=groups,
            )
            self.assertEqual(occupancy["outer_ground_faces"], [])
            parent = flight_plan["levels"]["parent"]
            self.assertEqual(parent["pitch_mm"], [0.5, 1, 1])
            self.assertEqual(occupancy["pitch_mm"], [0.5, 1, 0.5])
            self.assertEqual(occupancy["dimensions"][2], 2 * parent["dimensions"][2] - 1)
            rings = [row for row in occupancy["oa_bodies"] if row["name"].startswith("oa_ring_")]
            self.assertEqual(len(rings), 15)
            frames = [row for row in occupancy["oa_bodies"] if row["name"].startswith(("oa_ring_", "oa_grid_frame_"))]
            sampled = occupancy["physical_samples"]
            self.assertEqual(len(sampled), 3 * len(frames))
            triples = iter(sampled)
            for frame, (low, high, hole) in zip(frames, zip(triples, triples, triples, strict=True), strict=True):
                self.assertEqual([low["electrode_id"], high["electrode_id"]],
                                 [frame["native_electrode_id"]] * 2)
                self.assertEqual(high["gu"], [*low["gu"][:2], low["gu"][2] + 1])
                self.assertEqual([low["metal"], high["metal"], hole["metal"]], [True, True, False])
                self.assertEqual(hole["gu"][1:], low["gu"][1:])
                self.assertLess(hole["gu"][0], low["gu"][0])
            for row in rings:
                lo, hi = row["box_mm"][2], row["box_mm"][5]
                for shift in (0.0, 0.25):
                    # Geometry can move off the parent lattice without moving
                    # or regenerating the field grid.
                    origin_z = parent["box_mm"][2]
                    pitch_z = occupancy["pitch_mm"][2]
                    self.assertGreaterEqual(math.floor((hi + shift - origin_z) / pitch_z)
                                            - math.ceil((lo + shift - origin_z) / pitch_z), 1)
            oa_local_shift = flight_plan["candidate_authority"]["assembly"]["accelerator_resolved_electrodes"][
                "local_to_pa_translation_mm"]
            self.assertEqual(occupancy["oa_project_offset_mm"], [a + b for a, b in zip(origin, oa_local_shift, strict=True)])
            exit_y, exit_z = fitted["connection_checks"][0]["upstream_center_mm"][1:]
            repeller_body = next(row["box_mm"] for row in occupancy["oa_bodies"] if row["name"] == "oa_repeller")
            enclosure_body = next(row["box_mm"] for row in occupancy["oa_bodies"] if row["name"] == "oa_enclosure")
            mechanics = flight_plan["resolved_geometry"]["accelerator_component_geometry"]
            self.assertAlmostEqual((repeller_body[1] + repeller_body[4]) / 2, exit_y)
            self.assertAlmostEqual(enclosure_body[2], exit_z)
            self.assertAlmostEqual(repeller_body[2] - exit_z,
                                   mechanics["local_repeller_z_mm"] - mechanics["local_exit_z_mm"])
            self.assertNotIn("grid_sheet", occupied)
            self.assertIn("oa_grid_frame_", occupied)
            self.assertIn("namespace=detector", occupied)
            self.assertNotIn("123.25", occupied)
            mapping = occupancy["collision_native_ids"]
            self.assertEqual(len({row["native_electrode_id"] for row in mapping}), len(mapping))
            self.assertEqual({row["component_namespace"] for row in mapping}, {"analyzer", "accelerator", "detector"})
            grounds = {row["electrode_group_id"]: row["native_electrode_id"] for row in mapping
                       if row["component_namespace"] == "analyzer"}
            ground_ids = [grounds[key] for key in (
                "central_ground", "positive_mirror_ground_shield", "negative_mirror_ground_shield")]
            self.assertEqual(len(set(ground_ids)), 3)
            self.assertTrue(all(f"e({native_id})" in occupied for native_id in ground_ids))
            self.assertNotIn("detector", grounds)  # detector is mounted separately, not duplicated
            repeller_id, = (row["native_electrode_id"] for row in mapping
                            if row["component_namespace"] == "accelerator" and row["component_electrode_id"] == repeller)
            self.assertIn(f"e({repeller_id})", occupied)
            changed_drive = copy.deepcopy(flight_plan["candidate_authority"])
            changed_drive["analyzer_electrode_voltages_v"] = [7] * 20
            for row in changed_drive["component_voltages_v"]:
                row["voltage_v"] = -9
            other, _ = build_static_c0_gem(flight_plan["resolved_geometry"], changed_drive,
                                         flight_plan["levels"]["parent"], boundary_mode="grounded_enclosure",
                                         collision_electrode_groups=groups)
            self.assertEqual(other, occupied)
            field_request = dict(schema_version=1, role="mr_geometry_transport_field_request",
                source_request=file_record(author), analyzer_voltages_v=voltages,
                oa_voltages_v={str(key): value for key, value in oa_drive.items()}, detector_voltage_v=21.875)
            admitted = native.compile_request(field_request)
            self.assertEqual(admitted["levels"], flight_plan["levels"])
            stage = self.root / "transport"
            frozen = stage / "inputs"
            frozen.mkdir(parents=True)
            (frozen / "source_request.json").write_bytes(author.read_bytes())
            (frozen / "request.json").write_text(json.dumps(field_request), encoding="utf-8")
            numerical_path = Path(focused_request["numerical_contract"]["path"])
            (frozen / "numerical_contract.json").write_bytes(numerical_path.read_bytes())
            native.prepare_run(admitted, stage)
            gem = next((stage / "simion/parent").glob("*.gem"))
            self.assertEqual(gem.read_text(encoding="utf-8"), flight_plan["levels"]["parent"]["gem"])
            bound = native.field_binding_spec(admitted, stage)
            self.assertEqual(bound["role"], "mrtof_native_scalar_field_binding")
            self.assertNotIn("instances", bound)
            self.assertFalse(bound["fly_authorized"])
            self.assertEqual(Path(bound["parent"]["pa_path"]), gem.with_name("c0_static.pa"))
            self.assertEqual([(row["level_label"], row["parent_label"]) for row in bound["refinement_windows"]],
                             [(label, admitted["levels"][label]["parent_label"])
                              for label in admitted["window_labels"]])
            from msplatform.applications.static_field_binding import load_binding, read_native_scalar_binding
            descriptor = stage / "results/field_binding.json"
            descriptor.parent.mkdir()
            descriptor.write_text(json.dumps(bound), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unsupported static COMSOL field binding"):
                load_binding(descriptor)
            levels = [bound["parent"], *bound["refinement_windows"]]
            # Inert payload identity fixture: no simulated field or native qualification.
            for level in levels:
                for name in ("pa_path", "surface_path"):
                    Path(level[name]).write_bytes(name.encode())
            paths = {Path(level[key]) for level in levels for key in (
                "pa_path", "surface_path", "voltage_authority_path", "geometry_authority_path", "numerical_plan_path"
            )} | {descriptor, frozen / "numerical_contract.json", frozen / "request.json"}
            manifest = stage / "run_manifest.json"
            sources = dict(status="success", project="multi_reflection_tof",
                           inputs={p.stem: file_record(p) for p in sorted(paths) if p.parent == frozen},
                           outputs=[file_record(p) for p in sorted(paths) if p.parent != frozen])
            manifest.write_text(json.dumps(sources), encoding="utf-8")
            scalar = read_native_scalar_binding(descriptor)
            self.assertEqual(scalar["records"]["scalar_pa"], file_record(Path(bound["parent"]["pa_path"])))
            self.assertEqual([row["name"] for row in scalar["refinement_windows"]],
                             [row["name"] for row in bound["refinement_windows"]])
            from msplatform.applications import mr_condition_sources
            with (patch.object(mr_condition_sources, "registered_native_manifest_record",
                               return_value=file_record(manifest)),
                  patch.object(mr_condition_sources, "enter_native_stage",
                               return_value=(None, sources, None, None, lambda *a, **kw: None)),
                  ExitStack() as held):
                mismatched = dict(field_request, source_request=file_record(source_file))
                with self.assertRaisesRegex(ValueError, "differs from the exact requested source or drive"):
                    fields.hold_transport_field(held, store, manifest, request=mismatched)
            oa_electrodes = {f"group_{i}": i for i in oa_drive}
            drive = dict(pulse=dict(mode="timed", time_us=80, width_us=5), clock=dict(clock_epoch_id="fixture"),
                        groups=dict(accelerator={group: dict(kind="pulse", off_voltage_v=0., on_voltage_v=oa_drive[i])
                                                 for group, i in oa_electrodes.items()}))
            field_manifests = dict(off=self.root / "off/run_manifest.json", on=manifest)
            steady_drive = dict(clock=drive["clock"], groups=dict(accelerator={
                group: dict(kind="static", voltage_v=oa_drive[i]) for group, i in oa_electrodes.items()}))
            self.assertEqual(fields.transport_field_requests(
                {k: field_request[k] for k in ("source_request", "analyzer_voltages_v", "detector_voltage_v")},
                drive=steady_drive, oa_instance="accelerator", oa_electrodes=oa_electrodes),
                {"steady": field_request})
            off_pa = self.root / "off/c0_static.pa"
            off_pa.parent.mkdir()
            off_pa.write_bytes(b"held OFF test payload")
            off = dict(scalar, sources=dict(scalar["sources"], scalar_pa=str(off_pa)),
                       records=dict(scalar["records"], scalar_pa=file_record(off_pa, "solver_native_binary")))
            composition = json.loads(changed.read_text(encoding="utf-8"))
            mr, = (row for row in composition["composition"]["instances"]
                   if row["component_id"] == "multi_reflection_tof")
            stations = ("first_prism_exit", "negative_mirror_entrance", "second_prism_entry")
            definitions = [dict(schema_version=3, observation_id=name, source_instance_id=mr["instance_id"],
                                surface_id=name, particle_id=91, max_records=2) for name in stations]
            from msplatform.contracts.rigid_transform import RigidTransform
            pose = RigidTransform.from_contract(mr["transform"])
            from msplatform.assembly.detector_surface import detector_surface_contains
            face, detector_plane = fields._transport_detector_plane(composition, scalar["geometry"], mr["instance_id"], pose)
            geometry_detector = scalar["geometry"]["detector"]
            self.assertEqual(face["electrode_id"], geometry_detector["id"])
            self.assertAlmostEqual(detector_plane.center_mm[2], geometry_detector["box"][5])
            self.assertEqual(detector_plane.frame_id, pose.from_frame_id)
            self.assertTrue(detector_surface_contains(face, face["center_mm"], plane_tolerance_mm=1e-9))
            physical_model = read_current_physical_model(Path(focused_request["physical_model"]["path"])).document
            planes = operating.prism_transport_observation_planes(physical_model, frame_id=pose.from_frame_id)
            trace_geometry = dict(role="simion_assembly_pulse_geometry", composition_plan=composition,
                native_frame_id=pose.to_frame_id, ideal_surface_projections=[],
                passive_observation_planes={mr["instance_id"]: {
                    name: pose.transform_plane(plane) for name, plane in planes.items()}})
            trace_plan = dict(rows=[dict(particle_id=91, instrument_time_us=78, particle_birth_time_us=12,
                              velocity_x_m_s=1000, velocity_y_m_s=0, velocity_z_m_s=0)],
                              absolute_deadlines_us_by_particle_id={91:104},
                              flight=dict(maximum_step_us=20, trajectory_quality=8, tracing_kind="assembly_pulse"),
                              observations=dict(plane_observations=definitions))
            common = {k: field_request[k] for k in ("source_request", "analyzer_voltages_v", "detector_voltage_v")}
            from msplatform.execution import native_artifact_controls, owner, stage_policy
            ctx = SimpleNamespace(**dict.fromkeys(
                ("workspace", "python_executable", "powershell_executable", "host_state_path",
                 "policy_path", "execution_root"), self.root), tools={"simion": author})
            field_work = self.root / "field-owner"
            field_work.mkdir()
            requests_seen = []

            def child(_, *, arguments, **kwargs):
                request = json.loads(Path(arguments["RequestPath"]).read_text(encoding="utf-8"))
                requests_seen.append(request)
                phase = arguments["RunId"].rsplit("__", 1)[-1]
                self.assertTrue(arguments["Approved"])
                self.assertEqual(kwargs["kind"], "field_simion")
                return dict(status="success", writers_confirmed=True,
                            manifest={"path": str(field_manifests[phase])})

            field_options = dict(artifact_store=store, focused_input_asset="sealed-field-input", field_request=common,
                                 drive=drive, oa_instance="accelerator", oa_electrodes=oa_electrodes)
            with (patch.object(owner, "standalone_native_store", return_value=nullcontext({})) as reserve,
                  patch.object(native_artifact_controls, "current_native_artifact_scope",
                               return_value={"work_directory": field_work}),
                  patch.object(stage_policy, "read_stage_policy", return_value=(
                      dict(limits=dict(transient_run_directory_bytes=2**50)), {})),
                  patch.object(fields, "run_provider", side_effect=child),
                  patch.object(fields, "hold_transport_field", return_value={}) as reread):
                with self.assertRaisesRegex(ValueError, "explicit native approval"):
                    fields.solve_transport_fields(ctx, **field_options)
                reserve.assert_not_called()
                self.assertEqual(fields.solve_transport_fields(ctx, **field_options, approved_native=True),
                                 field_manifests)
                self.assertEqual(reserve.call_args.kwargs["required_assets"], ("sealed-field-input",))
                self.assertEqual(requests_seen[-1], field_request)
                self.assertEqual([call.kwargs["request"] for call in reread.call_args_list], requests_seen)
                self.assertEqual(reserve.call_args.kwargs["budget"], sum(
                    native.compile_request(request)["committed_new_bytes"] for request in requests_seen))
                requests_seen.clear()
                reserve.reset_mock()
                self.assertEqual(fields.solve_transport_fields(ctx, **field_options,
                    field_manifests=field_manifests), field_manifests)
                reserve.assert_not_called()
                self.assertFalse(requests_seen)
                self.assertEqual(fields.solve_transport_fields(ctx, **field_options, approved_native=True,
                    field_manifests={"off": field_manifests["off"]}), field_manifests)
                self.assertEqual(requests_seen, [field_request])
                self.assertEqual(reserve.call_args.kwargs["budget"], admitted["committed_new_bytes"])
            resources = REPO / "src/msplatform/adapters/simion/resources"
            options = dict(drive=drive, trace_plan=trace_plan,
                native_sources={name:(resources/name).read_text(encoding="utf-8") for name in (
                    "rf_tracing.lua", "pulse_timing_hook.lua", "voltage_waveforms.lua",
                    "scalar_field_adapter.lua", "split_scalar_field.lua")})
            with patch.object(fields, "hold_transport_field", side_effect=[off, scalar]) as protect, ExitStack() as held:
                pair = fields.hold_transport_fields(held, store, field_manifests=field_manifests,
                        field_request=common, drive=drive, oa_instance="accelerator", oa_electrodes=oa_electrodes)
                collision_inputs, mesh = fields._transport_collision_inputs(pair[0])
                self.assertEqual(collision_inputs, fields._transport_collision_inputs(pair[1])[0])
                self.assertNotEqual(pair[0]["records"]["scalar_pa"], pair[1]["records"]["scalar_pa"])
                self.assertEqual(collision_inputs["gem"], occupied)
                self.assertEqual(collision_inputs["physical_samples"], sampled)
                self.assertEqual(collision_inputs["labels"], occupancy["collision_native_ids"])
                prepared = fields.plan_transport_pulse(scalar_fields=pair, trace_geometry=trace_geometry,
                                                       collision=mesh, **options)
                from msplatform.applications.simion_tracing_execution import _particle_observation_bindings

                authority = prepared["observations"]["plane_observation_authority"]
                self.assertEqual(set(authority), set(stations))
                self.assertTrue(all(set(row) == {"frame_id", "normal", "center_mm"} for row in authority.values()))
                bindings = _particle_observation_bindings(trace_plan, trace_geometry)
                self.assertEqual({key: (v["kind"], v["surface_id"]) for key, v in bindings.items()},
                                 {key: ("observation", key) for key in stations})
                self.assertEqual([row.args[2] for row in protect.call_args_list], list(field_manifests.values()))
                self.assertEqual(protect.call_args_list[0].kwargs["request"]["oa_voltages_v"],
                                 {str(i): 0. for i in oa_drive})
                self.assertEqual(protect.call_args_list[1].kwargs["request"], field_request)
                for phase in (off, scalar):
                    path = json.dumps(str(phase["sources"]["scalar_pa"]), ensure_ascii=False)
                    self.assertIn("scalar_pa = " + path, prepared["program"])
                from msplatform.io.manifest_records import file_record as native_record
                controller_path = self.root / "basis.pa0"
                member_path = controller_path.with_suffix(".pa1")
                for path in (controller_path, member_path):
                    path.write_bytes(b"file record fixture")
                candidate = dict(pair[0], fast_adjust_voltages_v=[100.],
                    sources=dict(pair[0]["sources"], scalar_pa=str(controller_path)),
                    records=dict(pair[0]["records"], scalar_pa=native_record(controller_path)))
                with self.assertRaisesRegex(ValueError, "exact ordered response members"):
                    fields.plan_transport_pulse(scalar_fields=(candidate, pair[1]),
                        trace_geometry=trace_geometry, collision=mesh, **options)
                candidate["fast_adjust_members"] = [native_record(member_path)]
                native_plan = fields.plan_transport_pulse(scalar_fields=(candidate, pair[1]),
                    trace_geometry=trace_geometry, collision=mesh, **options)
                self.assertTrue(native_plan["observations"]["native_fast_adjust"])
                self.assertIn(native_record(member_path), native_plan["field_records"])
                self.assertIn("fast_adjust_voltages_v = { 100 }", native_plan["program"])
                from msplatform.io.simion_surface_samples import write_surface_samples

                collision_root = self.root / "cached_collision"
                collision_root.mkdir()
                world = collision_root / "world.pa"
                witnesses = collision_root / "witness.parquet"
                state = collision_root / "state.json"
                definition_path = collision_root / "world.pa#"
                definition_surface = collision_root / "raw.pa-surf"
                artifact_paths = dict(source_record=world, surface_record=world.with_suffix(".pa-surf"),
                                      witness_record=witnesses, state_record=state)
                for path in (*artifact_paths.values(), definition_path, definition_surface):
                    if path != witnesses:
                        path.write_bytes(path.name.encode())
                write_surface_samples(witnesses, [(1, 2, 3, None, 0.125, None)])
                mount = dict(geometry_identity=file_record(gem), source_identity=file_record(frozen / "request.json"),
                    source_rows=[{}], run_directory=stage, native_path_resource=resources / "native_run_path.lua")
                files = {key:file_record(path) for key, path in artifact_paths.items()}
                with patch("msplatform.adapters.simion.tracing_workbench.render_restart_fly2",
                           return_value="particles{coordinates=0}"):
                    workbench = fields.plan_transport_workbench(prepared, carrier_records=files, **mount)
                workbench_spec = workbench.materializations[str(stage / "inputs/tracing_iob.lua")]
                self.assertIn("source_record={path=" + json.dumps(str(world), ensure_ascii=False), workbench_spec)
                self.assertIn("1_instance_seed.iob", workbench_spec)
                self.assertIn("x_mirror=true", workbench_spec)
                self.assertTrue(all(row["label"] in workbench_spec for row in sampled))
                self.assertEqual(workbench.operations[-1]["success_marker"], "ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS")
                owned = self.root / "owned"
                scratch = self.root / "scratch"
                scratch.mkdir()
                log_dir = owned / "logs"
                log_dir.mkdir(parents=True)
                phases = {}
                iob_path = owned / "simion/tracing/instrument.iob"
                phases["build_tracing_iob"] = ([str(iob_path)], None, "ASSEMBLY_PULSE_TRACING_IOB=PASS")
                phases["verify_tracing_iob"] = ([], None, "ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS")
                observed = []
                def child(phase, **kwargs):
                    outputs, surface, marker = phases[phase]
                    observed.append((phase, kwargs))
                    for output in [*outputs, *([surface] if surface else [])]:
                        path = Path(output)
                        path.write_bytes(b"1,2,3,nil,0.125,nil\n" if path.suffix == ".csv" else path.name.encode())
                    (log_dir / f"operation_{len(observed):04d}.stdout.log").write_text(marker, encoding="ascii")
                session = SimpleNamespace(run_dir=owned, input_dir=owned / "inputs", log_dir=log_dir,
                    context=SimpleNamespace(tools={"simion": owned / "not-a-real-solver.exe"}),
                    declare_file=lambda path, role: Path(path), canonical_path=Path, run_process=child,
                    expected_operation_ids=tuple(phases), native_work_directory=lambda: scratch)
                launch = dict(geometry_identity=mount["geometry_identity"], source_identity=mount["source_identity"],
                              source_rows=[{}], allow_asynchronous_io=None,
                              collision_product=dict(files, definition_record=file_record(definition_path, "solver_native_binary"),
                                definition_surface_record=file_record(definition_surface, "solver_native_binary")))
                bounds = prepared["capacity_floor"]
                self.assertEqual(bounds["transient_run_directory_bytes"], 16 * occupancy["nodes"])
                with self.assertRaisesRegex(ValueError, "array payload floor"):
                    fields.prepare_transport_workbench(session, prepared, **launch,
                        limits=dict(bounds, process_tree_working_set_bytes=bounds["process_tree_working_set_bytes"] - 1))
                self.assertEqual(observed, [])
                with patch("msplatform.adapters.simion.tracing_workbench.render_restart_fly2",
                           return_value="particles{coordinates=0}"):
                    iob, guards, contacts = fields.prepare_transport_workbench(session, prepared, **launch, limits=bounds)
                self.assertEqual(iob, iob_path)
                self.assertEqual(tuple(phase for phase, _ in observed), tuple(phases))
                self.assertTrue(all(step["arguments"][step["arguments"].index("lua") + 1]
                                    .startswith(str(session.input_dir / "native_sources")) for _, step in observed))
                frozen_helper = str(session.input_dir / "native_sources/native_run_path.lua")
                self.assertTrue(all(frozen_helper in step["arguments"] for _, step in observed[1:]))
                sealed_iob = file_record(iob, "solver_native_binary")
                reopened = observed[-1][1]["immutable_input_records"]
                for rows in (guards, reopened):
                    self.assertEqual([row for row in rows if row["path"] == str(iob)], [sealed_iob])
                self.assertTrue({str(off_pa), scalar["records"]["scalar_pa"]["path"]} <= {row["path"] for row in guards})
                self.assertEqual(len(prepared["field_records"]), 2 * sum(
                    int(row["records"]["surface"] is not None) + 1 for row in (scalar, *scalar["refinement_windows"])))
                mounted, definition, contact_geometry = contacts[1]
                raw_path = definition_path
                self.assertEqual(set(contacts), {1})
                self.assertEqual(definition, file_record(raw_path, "solver_native_binary"))
                self.assertEqual(mounted["source_record"]["path"], str(world))
                self.assertTrue(mounted["x_mirror"])
                self.assertEqual(mounted["placement"]["x_mm"], 0)
                self.assertFalse([row for row in guards if Path(row["path"]).is_relative_to(scratch)])
                self.assertIn(definition, observed[1][1]["immutable_input_records"])
                expected_label, = (row["native_electrode_id"] for row in occupancy["collision_native_ids"]
                                   if row["component_namespace"] == "detector")
                self.assertEqual(contact_geometry["electrode_mapping"],
                                 [dict(native_id=expected_label, instance_id=mr["instance_id"],
                                       electrode_group_id="detector")])
                self.assertFalse(list(owned.rglob("*.csv")))
                self.assertEqual([step["run_in_native_work"] for _, step in observed], [False, False])
                from msplatform.io.simion_surface_samples import read_surface_samples
                self.assertEqual(read_surface_samples(witnesses),
                                 [(1, 2, 3, None, 0.125, None)])
                self.assertIn(json.dumps(str(scratch / "world_surface.csv"), ensure_ascii=False),
                              (owned / "inputs/tracing_iob.lua").read_text(encoding="utf-8"))
                self.assertEqual(prepared["observations"]["native_instance_observations"]["slot_roles"], ["world"])
            manifest_record = file_record(manifest)

            def hold(records, *, outputs_only=False):
                allowed = sources["outputs"] if outputs_only else sources["inputs"].values()
                for record in records:
                    self.assertIn(record, allowed)
                    self.assertEqual(file_record(Path(record["path"])), record)

            from msplatform.applications import mr_condition_sources as stage_sources
            with (patch.object(stage_sources, "registered_native_manifest_record", return_value=manifest_record),
                  patch.object(stage_sources, "enter_native_stage",
                               return_value=(manifest_record, sources, None, None, hold)) as enter,
                  ExitStack() as held):
                field = fields.hold_transport_field(held, store, manifest, request=field_request)
                enter.assert_called_once_with(held, store, manifest_record, mode="native_static_field_provider", ready=True)
                self.assertEqual(field, scalar)
                with self.assertRaisesRegex(ValueError, "exact requested source or drive"):
                    fields.hold_transport_field(held, store, manifest,
                                                request=dict(field_request, detector_voltage_v=21.876))
                scalar_pa = Path(field["sources"]["scalar_pa"])
                scalar_pa.write_bytes(b"X" * scalar_pa.stat().st_size)
                with self.assertRaises(AssertionError):
                    fields.hold_transport_field(held, store, manifest, request=field_request)
            original_descriptor = descriptor.read_text(encoding="utf-8")
            altered = original_descriptor.replace('"name": "a"', '"name": "x"', 1)
            self.assertNotEqual(altered, original_descriptor)
            descriptor.write_text(altered, encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "native scalar descriptor SHA-256 changed"):
                read_native_scalar_binding(descriptor)
            with self.assertRaisesRegex(ValueError, "cannot publish collision instances"):
                native.field_binding_spec(dict(admitted, collision_instances=[{"role": "accelerator"}]), stage)
            (frozen / "request.json").write_text(json.dumps(dict(field_request, detector_voltage_v=21.876)),
                                                 encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "differs from its frozen request"):
                native.prepare_run(admitted, stage)
            with self.assertRaisesRegex(ValueError, 'every resolved conductor'):
                initial.compile_geometry_transport_field(focused_request, analyzer_voltages_v=voltages,
                    oa_voltages_v={repeller: 123.25}, detector_voltage_v=21.875)
            far_pose = dict(transform, translation_mm=[value - 400.0 * outward for value, outward in
                zip(oa['transform']['translation_mm'], edge['upstream_outward_normal'], strict=True)])
            focus_file.write_text(json.dumps(dict(oa_pose=far_pose)), encoding='utf-8')
            changed.write_text(json.dumps(operating.resolve_focused_assembly(store, point)), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'transport conductor oa_enclosure'):
                initial.compile_geometry_transport_field(dict(focused_request, composition_plan=file_record(changed)),
                    analyzer_voltages_v=voltages, oa_voltages_v=oa_drive, detector_voltage_v=21.875)
            transverse = next(i for i, extent in enumerate(edge['upstream_outward_normal']) if abs(extent) < 1e-12)
            transform['translation_mm'][transverse] += 10.0
            focus_file.write_text(json.dumps(dict(oa_pose=transform)), encoding='utf-8')
            shifted = operating.resolve_focused_assembly(store, point)
            shifted_edge, = shifted["composition"]["connections"]
            offset = shifted_edge["transverse_offset_mm"]
            self.assertAlmostEqual(abs(offset[transverse]), 10.0)
            self.assertAlmostEqual(sum(delta * normal for delta, normal in
                zip(offset, edge['upstream_outward_normal'], strict=True)), 0.0)

    def test_sampling_ownership_is_derived_on_the_same_physical_lattice(self):
        parent = dict(box_mm=[0, -2, -6, 4, 2, 6], pitch_mm=[1, 1, 1], dimensions=[5, 5, 13])
        local = dict(box_mm=[0, -1, -4, 2, 1, 4], pitch_mm=[.5, .5, .5], dimensions=[5, 5, 17],
                     parent_label='parent', name='center', active_box_mm=[[-2, 2], [-1, 1], [-3, 3]])
        member = dict(levels=dict(parent=parent, window_0=local), window_labels=['window_0'])
        plans = dict(plans={group: member for group in 'BCDE'})
        model = dict(mirror=dict(beam_slot_width_mm=2, theory_requirements=dict(
            real_3d_l0_voltage_family_profile=dict(axis_probe_y_mm=0))))
        author = self.root / 'focused_author.json'
        author.write_text(json.dumps({'physical_model': self.request['physical_model']}), encoding='utf-8')
        x, z = dict(start_mm=-1, step_mm=1, count=3), dict(start_mm=-6, step_mm=1, count=13)
        with patch.object(initial, 'compile_geometry_mirror_responses', return_value=plans), patch(
                'msplatform.inputs.mr_physical_model.read_current_physical_model', return_value=SimpleNamespace(document=model)):
            plan = plan_focused_mirror_sampling(author, x_grid=x, z_grid=z)
            self.assertEqual(plan['source_request'], file_record(author))
            self.assertEqual(plan['regional_ownership'], [dict(level_label=label, count=count)
                for label, count in (('parent', 3), ('window_0', 7), ('parent', 3))])
            with self.assertRaisesRegex(ValueError, 'not a native grid node'):
                plan_focused_mirror_sampling(author, x_grid=dict(x, step_mm=.5, count=5), z_grid=z)

    def test_focused_response_dispatches_the_sealed_request_and_lattice_without_rematerializing(self):
        from msplatform.storage import ArtifactStore

        model = read_current_physical_model(Path(self.request["physical_model"]["path"])).document
        numerical = copy.deepcopy(model)
        numerical["simion"]["numerical_profiles"]["native_static_field"]["target_layout"] = {
            "parent": {"pitch_mm": [1.] * 3}, "windows": [{"pitch_mm": [.5] * 3} for _ in range(5)],
        }
        store = ArtifactStore(self.root / "store")
        work = store.new_work()
        for role in ("physical_model", "oa_component_contract", "oa_provider_plan"):
            (work / f"{role}.json").write_bytes(Path(self.request[role]["path"]).read_bytes())
        (work / "numerical_contract.json").write_text(json.dumps(numerical))
        input_id = store.put_asset("conditions", "fixture", work)
        assembly = store.new_work()
        plan_bytes = self.paths["composition_plan"].read_bytes()
        (assembly / "composition_plan.json").write_bytes(plan_bytes)
        assembly_id = store.put_asset("geometry", "mirror-grid-assembly", assembly)
        composition = json.loads(plan_bytes)
        pose = next(row["transform"] for row in composition["composition"]["instances"]
                    if row["component_id"] == "orthogonal_accelerator")
        composition["composition"]["connections"][0]["transverse_offset_mm"] = [0.0] * 3
        source_manifest = self.root / "source_manifest.json"
        source_manifest.write_text("{}", encoding="utf-8")
        profile_id = self.request["oa_geometry_profile_id"]
        profile = json.loads(Path(self.request["oa_component_contract"]["path"]).read_text())["geometry_profiles"][profile_id]
        focus_run, focus_work = store.begin_run(scope="mrtof", operation="operating-point")
        with store.run_writer(focus_run):
            store.mark_running(focus_run)
            (focus_work / "oa_focus.json").write_text(json.dumps({
                "source_run_id": "original-oa", "source_manifest_sha256": file_record(source_manifest)["sha256"],
                "oa_pose": pose}), encoding="utf-8")
            store.publish_run(focus_work, run_id=focus_run, required_assets=(assembly_id, input_id))
        focus = operating.Workpoint(focus_run, operating.Design(assembly_id, input_id),
                                    operating.Step.OA_FOCUS, None)
        controls = {k: self.request[k] for k in ("surface_allowance_bytes_per_level",
                    "resource_limits", "resource_budget", "refine_iteration_budget")}
        controls.update(grid=dict(parent=dict(box_mm=[0, -162, -360, 96, 478, 360], pitch_mm=[1.] * 3),
                                  windows=dict(five_region_margin_mm=5.)), maximum_committed_new_bytes=10**14)
        options = dict(context=object(), controls=controls, x_grid=dict(start_mm=-15, step_mm=1, count=31),
                       z_grid=dict(start_mm=-350, step_mm=1, count=701), committed_new_bytes=10**14)
        with self.assertRaisesRegex(ValueError, "explicit native approval"):
            fields.run_focused_mirror_response(store, focus, **options)

        def inspect_request(req, *, artifact_store, focused_input_asset, oa_focus_run, **kwargs):
            self.assertIs(artifact_store, store)
            self.assertEqual(oa_focus_run, focus.run_id)
            with store.claim_verified(focused_input_asset) as root:
                self.assertEqual(req.request, root / "request.json")
                authored = json.loads(req.request.read_text())
                self.assertEqual(authored["oa_geometry_profile_id"], profile_id)
                self.assertEqual(authored["composition_plan"], file_record(root / "composition_plan.json"))
                self.assertEqual(json.loads((root / "composition_plan.json").read_text()), composition)
                sampling = json.loads(req.sampling_plan.read_text())
                self.assertEqual(sampling["source_request"], file_record(req.request))
                self.assertEqual(sampling["axis_y_mm"],
                    model["mirror"]["theory_requirements"]["real_3d_l0_voltage_family_profile"]["axis_probe_y_mm"])
                self.assertEqual(sum(row["count"] for row in sampling["regional_ownership"]), 701)
                self.assertNotIn("exact_k_manifest", authored)
            return focused_input_asset

        observed_authority = {"geometry_profile": profile}
        # Substitute admitted OA and final managed launch boundaries only;
        # the native input compiler, lattice ownership and both Store seals are real.
        with patch.object(operating, "hold_published_workpoint", return_value=nullcontext(focus)), patch.object(
                fields, "run_mirror_response_basis", side_effect=inspect_request) as runner, patch(
                "msplatform.applications.oa_focus_results.hold_focus_trace", return_value=nullcontext({
                    "manifest_path": source_manifest, "authority": observed_authority})):
            result = fields.run_focused_mirror_response(store, focus, approved_native=True, **options)
            self.assertEqual(fields.run_focused_mirror_response(store, focus, approved_native=True, **options), result)
            with store.claim_verified(assembly_id) as held:
                sealed_plan = held / "composition_plan.json"
            sealed_plan.write_bytes(plan_bytes + b"\n")
            try:
                with self.assertRaisesRegex(ValueError, "published asset is incomplete or modified"):
                    fields.run_focused_mirror_response(store, focus, approved_native=True, **options)
            finally:
                sealed_plan.write_bytes(plan_bytes)
            with self.assertRaisesRegex(ValueError, "selected by the sealed Assembly"):
                fields.run_focused_mirror_response(store, focus, approved_native=True,
                    **dict(options, controls=dict(controls, oa_geometry_profile_id=profile_id)))
            for invalid_profile in (None, dict(profile, gap_1_mm=profile["gap_1_mm"] + 1.)):
                with self.subTest(observed_profile=invalid_profile is not None), self.assertRaisesRegex(
                        ValueError, "selected MR accelerator geometry"):
                    observed_authority.clear()
                    if invalid_profile is not None:
                        observed_authority["geometry_profile"] = invalid_profile
                    fields.run_focused_mirror_response(store, focus, approved_native=True, **options)
            self.assertEqual(runner.call_count, 2)

    def test_explicit_sampled_response_reuse_verifies_both_focuses_without_native_work(self):
        import os
        import sys

        import numpy as np

        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
        from msplatform.compute.api import calculate
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.owner import run_managed_stage
        from msplatform.execution.powershell_action import result
        from msplatform.inputs.mr_operations import MrOperatingPointRequest
        from msplatform.io.mirror_axis_response_samples import write_mirror_axis_response_samples
        from msplatform.io.mirror_field_response_samples import write_mirror_field_response_samples
        from msplatform.storage import ArtifactStore
        from tests.components.multi_reflection_tof.analysis.test_mr_prism_model import context

        store = ArtifactStore(self.root / "reuse-store")
        ctx, _ = context(self.root)
        ctx.workspace.mkdir(parents=True, exist_ok=True)
        policy = self.root / "stages.json"
        policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={})))
        from dataclasses import replace
        host_state = (os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH")
                      if os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN") else None)
        ctx = replace(ctx, stage_policy_path=policy, python_executable=Path(sys.executable),
                      host_state_path=Path(host_state) if host_state else ctx.host_state_path)
        model = read_current_physical_model(self.request["physical_model"]["path"]).document
        composition = json.loads(self.paths["composition_plan"].read_text())
        mount = next(row["transform"] for row in composition["composition"]["instances"]
                     if row["component_id"] == "orthogonal_accelerator")
        assembly = store.new_work()
        (assembly / "composition_plan.json").write_text(json.dumps(composition))
        assembly_id = store.put_asset("geometry", "reuse-assembly", assembly)
        observed = {}

        def write(path, value):
            path.write_text(json.dumps(value), encoding="utf-8")
            return file_record(path, "required_evidence")

        def make_focus(particle, *, changed_geometry=False):
            work = store.new_work()
            physical = copy.deepcopy(model)
            if changed_geometry:
                physical["dual_stripe"]["thickness_x_mm"] += .25
            if particle != 7:
                physical["downstream_fixed_grid_workpoint_profile"]["jacobian_relative_step_tiers"]["fine"] *= 2
            numerical = copy.deepcopy(physical)
            numerical["simion"]["numerical_profiles"]["native_static_field"]["target_layout"] = {
                "parent": {"pitch_mm": [1.] * 3}, "windows": [{"pitch_mm": [.5] * 3} for _ in range(5)]}
            write(work / "physical_model.json", physical)
            write(work / "numerical_contract.json", numerical)
            write(work / "particle_fixture.json", {"particle_id": particle})
            for role in ("oa_component_contract", "oa_provider_plan"):
                (work / f"{role}.json").write_bytes(Path(self.request[role]["path"]).read_bytes())
            design = operating.Design(assembly_id, store.put_asset("conditions", f"focus-{particle}", work))
            raw_id, raw = store.begin_run(scope="test", operation="oa")
            with store.run_writer(raw_id):
                store.mark_running(raw_id)
                birth = write(raw / "oa_focus_source_packet.json", {"rows": [{"particle_id": particle}]})
                _, raw_path = store.publish_run(raw, run_id=raw_id)
            manifest = file_record(raw_path / "run_manifest.json")
            profile = json.loads(Path(self.request["oa_component_contract"]["path"]).read_text())[
                "geometry_profiles"][self.request["oa_geometry_profile_id"]]
            observed[raw_id] = dict(manifest_path=raw_path / "run_manifest.json",
                                    authority={"geometry_profile": profile})
            run_id, work = store.begin_run(scope="mrtof", operation="operating-point")
            with store.run_writer(run_id):
                store.mark_running(run_id)
                write(work / "oa_focus.json", dict(oa_pose=mount, source_run_id=raw_id,
                    source_manifest_sha256=manifest["sha256"], births_sha256=birth["sha256"],
                    reference_particle_id=particle, mirror_axial_energy_per_charge_v=4000.,
                    reference_state={"fixture_particle_id": particle}))
                operating.publish_workpoint(store, work, design, operating.Step.OA_FOCUS, None,
                                            run_id=run_id, required_assets=())
            return operating.Workpoint(run_id, design, operating.Step.OA_FOCUS, None)

        def publish_software(run_id, mode, emit, commitments=(), *, refine_options=None):
            authority = file_record(Path(__file__), "required_evidence")

            def action(session):
                summary = emit(session)
                session.run_process("software_receipt", executable=Path(sys.executable),
                    arguments=["-I", "-B", "-c", "pass"], role="GATE", stage="mr_native_condition", limits={})
                return result(session, summary, "success", include_all=True)

            return run_managed_stage(ctx, artifact_store=store,
                descriptor=dict(project="multi_reflection_tof", mode=mode, software=[]),
                run_id=run_id, payload={"controlled_software_fixture": True, "refine_options": refine_options},
                committed_new_bytes=8 * 1024**2, commitment_inputs=[authority, *commitments],
                retention={"policy_version": 1, "class": "solver_review", "reason": "small inert parent evidence"},
                expected_operation_ids=("software_receipt",),
                operation_dependencies={}, action=action, action_record=authority,
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)["manifest"]

        original, target, unlike = make_focus(7), make_focus(91), make_focus(93, changed_geometry=True)
        controls = {key: self.request[key] for key in ("surface_allowance_bytes_per_level",
                    "resource_limits", "resource_budget", "refine_iteration_budget")}
        controls.update(grid=dict(parent=dict(box_mm=[0, -162, -360, 96, 478, 360], pitch_mm=[1.] * 3),
                                  windows=dict(five_region_margin_mm=5.)), maximum_committed_new_bytes=10**14)
        fields_author = dict(controls=controls, x_grid=dict(start_mm=-15, step_mm=1, count=31),
                             z_grid=dict(start_mm=-350, step_mm=1, count=701))
        with patch("msplatform.applications.oa_focus_results.hold_focus_trace",
                   side_effect=lambda _, run_id: nullcontext(observed[run_id])):
            with ExitStack() as held:
                _, authored = held.enter_context(fields._hold_focused_mirror_request(store, original, **fields_author))
                old_request = json.loads(authored.request.read_text())
                sampling = json.loads(authored.sampling_plan.read_text())
                sources = {role: old_request[role] for role in (*MIRROR_GEOMETRY_INPUTS, "composition_plan")}
                sources.update(source_request=file_record(authored.request, "required_evidence"),
                    sampling_plan=file_record(authored.sampling_plan, "required_evidence"),
                    oa_focus_manifest=file_record(store.inspect_run(original.run_id) / "run_manifest.json",
                                                  "required_evidence"))
                plans = initial.compile_geometry_mirror_responses(old_request)["plans"]
                bad_members = {"-voltage": {}, "-gem": {}}
                for group, expected in plans.items():
                    for altered in (("", *bad_members) if group == "B" else ("",)):
                        frozen = copy.deepcopy(expected["candidate_authority"])
                        if altered == "-voltage":
                            frozen["analyzer_electrode_voltages_v"][1] += 1.
                        doc = dict(schema_version=2, role="mrtof_paired_mirror_response_member",
                            response_group=group, active_electrode_ids=expected["active_electrode_ids"],
                            basis_normalization_v=expected["basis_normalization_v"],
                            fly_authorized=False, qualification_passed=False, source_records=sources)
                        inputs = dict(frozen_input=("frozen_input.json", frozen),
                            resolved_geometry=("resolved_geometry.json", expected["resolved_geometry"]))
                        inputs.update({label + "_plan": (label + "_plan.json", {
                            key: value for key, value in grid.items() if key != "gem"})
                            for label, grid in expected["levels"].items()})
                        def emit_member(session):
                            run = session.artifact_run_dir
                            builder = session.declare_file(session.input_dir / "builder.lua", "required_evidence")
                            builder.write_bytes(native_resource_path("build_dirichlet_patch_basis.lua").read_bytes())
                            session.add_input("builder", file_record(builder, "required_evidence"))
                            for key, (name, value) in inputs.items():
                                if key.endswith("_plan") and value.get("parent_label") is not None:
                                    parent = value["parent_label"]
                                    base = "c0_static.pa" if parent == "parent" else "c0_local.pa"
                                    value = dict(value, parent_manifest=str(run / "run_manifest.json"),
                                                 parent_pa=str(run / "simion" / parent / base))
                                path = session.declare_file(session.input_dir / name, "required_evidence")
                                session.add_input(key, write(path, value))
                            for label, level in expected["levels"].items():
                                name = "c0_static.gem" if label == "parent" else "c0_local.gem"
                                gem = session.declare_file(session.artifact_run_dir / "simion" / label / name,
                                                           "required_evidence")
                                gem.parent.mkdir(parents=True, exist_ok=True)
                                text = level["gem"]
                                if altered == "-gem" and label == "parent":
                                    self.assertIn("e(0) {", text)
                                    text = text.replace("e(0) {", "e(1) {", 1)
                                gem.write_text(text, encoding="utf-8")
                                pa = session.declare_file(gem.with_suffix(".pa"), "solver_native_binary")
                                pa.write_bytes(b"INERT_PARENT_IDENTITY_ONLY")
                            write(session.declare_file(session.result_dir / "response_basis.json", "required_evidence"),
                                  dict(doc, manifest=str(run / "run_manifest.json"),
                                       voltage_authority_path=str(run / "inputs/frozen_input.json"),
                                       geometry_authority_path=str(run / "inputs/resolved_geometry.json")))
                            return {"controlled_software_fixture": True}

                        record = publish_software("20261203_010000__analysis__python__reuse-member-" + group.lower() + altered,
                                                  "mirror_response_field_provider", emit_member,
                                                  refine_options=expected["refine_options"])
                        descriptor = file_record(Path(record["path"]).parent / "results/response_basis.json", "required_evidence")
                        bad_members.get(altered, sources).update({
                            "member_" + group: record, "member_descriptor_" + group: descriptor})

                def sample_stage(run_id, sampled_sources):
                    def action(session):
                        session.add_inputs((name, dict(row, retention_role="required_evidence"))
                                           for name, row in sampled_sources.items())
                        axis = session.declare_file(session.result_dir / "mirror_axis_response_basis.parquet",
                                                    "required_evidence")
                        field = session.declare_file(session.result_dir / "mirror_l1_response_basis.parquet",
                                                     "required_evidence")
                        z = np.arange(-350., 351.)
                        x = np.arange(-15., 16.)
                        v = np.column_stack((3200. * z**2, *(0. * z for _ in range(3))))
                        e = np.column_stack((-6400. * z, *(0. * z for _ in range(3))))
                        ev = np.zeros((len(x), len(z), 4, 3))
                        ev[..., 2] = e
                        write_mirror_axis_response_samples(dict(z_mm=z, response_v=v, ez_response_v_per_mm=e),
                                                           axis, groups=GROUPS)
                        write_mirror_field_response_samples(dict(x_mm=x, z_mm=z,
                            potential_v=np.broadcast_to(v, (len(x), len(z), 4)), field_v_per_mm=ev,
                            electrode_mask=np.zeros((len(x), len(z)), dtype=bool)), field, groups=GROUPS)
                        return dict(schema_version=2, role="mrtof_paired_mirror_sampled_response_basis",
                            status="success", fly_authorized=False, qualification_passed=False, basis_normalization_v=10000.,
                            regional_ownership=sampling["regional_ownership"], sources=sampled_sources,
                            units=dict(position="mm", potential="V", electric_field="V/mm"),
                            outputs=dict(axis=file_record(axis), field=file_record(field)))
                    return publish_software(run_id, "mirror_paired_response_samples", action, sampled_sources.values())

                chosen = "20261203_010000__analysis__python__reuse-chosen"
                manifest = sample_stage(chosen, sources)
                alternatives = {key: chosen + key for key in bad_members}
                for key, bad in bad_members.items():
                    sample_stage(alternatives[key], dict(sources, **bad))

            def author(point, *, response=chosen, **edits):
                field = dict(fields_author, **edits)
                if response is not None:
                    field["reuse_response_run"] = response
                return MrOperatingPointRequest(resume=point.run_id, mirror_field=field,
                    mirror_fit=dict(seed_voltages_v=[1., 0., 0., 0.], energy_offsets_v=[-100., 100.],
                        voltage_bounds_v=dict(zip(GROUPS, ([.5, 1.5], *[[-1., 1.]] * 3), strict=True)),
                        slope_step_v=1., margin_mm=.01,
                        jacobian_relative_step=1e-4, least_squares_relative_tolerance=1e-8),
                    transport=dict(field_request={}))

            def submit(request, opened=store):
                return calculate(request, artifact_store=opened, context=ctx, approved_native=True)

            def reached_transport(_, *, artifact_store, drift, **inputs):
                self.assertEqual(artifact_store.inspect_run(drift.run_id).joinpath("drift_period.json").exists(), True)
                self.assertEqual(json.loads(Path(inputs["source_record"]["path"]).read_text())["rows"],
                                 [{"particle_id": 91}])
                self.assertNotEqual(inputs["field_request"]["source_request"]["path"], sources["source_request"]["path"])
                raise RuntimeError("stopped before native transport")

            fine = model["downstream_fixed_grid_workpoint_profile"]["jacobian_relative_step_tiers"]["fine"]

            def drift_fit(contract, _basis, _upstream):
                self.assertEqual(contract["downstream_fixed_grid_workpoint_profile"][
                    "jacobian_relative_step_tiers"]["fine"], 2 * fine)
                return dict(voltages_v=[1., 0., 0., 0.], calculated_period_ratio=2.5,
                            turning_points_mm=[[-1., 1.]] * 3)

            with (patch.object(fields, "run_focused_mirror_response", side_effect=AssertionError("native mirror launch")),
                  patch.object(fields, "trace_prism_transport", side_effect=reached_transport),
                  patch("msplatform.components.multi_reflection_tof.mirror_exact_k.solve_sampled_drift_period",
                        side_effect=drift_fit)):
                for request, diagnostic in (
                    (author(target, response="missing"), "ready sampled response run"),
                    (author(unlike), "geometry|voltage|grid"),
                    (author(target, z_grid=dict(start_mm=-349, step_mm=1, count=700)), "sampling contract differs"),
                    (author(target, response=alternatives["-voltage"]), "effective voltage or boundary differs"),
                    (author(target, response=alternatives["-gem"]), "native geometry differs"),
                ):
                    with self.subTest(diagnostic=diagnostic), self.assertRaisesRegex(ValueError, diagnostic):
                        submit(request)
                with self.assertRaisesRegex(AssertionError, "native mirror launch"):
                    submit(author(target, response=None))
                malformed = replace(author(target, response=None), mirror_field=list(fields_author.items()))
                with self.assertRaisesRegex(TypeError, "mapping"):
                    submit(malformed)
                with self.assertRaisesRegex(RuntimeError, "stopped before native transport"):
                    submit(author(target))
                self.assertTrue((store.root / "catalog.sqlite").is_file())
                cold = ArtifactStore(store.root)
                with self.assertRaisesRegex(RuntimeError, "stopped before native transport"):
                    submit(author(target), cold)
                ready_drift, = (row for row in cold.list_runs(scope="mrtof")
                                if row["execution_status"] == "succeeded"
                                and Path(row["run_path"]).parent.name == "operating-point"
                                and (cold.inspect_run(row["run_id"]) / "drift_period.json").is_file())
                with operating.hold_published_workpoint(cold, ready_drift["run_id"]) as drift:
                    with (patch("msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction."
                                "sampled_mirror_sensitivities", return_value=dict(slope_jacobian_per_v2=np.eye(4),
                                    gamma_trace_half_gradient_per_v=np.ones(4), gamma_mean_trace_half=.5)),
                          patch("msplatform.components.multi_reflection_tof.workpoint_math.derive_mirror_te1_voltage_delta",
                                return_value=[.1] * 4) as te1):
                        operating.detector_mirror_direction(cold, drift)
                        self.assertEqual(te1.call_args.kwargs["fine_fraction"], 2 * fine)

                from msplatform.applications.mr_condition_sources import hold_sampled_mirror_response_pair
                with ExitStack() as held, self.assertRaisesRegex(ValueError, "differs from the OA focus workpoint|conditions differ"):
                    from functools import partial
                    hold_sampled_mirror_response_pair(held, store, Path(manifest["path"]),
                        hold_focus=partial(hold_focused_mirror_sources, run=target.run_id))

                for record, relative in ((sources["member_B"], "results/execution_completion.json"),
                                         (manifest, "results/mirror_axis_response_basis.parquet")):
                    path = Path(record["path"]).parent / relative
                    identity = path.read_bytes()
                    path.write_bytes(bytes([identity[0] ^ 1]) + identity[1:])
                    try:
                        with self.assertRaisesRegex((OSError, ValueError), "integrity|modified|sha256|SHA"):
                            submit(author(target), ArtifactStore(store.root))
                    finally:
                        path.write_bytes(identity)

    def test_transport_resume_binds_exact_focused_request_and_stopped_original_birth(self):
        from msplatform.applications import mr_condition_sources
        from msplatform.storage import ArtifactStore

        store = ArtifactStore(self.root / "resume-store")
        composition = json.loads(self.paths["composition_plan"].read_text())
        def write(path, value):
            path.write_text(json.dumps(value), encoding="utf-8")
            return file_record(path)

        assembly = store.new_work()
        write(assembly / "composition_plan.json", composition)
        assembly_id = store.put_asset("geometry", "resume-assembly", assembly)
        inputs = store.new_work()
        for name in MIRROR_GEOMETRY_INPUTS:
            write(inputs / f"{name}.json", {"fixture": name})
        conditions_id = store.put_asset("conditions", "resume-conditions", inputs)
        design = operating.Design(assembly_id, conditions_id)
        with store.claim_verified(conditions_id) as conditions:
            sources = {name: file_record(conditions / f"{name}.json") for name in MIRROR_GEOMETRY_INPUTS}

        with store.inplace_asset("conditions", "resume-focused") as (focused_id, archive, _, seal):
            sources["composition_plan"] = write(archive / "composition_plan.json", composition)
            sources["source_request"] = write(archive / "request.json",
                dict(sources, role=initial.GEOMETRY_MIRROR_RESPONSE_ROLE))
            sources["sampling_plan"] = write(archive / "sampling_plan.json", {"source_request": sources["source_request"]})
            seal()

        source_run, raw = store.begin_run(scope="test", operation="oa")
        with store.run_writer(source_run):
            store.mark_running(source_run)
            birth_name = "oa_focus_source_packet.json"
            birth = write(raw / birth_name, {"rows": [{"particle_id": 11}]})
            _, published = store.publish_run(raw, run_id=source_run)
        original_manifest = file_record(published / "run_manifest.json")

        def step(step, previous, data, required_assets=()):
            run, work = store.begin_run(scope="test", operation="mr")
            with store.run_writer(run):
                store.mark_running(run)
                result_name = "mirror" if step is operating.Step.MIRROR else step.value
                write(work / f"{result_name}.json", data)
                operating.publish_workpoint(store, work, design, step, previous, run_id=run,
                                            required_assets=required_assets)
            return operating.Workpoint(run, design, step, previous.run_id if previous else None)

        focus = step(operating.Step.OA_FOCUS, None,
            dict(source_run_id=source_run, source_manifest_sha256=original_manifest["sha256"],
                 births_sha256=birth["sha256"], reference_particle_id=11))
        sources["oa_focus_manifest"] = file_record(store.inspect_run(focus.run_id) / "run_manifest.json")
        response_id = "sampled-response"
        with store.inplace_asset("native_stage", "resume-response") as (response_asset, response_root, _, seal):
            path = response_root / "runs" / response_id / "run_manifest.json"
            path.parent.mkdir(parents=True)
            response_record = write(path, {"project": "multi_reflection_tof", "inputs": sources})
            seal()
        manifest = json.loads(path.read_text())
        summary = dict(role="mrtof_paired_mirror_sampled_response_basis", sources=dict(sources))
        response = dict(state="ready", path=response_root, asset_id=response_asset)
        mirror = step(operating.Step.MIRROR, focus, {"response_run": response_id}, (response_asset,))
        drift_data = dict(response_run=response_id, oa_focus_run=focus.run_id,
                          births_sha256=birth["sha256"], reference_particle_id=11)
        drift = step(operating.Step.DRIFT_PERIOD, mirror, drift_data, (response_asset,))
        bad_birth = step(operating.Step.DRIFT_PERIOD, mirror, dict(drift_data, births_sha256="0" * 64), (response_asset,))
        with (patch.object(store, "native_run_status", return_value=response),
              patch.object(operating, "resolve_focused_assembly", return_value=composition),
              patch.object(mr_condition_sources, "registered_native_manifest_record", return_value=response_record),
              patch.object(mr_condition_sources, "enter_native_stage",
                           return_value=(None, manifest, None, summary, None))):
            with fields.hold_prism_transport_sources(store, drift) as recovered:
                self.assertEqual(recovered["focused_input_asset"], focused_id)
                self.assertEqual(recovered["source_request"], sources["source_request"])
                self.assertEqual(recovered["source_record"]["sha256"], birth["sha256"])
                self.assertEqual(Path(recovered["source_record"]["path"]), published / birth_name)
            with (self.assertRaisesRegex(ValueError, "original sealed OA focus"),
                  fields.hold_prism_transport_sources(store, bad_birth)):
                self.fail("foreign birth was accepted")
            summary["sources"]["source_request"] = sources["sampling_plan"]
            with (self.assertRaisesRegex(ValueError, "exact sampled mirror source records"),
                  fields.hold_prism_transport_sources(store, drift)):
                self.fail("substituted focused request was accepted")

    def test_geometry_derived_five_region_grid_uses_existing_field_compiler(self):
        from msplatform.components.multi_reflection_tof.native_field_science import plan_five_region_mirror_grid

        model = read_current_physical_model(Path(self.request["physical_model"]["path"])).document
        authority = geometry_authority(model)
        parent_box = [0, -162, -360, 96, 478, 360]
        request = copy.deepcopy(self.request)
        request.update(role="mr_mirror_response_field_request", response_groups=["B", "C", "D", "E"],
                       basis_normalization_v=10000., maximum_committed_new_bytes=10**14)
        for varied in (False, True):
            with self.subTest(varied=varied):
                physical = copy.deepcopy(model)
                if varied:
                    physical["mirror"].update(beam_slot_width_mm=24., outer_width_x_mm=131., length_y_mm=608.)
                    physical["dual_stripe"].update(beam_slot_width_mm=5.5, thickness_x_mm=28.)
                physical_path = self.root / "physical.json"
                physical_path.write_text(json.dumps(physical), encoding="utf-8")
                request["physical_model"] = file_record(physical_path)
                geometry = resolve_mr_geometry(physical, accelerator_geometry_authority=authority)
                if varied:
                    mirror_box = geometry["mirror_electrodes"][0]["box"]
                    mirror_slot = geometry["mirror_electrodes"][0]["beam_slot"]
                    self.assertEqual([mirror_slot[a] - mirror_box[a] for a in (0, 1)], [53.5, 14.0])
                    self.assertEqual([mirror_box[a] - mirror_slot[a] for a in (3, 4)], [53.5, 14.0])
                    stripe_slot = geometry["stripe_slot"]
                    for electrode in geometry["stripe_electrodes"]:
                        self.assertEqual(stripe_slot[0] - electrode["x"][0], 11.25)
                        self.assertEqual(electrode["x"][1] - stripe_slot[3], 11.25)
                parent_pitch = [.8, 2., 1.25] if varied else [1.] * 3
                local_pitch = [.4, .8, .35] if varied else [.5] * 3
                grid = plan_five_region_mirror_grid(geometry, parent_box, margin_mm=5.,
                                                     parent_pitch_mm=parent_pitch, local_pitches_mm=[local_pitch] * 5)
                request["grid"] = dict(parent=grid["parent"], windows={"five_region_margin_mm": 5.})
                by_z = grid["windows"][::-1]
                cuts = [w["active_box_mm"][2][1] for w in by_z[:-1]]
                if varied:
                    self.assertNotEqual(cuts, [-131, -72, 72, 131])
                    self.assertAlmostEqual(by_z[-1]["box_mm"][3], 17.2)
                else:
                    self.assertEqual(cuts, [-131, -72, 72, 131])
                    self.assertEqual(by_z[-1]["box_mm"][1:4], [-147., 97., 20.])
                for low, high in zip(by_z[:-1], by_z[1:], strict=True):
                    self.assertEqual(low["active_box_mm"][2][1], high["active_box_mm"][2][0])
                    self.assertLess(high["box_mm"][2], low["active_box_mm"][2][1])
                    self.assertGreater(low["box_mm"][5], low["active_box_mm"][2][1])
                physical["simion"]["numerical_profiles"]["native_static_field"]["target_layout"] = {
                    "parent": {"pitch_mm": grid["parent"]["pitch_mm"]},
                    "windows": [{"pitch_mm": w["pitch_mm"]} for w in grid["windows"]],
                }
                numerical_path = self.root / "numerical.json"
                numerical_path.write_text(json.dumps(physical), encoding="utf-8")
                request["numerical_contract"] = file_record(numerical_path)
                plans = initial.compile_mirror_response_request(request)["plans"]
                for plan in plans.values():
                    self.assertEqual(plan["execution_order"], ["parent", *(f"window_{i}" for i in range(5))])
                    self.assertEqual(plan["levels"]["parent"]["pitch_mm"], parent_pitch)
                    self.assertTrue(all(plan["levels"][label]["pitch_mm"] == local_pitch
                                        for label in plan["window_labels"]))
                    self.assertEqual([plan["levels"][label]["box_mm"] for label in plan["window_labels"]],
                                     [w["box_mm"] for w in grid["windows"]])
                    self.assertFalse(plan["fly_authorized"])
        with self.subTest("off-quantum spacing"):
            off_quantum = copy.deepcopy(physical)
            for window in off_quantum["simion"]["numerical_profiles"]["native_static_field"]["target_layout"]["windows"]:
                window["pitch_mm"][2] = .355
            invalid_path = self.root / "off-quantum.json"
            invalid_path.write_text(json.dumps(off_quantum), encoding="utf-8")
            invalid = dict(request, numerical_contract=file_record(invalid_path))
            with self.assertRaisesRegex(ValueError, "integer multiple of spacing_quantum_mm"):
                initial.compile_mirror_response_request(invalid)
        request["grid"]["parent"]["box_mm"][3] = 4
        with self.assertRaisesRegex(ValueError, "outside the grounded parent"):
            initial.compile_mirror_response_request(request)

    def test_paired_response_plans_bind_only_each_mirror_group(self):
        request = copy.deepcopy(self.request)
        request.update(role='mr_mirror_response_field_request', response_groups=['B', 'C', 'D', 'E'],
                       basis_normalization_v=10000., numerical_contract=request['physical_model'],
                       maximum_committed_new_bytes=10**14)
        result = initial.compile_mirror_response_request(request)
        geometry_request = dict(request, role="mr_geometry_mirror_response_field_request")
        geometry_request.pop("exact_k_manifest")
        with patch.object(initial, "load_managed_exact_k_operating_point", side_effect=AssertionError("K not solved")):
            fresh = initial.compile_geometry_mirror_responses(geometry_request)
        self.assertEqual(fresh["committed_new_bytes"], result["committed_new_bytes"])
        for group, geometry_plan in fresh["plans"].items():
            continued = result["plans"][group]
            for key in ("levels", "resolved_geometry", "execution_order", "candidate_authority"):
                self.assertEqual(geometry_plan[key], continued[key])
            self.assertNotIn("exact_k_manifest", geometry_plan["source_records"])
        with self.assertRaisesRegex(ValueError, "continuation mirror response requires"):
            initial.compile_mirror_response_request(geometry_request)
        with self.assertRaisesRegex(ValueError, "expected a geometry-first mirror response request"):
            initial.compile_geometry_mirror_responses(request)
        with self.assertRaisesRegex(ValueError, "exact closed diagnostic contract"):
            initial.compile_geometry_mirror_responses(dict(geometry_request, exact_k_manifest=request["exact_k_manifest"]))
        self.assertEqual(list(result['plans']), ['B', 'C', 'D', 'E'])
        for index, (group, plan) in enumerate(result['plans'].items(), 1):
            volts = plan['candidate_authority']['analyzer_electrode_voltages_v']
            self.assertEqual([i+1 for i, value in enumerate(volts) if value], [index+1, index+6])
            self.assertEqual([value for value in volts if value], [10000., 10000.])
            self.assertEqual(plan['active_electrode_ids'], [index+1, index+6])
            self.assertEqual(plan['response_group'], group)
            self.assertFalse(plan['initial_bare_mirror'])
            self.assertFalse(plan['qualification_passed'])
            self.assertTrue(all(row['voltage_v'] == 0 for row in plan['candidate_authority']['component_voltages_v']))
            self.assertIn('10000', plan['levels']['parent']['gem'])
        self.assertEqual(result['committed_new_bytes'], sum(p['committed_new_bytes'] for p in result['plans'].values()))
        for change in (dict(response_groups=['B', 'C', 'D', 'D']),
                       dict(basis_normalization_v=1), dict(maximum_committed_new_bytes=1)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                initial.compile_mirror_response_request(dict(request, **change))
        with patch.object(initial, 'require_same_exact_k_contract', side_effect=ValueError('mixed authority')):
            with self.assertRaisesRegex(ValueError, 'mixed authority'):
                initial.compile_mirror_response_request(request)

    def test_response_accepts_same_science_distinct_numerical_contract(self):
        original_path = Path(self.request['physical_model']['path'])
        before = original_path.read_bytes()
        numerical = json.loads(before)
        numerical['simion']['numerical_profiles']['native_static_field']['target_layout'] = {
            'parent': {'pitch_mm': [.5, .5, .5]}, 'windows': []}
        numerical_path = self.root / 'distinct_numerical_model.json'
        numerical_path.write_text(json.dumps(numerical), encoding='utf-8')
        numerical_record = file_record(numerical_path.resolve())
        self.assertNotEqual(numerical_record['sha256'], self.request['physical_model']['sha256'])
        request = copy.deepcopy(self.request)
        request['grid']['parent']['pitch_mm'] = [.5, .5, .5]
        request['grid']['windows'] = []
        request.update(role='mr_mirror_response_field_request', response_groups=['B', 'C', 'D', 'E'],
                       basis_normalization_v=10000., numerical_contract=numerical_record,
                       maximum_committed_new_bytes=10**14)
        result = initial.compile_mirror_response_request(request)
        dimensions = result['plans']['B']['levels']['parent']['dimensions']
        expected_bytes = math.prod(dimensions) * 8 + 56
        for index, plan in enumerate(result['plans'].values(), 1):
            self.assertEqual(plan['source_records']['physical_model']['sha256'], self.request['physical_model']['sha256'])
            self.assertEqual(plan['source_records']['numerical_contract']['sha256'], numerical_record['sha256'])
            self.assertEqual(plan['levels']['parent']['capacity_basis']['pa_node_bytes'], expected_bytes)
            volts = plan['candidate_authority']['analyzer_electrode_voltages_v']
            self.assertEqual([i+1 for i, value in enumerate(volts) if value], [index+1, index+6])
        self.assertEqual(result['committed_new_bytes'], sum(plan['committed_new_bytes'] for plan in result['plans'].values()))
        self.assertEqual(original_path.read_bytes(), before)

        numerical["mirror"]["beam_slot_width_mm"] = 24.0
        numerical_path.write_text(json.dumps(numerical), encoding="utf-8")
        request["numerical_contract"] = file_record(numerical_path)
        with self.assertRaisesRegex(ValueError, "downstream contract changed one or more exact-K inputs"):
            initial.compile_mirror_response_request(request)

    def test_regional_member_admits_windows_and_binds_only_retained_ordinary_pas(self):
        from msplatform.adapters.simion.mr_static_field import binding_spec
        from msplatform.applications.mr_native_field import compile_request

        source = copy.deepcopy(self.request)
        source.update(role='mr_mirror_response_field_request', response_groups=['B', 'C', 'D', 'E'],
                      basis_normalization_v=10000., numerical_contract=source['physical_model'],
                      maximum_committed_new_bytes=10**14)
        # A later, larger window provides the earlier high-priority window's
        # solve boundary. Priority and execution order therefore differ.
        source['grid']['windows'][0]['parent_label'] = 'window_2'
        parent_source = self.root / 'response.json'
        parent_source.write_text(json.dumps(source), encoding='utf-8')
        request = dict(schema_version=1, role='mr_mirror_response_member_request',
                       source_request=file_record(parent_source.resolve()), response_group='B')
        plan = compile_request(request)
        self.assertEqual(plan['window_labels'], ['window_0', 'window_1', 'window_2'])
        self.assertEqual(plan['execution_order'], ['parent', 'window_1', 'window_2', 'window_0'])
        self.assertFalse(plan['fly_authorized'])
        self.assertFalse(plan['qualification_passed'])
        self.assertEqual(plan['collision_instances'], [])
        self.assertEqual(plan['source_records']['source_request'], request['source_request'])
        source['grid']['windows'][0]['parent_label'] = 'parent'
        source['grid']['windows'][2]['parent_label'] = 'window_1'
        source['grid']['windows'][2]['box_mm'][3] = 1.25  # Inside the 1.28-mm retained boundary, on the 0.25-mm lattice.
        parent_source.write_text(json.dumps(source), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'cropped solve parent'):
            compile_request(dict(request, source_request=file_record(parent_source.resolve())))

        # Small inert retained-file fixtures exercise descriptor custody only,
        # without allocating an actual physical field or claiming PA validity.
        for label in plan['execution_order']:
            level = plan['levels'][label]
            level['capacity_basis']['pa_node_bytes'] = 100
            if 'crop' in level:
                level['crop']['expected_consumer_pa_bytes'] = 100
            directory = self.root / 'simion' / label
            directory.mkdir(parents=True)
            if label == 'parent':
                (directory / 'c0_static.pa').write_bytes(bytes(100))
            else:
                (directory / 'c0_local.pa').write_bytes(bytes(100))
        cropped = plan['levels']['window_0']
        cropped['consumer_grid'] = dict(box_mm=cropped['box_mm'], dimensions=[21, 21, 101],
                                        pitch_mm=cropped['pitch_mm'])
        cropped['crop'] = {'expected_consumer_pa_bytes': 90}
        window = self.root / 'simion/window_0/c0_local.pa'
        with self.assertRaisesRegex(ValueError, 'retained PA: window_0'):
            binding_spec(plan, self.root, identity_metadata={})
        window.write_bytes(bytes(90))
        member = binding_spec(plan, self.root, identity_metadata={})
        self.assertEqual(member['schema_version'], 2)
        self.assertEqual([row['level_label'] for row in member['refinement_windows']], plan['window_labels'])
        bound = member['refinement_windows'][0]
        self.assertEqual(bound['name'], 'a')
        self.assertEqual(bound['parent_label'], 'window_2')
        self.assertEqual(bound['parent_manifest'], member['manifest'])
        self.assertEqual(bound['pa_path'], str(window.resolve()))
        self.assertEqual(bound['active_box_mm'], cropped['active_box_mm'])
        self.assertEqual(bound['grid']['dimensions'], cropped['consumer_grid']['dimensions'])
        window.unlink()
        with self.assertRaisesRegex(ValueError, 'retained PA: window_0'):
            binding_spec(plan, self.root, identity_metadata={})


if __name__ == '__main__':
    unittest.main()
