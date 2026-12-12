"""Real stopped Store unit evidence remains guarded during public replay admission."""
import copy
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from msplatform.applications.tracing_recovery import inspect_tracing_recovery
from msplatform.results.simion_tracing_units import select_tracing_recovery_records
from msplatform.execution.native_source_guard import guard_tracing_recovery
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support.tracing_recovery_store_fixture import create_stopped_tracing


class TracingRecoveryBoundaryTests(unittest.TestCase):
    def test_common_guard_has_no_simion_history_schema_knowledge(self):
        source = Path(guard_tracing_recovery.__code__.co_filename).read_text(encoding="utf-8")
        for private_term in ("tracing_units.json", "simion_tracing_units", "tracking_units.json",
                             "simion_tracking_units", "immutable_inputs", "stdout_record", "process_record"):
            self.assertNotIn(private_term, source)

    def test_public_recovery_is_held_before_internal_planning(self):
        from types import SimpleNamespace
        from msplatform.applications import simion_operations as operations
        events = []
        def guarded(*args, **kwargs):
            events.append("guard")
            return nullcontext()
        def traced(*args, **kwargs):
            events.append("trace")
            return "published"
        with tempfile.TemporaryDirectory() as directory, \
                patch("msplatform.execution.native_source_guard.guard_tracing_recovery", side_effect=guarded) as guard, \
                patch.object(operations, "_trace", side_effect=traced):
            result = operations.trace_particles({}, {}, propagation={}, observations={}, numerics={},
                context=SimpleNamespace(workspace=Path(directory)), recovery_reference={"path": "C:/fixture/run_manifest.json"},
                artifact_store=object())
        self.assertEqual(result, "published")
        self.assertEqual(events, ["guard", "trace"])
        self.assertIs(guard.call_args.kwargs["recovery_reader"], select_tracing_recovery_records)


@unittest.skipUnless(os.name == "nt", "Windows file identity guard is required")
class TracingRecoveryProtectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="tracing-host-")))
        self.ledger = root / "private-host.sqlite3"
        self.enterContext(patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(self.ledger),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID": "",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE": "",
        }))

    def test_failed_and_interrupted_units_are_held_and_revalidated(self):
        ledger = self.ledger
        from tests.contracts import test_simion_tracing_execution as fixture
        case = fixture.TracingExecutionPlanTests()
        case.setUp()
        plan = case.plan(unit_size=50)
        with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(ledger),
                                     "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}):
            for status in ("failed", "interrupted"):
                with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                    store, manifest, context = create_stopped_tracing(Path(directory), plan, status=status)
                    with self.assertRaisesRegex(ValueError, "explicit backend reader"):
                        with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts"):
                            pass
                    with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts", asset_ids=set(),
                                           recovery_reader=select_tracing_recovery_records):
                        admitted = inspect_tracing_recovery(plan, manifest)
                        self.assertEqual(admitted["reused_unit_keys"], ["unit_0001"])
                        implementation = Path(inspect_tracing_recovery.__code__.co_filename)
                        read_bytes = Path.read_bytes

                        def changed_implementation(path):
                            return read_bytes(path) + (b"# changed implementation" if path == implementation else b"")

                        with (
                            patch.object(Path, "read_bytes", changed_implementation),
                            self.assertRaisesRegex(ValueError, "scientific applicability or partition differs"),
                        ):
                            inspect_tracing_recovery(plan, manifest)
                        index = Path(admitted["index_path"])
                        with self.assertRaises(PermissionError):
                            index.unlink()
                    index.unlink()
                    with self.assertRaises((ValueError, OSError)):
                        with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts", asset_ids=set(),
                                           recovery_reader=select_tracing_recovery_records):
                            pass

    def test_no_size_recovery_admits_only_direct_complete_heterogeneous_partition(self):
        from tests.contracts import test_simion_tracing_execution as fixture

        case = fixture.TracingExecutionPlanTests()
        case.setUp()
        original = case.plan(batch_counts=(17, 42, 41))
        current = case.plan()
        with tempfile.TemporaryDirectory() as directory:
            store, manifest, context = create_stopped_tracing(Path(directory), original)
            with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts",
                                        recovery_reader=select_tracing_recovery_records):
                recovered = inspect_tracing_recovery(current, manifest, restore_partition=True)
                self.assertEqual(recovered["batch_counts"], (17, 42, 41))
                self.assertEqual(recovered["reused_unit_keys"], ["unit_0001"])
                self.assertEqual([row["source_row_range"] for row in recovered["index"]["units"]],
                                 [[1, 17], [18, 59], [60, 100]])
                self.assertEqual([row["expected_particle_ids"] for row in recovered["index"]["units"]],
                                 [row["expected_particle_ids"] for row in original["units"]])
                with self.assertRaisesRegex(ValueError, "applicability or partition differs"):
                    inspect_tracing_recovery(case.plan(unit_size=42), manifest)

            # Shape checks do not rely on rejecting a changed manifest SHA.
            # Bind each malformed index to a same-directory synthetic manifest
            # used only by the inspector, not as a Store admission surrogate.
            source = Path(manifest["path"])
            sealed = json.loads(source.read_text(encoding="utf-8"))
            for defect in ("prefix_only", "gap", "overlap", "bool", "crossed_ids"):
                with self.subTest(defect=defect), tempfile.TemporaryDirectory() as bad_dir:
                    root = Path(bad_dir)
                    (root / "logs").mkdir()
                    index = root / "logs/tracing_units.json"
                    document = copy.deepcopy(recovered["index"])
                    if defect == "prefix_only":
                        document["units"] = document["units"][:1]
                    elif defect == "crossed_ids":
                        document["units"][1]["expected_particle_ids"][0] = original["units"][2]["expected_particle_ids"][0]
                    else:
                        document["units"][1]["source_row_range"][0] = {"gap": 19, "overlap": 17, "bool": True}[defect]
                    index.write_text(json.dumps(document), encoding="utf-8")
                    config = root / "run_config.json"
                    config.write_bytes((source.parent / config.name).read_bytes())
                    path = root / "run_manifest.json"
                    path.write_text(json.dumps(dict(sealed, outputs=[file_record(index)],
                                                    run_config=file_record(config))), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "original ordinals|complete original cohort|ordinal/ID"):
                        inspect_tracing_recovery(current, file_record(path), restore_partition=True)

    def test_assembly_recovery_reuses_ranges_but_refuses_a_different_pulse_or_pilot(self):
        from tests.contracts import test_simion_tracing_execution as fixture

        case = fixture.TracingExecutionPlanTests()
        case.setUp()
        original = case.plan(batch_counts=(17, 42, 41))
        current = case.plan()
        for plan in (original, current):
            plan["assembly_recovery_identity"] = dict(physical="same model", inputs=["same selected pilot manifest"])
            plan["flight"]["pulse"] = dict(mode="timed", start_us=10)
        with tempfile.TemporaryDirectory() as directory:
            store, manifest, context = create_stopped_tracing(Path(directory), original)
            with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts",
                                        recovery_reader=select_tracing_recovery_records):
                self.assertEqual(inspect_tracing_recovery(current, manifest, restore_partition=True)["batch_counts"],
                                 (17, 42, 41))
                for changed in (
                    dict(current, flight=dict(current["flight"], pulse=dict(mode="timed", start_us=11))),
                    dict(current, assembly_recovery_identity=dict(current["assembly_recovery_identity"],
                         inputs=["another selected pilot manifest"])),
                ):
                    with self.assertRaisesRegex(ValueError, "applicability or partition differs"):
                        inspect_tracing_recovery(changed, manifest, restore_partition=True)

    def test_shared_input_output_identity_is_consistent_and_existing(self):
        ledger = self.ledger
        from tests.contracts import test_simion_tracing_execution as fixture
        from tests.contracts.test_support import tracing_recovery_store_fixture as store_fixture
        case = fixture.TracingExecutionPlanTests()
        case.setUp()
        plan = case.plan(unit_size=50)
        actual_action = store_fixture.stopped_tracing_action

        def shared_input_output_action(session, *, plan, status):
            result = actual_action(session, plan=plan, status=status)
            shared = file_record(session.canonical_path(session.input_dir / "inert_tracing.json"),
                                 "required_evidence")
            result["output_paths"].append(shared["path"])
            result["required_output_paths"].append(shared["path"])
            return result

        with patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(ledger),
                                     "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}),\
                tempfile.TemporaryDirectory() as directory:
            with patch.object(store_fixture, "stopped_tracing_action", new=shared_input_output_action),\
                    patch.object(store_fixture, "__file__", str(Path(__file__).resolve())):
                store, manifest, context = create_stopped_tracing(Path(directory), plan, status="success")
            manifest_path = Path(manifest["path"])
            document = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            shared = document["inputs"]["inert_payload"]
            self.assertEqual(document["outputs"].count(shared), 1)
            assets = set()
            with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts", asset_ids=assets,
                                        recovery_reader=select_tracing_recovery_records):
                admitted = inspect_tracing_recovery(plan, manifest)
                self.assertEqual(admitted["reused_unit_keys"], ["unit_0001"])
                with self.assertRaises(PermissionError):
                    Path(shared["path"]).unlink()
            self.assertTrue(assets)

            selected_guard = Mock(return_value=nullcontext())
            with guard_tracing_recovery(store, manifest, raw_root=context.workspace / "artifacts",
                                        source_guard=selected_guard, recovery_reader=select_tracing_recovery_records):
                pass
            selected_guard.assert_called_once()
            self.assertEqual(selected_guard.call_args.args[0], {"manifest": manifest, "product_id": "trajectory"})
            self.assertEqual(selected_guard.call_args.kwargs["expected_kind"], "trajectory_result")

            def assert_rejected(value, name, error, match):
                alternate = manifest_path.with_name(name + ".json")
                alternate.write_text(json.dumps(value), encoding="utf-8")
                with patch("msplatform.execution.native_source_guard.guard_native_source",
                           return_value=nullcontext()), self.assertRaisesRegex(error, match):
                    with guard_tracing_recovery(store, file_record(alternate),
                                                 raw_root=context.workspace / "artifacts",
                                                 recovery_reader=select_tracing_recovery_records):
                        pass

            for field, changed in (("bytes", shared["bytes"] + 1), ("sha256", "0" * 64),
                                   ("retention_role", "solver_native_binary")):
                with self.subTest(conflict=field):
                    conflict = copy.deepcopy(document)
                    conflict["outputs"] = [dict(row, **{field: changed}) if row == shared else row
                                           for row in conflict["outputs"]]
                    assert_rejected(conflict, "conflict_" + field, ValueError, "conflicting file identity")
            Path(shared["path"]).unlink()
            assert_rejected(document, "missing", FileNotFoundError, "inert_tracing.json")
