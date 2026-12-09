from contextlib import contextmanager
import unittest

from msplatform.applications.mr_operating_point import Design, Step, Workpoint, solve_operating_point


class RecordedCalculations:
    def __init__(self):
        self.runs = {}
        self.held = set()
        self.calls = []
        self.interrupt_at = None
        self.wrong_role_at = None

    def _record(self, step, design, previous=None):
        if previous is not None and previous.run not in self.held:
            raise AssertionError("prior output lost its Store claim")
        self.calls.append(step)
        if step is self.interrupt_at:
            raise RuntimeError("operator stopped")
        published_step = Step.OA_FOCUS if step is self.wrong_role_at else step
        identity = f"{design.assembly}/{step.value}/{len(self.calls)}"
        self.runs[identity] = Workpoint(identity, design, published_step, previous.run if previous else None)
        return identity

    @contextmanager
    def hold_workpoint(self, run_id):
        point = self.runs[run_id]
        self.held.add(run_id)
        try:
            yield point
        finally:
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
        return solve_operating_point(design or self.design, self.calculations,
                                     self.calculations.hold_workpoint, resume=resume)

    def test_from_start_each_step_supplies_its_direct_successor(self):
        end = self.solve()
        self.assertEqual(self.calculations.calls, list(Step))
        history = []
        while end:
            history.append(end.step)
            end = self.calculations.runs.get(end.previous_run)
        self.assertEqual(history, list(reversed(Step)))
        self.assertEqual(self.calculations.held, set())

    def test_resume_after_interruption_runs_only_missing_steps(self):
        self.calculations.interrupt_at = Step.SECOND_PRISM
        with self.assertRaisesRegex(RuntimeError, "operator stopped"):
            self.solve()
        self.assertEqual(self.calculations.held, set())
        retained = list(self.calculations.runs)
        self.assertEqual([self.calculations.runs[k].step for k in retained], list(Step)[:4])
        self.calculations.interrupt_at = None
        self.calculations.calls.clear()
        end = self.solve(resume=retained[-1])
        self.assertEqual(self.calculations.calls, list(Step)[4:])
        self.assertEqual(end.step, Step.DETECTOR_FOCUS)
        self.calculations.calls.clear()
        self.assertEqual(self.solve(resume=end.run), end)
        self.assertEqual(self.calculations.calls, [])

    def test_other_geometry_or_conditions_cannot_reuse_old_run(self):
        a = self.solve()
        for changed in (Design("resolved-assembly-b", "physics-a"), Design("resolved-assembly-a", "physics-b")):
            with self.subTest(changed=changed):
                self.calculations.calls.clear()
                with self.assertRaisesRegex(ValueError, "different design"):
                    self.solve(design=changed, resume=a.run)
                self.assertEqual(self.calculations.calls, [])
                self.assertEqual(self.solve(design=changed).design, changed)
                self.assertEqual(self.calculations.calls, list(Step))

    def test_an_output_with_wrong_role_cannot_start_the_next_stage(self):
        self.calculations.wrong_role_at = Step.MIRROR
        with self.assertRaisesRegex(ValueError, "mirror did not publish"):
            self.solve()
        self.assertEqual(self.calculations.calls, [Step.OA_FOCUS, Step.MIRROR])
