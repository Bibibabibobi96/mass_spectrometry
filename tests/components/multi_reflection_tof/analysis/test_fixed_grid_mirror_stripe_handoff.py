from __future__ import annotations

import hashlib
import json
import pickle
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import FrozenInstanceError, asdict, fields, replace
from pathlib import Path
from typing import Any

from msplatform.components.multi_reflection_tof.fixed_grid_mirror_stripe_handoff import (
    load_fixed_grid_mirror_point,
)
from msplatform.components.multi_reflection_tof.mirror_family_receipt import (
    FixedHardwareMirrorPoint,
)
from msplatform.components.multi_reflection_tof.mirror_l0 import MirrorL0Design
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.drift_phase_contract import (
    resolve_drift_phase_contract,
)
from msplatform.components.multi_reflection_tof.mirror_geometry_parameters import recorded_mirror_model_kind
from msplatform.io.manifest_records import record_path


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
REPOSITORY = PROJECT.parents[3]
R130_MANIFEST = (
    REPOSITORY.parent
    / "artifacts"
    / "projects"
    / "multi_reflection_tof"
    / "runs"
    / "20260917_223000__sim__simion__mrtof-measured-chord-root-fixed-grid-r130"
    / "run_manifest.json"
)
DOWNSTREAM_CONTRACT = (
    REPOSITORY.parent
    / "artifacts"
    / "projects"
    / "multi_reflection_tof"
    / "runs"
    / "20260917_211500__analysis__python__dual-stripe-fixed-mirror-variable-slow-energy-r3"
    / "inputs"
    / "simion_candidate_two_zone.json"
)
DOWNSTREAM_MANIFEST = DOWNSTREAM_CONTRACT.parents[1] / "run_manifest.json"
CURRENT_CONTRACT = PROJECT / "config/mr_physical_model_v2.json"


class FixedHardwareMirrorPointContractTests(unittest.TestCase):
    def test_exact_k_provenance_declares_current_retention_closure(self) -> None:
        runner = PROJECT.parents[3] / "src/msplatform/applications/resources/mirror_exact_k_operating_point_action.ps1"
        script = r"""
param($Source)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[Management.Automation.Language.Parser]::ParseFile($Source,[ref]$null,[ref]$null)
$node=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left-is[Management.Automation.Language.VariableExpressionAst]-and$n.Left.VariablePath.UserPath-eq'sourcePaths'},$true)
if(-not$node){throw 'Exact-K provenance source table is absent'}
$paths=Invoke-Expression $node.Right.Extent.Text
ConvertTo-Json -InputObject @($paths) -Compress
"""
        with tempfile.TemporaryDirectory() as script_directory:
            selector_script = Path(script_directory) / "select.ps1"
            selector_script.write_text(script, encoding="utf-8")
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(selector_script), str(runner)],
                                    cwd=PROJECT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        selected = [value.replace("\\", "/") for value in json.loads(result.stdout)]
        required = {
            "src/msplatform/__init__.py", "src/msplatform/io/__init__.py",
            "src/msplatform/execution/__init__.py", "src/msplatform/io/file_identity.py",
            "src/msplatform/io/manifest_records.py", "src/msplatform/execution/retention.py",
            "src/msplatform/execution/artifact_retention.py", "src/msplatform/execution/manifest_publication.py",
            "src/msplatform/execution/context.py",
            "src/msplatform/execution/recovery.py",
            "src/msplatform/contracts/__init__.py",
            "src/msplatform/contracts/machine_contracts.py",
            "src/msplatform/execution/recorded_file_removal.py", "src/msplatform/execution/file_lock.py",
            "src/msplatform/execution/terminal_publication.py", "src/msplatform/contracts/artifact_naming.py",
            "src/msplatform/execution/resources/__init__.py",
            "src/msplatform/execution/resources/artifact_retention.json",
        }
        self.assertTrue(required <= set(selected), sorted(required - set(selected)))
        self.assertEqual(len(selected), len(set(selected)))
        self.assertNotIn("src/msplatform/execution/artifact_naming.py", selected)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for relative in selected:
                if relative.startswith("src/"):
                    target = root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(REPOSITORY / relative, target)
            code = """import pathlib,sys
sys.path.insert(0,sys.argv[1])
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.retention import verify_record, POLICY_PATH
assert validate_run_id("20261204_120000__analysis__python__oa-midgrid__detail__r01")["retry"] == "01"
assert POLICY_PATH.is_relative_to(pathlib.Path(sys.argv[1]))
for name,module in tuple(sys.modules.items()):
    if name=='msplatform' or name.startswith('msplatform.'):
        assert pathlib.Path(module.__file__).is_relative_to(pathlib.Path(sys.argv[1]))
print('EXACT_K_RETENTION_PROVENANCE=PASS')
"""
            arguments = [sys.executable, "-I", "-B", "-c", code, str(root / "src")]
            positive = subprocess.run(arguments, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(positive.returncode, 0, positive.stdout + positive.stderr)
            self.assertIn("EXACT_K_RETENTION_PROVENANCE=PASS", positive.stdout)
            (root / "src/msplatform/execution/resources/artifact_retention.json").unlink()
            negative = subprocess.run(arguments, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertNotEqual(negative.returncode, 0)
            self.assertIn("artifact_retention.json", negative.stderr)

    def test_exact_k_and_seed_import_detached_without_fixed_grid_loader(self) -> None:
        from msplatform.components.multi_reflection_tof import mirror_exact_k
        from msplatform.applications import mr_stripe_seed as dual_stripe_operating_seed

        self.assertTrue(mirror_exact_k.__file__)
        self.assertTrue(dual_stripe_operating_seed.__file__)
        with tempfile.TemporaryDirectory() as directory:
            detached = Path(directory)
            # Copy the currently imported dependencies, excluding the optional
            # fixed-grid reader. This tests import scope, not source-list completeness.
            for module in tuple(sys.modules.values()):
                path = getattr(module, "__file__", None)
                if not path:
                    continue
                source = Path(path).resolve()
                if source.suffix != ".py" or not source.is_relative_to(REPOSITORY):
                    continue
                if source.name == "fixed_grid_mirror_stripe_handoff.py":
                    continue
                target = detached / source.relative_to(REPOSITORY)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
            from msplatform.execution.inputs import enumerate_python_sources

            for relative in enumerate_python_sources(
                REPOSITORY, package_roots=("src/msplatform",), provider_root="src/msplatform",
                resource_suffixes=(".schema.json",),
            ):
                target = detached / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPOSITORY / relative, target)
            retention_policy = "src/msplatform/execution/resources/artifact_retention.json"
            policy_target = detached / retention_policy
            policy_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPOSITORY / retention_policy, policy_target)
            code = r"""
import importlib
from pathlib import Path
import sys
sys.path[:0] = [sys.argv[1], str(Path(sys.argv[1]) / 'src')]
for name in ('msplatform.components.multi_reflection_tof.mirror_exact_k', 'msplatform.applications.mr_exact_k', 'msplatform.applications.mr_stripe_seed'):
    module = importlib.import_module(name)
    assert Path(module.__file__).is_relative_to(Path(sys.argv[1]))
assert 'msplatform.components.multi_reflection_tof.fixed_grid_mirror_stripe_handoff' not in sys.modules
core = importlib.import_module('msplatform.contracts.particle_physics')
assert Path(core.__file__).is_relative_to(Path(sys.argv[1]) / 'src')
for name, module in tuple(sys.modules.items()):
    if name == 'msplatform' or name.startswith('msplatform.'):
        assert Path(module.__file__).is_relative_to(Path(sys.argv[1]) / 'src')
print('detached exact-K and seed import passed')
"""
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(detached)], cwd=detached,
                capture_output=True, text=True, encoding="utf-8", check=False, timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mirror_point_preserves_constructor_values_and_worker_roundtrip(self) -> None:
        from msplatform.applications import mr_stripe_seed as seed

        design = MirrorL0Design(1.5, (0., 2., 4., 6., 8.), (0., -1., -2., 3., 7.), 9., 7.)
        values = (design, (4.25, 5., 5.75), 5., 6.125, 13.696,
                  {"mirror": {"identity": "fixture"}, "limits_v": [-2., 7.]})
        point = FixedHardwareMirrorPoint(*values)
        self.assertIs(seed.science.FixedHardwareMirrorPoint, FixedHardwareMirrorPoint)
        self.assertEqual([field.name for field in fields(point)], [
            "design", "energy_points_v", "nominal_energy_per_charge_v",
            "nominal_reduced_period_mm_per_sqrt_v", "nominal_axial_width_w_mm", "contract",
        ])
        expected = dict(zip((field.name for field in fields(point)), values, strict=True))
        expected["design"] = asdict(design)
        self.assertEqual(asdict(point), expected)
        self.assertEqual(pickle.loads(pickle.dumps(point)), point)
        self.assertEqual(replace(point, nominal_energy_per_charge_v=5.25).nominal_energy_per_charge_v, 5.25)
        with self.assertRaises(FrozenInstanceError):
            point.nominal_energy_per_charge_v = 5.25

    def test_handoff_and_point_load_in_new_process_without_seed(self) -> None:
        code = r"""
import importlib
import importlib.abc
import json
import pickle
import sys
prefix = 'msplatform.components.multi_reflection_tof.'
class RejectSeed(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == prefix + 'stripe_operating_seed':
            raise AssertionError('mirror input must not import the Stripe solver')
sys.meta_path.insert(0, RejectSeed())
owner = importlib.import_module(prefix + 'mirror_family_receipt')
handoff = importlib.import_module(prefix + 'fixed_grid_mirror_stripe_handoff')
point = owner.FixedHardwareMirrorPoint(None, (1., 2., 3.), 2., 4., 5., {})
assert pickle.loads(pickle.dumps(point)) == point
assert handoff.FixedHardwareMirrorPoint is owner.FixedHardwareMirrorPoint
print(json.dumps({'owner': type(point).__module__, 'seed_loaded': prefix + 'stripe_operating_seed' in sys.modules}))
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", code], cwd=REPOSITORY,
            capture_output=True, text=True, encoding="utf-8", check=False, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "owner": "msplatform.components.multi_reflection_tof.mirror_family_receipt",
            "seed_loaded": False,
        })


@unittest.skipUnless(
    all(path.is_file() for path in (R130_MANIFEST, DOWNSTREAM_CONTRACT, DOWNSTREAM_MANIFEST)),
    "r130 frozen evidence or its bound downstream author record is unavailable",
)
class FixedGridMirrorStripeHandoffTests(unittest.TestCase):
    """Mutate one r130 output at a time while retaining manifest integrity."""

    def _recorded_point(self, manifest: Path):
        source = json.loads(DOWNSTREAM_MANIFEST.read_text(encoding="utf-8-sig"))
        self.assertEqual((source["project"], source["status"]), ("multi_reflection_tof", "success"))
        inputs = source["inputs"]
        records = inputs.values() if isinstance(inputs, dict) else inputs
        matching = [record for record in records if isinstance(record, dict) and "path" in record
                    and record_path(record, base_dir=DOWNSTREAM_MANIFEST.parent) == DOWNSTREAM_CONTRACT.resolve()]
        self.assertEqual(len(matching), 1)
        record = {**matching[0], "path": str(DOWNSTREAM_CONTRACT.resolve())}
        return load_fixed_grid_mirror_point(manifest, DOWNSTREAM_CONTRACT, downstream_record=record)

    def _current_downstream_variant(self):
        archived = json.loads(DOWNSTREAM_CONTRACT.read_text(encoding="utf-8-sig"))
        current = json.loads(CURRENT_CONTRACT.read_text(encoding="utf-8"))
        for field in ("schema_version", "role", "status"):
            archived[field] = current[field]
        self.assertEqual(recorded_mirror_model_kind(archived["mirror"]["model"]), current["mirror"]["model"])
        archived["mirror"]["model"] = current["mirror"]["model"]
        return archived

    def _manifest_with_output_mutation(
        self,
        temporary: Path,
        output_name: str,
        mutate: Callable[[dict[str, Any]], None],
    ) -> Path:
        manifest = json.loads(R130_MANIFEST.read_text(encoding="utf-8-sig"))
        record = next(
            item for item in manifest["outputs"]
            if Path(item["path"]).name == output_name
        )
        payload = json.loads(Path(record["path"]).read_text(encoding="utf-8-sig"))
        mutate(payload)
        altered = temporary / output_name
        altered.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        contents = altered.read_bytes()
        record.update({
            "path": str(altered.resolve()),
            "exists": True,
            "bytes": len(contents),
            "sha256": hashlib.sha256(contents).hexdigest().upper(),
        })
        local_manifest = temporary / "run_manifest.json"
        local_manifest.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return local_manifest

    def test_only_consumed_evidence_requires_integrity(self) -> None:
        from unittest import mock
        from msplatform.components.multi_reflection_tof import fixed_grid_mirror_stripe_handoff as module
        with tempfile.TemporaryDirectory() as directory:
            manifest = json.loads(R130_MANIFEST.read_text(encoding="utf-8-sig"))
            consumed = {"fixed_grid_voltage_point.json", "mirror_real_field_period_comparison.json",
                        "native_transverse_l1.json", "native_transverse_l1_probe_contract.json"}
            for record in manifest["outputs"]:
                if Path(record["path"]).name not in consumed:
                    record["sha256"] = "0" * 64
            local = Path(directory) / "run_manifest.json"
            local.write_text(json.dumps(manifest), encoding="utf-8")
            with mock.patch.object(module, "verify_record", wraps=module.verify_record) as verify:
                point = self._recorded_point(local)
                self.assertEqual(verify.call_count, 6)
            self.assertEqual(point, self._recorded_point(R130_MANIFEST))

    def test_each_consumed_record_rejects_missing_tampered_or_replaced_file(self) -> None:
        consumed = {"fixed_grid_voltage_point.json", "mirror_real_field_period_comparison.json",
                    "native_transverse_l1.json", "native_transverse_l1_probe_contract.json"}
        for name in ("run_config.json", *sorted(consumed)):
            for change in ("missing", "tampered", "replacement"):
                with self.subTest(name=name, change=change), tempfile.TemporaryDirectory() as directory:
                    manifest = json.loads(R130_MANIFEST.read_text(encoding="utf-8-sig"))
                    record = manifest["run_config"] if name == "run_config.json" else next(
                        r for r in manifest["outputs"] if Path(r["path"]).name == name)
                    target = Path(directory) / name
                    if change != "missing":
                        payload = Path(record["path"]).read_bytes()
                        target.write_bytes(payload + b" " if change == "tampered" else b"{}")
                    record["path"] = str(target)
                    local = Path(directory) / "run_manifest.json"
                    local.write_text(json.dumps(manifest), encoding="utf-8")
                    with self.assertRaisesRegex(ModelContractError, "integrity failed"):
                        self._recorded_point(local)

    def test_changed_downstream_contract_requires_intact_frozen_source(self) -> None:
        for change in ("missing", "tampered"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                manifest = json.loads(R130_MANIFEST.read_text(encoding="utf-8-sig"))
                config = root / "run_config.json"
                payload = Path(manifest["run_config"]["path"]).read_bytes()
                config.write_bytes(payload)
                manifest["run_config"].update(path=str(config), bytes=len(payload),
                    sha256=hashlib.sha256(payload).hexdigest().upper())
                if change == "tampered":
                    source = root / "inputs" / "simion_candidate_two_zone.json"
                    source.parent.mkdir()
                    source.write_bytes(b"{}")
                local = root / "run_manifest.json"
                local.write_text(json.dumps(manifest), encoding="utf-8")
                with self.assertRaisesRegex(ModelContractError, "changes more than"):
                    load_fixed_grid_mirror_point(local, CURRENT_CONTRACT)

    def test_r130_style_evidence_yields_native_real_field_period(self) -> None:
        point = self._recorded_point(R130_MANIFEST)
        self.assertEqual(len(point.energy_points_v), 3)
        self.assertAlmostEqual(point.energy_points_v[1], 4372.010347796, places=9)
        self.assertGreater(point.nominal_reduced_period_mm_per_sqrt_v, 0.0)
        self.assertGreater(point.nominal_axial_width_w_mm, 0.0)

    def test_slow_energy_policy_compatibility_does_not_allow_numeric_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            altered = self._current_downstream_variant()
            altered["prism_transport"]["energy_partition"]["drift_kinetic_energy_ev"] = 4.9
            contract = Path(temporary) / "contract.json"
            contract.write_text(json.dumps(altered, indent=2) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "changes more than"):
                load_fixed_grid_mirror_point(R130_MANIFEST, contract)

    def test_target_k_is_a_downstream_stripe_condition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            altered = self._current_downstream_variant()
            altered["nominal"]["target_drift_period_ratio"] = 25.5
            contract = Path(temporary) / "contract.json"
            contract.write_text(json.dumps(altered, indent=2) + "\n", encoding="utf-8")
            point = load_fixed_grid_mirror_point(R130_MANIFEST, contract)
            self.assertEqual(point.contract["nominal"]["target_drift_period_ratio"], 25.5)
            phase = resolve_drift_phase_contract(point.contract)
            self.assertEqual(phase.target_half_oscillation_count, 51)
            self.assertEqual(phase.return_mirror_side, -1)

    def test_prism_shield_design_is_checked_by_assembled_transport_not_mirror_seed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            altered = self._current_downstream_variant()
            altered["prisms"]["ground_shields"][1]["cross_aperture"]["stripe_side_wall_y_mm"] = 0.75
            contract = Path(temporary) / "contract.json"
            contract.write_text(json.dumps(altered, indent=2) + "\n", encoding="utf-8")
            point = load_fixed_grid_mirror_point(R130_MANIFEST, contract)
            self.assertEqual(
                point.contract["prisms"]["ground_shields"][1]["cross_aperture"]["stripe_side_wall_y_mm"],
                0.75,
            )

    def test_selected_center_energy_nodes_must_match_contract_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = self._manifest_with_output_mutation(
                Path(temporary), "mirror_real_field_period_comparison.json",
                lambda payload: payload["energy_centers_ev"].__setitem__(1, payload["energy_centers_ev"][1] + 1.0),
            )
            with self.assertRaisesRegex(ModelContractError, "energy nodes differ"):
                self._recorded_point(manifest)

    def test_d_voltage_must_remain_in_selected_center_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = self._manifest_with_output_mutation(
                Path(temporary), "fixed_grid_voltage_point.json",
                lambda payload: payload["mirror_voltages_v"].__setitem__(3, 5000.0),
            )
            with self.assertRaisesRegex(ModelContractError, "voltages violate envelope"):
                self._recorded_point(manifest)

    def test_period_slope_gate_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = self._manifest_with_output_mutation(
                Path(temporary), "mirror_real_field_period_comparison.json",
                lambda payload: payload["simion_normalized_period_slopes_per_v"].__setitem__(0, 1.0e-3),
            )
            with self.assertRaisesRegex(ModelContractError, "period slopes fail"):
                self._recorded_point(manifest)

    def test_native_gamma_gate_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            manifest = self._manifest_with_output_mutation(
                Path(temporary), "native_transverse_l1.json",
                lambda payload: payload["directions"]["1"].__setitem__("gamma_degrees", 90.02),
            )
            with self.assertRaisesRegex(ModelContractError, "gamma physical gate fails"):
                self._recorded_point(manifest)

    def test_current_consumer_numerics_preserve_frozen_mirror_initializer(self) -> None:
        original = self._recorded_point(R130_MANIFEST)
        current = load_fixed_grid_mirror_point(R130_MANIFEST, CURRENT_CONTRACT)
        self.assertEqual(current.design, original.design)
        self.assertEqual(current.energy_points_v, original.energy_points_v)
        self.assertEqual(current.nominal_reduced_period_mm_per_sqrt_v,
                         original.nominal_reduced_period_mm_per_sqrt_v)

    def test_each_downstream_numeric_update_preserves_mirror_period(self) -> None:
        original = self._recorded_point(R130_MANIFEST)
        current = json.loads(CURRENT_CONTRACT.read_text(encoding="utf-8-sig"))
        for name in ("step", "quantum", "assembled_field", "statistics"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                altered = self._current_downstream_variant()
                if name == "step":
                    altered["simion"]["trajectory_profiles"]["center_screening"]["maximum_step_us"] = 0.004
                elif name == "statistics":
                    altered["peak_analysis"] = current["peak_analysis"]
                else:
                    key = "grid_generation" if name == "quantum" else "native_static_field"
                    altered["simion"]["numerical_profiles"][key] = current["simion"]["numerical_profiles"][key]
                contract = Path(temporary) / "contract.json"
                contract.write_text(json.dumps(altered, indent=2) + "\n", encoding="utf-8")
                point = load_fixed_grid_mirror_point(R130_MANIFEST, contract)
                self.assertEqual(point.design, original.design)
                self.assertEqual(point.nominal_reduced_period_mm_per_sqrt_v,
                                 original.nominal_reduced_period_mm_per_sqrt_v)

    def test_current_consumer_changes_do_not_allow_mirror_geometry_change(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            altered = json.loads(CURRENT_CONTRACT.read_text(encoding="utf-8-sig"))
            altered["mirror"]["theory_requirements"]["berdnikov_transverse_half_gap_mm"] += 0.01
            contract = Path(temporary) / "contract.json"
            contract.write_text(json.dumps(altered, indent=2) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(ModelContractError, "changes more than"):
                load_fixed_grid_mirror_point(R130_MANIFEST, contract)


if __name__ == "__main__":
    unittest.main()
