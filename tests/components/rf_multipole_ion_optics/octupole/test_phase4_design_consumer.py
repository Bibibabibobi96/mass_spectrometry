from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

from msplatform.inputs.rf_runtime import resolve_runtime_profile
from msplatform.io.rf_transport_source import read_recorded_rf_source


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
MODE_IDS = (
    "no_acceleration_full_length",
    "segmented_rod_axial_acceleration",
)
N100_TIER_SUFFIXES = (
    "",
    "_n100_spatial_refined",
    "_n100_temporal_refined",
)
HYBRID_RUNTIME_IDS = {
    "no_acceleration_full_length_n100_hybrid_exit025_temporal_coarse",
    "no_acceleration_full_length_n100_hybrid_exit025_temporal_refined",
    "no_acceleration_full_length_n100_hybrid_exit020_spatial_temporal_refined",
}


def load(relative: str) -> dict[str, Any]:
    return json.loads((PROJECT_ROOT / relative).read_text(encoding="utf-8"))


class CurrentRuntimeConsumerTests(unittest.TestCase):
    def test_family_runtime_profiles_resolve_without_free_numerics(self) -> None:
        registry = load("config/runtime_profiles.json")
        expected_ids = {
            f"{mode_id}{suffix}"
            for mode_id in MODE_IDS
            for suffix in N100_TIER_SUFFIXES
        }
        expected_ids |= {f"{mode_id}_n1000" for mode_id in MODE_IDS}
        expected_ids |= HYBRID_RUNTIME_IDS
        self.assertTrue({f"octupole_{name}" for name in expected_ids}.issubset(registry["profiles"]))
        source_identities = set()
        for runtime_id in sorted(expected_ids):
            resolved = resolve_runtime_profile(
                REPO_ROOT,
                "rf_multipole_ion_optics",
                ('octupole_' + runtime_id),
            )
            source_identities.add(
                (
                    resolved["particle_source"]["path"],
                    resolved["particle_source"]["sha256"],
                )
            )
        self.assertEqual(
            source_identities,
            {
                (
                    str(
                        REPO_ROOT
                        / "src/msplatform/components/rf_multipole/config/sources/"
                        "rf_multipole_family_mother_sample_v1_100.parquet"
                    ),
                    "77A3CFE1B1F345F340C7209BA964F5F3D345B3B80CA90F6652FE526765BDAEB1",
                ),
                (
                    str(
                        REPO_ROOT
                        / "src/msplatform/components/rf_multipole/config/sources/"
                        "rf_multipole_family_mother_sample_v1_1000.parquet"
                    ),
                    "090C119F132E50AE9376131D4843735DDAD2EEF5F920D182AA5D5AABE79D4A78",
                ),
            },
        )

    def test_three_tiers_isolate_spatial_then_time_refinement(self) -> None:
        comsol = load("config/comsol_solver_numerics.json")["profiles"]
        simion = load("config/simion_solver_numerics.json")["profiles"]
        self.assertEqual(
            {
                profile["electric_potential_element_order"]
                for profile in comsol.values()
            },
            {"quadratic"},
        )
        self.assertEqual(
            (
                comsol['octupole_baseline_finite_3d']["mesh"][
                    "working_region_maximum_element_size_mm"
                ],
                comsol['octupole_n100_spatial_refined']["mesh"][
                    "working_region_maximum_element_size_mm"
                ],
                comsol['octupole_baseline_finite_3d']["trajectory"]["rf_steps_per_period"],
                comsol['octupole_n100_temporal_refined']["trajectory"][
                    "rf_steps_per_period"
                ],
            ),
            (0.5, 0.35, 80, 160),
        )
        self.assertEqual(
            (
                simion['octupole_baseline_finite_3d']["cell_mm"],
                simion['octupole_n100_spatial_refined']["cell_mm"],
                simion['octupole_baseline_finite_3d']["trajectory"]["rf_steps_per_period"],
                simion['octupole_n100_temporal_refined']["trajectory"][
                    "rf_steps_per_period"
                ],
            ),
            (0.4, 0.3, 40, 80),
        )
        self.assertEqual(
            comsol['octupole_n100_spatial_refined']["mesh"],
            comsol['octupole_n100_temporal_refined']["mesh"],
        )
        self.assertEqual(
            simion['octupole_n100_spatial_refined']["cell_mm"],
            simion['octupole_n100_temporal_refined']["cell_mm"],
        )

    def test_family_n100_is_the_exact_registered_n1000_prefix(self) -> None:
        profiles = load("config/particle_source_profiles.json")["profiles"]
        n100 = profiles['family_mother_sample_v1_n100']
        n1000 = profiles['family_mother_sample_v1_n1000']
        self.assertEqual(
            n100["sha256"],
            "77A3CFE1B1F345F340C7209BA964F5F3D345B3B80CA90F6652FE526765BDAEB1",
        )
        self.assertEqual(
            n1000["sha256"],
            "090C119F132E50AE9376131D4843735DDAD2EEF5F920D182AA5D5AABE79D4A78",
        )
        rows_by_count = {}
        for count, profile, receipt_sha in (
            (100, n100, "F17E9E4F9F93A3464353FD40EB7FDCCCE2AEE474E20D12BE276A18C3D6B08054"),
            (1000, n1000, "50CD24E78E5093CEEEE31A9F73EFA826E8366CEB3432331542BBF969C92764AB"),
        ):
            path = REPO_ROOT / profile["path"]
            receipt_binding = profile["recorded_source_receipt"]
            self.assertEqual(receipt_binding["sha256"], receipt_sha)
            receipt, rows = read_recorded_rf_source(
                path, REPO_ROOT / receipt_binding["path"],
                expected_receipt_sha256=receipt_sha,
            )
            self.assertEqual(profile["canonical_table_format"], "release_state_parquet_v1")
            self.assertEqual(profile["particle_count"], count)
            self.assertEqual(receipt["particle_source"]["path"], path.name)
            for field in ("sha256", "canonical_table_format", "particle_count",
                          "canonical_states_sha256", "ordered_particle_ids_sha256"):
                self.assertEqual(receipt["particle_source"][field], profile[field])
            self.assertEqual(len(rows), count)
            rows_by_count[count] = rows
        self.assertEqual(rows_by_count[100], rows_by_count[1000][:100])

    def test_volume_snapshot_runtime_binds_parquet_and_generator_receipt(self) -> None:
        resolved = resolve_runtime_profile(
            REPO_ROOT,
            "rf_multipole_ion_optics",
            'octupole_no_acceleration_full_length_volume_snapshot_n100',
        )
        source = resolved["particle_source"]
        self.assertEqual(source["profile_id"], "octupole_continuous_axial_volume_snapshot_v1_n100")
        self.assertEqual(Path(source["path"]).suffix, ".parquet")
        self.assertEqual(source["canonical_table_format"], "release_state_parquet_v1")
        self.assertIn("volume_snapshot_receipt", source)
        receipt = source["volume_snapshot_receipt"]
        self.assertTrue(Path(receipt["path"]).is_file())
        self.assertRegex(receipt["sha256"], r"^[A-F0-9]{64}$")





    def test_design_profile_registry_contains_only_typed_modes(self) -> None:
        profiles = [profile for profile in load("config/design_profiles.json")["profiles"]
                    if profile["structural_variant_id"] == "octupole"]
        self.assertEqual(
            {profile["design_profile_id"] for profile in profiles},
            {f"octupole_{name}" for name in MODE_IDS} | {"octupole_grounded_shell_no_acceleration"},
        )
        self.assertEqual({profile["mode_id"] for profile in profiles}, set(MODE_IDS))




if __name__ == "__main__":
    unittest.main()
