"""Thin finite COMSOL owner tests; native execution is never invoked."""

from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.contracts.test_support import run_artifact_workflow as workflow_fixture

REPO = Path(__file__).resolve().parents[4]
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 required")
class ComsolOwnerFinalizationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = workflow_fixture.RunArtifactWorkflowFixture()

    def test_normal_public_prepare_and_optional_family_reach_only_inert_native_boundary(self):
        # The entire normal scripts execute; only the actual native process boundary is inert.
        from msplatform.execution.capacity_ledger import initialize_capacity_ledger
        from msplatform.execution.inputs import enumerate_python_sources
        from tests.contracts.test_support.host_cpu import install_controlled_cpu_snapshot
        import hashlib

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            # Copy original production authors, not already frozen run outputs.
            # The real public CLI still resolves and freezes its own inputs.
            areas = ("src/msplatform/components/rf_multipole",)
            selected = set(enumerate_python_sources(REPO, package_roots=areas))
            selected.update(enumerate_python_sources(
                REPO, package_roots=("src/msplatform",), provider_root="src/msplatform",
                resource_suffixes=(".schema.json",),
            ))
            excluded = {"tests", "test_support", "testing_support", "docs",
                        "history", "generated", "__pycache__", "assets"}
            for area in areas:
                for path in (REPO / area).rglob("*"):
                    relative = path.relative_to(REPO)
                    if (path.is_file() and path.suffix in {".ps1", ".json", ".m", ".lua", ".csv"}
                            and not path.name.startswith("test_")
                            and not any(part in excluded for part in relative.parts)):
                        selected.add(relative.as_posix())
            selected.add("config/project_registry.json")
            selected.add("src/msplatform/components/rf_multipole/family_contract.json")
            # Keep the project's explicitly bound retired identities without
            # copying historical implementations or unrelated scientific assets.
            descriptor = REPO / "src/msplatform/components/rf_multipole/config/project.json"
            selected.update(row["path"] for row in json.loads(
                descriptor.read_text(encoding="utf-8"))["retired_project_descriptors"])
            for relative in sorted(selected):
                target = source / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / relative, target)
            from tests.contracts.test_support.run_artifact_workflow import copy_scientific_core

            copy_scientific_core(REPO, source)
            # The normal CLI freezes the installed launcher, including its
            # resolver; the inert process boundary must receive real argv.
            launcher = source / "src/msplatform/backends/comsol/launcher"
            launcher.mkdir(parents=True, exist_ok=True)
            for original in (REPO / "src/msplatform/backends/comsol/launcher").glob("*.ps1"):
                shutil.copyfile(original, launcher / original.name)
            comsol_root = root / "TEST_ONLY_COMSOL"
            executable = comsol_root / "bin/win64/comsolmphserver.exe"
            executable.parent.mkdir(parents=True)
            executable.write_text("TEST_ONLY_NEVER_EXECUTED", encoding="utf-8")
            matlab_root = root / "TEST_ONLY_MATLAB"
            matlab_root.mkdir()
            install_controlled_cpu_snapshot(REPO, source)
            policy = source/"src/msplatform/execution/resources/artifact_capacity_policy.json"
            policy_document = json.loads(policy.read_text(encoding="utf-8"))
            # The family arm declares up to 4 GiB total new commitment.
            # A fixed 8 GiB fixture ceiling includes 4 GiB of metadata/headroom;
            # this is admission bookkeeping, not allocated payload or solver RAM.
            policy_document.update(target_gib=8, minimum_free_gib=0)
            policy.write_text(json.dumps(policy_document), encoding="utf-8")
            budget = source / "src/msplatform/components/rf_multipole/variants/quadrupole/config/bare_transport_budget.json"
            document = json.loads(budget.read_text(encoding="utf-8-sig"))
            document["pilot_authorization"]["authorized"] = True
            budget.write_text(json.dumps(document), encoding="utf-8")
            venv = root / "venv"
            subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(venv)],
                           cwd=root, check=True, capture_output=True, timeout=120)
            python = venv / "Scripts/python.exe"
            runtime_path = root / "resolved_runtime.json"
            from msplatform.workflows.rf_runtime_profiles import resolve_runtime_profile
            runtime_path.write_text(json.dumps(resolve_runtime_profile(
                source, "rf_multipole_ion_optics", "quadrupole_no_acceleration_full_length")), encoding="utf-8")
            stages = root / "stages.json"
            stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={})), encoding="utf-8")
            deployment = root / "environment.json"
            deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
                tools=dict(python=str(python), powershell=PWSH),
                policy=dict(host_state_path=str(root / "host.sqlite3")),
                profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")
            store_root = root / "store"
            artifacts = root / "artifacts"
            artifacts.mkdir()
            initialize_capacity_ledger(artifacts, objects=[])
            support = source / "src/msplatform/execution/resources/resource_process_support.ps1"
            with support.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(r"""
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList)
 [ordered]@{run_dir=$RunDir;metadata=$env:MULTIPOLE_L3_PARTICLE_SOURCE_METADATA;native_started=$false}|ConvertTo-Json|Set-Content -LiteralPath $env:P4_BOUNDARY_PATH -Encoding utf8
 throw 'P4_INERT_NATIVE_BOUNDARY_NO_PROCESS_STARTED'
}
""")
            shutil.copytree(source / "src/msplatform", venv / "Lib/site-packages/msplatform")
            original_source = source / "src/msplatform/components/rf_multipole/config/sources/rf_multipole_family_mother_sample_v1_100.csv"
            family = root / "family.json"
            family.write_text(json.dumps({"schema_version": 1, "operating_points": {
                "fixture": {"mass_amu": 100, "charge_state": 1,
                            "kinetic_energy_eV": {"distribution": "uniform", "min": 0, "max": 100}}}}), encoding="utf-8")
            for family_enabled in (False, True):
                with self.subTest(family=family_enabled):
                    boundary = root / ("family_boundary.json" if family_enabled else "plain_boundary.json")
                    run_id = "20261031_09000" + str(int(family_enabled)) + "__test__comsol__p4-normal"
                    command = [str(python), "-m", "msplatform.workflows.rf_native_transport", "finite-comsol",
                               "--workspace", str(root / "workspace"), "--execution-environment", str(deployment),
                               "--environment-profile", "test", "--artifact-root", str(store_root),
                               "-ResolvedRuntimeProfilePath", str(runtime_path)]
                    if family_enabled:
                        command += ["-ProjectId", "rf_multipole_ion_optics",
                                    "-DesignProfileId", "quadrupole_no_acceleration_full_length",
                                    "-ParticleSourcePath", str(original_source), "-EngineeringBudgetPath", str(budget),
                                    "-SourceFamilyPath", str(family), "-OperatingPointId", "fixture",
                                    "-WorkingRegionMaximumElementSizeMm", "0.5"]
                    command += ["-RuntimeProfileId", "quadrupole_no_acceleration_full_length",
                                "-RunId", run_id, "-PythonExe", str(python)]
                    environment = dict(os.environ, MASS_SPECTROMETRY_ARTIFACT_ROOT=str(artifacts),
                                       MASS_SPECTROMETRY_EXECUTION_ROOT=str(root / "exec"),
                                       MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(root / "host.sqlite3"),
                                       P4_BOUNDARY_PATH=str(boundary))
                    environment.update(COMSOL_64_ROOT=str(comsol_root),
                                       MATLAB_R2025B_ROOT=str(matlab_root))
                    environment.pop("PYTHONPATH", None)
                    for name in ("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",
                                 "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID",
                                 "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE"):
                        environment.pop(name, None)
                    try:
                        outcome = subprocess.run(command, cwd=root, env=environment, capture_output=True,
                                                 text=True, encoding="utf-8", errors="replace", timeout=300)
                    except subprocess.TimeoutExpired as error:
                        for stream in ("stdout", "stderr"):
                            partial = getattr(error, stream)
                            if isinstance(partial, bytes):
                                partial = partial.decode("utf-8", errors="replace")
                            print(f"RF_PREPARE_TIMEOUT_PARTIAL_{stream.upper()}={partial or ''}", file=sys.stderr, flush=True)
                        raise
                    self.assertNotEqual(outcome.returncode, 0)
                    self.assertIn("SOFTWARE_FIXTURE_CPU CONTROLLED=0", outcome.stdout + outcome.stderr)
                    self.assertIn("HOST_RESOURCE=ACQUIRED ROLE=COMSOL STAGE=prepare", outcome.stdout + outcome.stderr)
                    self.assertIn("P4_INERT_NATIVE_BOUNDARY_NO_PROCESS_STARTED", outcome.stdout + outcome.stderr)
                    self.assertFalse(json.loads(boundary.read_text(encoding="utf-8-sig"))["native_started"])
                    from msplatform.storage import ArtifactStore
                    store = ArtifactStore(store_root)
                    with store._db() as db:
                        asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
                    run = store.asset_status(asset)["path"] / "runs" / run_id
                    config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
                    self.assertEqual(Path(config["inputs"]["particle_source"]).read_bytes(), original_source.read_bytes())
                    self.assertEqual(Path(config["inputs"]["engineering_budget"]).read_bytes(), budget.read_bytes())
                    metadata = json.loads(Path(config["inputs"]["particle_source_metadata"]).read_text(encoding="utf-8-sig"))
                    if family_enabled:
                        self.assertEqual(Path(config["inputs"]["particle_source_family"]).read_bytes(), family.read_bytes())
                        self.assertEqual(metadata["operating_point_binding"]["source_family_sha256"], hashlib.sha256(family.read_bytes()).hexdigest().upper())
                    else:
                        self.assertIsNone(config["inputs"]["particle_source_family"])
                        self.assertIsNone(metadata["operating_point_binding"])
                    self.assertFalse(list(run.rglob("*.mph")))



if __name__ == "__main__":
    unittest.main()
