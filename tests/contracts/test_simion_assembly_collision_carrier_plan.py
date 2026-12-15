"""Pure carrier export plans; inert bytes never qualify native PA behavior."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_collision_carriers
from msplatform.io.manifest_records import file_record
from msplatform.io.scientific_parquet import publish_rows
from msplatform.io.simion_projected_nodes import COLUMNS, SCHEMA


class CarrierPlanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sources = {}
        self.reports = {}
        for role in ('background','oa','tof'):
            path = self.root/(role+'.pa0'); path.write_bytes(b'INERT_NOT_PA')
            self.sources[role] = file_record(path,'solver_native_binary')
            report = self.root/(role+'.json'); report.write_text('{}')
            self.reports[role] = file_record(report,'required_evidence')
        self.mask = self.root/'mask.parquet'
        self.mask_rows = ((1, 0, 0, 2, 2, True), (1, 1, 0, 2, 1, False))
        self.write_mask(self.mask_rows)
        self.geometry = {'rendered':dict(electrode_mapping=[dict(native_id=1),dict(native_id=2)],
            dimensions=[3,3,3],pitch_mm=1,domain=dict(minimum_mm=[0,0,0]),
            ideal_surface_projection=[dict(native_id=2,node_count=2,gu_start=[1,0,0],
                gu_end=[1,1,0],axis=0,inclusion=dict(kind='rectangle'))])}

    def write_mask(self, rows):
        self.mask.unlink(missing_ok=True)
        publish_rows(self.mask, SCHEMA, [dict(zip(COLUMNS, row, strict=True)) for row in rows])

    def plan(self, **changes):
        args = dict(background_geometry=self.geometry,source_records=self.sources,
            source_report_records=self.reports,source_report_binding=self.sources,
            projection_mask_record=file_record(self.mask,'required_evidence'),run_directory=self.root/'run')
        return plan_assembly_pulse_collision_carriers(**(args|changes))

    def test_exact_three_operations_metadata_and_no_writes(self):
        plan = self.plan()
        self.assertFalse((self.root/'run').exists())
        self.assertEqual(len(plan.operations),3)
        self.assertFalse(plan.input_copies)
        self.assertEqual([len(row['immutable_input_records']) for row in plan.operations], [3, 2, 2])
        self.assertIn('--collision-carrier',plan.operations[0]['arguments'])
        self.assertNotIn('--collision-carrier',plan.operations[1]['arguments'])
        self.assertEqual(len(plan.operations[1]['arguments']),6)
        metadata = next(iter(plan.materializations.values()))
        self.assertIn('expected_rows',metadata)
        self.assertIn(self.sources['background']['sha256'],metadata)
        self.assertIn(file_record(self.mask)['sha256'], metadata)
        self.assertEqual(len(plan.declared_outputs),3)

    def test_bad_mask_counts_ids_duplicates_and_hash_fail(self):
        extra, covered = self.mask_rows
        for rows, reason in (
            (((1, 0, 0, 99, 99, True), covered), 'unknown or out-of-domain nodes'),
            ((extra, extra), 'duplicate projected-node coordinate'),
            ((extra,), 'counts differ from compiled sheets'),
            (((1, 0, 0, 2, 1, True), covered), 'extra projection native IDs differ'),
        ):
            with self.subTest(reason=reason):
                self.write_mask(rows)
                with self.assertRaisesRegex(ValueError, reason):
                    self.plan()
        self.write_mask(self.mask_rows)
        record = file_record(self.mask,'required_evidence')
        self.mask.write_text('tampered')
        with self.assertRaises(AssertionError): self.plan(projection_mask_record=record)

    def test_source_report_binding_and_family_refused(self):
        binding = dict(self.sources);binding['oa']=self.sources['tof']
        with self.assertRaises(ValueError): self.plan(source_report_binding=binding)
        sources = dict(self.sources);sources['oa']=dict(sources['oa'],path=str(self.root/'oa.pa1'))
        with self.assertRaises(ValueError): self.plan(source_records=sources,source_report_binding=sources)
        self.assertFalse((self.root/'run').exists())


class CarrierIdentityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.roles = ('background', 'oa', 'tof')
        self.executable = self.root / 'simion.exe'
        self.executable.write_bytes(b'inert version one')
        self.compiled = {
            role: {'rendered': {'dimensions': [3, 3, 3], 'pitch_mm': [1, 1, 1],
                                'domain': {'minimum_mm': [0, 0, 0], 'maximum_mm': [2, 2, 2]}}}
            for role in self.roles
        }
        self.workpoints = {}
        for role in self.roles:
            self.workpoints[role] = {
                'compiled_record': self.record(role + '-geometry.json'),
                'witness': self.record(role + '-witness.parquet'),
                'surface_state': self.record(role + '-surface-state.json'),
                'raw_definition': self.record(role + '.pa#', 'solver_native_binary'),
                'projection_mask': self.record(role + '-mask.parquet'),
                'points': {
                    'off': {'record': self.record(role + '-off.pa0', 'solver_native_binary'),
                            'native_surface_record': self.record(role + '-off.pa-surf', 'solver_native_binary')},
                    'on': {'record': self.record(role + '-on.pa0', 'solver_native_binary')},
                },
            }

    def record(self, name, role='required_evidence'):
        path = self.root / name
        path.write_bytes(name.encode('ascii'))
        return file_record(path, role)

    def identity(self, workpoints=None, *, executable=None):
        from msplatform.applications.simion_tracing_execution import assembly_collision_carrier_identity

        return assembly_collision_carrier_identity(
            self.compiled, self.workpoints if workpoints is None else workpoints,
            executable=self.executable if executable is None else executable,
        )

    def test_identity_ignores_placement_of_identical_files_and_on_endpoint(self):
        baseline = self.identity()
        moved = self.root / 'moved'
        moved.mkdir()
        def relocate(records):
            if 'path' in records:
                source = Path(records['path'])
                target = moved / source.name
                target.write_bytes(source.read_bytes())
                return file_record(target, records['retention_role'])
            return {key: relocate(value) for key, value in records.items()}
        alternate = relocate(self.workpoints)
        endpoint = alternate['oa']['points']['on']['record']
        other_on = Path(endpoint['path'])
        other_on.write_bytes(b'different on endpoint')
        alternate['oa']['points']['on']['record'] = file_record(other_on, endpoint['retention_role'])
        alternate_exe = moved / self.executable.name
        alternate_exe.write_bytes(self.executable.read_bytes())
        self.assertEqual(self.identity(alternate, executable=alternate_exe), baseline)

    def test_collision_authorities_and_executable_invalidate_identity(self):
        baseline = self.identity()
        for role, keys in (
            ('background', ('projection_mask',)),
            ('oa', ('compiled_record',)),
            ('oa', ('raw_definition',)),
            ('tof', ('witness',)),
            ('tof', ('surface_state',)),
            ('background', ('points', 'off', 'record')),
            ('tof', ('points', 'off', 'native_surface_record')),
        ):
            with self.subTest(role=role, keys=keys):
                changed = copy.deepcopy(self.workpoints)
                target = changed[role]
                for key in keys[:-1]:
                    target = target[key]
                original = target[keys[-1]]
                path = Path(original['path'])
                previous = path.read_bytes()
                try:
                    path.write_bytes(b'different authority')
                    target[keys[-1]] = file_record(path, original['retention_role'])
                    self.assertNotEqual(self.identity(changed), baseline)
                finally:
                    path.write_bytes(previous)
        self.executable.write_bytes(b'inert version two')
        self.assertNotEqual(self.identity(), baseline)


    def test_world_geometry_reuses_one_store_product_and_rejects_electric_inputs(self):
        from contextlib import ExitStack, nullcontext
        from msplatform.applications import simion_tracing_execution as execution
        from msplatform.execution.owner import managed_native_store
        from msplatform.storage import ArtifactStore

        store = ArtifactStore(self.root / "store")
        context = SimpleNamespace(workspace=self.root, tools={"simion": self.executable})
        geometry = dict(gem="inert no-voltage geometry",
                        grid={"nx": 3, "ny": 3, "nz": 3}, physical_samples=[{"gu": [0, 0, 0]}],
                        x_mirror=True, labels=[{"native_electrode_id": 1}], placement_mm=[0, 0, 0, 2, 2, 2])
        stage = dict(limits=dict(transient_run_directory_bytes=32768, process_tree_working_set_bytes=32768),
                     artifact_retention={})
        policy = self.record("policy.json")
        products = {}

        def produce(_, **options):
            index = len(products)
            manifest = self.record(f"{index}-manifest.json")
            state = self.root / f"{index}-state.json"
            state.write_text('{"mode":"empty"}', encoding="utf-8")
            reference = {"manifest": manifest, "product_id": "world_collision_carrier"}
            records = dict(source_record=self.record(f"{index}.pa"), definition_record=self.record(f"{index}.pa#"),
                           witness_record=self.record(f"{index}.parquet"), state_record=file_record(state))
            products[manifest["path"]] = SimpleNamespace(kind="geometry_artifact", reference=reference,
                data_records=records, data_path=lambda key: Path(records[key]["path"]),
                metadata=dict(identity=options["payload"]["identity"], labels=options["action"].keywords["inputs"]["labels"]))
            return dict(status="success", writers_confirmed=True, manifest=manifest)

        def artifact(reference, **_):
            return products[reference["manifest"]["path"]]

        def hold(inputs):
            with ExitStack() as held, managed_native_store(store, task_key="test-collision", lifetime=held, account=lambda _: None):
                return execution.hold_world_collision_carrier(context, store, held,
                    inputs=inputs, stage=stage, policy=policy, budget=32768)

        with (patch("msplatform.execution.owner.run_managed_stage", side_effect=produce) as native,
              patch("msplatform.results.artifacts.open_artifact", side_effect=artifact),
              patch("msplatform.applications.simion_source_admission.guard_simion_native_source",
                    side_effect=lambda reference, **kwargs: nullcontext(artifact(reference, **kwargs)))):
            first = hold(geometry)
            self.assertEqual(first, hold(copy.deepcopy(geometry)))
            self.assertEqual(native.call_count, 1)
            for changed in (dict(geometry, gem="other groove"), dict(geometry, grid={"nx": 4, "ny": 3, "nz": 3}),
                            dict(geometry, labels=[{"native_electrode_id": 2}]),
                            dict(geometry, placement_mm=[1, 0, 0, 3, 2, 2])):
                self.assertNotEqual(first[1], hold(changed)[1])
            self.assertEqual(native.call_count, 5)
            with self.assertRaisesRegex(ValueError, "explicit geometry"):
                hold(dict(geometry, voltages_v={"1": 400}))


    def test_distinct_cohorts_reuse_one_carrier_and_keep_separate_traces(self):
        from msplatform.applications import assembly_fields, native_tracing, simion_operations
        from msplatform.results import artifacts

        declared = {
            role: {name: {'reference': {'manifest': self.record(f'{role}-{name}-ref.json'),
                                       'product_id': name}}
                   for name in ('geometry', 'fields')}
            for role in self.roles
        }
        inputs = {'field_source': {'assembly_workpoints': declared},
                  'drive': {'groups': {}}, 'numerics': {'tracing': {'simion': {}}},
                  'gas_environment': {'status': 'vacuum'}, 'gas_data': {}, 'resource_snapshots': {}}
        context = SimpleNamespace(tools={'simion': self.executable})
        for name in ('instrument_clock_authority_v1.json', 'instrument_epoch_v1.json'):
            self.record(name)

        cache = {}

        def cached_stage(name, key, kind, produce, reference=None):
            cache_id = (name, key, kind)
            reused = cache_id in cache
            if not reused:
                cache[cache_id] = produce()
            return cache[cache_id], {'reused': reused, 'task_key': key}

        carrier = object()
        first_trace, second_trace, parallel_trace, resumed_trace = (object() for _ in range(4))
        with (
            patch.object(native_tracing.native_trace_request, 'NativeTraceRequest', return_value=object()),
            patch.object(assembly_fields, 'compile_simion_pulse_assembly',
                         return_value=(self.compiled, dict(zip(self.roles, self.roles, strict=True)))),
            patch.object(artifacts, 'open_artifact', side_effect=lambda ref, **_: SimpleNamespace(reference=ref)),
            patch.object(native_tracing, '_flight_request', return_value=({}, {})),
            patch.object(simion_operations, 'validate_assembly_workpoint_sources', return_value=self.workpoints),
            patch.object(simion_operations, 'prepare_assembly_collision_carriers', return_value=carrier) as prepare,
            patch.object(simion_operations, 'trace_assembly_pulse', side_effect=(first_trace, second_trace, parallel_trace, resumed_trace)) as fly,
            patch.object(simion_operations, 'build_geometry') as build,
        ):
            cohorts = ([{'particle_id': 7}], [{'particle_id': 11}])
            first, second = [
                native_tracing._run_simion_assembly_pulse_stages(
                    inputs, object(), particles, context=context, invoke=lambda produce: produce(),
                    stage_cache=cached_stage, implementation={}, resources=self.root,
                )
                for particles in cohorts
            ]
            parallel = native_tracing._run_simion_assembly_pulse_stages(
                inputs, object(), cohorts[0], context=context, invoke=lambda produce: produce(),
                stage_cache=cached_stage, implementation={}, resources=self.root, parallel=True,
            )

            predecessor = self.record('failed-assembly-run-manifest.json')
            resumed = native_tracing._run_simion_assembly_pulse_stages(
                inputs, object(), cohorts[0], context=context, invoke=lambda produce: produce(),
                stage_cache=cached_stage, implementation={}, resources=self.root, recovery_reference=predecessor,
            )

        build.assert_not_called()
        prepare.assert_called_once()
        self.assertEqual(fly.call_count, 4)
        self.assertEqual([call.args[1] for call in fly.call_args_list], [*cohorts, cohorts[0], cohorts[0]])
        self.assertEqual([call.kwargs['parallel'] for call in fly.call_args_list], [False, False, True, False])
        self.assertTrue(all(call.kwargs['carriers'] is carrier for call in fly.call_args_list))
        self.assertIs(first[0], first_trace)
        self.assertIs(second[0], second_trace)
        self.assertFalse(first[1]['collision_carriers']['reused'])
        self.assertTrue(second[1]['collision_carriers']['reused'])
        self.assertEqual(first[1]['collision_carriers']['task_key'], second[1]['collision_carriers']['task_key'])
        self.assertNotEqual(first[1]['trace']['task_key'], second[1]['trace']['task_key'])
        self.assertNotEqual(first[1]['trace']['task_key'], parallel[1]['trace']['task_key'])
        self.assertIs(parallel[0], parallel_trace)
        self.assertTrue(parallel[1]['collision_carriers']['reused'])
        self.assertIs(resumed[0], resumed_trace)
        self.assertTrue(resumed[1]['collision_carriers']['reused'])
        self.assertNotEqual(resumed[1]['trace']['task_key'], parallel[1]['trace']['task_key'])
        self.assertEqual(fly.call_args.kwargs['recovery_reference'], predecessor)

    def test_partitioned_fly_collects_once_after_all_fixed_ordinals_stop(self):
        from msplatform.adapters.simion.tracing_units import partition_tracing_units
        from msplatform.applications import simion_tracing_execution as execution

        plan = dict(rows=[{'particle_id': pid} for pid in (37, 8, 276)], numerics={'trajectory_quality': 0},
                    flight={}, source_provenance={}, observations={'plane_observations': []})
        plan.update(partition_tracing_units(plan, batch_counts=(2, 1)))
        partition = [(unit, self.root/(unit['key'] + '.iob'), {'coordinates': 'world'}) for unit in plan['units']]
        names = [unit['operation_ids'][2] for unit in plan['units']]
        for name in names:
            ordinal = plan['expected_operation_ids'].index(name) + 1
            self.record(f'operation_{ordinal:04d}.stdout.log')
        observations = {name: dict(exit_code=0, root_process_id=index, root_process_started_at_utc_ticks=17)
                        for index, name in enumerate(names, 1)}
        receipt = dict(observations=observations, not_started=[],
                       host_release=dict(error=None, inherited=False, token='owner',
                                         result=dict(status='released', token='owner')))
        session = SimpleNamespace(context=SimpleNamespace(tools={'simion': self.executable}), input_dir=self.root,
                                  log_dir=self.root, expected_operation_ids=plan['expected_operation_ids'],
                                  declare_file=lambda path, role: path, canonical_path=lambda path: path,
                                  add_input=lambda *args: None)
        def dispatch(specs, **kwargs):
            self.assertEqual([spec['operation_id'] for spec in specs], names)
            self.assertEqual([spec['scheduler_batch']['count'] for spec in specs], [2, 1])
            self.assertEqual(kwargs['observed_operation_id'], names[0])
            self.assertEqual(len(kwargs['immutable_input_records']), 2)
            return receipt
        session.run_process_group = dispatch
        binary = file_record(self.executable)
        configuration = dict(session=session, plan=plan, geometry={'native_frame_id': 'world'},
                             drive={'clock': 'clock'}, physical_sha='a'*64, iob=None, binary=binary,
                             build_metadata={}, immutable_inputs=[binary], limits={}, allow_asynchronous_io=False,
                             partition=partition)
        with (patch.object(execution, 'collect_tracing_logs', return_value={
                   'uncommitted_observations': {'planes': []}}) as collect,
              patch.object(execution, '_publish_split_particle_data',
                           return_value=(SimpleNamespace(data_integrity='verified'), 'test')) as publish,
              patch.object(execution, '_publish_tracing_collection', return_value={})):
            result = execution.fly_assembly_pulse(**configuration, records={})
            self.assertEqual(result['summary']['execution_count'], 3)
            collect.assert_called_once()
            publish.assert_called_once()
            self.assertEqual(list(collect.call_args.kwargs['source_rows']), [37, 8, 276])
            self.assertEqual([item['expected_particle_ids'] for item in collect.call_args.kwargs['batches']],
                             [[37, 8], [276]])
            self.assertEqual([item['source_row_range'] for item in collect.call_args.kwargs['batches']], [[1, 2], [3, 3]])
            self.assertTrue(set(result['manifest_extra_fields']['products']['trajectory']['data']) >= {
                            'native_stdout__unit_0001', 'native_stdout__unit_0002'})
            (self.root/'tracing_dispatch.json').unlink()
            good_tail = observations[names[1]]
            observations[names[1]] = dict(good_tail, exit_code=7)
            with self.assertRaisesRegex(ValueError, 'lack successful native completion'):
                execution.fly_assembly_pulse(**configuration, records={})
            observations[names[1]] = good_tail
            self.assertEqual(collect.call_count, 1)
            self.assertEqual(publish.call_count, 1)
            # Existing common admission can retain a completed first batch
            # even if its sibling did not start. Do not prepare it on replay.
            restored = dict(plan, **partition_tracing_units(plan, batch_counts=(2, 1), reused_unit_keys=('unit_0001',)))
            session.expected_operation_ids = restored['expected_operation_ids']
            session.input_dir = session.log_dir = self.root / 'resumed'
            session.input_dir.mkdir()
            (session.log_dir / 'operation_0003.stdout.log').write_text('only replayed tail', encoding='utf-8')
            old_log = self.record('retained-first-batch.stdout.log')
            resumed_partition = [(restored['units'][0], None, partition[0][2]),
                (restored['units'][1], partition[1][1], partition[1][2])]
            resumed_receipt = dict(receipt, not_started=[], observations={names[1]: observations[names[1]]})
            session.run_process_group = resumed_dispatch = unittest.mock.Mock(return_value=resumed_receipt)
            resumed = execution.fly_assembly_pulse(**{**configuration, 'plan': restored, 'partition': resumed_partition},
                records={'native_stdout__unit_0001': old_log}, record_batch_exits=lambda: None)
            self.assertEqual([spec['operation_id'] for spec in resumed_dispatch.call_args.args[0]], [names[1]])
            self.assertEqual([batch['expected_particle_ids'] for batch in collect.call_args.kwargs['batches']],
                             [[37, 8], [276]])
            self.assertEqual(collect.call_args.args[0][0], Path(old_log['path']))
            self.assertEqual(resumed['summary']['native_calls'], 3)

            # A stopped parent may have completed all batches before its
            # publication failed. A retry publishes without any process.
            session.expected_operation_ids = ()
            resumed_dispatch.reset_mock()
            ready = execution.fly_assembly_pulse(**{**configuration, 'partition': [(u, None, m) for u, _, m in partition]},
                records={'native_stdout__unit_0001': old_log, 'native_stdout__unit_0002': self.record('retained-tail.stdout.log')})
            resumed_dispatch.assert_not_called()
            self.assertEqual(ready['summary']['native_calls'], 0)

            # The same publish-only path retains the exact admitted fields, not the collision PA.
            witness = [dict(particle_id=37, old_instance=2, new_instance=1, old_workpoint='on', new_workpoint='on')]
            collect.return_value['assembly_observations'] = {'field_selection_witness': witness}
            pulse = dict(mode='timed', time_us=.5, width_us=10.)
            roles = ['background', 'oa', 'tof']
            fields = {role: {'points': {phase: {'record': self.record(f'{role}-{phase}.pa')}
                                         for phase in ('off', 'on')}} for role in roles}
            controls = dict(configuration, build_metadata={'field_selection_pulse': pulse,
                'native_instance_observations': {'slot_roles': roles}}, field_workpoints=fields)
            selected = execution.fly_assembly_pulse(**{**controls, 'partition': [(u, None, m) for u, _, m in partition]},
                records={'native_stdout__unit_0001': old_log, 'native_stdout__unit_0002': self.record('retained-tail.stdout.log')})
            evidence = selected['manifest_extra_fields']['products']['trajectory']['metadata']['assembly_field_selection']
            self.assertEqual(evidence['transitions'], witness)
            self.assertEqual(evidence['pulse'], pulse)
            self.assertEqual(evidence['slots'][1]['workpoints']['on'], fields['oa']['points']['on']['record'])
