"""The SIMION Program quality contract and its native source identity."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from msplatform.adapters.simion import trajectory_quality


class TrajectoryQualityTests(unittest.TestCase):
    def test_exact_program_range_and_retired_symbol(self):
        from msplatform.adapters.simion import tracing_program

        self.assertFalse(hasattr(tracing_program, 'validate_program_trajectory_quality'))
        for value in (-500, 0, 500):
            self.assertEqual(trajectory_quality.validate_program_trajectory_quality(value), value)
        message = 'SIMION Program trajectory_quality must be an integer within -500..500'
        for value in (-501, 501, True, 0.0, '0'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, message):
                trajectory_quality.validate_program_trajectory_quality(value)

    def test_tracing_reuse_identity_binds_quality_source(self):
        from msplatform.applications.tracing_recovery import tracing_applicability
        from tests.contracts.test_simion_tracing_execution import TracingExecutionPlanTests

        case = TracingExecutionPlanTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        plan = case.plan(unit_size=27)
        before = tracing_applicability(plan)
        original = Path.read_bytes
        quality_source = Path(trajectory_quality.__file__).resolve()

        def changed(path):
            value = original(path)
            if path.resolve() == quality_source:
                value += b'\n# different quality code\n'
            return value

        with mock.patch.object(Path, 'read_bytes', new=changed):
            self.assertNotEqual(tracing_applicability(plan), before)

    def test_paired_dispatch_fingerprints_new_quality_leaf(self):
        from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_runtime import ROOT, fixture
        from msplatform.applications import paired_accelerator_pulse

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plan, pa, _ = fixture(root)
            seen = []
            original = paired_accelerator_pulse.file_record

            def capture(path, *args, **kwargs):
                seen.append(Path(path).resolve())
                return original(path, *args, **kwargs)

            with mock.patch.object(paired_accelerator_pulse, 'file_record', side_effect=capture):
                paired_accelerator_pulse.prepare_dispatch_request(root, plan, ROOT, pa)
            self.assertIn(Path(trajectory_quality.__file__).resolve(), seen)
