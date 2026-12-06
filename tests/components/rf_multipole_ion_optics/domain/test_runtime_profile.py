from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.inputs import rf_runtime as runtime_profile
from msplatform.inputs.rf_runtime import (
    resolve_runtime_profile,
)
from msplatform.contracts.transport_interface import normalize_simion_solver_numerics


REPO_ROOT = Path(__file__).resolve().parents[4]
PROJECT_ID = "rf_multipole_ion_optics"
VARIANTS = ("quadrupole", "hexapole", "octupole")


class RuntimeProfileTests(unittest.TestCase):
    def test_input_resolution_has_no_executable_or_registration_owner(self):
        from importlib.util import find_spec
        from msplatform.inputs import rf_design
        self.assertIsNone(find_spec("msplatform.workflows"))
        self.assertFalse(hasattr(runtime_profile, "main"))
        self.assertFalse(hasattr(runtime_profile, "resolve_execution_binding"))
        self.assertFalse(hasattr(rf_design, "main"))
        self.assertIsNone(find_spec("msplatform.applications.rf_execution_binding"))

    def test_comsol_minimum_size_is_authorized_numeric_and_selected_region_only(self):
        from msplatform.inputs.rf_runtime import _resolve_solver_profile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"numerics.json"
            registry = dict(schema_version=1, role="multipole_comsol_solver_numerics_profiles", project_id="fixture",
                            profiles=dict(inert=dict(mesh=dict(global_auto_level=9, working_region_maximum_element_size_mm=2,
                                                              minimum_element_size_mm=.2))))
            path.write_text(json.dumps(registry), encoding="utf-8")
            self.assertEqual(_resolve_solver_profile(path, "fixture", "comsol", "inert")["values"], registry["profiles"]["inert"])
            for value in (True, 0, -1, 3, float("inf"), float("nan"), ".2"):
                with self.subTest(minimum=value):
                    registry["profiles"]["inert"]["mesh"]["minimum_element_size_mm"] = value
                    path.write_text(json.dumps(registry), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "minimum_element_size_mm"):
                        _resolve_solver_profile(path, "fixture", "comsol", "inert")
            registry["profiles"]["inert"]["mesh"].update(minimum_element_size_mm=.2, strategy="physical_segment_hybrid_swept_tetra_v1")
            path.write_text(json.dumps(registry), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "minimum_element_size_mm"):
                _resolve_solver_profile(path, "fixture", "comsol", "inert")

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_comsol_prepare_consumes_resolved_design_without_resolving_live_profiles(self) -> None:
        runtime = resolve_runtime_profile(REPO_ROOT, PROJECT_ID, "quadrupole_no_acceleration_full_length")
        for key in runtime["design_profile_resolution"]["paths"]:
            runtime["design_profile_resolution"]["paths"][key] = "must-not-read-current-default.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root/"runtime.json"
            snapshot.write_text(json.dumps(runtime))
            script = root/"prepare.ps1"
            script.write_text(r"""param($Repo,$Entry,$Snapshot,$Root)
Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($Entry,[ref]$null,[ref]$null)
$select=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Extent.Text.Contains('Compiled COMSOL runtime identity differs.')},$true)
$inputs=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Extent.Text.Contains('Compiled COMSOL runtime omits its resolved design input definitions.')},$true)
$resolvedBlock=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'$null-ne$compiledRuntime'-and$n.Extent.Text.Contains('-Value $compiledRuntime.design_profile_resolution.resolved_design')},$true)
$ResolvedRuntimeProfilePath=$Snapshot;$compiledRuntime=$null
$frozen=Get-Content $Snapshot -Raw|ConvertFrom-Json -Depth 100
$ProjectId=$frozen.project_id;$RuntimeProfileId=$frozen.runtime_profile_id;$DesignProfileId=$frozen.design_profile_id
$profileResolution=Join-Path $Root 'profile.json';$request=Join-Path $Root 'request.json';$variables=Join-Path $Root 'variables.json';$envelope=Join-Path $Root 'envelope.json';$resolved=Join-Path $Root 'resolved.json'
if($null-eq$select-or$null-eq$inputs-or$null-eq$resolvedBlock){throw 'COMSOL preparation consumer is missing'}
Invoke-Expression $select.Extent.Text
$profile=Get-Content $profileResolution -Raw|ConvertFrom-Json -Depth 100
Invoke-Expression $inputs.Extent.Text
Invoke-Expression $resolvedBlock.Extent.Text
'COMSOL_RESOLVED_INPUTS=PASS'
""", encoding="utf-8")
            completed = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script), str(REPO_ROOT),
                str(REPO_ROOT/"src/msplatform/applications/resources/run_finite_3d_transport.ps1"), str(snapshot), str(root)],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)
            self.assertEqual(json.loads((root/"resolved.json").read_text()), runtime["design_profile_resolution"]["resolved_design"])
            for name, file in (("design_request", "request"), ("design_variables", "variables"), ("optimization_envelope", "envelope")):
                self.assertEqual(json.loads((root/(file+".json")).read_text()), runtime["design_profile_resolution"]["input_definitions"][name])

    def test_named_runtime_preserves_each_structure_without_run_authorization(self):
        for variant,count in zip(VARIANTS,(4,6,8),strict=True):
            with self.subTest(variant=variant):
                value=runtime_profile.resolve_runtime_profile(REPO_ROOT,PROJECT_ID,
                    runtime_profile_id=variant+"_no_acceleration_full_length")
                self.assertEqual(value["runtime_profile_id"],variant+"_no_acceleration_full_length")
                self.assertEqual(value["design_profile_resolution"]["profile"]["structural_variant_id"],variant)
                self.assertEqual(value["design_profile_resolution"]["resolved_design"]["identity"]["electrode_count"],count)
                self.assertEqual(set(value["solver_numerics"]),{"comsol","simion"})
                self.assertNotIn("authorized_run_id",value)











    def test_volume_source_binds_receipt_for_solver_preflight(self) -> None:
        source = runtime_profile._resolve_particle_source(
            REPO_ROOT, REPO_ROOT / "src/msplatform/components/rf_multipole", PROJECT_ID,
            "octupole_continuous_axial_volume_snapshot_v1_n1000",
        )
        binding = source["volume_snapshot_receipt"]
        self.assertTrue(Path(binding["path"]).is_file())
        self.assertRegex(binding["sha256"], r"^[A-F0-9]{64}$")







    def test_legacy_scalar_simion_cells_normalize_to_canonical_xyz(self) -> None:
        resolved = resolve_runtime_profile(
            REPO_ROOT,
            "rf_multipole_ion_optics",
            "hexapole_no_acceleration_full_length",
        )
        numerics = resolved["solver_numerics"]["simion"]["values"]
        self.assertNotIn("cell_mm", numerics)
        self.assertEqual(
            numerics["cell_mm_xyz"],
            {"x": 0.4, "y": 0.4, "z": 0.4},
        )

    def test_simion_cell_forms_are_mutually_exclusive_and_fail_closed(self) -> None:
        canonical = normalize_simion_solver_numerics(
            {
                "cell_mm_xyz": {"x": 0.2, "y": 0.3, "z": 0.4},
                "trajectory_quality": 10,
            }
        )
        self.assertEqual(
            canonical["cell_mm_xyz"],
            {"x": 0.2, "y": 0.3, "z": 0.4},
        )
        with self.assertRaisesRegex(ValueError, "exactly one"):
            normalize_simion_solver_numerics(
                {
                    "cell_mm": 0.4,
                    "cell_mm_xyz": {"x": 0.4, "y": 0.4, "z": 0.4},
                }
            )
        for invalid in (
            {"cell_mm_xyz": {"x": 0.2, "y": 0.3}},
            {"cell_mm_xyz": {"x": 0.2, "y": 0.3, "z": 0.0}},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    normalize_simion_solver_numerics(invalid)

    def test_release_source_profile_resolves_authority_without_sampling(self) -> None:
        from tests.components.rf_multipole_ion_optics.domain.test_particle_source_preflight import planar_release_spec

        design = runtime_profile.resolve_design_profile(
            REPO_ROOT, "rf_multipole_ion_optics", "octupole_no_acceleration_full_length"
        )["resolved_design"]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = root / "src/msplatform/components/rf_multipole"
            (project / "config").mkdir(parents=True)
            spec = project / "config/release.json"
            spec.write_text(json.dumps(planar_release_spec(design)), encoding="utf-8")
            registry = project / "config/particle_source_profiles.json"
            document = dict(
                schema_version=1,
                role="multipole_particle_source_profiles",
                project_id="rf_multipole_ion_optics",
                profiles={"new_source": {"release_spec": "config/release.json"}},
            )
            registry.write_text(json.dumps(document), encoding="utf-8")
            with patch(
                "msplatform.particle_release.mt19937_disk_cone_rf_phase.generate_mt19937_disk_cone_rf_phase_states",
                side_effect=AssertionError("resolution sampled"),
            ):
                value = runtime_profile._resolve_particle_source(
                    root, project, "rf_multipole_ion_optics", "new_source", resolved=design
                )
            self.assertEqual(value["particle_count"], 100)
            self.assertNotIn("path", value)
            self.assertEqual(value["release_spec"]["path"], str(spec.resolve()))
            self.assertFalse((project / "config/release.csv").exists())
            with self.assertRaisesRegex(ValueError, "resolved RF design"):
                runtime_profile._resolve_particle_source(root, project, "rf_multipole_ion_optics", "new_source")
            document["profiles"]["new_source"]["path"] = "unused.csv"
            registry.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "keys differ"):
                runtime_profile._resolve_particle_source(
                    root, project, "rf_multipole_ion_optics", "new_source", resolved=design
                )

    def test_multipole_family_profiles_freeze_one_shared_source(self) -> None:
        resolved = [
            resolve_runtime_profile(
                REPO_ROOT,
                PROJECT_ID,
                f"{variant}_no_acceleration_full_length",
            )
            for variant in VARIANTS
        ]
        from msplatform.io.rf_transport_source import read_recorded_rf_source

        sources = [item["particle_source"] for item in resolved]
        self.assertEqual(sources, [sources[0]] * len(VARIANTS))
        source = sources[0]
        path = Path(source["path"])
        self.assertEqual(path.name, "rf_multipole_family_mother_sample_v1_100.parquet")
        self.assertEqual(source["canonical_table_format"], "release_state_parquet_v1")
        self.assertEqual(source["particle_count"], 100)
        binding = source["recorded_source_receipt"]
        receipt, rows = read_recorded_rf_source(
            path, Path(binding["path"]), expected_receipt_sha256=binding["sha256"],
        )
        self.assertEqual(receipt["mode"], "planar")
        self.assertEqual(receipt["recorded_origin"]["source_sha256"],
                         "0125C3AB02B2321EF26A3A913CF6EC04325FD0D48597D2CB439D0CE42411662F")
        self.assertEqual([row["particle_id"] for row in rows], list(range(1, 101)))
        self.assertEqual(source["canonical_states_sha256"],
                         "07F579EC1E40A97CD1E9548792707E12B8C77C6956582BFECC704D6E244B4930")
        for field in ("sha256", "canonical_states_sha256", "ordered_particle_ids_sha256"):
            self.assertEqual(source[field], receipt["particle_source"][field])

    def test_registration_identity_comes_from_all_structural_variants(self) -> None:
        project_root = REPO_ROOT / "src/msplatform/components/rf_multipole"
        descriptor = json.loads((project_root / "config/project.json").read_text(encoding="utf-8-sig"))
        self.assertIsNone(descriptor["contracts"]["baseline"])
        profiles = json.loads(
            (project_root / descriptor["contracts"]["design_profiles"]).read_text(encoding="utf-8-sig")
        )
        expected = {"quadrupole": (2, 4), "hexapole": (3, 6), "octupole": (4, 8)}
        self.assertEqual({item["variant_id"] for item in descriptor["structural_variants"]}, set(expected))
        self.assertEqual({item["structural_variant_id"] for item in profiles["profiles"]}, set(expected))
        for profile in profiles["profiles"]:
            identity = profile["identity"]
            self.assertEqual(identity["project_id"], descriptor["project_id"])
            self.assertEqual(identity["family_id"], descriptor["family_id"])
            self.assertEqual(
                (identity["radial_order_n"], identity["electrode_count"]),
                expected[profile["structural_variant_id"]],
            )

    def test_runtime_registry_is_read_once_and_rejects_nontext_paths(self) -> None:
        project = "rf_multipole_ion_optics"
        path = REPO_ROOT / "src/msplatform/components/rf_multipole" / "config/runtime_profiles.json"
        original_load = runtime_profile._load
        for value in (None, 123, [], True, "config/comsol_solver_numerics.json"):
            calls = []

            def load(selected: Path) -> dict:
                document = original_load(selected)
                if selected == path:
                    calls.append(selected)
                    document["solver_numerics_registry_paths"] = {"comsol": value}
                return document

            with self.subTest(value=value), patch.object(runtime_profile, "_load", side_effect=load):
                if isinstance(value, str):
                    resolve_runtime_profile(REPO_ROOT, project, "hexapole_no_acceleration_full_length")
                else:
                    with self.assertRaisesRegex(ValueError, "registry path is invalid"):
                        resolve_runtime_profile(REPO_ROOT, project, "hexapole_no_acceleration_full_length")
                self.assertEqual(len(calls), 1)

    def test_runtime_rejects_stale_particle_and_receipt_authorities(self) -> None:
        registry = REPO_ROOT / "src/msplatform/components/rf_multipole/config/particle_source_profiles.json"
        original_load = runtime_profile._load
        for field, error in (
            ("sha256", "particle-source sha256 differs from its receipt"),
            ("recorded_source_receipt", "recorded RF source receipt SHA-256 differs"),
        ):
            def load(path: Path) -> dict:
                document = original_load(path)
                if path == registry:
                    entry = document["profiles"]["family_mother_sample_v1_n100"]
                    if field == "recorded_source_receipt":
                        entry[field]["sha256"] = "0" * 64
                    else:
                        entry[field] = "0" * 64
                return document

            with self.subTest(field=field), patch.object(runtime_profile, "_load", side_effect=load):
                with self.assertRaisesRegex(ValueError, error):
                    resolve_runtime_profile(REPO_ROOT, PROJECT_ID, "hexapole_no_acceleration_full_length")

    def test_unknown_runtime_profile_fails_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "unknown runtime profile"):
            resolve_runtime_profile(REPO_ROOT, "rf_multipole_ion_optics", "not-a-profile")

    def test_runtime_stop_stage_is_explicit_or_normalized_to_transport(self) -> None:
        normal = resolve_runtime_profile(
            REPO_ROOT,
            "rf_multipole_ion_optics",
            "hexapole_no_acceleration_full_length",
        )
        self.assertEqual(normal["stop_stage"], "transport")
        registry_path = REPO_ROOT / "src/msplatform/components/rf_multipole/config/runtime_profiles.json"
        registry = json.loads(registry_path.read_text(encoding="utf-8-sig"))
        special_profiles = [
            profile
            for profile in registry["profiles"].values()
            if profile.get("stop_stage", "transport") != "transport"
        ]
        for profile in special_profiles:
            self.assertIn(profile["stop_stage"], {"mesh_build", "field_solve"})

    def test_quadrupole_uses_the_same_governed_runtime_chain(self) -> None:
        resolved = resolve_runtime_profile(
            REPO_ROOT,
            "rf_multipole_ion_optics",
            "quadrupole_no_acceleration_full_length",
        )
        self.assertEqual(
            resolved["design_profile_id"],
            "quadrupole_no_acceleration_full_length",
        )
        self.assertEqual(resolved["particle_source"]["profile_id"], "family_mother_sample_v1_n100")
        self.assertEqual(resolved["particle_source"]["canonical_table_format"], "release_state_parquet_v1")

    def test_hybrid_numerics_do_not_inherit_old_geometry_authorization(self) -> None:
        for variant in ("quadrupole", "octupole"):
            baseline = resolve_runtime_profile(
                REPO_ROOT, PROJECT_ID, f"{variant}_no_acceleration_full_length",
            )
            hybrid = resolve_runtime_profile(
                REPO_ROOT, PROJECT_ID,
                f"{variant}_no_acceleration_full_length_n100_hybrid_exit025_temporal_refined",
            )
            self.assertEqual(baseline["engineering_budget"]["path"], hybrid["engineering_budget"]["path"])
            budget = json.loads(Path(baseline["engineering_budget"]["path"]).read_text(encoding="utf-8-sig"))
            self.assertFalse(budget["pilot_authorization"]["authorized"])
            self.assertNotEqual(
                baseline["solver_numerics"]["comsol"]["profile_id"],
                hybrid["solver_numerics"]["comsol"]["profile_id"],
            )


if __name__ == "__main__":
    unittest.main()
