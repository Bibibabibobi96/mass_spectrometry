"""Portable IP GUI launch-request and stop-admission tests, not native evidence."""
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.simion.ip_gui_replay import MANUAL_FLY_OPERATION, run_private_manual_fly
from msplatform.io.manifest_records import file_record


class InertOwner:
    """Controlled RunSession protocol fixture; no real process is started."""

    def __init__(self, work):
        self.work = work
        self.calls = []
        self.writers_stopped = True
        self.observed = dict(exit_code=0, root_process_id=22, root_process_started_at_utc_ticks=1024)
        self.operations = [dict(operation_id=MANUAL_FLY_OPERATION, resource_release_id="known-owner",
            observation=dict(exit_confirmed=True, returncode=0, process_id=22,
                             process_started_at_utc_ticks=1024))]

    def native_work_directory(self):
        return self.work

    def run_process(self, operation, **options):
        self.calls.append((operation, options))
        return {"observation": self.observed}


class GuiPrivateFlyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name).resolve()
        solver = self.work / "simion"
        solver.mkdir()
        self.iob = solver / "processor.iob"
        self.iob.write_bytes(b"synthetic IOB")
        self.control = solver / "processor.lua"
        self.control.write_bytes(b"synthetic immutable control")
        self.owner = InertOwner(self.work)

    def launch(self, *, workbench=None, records=None):
        return run_private_manual_fly(self.owner, executable=self.work / "simion.exe",
            workbench=self.iob if workbench is None else workbench, limits={"test": True},
            immutable_records=[file_record(self.control)] if records is None else records)

    def test_normal_window_request_only_opens_the_owned_model(self):
        self.assertIs(self.launch(), self.owner.operations[0])
        operation, request = self.owner.calls[0]
        self.assertEqual(operation, MANUAL_FLY_OPERATION)
        self.assertEqual(request["arguments"], [str(self.iob)])
        self.assertEqual(request["window_style"], "Normal")
        self.assertTrue(request["run_in_native_work"])
        self.assertEqual(request["immutable_input_records"], (file_record(self.control),))

    def test_sibling_workbench_and_mutable_guard_rejected_before_launch(self):
        other = self.work / "processor.iob"
        other.write_bytes(b"a different model")
        with self.assertRaisesRegex(ValueError, "exactly its same-Store private workbench"):
            self.launch(workbench=other)
        with self.assertRaisesRegex(ValueError, "not its mutable IOB/PA0"):
            self.launch(records=[file_record(self.iob)])
        self.assertEqual(self.owner.calls, [])

    def test_still_running_or_unobserved_process_never_supplies_stop(self):
        self.owner.writers_stopped = False
        with self.assertRaisesRegex(ValueError, "stopped writer identity"):
            self.launch()
        self.owner.writers_stopped = True
        self.owner.observed = {}
        with self.assertRaisesRegex(ValueError, "stopped writer identity"):
            self.launch()

    def test_forged_birth_and_duplicate_operation_are_not_stop_evidence(self):
        self.owner.observed["root_process_started_at_utc_ticks"] += 1
        with self.assertRaisesRegex(ValueError, "stopped writer identity"):
            self.launch()
        self.owner.observed["root_process_started_at_utc_ticks"] -= 1
        self.owner.operations.append(self.owner.operations[0])
        with self.assertRaisesRegex(ValueError, "stopped writer identity"):
            self.launch()
