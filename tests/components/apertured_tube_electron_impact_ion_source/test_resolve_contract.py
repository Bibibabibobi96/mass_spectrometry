"""Contract tests for the electron-impact ion-source resolver."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.io import strict_json

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = REPO_ROOT / "src/msplatform/components/apertured_tube_electron_impact_ion_source"

from msplatform.components.apertured_tube_electron_impact_ion_source.resolve_contract import (
    ContractError,
    resolve_contract,
    validate_baseline,
    validate_modes,
    write_json,
)


class ResolveContractTests(unittest.TestCase):
    """Reject ambiguous inputs and preserve deterministic resolution."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.baseline_path = PROJECT_ROOT / "config" / "baseline.json"
        cls.modes_path = PROJECT_ROOT / "config" / "numerical_modes.json"
        cls.baseline = strict_json.load_json_object(cls.baseline_path, error_type=ContractError)
        cls.modes = strict_json.load_json_object(cls.modes_path, error_type=ContractError)

    def run_resolver_module(self, arguments: list[str]) -> subprocess.CompletedProcess:
        """Run the package entry with bounded, diagnosable subprocess behavior."""

        command = [
            sys.executable,
            "-m",
            "msplatform.components.apertured_tube_electron_impact_ion_source.resolve_contract",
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
            self.fail(f"resolver entry timed out after {exc.timeout}s: {command}")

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

    def test_current_contract_resolves_for_build_smoke(self) -> None:
        resolved = resolve_contract(
            copy.deepcopy(self.baseline),
            copy.deepcopy(self.modes),
            "build_only_smoke",
            1,
        )
        self.assertEqual(resolved["selected_mode_id"], "build_only_smoke")
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])
        self.assertEqual(resolved["evidence"]["requested_particle_count"], 1)

    def test_current_contract_resolves_for_functional_n100(self) -> None:
        resolved = resolve_contract(
            copy.deepcopy(self.baseline),
            copy.deepcopy(self.modes),
            "functional_reference",
            100,
        )
        self.assertEqual(resolved["numerical"]["execution_mode"], "full")
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])
        self.assertEqual(resolved["evidence"]["minimum_particle_count"], 100)

    def test_unknown_mode_is_rejected(self) -> None:
        with self.assertRaisesRegex(ContractError, "unknown numerical mode"):
            resolve_contract(self.baseline, self.modes, "fast_guess", 100)

    def test_unknown_baseline_key_is_rejected(self) -> None:
        baseline = copy.deepcopy(self.baseline)
        baseline["geometry_mm"]["radius"] = baseline["geometry_mm"].pop(
            "tube_bore_radius"
        )
        with self.assertRaisesRegex(ContractError, "keys mismatch"):
            validate_baseline(baseline)

    def test_identity_mismatch_is_rejected(self) -> None:
        baseline = copy.deepcopy(self.baseline)
        baseline["project_id"] = "another_project"
        with self.assertRaisesRegex(ContractError, "identity mismatch"):
            validate_baseline(baseline)

    def test_aperture_outside_tube_is_rejected(self) -> None:
        baseline = copy.deepcopy(self.baseline)
        baseline["geometry_mm"]["electrode_aperture_radius"] = 5.0
        with self.assertRaisesRegex(ContractError, "inside the tube bore"):
            validate_baseline(baseline)

    def test_heavy_ion_release_is_rejected(self) -> None:
        baseline = copy.deepcopy(self.baseline)
        baseline["ionization"]["release_ionized_particle"] = True
        with self.assertRaisesRegex(ContractError, "heavy-ion release"):
            validate_baseline(baseline)

    def test_nonpositive_density_is_rejected(self) -> None:
        baseline = copy.deepcopy(self.baseline)
        baseline["gas"]["neutral_number_density_per_m3"] = 0.0
        with self.assertRaisesRegex(ContractError, "must be >"):
            validate_baseline(baseline)

    def test_unknown_mode_definition_is_rejected(self) -> None:
        modes = copy.deepcopy(self.modes)
        modes["modes"]["experimental"] = copy.deepcopy(
            modes["modes"]["functional_reference"]
        )
        with self.assertRaisesRegex(ContractError, "fixed and exhaustive"):
            validate_modes(modes)

    def test_time_step_larger_than_end_is_rejected(self) -> None:
        modes = copy.deepcopy(self.modes)
        modes["modes"]["build_only_smoke"]["time_ns"]["step"] = 51.0
        with self.assertRaisesRegex(ContractError, "must not exceed"):
            validate_modes(modes)

    def test_n_below_100_cannot_be_functional_evidence(self) -> None:
        with self.assertRaisesRegex(ContractError, "below the functional minimum"):
            resolve_contract(self.baseline, self.modes, "functional_reference", 99)

    def test_low_n_build_smoke_retains_its_analysis_scope(self) -> None:
        resolved = resolve_contract(
            self.baseline, self.modes, "build_only_smoke", 2
        )
        self.assertNotIn("candidate_evidence_allowed", resolved["evidence"])
        self.assertEqual(resolved["evidence"]["scope"], "build_smoke_only")

    def test_functional_mode_requires_declared_n(self) -> None:
        with self.assertRaisesRegex(ContractError, "requires an evidence particle"):
            resolve_contract(self.baseline, self.modes, "functional_reference", None)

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
                "src/msplatform/components/apertured_tube_electron_impact_ion_source/config/baseline.json",
                "--modes",
                "src/msplatform/components/apertured_tube_electron_impact_ion_source/config/numerical_modes.json",
                "--mode",
                "build_only_smoke",
                "--evidence-particle-count",
                "1",
                "--check",
                "src/msplatform/components/apertured_tube_electron_impact_ion_source/config/resolved_model.json",
            ]
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_module_entry_rejects_unknown_mode(self) -> None:
        completed = self.run_resolver_module(
            [
                "--baseline",
                "src/msplatform/components/apertured_tube_electron_impact_ion_source/config/baseline.json",
                "--modes",
                "src/msplatform/components/apertured_tube_electron_impact_ion_source/config/numerical_modes.json",
                "--mode",
                "unregistered",
            ]
        )
        self.assertEqual(completed.returncode, 2)
        self.assertIn("unknown numerical mode", completed.stdout)


if __name__ == "__main__":
    unittest.main()
