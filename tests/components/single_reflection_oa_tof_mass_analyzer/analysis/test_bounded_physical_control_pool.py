"""Tests for the bounded physical-control pool."""

from __future__ import annotations

import copy
import unittest

from pathlib import Path
from msplatform.assembly.models.oa_tof.physical_control import (
    BoundedControlPoolRequest,
    BoundedControlProposal,
    derive_bounded_control_pool,
)
from msplatform.applications.oa_three_zone_design import compile_working_point_design


def current_design():
    path = (
        Path(__file__).resolve().parents[4]
        / "src/msplatform/components/single_reflection_oa_tof/config/experiments/three_zone_working_point.json"
    )
    return compile_working_point_design(path)


def _file() -> dict[str, object]:
    return {"path": "evidence.json", "bytes": 1, "sha256": "A" * 64}


def _retired_design() -> dict[str, object]:
    return {
        "schema_version": 2,
        "role": "oa_tof_three_zone_resolved_design",
        "project_id": "single_reflection_oa_tof_mass_analyzer",
        "scientific_qualification": "not_granted",
        "derivation_method": "T5_FROZEN_PRIMARY_AND_BRANCH_V2",
        "campaign": {"campaign_id": "three_zone_solver_free_funnel_v2", "file": _file()},
        "t5_evidence": {
            "stage_id": "T5",
            "status": "success",
            "conclusion": "PRIMARY_THEORY_ONLY_SUPPORTED",
            "plan_sha256": "B" * 64,
            "receipt": _file(),
            "report": _file(),
            "frozen_primary_row_id": "frozen_primary",
            "frozen_branch_root": {
                "policy": "scaled_parameter_distance_unique_nearest",
                "reference_fixture_id": "anchor",
                "accepted_index": 0,
                "cluster_index": 0,
                "coordinates": [0.0, 0.0, 0.0],
                "distance_to_branch_reference": 0.0,
                "inner": {"eta": 0.5, "u_r1_v": 1600.0, "f_r2_v_per_mm": 10.0},
            },
        },
        "source_identity": {
            "authority": "campaign.frozen_source",
            "campaign_id": "three_zone_solver_free_funnel_v2",
            "campaign_sha256": "C" * 64,
            "frozen_source": {
                "mass_to_charge_th": 524.0,
                "charge_sign": 1,
                "center_x_mm": 1.5,
                "center_velocity_m_per_s": 1000.0,
                "velocity_slope_m_per_s_per_mm": 1.0,
                "nominal_energy_per_charge_v": 2000.0,
            },
        },
        "identities": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "geometry_id": "three_zone_focus_origin_planes_v1",
            "field_id": "three_zone_piecewise_uniform_ideal_field_v1",
        },
        "accelerator_topology": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "planes_global_z_mm": {"repeller": -30.0, "intermediate1": -20.0, "intermediate2": -10.0, "exit": 0.0},
            "potentials_v": {"repeller": 3000.0, "intermediate1": 2000.0, "intermediate2": 1000.0, "exit": 0.0},
        },
        "accelerator_physics": {
            "lengths_mm": {"d1": 10.0, "d2": 10.0, "d3": 10.0},
            "fields_v_per_mm": {"e1": 100.0, "e2": 100.0, "e3": 100.0},
            "focus_drift_after_exit_mm": 0.0,
        },
        "reflectron": {"u_r1_v": 1600.0, "f_r2_v_per_mm": 10.0},
        "claim_limit": "Candidate-only input.",
    }


def _request() -> BoundedControlPoolRequest:
    zero_v = {"repeller": 0.0, "intermediate1": 0.0, "intermediate2": 0.0, "exit": 0.0}
    zero_p = {"intermediate2": 0.0, "exit": 0.0}
    zero_r = {"u_r1_v": 0.0, "f_r2_v_per_mm": 0.0}
    return BoundedControlPoolRequest(
        request_id="source_three_zone_control_pilot",
        pool_id="source_three_zone_control_pool",
        adjustable_electrodes=("intermediate1", "intermediate2"),
        voltage_abs_bounds_v={"repeller": 0.0, "intermediate1": 50.0, "intermediate2": 50.0, "exit": 0.0},
        plane_abs_bounds_mm={"intermediate2": 1.0, "exit": 1.0},
        reflectron_abs_bounds={"u_r1_v": 20.0, "f_r2_v_per_mm": 1.0},
        proposals=(
            BoundedControlProposal("baseline", zero_v, zero_p, zero_r),
            BoundedControlProposal(
                "shape_a",
                {"repeller": 0.0, "intermediate1": 20.0, "intermediate2": -10.0, "exit": 0.0},
                {"intermediate2": 0.5, "exit": 0.0},
                {"u_r1_v": 5.0, "f_r2_v_per_mm": 0.1},
            ),
        ),
    )


class BoundedPhysicalControlPoolTests(unittest.TestCase):
    def test_rederives_physics_and_binds_the_common_pool(self) -> None:
        pool = derive_bounded_control_pool(current_design(), _request())
        self.assertEqual(pool["alternative_ids"], ["baseline", "shape_a"])
        baseline, shaped = pool["variants"]
        self.assertEqual(baseline["alternative_id"], "baseline")
        self.assertEqual(len(pool["request_sha256"]), 64)
        self.assertNotIn("derivation_method", shaped)
        self.assertEqual(pool["role"], "oa_bounded_physical_control_pool")
        planes = shaped["accelerator_topology"]["planes_global_z_mm"]
        physics = shaped["accelerator_physics"]
        self.assertAlmostEqual(planes["intermediate2"] - planes["intermediate1"], physics["lengths_mm"]["d2"])
        self.assertAlmostEqual(
            (
                current_design()["accelerator_topology"]["potentials_v"]["intermediate1"]
                + 20.0
                - current_design()["accelerator_topology"]["potentials_v"]["intermediate2"]
                + 10.0
            )
            / physics["lengths_mm"]["d2"],
            physics["fields_v_per_mm"]["e2"],
        )

    def test_rejects_unregistered_or_nonphysical_controls(self) -> None:
        request = _request()
        invalid = copy.deepcopy(request.proposals[1])
        object.__setattr__(
            invalid, "voltage_offset_v", {"repeller": 1.0, "intermediate1": 20.0, "intermediate2": -10.0, "exit": 0.0}
        )
        object.__setattr__(request, "proposals", (request.proposals[0], invalid))
        with self.assertRaisesRegex(ValueError, "fixed electrode"):
            derive_bounded_control_pool(current_design(), request)

        request = _request()
        inverted = copy.deepcopy(request.proposals[1])
        object.__setattr__(
            inverted, "voltage_offset_v", {"repeller": 0.0, "intermediate1": -2000.0, "intermediate2": 0.0, "exit": 0.0}
        )
        object.__setattr__(request, "proposals", (request.proposals[0], inverted))
        with self.assertRaisesRegex(ValueError, "exceeds"):
            derive_bounded_control_pool(current_design(), request)

    def test_retired_active_design_is_refused_without_schema_alias(self):
        old = _retired_design()
        with self.assertRaisesRegex(ValueError, "integer schema_version 3"):
            derive_bounded_control_pool(old, _request())
        forged = {key: value for key, value in old.items() if key != "project_id"}
        forged.update(schema_version=3, owner_kind="assembly", owner_id="instrument_assembly")
        with self.assertRaisesRegex(ValueError, "T5_FROZEN_PRIMARY_AND_BRANCH_V2|t5_evidence"):
            derive_bounded_control_pool(forged, _request())

    def test_order_and_source_are_preserved(self):
        base = current_design()
        before = copy.deepcopy(base)
        request = _request()
        original = derive_bounded_control_pool(base, request)
        self.assertEqual(base, before)
        self.assertEqual(original["variants"][0]["accelerator_topology"], base["accelerator_topology"])
        object.__setattr__(request, "proposals", tuple(reversed(request.proposals)))
        reversed_pool = derive_bounded_control_pool(base, request)
        self.assertEqual(reversed_pool["alternative_ids"], ["shape_a", "baseline"])
        self.assertNotEqual(original["request_sha256"], reversed_pool["request_sha256"])
        self.assertEqual(reversed_pool["base_design_sha256"], original["base_design_sha256"])

    def test_original_nonnegative_focus_drift_rejection_is_preserved(self):
        base = current_design()
        request = _request()
        proposal = copy.deepcopy(request.proposals[1])
        offset = 1.0 - base["accelerator_topology"]["planes_global_z_mm"]["exit"]
        object.__setattr__(proposal, "plane_offset_mm", dict(intermediate2=0.0, exit=offset))
        object.__setattr__(request, "plane_abs_bounds_mm", dict(intermediate2=1.0, exit=offset + 1.0))
        object.__setattr__(request, "proposals", (request.proposals[0], proposal))
        with self.assertRaisesRegex(ValueError, "focus drift"):
            derive_bounded_control_pool(base, request)

    def test_retired_pool_module_cannot_execute(self):
        import subprocess, sys, tempfile
        from pathlib import Path

        from tests.test_support.retirement import module_is_retired

        name = "msplatform.workflows.oa_tof_design.paper1_j2_candidate_pool"
        self.assertTrue(module_is_retired(name))
        with tempfile.TemporaryDirectory() as external:
            result = subprocess.run(
                [sys.executable, "-I", "-c",
                 "import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=[sys.argv[2],'--help']; runpy.run_module(sys.argv[0],run_name='__main__')",
                 str(Path(__file__).resolve().parents[4] / "src"), name],
                cwd=external, capture_output=True, text=True, check=False, timeout=30
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(name, result.stderr)


if __name__ == "__main__":
    unittest.main()
