from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import dataclass, replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from msplatform.applications.mr_operating_point import (
    Design, Step, Workpoint, align_oa_focus, hold_published_workpoint,
    mirror_turning_bands, place_observed_oa_focus, publish_oa_focus_workpoint,
    publish_drift_period_workpoint, publish_sampled_mirror_workpoint, publish_workpoint,
    read_prism_transport_observations, second_prism_seed, solve_operating_point,
)
from msplatform.compute.api import calculate
from msplatform.inputs.mr_operations import MrOperatingPointRequest
from msplatform.components.multi_reflection_tof.prism_handoff import first_prism_seed
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform


def mirror_mesh_fixture():
    def solid(z_min, z_max):
        return {"box": [-8., -16., z_min, 8., 16., z_max]}

    mirror = [(110., 119.), (132., 141.), (156., 165.), (180., 189.), (202., 211.)]
    geometry = dict(mirror_slot=[-8., -20., -211., 8., 20., 211.],
                    central_ground_electrodes=[solid(-31., 31.)],
                    stripe_electrodes=[solid(-85., -78.), solid(78., 85.)],
                    mirror_electrodes=[solid(a, b) for a, b in mirror] + [solid(-b, -a) for a, b in mirror],
                    mirror_ground_shields=[], mirror_e_closures=[], prism_ground_shields=[], prism_electrodes=[])
    return geometry, dict(parent_box_mm=[0., -80., -240., 32., 80., 240.], parent_pitch_mm=[4.] * 3,
                          local_pitches_mm=[[.25] * 3, [.5] * 3, [1.] * 3, [.5] * 3, [.25] * 3], margin_mm=12.)


class RecordedCalculations:
    def __init__(self):
        self.runs = {}
        self.held = set()
        self.calls = []
        self.interrupt_at = None
        self.wrong_role_at = None

    def _record(self, step, design, previous=None):
        if previous is not None and previous.run_id not in self.held:
            raise AssertionError("prior output lost its Store claim")
        self.calls.append(step)
        if step is self.interrupt_at:
            raise RuntimeError("operator stopped")
        published_step = Step.OA_FOCUS if step is self.wrong_role_at else step
        identity = f"{design.assembly_asset_id}/{step.value}/{len(self.calls)}"
        self.runs[identity] = Workpoint(identity, design, published_step, previous.run_id if previous else None)
        return identity

    @contextmanager
    def hold_workpoint(self, run_id):
        point = self.runs[run_id]
        already_held = run_id in self.held
        self.held.add(run_id)
        try:
            yield point
        finally:
            if not already_held:
                self.held.remove(run_id)

    def focus_oa(self, design): return self._record(Step.OA_FOCUS, design)
    def solve_mirror(self, design, start): return self._record(Step.MIRROR, design, start)
    def select_drift_period(self, design, start): return self._record(Step.DRIFT_PERIOD, design, start)
    def tune_first_prism(self, design, start): return self._record(Step.FIRST_PRISM, design, start)
    def tune_second_prism(self, design, start): return self._record(Step.SECOND_PRISM, design, start)
    def focus_stripes(self, design, start): return self._record(Step.STRIPE_FOCUS, design, start)
    def focus_detector(self, design, start): return self._record(Step.DETECTOR_FOCUS, design, start)


class OperatingPointTests(unittest.TestCase):
    def setUp(self):
        self.design = Design("resolved-assembly-a", "physics-a")
        self.calculations = RecordedCalculations()

    def solve(self, *, design=None, resume=None):
        if design is None and resume is None:
            design = self.design
        return solve_operating_point(self.calculations, self.calculations.hold_workpoint,
                                     design=design, resume=resume, publish_ingress=self.calculations.focus_oa)

    def test_new_run_requires_design_before_calculating(self):
        with self.assertRaisesRegex(ValueError, "requires a design"):
            solve_operating_point(self.calculations, self.calculations.hold_workpoint)
        self.assertEqual(self.calculations.calls, [])

    def test_voltage_controller_requires_exact_separate_ingress_before_mirror(self):
        calls = self.calculations
        with self.assertRaisesRegex(ValueError, "requires its Assembly ingress publisher"):
            solve_operating_point(calls, calls.hold_workpoint, design=self.design)
        self.assertEqual(calls.calls, [])

        wrong = Workpoint("wrong", Design("foreign-assembly", "physics-a"), Step.OA_FOCUS, None)
        calls.runs[wrong.run_id] = wrong
        with self.assertRaisesRegex(ValueError, "ingress did not publish the root workpoint"):
            solve_operating_point(calls, calls.hold_workpoint, design=self.design,
                                  publish_ingress=lambda design: wrong.run_id)
        self.assertEqual(calls.calls, [])

        accepted = calls.focus_oa(self.design)
        calls.calls.clear()
        result = solve_operating_point(calls, calls.hold_workpoint, resume=accepted,
            publish_ingress=lambda design: self.fail("resume must not repeat the Assembly ingress"))
        self.assertEqual(result.step, Step.DETECTOR_FOCUS)
        self.assertEqual(calls.calls, [step for step in Step if step is not Step.DETECTOR_MEASUREMENT][1:])

    def test_native_entry_recovers_exact_sources_from_drift_and_finishes_only_remaining_steps(self):
        from unittest.mock import patch

        from msplatform.applications import mr_field_execution as fields, mr_operating_point as operating

        request_id = "1" * 32

        class Store:
            def native_run_status(self, run_id):
                self.assert_correct_trial(run_id)
                return None

            assert_correct_trial = staticmethod(
                lambda run: self.assertIn(run, {f"20261212_000000__sim__simion__{stage}-{request_id}-{trial}"
                                                for stage, trial in (("stripe", 1), ("te1", 1), ("te1", 2), ("te1", 3))}))

            def inspect_run(self, run_id):
                self.assert_correct_run(run_id)
                return Path(folder)

            assert_correct_run = staticmethod(lambda run: self.assertEqual(run, drift_id))

        saved = self.calculations
        oa = saved.focus_oa(self.design)
        with saved.hold_workpoint(oa) as start:
            mirror = saved.solve_mirror(self.design, start)
        with saved.hold_workpoint(mirror) as start:
            drift_id = saved.select_drift_period(self.design, start)
        saved.calls.clear()
        source_request, birth = {"path": "sealed-field-request"}, {"path": "original-birth"}

        @contextmanager
        def hold_sources(_store, start):
            self.assertEqual(start.run_id, drift_id)
            yield dict(focused_input_asset="focused-assembly", source_request=source_request, source_record=birth)

        def trace(_context, *, drift, **inputs):
            self.assertEqual(drift.run_id, drift_id)
            self.assertIs(inputs["source_record"], birth)
            self.assertIs(inputs["field_request"]["source_request"], source_request)
            if "detector_workpoint" in inputs:
                self.assertEqual(inputs["detector_particle_ids"], (6, 7, 8))
                return {"trajectory": ("native-trace", inputs["detector_te1"])}
            if "stripe_workpoint" in inputs:
                return {"trajectory": "native-trace"}
            return saved.tune_first_prism(self.design, drift)

        def prism(_context, *, first_prism, **inputs):
            self.assertEqual(inputs["maximum_trials"], 1)
            self.assertNotIn("angle_tolerance_degrees", inputs)
            self.assertIs(inputs["source_record"], birth)
            return saved.tune_second_prism(self.design, first_prism)

        def stripes(_store, start, trial, *, maximum_trials, request_run_id, acceptance_tolerances):
            self.assertEqual(maximum_trials, 1)
            self.assertIsNone(acceptance_tolerances)
            self.assertEqual(request_run_id, request_id)
            self.assertEqual(trial((1., 2.)), "native-trace")
            return saved.focus_stripes(self.design, start)

        detector_slopes = {0.: .25}
        detector_calls, detector_publications, measured_coordinates = [], [], []

        def detector(_store, start, trial, **inputs):
            self.assertEqual(inputs["reference_particle_id"], 7)
            coordinate = inputs["te1_coordinate"]
            detector_calls.append(coordinate)
            offset = inputs["incident_plane_offset_mm"]
            name = "incident_plane_tof_slope_us_per_mm" if offset is not None else "detector_slope_us_per_mm"
            return {"trajectory": trial((6, 7, 8), coordinate)["trajectory"],
                    name: detector_slopes[coordinate]}

        def publish_detector(_store, start, *, trajectory_reference, te1_coordinate, maximum_abs_slope_us_per_mm,
                             request_run_id):
            self.assertEqual(request_run_id, request_id)
            self.assertEqual(trajectory_reference, ("native-trace", te1_coordinate))
            from msplatform.components.multi_reflection_tof.workpoint_math import require_detector_focus

            require_detector_focus(detector_slopes[te1_coordinate], maximum_abs_slope_us_per_mm)
            detector_publications.append(te1_coordinate)
            return saved.focus_detector(self.design, start)

        def publish_terminal(_store, start, *, trajectory_reference, te1_coordinate,
                             request_run_id, maximum_abs_slope_us_per_mm=None):
            if maximum_abs_slope_us_per_mm is not None:
                return publish_detector(_store, start, trajectory_reference=trajectory_reference,
                    te1_coordinate=te1_coordinate, maximum_abs_slope_us_per_mm=maximum_abs_slope_us_per_mm,
                    request_run_id=request_run_id)
            self.assertEqual(request_run_id, request_id)
            self.assertEqual(trajectory_reference, ('native-trace', te1_coordinate))
            measured_coordinates.append(te1_coordinate)
            return saved._record(Step.DETECTOR_MEASUREMENT, self.design, start)

        with (
            TemporaryDirectory() as folder,
            patch.object(operating, "hold_published_workpoint", side_effect=lambda _, run: saved.hold_workpoint(run)),
            patch.object(fields, "hold_prism_transport_sources", side_effect=hold_sources),
            patch.object(fields, "trace_prism_transport", side_effect=trace),
            patch.object(fields, "fit_prism_transport", side_effect=prism),
            patch.object(operating, "fit_stripe_workpoint", side_effect=stripes),
            patch.object(operating, "measure_detector_focus", side_effect=detector),
            patch.object(operating, "publish_detector_workpoint", side_effect=publish_terminal),
        ):
            (Path(folder) / "drift_period.json").write_text('{"reference_particle_id":7}', encoding="utf-8")
            request = MrOperatingPointRequest(
                resume=drift_id, transport={"field_request": {}},
                detector_fit={"te1_coordinate": 0., "half_span_mm": .23, "maximum_abs_slope_us_per_mm": .4})
            def continue_request(author):
                return fields._continue_operating_point(author, artifact_store=Store(), context=None,
                    source_revision=None, request_run_id=request_id, stamp='20261212_000000', resume=author.resume)

            result = continue_request(request)
            self.assertEqual(result.step, Step.DETECTOR_FOCUS)
            self.assertEqual(saved.calls, [Step.FIRST_PRISM, Step.SECOND_PRISM, Step.STRIPE_FOCUS, Step.DETECTOR_FOCUS])
            self.assertEqual(continue_request(MrOperatingPointRequest(resume=result.run_id)), result)
            self.assertEqual(len(saved.calls), 4)
            self.assertEqual(detector_calls, [0.])
            self.assertEqual(detector_publications, [0.])

            stripe_id = saved.runs[result.run_id].previous_run_id
            detector_calls.clear()
            measured_request = MrOperatingPointRequest(resume=stripe_id, transport=request.transport,
                detector_fit={"te1_coordinate": 0., "half_span_mm": .23, "incident_plane_offset_mm": .1})
            with self.assertRaisesRegex(ValueError, "explicit incident_plane_offset_mm"):
                continue_request(replace(measured_request, detector_fit={"te1_coordinate": 0., "half_span_mm": .23}))
            measured = continue_request(measured_request)
            self.assertEqual(measured.step, Step.DETECTOR_MEASUREMENT)
            self.assertEqual(detector_calls, [0.])
            self.assertEqual(detector_publications, [0.])
            self.assertEqual(continue_request(replace(measured_request, resume=measured.run_id)), measured)
            self.assertEqual(detector_calls, [0.])
            with self.assertRaisesRegex(ValueError, "saved Stripe workpoint"):
                continue_request(replace(request, resume=measured.run_id))
            with self.assertRaisesRegex(ValueError, "requires an explicit TE1 coordinate"):
                continue_request(replace(measured_request, detector_fit=dict(measured_request.detector_fit,
                    te1_coordinate=None)))

            detector_calls.clear()
            detector_slopes.update({0.: 1., -.5: -.2})
            multi_measurement = replace(measured_request, detector_fit={
                **measured_request.detector_fit, "te1_coordinate": -.5, "maximum_trials": 2})
            self.assertEqual(continue_request(multi_measurement).step, Step.DETECTOR_MEASUREMENT)
            self.assertEqual(detector_calls, [0., -.5])
            self.assertEqual(measured_coordinates, [0., -.5])

            for cap, probe, slopes, expected, error in (
                (None, -.5, {0.: 1.}, [0.], "measured detector slope"),
                (2, -.5, {0.: 1., -.5: -.6}, [0., -.5], "measured detector slope"),
                (3, -.5, {0.: 1., -.5: -.6, -.3125: .2}, [0., -.5, -.3125], None),
                (3, -.5, {0.: 1., -.5: -.2}, [0., -.5], None),
                (3, 0., {0.: 1.}, [0.], "authored nonzero signed TE1 probe"),
                (3, 1., {0.: 1., 1.: .75}, [0., 1.], "within one fine step"),
                (3, -.5, {0.: 1., -.5: -.6, -.3125: .5}, [0., -.5, -.3125], "measured detector slope"),
            ):
                with self.subTest(probe=probe, slopes=slopes):
                    detector_slopes.clear()
                    detector_slopes.update(slopes)
                    detector_calls.clear()
                    detector_publications.clear()
                    configured = dict(request.detector_fit, te1_coordinate=probe)
                    if cap is not None:
                        configured["maximum_trials"] = cap
                    next_request = MrOperatingPointRequest(
                        resume=stripe_id, transport=request.transport, detector_fit=configured)
                    if error is None:
                        focused = continue_request(next_request)
                        self.assertEqual(focused.step, Step.DETECTOR_FOCUS)
                    else:
                        with self.assertRaisesRegex(ValueError, error):
                            continue_request(next_request)
                    self.assertEqual(detector_calls, expected)
                    self.assertEqual(detector_publications, [expected[-1]] if error is None else [])

    def test_native_fresh_entry_keeps_store_limits_and_stops_a_failed_fit(self):
        from unittest.mock import patch

        from msplatform.applications import mr_field_execution as fields, mr_operating_point as operating
        from msplatform.storage import ArtifactStore

        saved = self.calculations
        source_request = object()
        stalled_runs = []

        def focus(_store, chosen, *, source_run_id, reference_particle_id, request_run_id):
            self.assertEqual((source_run_id, reference_particle_id), ("ordinary-oa", 7))
            self.assertEqual(request_run_id, 'contract')
            return saved.focus_oa(chosen)

        def fail_fit(_store, _work, _oa, *, run_id, response_run, request_run_id):
            self.assertEqual(response_run, "mirror__samples")
            self.assertEqual(request_run_id, 'contract')
            stalled_runs.append(run_id)
            raise ValueError("unfit measured mirror")

        with (
            TemporaryDirectory() as folder,
            patch("msplatform.applications.native_tracing.run_native_trace",
                  return_value={"run_id": "ordinary-oa"}) as native_oa,
            patch.object(operating, "publish_oa_focus_workpoint", side_effect=focus),
            patch.object(fields, "run_focused_mirror_response", return_value={
                "status": "success", "writers_confirmed": True, "store_run_id": "mirror-parent",
                "manifest": {"path": "runs/mirror__samples/run_manifest.json"}}),
            patch.object(operating, "publish_sampled_mirror_workpoint", side_effect=fail_fit),
            patch.object(operating, "hold_published_workpoint", side_effect=lambda _, run: saved.hold_workpoint(run)),
        ):
            store = ArtifactStore(Path(folder), high_water_bytes=200, low_water_bytes=100, safety_bytes=50)
            with self.assertRaisesRegex(ValueError, "unfit measured mirror"):
                fields._continue_operating_point(MrOperatingPointRequest(
                    assembly_asset_id=self.design.assembly_asset_id, conditions_asset_id=self.design.conditions_asset_id,
                    mirror_field={}, mirror_fit={}, oa={"request": source_request, "reference_particle_id": 7,
                    "reserve_bytes": 17}), artifact_store=store, context=None,
                    source_revision="1" * 40, request_run_id='contract', stamp='20261212_000000', resume=None)
            native_oa.assert_called_once_with(source_request, context=None, artifact_root=store.root,
                high_water_bytes=200, low_water_bytes=100, safety_bytes=50, reserve_bytes=17,
                source_revision="1" * 40)
            run, = stalled_runs
            self.assertEqual(store.run_status(run)["execution_status"], "failed")
            self.assertEqual(store.recover_interrupted_runs(), [])

    def test_public_calculate_resumes_only_the_matching_request_and_rejects_forks(self):
        from unittest.mock import patch

        from msplatform.applications import mr_field_execution as fields
        from msplatform.execution.context import ExecutionContext
        from msplatform.io.file_identity import file_sha256
        from msplatform.storage import ArtifactStore
        from msplatform.applications import mr_operating_point as operating

        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / 'store')
            assets = []
            for name in ('assembly', 'conditions', 'response'):
                work = store.new_work()
                (work / 'input.json').write_text(json.dumps({'name': name}), encoding='utf-8')
                assets.append(store.put_asset('fixture', name, work))
            source_run, work = store.begin_run(scope='oa', operation='source')
            with store.run_writer(source_run):
                store.mark_running(source_run)
                (work / 'source.json').write_text('{}', encoding='utf-8')
                store.publish_run(work, run_id=source_run)
            source_hash = file_sha256(store.inspect_run(source_run) / 'run_manifest.json')
            policy = root / 'policy.json'
            policy.write_text(json.dumps({'schema_version': 1, 'role': 'execution_stage_policy', 'stages': {}}),
                              encoding='utf-8')
            context = ExecutionContext(workspace=root, python_executable=root / 'python',
                powershell_executable=root / 'pwsh', tools={}, host_state_path=root / 'host.sqlite3',
                policy_path=policy, stage_policy_path=policy)
            design = Design(*assets[:2])
            calls = []

            def focus(_store, chosen, *, source_run_id, reference_particle_id, request_run_id):
                self.assertEqual((source_run_id, reference_particle_id), (source_run, 1))
                calls.append(('oa', request_run_id))
                run, work = store.begin_run(scope='mrtof', operation='operating-point')
                with store.run_writer(run):
                    store.mark_running(run)
                    (work / 'oa_focus.json').write_text(json.dumps({'source_run_id': source_run,
                        'source_manifest_sha256': source_hash}), encoding='utf-8')
                    return publish_workpoint(store, work, chosen, Step.OA_FOCUS, None, run_id=run,
                                             required_assets=(), request_run_id=request_run_id)

            def mirror(_store, work, previous, *, run_id, response_run, marker, request_run_id):
                calls.append(('mirror-' + marker, request_run_id))
                (work / 'mirror.json').write_text(json.dumps({'response_run': response_run}), encoding='utf-8')
                return publish_workpoint(store, work, design, Step.MIRROR, previous, run_id=run_id,
                                         required_assets=(assets[2],), request_run_id=request_run_id)

            def drift(_store, work, previous, *, run_id, request_run_id):
                calls.append(('drift', request_run_id))
                (work / 'drift_period.json').write_text(json.dumps({'response_run': 'synthetic-response',
                                                                   'reference_particle_id': 1}),
                                                        encoding='utf-8')
                return publish_workpoint(store, work, design, Step.DRIFT_PERIOD, previous, run_id=run_id,
                                         required_assets=(assets[2],), request_run_id=request_run_id)

            @contextmanager
            def sources(_store, point):
                self.assertEqual(point.step, Step.DRIFT_PERIOD)
                yield dict(focused_input_asset='fixture', source_request={'path': 'source'},
                           source_record={'path': 'birth'})

            def stop_before_native(*_args, **_kwargs):
                calls.append(('native-boundary', None))
                raise RuntimeError('fixture native boundary')

            def author(marker):
                return MrOperatingPointRequest(assembly_asset_id=assets[0], conditions_asset_id=assets[1],
                    oa={'source_run_id': source_run, 'reference_particle_id': 1}, mirror_field={},
                    mirror_fit={'marker': marker}, transport={'field_request': {}}, prism_fit={})

            revision = 'a' * 40
            with (patch.object(store, 'native_run_status', return_value={'state': 'ready', 'asset_id': assets[2]}),
                  patch('msplatform.applications.mr_operating_point.publish_oa_focus_workpoint', side_effect=focus),
                  patch('msplatform.applications.mr_operating_point.publish_sampled_mirror_workpoint', side_effect=mirror),
                  patch('msplatform.applications.mr_operating_point.publish_drift_period_workpoint', side_effect=drift),
                  patch.object(fields, 'run_focused_mirror_response', return_value={
                      'status': 'success', 'writers_confirmed': True,
                      'manifest': {'path': 'runs/synthetic-response/run_manifest.json'}}),
                  patch.object(fields, 'hold_prism_transport_sources', side_effect=sources),
                  patch.object(fields, 'trace_prism_transport', side_effect=stop_before_native)):
                for marker in ('A', 'B'):
                    with self.assertRaisesRegex(RuntimeError, 'fixture native boundary'):
                        calculate(author(marker), artifact_store=store, context=context,
                                  approved_native=True, source_revision=revision)
                self.assertEqual([name for name, _ in calls],
                                 ['oa', 'mirror-A', 'drift', 'native-boundary',
                                  'oa', 'mirror-B', 'drift', 'native-boundary'])
                contract_a, contract_b = calls[0][1], calls[4][1]
                self.assertNotEqual(contract_a, contract_b)
                b_runs = [row for row in store.list_runs(scope='mrtof')
                          if row['execution_status'] == 'succeeded'
                          and Path(row['run_path']).parent.name == 'operating-point'
                          and json.loads((store.inspect_run(row['run_id']) / 'summary.json').read_text())
                          .get('request_run_id') == contract_b]
                b_by_step = {json.loads((store.inspect_run(row['run_id']) / 'summary.json').read_text())['step']:
                             row['run_id'] for row in b_runs}
                self.assertEqual(set(b_by_step), {'oa_focus', 'mirror', 'drift_period'})
                calls.clear()
                with self.assertRaisesRegex(RuntimeError, 'fixture native boundary'):
                    calculate(author('B'), artifact_store=store, context=context,
                              approved_native=True, source_revision=revision)
                self.assertEqual(calls, [('native-boundary', None)])
                # A new Store instance must resolve the original request ID,
                # keeping its existing published prefix without redispatch.
                calls.clear()
                cold = ArtifactStore(root / 'store')
                with patch.object(cold, 'native_run_status', return_value={'state': 'ready', 'asset_id': assets[2]}):
                    with self.assertRaisesRegex(RuntimeError, 'fixture native boundary'):
                        calculate(MrOperatingPointRequest(resume=contract_b), artifact_store=cold,
                                  context=context, approved_native=True, source_revision=revision)
                self.assertEqual(calls, [('native-boundary', None)])
                calls.clear()
                with self.assertRaisesRegex(RuntimeError, 'fixture native boundary'):
                    calculate(MrOperatingPointRequest(resume=b_by_step['oa_focus']), artifact_store=store,
                              context=context, approved_native=True, source_revision=revision)
                self.assertEqual(calls, [('native-boundary', None)])
                with self.assertRaisesRegex(ValueError, 'software revision differs'):
                    calculate(MrOperatingPointRequest(resume=b_by_step['mirror']), artifact_store=store,
                              context=context, approved_native=True, source_revision='b' * 40)
                # Real public author, Store and lineage; only the scientific payload writers are inert.
                def submit(request):
                    return calculate(request, artifact_store=store, context=context,
                                     approved_native=True, source_revision=revision)

                def prism_point(step, previous):
                    contract = json.loads((store.inspect_run(previous.run_id) / 'summary.json').read_bytes())['request_run_id']
                    calls.append((step.value, contract))
                    run, work = store.begin_run(scope='mrtof', operation='operating-point')
                    with store.run_writer(run):
                        store.mark_running(run)
                        row = dict(trajectory={}, qualification='measured_only', targets={}, tolerances=None)
                        (work / f'{step.value}.json').write_text(json.dumps(row), encoding='utf-8')
                        return publish_workpoint(store, work, design, step, previous, run_id=run,
                                                 required_assets=(assets[2],), request_run_id=contract)

                calls.clear()
                before = store.list_runs(scope='mrtof')
                for bad in ('not_a_step', Step.DETECTOR_MEASUREMENT.value):
                    with self.subTest(stop_after=bad), self.assertRaises(ValueError):
                        submit(replace(author('C'), stop_after=bad))
                with self.assertRaisesRegex(ValueError, 'not reachable'):
                    submit(replace(author('C'), stop_after=Step.DETECTOR_MEASUREMENT.value,
                                   transport={'unused_fixture': root / 'must-not-be-probed'}))
                with self.assertRaisesRegex(ValueError, 'cannot precede start_from'):
                    submit(replace(author('C'), start_from=Step.SECOND_PRISM.value, stop_after=Step.OA_FOCUS.value))
                with self.assertRaisesRegex(ValueError, 'select it with resume'):
                    submit(replace(author('C'), start_from=Step.SECOND_PRISM.value))
                self.assertEqual(calls, [])
                self.assertEqual(store.list_runs(scope='mrtof'), before)
                scoped = replace(author('C'), start_from=Step.OA_FOCUS.value, stop_after=Step.OA_FOCUS.value)
                oa = submit(scoped)
                self.assertEqual(oa['step'], Step.OA_FOCUS.value)
                _, contract_c = calls.pop()
                self.assertEqual(calls, [])
                publication = store.inspect_run(contract_c)
                frozen_names = ('operating_request.json', 'stage_policy.json', 'run_manifest.json')
                frozen = {name: (publication / name).read_bytes() for name in frozen_names}
                self.assertTrue({'start_from', 'stop_after'}.isdisjoint(
                    json.loads(frozen['operating_request.json'])['identity']['request']))
                self.assertEqual(submit(scoped), oa)
                self.assertEqual(calls, [])

                failed_id, draft = store.begin_run(scope='mrtof', operation='operating-point')
                with store.run_writer(failed_id):
                    store.mark_running(failed_id)
                    (draft / 'summary.json').write_text(json.dumps(dict(role='mr_operating_point',
                        request_run_id=contract_c, previous_run_id=oa['run_id'], step=Step.MIRROR.value)),
                        encoding='utf-8')
                    self.assertEqual(submit(scoped), oa)
                    store.finish_run(failed_id, 'failed', reason='interrupted before publication')
                drift_only = submit(MrOperatingPointRequest(resume=contract_c, stop_after=Step.DRIFT_PERIOD.value))
                self.assertEqual([name for name, _ in calls], ['mirror-C', 'drift'])
                calls.clear()
                with self.assertRaisesRegex(ValueError, 'needs a sealed first_prism workpoint in this request'):
                    submit(MrOperatingPointRequest(resume=contract_c, start_from=Step.SECOND_PRISM.value))
                self.assertEqual(calls, [])
                with (
                    patch.object(operating, 'hold_first_prism_trajectory', return_value=(object(), assets[2])),
                    patch.object(operating, '_check_prism_result_policy', return_value=(object(), assets[2], None)),
                    patch.object(operating, '_check_fitted_transport'),
                    patch.object(fields, 'trace_prism_transport',
                                 side_effect=lambda _context, *, drift, **_: prism_point(Step.FIRST_PRISM, drift)),
                    patch.object(fields, 'fit_prism_transport') as fit,
                ):
                    first = submit(MrOperatingPointRequest(resume=drift_only['run_id'],
                        start_from=Step.FIRST_PRISM.value, stop_after=Step.FIRST_PRISM.value))
                    self.assertEqual(calls, [(Step.FIRST_PRISM.value, contract_c)])
                    calls.clear()
                    p2_only = MrOperatingPointRequest(resume=first['run_id'],
                        start_from=Step.SECOND_PRISM.value, stop_after=Step.SECOND_PRISM.value)
                    with self.assertRaisesRegex(ValueError, 'does not match the resume workpoint'):
                        submit(replace(p2_only, resume=drift_only['run_id']))
                    for bad in (Step.DRIFT_PERIOD, Step.FIRST_PRISM):
                        with self.subTest(stop_after=bad), self.assertRaisesRegex(ValueError, 'not reachable'):
                            submit(replace(p2_only, start_from=None, stop_after=bad.value))
                    with self.assertRaisesRegex(ValueError, 'different design'):
                        submit(replace(p2_only, assembly_asset_id=assets[2], conditions_asset_id=assets[1]))
                    fit.assert_not_called()
                    self.assertEqual(calls, [])
                    fit.side_effect = RuntimeError('inert P2 failed before publication')
                    with self.assertRaisesRegex(RuntimeError, 'inert P2 failed') as failed:
                        submit(p2_only)
                    self.assertIn('MR resume run_id: ' + first['run_id'], failed.exception.__notes__)
                    self.assertEqual(calls, [])
                    fit.side_effect = lambda _context, *, first_prism, **_: prism_point(Step.SECOND_PRISM, first_prism)
                    second = submit(p2_only)
                    self.assertEqual((second['step'], second['previous_run_id']),
                                     (Step.SECOND_PRISM.value, first['run_id']))
                    self.assertEqual(calls, [(Step.SECOND_PRISM.value, contract_c)])
                    calls.clear()
                    self.assertEqual(submit(p2_only), second)
                    self.assertEqual(submit(replace(p2_only, resume=contract_c)), second)
                    self.assertEqual(submit(replace(author('C'), start_from=p2_only.start_from,
                                                    stop_after=p2_only.stop_after)), second)
                    self.assertEqual(submit(scoped), oa)  # the same author now has later workpoints
                    self.assertEqual(calls, [])
                    for start in (None, Step.SECOND_PRISM.value, Step.STRIPE_FOCUS.value):
                        with (self.subTest(start_from=start),
                              patch.object(operating, 'fit_stripe_workpoint',
                                           side_effect=RuntimeError('fixture next stage only')) as stripe,
                              self.assertRaisesRegex(RuntimeError, 'fixture next stage only')):
                            submit(replace(author('C'), start_from=start))
                        stripe.assert_called_once()
                        self.assertEqual(stripe.call_args.args[1].run_id, second['run_id'])
                        self.assertEqual(calls, [])
                    with self.assertRaisesRegex(ValueError, 'select it with resume'):
                        submit(replace(author('C'), prism_fit={'maximum_trials': 2}, start_from=Step.SECOND_PRISM.value))
                    fit.side_effect = RuntimeError('authorized successor dispatch')
                    with self.assertRaisesRegex(RuntimeError, 'authorized successor dispatch'):
                        submit(replace(p2_only, prism_fit={'maximum_trials': 2}))
                    successor = fit.call_args.kwargs['continuation_run_id']
                    self.assertNotEqual(successor, contract_c)
                    self.assertEqual(fit.call_args.kwargs['first_prism'].run_id, first['run_id'])
                self.assertEqual({name: (publication / name).read_bytes() for name in frozen_names}, frozen)
                self.assertEqual(len(store.list_runs(scope='mrtof', operation='operating-request')), 4)

                # One fresh author, no stage window. Keep actual Store publications and cold reads.
                from types import SimpleNamespace

                def stripe_inputs(held, owner, run):
                    parent = held.enter_context(hold_published_workpoint(owner, run))
                    return SimpleNamespace(parent=parent, model={}, numerics={}, seed=(-200., 250.))

                stripe_trial = dict(trajectory={}, trajectory_asset_id=assets[2], field_assets=[],
                    stripe_biases_v=[-200., 250.], observation=dict(Stripe_slow_turn_y_minus_L_mm=.05,
                    Stripe_target_phase_y_minus_origin_mm=-.05,
                    first_slow_turn_signature=dict(status='observed', phase_key={'direction_z': -1})))
                detector = dict(trajectory={}, trajectory_asset_id=assets[2], incident_plane_tof_slope_us_per_mm=.06)
                full = replace(author('full'), detector_fit=dict(te1_coordinate=0., half_span_mm=.1,
                                                                 incident_plane_offset_mm=.5))
                calls.clear()
                with (
                    patch.object(operating, 'hold_first_prism_trajectory', return_value=(object(), assets[2])),
                    patch.object(operating, '_check_prism_result_policy', return_value=(object(), assets[2], None)),
                    patch.object(operating, '_check_fitted_transport'),
                    patch.object(fields, 'trace_prism_transport',
                                 side_effect=lambda _context, *, drift, **_: prism_point(Step.FIRST_PRISM, drift)),
                    patch.object(fields, 'fit_prism_transport',
                                 side_effect=lambda _context, *, first_prism, **_: prism_point(Step.SECOND_PRISM, first_prism)),
                    patch.object(operating, '_hold_stripe_inputs', side_effect=stripe_inputs),
                    patch('msplatform.components.multi_reflection_tof.workpoint_math.select_stripe_trial', return_value=stripe_trial) as select,
                    patch.object(operating, '_check_stripe_trial', return_value=(stripe_trial, object())),
                    patch.object(operating, 'measure_detector_focus', return_value=detector) as measure,
                    patch.multiple(operating, _hold_authored_transport_trial=lambda *_: (None, None),
                                   _read_prism_particle_data=lambda *_: None),
                    patch.object(operating, '_read_detector_trial', side_effect=lambda *a, **k: (dict(detector), object())),
                ):
                    end = submit(full)
                    contract = calls[0][1]
                    chain = []
                    current = end['run_id']
                    while current:
                        summary = json.loads((store.inspect_run(current) / 'summary.json').read_bytes())
                        self.assertEqual(summary['request_run_id'], contract)
                        chain.append(Step(summary['step']))
                        current = summary['previous_run_id']
                    self.assertEqual(chain[::-1], [step for step in Step if step is not Step.DETECTOR_FOCUS])
                    cold = ArtifactStore(root / 'store')
                    before = cold.list_runs()
                    calls.clear()
                    for same in (full, MrOperatingPointRequest(resume=contract)):
                        self.assertEqual(calculate(same, context=context, artifact_store=cold,
                            approved_native=True, source_revision=revision), end)
                    self.assertEqual(cold.list_runs(), before)
                    self.assertEqual(calls, [])
                    select.assert_called_once()
                    measure.assert_called_once()

                with hold_published_workpoint(store, b_by_step['mirror']) as parent:
                    fork, work = store.begin_run(scope='mrtof', operation='operating-point')
                    with store.run_writer(fork):
                        store.mark_running(fork)
                        (work / 'drift_period.json').write_text(json.dumps({'response_run': 'synthetic-response'}),
                                                                encoding='utf-8')
                        publish_workpoint(store, work, design, Step.DRIFT_PERIOD, parent, run_id=fork,
                                          required_assets=(assets[2],), request_run_id=contract_b)
                calls.clear()
                for stop_after in (None, Step.MIRROR.value):
                    with self.subTest(stop_after=stop_after), self.assertRaisesRegex(
                            ValueError, 'conflicting published workpoint'):
                        submit(replace(author('B'), stop_after=stop_after))
                self.assertEqual(calls, [])

    def test_alignment_consumes_calculated_focus_even_after_geometry_changes(self):
        from msplatform.components.orthogonal_accelerator.accelerator_time_focus import accelerator_state

        mount = RigidTransform("oa", "mr", ((0, 0, 1), (0, 1, 0), (-1, 0, 0)), (3, 5, 7))
        for gap1, gap2, repeller, intermediate, target_z in (
            (10.0, 20.0, 30.0, 20.0, 60.0),
            (30.0, 70.0, 100.0, 70.0, 270.0),
        ):
            with self.subTest(gap1=gap1, gap2=gap2):
                result = accelerator_state(repeller, intermediate, gap1, gap2)
                focal_distance = result.first_order_focus_drift_mm
                self.assertAlmostEqual(focal_distance, gap1 + 2.0 * gap2)
                focus = FramedPosition("oa", (0, 0, -focal_distance))
                axis_point = FramedPosition("mr", (0, 0, target_z))
                aligned = align_oa_focus(focus, axis_point, mount)
                self.assertEqual(aligned.rotation, mount.rotation)
                for actual, expected in zip(aligned.transform_position(focus).coordinates_mm,
                                            axis_point.coordinates_mm, strict=True):
                    self.assertAlmostEqual(actual, expected)
                self.assertAlmostEqual(aligned.transform_position(
                    FramedPosition("oa", (0, 0, 0))).coordinates_mm[0], focal_distance)

    def test_alignment_rejects_an_axis_point_in_a_different_frame(self):
        with self.assertRaisesRegex(ValueError, "destination frame"):
            align_oa_focus(FramedPosition("oa", (0, 0, 0)), FramedPosition("global", (0, 0, 0)),
                           RigidTransform.identity("oa"))

    def test_mirror_refinement_follows_axial_energy_and_field_not_fixed_z(self):
        from math import pi, sqrt
        import numpy as np
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
            AxisFieldResponseBasis, reduced_period_from_basis,
        )

        # E_z=-2z gives potential z². With four times the drive the
        # same axial energies turn at half the distance from the center.
        z = np.asarray([-10., -6., -2., 0., 1., 3., 6., 10.])
        responses = np.column_stack((-2. * z, np.zeros((len(z), 3))))
        field = AxisFieldResponseBasis(z, responses, 1.)
        for drive, expected in ((1., ((-3.25, -1.75), (1.75, 3.25))),
                                (4., ((-1.75, -.75), (.75, 1.75)))):
            with self.subTest(drive=drive):
                actual = mirror_turning_bands(field, (drive, 0., 0., 0.),
                                              (4., 9.), margin_mm=.25)
                np.testing.assert_allclose(actual, expected, rtol=0., atol=1e-12)
                period, turns = reduced_period_from_basis(field, 9., (drive, 0., 0., 0.))
                self.assertAlmostEqual(period, pi / sqrt(drive))
                np.testing.assert_allclose(turns, (actual[0][0] + .25, actual[1][1] - .25),
                                           rtol=0., atol=1e-12)
        with self.assertRaisesRegex(ValueError, "no retained first mirror turn"):
            mirror_turning_bands(field, (1., 0., 0., 0.), (121.,), margin_mm=0.)
        low, high = sqrt(3.), sqrt(10.)
        np.testing.assert_allclose(mirror_turning_bands(field, (1., 0., 0., 0.), (4., 9.),
                                                        margin_mm=0., derivative_step_v=1.),
                                   ((-high, -low), (low, high)), rtol=0., atol=1e-12)
        with self.assertRaisesRegex(ValueError, "no retained first mirror turn"):
            mirror_turning_bands(field, (1., 0., 0., 0.), (99.,), margin_mm=0., derivative_step_v=2.)

    def test_five_pa_grid_uses_separate_pitches_and_contains_sampled_turns(self):
        import numpy as np
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import AxisFieldResponseBasis
        from msplatform.components.multi_reflection_tof.native_field_science import plan_five_region_mirror_grid

        geometry, settings = mirror_mesh_fixture()
        z = np.arange(-240., 241.)
        field = AxisFieldResponseBasis(z, np.column_stack((-2. * z, np.zeros((z.size, 3)))), 1.)
        bands = mirror_turning_bands(field, (1., 0., 0., 0.), (111.**2, 180.**2), margin_mm=1.)
        initial = plan_five_region_mirror_grid(geometry, **settings)["windows"]
        refined = plan_five_region_mirror_grid(geometry, turn_bands_mm=bands, **settings)["windows"]
        self.assertEqual([w["pitch_mm"] for w in refined], settings["local_pitches_mm"])
        self.assertLess(refined[0]["active_box_mm"][2][0], initial[0]["active_box_mm"][2][0])
        self.assertGreater(refined[-1]["active_box_mm"][2][1], initial[-1]["active_box_mm"][2][1])
        for window, band in zip((refined[-1], refined[0]), bands, strict=True):
            lower, upper = window["active_box_mm"][2]
            self.assertLessEqual(lower, band[0])
            self.assertGreaterEqual(upper, band[1])
        for high, low in zip(refined[:-1], refined[1:], strict=True):
            cut = high["active_box_mm"][2][0]
            self.assertEqual(cut, low["active_box_mm"][2][1])
            self.assertLess(high["box_mm"][2], cut)
            self.assertGreater(low["box_mm"][5], cut)
        with self.assertRaisesRegex(ValueError, "cannot cover the sampled turns"):
            plan_five_region_mirror_grid(geometry, turn_bands_mm=((-181., -95.), (95., 181.)), **settings)

    def test_mirror_starts_from_observed_focus_and_mr_axial_velocity(self):
        from msplatform.analysis.oa_focus_events import focus_plane_measurements
        from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C

        birth = dict(particle_id=7, species_id="reference", mass_kg=40 * AMU_KG, charge_state=2,
                     position_m=(0., 0., .01), velocity_m_s=(0., 0., 0.), time_s=0.)
        terminal = dict(birth, position_m=(0., 0., -.02), time_s=9e-6)
        exit_event = dict(birth, event_kind="observation", surface_id="exit", event_sequence=1,
                          position_m=(0., 0., 0.), velocity_m_s=(100., 200., -300.), time_s=1e-6)
        focus_event = dict(exit_event, surface_id="focus", event_sequence=2,
                           position_m=(.002, .003, -.010), time_s=2e-6)
        mount = RigidTransform("oa", "mr", ((0, 0, 1), (0, 1, 0), (-1, 0, 0)), (3, 5, 7))
        axis_point = FramedPosition("mr", (0., 30., 0.))
        def analyze(events):
            return focus_plane_measurements([birth], [terminal], events, frame_id="oa",
                exit_surface_id="exit", focus_surface_id="focus", exit_z_m=0.,
                focus_z_m=-.010, plane_tolerance_m=1e-8)

        mr_identity = RigidTransform.identity("mr")
        pose, _, energy = place_observed_oa_focus(
            analyze([exit_event, focus_event]), birth, mr_focus_y_mm=30., oa_pose=mount, mr_pose=mr_identity)
        self.assertEqual(pose.transform_position(FramedPosition("oa", (2., 3., -10.))), axis_point)
        expected = 0.5 * birth["mass_kg"] * 100.**2 / (2. * ELEMENTARY_CHARGE_C)
        self.assertAlmostEqual(energy, expected)
        rotated = RigidTransform("mr", "assembly", ((0, 0, 1), (0, 1, 0), (-1, 0, 0)), (6., 7., 8.))
        _, observed, rotated_energy = place_observed_oa_focus(
            analyze([exit_event, focus_event]), birth, mr_focus_y_mm=30.,
            oa_pose=mount.then(rotated), mr_pose=rotated)
        self.assertEqual(tuple(observed["position_mm"]), rotated.transform_position(axis_point).coordinates_mm)
        self.assertNotAlmostEqual(abs(observed["velocity_m_s"][2]), 100.)
        self.assertAlmostEqual(rotated_energy, expected)
        with self.assertRaisesRegex(ValueError, "no observed focus crossing"):
            place_observed_oa_focus(
                analyze([exit_event]), birth, mr_focus_y_mm=30., oa_pose=mount, mr_pose=mr_identity)

    def test_traces_and_cold_reads_actual_oa_stage_without_a_private_format(self):
        from math import pi, sqrt

        import numpy as np
        from unittest.mock import patch

        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS, AxisFieldResponseBasis
        from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.results.particle_data import read_particle_data, write_particle_data
        from msplatform.storage import ArtifactStore
        from msplatform.tracing import trace_particles

        template = Path(__file__).resolve().parents[4] / "research/reference_trace/inputs/uniform_e.toml"
        inputs = read_trace_author(template).to_dict()
        inputs["frame_id"] = "oa"
        inputs["field_source"]["electric_field_v_m"] = [0., 0., 0.]
        speed = sqrt(2 * 4000 * ELEMENTARY_CHARGE_C / (100 * AMU_KG))
        inputs["initial_states"][0].update(position_m=[.001, .070, .002], velocity_m_s=[0., 0., -speed])
        inputs["surfaces"] = [dict(surface_id=name, component_id="reference_cell",
            electrode_id=None, axis=2, position_m=z, kind="observation")
            for name, z in (("exit", 0.), ("focus", -.003))]
        result = trace_particles(inputs)
        from msplatform.analysis.oa_focus_events import focus_plane_measurements
        clock = dict(clock_epoch_id="fixture-clock", authority_sha256="a"*64)
        metadata = dict(schema_version=3, frame_id="oa", clock=dict(inputs["clock"], **clock), species=inputs["species"])
        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / "store")
            assets = []
            for role in ("geometry", "conditions", "fields"):
                work = store.new_work()
                if role == "geometry":
                    (work / "composition_plan.json").write_text("{}", encoding="utf-8")
                elif role == "conditions":
                    import msplatform

                    source = Path(msplatform.__file__).parent / "components/multi_reflection_tof/config/mr_physical_model_v2.json"
                    (work / "physical_model.json").write_bytes(source.read_bytes())
                else:
                    (work / "input.json").write_text("{}", encoding="utf-8")
                assets.append(store.put_asset(role, role, work))
            design = Design(*assets[:2])
            source_run, work = store.begin_run()
            with store.run_writer(source_run):
                store.mark_running(source_run)
                write_particle_data(work, result, metadata=metadata)
                store.publish_run(work, run_id=source_run, required_assets=(assets[2],))
            native = store.inspect_run(source_run)
            data = read_particle_data(native)
            measurements = focus_plane_measurements(data["initial_states"], data["terminal_states"], data["events"],
                frame_id="oa", exit_surface_id="exit", focus_surface_id="focus", exit_z_m=0.,
                focus_z_m=-.003, plane_tolerance_m=1e-9)
            mount = RigidTransform("oa", "mr", ((1, 0, 0), (0, 1, 0), (0, 0, 1)), (0, 0, 0))
            source_pose = RigidTransform("oa", "oa", mount.rotation, (0., 70., 0.))
            observation = dict(data=data, result={"measurements": measurements},
                composition={"instances": [{"transform": source_pose.to_contract()}]},
                manifest_path=native / "run_manifest.json", birth_sha256="a" * 64, required_assets=(assets[2],))
            bad_work = store.new_work()
            bad_model = json.loads(source.read_text(encoding="utf-8"))
            bad_model["accelerator"]["focus_project_position_mm"][0] = .5
            (bad_work / "physical_model.json").write_text(json.dumps(bad_model), encoding="utf-8")
            bad_design = Design(design.assembly_asset_id, store.put_asset("conditions", "off-axis", bad_work))
            focus_arguments = dict(source_run_id=source_run, reference_particle_id=1)
            with (patch("msplatform.applications.oa_focus_results.hold_focus_trace", return_value=nullcontext(observation)),
                  patch("msplatform.applications.mr_operating_point._assembly_mount",
                        side_effect=lambda _store, _design, owner: mount if owner == "orthogonal_accelerator"
                        else RigidTransform.identity("mr"))):
                with self.assertRaisesRegex(ValueError, "outside the MR symmetry axis"):
                    publish_oa_focus_workpoint(store, bad_design, **focus_arguments)
                with self.assertRaisesRegex(ValueError, "designated reference birth"):
                    publish_oa_focus_workpoint(store, design, **dict(focus_arguments, reference_particle_id=23))
                run = publish_oa_focus_workpoint(store, design, **focus_arguments)
            cold = ArtifactStore(root / "store")
            with hold_published_workpoint(cold, run) as point:
                self.assertEqual(point.step, Step.OA_FOCUS)
                published = cold.inspect_run(run)
                proof = json.loads((published / "oa_focus.json").read_text(encoding="utf-8"))
                self.assertAlmostEqual(proof["oa_pose"]["translation_mm"][0], -1.)
                self.assertAlmostEqual(proof["oa_pose"]["translation_mm"][1], -50.)
                self.assertAlmostEqual(proof["oa_pose"]["translation_mm"][2], 3.)
                self.assertEqual(proof["reference_state"]["frame_id"], "mr")
                self.assertAlmostEqual(proof["reference_state"]["position_mm"][2], 0.)
                self.assertAlmostEqual(proof["reference_state"]["position_mm"][1], -50.)
                self.assertAlmostEqual(proof["reference_state"]["velocity_m_s"][2], -speed)
                self.assertAlmostEqual(proof["mirror_axial_energy_per_charge_v"], 4000.)
                self.assertEqual(proof["source_run_id"], source_run)
                self.assertFalse((published / "particle_data").exists())
                self.assertEqual(read_particle_data(native)["events"], result.events)
                self.assertIn(assets[2], json.loads((published / "run_manifest.json").read_text())["required_assets"])
                cold.collect(target_bytes=1)
                self.assertEqual(cold.asset_status(design.assembly_asset_id)["state"], "ready")
            z = np.arange(-240., 241.)
            # Software-only staged response: replace the native evidence reader, not the
            # numerical fit, Store activation, checkpoint publication or cold reopen.
            response_run = "mirror-responses"
            with cold.inplace_asset("native_stage", response_run, run_id=response_run) as (
                response_asset, response_root, _, seal,
            ):
                response_manifest = response_root / "runs" / response_run / "run_manifest.json"
                response_manifest.parent.mkdir(parents=True)
                response_manifest.write_text("{}", encoding="utf-8")
                seal()
            field = AxisFieldResponseBasis(z, np.column_stack((-6400. * z, *(0. * z for _ in range(3)))), 10000.)
            def admitted_response(held, received_store, path, *, hold_focus):
                self.assertIs(received_store, cold)
                self.assertEqual((path, hold_focus.keywords["run"]), (response_manifest, run))
                held.enter_context(cold.claim_verified(response_asset))
                return None, None, None, field, None

            mirror_run, work = cold.begin_run()
            with cold.run_writer(mirror_run), patch(
                "msplatform.applications.mr_condition_sources.hold_sampled_mirror_response_pair",
                side_effect=admitted_response,
            ) as reader:
                cold.mark_running(mirror_run)
                options = dict(run_id=mirror_run, seed_voltages_v=(1., 0., 0., 0.),
                    energy_offsets_v=(-100., 100.),
                    voltage_bounds_v=dict(zip(GROUPS, ((.5, 1.5), *[(-1., 1.)] * 3), strict=True)),
                    slope_step_v=1., margin_mm=.01,
                    jacobian_relative_step=1e-4, least_squares_relative_tolerance=1e-8)
                with self.assertRaisesRegex(ValueError, "same Store"):
                    publish_sampled_mirror_workpoint(cold, work, point, response_run="absent", **options)
                reader.assert_not_called()
                self.assertEqual(publish_sampled_mirror_workpoint(
                    cold, work, point, response_run=response_run, **options), mirror_run)
                reader.assert_called_once()
            with hold_published_workpoint(cold, mirror_run) as mirror_point:
                self.assertEqual(mirror_point, Workpoint(mirror_run, design, Step.MIRROR, run))
                mirror_root = cold.inspect_run(mirror_run)
                result = json.loads((mirror_root / "mirror.json").read_text(encoding="utf-8"))
                self.assertAlmostEqual(result["reduced_period_mm_per_sqrt_v"], pi / sqrt(.32))
                self.assertEqual(result["qualification"], "measured_only")
                self.assertEqual(result["trial_count"], 1)
                manifest = json.loads((mirror_root / "run_manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(set(manifest["required_assets"]), {response_asset, *assets[:2]})
            drift_run, drift_work = cold.begin_run()
            from types import SimpleNamespace
            with cold.run_writer(drift_run), patch(
                "msplatform.applications.mr_condition_sources.hold_sampled_mirror_response_pair",
                return_value=({"physical_model": {"path": "verified-source"}}, None, None, field, None),
            ) as reader, patch("msplatform.inputs.mr_physical_model.read_current_physical_model",
                               return_value=SimpleNamespace(document={"model_fixture": True})), patch(
                "msplatform.components.multi_reflection_tof.mirror_exact_k.solve_sampled_drift_period",
                return_value=dict(calculated_period_ratio=2.5, voltages_v=(1., 0., 0., 0.)),
            ) as solver:
                cold.mark_running(drift_run)
                self.assertEqual(publish_drift_period_workpoint(cold, drift_work, mirror_point,
                    run_id=drift_run), drift_run)
                self.assertEqual(reader.call_args.kwargs["hold_focus"].keywords["run"], point.run_id)
                self.assertEqual(solver.call_args.args[2]["response_run"], response_run)
            with hold_published_workpoint(cold, drift_run) as drift:
                self.assertEqual(drift, Workpoint(drift_run, design, Step.DRIFT_PERIOD, mirror_run))
                tuned = json.loads((cold.inspect_run(drift_run) / "drift_period.json").read_text())
                self.assertEqual(tuned["turning_bands_mm"], result["turning_bands_mm"])
                self.assertEqual(tuned["voltages_v"], result["voltages_v"])
                self.assertEqual(tuned["reference_state"], json.loads(
                    (published / "oa_focus.json").read_text())["reference_state"])
            (published / "oa_focus.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                with hold_published_workpoint(cold, run):
                    self.fail("modified workpoint reached the consumer")

    def test_post_prism_measurement_requires_original_aperture_crossing_and_turn(self):
        from msplatform.components.multi_reflection_tof.prism_handoff import post_prism_observations

        entry = dict(particle_id=91, time_s=1e-6)
        declaration = dict(particle_id=91, arm_observation_id="p2_low_field_reference",
            arm_aperture_mm=dict(x_mm=[-1., 1.], y_mm=[0., 3.]),
            mirror_regions=dict(positive=dict(z_min_mm=100., z_max_mm=300.)))
        arm = dict(particle_id=91, event_kind="observation", surface_id="p2_low_field_reference",
                   crossing_direction=1, time_s=2e-6, position_m=[0., .001, .015],
                   velocity_m_s=[0., 20., 100.], component_id="mr")
        turn = dict(particle_id=91, event_kind="mr_phase_origin", time_s=3e-6,
                    position_m=[0., .002, .15], velocity_m_s=[0., 20., 0.], component_id="mr")
        edge = dict(arm, position_m=[.001, .001, .015], time_s=1.5e-6)
        earlier_pass = dict(arm, time_s=.5e-6, velocity_m_s=[0., 10., 100.])
        result = post_prism_observations([earlier_pass, edge, arm, turn], entry, declaration)
        self.assertEqual(result, dict(reference_time_s=2e-6, turn_time_s=3e-6,
                                      tangent_ratio_vy_over_vz=.2, positive_mirror_turn_y_mm=2.))
        self.assertIsNone(post_prism_observations([arm], entry, declaration))
        for rows in ([earlier_pass, turn], [edge, turn], [dict(arm, particle_id=90), turn],
                     [arm, dict(turn, time_s=1.5e-6)]):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "ordered post-P2"):
                post_prism_observations(rows, entry, declaration)

    def test_return_stripe_candidate_needs_original_ion_in_slot_after_positive_turn(self):
        from msplatform.components.multi_reflection_tof.prism_handoff import post_prism_observations

        entry = dict(particle_id=91, time_s=1e-6)
        declaration = dict(particle_id=91, arm_observation_id="p2_low_field_reference",
            arm_aperture_mm=dict(x_mm=[-1., 1.], y_mm=[0., 3.]),
            mirror_regions=dict(positive=dict(z_min_mm=100., z_max_mm=300.)))
        arm = dict(particle_id=91, event_kind="observation", surface_id="p2_low_field_reference",
                   crossing_direction=1, time_s=2e-6, position_m=[0., .001, .015],
                   velocity_m_s=[0., 20., 100.], component_id="mr")
        turn = dict(particle_id=91, event_kind="mr_phase_origin", time_s=3e-6,
                    position_m=[0., .002, .15], velocity_m_s=[0., 20., 0.], component_id="mr")
        stripe = dict(arm, surface_id="return_stripe_outer_face", crossing_direction=-1,
                      time_s=5e-6, position_m=[0., .004, .095], velocity_m_s=[0., 20., -100.])

        def gap(x, y, z):
            return z - 95. if -1. < x < 1. and 3. < y < 10. else None

        def candidate(rows):
            measured = post_prism_observations(rows, entry, declaration, stripe_gap=gap,
                                                  plane_tolerance_mm=1e-8)
            return measured.get("stripe_geometric_entry_candidate")

        negatives = [dict(stripe, time_s=2.5e-6), dict(stripe, particle_id=90),
                     dict(stripe, component_id="oa"), dict(stripe, crossing_direction=1),
                     dict(stripe, velocity_m_s=[0., 20., 100.]),
                     dict(stripe, position_m=[.001, .004, .095]),
                     dict(stripe, position_m=[0., .004, .096])]
        for wrong in negatives:
            with self.subTest(wrong=wrong):
                self.assertIsNone(candidate([arm, turn, wrong]))
        self.assertIsNone(candidate([arm, turn]))
        self.assertEqual(candidate([arm, turn, *negatives, stripe]),
            dict(particle_id=91, surface_id="return_stripe_outer_face", time_s=5e-6))

    def test_second_prism_entry_uses_the_same_continuous_reflected_particle(self):
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.results.particle_data import write_particle_data
        from msplatform.tracing import trace_particles

        template = Path(__file__).resolve().parents[4] / "research/reference_trace/inputs/uniform_e.toml"
        inputs = read_trace_author(template).to_dict()
        inputs["frame_id"] = "assembly"
        inputs["field_source"]["electric_field_v_m"] = [100., 0., 0.]
        inputs["numerics"].update(end_time_s=3e-5, max_step_s=1e-7)
        inputs["initial_states"][0].update(position_m=[0., 0., 0.], velocity_m_s=[-1e3, 0., 0.])
        inputs["surfaces"] = [dict(surface_id=name, component_id="reference_cell", electrode_id=None,
                                   axis=0, position_m=x, kind="observation")
                              for name, x in (("first_prism_exit", -.0005), ("negative_mirror_entrance", -.002),
                                              ("second_prism_entry", -.001))]
        result = trace_particles(inputs)
        self.assertEqual([row["crossing_direction"] for row in result.events], [-1, -1, -1, 1, 1, 1])
        with TemporaryDirectory() as folder:
            write_particle_data(Path(folder), result, metadata=dict(schema_version=3,
                frame_id="assembly", clock=inputs["clock"], species=inputs["species"]))
            to_mr = RigidTransform("assembly", "mr", ((0, 0, -1), (0, 1, 0), (1, 0, 0)), (10., 20., 0.))
            physical_model = {"prism_transport": {"second_prism": {"electrode_id": 17},
                "first_prism": {"target_interface": {"axis": "z", "coordinate_mm": -.5}}},
                "mirror": {"inner_face_z_mm": 2.},
                "prisms": {"electrodes": [{"id": 17, "station": "P2"}],
                           "ground_shields": [{"station": "P2", "prism_clearance_polygon_yz_mm": [
                               [19., -1.], [21., -1.], [20., .5]]}]}}
            from msplatform.applications.mr_operating_point import prism_transport_observation_planes
            planes = prism_transport_observation_planes(physical_model, frame_id="mr")
            in_run = [to_mr.inverse().transform_plane(plane) for plane in planes.values()]
            self.assertEqual([plane.center_mm[0] for plane in in_run], [-.5, -2., -1.])
            self.assertEqual([plane.normal for plane in in_run], [(1., 0., 0.)] * 3)
            options = dict(to_mr=to_mr, physical_model=physical_model, plane_tolerance_mm=1e-8)
            row, post_prism = read_prism_transport_observations(Path(folder), reference_particle_id=1, **options)
            self.assertIsNone(post_prism)
            self.assertEqual(row, result.events[-2])
            from types import SimpleNamespace
            from unittest.mock import Mock, patch
            from msplatform.applications import mr_operating_point
            from msplatform.components.multi_reflection_tof.prism_analytic import trace_triangular_hard_boundary_prism
            from msplatform.contracts.particle_physics import ELEMENTARY_CHARGE_C

            point = Workpoint("p1", Design("assembly", "inputs"), Step.FIRST_PRISM, "drift")
            selector = {key: row[key] for key in ("particle_id", "surface_id", "time_s")}
            paths = {"particle_data_" + name.replace(".", "_"): Path(folder) / name for name in (
                "initial_states.parquet", "terminal_states.parquet", "events.parquet",
                "trajectories.h5", "execution.json")}
            trajectory = SimpleNamespace(data_path=paths.__getitem__,
                                         metadata=dict(frame_id="assembly", second_prism_entry=selector,
                                                       prism_biases_v=[118.5, -129.]))
            triangle = [(19.75, 0.), (20.75, 0.), (19.75, 1.)]
            face = [coord for point in triangle for coord in point]
            physical_model["prisms"]["electrodes"][0].update(
                x_bands_mm=[[0., 5.], [15., 20.]], polygons_yz_mm=[face, face])
            physical_model["prism_transport"]["two_prism_injection_l0"] = {
                "voltage_polarity_contract": {"current_initial_search_window_v": {"prism_2": [0.001, 100.]}}}
            birth = result.initial_states[0]
            energy = birth["mass_kg"] * row["velocity_m_s"][0]**2 / (
                2 * abs(birth["charge_state"]) * ELEMENTARY_CHARGE_C)
            expected_voltage = .05 * energy
            ray = trace_triangular_hard_boundary_prism(
                triangle, (20., -1.), (0., 1.), energy, expected_voltage, charge_sign=1)
            vy, vz = ray.resulting_unit_direction_yz
            store = Mock()
            store.claim_verified.return_value = nullcontext(Path(folder))
            store.inspect_run.return_value = Path(folder)
            drift_point = Workpoint("drift", point.design, Step.DRIFT_PERIOD, "mirror")
            drift_result = Path(folder) / "drift_period.json"
            drift_result.write_text(json.dumps(dict(target_tangent_ratio_vy_over_vz=vy / vz)), encoding="utf-8")
            args = (store, point)
            with (
                patch.object(mr_operating_point, "_hold_workpoint_result",
                             return_value=nullcontext((point, trajectory))),
                patch.object(mr_operating_point, "hold_published_workpoint", return_value=nullcontext(drift_point)),
                patch.object(mr_operating_point, "_assembly_mount", return_value=to_mr.inverse()) as mount,
                patch("msplatform.inputs.mr_physical_model.read_current_physical_model",
                      return_value=SimpleNamespace(document=physical_model)) as read_model,
            ):
                first_bias, seed = second_prism_seed(*args)
                self.assertEqual(first_bias, 118.5)
                self.assertAlmostEqual(seed.prism_bias_v, expected_voltage)
                self.assertAlmostEqual(seed.incident_kinetic_energy_per_charge_v, energy)
                mount.assert_called_once_with(store, point.design, "multi_reflection_tof")
                store.claim_verified.assert_called_once_with(point.design.conditions_asset_id)
                read_model.assert_called_once_with(Path(folder) / "physical_model.json")
                wrong = Workpoint(point.run_id, Design("shifted-mount", "inputs"), point.step, point.previous_run_id)
                with self.assertRaisesRegex(ValueError, "same sealed first-prism workpoint"):
                    second_prism_seed(store, wrong)
                drift_result.write_text(json.dumps(dict(target_tangent_ratio_vy_over_vz=-.1)), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "Mirror-Stripe"):
                    second_prism_seed(*args)
                drift_result.write_text(json.dumps(dict(target_tangent_ratio_vy_over_vz=vy / vz)), encoding="utf-8")
                selector["time_s"] = row["time_s"] + 1.
                with self.assertRaisesRegex(ValueError, "uniquely selected"):
                    second_prism_seed(*args)
            with self.assertRaisesRegex(ValueError, "same-particle"):
                read_prism_transport_observations(Path(folder), reference_particle_id=2, **options)
            physical_model["mirror"]["inner_face_z_mm"] = 2.2
            with self.assertRaisesRegex(ValueError, "negative_mirror_entrance observation is outside its physical plane"):
                read_prism_transport_observations(Path(folder), reference_particle_id=1, **options)
            physical_model["mirror"]["inner_face_z_mm"] = 2.
            physical_model["prisms"]["ground_shields"][0]["prism_clearance_polygon_yz_mm"] = [
                [19., -.5], [21., -.5], [20., .5]]
            with self.assertRaisesRegex(ValueError, "second_prism_entry observation is outside its physical plane"):
                read_prism_transport_observations(Path(folder), reference_particle_id=1, **options)

    def test_drift_root_changes_slow_energy_without_changing_mirror_or_axial_energy(self):
        from math import pi, sqrt
        from types import SimpleNamespace as Record
        from unittest.mock import patch
        import numpy as np

        from msplatform.components.multi_reflection_tof import mirror_exact_k
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import AxisFieldResponseBasis
        from msplatform.contracts.drift_phase_contract import OPPOSITE_MIRROR_TURN

        z = np.arange(-25., 26.)
        axis = AxisFieldResponseBasis(z, np.column_stack((-2*z, 0*z, 0*z, 0*z)), 1.)
        contract = dict(nominal=dict(target_drift_period_ratio=2.5, fast_path_symmetry=OPPOSITE_MIRROR_TURN),
                        prism_transport=dict(energy_partition=dict(drift_kinetic_energy_ev=5.)),
                        mirror=dict(theory_requirements=dict(exact_k_operating_point_selection=dict(
                            maximum_abs_numerical_k_residual=1e-7, maximum_root_iterations=50,
                            energy_root_absolute_tolerance_v=1e-10))))
        mirror = dict(voltages_v=[1., 0., 0., .6], energies_per_charge_v=[7., 9., 11.],
                      reduced_period_mm_per_sqrt_v=pi, normalized_period_slopes_per_v=[0., 0., 0.])

        def fixture_stripes(_contract, shape, *, energy_per_charge_v, mirror_reduced_period_mm_per_sqrt_v,
                            source_slow_energy_per_charge_v):
            self.assertEqual((shape, energy_per_charge_v, mirror_reduced_period_mm_per_sqrt_v),
                             ("shape", 9., pi))
            ratio = 2.5 * sqrt(5.4 / source_slow_energy_per_charge_v)
            return Record(stripe_biases_v=(-2., 3.)), Record(
                predicted_oscillation_count=ratio, nominal_injection_angle_rad=pi/4), 0.

        with patch.object(mirror_exact_k, "build_native_stripe_shape_selection",
                          return_value=Record(shape_root="shape")), patch.object(
                mirror_exact_k, "exact_k_slow_energy_per_charge_v", return_value=5.5), patch.object(
                mirror_exact_k, "_stripe_on_target_state", side_effect=fixture_stripes):
            solved = mirror_exact_k.solve_sampled_drift_period(contract, axis, mirror)
            self.assertEqual(solved["voltages_v"], mirror["voltages_v"])
            self.assertEqual(solved["axial_energy_per_charge_v"], 9.)
            self.assertAlmostEqual(solved["target_slow_energy_per_charge_v"], 5.4)
            self.assertAlmostEqual(solved["calculated_period_ratio"], 2.5)
            self.assertAlmostEqual(solved["target_tangent_ratio_vy_over_vz"], 1.)
            self.assertEqual(solved["turning_points_mm"][1], (-3., 3.))
            with patch.object(mirror_exact_k, "newton", return_value=5.5):
                with self.assertRaisesRegex(ValueError, "does not close"):
                    mirror_exact_k.solve_sampled_drift_period(contract, axis, mirror)

    def test_first_prism_uses_measured_focus_in_the_current_assembly_frame(self):
        from math import sqrt
        from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C

        pose = RigidTransform("mr", "assembly", ((0, -1, 0), (1, 0, 0), (0, 0, 1)), (4., 6., 30.))
        mass = 100 * AMU_KG
        speed = sqrt(2 * 4005 * ELEMENTARY_CHARGE_C / mass)
        # The independently stated nominal-y test ray is moved with the
        # assembly. The prism is still defined in MR coordinates.
        contract = {"prism_transport": {"first_prism": {"electrode_id": 16,
            "entry_reference": {"direction_project": [0, 0, -1]}},
            "two_prism_injection_l0": {"voltage_polarity_contract": {
                "current_initial_search_window_v": {"prism_1": [100, 300]}}}},
            "prisms": {"electrodes": [{"id": 16, "x_bands_mm": [[-12, -2], [2, 12]],
                "polygons_yz_mm": [[-42.828, -65, -67.828, -90, -67.828, -40]] * 2}]}}
        focus = dict(frame_id="assembly", position_mm=list(pose.transform_position(
            FramedPosition("mr", (0., -50., 0.))).coordinates_mm),
            velocity_m_s=[0., 0., -speed], mass_kg=mass, charge_state=1)
        result = {"target_slow_energy_per_charge_v": 5., "reference_state": focus}
        ray = first_prism_seed(result, contract, pose.inverse())
        self.assertEqual(ray.prism_bias_v, 200.)
        self.assertEqual((ray.entry_edge_index, ray.exit_edge_index), (2, 0))
        self.assertEqual(ray, first_prism_seed({**result, "target_slow_energy_per_charge_v": 7.}, contract, pose.inverse()))
        focus["position_mm"][1] += 3.
        with self.assertRaisesRegex(ValueError, "reference ray inside the gap"):
            first_prism_seed(result, contract, pose.inverse())

    def test_sealed_summary_alone_cannot_resume_or_complete_the_workflow(self):
        from msplatform.storage import ArtifactStore

        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / "store")
            asset_work = store.new_work()
            (asset_work / "geometry.json").write_text("{}", encoding="utf-8")
            asset = store.put_asset("geometry", "resolved-assembly-a", asset_work)
            settings_work = store.new_work()
            (settings_work / "conditions.json").write_text("{}", encoding="utf-8")
            settings = store.put_asset("conditions", "physics-a", settings_work)
            design = Design(asset, settings)
            for step, message in ((Step.OA_FOCUS, "lacks its recorded particle result"),
                                  (Step.DETECTOR_FOCUS, "lacks its trajectory reference")):
                run, work = store.begin_run()
                with store.run_writer(run):
                    store.mark_running(run)
                    publish_workpoint(store, work, design, step, None, run_id=run, required_assets=())
                reopened = ArtifactStore(root / "store")
                reopened.inspect_run(run)  # Storage is valid; the scientific result is not.
                with self.assertRaisesRegex(ValueError, message):
                    solve_operating_point(self.calculations,
                        lambda saved: hold_published_workpoint(reopened, saved), resume=run)
                self.assertEqual(self.calculations.calls, [])
            run, work = store.begin_run()
            with store.run_writer(run):
                store.mark_running(run)
                (work / "summary.json").write_text(json.dumps({
                    "role": "mr_operating_point", "schema_version": 2, "step": "oa_focus",
                    "assembly_asset_id": asset, "conditions_asset_id": settings, "previous_run_id": None,
                }), encoding="utf-8")
                store.publish_run(work, run_id=run, required_assets=(asset, settings))
            with self.assertRaisesRegex(ValueError, "unsupported MR workpoint schema version"):
                with hold_published_workpoint(store, run):
                    self.fail("unsupported workpoint version was accepted")

    def test_first_prism_checkpoint_reopens_exact_trajectory_without_copies(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications.mr_operating_point import hold_return_stripe_entry, publish_second_prism_workpoint

        with TemporaryDirectory() as folder:
            from msplatform.storage import ArtifactStore
            from msplatform.io.manifest_records import file_record
            root = Path(folder)
            store = ArtifactStore(root / "store")
            assets = []
            for name in ("geometry", "conditions", "evidence"):
                work = store.new_work()
                (work / "fixture.json").write_text("{}", encoding="utf-8")
                assets.append(store.put_asset(name, name, work))
            design = Design(*assets[:2])
            drift = Workpoint("drift", design, Step.DRIFT_PERIOD, "mirror")
            manifest = root / "native" / "run_manifest.json"
            manifest.parent.mkdir()
            manifest.write_text("{}", encoding="utf-8")
            record = file_record(manifest)
            reference = dict(manifest=record, product_id="trajectory")
            entry = dict(surface_id="second_prism_entry", particle_id=9, time_s=1e-6)
            trajectory = SimpleNamespace(producer=dict(mode="mr_prism_transport", status="success"),
                metadata=dict(drift_workpoint=drift.run_id, frame_id="mr", second_prism_entry=entry))
            run, work = store.begin_run()
            with store.run_writer(run):
                store.mark_running(run)
                (work / "first_prism.json").write_text(json.dumps(dict(trajectory=reference)), encoding="utf-8")
                publish_workpoint(store, work, design, Step.FIRST_PRISM, drift, run_id=run,
                                  required_assets=(assets[2],))
            cold = ArtifactStore(root / "store")
            fitted_reference = dict(manifest=record, product_id="fitted")
            observation = dict(positive_mirror_turn_y_mm=3.25, tangent_ratio_vy_over_vz=.3,
                               reference_time_s=2e-6, turn_time_s=3e-6)
            turn = dict(event_kind="mr_phase_origin", particle_id=9, component_id="mr", time_s=3e-6,
                        position_m=[0., .00325, .12], velocity_m_s=[0., 30., 0.])
            events = [dict(entry, event_kind="observation"),
                      dict(event_kind="observation", surface_id="p2_low_field_reference", particle_id=9,
                           component_id="mr", time_s=2e-6, crossing_direction=1, velocity_m_s=[0., 30., 100.]),
                      turn]
            stripe = dict(event_kind="observation", surface_id="return_stripe_outer_face",
                          particle_id=9, component_id="mr", time_s=4e-6, crossing_direction=-1,
                          position_m=[0., .004, .095], velocity_m_s=[0., 30., -100.])
            terminal = dict(particle_id=9, time_s=5e-6)
            fitted = SimpleNamespace(producer=trajectory.producer, metadata=dict(
                trajectory.metadata, post_prism_observation=observation, prism_biases_v=[150, -200]))
            with (patch.object(cold, "native_run_status", return_value=dict(state="ready", asset_id=assets[2])),
                  patch("msplatform.applications.mr_condition_sources.registered_native_manifest_record",
                        return_value=record),
                  patch("msplatform.applications.mr_operating_point._read_prism_particle_data",
                        return_value=dict(events=events, terminal_states=[terminal])),
                  patch("msplatform.results.artifacts.open_artifact",
                        side_effect=lambda ref, **_: fitted if ref == fitted_reference else trajectory) as opened):
                with hold_published_workpoint(cold, run) as point:
                    self.assertEqual(point, Workpoint(run, design, Step.FIRST_PRISM, drift.run_id))
                opened.assert_called_once_with(reference, expected_kind="trajectory_result")
                second = publish_second_prism_workpoint(cold, point, trajectory_reference=fitted_reference,
                    targets=dict(positive_mirror_turn_y_mm=3.2, signed_low_field_angle_degrees=16.69924423399362),
                    tolerances=dict(positive_mirror_turn_y_mm=.1, signed_low_field_angle_degrees=.01))
                with hold_published_workpoint(cold, second) as resumed:
                    self.assertEqual(resumed, Workpoint(second, design, Step.SECOND_PRISM, run))
                with self.assertRaisesRegex(ValueError, "lacks its original Stripe"):
                    with hold_return_stripe_entry(cold, resumed):
                        self.fail("old P2 without a Stripe event was accepted as a Stripe restart")
                observation["stripe_geometric_entry_candidate"] = {
                    key: stripe[key] for key in ("particle_id", "surface_id", "time_s")
                }
                events.append(stripe)
                with hold_return_stripe_entry(cold, resumed) as (parent, crossing, prism_biases, p2_target_y):
                    self.assertEqual(parent, resumed)
                    self.assertEqual(crossing, stripe)
                    self.assertEqual(prism_biases, [150, -200])
                    self.assertEqual(p2_target_y, 3.2)
                for row, key, value, error in (
                        (stripe, "particle_id", 10, "original closed native flight"),
                        (stripe, "crossing_direction", 1, "original inward crossing"),
                        (terminal, "time_s", 3.5e-6, "original inward crossing")):
                    before = row[key]
                    row[key] = value
                    with self.subTest(key=key), self.assertRaisesRegex(ValueError, error):
                        with hold_return_stripe_entry(cold, resumed):
                            self.fail("invalid Stripe restart reached its consumer")
                    row[key] = before
                turn["position_m"][1] = .00322
                with self.assertRaisesRegex(ValueError, "does not reproduce the recorded angle and positive-mirror turn"):
                    with hold_published_workpoint(cold, second):
                        self.fail("summary without matching events was accepted")
                turn["position_m"][1] = .00325
                turn["particle_id"] = 10
                with self.assertRaisesRegex(ValueError, "must retain the original reference"):
                    with hold_published_workpoint(cold, second):
                        self.fail("a different particle's turning event was accepted")
                turn["particle_id"] = 9
                observation["positive_mirror_turn_y_mm"] = 8
                turn["position_m"][1] = .008
                with self.assertRaisesRegex(ValueError, "does not meet positive_mirror_turn_y_mm"):
                    with hold_published_workpoint(cold, second):
                        self.fail("a rejected fit was accepted")
                trajectory.metadata["drift_workpoint"] = "other"
                with self.assertRaisesRegex(ValueError, "matching drift workpoint"):
                    with hold_published_workpoint(cold, run):
                        self.fail("unrelated drift was accepted")

    def test_measured_second_prism_cold_binding_rejects_qualification_and_foreign_births(self):
        from importlib.resources import files
        from types import SimpleNamespace
        from unittest.mock import patch

        from msplatform.applications import mr_operating_point as mr
        from msplatform.components.multi_reflection_tof.prism_handoff import audit_two_prism_voltage_definition
        from msplatform.components.multi_reflection_tof.workpoint_math import prism_fit_angle_degrees
        from msplatform.storage import ArtifactStore

        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / "store")
            model = files("msplatform.components.multi_reflection_tof").joinpath("config/mr_physical_model_v2.json").read_bytes()
            targets = {"positive_mirror_turn_y_mm": audit_two_prism_voltage_definition(json.loads(model))["target_project_y_mm"],
                       "signed_low_field_angle_degrees": prism_fit_angle_degrees(.3)}
            limits = {"positive_mirror_turn_y_mm": .005, "signed_low_field_angle_degrees": .01}
            ids = []
            for name in ("assembly", "conditions", "native"):
                work = store.new_work()
                if name == "conditions":
                    (work / "physical_model.json").write_bytes(model)
                else:
                    (work / "fixture.json").write_text("{}", encoding="utf-8")
                ids.append(store.put_asset(name, name, work))
            design = Design(*ids[:2])
            drift_id, work = store.begin_run(scope="mrtof")
            mirror = Workpoint("mirror", design, Step.MIRROR, None)
            drift = Workpoint(drift_id, design, Step.DRIFT_PERIOD, mirror.run_id)
            with store.run_writer(drift_id):
                store.mark_running(drift_id)
                (work / "drift_period.json").write_text(
                    '{"target_tangent_ratio_vy_over_vz":0.3,"response_run":"fixture-response"}', encoding="utf-8")
                mr.publish_workpoint(store, work, design, Step.DRIFT_PERIOD, mirror,
                                     run_id=drift_id, required_assets=(ids[2],))
            p1_id, work = store.begin_run(scope="mrtof")
            p1 = Workpoint(p1_id, design, Step.FIRST_PRISM, drift_id)
            with store.run_writer(p1_id):
                store.mark_running(p1_id)
                mr.publish_workpoint(store, work, design, Step.FIRST_PRISM,
                    drift, run_id=p1_id, required_assets=())
            policy = root / "policy.json"
            policy.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{}}',
                              encoding="utf-8")
            context = SimpleNamespace(stage_policy_path=policy, environment=None)
            original = object()
            hold = mr._hold_workpoint_result

            def held_point(owner, run, **options):
                return nullcontext((p1, original)) if run == p1_id else hold(owner, run, **options)

            with (patch.object(mr, "_hold_workpoint_result", side_effect=held_point),
                  patch.object(ArtifactStore, "native_run_status", return_value={"state": "ready", "asset_id": ids[2]})):
                with mr.hold_operating_point_request(store, context=context, request=MrOperatingPointRequest(
                        resume=p1_id, prism_fit={"turn_y_tolerance_mm": .005, "angle_tolerance_degrees": .01})) as strict:
                    qualified_request = strict[0]
                    qualified_stage = f"{strict[1]}__sim__simion__p2-{qualified_request}-1"
                    qualified_reference = {"manifest": {"path": str(root / qualified_stage / "run_manifest.json")},
                                           "product_id": "trajectory"}
                with mr.hold_operating_point_request(store, context=context, request=MrOperatingPointRequest(
                        resume=p1_id, prism_fit={"maximum_trials": 20})) as producer:
                    producer_id, stamp, *_ = producer
                fit = {"measured_trial": {"producer_request_id": producer_id, "ordinal": 20}}
                with self.assertRaisesRegex(ValueError, "no fit criteria"):
                    mr.measured_prism_trial(dict(fit, angle_tolerance_degrees=.01))
                with mr.hold_operating_point_request(store, context=context,
                        request=MrOperatingPointRequest(resume=p1_id, prism_fit=fit)) as consumer:
                    request_id = consumer[0]
                    stage = f"{stamp}__sim__simion__p2-{producer_id}-20"
                    reference = {"manifest": {"path": str(root / stage / "run_manifest.json")}, "product_id": "trajectory"}
                    family = {"cache_key": "cache", "generation_sha256": "generation"}
                    for trial, trial_family in ((stage, family), (qualified_stage, None)):
                        receipt = root / trial / "inputs" / "execution_request.json"
                        receipt.parent.mkdir(parents=True)
                        receipt.write_text(json.dumps({"payload": {"continuation_trial_run_id": trial,
                                                                   "regional_voltage_family": trial_family}}), encoding="utf-8")
                    measured = SimpleNamespace(reference=reference, metadata={"regional_voltage_family": family,
                        "second_prism_entry": {"surface_id": "second_prism_entry"}})
                    births = [{"particle_id": 1}]
                    data = {"initial_states": births, "metadata": {"frame_id": "instrument", "clock": "same-clock"}}
                    with (patch("msplatform.applications.mr_condition_sources.enter_native_stage",
                                side_effect=lambda _held, _store, rec, **_: (rec, None, None, None, None)),
                          patch("msplatform.applications.pa_family_store.hold_store_pa_family_generation",
                                return_value=nullcontext(None)) as generation,
                          patch.object(mr, "_open_transport_trajectory", return_value=(measured, ids[2])),
                          patch.object(mr, "_read_prism_particle_data", return_value=data) as decoded,
                          patch.object(mr, "_check_fitted_transport") as check):
                        run = mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                            targets=targets, tolerances=None, request_run_id=request_id)
                        cold = ArtifactStore(root / "store")
                        with mr.hold_published_workpoint(cold, run) as point:
                            self.assertEqual(point, Workpoint(run, design, Step.SECOND_PRISM, p1_id))
                        record = json.loads((cold.inspect_run(run) / "second_prism.json").read_text(encoding="utf-8"))
                        self.assertEqual(record["qualification"], "measured_only")
                        self.assertIsNone(record["tolerances"])
                        self.assertEqual(generation.call_count, 2)
                        self.assertTrue(check.call_args.kwargs["require_stripe_entry"])
                        self.assertIs(check.call_args.kwargs["data"], data)
                        self.assertEqual(decoded.call_count, 4)
                        with self.assertRaisesRegex(ValueError, "cannot satisfy a qualification request"):
                            mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                                targets={}, tolerances={"x": 1}, request_run_id=request_id)
                        with self.assertRaisesRegex(ValueError, "cannot satisfy a qualification request"):
                            mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                                targets={}, tolerances=None)
                        for widened in (dict(limits, positive_mirror_turn_y_mm=.5),
                                        dict(limits, signed_low_field_angle_degrees=1.),
                                        {"positive_mirror_turn_y_mm": .005}):
                            with self.assertRaisesRegex(ValueError, "thresholds differ from its frozen request"):
                                mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                                    targets=targets, tolerances=widened, request_run_id=qualified_request)
                        with self.assertRaisesRegex(ValueError, "targets differ from its sealed Drift"):
                            mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                                targets=dict(targets, positive_mirror_turn_y_mm=targets["positive_mirror_turn_y_mm"]+.02),
                                tolerances=limits, request_run_id=qualified_request)
                        with self.assertRaisesRegex(ValueError, "not its authored native trial"):
                            mr.publish_second_prism_workpoint(store, p1, trajectory_reference=reference,
                                targets=targets, tolerances=limits, request_run_id=qualified_request)
                        qualified = mr.publish_second_prism_workpoint(store, p1, trajectory_reference=qualified_reference,
                            targets=targets, tolerances=limits, request_run_id=qualified_request)
                        with mr.hold_published_workpoint(cold, qualified) as point:
                            self.assertEqual(point.previous_run_id, p1_id)
                        decoded.side_effect = [data, dict(data, initial_states=[{"particle_id": 2}])]
                        with ExitStack() as held, self.assertRaisesRegex(ValueError, "original P1 births"):
                            mr._check_prism_result_policy(held, cold, request_id, p1, reference, original, targets, None)

    def test_detector_mirror_direction_uses_selected_drift_and_original_response(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import numpy as np
        from msplatform.applications.mr_operating_point import detector_mirror_direction

        drift = Workpoint("drift", self.design, Step.DRIFT_PERIOD, "mirror")
        mirror = Workpoint("mirror", self.design, Step.MIRROR, "oa-focus")
        upstream = {"response_run": "same-response", "fit_options": {"derivative_step_v": .05}}
        selected = dict(response_run="same-response", oa_focus_run="oa-focus",
                        voltages_v=[100., 200., 300., 400.],
                        turning_points_mm=[(-2, 2)] * 3, turning_bands_mm=[[-3, -1], [1, 3]])
        matrix = np.eye(4)[:3]
        gamma = np.array([0., 0., 0., 1.])
        policy = {"downstream_fixed_grid_workpoint_profile": {"jacobian_relative_step_tiers": {"fine": .0005}}}
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "mirror.json").write_text(json.dumps(upstream), encoding="utf-8")
            (root / "drift_period.json").write_text(json.dumps(selected), encoding="utf-8")
            store = SimpleNamespace(inspect_run=Mock(return_value=root),
                native_run_status=Mock(return_value=dict(state="ready", path=root)))
            with (patch("msplatform.applications.mr_operating_point.hold_published_workpoint",
                    side_effect=lambda _store, run: nullcontext({"drift": drift, "mirror": mirror}[run])),
                  patch("msplatform.applications.mr_condition_sources.hold_sampled_mirror_response_pair",
                        return_value=({"physical_model": {"path": "same-model"}}, None, None, "axis", "transverse")) as hold,
                  patch("msplatform.inputs.mr_physical_model.read_current_physical_model",
                        return_value=SimpleNamespace(document=policy)),
                  patch("msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction.sampled_mirror_sensitivities",
                        return_value=dict(slope_jacobian_per_v2=matrix, gamma_trace_half_gradient_per_v=gamma,
                                          gamma_mean_trace_half=.2)) as measure):
                result = detector_mirror_direction(store, drift)
                self.assertEqual(result["te1_delta_b_to_e_v"], [-.05, -.05, -.05, 0.])
                self.assertEqual(result["mirror_voltages_v"], [0., *selected["voltages_v"]])
                self.assertEqual(hold.call_args.kwargs["hold_focus"].keywords["run"], "oa-focus")
                self.assertEqual(measure.call_args.args[1:], ("axis", "transverse"))
                self.assertEqual(measure.call_args.kwargs["voltages_v"], selected["voltages_v"])
                selected["response_run"] = "foreign"
                (root / "drift_period.json").write_text(json.dumps(selected), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "original held field samples"):
                    detector_mirror_direction(store, drift)
                self.assertEqual(measure.call_count, 1)

    def test_detector_focus_measures_baseline_and_te1_with_the_same_births(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from msplatform.analysis.oa_mr_timing import measure_typed_detector_focus
        from msplatform.applications.mr_operating_point import hold_first_prism_trajectory, measure_detector_focus

        stripe = Workpoint("stripe", self.design, Step.STRIPE_FOCUS, "p2")
        clock = dict(clock_epoch_id="instrument", authority_sha256="b" * 64)
        ids = (72, 81, 93)
        source_rows = [
            dict(particle_id=pid, species_id="ion", mass_kg=1e-25, charge_state=1, charge_c=1.6e-19,
                 time_s=0., velocity_m_s=[0., 1., 0.], position_m=[position, 0., 0.],
                 lineage_status="primary_birth", parent_particle_id=None)
            for pid, position in zip(ids, (-.0005, 0., .0005), strict=True)
        ]
        events = [dict(particle_id=pid, event_kind="detector", time_s=time_us * 1e-6,
                       attribution_status="known", component_id="time-analyzer", electrode_id="detector",
                       surface_id="detector_active_face")
                  for pid, time_us in zip(ids, (700., 701., 702.), strict=True)]
        initial = dict(metadata=dict(frame_id="instrument", clock=clock), initial_states=source_rows,
                       events=events, terminal_states=[dict(row, physical_outcome="detected") for row in events],
                       execution_status="succeeded",
                       data_integrity=dict(status="complete", detector_observation=dict(
                           status="complete", cohort_particle_ids=list(ids))))
        stripe_trace = SimpleNamespace(metadata=dict(physical_source_sha256="a" * 64, drift_workpoint="drift"))
        candidate = SimpleNamespace(producer=dict(mode="mr_prism_transport", status="success"),
            metadata=dict(physical_source_sha256="a" * 64, drift_workpoint="drift",
            source_stripe_workpoint=stripe.run_id, detector_particle_ids=list(ids),
            stripe_physical_sha256="a" * 64, te1_coordinate=0., mirror_voltages_v=[0., 1., 2., 3., 4.]))
        from msplatform.io.manifest_records import file_record

        record = file_record(Path(__file__), "required_evidence")
        reference = dict(manifest=record, product_id="trajectory")
        detector_trial = Mock(return_value=dict(trajectory=reference))
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        assembly = Path(temporary.name)
        store = SimpleNamespace(claim_verified=Mock(return_value=nullcontext(assembly)),
                                claim=Mock(return_value=nullcontext(Path("."))),
                                native_run_status=Mock(return_value=dict(state="ready", asset_id="sealed-native-asset")))
        oa_mount = RigidTransform("oa-local", "instrument", ((0, 0, 1), (0, 1, 0), (-1, 0, 0)), (0., 0., 0.))
        composition = dict(scope=dict(instance_ids=["oa", "time-analyzer"]), composition=dict(instances=[
            dict(instance_id="oa", component_id="orthogonal_accelerator", transform=oa_mount.to_contract()),
            dict(instance_id="time-analyzer", component_id="multi_reflection_tof",
                 transform=RigidTransform.identity("instrument").to_contract())]))
        (assembly / "composition_plan.json").write_text(json.dumps(composition), encoding="utf-8")
        with (patch("msplatform.applications.mr_operating_point._hold_workpoint_result",
                    return_value=nullcontext((stripe, stripe_trace))),
              patch("msplatform.applications.mr_operating_point._read_prism_particle_data", return_value=initial),
              patch("msplatform.assembly.resolve_assembly.read_current_assembly_plan", side_effect=lambda inputs: inputs),
              patch("msplatform.applications.mr_condition_sources.registered_native_manifest_record", return_value=record),
              patch("msplatform.results.artifacts.open_artifact", return_value=candidate),
              patch("msplatform.analysis.oa_mr_timing.measure_typed_detector_focus", wraps=measure_typed_detector_focus) as read):
            with self.assertRaisesRegex(ValueError, "authored half-span"):
                measure_detector_focus(store, stripe, detector_trial, reference_particle_id=81, half_span_mm=.51)
            with self.assertRaisesRegex(ValueError, "original reference at the center"):
                measure_detector_focus(store, stripe, detector_trial, reference_particle_id=72, half_span_mm=.50)
            detector_trial.assert_not_called()
            measured = measure_detector_focus(store, stripe, detector_trial, reference_particle_id=81, half_span_mm=.50)
            detector_trial.assert_called_once_with(ids, 0.)
            read.assert_called_once_with(initial, particle_ids=ids, frame_id="instrument", clock=clock,
                                         detector_identity=("time-analyzer", "detector", "detector_active_face"),
                                         birth_axis=(1., 0., 0.))
            self.assertAlmostEqual(measured["detector_slope_us_per_mm"], 2.)
            store.claim.assert_called_once_with("sealed-native-asset")
            with ExitStack() as held, self.assertRaisesRegex(ValueError, "matching P2 entry"):
                hold_first_prism_trajectory(held, store, reference, drift_run="drift")
            candidate.metadata["physical_source_sha256"] = "c" * 64
            with self.assertRaisesRegex(ValueError, "keep its sealed physical state"):
                measure_detector_focus(store, stripe, detector_trial, reference_particle_id=81, half_span_mm=.50)
            candidate.metadata.update(te1_coordinate=.5, mirror_voltages_v=[0., 1., 2., 3., 4.5])
            measured = measure_detector_focus(
                store, stripe, detector_trial, reference_particle_id=81,
                half_span_mm=.50, te1_coordinate=.5)
            self.assertAlmostEqual(measured["detector_slope_us_per_mm"], 2.)
            self.assertEqual(measured["mirror_voltages_v"], [0., 1., 2., 3., 4.5])
            detector_trial.assert_called_with(ids, .5)
            with self.assertRaisesRegex(ValueError, "keep its sealed physical state"):
                measure_detector_focus(store, stripe, detector_trial, reference_particle_id=81,
                                       half_span_mm=.50, te1_coordinate=-.5)
            self.assertEqual(read.call_count, 2)
            initial["data_integrity"]["detector_observation"]["status"] = "incomplete"
            with self.assertRaisesRegex(ValueError, "complete matched frame, clock and census"):
                measure_detector_focus(store, stripe, detector_trial, reference_particle_id=81,
                                       half_span_mm=.50, te1_coordinate=.5)

    def test_mirror_trial_budget_counts_distinct_samples_and_never_qualifies_without_a_limit(self):
        from unittest.mock import patch
        import numpy as np
        from msplatform.components.multi_reflection_tof import mirror_sampled_axis as axis

        z = np.arange(-240., 241.)
        field = axis.AxisFieldResponseBasis(z, np.column_stack((-6400. * z, *(0. * z for _ in range(3)))), 10000.)
        controls = dict(e_voltage_v=0., start_bcd_v=(1., 0., 0.),
            energies_v=(4000., 4100., 4200.), derivative_step_v=1.,
            bounds=dict(zip(axis.GROUPS, ((.5, 1.5), *[(-1., 1.)] * 3), strict=True)),
            jacobian_relative_step=1e-4, least_squares_relative_tolerance=1e-8,
            maximum_function_evaluations=10)
        once = axis.solve_fixed_e_l0_member(field, slope_gate_per_v=None, maximum_trials=1, **controls)
        self.assertEqual(once["mirror_voltages_v"], [0., 1., 0., 0., 0.])
        self.assertFalse(once["l0_feasible"])
        self.assertEqual(once["function_evaluations"], 1)
        accepted = axis.solve_fixed_e_l0_member(field, slope_gate_per_v=1e-8, maximum_trials=8, **controls)
        self.assertTrue(accepted["l0_feasible"])
        self.assertEqual(accepted["function_evaluations"], 1)
        limited = axis.solve_fixed_e_l0_member(field, slope_gate_per_v=None, maximum_trials=2, **controls)
        self.assertEqual(limited["function_evaluations"], 2)
        with patch.object(axis, "normalized_slopes", side_effect=axis.ModelContractError("no turns")):
            with self.assertRaisesRegex(axis.ModelContractError, "no valid sampled field measurement"):
                axis.solve_fixed_e_l0_member(field, slope_gate_per_v=None, maximum_trials=1, **controls)

    def test_stripe_fit_remeasures_with_authored_axes_phase_and_budget(self):
        from msplatform.components.multi_reflection_tof.workpoint_math import select_stripe_trial

        # This deliberately models only the numerical controls, not native science.
        profile = dict(active_stripe_axes=["stripe_1_voltage_v", "stripe_2_voltage_v"],
            jacobian_relative_step_tiers=dict(coarse=.04, medium=.02, fine=.01,
                medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=3.),
            automatic_iteration=dict(maximum_iterations=8, damping_factor=1., minimum_step_linf_v=1e-5,
                acceptance_tolerances=dict(Stripe_slow_turn_y_minus_L_mm=.01,
                    Stripe_target_phase_y_minus_origin_mm=.01)))
        model = dict(downstream_fixed_grid_workpoint_profile=profile)
        controls = dict(lower_bounds_v=[-300., 50.], upper_bounds_v=[-100., 300.],
                        parameter_scales_v=[200., 200.])
        calls = []

        def measure(pair, *, changed_phase=False):
            calls.append(pair)
            s1, s2 = pair
            return dict(stripe_biases_v=list(pair), observation=dict(
                Stripe_slow_turn_y_minus_L_mm=s1 + 202.,
                Stripe_target_phase_y_minus_origin_mm=s2 - 203. if len(profile["active_stripe_axes"]) == 2 else 2*(s1 + 202.),
                first_slow_turn_signature=dict(status="observed", phase_key=dict(
                    direction_z=1 if changed_phase and len(calls) > 1 else -1))))

        trial = select_stripe_trial(model, controls, (-200., 200.), measure,
                                     maximum_trials=4, maximum_corrections=1)
        self.assertEqual(trial["stripe_biases_v"], [-202., 203.])
        self.assertEqual(tuple(trial["stripe_biases_v"]), calls[-1])
        self.assertEqual(len(set(calls)), 4)
        calls.clear()
        with self.assertRaisesRegex(ValueError, "changed or did not observe"):
            select_stripe_trial(model, controls, (-200., 200.),
                lambda pair: measure(pair, changed_phase=True), maximum_trials=20)
        calls.clear()
        with self.assertRaisesRegex(ValueError, "native trial budget"):
            select_stripe_trial(model, controls, (-200., 200.), measure, maximum_trials=1)
        self.assertEqual(len(calls), 1)

        profile["active_stripe_axes"] = ["stripe_1_voltage_v"]
        calls.clear()
        with self.assertRaisesRegex(ValueError, "inactive S2"):
            select_stripe_trial(model, controls, (-200., 1.), measure, maximum_trials=20)
        result = select_stripe_trial(model, controls, (-200., 0.), measure,
                                      maximum_trials=3, maximum_corrections=1)
        self.assertAlmostEqual(result["stripe_biases_v"][0], -202.)
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(pair[1] == 0. for pair in calls))
        calls.clear()
        accepted = select_stripe_trial(model, controls, (-202., 0.), measure,
                                        maximum_trials=3, maximum_corrections=1)
        self.assertEqual(accepted["stripe_biases_v"], [-202., 0.])
        self.assertEqual(calls, [(-202., 0.)])
        calls.clear()
        # The seed meets the model's tolerances, but no acceptance was authored.
        observed = select_stripe_trial(model, controls, (-201.997, 0.), measure,
                                       maximum_trials=3, maximum_corrections=1, measured_only=True)
        self.assertEqual(len(calls), 3)
        self.assertEqual(observed["stripe_biases_v"], list(calls[-1]))
        self.assertNotEqual(calls[-1], calls[0])

    def test_stripe_passing_probe_advances_without_a_correction(self):
        from msplatform.components.multi_reflection_tof.workpoint_math import select_stripe_trial

        profile = dict(active_stripe_axes=["stripe_1_voltage_v"],
            jacobian_relative_step_tiers=dict(coarse=.08, medium=.04, fine=.02,
                medium_maximum_scaled_residual=10., fine_maximum_scaled_residual=3.),
            automatic_iteration=dict(maximum_iterations=8, damping_factor=.2, minimum_step_linf_v=1e-6,
                acceptance_tolerances=dict(Stripe_slow_turn_y_minus_L_mm=1.,
                    Stripe_target_phase_y_minus_origin_mm=1.)))
        model = dict(downstream_fixed_grid_workpoint_profile=profile)
        controls = dict(lower_bounds_v=[100., 0.], upper_bounds_v=[101., 0.], parameter_scales_v=[1., 1.])
        calls = []

        def measure(pair):
            calls.append(pair)
            s1, _ = pair
            residual = 2. if s1 == 100. else .95 if s1 == 101. else 1.01
            return dict(stripe_biases_v=list(pair), observation=dict(
                Stripe_slow_turn_y_minus_L_mm=residual, Stripe_target_phase_y_minus_origin_mm=0.,
                first_slow_turn_signature=dict(status="observed", phase_key=dict(direction_z=-1))))

        selected = select_stripe_trial(model, controls, (100., 0.), measure, maximum_trials=3)
        self.assertEqual(selected["stripe_biases_v"], [101., 0.])
        self.assertEqual(calls, [(100., 0.), (101., 0.)])
        calls.clear()
        selected = select_stripe_trial(model, controls, (100., 0.), measure, maximum_trials=3, maximum_corrections=1)
        self.assertEqual(selected["stripe_biases_v"], [101., 0.])
        self.assertEqual(calls, [(100., 0.), (101., 0.)])

        calls.clear()
        with self.assertRaisesRegex(ValueError, "authored correction limit"):
            select_stripe_trial(model, controls, (100., 0.), measure, maximum_trials=3, maximum_corrections=0)
        self.assertEqual(calls, [(100., 0.)])

    def test_detector_workpoint_resumes_only_from_a_measured_in_limit_trial(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from msplatform.applications import mr_operating_point as mr
        from msplatform.storage import ArtifactStore

        with TemporaryDirectory() as folder:
            root = Path(folder) / "store"
            store = ArtifactStore(root)
            assets = []
            for kind in ("geometry", "conditions", "detector"):
                work = store.new_work()
                (work / "fixture.json").write_text("{}", encoding="utf-8")
                assets.append(store.put_asset(kind, kind, work))
            design = Design(*assets[:2])
            stripe_id, work = store.begin_run(scope="mrtof")
            stripe = Workpoint(stripe_id, design, Step.STRIPE_FOCUS, "p2")
            with store.run_writer(stripe_id):
                store.mark_running(stripe_id)
                publish_workpoint(store, work, design, Step.STRIPE_FOCUS,
                                  Workpoint("p2", design, Step.SECOND_PRISM, "p1"), run_id=stripe_id, required_assets=())
            policy = Path(folder) / "policy.json"
            policy.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{}}', encoding="utf-8")
            reference = dict(product_id="trajectory", manifest={"path": "stopped native detector trial"})
            observation = dict(trajectory=reference, trajectory_asset_id=assets[2],
                               detector_slope_us_per_mm=-.2, mirror_voltages_v=[0., 1., 2., 3., 4.])
            hold = mr._hold_workpoint_result

            def open_result(owner, run, **options):
                return nullcontext((stripe, object())) if run == stripe.run_id else hold(owner, run, **options)

            with (patch.object(mr, "_hold_workpoint_result", side_effect=open_result),
                  patch.object(mr, "_read_prism_particle_data"),
                  patch.object(mr, "_read_detector_trial",
                               side_effect=lambda *a, **k: (dict(observation, trajectory=a[5]), object())),
                  patch("msplatform.applications.mr_condition_sources.enter_native_stage") as enter):
                with self.assertRaisesRegex(ValueError, "exceeds the declared focus limit"):
                    mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                                                  te1_coordinate=.5, maximum_abs_slope_us_per_mm=.1)
                run = mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                                                    te1_coordinate=.5, maximum_abs_slope_us_per_mm=.3)
                reopened = ArtifactStore(root)
                with mr.hold_published_workpoint(reopened, run) as point:
                    self.assertEqual(point, Workpoint(run, design, Step.DETECTOR_FOCUS, stripe.run_id))
                self.assertFalse((reopened.inspect_run(run) / "particle_data").exists())
                with mr.hold_operating_point_request(store,
                        context=SimpleNamespace(stage_policy_path=policy, environment=None),
                        request=MrOperatingPointRequest(resume=stripe_id, detector_fit={
                            "maximum_abs_slope_us_per_mm": .01, "te1_coordinate": .5, "half_span_mm": .1})) as request:
                    for measured in (-.03, 0.):
                        observation["detector_slope_us_per_mm"] = measured
                        with self.assertRaisesRegex(ValueError, "threshold differs from its frozen request"):
                            mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                                te1_coordinate=.5, maximum_abs_slope_us_per_mm=.1, request_run_id=request[0])
                    observation["detector_slope_us_per_mm"] = -.01
                    with self.assertRaisesRegex(ValueError, "not its authored native trial"):
                        mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                            te1_coordinate=.5, maximum_abs_slope_us_per_mm=.01, request_run_id=request[0])
                    stage = f"{request[1]}__sim__simion__te1-{request[0]}-1"
                    trial = dict(reference, manifest={"path": str(Path(folder) / stage / "run_manifest.json")})
                    receipt = Path(folder) / stage / "inputs" / "execution_request.json"
                    receipt.parent.mkdir(parents=True)
                    receipt.write_text(json.dumps({"payload": {"continuation_trial_run_id": stage}}), encoding="utf-8")
                    enter.return_value = (trial["manifest"], None, None, None, None)
                    boundary = mr.publish_detector_workpoint(store, stripe, trajectory_reference=trial,
                        te1_coordinate=.5, maximum_abs_slope_us_per_mm=.01, request_run_id=request[0])
                    with mr.hold_published_workpoint(reopened, boundary) as point:
                        self.assertIs(point.step, Step.DETECTOR_FOCUS)
                observation["detector_slope_us_per_mm"] = -.1
                with self.assertRaisesRegex(ValueError, "differs from its native selected trial"):
                    with mr.hold_published_workpoint(reopened, run):
                        self.fail("a different detector measurement became a completed workpoint")

    def test_measurement_trial_recovers_sealed_native_before_trying_again(self):
        from unittest.mock import Mock, patch
        from msplatform.applications import mr_field_execution as fields

        request_id = "1" * 32
        stamp = "20261212_140000"
        store, launch = object(), Mock()
        sealed = {"manifest": object(), "product_id": "trajectory"}
        with patch.object(fields, "_recover_prism_continuation_trial", return_value=sealed) as recover:
            self.assertEqual(fields._run_or_recover_transport_trial(store, request_id, stamp, 'te1', 1, launch),
                             {"trajectory": sealed})
            trial_id = recover.call_args.args[-1]
            self.assertIn(f"te1-{request_id}-1", trial_id)
            launch.assert_not_called()
        with patch.object(fields, "_recover_prism_continuation_trial", return_value=None):
            fields._run_or_recover_transport_trial(store, request_id, stamp, 'te1', 1, launch)
            launch.assert_called_once_with(trial_id)
        launch.reset_mock()
        with (patch.object(fields, "_recover_prism_continuation_trial",
                           side_effect=ValueError("native trial not stopped")),
              self.assertRaisesRegex(ValueError, "not stopped")):
            fields._run_or_recover_transport_trial(store, request_id, stamp, 'te1', 1, launch)
        launch.assert_not_called()

    def test_incident_successor_keeps_distinct_frozen_producer_and_execution_revisions(self):
        from unittest.mock import patch

        from msplatform.applications import mr_field_execution as fields, mr_operating_point as mr
        from msplatform.storage import ArtifactStore

        @dataclass(frozen=True)
        class Context:
            stage_policy_path: Path
            environment: dict | None = None
            _environment_json: str | None = None

        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / "store")
            ids = []
            for name in ("assembly", "conditions"):
                work = store.new_work()
                (work / "fixture.json").write_text("{}", encoding="utf-8")
                ids.append(store.put_asset("fixture", name, work))
            design = Design(*ids)
            policy = root / "policy.json"
            policy.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{}}', encoding="utf-8")
            context = Context(policy)
            old, new = 'a' * 40, 'b' * 40
            author = MrOperatingPointRequest(assembly_asset_id=ids[0], conditions_asset_id=ids[1],
                                             transport={"field_request": {}})
            with mr.hold_operating_point_request(store, request=author, context=context, source_revision=old) as frozen:
                producer_id = frozen[0]
            producer_path = store.inspect_run(producer_id) / "operating_request.json"
            producer_before = producer_path.read_bytes()
            points = {}
            point = None
            for step in (Step.OA_FOCUS, Step.MIRROR, Step.DRIFT_PERIOD, Step.FIRST_PRISM,
                         Step.SECOND_PRISM, Step.STRIPE_FOCUS):
                run, work = store.begin_run(scope="mrtof", operation="operating-point")
                with store.run_writer(run):
                    store.mark_running(run)
                    publish_workpoint(store, work, design, step, point, run_id=run,
                                      required_assets=(), request_run_id=producer_id)
                point = Workpoint(run, design, step, point.run_id if point else None)
                points[run] = point
            stripe = point
            measured = MrOperatingPointRequest(resume=stripe.run_id, detector_fit={
                "te1_coordinate": 0., "half_span_mm": .23, "incident_plane_offset_mm": .1})
            calls = []
            def records(request, *, resume, request_run_id, source_revision, **_):
                calls.append((resume, request_run_id, source_revision))
                self.assertEqual(request.detector_fit, measured.detector_fit)
                self.assertEqual(request.transport, author.transport)
                raise RuntimeError("inert TE1 dispatch boundary")

            cold = ArtifactStore(root / "store")
            def open_point(_store, run):
                return nullcontext(points[run])
            with (patch.object(mr, "hold_published_workpoint", side_effect=open_point),
                  patch.object(fields, "_last_contract_workpoint", return_value=stripe.run_id),
                  patch.object(fields, "_continue_operating_point", side_effect=records)):
                with self.assertRaisesRegex(ValueError, "changed consumed source revision"):
                    calculate(replace(measured, resume=stripe.previous_run_id), context=context, artifact_store=cold,
                              approved_native=True, source_revision=new)
                with self.assertRaisesRegex(ValueError, "changed consumed input: transport"):
                    calculate(replace(measured, transport={"field_request": {"changed": True}}), context=context,
                              artifact_store=cold, approved_native=True, source_revision=new)
                with self.assertRaisesRegex(ValueError, "changed consumed source revision"):
                    formal = replace(measured, detector_fit={"te1_coordinate": 0., "half_span_mm": .23,
                                                            "maximum_abs_slope_us_per_mm": .2})
                    calculate(formal, context=context, artifact_store=cold, approved_native=True, source_revision=new)
                changed = root / "changed.json"
                changed.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{"trace":{}}}',
                                   encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "changed consumed stage policy"):
                    calculate(measured, context=Context(changed), artifact_store=cold, approved_native=True,
                              source_revision=new)
                self.assertEqual(calls, [])
                with self.assertRaisesRegex(RuntimeError, "inert TE1 dispatch"):
                    calculate(measured, context=context, artifact_store=cold, approved_native=True, source_revision=new)
                anchor, successor, actual = calls[-1]
                self.assertEqual((anchor, actual), (stripe.run_id, new))
                self.assertNotEqual(producer_id, successor)
                self.assertEqual(mr._read_operating_request(cold, successor)["identity"]["consumed_prefix"],
                                 {"request_run_id": producer_id, "source_revision": old})
                with self.assertRaisesRegex(ValueError, "software revision differs"):
                    calculate(MrOperatingPointRequest(resume=successor), context=context, artifact_store=cold,
                              approved_native=True, source_revision=old)
                with self.assertRaisesRegex(RuntimeError, "inert TE1 dispatch"):
                    calculate(MrOperatingPointRequest(resume=successor), context=context, artifact_store=cold,
                              approved_native=True, source_revision=new)
                self.assertEqual(calls, [(anchor, successor, new)] * 2)
            self.assertEqual(producer_path.read_bytes(), producer_before)

    def test_detector_measurement_is_a_distinct_cold_resumable_store_result(self):
        from unittest.mock import patch

        from msplatform.applications import mr_field_execution as fields, mr_operating_point as mr
        from msplatform.storage import ArtifactStore

        @dataclass(frozen=True)
        class Context:
            stage_policy_path: Path
            environment: dict | None = None
            _environment_json: str | None = None

        with TemporaryDirectory() as folder:
            root = Path(folder)
            store = ArtifactStore(root / "store")
            assets = []
            for name in ("geometry", "conditions", "detector"):
                work = store.new_work()
                (work / "fixture.json").write_text("{}", encoding="utf-8")
                assets.append(store.put_asset(name, name, work))
            design = Design(*assets[:2])
            p2 = Workpoint("p2", design, Step.SECOND_PRISM, "p1")
            stripe_id, work = store.begin_run(scope="mrtof", operation="operating-point")
            with store.run_writer(stripe_id):
                store.mark_running(stripe_id)
                mr.publish_workpoint(store, work, design, Step.STRIPE_FOCUS, p2,
                                     run_id=stripe_id, required_assets=())
            stripe = Workpoint(stripe_id, design, Step.STRIPE_FOCUS, p2.run_id)
            policy = root / "policy.json"
            policy.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{}}',
                              encoding="utf-8")
            context = Context(policy)
            author = MrOperatingPointRequest(resume=stripe_id, detector_fit={
                "te1_coordinate": 0., "half_span_mm": .23})
            reference = {"manifest": "stopped native detector trial"}
            observation = dict(trajectory=reference, trajectory_asset_id=assets[2],
                               detector_slope_us_per_mm=-.2, mirror_voltages_v=[0., 1., 2., 3., 4.])
            hold = mr._hold_workpoint_result

            def open_result(owner, run, **options):
                return nullcontext((stripe, object())) if run == stripe_id else hold(owner, run, **options)

            with (patch.object(mr, "_hold_workpoint_result", side_effect=open_result),
                  patch.object(mr, "_read_prism_particle_data"),
                  patch.object(mr, "_read_detector_trial", side_effect=lambda *a, **k: (dict(observation), object())),
                  patch.object(fields, "trace_prism_transport") as fly,
                  patch("msplatform.applications.mr_condition_sources.enter_native_stage") as enter):
                with mr.hold_operating_point_request(store, request=author, context=context) as frozen:
                    request_id = frozen[0]
                    stage = f"{frozen[1]}__sim__simion__te1-{request_id}-1"
                    reference["manifest"] = {"path": str(Path(folder) / stage / "run_manifest.json")}
                    receipt = Path(folder) / stage / "inputs" / "execution_request.json"
                    receipt.parent.mkdir(parents=True)
                    receipt.write_text(json.dumps({"payload": {"continuation_trial_run_id": stage}}), encoding="utf-8")
                    enter.return_value = (reference["manifest"], None, None, None, None)
                    with self.assertRaisesRegex(ValueError, "conflicts with its sealed"):
                        mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                            te1_coordinate=0., maximum_abs_slope_us_per_mm=.3, request_run_id=request_id)
                    run = mr.publish_detector_workpoint(store, stripe, trajectory_reference=reference,
                                                        te1_coordinate=0., request_run_id=request_id)
                cold = ArtifactStore(root / "store")
                expected = dict(run_id=run, previous_run_id=stripe_id, step="detector_measurement")
                from_detector = replace(author, start_from=Step.DETECTOR_MEASUREMENT.value)
                for request in (author, from_detector, MrOperatingPointRequest(resume=run),
                                MrOperatingPointRequest(resume=request_id)):
                    self.assertEqual(calculate(request, context=context,
                                               artifact_store=cold, approved_native=True), expected)
                result = cold.inspect_run(run)
                measured = json.loads((result / "detector_measurement.json").read_text(encoding="utf-8"))
                self.assertEqual(measured["detector_slope_us_per_mm"], -.2)
                self.assertNotIn("maximum_abs_slope_us_per_mm", measured)
                self.assertFalse((result / "detector_focus.json").exists())
                with self.assertRaisesRegex(ValueError, 'not reachable'):
                    calculate(MrOperatingPointRequest(resume=run, stop_after=Step.STRIPE_FOCUS.value),
                              context=context, artifact_store=cold, approved_native=True)
                observation["detector_slope_us_per_mm"] = -.1
                for stale in (author, from_detector, MrOperatingPointRequest(resume=run),
                              MrOperatingPointRequest(resume=request_id, stop_after=Step.DETECTOR_MEASUREMENT.value)):
                    with self.assertRaisesRegex(ValueError, "differs from its native selected trial"):
                        calculate(stale, context=context, artifact_store=cold, approved_native=True)
                observation["detector_slope_us_per_mm"] = -.2
                mr.publish_detector_workpoint(cold, stripe, trajectory_reference=reference,
                    te1_coordinate=0., request_run_id=request_id)
                for forked in (author, from_detector, MrOperatingPointRequest(resume=run),
                               MrOperatingPointRequest(resume=request_id)):
                    with self.assertRaisesRegex(ValueError, "conflicting published workpoint"):
                        calculate(forked, context=context, artifact_store=cold, approved_native=True)
                fly.assert_not_called()

    def test_stripe_publication_retains_one_selected_trial_and_rechecks_it_on_cold_open(self):
        from unittest.mock import patch

        from msplatform.applications import mr_operating_point as mr
        from msplatform.storage import ArtifactStore

        with TemporaryDirectory() as folder:
            store = ArtifactStore(Path(folder) / "store")
            asset_ids = []
            for kind in ("geometry", "conditions", "evidence", "off_field", "on_field"):
                work = store.new_work()
                (work / "fixture.json").write_text("{}", encoding="utf-8")
                asset_ids.append(store.put_asset(kind, kind, work))
            design = Design(*asset_ids[:2])
            p2 = Workpoint("p2", design, Step.SECOND_PRISM, "p1")
            model = dict(downstream_fixed_grid_workpoint_profile=dict(
                active_stripe_axes=["stripe_1_voltage_v", "stripe_2_voltage_v"],
                automatic_iteration=dict(maximum_iterations=3,
                    acceptance_tolerances=dict(Stripe_slow_turn_y_minus_L_mm=.1,
                        Stripe_target_phase_y_minus_origin_mm=.1))))
            limits = dict(lower_bounds_v=[-300., 50.], upper_bounds_v=[-100., 300.],
                          parameter_scales_v=[200., 200.])
            context = mr._StripeInputs(parent=p2, trajectory=object(), particle_data={}, particle_id=91,
                origin_target=0., prism_fit={}, drift_run_id="drift", model=model, seed=(-200., 250.), numerics=limits)
            reference = dict(product_id="trajectory", manifest={"path": "held native manifest"})
            measured = dict(trajectory=reference, trajectory_asset_id=asset_ids[2], field_assets=asset_ids[3:],
                stripe_biases_v=[-200., 250.],
                observation=dict(Stripe_slow_turn_y_minus_L_mm=.05, Stripe_target_phase_y_minus_origin_mm=-.05,
                    first_slow_turn_signature=dict(status="observed", phase_key={"direction_z": -1})))
            read = mr._check_stripe_trial
            calls = []

            def measure(pair):
                calls.append(pair)
                return reference

            with (patch.object(mr, "_hold_stripe_inputs", return_value=context) as load_inputs,
                  patch.object(mr, "_check_stripe_trial", return_value=(measured, object())) as verify):
                run = mr.fit_stripe_workpoint(store, p2, measure, maximum_trials=1)
                self.assertEqual(calls, [(-200., 250.)])
                reopened = ArtifactStore(Path(folder) / "store")
                with mr.hold_published_workpoint(reopened, run) as point:
                    self.assertEqual(point, Workpoint(run, design, Step.STRIPE_FOCUS, p2.run_id))
                folder = reopened.inspect_run(run)
                self.assertFalse((folder / "particle_data").exists())
                self.assertTrue(set(asset_ids[2:]) <= set(json.loads(
                    (folder / "run_manifest.json").read_text(encoding="utf-8"))["required_assets"]))
                self.assertEqual(verify.call_count, 3)
                self.assertEqual(load_inputs.call_count, 2)  # Once on produce, once on cold open.
                frozen = json.loads((folder / "stripe_focus.json").read_text(encoding="utf-8"))
                self.assertEqual(frozen["qualification"], "measured_only")
                self.assertIsNone(frozen["acceptance_tolerances"])
                qualified = mr.fit_stripe_workpoint(store, p2, measure, maximum_trials=1,
                    acceptance_tolerances=dict(Stripe_slow_turn_y_minus_L_mm=.08,
                                               Stripe_target_phase_y_minus_origin_mm=.08))
                with mr.hold_published_workpoint(reopened, qualified):
                    criteria = json.loads((reopened.inspect_run(qualified) / "stripe_focus.json").read_text())
                    self.assertEqual(criteria["qualification"], "qualified")
                with self.assertRaisesRegex(ValueError, "authored correction limit"):
                    mr.fit_stripe_workpoint(store, p2, measure, maximum_trials=1, maximum_corrections=0,
                        acceptance_tolerances=dict(Stripe_slow_turn_y_minus_L_mm=.01,
                                                   Stripe_target_phase_y_minus_origin_mm=.01))
                measured["observation"]["Stripe_slow_turn_y_minus_L_mm"] = .2
                with self.assertRaisesRegex(ValueError, "differs from its native selected trial"):
                    with mr.hold_published_workpoint(reopened, run):
                        self.fail("changed typed measurement reached the successor")

                # The real cold voltage check must reject a persisted nonzero
                # S2 in an authored single-axis envelope before opening native data.
                context.numerics.update(lower_bounds_v=[-300., 0.], upper_bounds_v=[-100., 0.])
                verify.side_effect = read
                with patch.object(mr, "hold_first_prism_trajectory") as native:
                    with self.assertRaisesRegex(ValueError, "outside the authored voltage envelope"):
                        with mr.hold_published_workpoint(reopened, run):
                            self.fail("ungrounded inactive S2 opened")
                    native.assert_not_called()

    def test_from_start_each_step_supplies_its_direct_successor(self):
        end = self.solve()
        self.assertEqual(self.calculations.calls, [step for step in Step if step is not Step.DETECTOR_MEASUREMENT])
        history = []
        while end:
            history.append(end.step)
            end = self.calculations.runs.get(end.previous_run_id)
        self.assertEqual(history, list(reversed([step for step in Step if step is not Step.DETECTOR_MEASUREMENT])))
        self.assertEqual(self.calculations.held, set())

    def test_resume_after_interruption_runs_only_missing_steps(self):
        self.calculations.interrupt_at = Step.SECOND_PRISM
        with self.assertRaisesRegex(RuntimeError, "operator stopped") as failure:
            self.solve()
        self.assertEqual(self.calculations.held, set())
        retained = list(self.calculations.runs)
        self.assertEqual([self.calculations.runs[k].step for k in retained], [step for step in Step if step is not Step.DETECTOR_MEASUREMENT][:4])
        self.calculations.interrupt_at = None
        self.calculations.calls.clear()
        note, = failure.exception.__notes__
        self.assertEqual(note, f"MR resume run_id: {retained[-1]}")
        end = self.solve(resume=note.removeprefix("MR resume run_id: "))
        self.assertEqual(self.calculations.calls, [step for step in Step if step is not Step.DETECTOR_MEASUREMENT][4:])
        self.assertEqual(end.step, Step.DETECTOR_FOCUS)
        self.calculations.calls.clear()
        self.assertEqual(self.solve(resume=end.run_id), end)
        self.assertEqual(self.calculations.calls, [])

    def test_other_geometry_or_conditions_cannot_reuse_old_run(self):
        a = self.solve()
        for changed in (Design("resolved-assembly-b", "physics-a"), Design("resolved-assembly-a", "physics-b")):
            with self.subTest(changed=changed):
                self.calculations.calls.clear()
                with self.assertRaisesRegex(ValueError, "different design"):
                    self.solve(design=changed, resume=a.run_id)
                self.assertEqual(self.calculations.calls, [])
                self.assertEqual(self.solve(design=changed).design, changed)
                self.assertEqual(self.calculations.calls, [step for step in Step if step is not Step.DETECTOR_MEASUREMENT])

    def test_an_output_with_wrong_role_cannot_start_the_next_stage(self):
        self.calculations.wrong_role_at = Step.MIRROR
        with self.assertRaisesRegex(ValueError, "mirror did not publish"):
            self.solve()
        self.assertEqual(self.calculations.calls, [Step.OA_FOCUS, Step.MIRROR])
