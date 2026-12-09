from __future__ import annotations

import csv
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from msplatform.storage import ArtifactStore
from msplatform.applications import rf_numerical_convergence as convergence
from msplatform.compute.api import calculate
from msplatform.inputs.rf_recorded_comparison import RFMassResponseComparisonRequest, RFNumericalConvergenceRequest
from msplatform.execution.context import load_environment
from msplatform.execution.owner import recover_store_stage
from tests.components.rf_multipole_ion_optics.analysis.test_comsol_analysis_recovery import (
    private_host_environment,
)
from tests.components.rf_multipole_ion_optics.analysis.test_mass_filter_response_comparison import (
    write_response,
)
from msplatform.contracts.particle_count_policy import POLICY_PATH

from msplatform.applications.rf_paired_source import (
    generate_interface_bundle as generate_bundle,
)
from msplatform.components.rf_multipole.particle_source_binding import (
    resolve_binding,
)
from msplatform.results.rf_numerical_convergence import (
    load_pa_core_inventory, normalized_frozen_python_identity,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
ANALYZER = (
    REPO_ROOT / "src/msplatform/components/rf_multipole/numerical_convergence.py"
)
CONTRACT = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "same_solver_numerical_convergence.json"
# Test-only serializer; production has a single Store application, no analysis -m.
RECORDED_COMPARISON_DRIVER = r"""
import argparse,csv,json
from pathlib import Path
from msplatform.applications.rf_numerical_convergence import compare_recorded_runs
p=argparse.ArgumentParser()
for name in ('baseline-manifest','refined-manifest','contract','particle-count-policy','output','census-output'):
 p.add_argument('--'+name,type=Path,required=True)
for name in ('comsol-numerics','simion-numerics'):p.add_argument('--'+name,type=Path)
a=p.parse_args()
product=compare_recorded_runs(a.baseline_manifest,a.refined_manifest,a.contract,a.particle_count_policy,comsol_numerics=a.comsol_numerics,simion_numerics=a.simion_numerics)
a.output.parent.mkdir(parents=True,exist_ok=True)
a.output.write_text(json.dumps(product['result'],indent=2)+'\n',encoding='utf-8')
with a.census_output.open('w',encoding='utf-8',newline='') as stream:
 writer=csv.DictWriter(stream,fieldnames=product['census_fields']);writer.writeheader();writer.writerows(product['census_rows'])
print(json.dumps(product['result'],indent=2))
"""

PARTICLE_COUNT_POLICY = (
    REPO_ROOT / "src" / "msplatform" / "contracts" / "particle_count_policy.json"
)
PORTABLE_INPUT_ROLES = [
    "particle_table",
    "consumed_particle_table",
    "source_ion11",
    "source_canonical10",
    "particle_bundle_metadata",
    "particle_source_family",
    "particle_source_distribution",
    "resolved_design",
    "interface_contract",
    "mode",
    "numerical_contract",
    "frozen_python_package_support",
    "frozen_python_code_001",
]
PORTABLE_SIMION_OUTPUT_ROLES = {
    "particle_state": "particle_state.csv",
    "solver_summary": "solver_summary.json",
    "transport_summary": "summary.json",
}
STATE_FIELDS = [
    "particle_id",
    "event",
    "elapsed_time_us",
    "radial_position_mm",
    "divergence_angle_deg",
    "kinetic_energy_eV",
    "max_rod_radius_mm",
    "transverse_x_mm",
    "transverse_y_mm",
    "velocity_axial_m_s",
    "velocity_x_m_s",
    "velocity_y_m_s",
    "rf_phase_rad",
]


def _checkout_cli():
    source_root = REPO_ROOT / "src"
    entry = (
        "import runpy, sys; from pathlib import Path; "
        "root = Path(sys.argv.pop(1)).resolve(); sys.path.insert(0, str(root)); "
        "import msplatform; assert Path(msplatform.__file__).resolve().is_relative_to(root); "
        "runpy.run_module('msplatform', run_name='__main__', alter_sys=True)"
    )
    return [sys.executable, "-I", "-B", "-X", "utf8", "-c", entry, str(source_root)]


def _store_manifest(store: ArtifactStore, run_id: str | None) -> Path | None:
    if not run_id:
        return None
    with store._db() as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_run_ids'").fetchone()
        row = (db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()
               if table else None)
    if row is None:
        return None
    return store.asset_status(row[0])["path"] / "runs" / run_id / "run_manifest.json"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def compile_comsol_fixture_numerics(official: Path, frozen: Path, *, steps: int) -> dict:
    """Use the actual current numerics compiler without starting COMSOL."""
    profile, authorization = {
        80: ("baseline", ""),
        160: ("time_refined_160", "same_solver_numerical_convergence"),
    }[steps]
    environment = dict(os.environ, RF_NUMERICS_COMPILER=str(
        REPO_ROOT / "src/msplatform/applications/resources/rf_comsol_numerics.ps1"),
        RF_NUMERICS_OFFICIAL=str(official), RF_NUMERICS_FROZEN=str(frozen),
        RF_NUMERICS_PROFILE=profile, RF_NUMERICS_AUTHORIZATION=authorization)
    result = subprocess.run(
        ["pwsh", "-NoProfile", "-NonInteractive", "-Command",
         "$ErrorActionPreference='Stop'; . $env:RF_NUMERICS_COMPILER; "
         "(Compile-RfComsolSolverNumerics -OfficialContractPath $env:RF_NUMERICS_OFFICIAL "
         "-RequestedContractPath $env:RF_NUMERICS_FROZEN -ProfileId $env:RF_NUMERICS_PROFILE "
         "-ExperimentAuthorizationId $env:RF_NUMERICS_AUTHORIZATION).compiled | "
         "ConvertTo-Json -Depth 20 -Compress"],
        cwd=frozen.parent, env=environment, capture_output=True, text=True, encoding="utf-8",
        timeout=30, check=True,
    )
    compiled = json.loads(result.stdout)
    if compiled["trajectory"]["rf_steps_per_period"] != steps:
        raise ValueError("Compiled fixture RF profile does not match the requested step count")
    return compiled


def record(path: Path) -> dict[str, object]:
    return {
        "path": str(path.resolve()),
        "exists": True,
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
    }


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def iter_path_values(value: object) -> list[str]:
    paths: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = key.lower()
            is_path_key = (
                normalized in {"path", "file", "relative_path", "source"}
                or normalized.endswith("_path")
                or normalized.endswith("_dir")
            )
            if is_path_key and isinstance(item, str) and item:
                paths.append(item)
            paths.extend(iter_path_values(item))
    elif isinstance(value, list):
        for item in value:
            paths.extend(iter_path_values(item))
    return paths


def resolved_path_is_within(
    candidate: Path,
    root: Path,
    *,
    strict: bool,
) -> bool:
    resolved_root = root.resolve(strict=True)
    try:
        candidate.resolve(strict=strict).relative_to(resolved_root)
    except (FileNotFoundError, OSError, ValueError):
        return False
    return True


class SameSolverNumericalConvergenceTests(unittest.TestCase):
    particles = 100

    def test_typed_particle_event_census_roundtrip_and_export(self):
        from msplatform.applications.results_export import export_csv
        from msplatform.results.rf_particle_event_census import (
            FIELDS, FLAGS, RESIDUAL_UNITS, write_particle_event_census,
            read_particle_event_census,
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            results = root / 'published' / 'results'
            results.mkdir(parents=True)
            paired = dict(particle_id=1, **{name: 1 for name in FLAGS}, handoff_pair_status='paired',
                          **{name: float(index) / 10 for index, name in enumerate(RESIDUAL_UNITS, 1)})
            missing = dict(particle_id=2, **{name: 0 for name in FLAGS}, handoff_pair_status='neither',
                           **{name: '' for name in RESIDUAL_UNITS})
            reference = write_particle_event_census(results, FIELDS, [paired, missing])
            table = read_particle_event_census(results, reference)
            self.assertEqual(table.column_names, list(FIELDS))
            self.assertEqual(table.num_rows, 2)
            self.assertEqual(table.column('handoff_pair_status').to_pylist(), ['paired', 'neither'])
            self.assertEqual(table.column('position_residual_mm').to_pylist(), [0.1, None])
            exported = root / 'outside.csv'
            report = results / 'summary.json'
            report.write_text(json.dumps(dict(role='rf_quadrupole_same_solver_numerical_convergence_summary',
                                              census_product=reference)), encoding='utf-8')
            export_csv("rf-event-census", report, exported)
            with exported.open(encoding='utf-8', newline='') as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[1]['position_residual_mm'], '')
            self.assertEqual(rows[0]['baseline_source'], '1')
            with self.assertRaisesRegex(ValueError, 'outside'):
                export_csv("rf-event-census", report, results/'forbidden.csv')
            with self.assertRaises(FileExistsError):
                export_csv("rf-event-census", report, exported)
            payload = results / reference['path']
            data = payload.read_bytes()
            payload.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.assertRaises((ValueError, AssertionError)):
                read_particle_event_census(results, reference)

    def test_typed_census_matches_actual_comparison_rows(self):
        from msplatform.applications.results_export import export_csv
        from msplatform.results.rf_particle_event_census import write_particle_event_census
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            all_ids = set(range(1, self.particles + 1))
            baseline = self.make_run(root, 'baseline', solver='SIMION', steps=40,
                bundle_root=self.primary_bundle, handoff_ids=all_ids)
            refined = self.make_run(root, 'refined', solver='SIMION', steps=80,
                bundle_root=self.primary_bundle, handoff_ids=all_ids - {1})
            compared = convergence.compare_recorded_runs(baseline, refined, CONTRACT, PARTICLE_COUNT_POLICY,
                comsol_numerics=PROJECT_ROOT/'variants/quadrupole/config/comsol_solver_numerics.json',
                simion_numerics=PROJECT_ROOT/'variants/quadrupole/config/simion_solver_numerics.json')
            results = root/'published/results'
            results.mkdir(parents=True)
            reference = write_particle_event_census(results, compared['census_fields'], compared['census_rows'])
            report = results.parent / 'summary.json'
            report.write_text(json.dumps(dict(role='rf_quadrupole_same_solver_numerical_convergence_summary',
                                              census_product=reference)), encoding='utf-8')
            exported = Path(export_csv("rf-event-census", report, root/'export.csv')["path"])
            original = root/'original.csv'
            with original.open('w', encoding='utf-8', newline='') as handle:
                writer = csv.DictWriter(handle, fieldnames=compared['census_fields'])
                writer.writeheader()
                writer.writerows(compared['census_rows'])
            self.assertEqual(exported.read_bytes(), original.read_bytes())

    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle_temporary = tempfile.TemporaryDirectory()
        root = Path(cls.bundle_temporary.name)
        cls.source_family = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_readiness_particle_source.json"
        )
        cls.distribution = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
        )
        cls.resolved_design = (
            PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_official.json"
        )
        cls.primary_bundle = root / "primary"
        cls.alternate_bundle = root / "alternate"
        generate_bundle(
            cls.source_family,
            cls.distribution,
            cls.resolved_design,
            cls.primary_bundle,
         policy_path=POLICY_PATH)
        generate_bundle(
            cls.source_family,
            cls.distribution,
            cls.resolved_design,
            cls.alternate_bundle,
            seed=8675309,
         policy_path=POLICY_PATH)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.bundle_temporary.cleanup()

    def copy_portable_closure(
        self,
        manifest: Path,
        destination: Path,
    ) -> subprocess.CompletedProcess[str]:
        environment = {
            **os.environ,
            "RF_REPO": str(REPO_ROOT),
            "RF_PROJECT": str(PROJECT_ROOT),
            "RF_MANIFEST": str(manifest),
            "RF_DESTINATION": str(destination),
            "RF_INPUT_ROLES": json.dumps(PORTABLE_INPUT_ROLES),
            "RF_OUTPUT_ROLES": json.dumps(PORTABLE_SIMION_OUTPUT_ROLES),
        }
        command = (
            ". (Join-Path $env:RF_REPO "
            "'src/msplatform/execution/resources/run_artifact_support.ps1');"
            ". (Join-Path $env:RF_REPO "
            "'src/msplatform/execution/resources/analysis_run_lifecycle.ps1');"
            "$inputRoles=ConvertFrom-Json $env:RF_INPUT_ROLES;"
            "$outputRoles=ConvertFrom-Json "
            "$env:RF_OUTPUT_ROLES -AsHashtable;"
            "$closure=Copy-PortableRunManifestClosure "
            "-SourceManifest $env:RF_MANIFEST "
            "-Destination $env:RF_DESTINATION "
            "-RequiredInputRoles $inputRoles "
            "-RequiredOutputRoles $outputRoles "
            "-BundleMetadataInputRole 'particle_bundle_metadata';"
            "$closure.manifest"
        )
        return subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
            cwd=REPO_ROOT,
            timeout=60,
            capture_output=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            env=environment,
        )

    def test_contract_freezes_candidate_only_matrix_and_thresholds(self) -> None:
        contract = json.loads(CONTRACT.read_text(encoding="utf-8"))
        self.assertEqual(contract["status"], "numerical_screen_candidate_only")
        self.assertEqual(
            contract["required_mode"],
            "transport_interface_readiness",
        )
        self.assertEqual(
            contract["simion_solver_numerics_contract"],
            "variants/quadrupole/config/simion_solver_numerics.json",
        )
        simion_numerics = json.loads(
            (PROJECT_ROOT / contract["simion_solver_numerics_contract"]).read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(simion_numerics["baseline_rf_steps_per_period"], 40)
        self.assertEqual(simion_numerics["allowed_rf_steps_per_period"], [40, 80])
        self.assertEqual(
            contract["comparisons"]["SIMION"]["baseline_value_source"],
            "baseline_rf_steps_per_period",
        )
        self.assertEqual(
            contract["comparisons"]["COMSOL"]["baseline_value"],
            80,
        )
        self.assertEqual(
            contract["comparisons"]["COMSOL"]["refined_value"],
            160,
        )
        self.assertEqual(
            contract["acceptance"],
            {
                "transmission_absolute_difference": 0.01,
                "mean_tof_relative_difference": 0.01,
                "rms_radius_relative_difference": 0.02,
                "rms_divergence_relative_difference": 0.03,
                "mean_energy_relative_difference": 0.004,
                "handoff_particle_id_sets": "exact_match",
            },
        )

    def test_frozen_python_identity_is_path_free_and_sha_bound(self) -> None:
        code_sha = "A" * 64
        support_sha = "B" * 64
        config = {
            "frozen_python": {
                "package": {
                    "files": [
                        {
                            "relative_path": "workflow/evaluate.py",
                            "path": r"C:\first\absolute\evaluate.py",
                            "sha256": code_sha,
                        }
                    ]
                },
                "execution": {
                    "module": "workflow.evaluate",
                    "frozen_modules": [
                        {
                            "name": "workflow.evaluate",
                            "origin": r"C:\first\absolute\evaluate.py",
                        }
                    ],
                    "third_party": [
                        {
                            "name": "numpy",
                            "version": "2.0.0",
                            "distribution_root": r"C:\first\numpy",
                        }
                    ],
                },
            }
        }
        manifest = {
            "inputs": {
                "frozen_python_code_001": {"sha256": code_sha},
                "frozen_python_package_support": {"sha256": support_sha},
            }
        }
        first = normalized_frozen_python_identity(config, manifest)
        relocated = json.loads(json.dumps(config))
        relocated["frozen_python"]["package"]["files"][0]["path"] = (
            r"D:\relocated\evaluate.py"
        )
        relocated["frozen_python"]["execution"]["frozen_modules"][0][
            "origin"
        ] = r"D:\relocated\evaluate.py"
        second = normalized_frozen_python_identity(relocated, manifest)
        self.assertEqual(first, second)
        self.assertNotIn("absolute", json.dumps(first))
        drifted = json.loads(json.dumps(manifest))
        drifted["inputs"]["frozen_python_code_001"]["sha256"] = "C" * 64
        with self.assertRaisesRegex(ValueError, "manifest code inventory"):
            normalized_frozen_python_identity(config, drifted)

    def test_portable_path_containment_resolves_windows_aliases(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        closure = root / "ClosureRoot"
        closure.mkdir()
        payload = closure / "payload.json"
        payload.write_text("{}\n", encoding="utf-8")
        candidate = payload
        if os.name == "nt":
            candidate = Path(str(payload).swapcase().replace("\\", "/"))
        self.assertTrue(
            resolved_path_is_within(candidate, closure, strict=True)
        )
        if os.name == "nt" and shutil.which("pwsh"):
            alias = root / "ClosureAlias"
            environment = {
                **os.environ,
                "RF_ALIAS": str(alias),
                "RF_TARGET": str(closure),
            }
            linked = subprocess.run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "New-Item -ItemType Junction "
                    "-Path $env:RF_ALIAS -Target $env:RF_TARGET | Out-Null",
                ],
                cwd=REPO_ROOT,
                timeout=30,
                capture_output=True,
                check=False,
                encoding="utf-8",
                errors="replace",
                env=environment,
            )
            self.assertEqual(linked.returncode, 0, linked.stderr)
            self.assertFalse((alias / payload.name).is_relative_to(closure))
            self.assertTrue(
                resolved_path_is_within(
                    alias / payload.name,
                    closure,
                    strict=True,
                )
            )
            self.assertTrue(
                resolved_path_is_within(
                    payload,
                    alias,
                    strict=True,
                )
            )
        self.assertTrue(
            resolved_path_is_within(
                closure / "nested" / ".." / "future.json",
                closure,
                strict=False,
            )
        )
        self.assertFalse(
            resolved_path_is_within(
                closure / ".." / "external.json",
                closure,
                strict=False,
            )
        )

    def write_state(
        self,
        path: Path,
        handoff_ids: set[int],
        *,
        tof_scale: float = 1.0,
        particle_count: int | None = None,
    ) -> None:
        count = self.particles if particle_count is None else particle_count
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=STATE_FIELDS)
            writer.writeheader()
            for particle_id in range(1, count + 1):
                writer.writerow({"particle_id": particle_id, "event": "source"})
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "rod_exit",
                        "elapsed_time_us": 5,
                        "radial_position_mm": 0.01,
                        "divergence_angle_deg": 0.01,
                        "kinetic_energy_eV": 2,
                        "max_rod_radius_mm": 0.1,
                        "transverse_x_mm": 0.01,
                        "transverse_y_mm": 0,
                        "velocity_axial_m_s": 1000,
                        "velocity_x_m_s": 0,
                        "velocity_y_m_s": 0,
                        "rf_phase_rad": 0,
                    }
                )
                if particle_id in handoff_ids:
                    writer.writerow(
                        {
                            "particle_id": particle_id,
                            "event": "handoff",
                            "elapsed_time_us": (10 + particle_id / 10) * tof_scale,
                            "radial_position_mm": particle_id / 100,
                            "divergence_angle_deg": particle_id / 100,
                            "kinetic_energy_eV": 2,
                            "max_rod_radius_mm": 0.1,
                            "transverse_x_mm": particle_id / 100,
                            "transverse_y_mm": 0,
                            "velocity_axial_m_s": 1000,
                            "velocity_x_m_s": 0,
                            "velocity_y_m_s": 0,
                            "rf_phase_rad": 0,
                        }
                    )
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "terminal",
                        "max_rod_radius_mm": 0.1,
                    }
                )

    def make_run(
        self,
        root: Path,
        name: str,
        *,
        solver: str,
        steps: int,
        handoff_ids: set[int],
        bundle_root: Path,
        tof_scale: float = 1.0,
        mesh_elements: int = 1000,
        other_numerical: int | None = None,
        pa_hash_suffix: str = "A",
        provenance_drift: str | None = None,
        particle_count: int | None = None,
        numerics_profile_override: str | None = None,
        compiled_authority_override: str | None = None,
        compiled_time_override: float | None = None,
    ) -> Path:
        count = self.particles if particle_count is None else particle_count
        run = root / name
        results = run / "results"
        simion = run / "simion"
        results.mkdir(parents=True)
        simion.mkdir()
        state = results / "particle_state.csv"
        summary = results / "solver_summary.json"
        self.write_state(
            state,
            handoff_ids,
            tof_scale=tof_scale,
            particle_count=count,
        )
        ion11 = bundle_root / "official_100amu_2eV_n100.ion"
        canonical10 = (
            bundle_root / "official_100amu_2eV_n100_canonical.parquet"
        )
        consumed_representation = "canonical10" if solver == "SIMION" else "ion11"
        particles = canonical10 if solver == "SIMION" else ion11
        bundle_metadata = bundle_root / "paired_particle_bundle.json"
        binding = resolve_binding(
            bundle_metadata,
            self.source_family,
            self.distribution,
            self.resolved_design,
            "official_100amu_2eV",
            self.particles,
            consumed_representation,
            particles,
         policy_path=POLICY_PATH)
        binding_path = run / "particle_source_binding.json"
        binding_path.write_text(json.dumps(binding), encoding="utf-8")
        summary.write_text(
            json.dumps(
                {
                    "solver": solver,
                    "mesh_elements_total": mesh_elements
                    if solver == "COMSOL"
                    else None,
                }
            ),
            encoding="utf-8",
        )
        outputs = [record(state), record(summary)]
        frozen_code = run / "input" / "code" / "workflow" / "evaluate.py"
        frozen_code.parent.mkdir(parents=True)
        frozen_code.write_text("VALUE = 1\n", encoding="utf-8")
        frozen_support = run / "input" / "frozen_python_package.ps1"
        frozen_support.write_text(
            "function Invoke-FrozenPythonFixture { return $true }\n",
            encoding="utf-8",
        )
        inputs = {
            "particle_table": record(particles),
            "consumed_particle_table": record(particles),
            "source_ion11": record(ion11),
            "source_canonical10": record(canonical10),
            "particle_bundle_metadata": record(bundle_metadata),
            "particle_source_binding": record(binding_path),
            "particle_source_family": record(self.source_family),
            "particle_source_distribution": record(self.distribution),
            "resolved_design": record(self.resolved_design),
            "interface_contract": record(
                PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_contract.json"
            ),
            "frozen_python_package_support": record(frozen_support),
            "frozen_python_code_001": record(frozen_code),
        }
        numerics_name = "comsol_solver_numerics" if solver == "COMSOL" else "simion_solver_numerics"
        official_numerics = PROJECT_ROOT / "variants" / "quadrupole" / "config" / (numerics_name + ".json")
        frozen_numerics = run / "input" / official_numerics.name
        shutil.copyfile(official_numerics, frozen_numerics)
        compiled = None
        selection = {}
        authority = {}
        if solver == "COMSOL":
            compiled = compile_comsol_fixture_numerics(official_numerics, frozen_numerics, steps=steps)
            selection = compiled["selection"]
            authority = compiled["authority"]
            inputs["scientific_mode"] = record(
                PROJECT_ROOT / "config" / "modes" / "quadrupole_transport_interface_readiness.json"
            )
            inputs["comsol_solver_numerics"] = record(frozen_numerics)
        if solver == "SIMION":
            inputs["mode"] = record(
                PROJECT_ROOT / "config" / "modes" / "quadrupole_transport_interface_readiness.json"
            )
            inputs["numerical_contract"] = record(frozen_numerics)
            inventory = {}
            for length, suffix in enumerate((".pa#", ".pa0", ".pa1", ".pa-surf"), start=10):
                member = simion / ("quad_monolithic" + suffix)
                member.write_bytes(pa_hash_suffix.encode("ascii") * length)
                inventory[member.name] = {"bytes": member.stat().st_size, "sha256": sha256(member)}
            summary = run / "summary.json"
            summary.write_text(json.dumps({"schema_version": 2, "role": "rf_quadrupole_transport_summary",
                "status": "success", "mode": "transport_interface_readiness",
                "field_pa_core_inventory": inventory, "reused_fly_batches": 0}), encoding="utf-8")
            outputs.append(record(summary))
        varied = (
            "rf_steps_per_period"
            if solver == "SIMION"
            else "comsol_rf_steps_per_period"
        )
        # Deliberate negative-fixture overrides are applied only after compiling a real profile.
        if compiled is not None:
            config_numerical = compiled["mesh"]["global_auto_level"]
            maximum_time_us = compiled["trajectory"]["maximum_time_us"]
        else:
            simion_numerics = json.loads(frozen_numerics.read_bytes())
            config_numerical = simion_numerics["trajectory_quality"]
            maximum_time_us = simion_numerics["maximum_time_us"]
        if other_numerical is not None:
            config_numerical = other_numerical
        config = {
            "schema_version": 1,
            "role": f"rf_quadrupole_{solver.lower()}_run_config",
            "run_id": name,
            "project": "rf_multipole_ion_optics",
            "mode": "transport_interface_readiness",
            "project_root": str(PROJECT_ROOT),
            "inputs": {
                name: str(Path(identity["path"]).resolve())
                for name, identity in inputs.items()
            },
            "run_dir": str(run.resolve()),
            "results_dir": str(results.resolve()),
            varied: steps,
            "trajectory_quality"
            if solver == "SIMION"
            else "comsol_mesh_auto_level": config_numerical,
            "operating_point": "official_100amu_2eV",
            "source_axial_offset_mm": 0,
            "rf_peak_v": 139.81792,
            "frequency_hz": 1100000,
            "particles": count,
            "solver_numerics_contract_id": authority.get("contract_id"),
            "solver_numerics_contract_logical_sha256": authority.get("logical_sha256"),
            "solver_numerics_profile_id": numerics_profile_override or selection.get("profile_id"),
            "numerical_experiment_id": selection.get("numerical_experiment_id"),
            "compiled_solver_numerics": compiled,
            "maximum_time_us": maximum_time_us,
            "output_policy": {
                "save_model": True,
                "write_detailed_outputs": True,
            },
            "parameters": {
                "lifecycle_stage": "inputs_frozen_and_validated",
            },
            "frozen_python": {
                "package": {
                    "root": str(frozen_code.parents[2]),
                    "files": [
                        {
                            "relative_path": "workflow/evaluate.py",
                            "path": str(frozen_code.resolve()),
                            "sha256": sha256(frozen_code),
                        }
                    ],
                },
                "execution": {
                    "module": "workflow.evaluate",
                    "python_executable": sys.executable,
                    "frozen_modules": [
                        {
                            "name": "workflow.evaluate",
                            "origin": str(frozen_code.resolve()),
                        }
                    ],
                    "third_party": [
                        {
                            "name": "numpy",
                            "version": "2.0.0",
                            "distribution_root": str(
                                frozen_code.parents[2] / "numpy"
                            ),
                        }
                    ],
                },
            },
            "provenance": {
                field: binding[field]
                for field in (
                    "source_sample_family_sha256",
                    "source_family_sha256",
                    "distribution_sha256",
                    "latent_sha256",
                    "coordinate_mapping_version",
                    "representation_equivalence",
                    "operating_point_id",
                    "particle_count",
                    "representation",
                    "consumed_sha256",
                    "ion11_sha256",
                    "canonical10_sha256",
                    "canonical_table_format",
                    "canonical_states_sha256",
                    "ordered_particle_ids_sha256",
                    "n1000_parent",
                    "ion11_n1000_parent",
                    "canonical10_n1000_parent",
                )
            },
        }
        if solver == "SIMION":
            config["provenance"]["rf_steps_per_period"] = steps
            config["provenance"]["rf_steps_override"] = steps != simion_numerics["baseline_rf_steps_per_period"]
            config["provenance"]["solver_numerics_contract_sha256"] = inputs["numerical_contract"]["sha256"]
        else:
            config["provenance"]["solver_numerics_sha256"] = inputs["comsol_solver_numerics"]["sha256"]
            if compiled_authority_override is not None:
                config["compiled_solver_numerics"]["authority"][
                    "logical_sha256"
                ] = compiled_authority_override
            if compiled_time_override is not None:
                config["compiled_solver_numerics"]["trajectory"][
                    "maximum_time_us"
                ] = compiled_time_override
        if provenance_drift is not None:
            config["provenance"]["unrelated_identity"] = provenance_drift
        config_path = run / "run_config.json"
        config_path.write_text(json.dumps(config), encoding="utf-8")
        manifest = {
            "schema_version": 1,
            "role": "simulation_run_manifest",
            "run_id": name,
            "project": config["project"],
            "mode": config["mode"],
            "status": "success",
            "software": [solver],
            "run_config": record(config_path),
            "inputs": inputs,
            "outputs": outputs,
        }
        manifest_path = run / "run_manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        return manifest_path

    def run_case(
        self,
        *,
        solver: str,
        baseline_steps: int,
        refined_steps: int,
        baseline_handoffs: set[int] | None = None,
        refined_handoffs: set[int] | None = None,
        refined_tof_scale: float = 1.0,
        refined_bundle: Path | None = None,
        refined_mesh_elements: int = 1000,
        refined_other_numerical: int | None = None,
        refined_pa_hash_suffix: str = "A",
        refined_provenance_drift: str | None = None,
        particle_count: int | None = None,
        refined_numerics_profile_override: str | None = None,
        refined_compiled_authority_override: str | None = None,
        refined_compiled_time_override: float | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], Path, Path]:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        count = self.particles if particle_count is None else particle_count
        all_ids = set(range(1, count + 1))
        baseline = self.make_run(
            root,
            "baseline",
            solver=solver,
            steps=baseline_steps,
            bundle_root=self.primary_bundle,
            handoff_ids=baseline_handoffs
            if baseline_handoffs is not None
            else all_ids,
            particle_count=count,
        )
        refined = self.make_run(
            root,
            "refined",
            solver=solver,
            steps=refined_steps,
            bundle_root=refined_bundle or self.primary_bundle,
            handoff_ids=refined_handoffs
            if refined_handoffs is not None
            else all_ids,
            tof_scale=refined_tof_scale,
            mesh_elements=refined_mesh_elements,
            other_numerical=refined_other_numerical,
            pa_hash_suffix=refined_pa_hash_suffix,
            provenance_drift=refined_provenance_drift,
            particle_count=count,
            numerics_profile_override=refined_numerics_profile_override,
            compiled_authority_override=refined_compiled_authority_override,
            compiled_time_override=refined_compiled_time_override,
        )
        output = root / "comparison.json"
        census = root / "particle_census.csv"
        command = [
                sys.executable,
                "-I", "-c", RECORDED_COMPARISON_DRIVER,
                "--baseline-manifest",
                str(baseline),
                "--refined-manifest",
                str(refined),
                "--contract",
                str(CONTRACT),
                "--comsol-numerics",
                str(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "comsol_solver_numerics.json"),
                "--simion-numerics",
                str(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "simion_solver_numerics.json"),
                "--particle-count-policy",
                str(PARTICLE_COUNT_POLICY),
                "--output",
                str(output),
                "--census-output",
                str(census),
            ]
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            timeout=120,
            capture_output=True,
            check=False,
            encoding="utf-8",
        )
        return result, output, census

    def test_current_pa_proof_does_not_fall_back_to_csv_or_accept_an_unknown_field(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            legacy = run / "SHA256SUMS.csv"
            legacy.write_text("file,bytes,sha256\nquad_monolithic.pa0,4," + "A" * 64, encoding="utf-8")
            manifest = {"mode": "transport_interface_readiness", "outputs": [record(legacy)]}
            with self.assertRaisesRegex(ValueError, "exactly one summary.json"):
                load_pa_core_inventory(manifest)
            summary = run / "summary.json"
            summary.write_text(json.dumps({"schema_version": 2, "role": "rf_quadrupole_transport_summary",
                "status": "success", "mode": manifest["mode"], "reused_fly_batches": 0,
                "field_pa_core_inventory": None}), encoding="utf-8")
            manifest["outputs"].append(record(summary))
            with self.assertRaisesRegex(ValueError, "inventory is incomplete"):
                load_pa_core_inventory(manifest)

    def test_reused_field_can_supply_proof_without_local_pa_or_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary)
            summary = run / "summary.json"
            identities = {
                "quad_monolithic" + suffix: {"bytes": i, "sha256": str(i) * 64}
                for i, suffix in enumerate((".pa#", ".pa0", ".pa1", ".pa-surf"), start=1)
            }
            document = {"schema_version": 2, "role": "rf_quadrupole_transport_summary",
                "status": "success", "mode": "transport_interface_readiness",
                "field_reused": True, "field_pa_core_inventory": identities, "reused_fly_batches": 0}
            summary.write_text(json.dumps(document), encoding="utf-8")
            manifest = {"mode": document["mode"], "outputs": [record(summary)]}
            self.assertEqual(list(run.iterdir()), [summary])
            self.assertEqual(load_pa_core_inventory(manifest), identities)
            identities["quad_monolithic.pa0"]["sha256"] = "F" * 64
            summary.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sha256|SHA-256"):
                load_pa_core_inventory(manifest)

    def test_transport_summary_inventory_cannot_attest_inherited_or_unknown_batches(self):
        with tempfile.TemporaryDirectory() as temporary:
            summary = Path(temporary) / "summary.json"
            mode = "transport_interface_readiness"
            identities = {"quad_monolithic" + suffix: {"bytes": i, "sha256": str(i) * 64}
                          for i, suffix in enumerate((".pa#", ".pa0", ".pa1", ".pa-surf"), start=1)}
            for reused in (1, None, False):
                with self.subTest(reused=reused):
                    summary.write_text(json.dumps({"schema_version": 2, "role": "rf_quadrupole_transport_summary",
                        "status": "success", "mode": mode, "reused_fly_batches": reused,
                        "field_pa_core_inventory": identities}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "inherited or unknown Fly batches"):
                        load_pa_core_inventory({"mode": mode, "outputs": [record(summary)]})

    def test_registered_simion_40_to_80_passes(self) -> None:
        result, output, census = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["execution_status"], "success")
        self.assertEqual(len(read_csv(census)), self.particles)

    def test_below_functional_particle_count_is_not_evaluated(self) -> None:
        result, output, census = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            particle_count=5,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "NOT_EVALUATED")
        self.assertFalse(report["sample_size_eligible"])
        self.assertEqual(report["minimum_functional_particles"], 100)
        self.assertEqual(report["gates"], {})
        self.assertEqual(len(read_csv(census)), 5)

    def test_unrelated_simion_provenance_drift_is_rejected(self) -> None:
        result, _, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            refined_provenance_drift="changed",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "differ outside the preregistered numerical parameter",
            result.stderr,
        )

    def test_paired_typed_provenance_and_source_authorities_fail_closed(self):
        for solver, representation, steps in (("SIMION", "canonical10", 40), ("COMSOL", "ion11", 80)):
            with self.subTest(solver=solver), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.make_run(root, "typed", solver=solver, steps=steps,
                              handoff_ids=set(range(1, 101)), bundle_root=self.primary_bundle)
                config = json.loads((root / "typed/run_config.json").read_text(encoding="utf-8"))
                admitted = convergence._recompute_source_binding(config, representation, POLICY_PATH)
                for field in ("canonical_table_format", "canonical_states_sha256", "ordered_particle_ids_sha256"):
                    self.assertEqual(admitted[field], config["provenance"][field])
                    wrong = copy.deepcopy(config)
                    wrong["provenance"][field] = "wrong"
                    with self.assertRaisesRegex(ValueError, "differs from recomputed " + field):
                        convergence._recompute_source_binding(wrong, representation, POLICY_PATH)
                unconsumed = "ion11" if solver == "SIMION" else "canonical10"
                wrong = copy.deepcopy(config)
                source = Path(config["inputs"]["source_" + unconsumed])
                alias = root / source.name
                shutil.copyfile(source, alias)
                wrong["inputs"]["source_" + unconsumed] = str(alias)
                with self.assertRaisesRegex(ValueError, unconsumed + " authority differs"):
                    convergence._recompute_source_binding(wrong, representation, POLICY_PATH)

    def test_registered_comsol_80_to_160_passes(self) -> None:
        result, output, _ = self.run_case(
            solver="COMSOL",
            baseline_steps=80,
            refined_steps=160,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "PASS")
        self.assertTrue(report["gates"]["mesh_element_identity"])

    def test_comsol_derived_numerics_profile_drift_is_rejected(self) -> None:
        result, output, _ = self.run_case(
            solver="COMSOL",
            baseline_steps=80,
            refined_steps=160,
            refined_numerics_profile_override="baseline",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())
        self.assertIn("numerical profile identity differs", result.stderr)

    def test_comsol_compiled_authority_or_time_drift_is_rejected(self) -> None:
        for arguments in (
            {"refined_compiled_authority_override": "0" * 64},
            {"refined_compiled_time_override": 81.0},
        ):
            with self.subTest(arguments=arguments):
                result, output, _ = self.run_case(
                    solver="COMSOL",
                    baseline_steps=80,
                    refined_steps=160,
                    **arguments,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(output.exists())
                self.assertIn(
                    "numerical profile identity differs", result.stderr
                )

    def test_handoff_id_mismatch_is_complete_decision_failure(self) -> None:
        result, output, census = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            refined_handoffs={1, 2, 3, 4},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "FAIL")
        self.assertFalse(report["gates"]["handoff_particle_id_sets"])
        rows = read_csv(census)
        self.assertEqual(len(rows), self.particles)
        self.assertEqual(rows[-1]["handoff_pair_status"], "baseline_only")

    def test_empty_handoff_metrics_fail_closed(self) -> None:
        result, output, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            baseline_handoffs=set(),
            refined_handoffs=set(),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "FAIL")
        self.assertIsNone(report["metrics"]["mean_tof_relative_difference"])

    def test_metric_over_threshold_is_decision_failure(self) -> None:
        result, output, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            refined_tof_scale=1.02,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "FAIL")
        self.assertFalse(report["gates"]["mean_tof"])

    def test_unregistered_step_pair_is_rejected(self) -> None:
        result, output, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=160,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_source_sha_mismatch_is_rejected(self) -> None:
        result, output, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            refined_bundle=self.alternate_bundle,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_other_numerical_setting_change_is_rejected(self) -> None:
        result, output, _ = self.run_case(
            solver="COMSOL",
            baseline_steps=80,
            refined_steps=160,
            refined_other_numerical=11,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def test_comsol_mesh_element_change_is_decision_failure(self) -> None:
        result, output, _ = self.run_case(
            solver="COMSOL",
            baseline_steps=80,
            refined_steps=160,
            refined_mesh_elements=1001,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "FAIL")
        self.assertFalse(report["gates"]["mesh_element_identity"])

    def test_simion_pa_core_sha_change_is_rejected(self) -> None:
        result, output, _ = self.run_case(
            solver="SIMION",
            baseline_steps=40,
            refined_steps=80,
            refined_pa_hash_suffix="B",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(output.exists())

    def make_store_comparison_fixture(self, root: Path, *, refined_tof_scale: float = 1.0):
        store = ArtifactStore(root / "store")
        stages = root / "stages.json"
        stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={
            "rf_same_solver_convergence": dict(limits=dict(
                wall_clock_seconds=300, transient_run_directory_bytes=268435456,
                process_tree_working_set_bytes=2147483648,
                minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=67108864, automatic_retry_count=0),
                artifact_retention=dict(policy_version=1, **{"class": "compact"}, reason=None))
        })), encoding="utf-8")
        deployment = root / "environment.json"
        deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=sys.executable, powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(root / "host.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")
        context = load_environment(deployment, workspace=root / "workspace", profile="test")
        for name, steps, tof_scale in (("baseline", 40, 1.0), ("refined", 80, refined_tof_scale)):
            with store.inplace_asset("native_stage", "convergence-fixture:" + name,
                                     retention="preserve", run_id=name) as (_asset, destination, _claim, seal):
                self.make_run(destination / "runs", name, solver="SIMION", steps=steps,
                    handoff_ids=set(range(1, self.particles + 1)), bundle_root=self.primary_bundle,
                    tof_scale=tof_scale)
                seal()
        return store, context

    def run_store_comparison(self, store, context, run_id: str, *, refined: str = "refined"):
        request = RFNumericalConvergenceRequest("simion", _store_manifest(store, "baseline"),
            _store_manifest(store, refined) or store.root/"missing/run_manifest.json")
        return calculate(request, run_id=run_id, context=context, artifact_store=store)


    def store_run(self, store: ArtifactStore, run_id: str):
        with store._db() as db:
            asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
        return asset, store.asset_status(asset)["path"] / "runs" / run_id

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows Store worker required")
    def test_store_worker_success_preserves_decision_and_source_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, private_host_environment(), clear=True):
            root = Path(temporary)
            store, context = self.make_store_comparison_fixture(root)
            run_id = "20261129_120000__analysis__python__rf-store-convergence"
            output = root / "convergence-result.json"
            invocation = subprocess.run([*_checkout_cli(),
                "rf-numerical-convergence", "--solver", "simion", "--run-id", run_id,
                "--baseline-manifest", str(_store_manifest(store, "baseline")),
                "--refined-manifest", str(_store_manifest(store, "refined")),
                "--execution-environment", str(root / "environment.json"), "--environment-profile", "test",
                "--workspace", str(context.workspace), "--artifact-root", str(store.root), "--output", str(output)],
                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=340, check=False)
            self.assertEqual(invocation.returncode, 0, invocation.stdout + invocation.stderr)
            result = json.loads(output.read_text(encoding="utf-8"))
            asset, run = self.store_run(store, run_id)
            self.assertEqual((result["status"], store.asset_status(asset)["state"]), ("success", "ready"))
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual((summary["execution_status"], summary["decision_status"]), ("success", "PASS"))
            config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(config["parameters"]["baseline_run_id"], "baseline")
            manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8-sig"))
            self.assertTrue(Path(manifest["inputs"]["baseline_manifest"]["path"]).is_file())
            self.assertTrue(_store_manifest(store, "baseline").is_file())
            self.assertTrue((run / summary["comparison"]).is_file())
            self.assertTrue((run / summary["census"]).is_file())
            from msplatform.results.rf_particle_event_census import read_particle_event_census
            self.assertEqual(summary["census"], "results/particle_event_census.parquet")
            census = read_particle_event_census(run / "results", summary["census_product"])
            self.assertEqual(census.num_rows, self.particles)
            self.assertFalse((run / "results/particle_event_census.csv").exists())
            self.assertNotIn("metrics", summary)
            self.assertFalse(any((run / "inputs/implementation").glob("*.json")))

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows Store worker required")
    def test_store_worker_scientific_fail_is_not_execution_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, private_host_environment(), clear=True):
            root = Path(temporary)
            store, context = self.make_store_comparison_fixture(root, refined_tof_scale=1.02)
            run_id = "20261129_120001__analysis__python__rf-store-convergence-fail"
            result = self.run_store_comparison(store, context, run_id)
            _asset, run = self.store_run(store, run_id)
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual((summary["execution_status"], summary["decision_status"]), ("success", "FAIL"))
            self.assertEqual(result["status"], "failed")

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows Store worker required")
    def test_store_worker_failure_and_seal_recovery_do_not_replay_science(self) -> None:
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, private_host_environment(), clear=True):
            root = Path(temporary)
            store, context = self.make_store_comparison_fixture(root)
            failed_id = "20261129_120002__analysis__python__rf-store-convergence-error"
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.run_store_comparison(store, context, failed_id, refined="missing")
            self.assertIsNone(_store_manifest(store, failed_id))
            run_id = "20261129_120003__analysis__python__rf-store-convergence-recovery"
            actual = store.inplace_asset
            @contextmanager
            def interrupted(*args, **kwargs):
                with actual(*args, **kwargs) as (asset, path, claim, _seal):
                    def fail_seal(**_kwargs):
                        raise OSError("injected comparison Store seal failure")
                    yield asset, path, claim, fail_seal
            with patch.object(store, "inplace_asset", side_effect=interrupted):
                with self.assertRaisesRegex(OSError, "injected comparison Store seal failure"):
                    self.run_store_comparison(store, context, run_id)
            asset, run = self.store_run(store, run_id)
            completion = run / "results/execution_completion.json"
            comparison = run / "results/same_solver_numerical_convergence.json"
            before = {path: path.read_bytes() for path in (completion, comparison)}
            recovered = recover_store_stage(context, artifact_store=store, stage_asset_id=asset,
                project="rf_multipole_ion_optics", modes={"same_solver_numerical_convergence"})
            repeated = recover_store_stage(context, artifact_store=store, stage_asset_id=asset,
                project="rf_multipole_ion_optics", modes={"same_solver_numerical_convergence"})
            self.assertEqual((recovered["stage_recovered"], repeated["stage_recovered"]), (True, False))
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_managed_runner_separates_execution_and_decision(self) -> None:
        from msplatform.applications import rf_numerical_convergence as application
        from msplatform.execution.portable_run_inputs import copy_portable_run_inputs
        source = Path(application.__file__).read_text(encoding="utf-8")
        self.assertIn("run_managed_stage", source)
        self.assertIn("decision_status=report[\"status\"]", source)
        self.assertIn("guard_store_manifests", source)
        self.assertIs(application.copy_portable_run_inputs, copy_portable_run_inputs)
        self.assertFalse((REPO_ROOT/"src/msplatform/workflows/resources/run_comparison.ps1").exists())
        self.assertFalse((REPO_ROOT/"src/msplatform/workflows/rf_convergence_comparison.py").exists())

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_portable_source_closure_survives_live_run_removal(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        all_ids = set(range(1, self.particles + 1))
        baseline = self.make_run(
            root,
            "baseline",
            solver="SIMION",
            steps=40,
            handoff_ids=all_ids,
            bundle_root=self.primary_bundle,
        )
        refined = self.make_run(
            root,
            "refined",
            solver="SIMION",
            steps=80,
            handoff_ids=all_ids,
            bundle_root=self.primary_bundle,
        )
        for manifest_path in (baseline, refined):
            run_root = manifest_path.parent
            unused_model = run_root / "results" / "unused_large_model.mph"
            unused_log = run_root / "results" / "unused_solver.log"
            unused_model.write_bytes(b"M" * (2 * 1024 * 1024))
            unused_log.write_text("unused diagnostic log\n", encoding="utf-8")
            document = json.loads(manifest_path.read_text(encoding="utf-8"))
            document["outputs"].extend(
                (record(unused_model), record(unused_log))
            )
            manifest_path.write_text(json.dumps(document), encoding="utf-8")
        closure = root / "closure"
        copies = [
            self.copy_portable_closure(
                baseline,
                closure / "baseline",
            ),
            self.copy_portable_closure(
                refined,
                closure / "refined",
            ),
        ]
        for completed in copies:
            self.assertEqual(completed.returncode, 0, completed.stderr)
        manifests = [
            Path(completed.stdout.splitlines()[-1])
            for completed in copies
        ]
        for manifest_path in manifests:
            verified = subprocess.run(
                [
                    sys.executable,
                    "-c", "from msplatform.execution.manifest_verification import main; main()",
                    str(manifest_path),
                    "--require-status",
                    "success",
                    "--require-project",
                    "rf_multipole_ion_optics",
                ],
                cwd=REPO_ROOT,
                timeout=30,
                capture_output=True,
                check=False,
                encoding="utf-8",
            )
            self.assertEqual(verified.returncode, 0, verified.stderr)
            document = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            self.assertEqual(
                set(document["inputs"]),
                {
                    "particle_table",
                    "consumed_particle_table",
                    "source_ion11",
                    "source_canonical10",
                    "particle_bundle_metadata",
                    "particle_source_family",
                    "particle_source_distribution",
                    "resolved_design",
                    "interface_contract",
                    "mode",
                    "numerical_contract",
                    "frozen_python_package_support",
                    "frozen_python_code_001",
                },
            )
            self.assertEqual(
                {Path(record["path"]).name for record in document["outputs"]},
                {
                    "particle_state.csv",
                    "solver_summary.json",
                    "summary.json",
                },
            )
            paths = [
                document["run_config"]["path"],
                document["portable_closure"]["source_run_identity"]["path"],
                *[record["path"] for record in document["inputs"].values()],
                *[record["path"] for record in document["outputs"]],
            ]
            for path in paths:
                self.assertTrue(
                    resolved_path_is_within(
                        Path(path),
                        closure,
                        strict=True,
                    ),
                    f"portable record escapes closure: {path}",
                )
            identity_path = Path(
                document["portable_closure"]["source_run_identity"]["path"]
            )
            identity = json.loads(identity_path.read_text(encoding="utf-8"))
            self.assertEqual(identity["role"], "portable_source_run_identity")
            self.assertNotIn("inputs", identity)
            self.assertNotIn("outputs", identity)
            bundle_path = Path(
                document["inputs"]["particle_bundle_metadata"]["path"]
            )
            bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
            relative_artifacts = [
                entry["relative_path"] for entry in bundle["artifacts"]
            ]
            artifact_targets = [
                (bundle_path.parent / relative).resolve()
                for relative in relative_artifacts
            ]
            self.assertEqual(
                len({relative.casefold() for relative in relative_artifacts}),
                len(relative_artifacts),
            )
            self.assertEqual(
                len({str(path).casefold() for path in artifact_targets}),
                len(artifact_targets),
            )
            self.assertTrue(all(path.is_file() for path in artifact_targets))
            evidence_text = (
                manifest_path.read_text(encoding="utf-8")
                + identity_path.read_text(encoding="utf-8")
            )
            for forbidden in (
                str(baseline.parent.resolve()),
                str(refined.parent.resolve()),
                "unused_large_model.mph",
                "unused_solver.log",
                "quad_monolithic.pa0",
                "quad_monolithic.pa1",
            ):
                self.assertNotIn(forbidden, evidence_text)
        copied_files = [
            path for path in closure.rglob("*") if path.is_file()
        ]
        self.assertFalse(
            any(path.suffix.lower() in {".mph", ".log"} for path in copied_files)
        )
        self.assertFalse(
            any(path.name.lower().startswith("quad_monolithic.pa")
                for path in copied_files)
        )
        for evidence_file in copied_files:
            if evidence_file.suffix.lower() == ".json":
                document = json.loads(
                    evidence_file.read_text(encoding="utf-8-sig")
                )
                values = iter_path_values(document)
            elif evidence_file.suffix.lower() == ".csv":
                values = [
                    value
                    for row in read_csv(evidence_file)
                    for key, value in row.items()
                    if value
                    and (
                        key.lower() in {"path", "file", "relative_path"}
                        or key.lower().endswith(("_path", "_dir"))
                    )
                ]
            else:
                continue
            for value in values:
                candidate = Path(value)
                resolved = (
                    candidate
                    if candidate.is_absolute()
                    else evidence_file.parent / candidate
                )
                self.assertTrue(
                    resolved_path_is_within(
                        resolved,
                        closure,
                        strict=False,
                    ),
                    f"{evidence_file}: external path value {value}",
                )
        (root / "baseline").rename(root / "baseline_removed")
        (root / "refined").rename(root / "refined_removed")
        output = root / "portable_result.json"
        census = root / "portable_census.csv"
        analysis_arguments = [
            sys.executable,
            "-I", "-c", RECORDED_COMPARISON_DRIVER,
            "--baseline-manifest",
            str(manifests[0]),
            "--refined-manifest",
            str(manifests[1]),
            "--contract",
            str(CONTRACT),
            "--comsol-numerics",
            str(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "comsol_solver_numerics.json"),
            "--simion-numerics",
            str(PROJECT_ROOT / "variants" / "quadrupole" / "config" / "simion_solver_numerics.json"),
            "--particle-count-policy",
            str(PARTICLE_COUNT_POLICY),
            "--output",
            str(output),
            "--census-output",
            str(census),
        ]
        result = subprocess.run(
            analysis_arguments,
            cwd=REPO_ROOT,
            timeout=120,
            capture_output=True,
            check=False,
            encoding="utf-8",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(output.read_text(encoding="utf-8"))["status"],
            "PASS",
        )
        baseline_document = json.loads(
            manifests[0].read_text(encoding="utf-8")
        )
        identity_path = Path(
            baseline_document["portable_closure"]["source_run_identity"]["path"]
        )
        original_identity = identity_path.read_bytes()
        tampered_bytes = original_identity.replace(
            b'"baseline"',
            b'"tampered"',
            1,
        )
        self.assertNotEqual(tampered_bytes, original_identity)
        identity_path.write_bytes(tampered_bytes)
        tampered_hash = subprocess.run(
            analysis_arguments,
            cwd=REPO_ROOT,
            timeout=120,
            capture_output=True,
            check=False,
            encoding="utf-8",
        )
        self.assertNotEqual(tampered_hash.returncode, 0)
        self.assertIn("source-run identity SHA-256 changed", tampered_hash.stderr)
        identity_path.write_bytes(original_identity)

        identity = json.loads(original_identity)
        identity["run"]["run_id"] = "tampered"
        identity_path.write_text(json.dumps(identity), encoding="utf-8")
        baseline_document["portable_closure"]["source_run_identity"] = record(
            identity_path
        )
        manifests[0].write_text(
            json.dumps(baseline_document),
            encoding="utf-8",
        )
        tampered_identity = subprocess.run(
            analysis_arguments,
            cwd=REPO_ROOT,
            timeout=120,
            capture_output=True,
            check=False,
            encoding="utf-8",
        )
        self.assertNotEqual(tampered_identity.returncode, 0)
        self.assertIn(
            "source-run identity differs from its closure",
            tampered_identity.stderr,
        )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_portable_source_closure_fails_when_required_file_is_missing(
        self,
    ) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        manifest_path = self.make_run(
            root,
            "missing_summary",
            solver="SIMION",
            steps=40,
            handoff_ids=set(range(1, self.particles + 1)),
            bundle_root=self.primary_bundle,
        )
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
        summary = next(
            Path(record["path"])
            for record in document["outputs"]
            if Path(record["path"]).name == "solver_summary.json"
        )
        summary.unlink()
        completed = self.copy_portable_closure(
            manifest_path,
            root / "closure",
        )
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("manifest output solver_summary is missing", completed.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_portable_copy_rejects_incomplete_or_ambiguous_evidence(
        self,
    ) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        cases = (
            ("missing_role", "Required input role is missing: resolved_design"),
            ("input_hash", "manifest input particle_table SHA-256 differs"),
            ("output_hash", "manifest output solver_summary SHA-256 differs"),
            (
                "duplicate_output",
                "Required output role solver_summary must resolve exactly once",
            ),
            (
                "duplicate_bundle",
                "Bundle artifact inventory contains a duplicate",
            ),
        )
        for case, expected in cases:
            with self.subTest(case=case):
                bundle_root = self.primary_bundle
                if case == "duplicate_bundle":
                    bundle_root = root / f"{case}_bundle"
                    shutil.copytree(self.primary_bundle, bundle_root)
                manifest_path = self.make_run(
                    root,
                    case,
                    solver="SIMION",
                    steps=40,
                    handoff_ids=set(range(1, self.particles + 1)),
                    bundle_root=bundle_root,
                )
                document = json.loads(
                    manifest_path.read_text(encoding="utf-8")
                )
                if case == "missing_role":
                    del document["inputs"]["resolved_design"]
                elif case == "input_hash":
                    document["inputs"]["particle_table"]["sha256"] = "0" * 64
                elif case == "output_hash":
                    summary_record = next(
                        item
                        for item in document["outputs"]
                        if Path(item["path"]).name == "solver_summary.json"
                    )
                    summary_record["sha256"] = "0" * 64
                elif case == "duplicate_output":
                    summary_record = next(
                        item
                        for item in document["outputs"]
                        if Path(item["path"]).name == "solver_summary.json"
                    )
                    document["outputs"].append(dict(summary_record))
                else:
                    metadata_path = Path(
                        document["inputs"]["particle_bundle_metadata"]["path"]
                    )
                    metadata = json.loads(
                        metadata_path.read_text(encoding="utf-8")
                    )
                    metadata["artifacts"][1]["relative_path"] = (
                        metadata["artifacts"][0]["relative_path"]
                    )
                    metadata_path.write_text(
                        json.dumps(metadata),
                        encoding="utf-8",
                    )
                    document["inputs"]["particle_bundle_metadata"] = record(
                        metadata_path
                    )
                manifest_path.write_text(
                    json.dumps(document),
                    encoding="utf-8",
                )
                completed = self.copy_portable_closure(
                    manifest_path,
                    root / f"{case}_closure",
                )
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(expected, completed.stderr)

    def test_analyzer_reuses_neutral_particle_state_core(self) -> None:
        analyzer = (
            REPO_ROOT / "src/msplatform/components/rf_multipole/numerical_convergence.py"
        ).read_text(encoding="utf-8")
        self.assertIn("msplatform.analysis.particle_state_comparison", analyzer)
        self.assertNotIn("def load_event_table", analyzer)
        self.assertNotIn("def aggregate_handoff", analyzer)
        self.assertNotIn("math.hypot", analyzer)

    def test_comsol_solver_summary_records_mesh_element_count(self) -> None:
        builder = (
            PROJECT_ROOT.parents[3]
            / "src/msplatform/adapters/comsol/matlab"
            / "solve_deterministic_rf_quadrupole_particles.m"
        ).read_text(encoding="utf-8")
        self.assertIn("'mesh_elements_total',sum(mi.numelem)", builder)


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows Store worker required")
class MassResponseStoreWorkerTests(unittest.TestCase):
    def make_fixture(self, root: Path, *, typed_solvers: frozenset[str] = frozenset()):
        from msplatform.results import rf_mass_filter_response

        store = ArtifactStore(root / "store")
        stages = root / "stages.json"
        stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={
            "rf_mass_response_comparison": dict(limits=dict(
                wall_clock_seconds=300, transient_run_directory_bytes=268435456,
                process_tree_working_set_bytes=2147483648,
                minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=67108864, automatic_retry_count=0),
                artifact_retention=dict(policy_version=1, **{"class": "compact"}, reason=None))
        })), encoding="utf-8")
        deployment = root / "environment.json"
        deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=sys.executable, powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(root / "host.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")
        context = load_environment(deployment, workspace=root / "workspace", profile="test")
        mode_path = PROJECT_ROOT / "config/modes/quadrupole_mass_filter_reference.json"
        mode = json.loads(mode_path.read_text(encoding="utf-8"))
        solver_masses = [float(value) for value in mode["mass_scan_spec"]["paired_source_masses_Th"]]
        l1_masses = [94.0 + 0.5 * index for index in range(29)]
        common_sources = {
            "baseline": PROJECT_ROOT / "variants/quadrupole/config/baseline.json",
            "mode": mode_path,
            "resolved_design": PROJECT_ROOT / "variants/quadrupole/config/resolved_design_mass_filter.json",
            "interface_contract": PROJECT_ROOT / "variants/quadrupole/config/interface_contract.json",
            "comsol_solver_numerics": PROJECT_ROOT / "variants/quadrupole/config/comsol_solver_numerics.json",
            "numerical_contract": PROJECT_ROOT / "variants/quadrupole/config/simion_solver_numerics.json",
            "source": PROJECT_ROOT / "variants/quadrupole/config/official_particle_source.json",
            "runner": REPO_ROOT / "src/msplatform/applications/rf_mass_filter_l1.py",
            "l0_reference": PROJECT_ROOT / "variants/quadrupole/config/baseline.json",
        }
        common_inputs = {
            "COMSOL": ("baseline", "mode", "resolved_design", "interface_contract", "comsol_solver_numerics"),
            "SIMION": ("baseline", "mode", "resolved_design", "interface_contract", "numerical_contract"),
            "L1": ("baseline", "mode", "resolved_design", "source", "runner", "l0_reference"),
        }
        for solver in ("COMSOL", "SIMION", "L1"):
            names = [solver.lower()]
            if solver == "SIMION":
                names.append("simion_mismatch")
            for name in names:
                with store.inplace_asset("native_stage", "response-fixture:" + name,
                                         retention="preserve", run_id=name) as (_asset, destination, _claim, seal):
                    run = destination / "runs" / name
                    inputs_dir = run / "inputs"
                    results_dir = run / "results"
                    inputs_dir.mkdir(parents=True)
                    results_dir.mkdir()
                    inputs = {}
                    for role in common_inputs[solver]:
                        target = inputs_dir / (role + common_sources[role].suffix)
                        if role == "baseline" and name == "simion_mismatch":
                            target.write_text('{"mismatch":true}', encoding="utf-8")
                        else:
                            shutil.copy2(common_sources[role], target)
                        inputs[role] = str(target)
                    ion = inputs_dir / "source.ion"
                    ion.write_text((PROJECT_ROOT / "variants/quadrupole/config/particles/official_fixed_100.ion").read_text(encoding="utf-8") * 10,
                                   encoding="utf-8")
                    if solver in {"COMSOL", "SIMION"}:
                        inputs["source_ion11"] = str(ion)
                    for role in ({"COMSOL": ("particle_cases", "scan_execution"),
                                  "SIMION": ("mass_scan_ion11", "mass_scan_metadata"), "L1": ()}[solver]):
                        target = inputs_dir / (role + ".json")
                        target.write_text("{}", encoding="utf-8")
                        inputs[role] = str(target)
                    response = results_dir / {"COMSOL": "mass-response__comsol.csv",
                        "SIMION": "mass-response__simion.csv", "L1": "mass-response__finite-length.csv"}[solver]
                    write_response(response, l1_masses if solver == "L1" else solver_masses,
                                   particles=100 if solver == "L1" else 1000)
                    metrics = results_dir / {"COMSOL": "mass-filter__comsol-functional-metrics.json",
                        "SIMION": "mass-filter__simion-functional-metrics.json", "L1": "mass-filter__functional-metrics.json"}[solver]
                    metric_values = dict(schema_version=1,
                        role={"COMSOL": "rf_quadrupole_comsol_mass_filter_functional_metrics",
                              "SIMION": "rf_quadrupole_simion_mass_filter_functional_metrics",
                              "L1": "quadrupole_mass_filter_l1_metrics"}[solver],
                        status="PASS", **({
                        "particle_count_per_mass": 100} if solver == "L1" else {"particles_per_mass": 1000}))
                    if solver in typed_solvers:
                        samples = [dict(mass_Th=mass, particles=int(row["particles"]), transmitted=int(row["transmitted"]),
                            transmission_fraction=float(row["transmission_fraction"]))
                            for mass, row in rf_mass_filter_response.read_recorded_response_csv(response).items()]
                        table = results_dir / rf_mass_filter_response.FILENAMES[solver]
                        reference = rf_mass_filter_response.write_response_samples(table, samples, solver=solver)
                        response.unlink()
                        response = table
                        metric_values.update(schema_version=2, response_samples=reference,
                            sampled_response_analysis={"sample_count": len(samples)})
                    metrics.write_text(json.dumps(metric_values), encoding="utf-8")
                    summary = results_dir / "summary.json"
                    summary.write_text(json.dumps(dict(role="quadrupole_mass_filter_l1_run_summary" if solver == "L1" else "mass_filter_source_summary",
                        status="success")), encoding="utf-8")
                    config = run / "run_config.json"
                    config.write_text(json.dumps(dict(schema_version=1,
                        role={"COMSOL": "rf_quadrupole_comsol_mass_filter_run_config",
                              "SIMION": "rf_quadrupole_simion_mass_filter_run_config",
                              "L1": "rf_quadrupole_mass_filter_l1_run_config"}[solver],
                        run_id=name, project="rf_multipole_ion_optics", mode="mass_filter_reference",
                        project_root=str(run), inputs=inputs)), encoding="utf-8")
                    (run / "run_manifest.json").write_text(json.dumps(dict(schema_version=1,
                        role="simulation_run_manifest", status="success", run_id=name,
                        project="rf_multipole_ion_optics", mode="mass_filter_reference", run_config=record(config),
                        inputs={role: record(Path(path)) for role, path in inputs.items()},
                        outputs=[record(path) for path in (response, metrics, summary)])), encoding="utf-8")
                    seal()
        return store, context

    def test_three_store_sources_execute_real_response_worker(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, private_host_environment(), clear=True):
            root = Path(temporary)
            store, context = self.make_fixture(root, typed_solvers=frozenset({"COMSOL", "SIMION"}))
            run_id = "20261129_140000__analysis__python__rf-store-response"
            output = root / "response-result.json"
            invocation = subprocess.run([*_checkout_cli(),
                "rf-response-comparison", "--run-id", run_id,
                "--comsol-manifest", str(_store_manifest(store, "comsol")),
                "--simion-manifest", str(_store_manifest(store, "simion")),
                "--l1-manifest", str(_store_manifest(store, "l1")),
                "--execution-environment", str(root / "environment.json"), "--environment-profile", "test",
                "--workspace", str(context.workspace), "--artifact-root", str(store.root), "--output", str(output)],
                cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=340, check=False)
            self.assertEqual(invocation.returncode, 0, invocation.stdout + invocation.stderr)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "success")
            with store._db() as db:
                asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
            run = store.asset_status(asset)["path"] / "runs" / run_id
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(summary["decision_status"], "NOT_EVALUATED")
            self.assertTrue((run / "results/mass-response__l0-l1-simion-comsol.png").is_file())
            from msplatform.results.rf_response_comparison import RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME, read_response_samples
            report_path = run / "results" / RESPONSE_REPORT_FILENAME
            report = json.loads(report_path.read_text(encoding="utf-8"))
            samples = read_response_samples(report_path.parent, report["response_product"])
            self.assertEqual(samples.num_rows, 43)
            self.assertTrue(all("mass_samples_Th" not in solver and "transmission_fraction_samples" not in solver
                for solver in report["sampled_response_analysis"].values()))
            self.assertTrue((report_path.parent / RESPONSE_FILENAME).is_file())
            self.assertFalse(any(report_path.parent.glob("*.csv")))
            exported = root / "response.csv"
            export = subprocess.run([*_checkout_cli(), "results", "export-csv",
                "--kind", "rf-mass-response", "--reference", str(report_path), "--output", str(exported),
                "--artifact-root", str(store.root)], cwd=root, capture_output=True, text=True, encoding="utf-8",
                timeout=60, check=False)
            self.assertEqual(export.returncode, 0, export.stdout + export.stderr)
            self.assertEqual(len(exported.read_text(encoding="utf-8").splitlines()), 44)
            completion = json.loads((run / "results/execution_completion.json").read_text(encoding="utf-8"))
            self.assertEqual([operation["operation_id"] for operation in completion["writer_completion"]["operations"]],
                ["portable-source-records"])
            self.assertNotIn("sampled_response_analysis", summary)
            with store._db() as db:
                source_assets = {source: db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                    (source,)).fetchone()[0] for source in ("comsol", "simion", "l1")}
            for source, source_asset in source_assets.items():
                self.assertFalse((_store_manifest(store, source).parent / ".run_terminal_publication.lock").exists())
                with store.claim_verified(source_asset):
                    pass

    def test_three_store_source_identity_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict(os.environ, private_host_environment(), clear=True):
            root = Path(temporary)
            store, context = self.make_fixture(root)
            run_id = "20261129_140001__analysis__python__rf-store-response-mismatch"
            with self.assertRaisesRegex(ValueError, "source baseline identities differ"):
                request = RFMassResponseComparisonRequest(_store_manifest(store, "comsol"),
                    _store_manifest(store, "simion_mismatch"), _store_manifest(store, "l1"))
                calculate(request, run_id=run_id, context=context, artifact_store=store)
            self.assertIsNone(_store_manifest(store, run_id))


if __name__ == "__main__":
    unittest.main()
