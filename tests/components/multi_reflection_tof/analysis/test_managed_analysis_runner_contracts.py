"""Table-driven source contracts for lightweight MR-TOF analysis runners."""

from __future__ import annotations

import unittest
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
POWERSHELL_UTF8 = "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);\n"


CASES = {
    "freeze_bunch_schedule": {
        "path": "src/msplatform/applications/resources/freeze_bunch_pulse_schedule_action.ps1",
        "session": False,
        "required": (
            "[Parameter(Mandatory)][string]$PackagePath",
            "BunchSourceRunManifest",
            "StaticPilotRunManifest",
            "$GuardUs=[double]$actionInputs['GuardUs']",
            "PulseOffTimeUs",
            "--require-mode deterministic_bunch_source_materialization",
            "Get-VerifiedOutputRecord",
            "static pilot trial receipt",
            "static pilot log",
            "Copy-VerifiedRunInput",
            "pulse_off_time_us=$PulseOffTimeUs",
            "$actionInputs['PulseOffTimeUs']",
            "caller_common_envelope_verified_against_this_cohort",
            "mr_bunch_source",
            "'--package',$PackagePath",
            "bunch_global_pulse_schedule.json",
            "solver_execution='none'",
        ),
        "forbidden": ("simion.exe", "run_iob", "refine"),
    },
    "single_center_timestep": {
        "path": "src/msplatform/applications/resources/single_center_timestep_convergence_action.ps1",
        "session": False,
        "required": (
            "[Parameter(Mandatory)][string]$PackagePath",
            "RunManifestPaths",
            "msplatform.execution.manifest_verification",
            "--require-mode finite_3d_two_prism_voltage_trial",
            "Copy-VerifiedRunInput",
            "single_center_timestep_convergence",
            "acceptance_threshold=$null",
        ),
        "forbidden": ("SIMION.exe", "refine"),
    },
}


class ManagedAnalysisRunnerContractTests(unittest.TestCase):
    def test_powershell_utf8_diagnostics_override_legacy_console_encoding(self) -> None:
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required")
        legacy = "[Console]::OutputEncoding=[Text.Encoding]::GetEncoding(936);"
        failure = "throw ('IDENTITY_REJECTED '+[char]0x6D4B+[char]0x8BD5)"
        for reset in (False, True):
            with self.subTest(utf8_reset=reset):
                result = subprocess.run(
                    [shell, "-NoProfile", "-NonInteractive", "-Command",
                     legacy + (POWERSHELL_UTF8 if reset else "") + failure],
                    cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    timeout=30, check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                if reset:
                    self.assertIn("IDENTITY_REJECTED \u6d4b\u8bd5", result.stdout.decode("utf-8"))
                else:
                    with self.assertRaises(UnicodeDecodeError):
                        result.stdout.decode("utf-8")

    def test_candidate_diagnostic_checks_actual_flight_identity(self) -> None:
        shell = shutil.which("pwsh")
        if shell is None:
            self.skipTest("PowerShell 7 is required for the production identity regression")
        source = (PROJECT.parents[3] / "src/msplatform/applications/resources/mr_workpoint_assessment.ps1").read_text(encoding="utf-8-sig")
        start = source.index("$manifestData=Get-Content")
        check = source[start:source.index("$standardName=", start)]
        valid = {"status": "success", "project": "instrument_assembly", "mode": "oa_mr"}
        with TemporaryDirectory() as temporary:
            manifest = Path(temporary) / "run_manifest.json"
            for field in (None, "mixed_owner", "mixed_mode", "status", "project", "mode"):
                with self.subTest(changed_field=field):
                    document = dict(valid)
                    if field == "mixed_owner":
                        document["project"] = PROJECT.name
                    elif field == "mixed_mode":
                        document["mode"] = "finite_3d_two_prism_voltage_trial"
                    elif field is not None:
                        document[field] = "wrong_identity"
                    manifest.write_text(json.dumps(document), encoding="utf-8")
                    script = (
                        POWERSHELL_UTF8
                        + "Set-StrictMode -Version Latest; $ErrorActionPreference='Stop'\n"
                        + "$FlightManifest='" + str(manifest).replace("'", "''") + "'\n"
                        + "$flightRun=Split-Path -Parent $FlightManifest;"
                        + "function Protect-MrtofCandidateSourceRun {param($RunPath)};"
                        + check + "Write-Output 'IDENTITY_ACCEPTED'"
                    )
                    result = subprocess.run(
                        [shell, "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        text=True, encoding="utf-8", timeout=30, check=False,
                    )
                    if field is None:
                        self.assertEqual(result.returncode, 0, result.stdout)
                        self.assertEqual(result.stdout.strip(), "IDENTITY_ACCEPTED")
                    else:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertNotIn("IDENTITY_ACCEPTED", result.stdout)
                        self.assertIn("Source diagnostic requires a successful MRTOF flight manifest.", result.stdout)

    def test_default_contracts_resolve_beside_the_installed_runner_resources(self) -> None:
        resources = PROJECT.parents[3] / "src/msplatform/applications/resources"
        theory = (resources / "mr_theory_action.ps1").read_text(encoding="utf-8-sig")
        assessment = (resources / "mr_workpoint_assessment.ps1").read_text(encoding="utf-8-sig")
        packaged_default = "Join-Path $packageRoot 'components\\multi_reflection_tof\\config\\mr_physical_model_v2.json'"
        # Exact-K / Stripe may use the installed baseline; assessment must
        # consume the selected, owner-bound workpoint contract instead.
        self.assertEqual(theory.count(packaged_default), 1)
        self.assertIn("if ($ContractPath)", theory)
        self.assertIn("Resolve-Path -LiteralPath $ContractPath", theory)
        self.assertNotIn(packaged_default, assessment)
        self.assertIn("Join-Path $WorkpointRun 'inputs/contract.json'", assessment)
        self.assertIn("if(-not$numericalContractPath){$numericalContractPath=$contractPath}", assessment)
        for source in (theory, assessment):
            self.assertNotIn("Join-Path $PSScriptRoot '..\\..\\src", source)

    def test_exact_k_current_model_archive_is_named_by_its_actual_role(self) -> None:
        source = (PROJECT.parents[3] / "src/msplatform/applications/resources/mr_theory_action.ps1").read_text(encoding="utf-8-sig")
        self.assertIn("-Destination (Join-Path $inputDir 'mr_physical_model_v2.json')", source)
        self.assertIn("$configuration.inputs.physical_model = Copy-VerifiedRunInput", source)
        self.assertNotIn("simion_candidate_two_zone.json", source)
        self.assertNotIn("candidate_contract = $frozenContract", source)
        self.assertIn("$worker = 'msplatform.applications.mr_exact_k'", source)
        self.assertIn("'--package', $PackagePath", source)

    def test_runners_require_explicit_context_and_use_isolated_installed_python(self) -> None:
        runners = [case["path"] for case in CASES.values() if case.get("session") is not False]
        for runner in runners:
            with self.subTest(runner=runner):
                source = (PROJECT.parents[3] / runner).read_text(encoding="utf-8-sig")
                for parameter in ("WorkspaceRoot", "ArtifactRoot", "PythonExe"):
                    self.assertIn(f"[Parameter(Mandatory)][string]${parameter}", source)
                for forbidden in (".venv", "PYTHONPATH", "SIMULATION_PYTHON_EXE", "Get-RunPythonImportRoots"):
                    self.assertNotIn(forbidden, source)
                self.assertIn("from pathlib import Path;import msplatform", source)
                self.assertIn("run_artifact_support.ps1", source)

    def test_runner_contract_matrix(self) -> None:
        for name, case in CASES.items():
            with self.subTest(case=name):
                source = (PROJECT.parents[3] / case["path"]).read_text(encoding="utf-8-sig")
                for token in case["required"]:
                    self.assertIn(token, source, token)
                if name == "freeze_bunch_schedule":
                    application = (PROJECT.parents[3] / "src/msplatform/applications/mr_bunch_source.py").read_text(
                        encoding="utf-8-sig"
                    )
                    self.assertIn("pulse_off_time_us=params.get('PulseOffTimeUs')", application)
                    self.assertNotIn("--pulse-off-time-us", source)
                if case.get("session") is True:
                    for token in (
                        "Enter-ArtifactWorkflowCapacitySession",
                        "Update-ArtifactWorkflowCapacitySession",
                        "Exit-ArtifactWorkflowCapacitySession",
                        "-RemainingCommittedNewBytes 0",
                    ):
                        self.assertIn(token, source, token)
                lowered = source.lower()
                for token in case["forbidden"]:
                    haystack = lowered if token.lower() == token else source
                    self.assertNotIn(token, haystack, token)

if __name__ == "__main__":
    unittest.main()
