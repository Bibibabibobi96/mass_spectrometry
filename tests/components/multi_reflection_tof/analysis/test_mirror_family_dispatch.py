"""Software dispatch checks; numeric jobs run inline through an explicit test executor."""
from __future__ import annotations

from contextlib import ExitStack
import json
import unittest
from unittest.mock import patch

from msplatform.applications import mr_mirror_search as dispatch
from msplatform.components.multi_reflection_tof import mirror_family_selection as science
from msplatform.contracts.machine_contracts import CandidateContractError
from pathlib import Path


class InlinePool:
    counts = []

    def __init__(self, *, max_workers):
        self.counts.append(max_workers)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def map(self, function, jobs):
        return map(function, jobs)


class MirrorFamilyDispatchTests(unittest.TestCase):
    def setUp(self):
        InlinePool.counts = []

    def test_l1_count_and_order_keep_cpu_job_and_requested_limits(self):
        for cpu, requested, expected in ((8, 2, 2), (2, 8, 2), (None, 8, 1)):
            with self.subTest(cpu=cpu, requested=requested), patch.object(
                    dispatch.os, "cpu_count", return_value=cpu), patch.object(
                    dispatch, "ProcessPoolExecutor", InlinePool):
                values, count = dispatch.map_l1_family_jobs(lambda x: x * 2, [3, 1, 2], requested)
                self.assertEqual((values, count), ([6, 2, 4], expected))
                self.assertEqual(InlinePool.counts[-1], expected)
        with patch.object(dispatch, "ProcessPoolExecutor") as pool:
            with self.assertRaisesRegex(CandidateContractError, "positive worker count"):
                dispatch.map_l1_family_jobs(lambda x: x, [1], 0)
            pool.assert_not_called()

    def test_worker_failure_propagates_and_component_has_no_pool_fallback(self):
        def failed(_):
            raise RuntimeError("original worker failure")
        with patch.object(dispatch, "ProcessPoolExecutor", InlinePool):
            with self.assertRaisesRegex(RuntimeError, "original worker failure"):
                dispatch.map_l1_family_jobs(failed, [1], 1)
        self.assertFalse(hasattr(science, "ProcessPoolExecutor"))
        with self.assertRaises(TypeError):
            science.screen_l1_family({}, (1., 2., 3.), .001, .00001, 1)
        with patch.object(dispatch, "ProcessPoolExecutor") as pool:
            with self.assertRaisesRegex(CandidateContractError, "accepted L0"):
                science.screen_l1_family({}, (1., 2., 3.), .001, .00001, 1,
                                         map_jobs=dispatch.map_l1_family_jobs)
            pool.assert_not_called()

    def test_both_l1_maps_keep_order_counts_deduplication_and_selection(self):
        # Frozen numeric facts only; this does not admit an author or start a run.
        contract = json.loads((Path(__file__).with_name("fixtures") /
            "mr_physical_model_v1.json").read_text(encoding="utf-8"))
        nominal = str(float(science.derive_operating_energy_envelope(contract).mirror_energy_nodes_v[1]))
        def screen(arguments):
            index = arguments[0]
            return dict(status="l1_screened_stable_not_3d_validated", l0_restart_index=index,
                electrode_voltages_v=[0., -100. - index, 100., 200., 6000.],
                phase_averaged_time_aberration_by_energy_v={nominal: {"Tbar_xx": 1.}},
                maps_by_energy_v={nominal: {"matrix_x_alpha": [[0., 1.], [-1., 0.]]}})
        def root(voltage, aberration):
            return dict(status="gamma_target_intersection_found__probe_and_3d_validation_pending",
                l0_receipt={"electrode_voltages_v": [0., voltage, 100., 200., 6000.]},
                l1_screen={"phase_averaged_time_aberration_by_energy_v": {nominal: {"Tbar_xx": aberration}}})
        seeds = []
        def refine(arguments):
            index = arguments[0]["l0_restart_index"]
            seeds.append(index)
            return root(-110. - index, .5 if index else .25)
        receipt = dict(restart_receipts=[dict(status="l0_voltage_family_member_not_l1_validated") for _ in range(2)],
                       transverse_half_gap_mm=15., period_slope_derivative_step_v=1.,
                       maximum_abs_normalized_period_slope_per_v=1e-7)
        with ExitStack() as stack:
            for owner, name, value in ((dispatch, "ProcessPoolExecutor", InlinePool),
                    (science, "_screen_family_member", screen), (science, "_refine_gamma_family_seed", refine)):
                stack.enter_context(patch.object(owner, name, value))
            stack.enter_context(patch.object(dispatch.os, "cpu_count", return_value=1))
            stack.enter_context(patch.object(science, "select_gamma_continuation_pair",
                side_effect=lambda rows, *args: (rows[0], rows[1])))
            stack.enter_context(patch.object(science, "_design_from_screen", return_value=object()))
            stack.enter_context(patch.object(science, "continue_fixed_e_l0_family_to_gamma", return_value=root(-100., 1.)))
            stack.enter_context(patch.object(science, "_probe_convergence", return_value={"status": "pass"}))
            result = science.select_mapping_family(receipt, contract, map_jobs=dispatch.map_l1_family_jobs)
        self.assertEqual(InlinePool.counts, [1, 1])
        self.assertEqual(seeds, [0, 1])
        self.assertEqual(result["actual_parallel_workers"], 1)
        family = result["gamma_target_root_family"]
        self.assertEqual((family["actual_parallel_workers"], family["distinct_root_count"]), (1, 3))
        self.assertEqual(result["gamma_target_continuation"]["l0_receipt"]["electrode_voltages_v"][1], -110.)
