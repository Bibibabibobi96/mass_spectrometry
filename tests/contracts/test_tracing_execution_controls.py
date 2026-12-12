"""Engineering controls are explicit and participate only where applicable."""
import unittest
from unittest.mock import patch

from msplatform.applications.native_tracing import _trace_cache_key
from msplatform.compute.trace_input import calculate_trace_input


class TracingExecutionControlsTests(unittest.TestCase):
    def test_retired_public_tracking_names_cannot_start_execution(self):
        import importlib
        from msplatform.applications import simion_operations

        self.assertTrue(callable(simion_operations.trace_particles))
        self.assertFalse(hasattr(simion_operations, "track"))
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("msplatform.backends.simion.operations")
        with self.assertRaises(TypeError):
            calculate_trace_input("unused", artifact_root="unused", tracking_execution={"unit_size": 2})

    def test_partition_and_recovery_change_trace_key_but_dispatch_does_not(self):
        base = dict(field_key="field", particles={"rows": []}, propagation={}, observations={}, numerics={},
                    inputs={"gas_environment": {"status": "vacuum"}, "gas_data": {}, "resource_snapshots": {}},
                    implementation={})
        original = _trace_cache_key(**base)
        self.assertEqual(original, _trace_cache_key(**base, tracing_execution={"parallel": False}))
        self.assertNotEqual(original, _trace_cache_key(**base, tracing_execution={"parallel": True}))
        self.assertEqual(original, _trace_cache_key(**base, tracing_execution={"dispatch_profiles": [{"name": "a"}]}))
        first = _trace_cache_key(**base, tracing_execution={"unit_size": 2, "dispatch_profiles": [{"name": "a"}]})
        second = _trace_cache_key(**base, tracing_execution={"unit_size": 2, "dispatch_profiles": [{"name": "b"}]})
        self.assertEqual(first, second)
        self.assertNotEqual(first, original)
        gas_changed = dict(base)
        gas_changed["inputs"] = {"gas_environment": {"status": "hs1"},
                                 "gas_data": {"seed": 41}, "resource_snapshots": {}}
        self.assertNotEqual(first, _trace_cache_key(**gas_changed, tracing_execution={"unit_size": 2}))
        previous = {"path": "C:/source/run_manifest.json", "bytes": 12, "sha256": "A" * 64}
        self.assertNotEqual(first, _trace_cache_key(**base, tracing_execution={"unit_size": 2, "recovery_reference": previous}))

    def test_focus_source_location_is_not_scientific_identity(self):
        from copy import deepcopy
        base = dict(field_key="field", particles={"rows": []}, propagation={},
                    observations={"oa_focus_authority": {"campaign": {"path": "first", "bytes": 10, "sha256": "A" * 64},
                                  "component_contract": {"path": "one", "bytes": 20, "sha256": "B" * 64}}},
                    numerics={}, inputs={"gas_environment": {"status": "vacuum"}, "gas_data": {}, "resource_snapshots": {}},
                    implementation={})
        changed = deepcopy(base)
        changed["observations"]["oa_focus_authority"]["campaign"]["path"] = "second"
        changed["observations"]["oa_focus_authority"]["component_contract"]["path"] = "two"
        self.assertEqual(_trace_cache_key(**base), _trace_cache_key(**changed))
        changed["observations"]["oa_focus_authority"]["campaign"]["sha256"] = "C" * 64
        self.assertNotEqual(_trace_cache_key(**base), _trace_cache_key(**changed))

    def test_reference_trace_input_rejects_controls(self):
        class Reference:
            def to_dict(self):
                return {"schema_version": 3}
        with patch("msplatform.inputs.tracing_author.read_trace_author", return_value=Reference()):
            with self.assertRaisesRegex(ValueError, "native SIMION"):
                calculate_trace_input("unused", artifact_root="unused", tracing_execution={"unit_size": 2})

    def test_parallel_author_controls_admit_component_and_assembly_without_fixed_size(self):
        from types import SimpleNamespace
        from msplatform.applications import native_tracing

        def check(assembly, controls, error):
            inputs = dict(particle_tracer="simion", gas_environment={"status": "vacuum"},
                          field_source={"kind": "simion_native",
                                        "assembly_workpoints": dict.fromkeys(("background", "oa", "tof"))},
                          drive={"pulse": {"mode": "timed"}}, resolved_release={}, recording={}, model_input_sources={},
                          numerics={"geometry": {"representation": "assembly_background" if assembly else "component"}})
            with (patch.object(native_tracing.native_trace_request, "NativeTraceRequest", SimpleNamespace),
                  self.assertRaisesRegex(ValueError, error)):
                native_tracing.run_native_trace(SimpleNamespace(to_dict=lambda: inputs), context=object(),
                    artifact_root="not_opened", tracing_execution=controls)

        for assembly in (False, True):
            check(assembly, {"parallel": True}, "positive reserve_bytes")
            check(assembly, {"parallel": 1}, "requires a boolean")
        check(False, {"parallel": True, "unit_size": 1}, "cannot change a fixed recovery partition")
        pilot = {"candidate_times_us": [1.0], "width_us": 10.0}
        check(True, {"parallel": True, "assembly_pulse_pilot": pilot}, "positive reserve_bytes")
        check(True, {"parallel": True, "assembly_pulse_pilot": pilot, "assembly_pulse_selection": {}},
              "permit one pilot or selection")

    def test_auto_partition_uses_dispatch_and_keeps_original_ordinals(self):
        from msplatform.adapters.simion.tracing_units import partition_tracing_units
        from msplatform.applications.simion_tracing_execution import (
            _fixed_fly_dispatch, adaptive_fly_prefix, initial_fly_partition, observe_first_fly,
        )
        from unittest.mock import Mock

        plan = {"rows": [{"particle_id": 1000 + 3*i} for i in range(23)],
                "numerics": {"trajectory_quality": 0}}
        counts, initial = initial_fly_partition(plan, "a" * 64, ())
        self.assertEqual(counts, (3, 20))
        plan.update(partition_tracing_units(plan, batch_counts=counts))
        first = plan["units"][0]
        ids, predecessors = adaptive_fly_prefix(plan, initial)
        self.assertEqual(ids, tuple(first["operation_ids"]))
        self.assertNotIn(plan["units"][1]["operation_ids"][0], predecessors)

        spec = dict(operation_id=ids[-1], scheduler_batch=first["scheduler_batch"])
        gib = 1024**3
        sample = dict(operation_id=ids[-1], observed_peak_process_tree_managed_memory_bytes=gib,
            available_memory_bytes=20*gib, total_physical_memory_bytes=32*gib,
            observed_process_cpu_percent=10.0, observed_background_cpu_percent=1.0)
        session = Mock(operation_dependencies=predecessors)
        session.run_process_group.return_value = {"initial_observation": sample,
                                                  "observations": {ids[-1]: {"exit_code": 0}}}
        def append(tail, dependencies):
            self.assertTrue(tail)
            session.operation_dependencies.update(dependencies)
        session.append_adaptive_operations.side_effect = append
        initial["host"]["logical_processors"] = 8
        measured = observe_first_fly(session, plan, initial, spec, ())
        self.assertGreater(len(plan["units"]), 2)
        self.assertEqual(plan["units"][0], first)
        self.assertEqual(measured["waves"][0]["batches"], [unit["scheduler_batch"] for unit in plan["units"]])
        self.assertEqual([value for unit in plan["units"] for value in unit["expected_particle_ids"]],
                         [row["particle_id"] for row in plan["rows"]])
        self.assertEqual(session.run_process_group.call_args.args[0], [spec])
        for unit in plan["units"][1:]:
            self.assertEqual(session.operation_dependencies[unit["operation_ids"][0]], [ids[-1]])
        session.run_process_group.return_value["initial_observation"] = None
        with self.assertRaisesRegex(ValueError, "resource observations"):
            observe_first_fly(session, plan, initial, spec, ())
        session.append_adaptive_operations.assert_called_once()
        self.assertEqual(initial_fly_partition(dict(plan, rows=plan["rows"][:1]), "a" * 64, ()), ((), None))

        from msplatform.execution import simion_dispatch as scheduler
        identity = dict(solver="SIMION", field_kind="electrostatic", case_input_sha256="a" * 64,
                        trajectory_quality=0, rf_steps_per_period=None)
        profile = dict(resource_identity={key: identity.get(key) for key in scheduler.RESOURCE_IDENTITY_KEYS},
                       per_batch_peak_working_set_bytes=1000, per_batch_cpu_percent=1.0,
                       observed_batch_work_units=23)
        real_plan = scheduler.plan_simion_dispatch
        def stable_host(request, profiles, **kwargs):
            return real_plan(request, profiles, **dict(available_memory_bytes=100000,
                total_physical_memory_bytes=200000, logical_processors=4, **kwargs))

        with patch.object(scheduler, "plan_simion_dispatch", side_effect=stable_host):
            unequal, observation = initial_fly_partition(plan, "a" * 64, [profile])
            self.assertIsNone(observation)
            self.assertGreater(len(unequal), 1)
            self.assertNotEqual(min(unequal), max(unequal))
            partitioned = dict(plan)
            partitioned.update(partition_tracing_units(plan, batch_counts=unequal))
            dispatch, observed = _fixed_fly_dispatch(partitioned, "a" * 64, [profile], partitioned["units"])
        self.assertIsNone(observed)
        self.assertEqual(tuple(batch["count"] for batch in dispatch["waves"][0]["batches"]), unequal)
        self.assertEqual(sum(unequal), 23)
