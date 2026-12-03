"""Contract tests for the Wehnelt electron-gun resolver."""

from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.io import strict_json

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = REPO_ROOT / "src/msplatform/components/transverse_helical_filament_wehnelt_electron_gun"

from msplatform.contracts.particle_physics import (
    ELECTRON_MASS_KG,
    ELECTRON_MASS_U,
    ELEMENTARY_CHARGE_C,
)
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract import (
    ContractError,
    contract_sha256,
    derive_geometry,
    resolve_contract,
    validate_baseline,
    validate_modes,
    write_json,
)


class ResolveContractTests(unittest.TestCase):
    """Preserve the current physics while rejecting ambiguous contracts."""

    def test_json_representation_keeps_component_errors_and_source_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "author.json"
            for payload, fragment in ((b'{"x":1,"x":2}', "duplicate JSON key 'x'"),
                                      (b'{"x":NaN}', "non-finite JSON number NaN"),
                                      (b'[]', "must be an object")):
                path.write_bytes(payload)
                with self.subTest(payload=payload), self.assertRaises(ContractError) as error:
                    strict_json.load_json_object(path, error_type=ContractError)
                self.assertIn(str(path), str(error.exception))
                self.assertIn(fragment, str(error.exception))
            path.write_bytes(b'\xef\xbb\xbf{"value":-2.5}')
            self.assertEqual(strict_json.load_json_object(path, error_type=ContractError), {"value": -2.5})

    def test_canonical_identity_preserves_unicode_order_and_signed_zero(self) -> None:
        value = {"z": [1, -0.0, True, None], "\u952e": "\u03bc"}
        expected = "578AA2C3EADEF1C251ADCBF1CACCA990EB04E733C1B38C46C0F5D3512BB754B9"
        self.assertEqual(contract_sha256(value), expected)
        self.assertEqual(contract_sha256(dict(reversed(list(value.items())))), expected)

    def test_canonical_identity_preserves_native_json_errors(self) -> None:
        circular: dict[str, object] = {}
        circular["self"] = circular
        for index, value in enumerate(({"x": float("nan")}, {"x": float("inf")}, {"x": object()}, circular)):
            with self.subTest(case=index):
                try:
                    json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
                except (TypeError, ValueError) as expected:
                    with self.assertRaises(type(expected)) as actual:
                        contract_sha256(value)
                    self.assertEqual(str(actual.exception), str(expected))

    def test_resolved_source_identity_matches_tracked_contract(self) -> None:
        tracked = strict_json.load_json_object(PROJECT_ROOT / "config" / "resolved_model.json", error_type=ContractError)
        resolved = resolve_contract(self.baseline, self.modes, "build_only_smoke", 1)
        self.assertEqual(resolved, tracked)

    def test_old_electron_mass_unit_is_not_admitted_as_current(self) -> None:
        legacy = copy.deepcopy(self.baseline)
        legacy["particle"]["mass_u"] = 5.485799090441e-4
        with self.assertRaises(ContractError):
            validate_baseline(legacy)

    def test_resolver_runs_with_only_frozen_package_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory)
            shutil.copytree(
                REPO_ROOT / "src" / "msplatform",
                snapshot / "msplatform",
                ignore=shutil.ignore_patterns("__pycache__"),
            )
            for name in ("baseline.json", "numerical_modes.json", "resolved_model.json"):
                destination = snapshot / "config" / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(PROJECT_ROOT / "config" / name, destination)
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract",
                    "--baseline", "config/baseline.json",
                    "--modes", "config/numerical_modes.json",
                    "--mode", "build_only_smoke",
                    "--evidence-particle-count", "1",
                    "--check", "config/resolved_model.json",
                ],
                cwd=snapshot,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=10,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline_path = PROJECT_ROOT / "config" / "baseline.json"
        cls.modes_path = PROJECT_ROOT / "config" / "numerical_modes.json"
        cls.baseline = strict_json.load_json_object(cls.baseline_path, error_type=ContractError)
        cls.modes = strict_json.load_json_object(cls.modes_path, error_type=ContractError)

    def run_resolver_module(
        self, arguments: list[str]
    ) -> subprocess.CompletedProcess[str]:
        """Run the package entry with bounded subprocess behavior."""

        command = [
            sys.executable,
            "-m",
            "msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract",
            *arguments,
        ]
        try:
            return subprocess.run(
                command,
                cwd=REPO_ROOT,
                check=False,
                capture_output=True,
                text=True,
                timeout=10,
            )
        except subprocess.TimeoutExpired as exc:
            self.fail(f"resolver timed out after {exc.timeout}s: {command}")

    def test_current_build_smoke_resolves_with_source_identity(self) -> None:
        resolved = resolve_contract(
            copy.deepcopy(self.baseline),
            copy.deepcopy(self.modes),
            "build_only_smoke",
            1,
        )
        self.assertEqual(resolved["selected_mode_id"], "build_only_smoke")
        self.assertEqual(resolved["numerical"]["execution_mode"], "build_only")
        self.assertNotIn("candidate_evidence_allowed", resolved["numerical"])
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])
        self.assertNotIn("formal_performance_claim_allowed", resolved["physical"]["capability"])
        self.assertEqual(
            resolved["source_identity"]["baseline_sha256"],
            contract_sha256(self.baseline),
        )

    def test_current_physical_values_and_coordinates_are_preserved(self) -> None:
        derived = derive_geometry(self.baseline)
        self.assertEqual(derived["coil_length_mm"], 1.0)
        self.assertEqual(derived["wehnelt_cavity_ceiling_z_mm"], 1.5)
        self.assertEqual(derived["anode_bottom_z_mm"], 14.0)
        self.assertEqual(derived["vacuum_domain_top_z_mm"], 18.0)
        self.assertEqual(self.baseline["electrodes_V"]["wehnelt"], -0.5)
        self.assertEqual(self.baseline["filament"]["temperature_K"], 2700.0)
        self.assertEqual(self.baseline["particle"]["mass_kg"], ELECTRON_MASS_KG)
        self.assertEqual(self.baseline["particle"]["mass_u"], ELECTRON_MASS_U)
        self.assertEqual(self.baseline["particle"]["charge_state"], -1)
        self.assertEqual(
            self.baseline["particle"]["charge_C"], -ELEMENTARY_CHARGE_C
        )
        self.assertIn("usable_final_state_metric", self.baseline)
        self.assertNotIn("collection_metric", self.baseline)

    def test_functional_reference_requires_n100(self) -> None:
        with self.assertRaisesRegex(ContractError, "below the functional minimum"):
            resolve_contract(self.baseline, self.modes, "functional_reference", 99)
        resolved = resolve_contract(
            self.baseline, self.modes, "functional_reference", 100
        )
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])

    def test_particle_emission_and_terminal_assumptions_fail_closed(self) -> None:
        changed = copy.deepcopy(self.baseline)
        changed["particle"]["species_id"] = "positron"
        with self.assertRaisesRegex(ContractError, "species"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["particle"]["mass_kg"] = 9.10938e-31
        with self.assertRaisesRegex(ContractError, "CODATA"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["particle"]["charge_C"] = -1.602176e-19
        with self.assertRaisesRegex(ContractError, "exact authority"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["emission_model"]["beam_current_supported"] = True
        with self.assertRaisesRegex(ContractError, "beam current"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["terminal_outcomes"]["wall_loss_attribution_supported"] = True
        with self.assertRaisesRegex(ContractError, "wall-resolved"):
            validate_baseline(changed)

    def test_unfrozen_seed_cannot_claim_reproducible_sampling(self) -> None:
        changed = copy.deepcopy(self.modes)
        changed["modes"]["functional_reference"]["particle_sampling"][
            "reproducible_particle_realization"
        ] = True
        with self.assertRaisesRegex(ContractError, "not reproducible"):
            validate_modes(changed)

    def test_unknown_mode_and_unknown_key_are_rejected(self) -> None:
        with self.assertRaisesRegex(ContractError, "unknown numerical mode"):
            resolve_contract(self.baseline, self.modes, "quick", 1)
        changed = copy.deepcopy(self.baseline)
        changed["geometry_mm"]["shortcut_radius"] = 1.0
        with self.assertRaisesRegex(ContractError, "keys mismatch"):
            validate_baseline(changed)

    def test_identity_and_coordinate_changes_are_rejected(self) -> None:
        changed = copy.deepcopy(self.baseline)
        changed["project_id"] = "another_project"
        with self.assertRaisesRegex(ContractError, "identity mismatch"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["coordinate_convention"]["beam_axis"] = "+x"
        with self.assertRaisesRegex(ContractError, "coordinate convention"):
            validate_baseline(changed)

    def test_invalid_radial_geometry_and_electrode_order_are_rejected(self) -> None:
        changed = copy.deepcopy(self.baseline)
        changed["geometry_mm"]["wehnelt_aperture_radius"] = 2.0
        with self.assertRaisesRegex(ContractError, "radial geometry"):
            validate_baseline(changed)
        changed = copy.deepcopy(self.baseline)
        changed["electrodes_V"]["wehnelt"] = 1.0
        with self.assertRaisesRegex(ContractError, "electrode ordering"):
            validate_baseline(changed)

    def test_filament_must_fit_inside_cavity(self) -> None:
        changed = copy.deepcopy(self.baseline)
        changed["filament"]["axis_center_z_mm"] = 1.4
        validate_baseline(changed)
        with self.assertRaisesRegex(ContractError, "does not fit"):
            derive_geometry(changed)

    def test_invalid_mesh_and_time_modes_are_rejected(self) -> None:
        changed = copy.deepcopy(self.modes)
        changed["modes"]["build_only_smoke"]["mesh"][
            "filament_surface_hmin_mm"
        ] = 0.04
        with self.assertRaisesRegex(ContractError, "hmin"):
            validate_modes(changed)
        changed = copy.deepcopy(self.modes)
        changed["modes"]["functional_reference"]["particle_time_ns"]["step"] = 41.0
        with self.assertRaisesRegex(ContractError, "step <= end"):
            validate_modes(changed)

    def test_build_smoke_retains_its_analysis_scope(self) -> None:
        resolved = resolve_contract(
            self.baseline, self.modes, "build_only_smoke", 5
        )
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])
        self.assertEqual(resolved["evidence"]["scope"], "build_smoke_only")

    def test_deterministic_round_trip(self) -> None:
        resolved = resolve_contract(
            self.baseline, self.modes, "build_only_smoke", 1
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resolved.json"
            write_json(path, resolved)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), resolved)

    def test_module_entry_checks_tracked_resolved_contract(self) -> None:
        completed = self.run_resolver_module(
            [
                "--baseline",
                str(self.baseline_path),
                "--modes",
                str(self.modes_path),
                "--mode",
                "build_only_smoke",
                "--evidence-particle-count",
                "1",
                "--check",
                str(PROJECT_ROOT / "config" / "resolved_model.json"),
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_module_entry_rejects_stale_resolved_contract(self) -> None:
        stale = resolve_contract(
            self.baseline, self.modes, "build_only_smoke", 1
        )
        stale["derived_geometry_mm"]["anode_bottom_z_mm"] += 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stale.json"
            write_json(path, stale)
            completed = self.run_resolver_module(
                [
                    "--baseline",
                    str(self.baseline_path),
                    "--modes",
                    str(self.modes_path),
                    "--mode",
                    "build_only_smoke",
                    "--evidence-particle-count",
                    "1",
                    "--check",
                    str(path),
                ]
            )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("stale resolved contract", completed.stdout)


if __name__ == "__main__":
    unittest.main()
