from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
INTERFACE_RUNNER = (
    REPO_ROOT / "src/msplatform/workflows/resources/run_simion.ps1"
)
MASS_FILTER_RUNNER = (
    REPO_ROOT / "src/msplatform/workflows/resources/run_mass_filter_simion.ps1"
)
MASS_FILTER_WORKFLOW = REPO_ROOT / "src/msplatform/workflows/rf_mass_filter"
SAME_SOLVER_WORKFLOW = REPO_ROOT / "src/msplatform/workflows/resources"
SIMION_CONFIG_CORE = REPO_ROOT / "src/msplatform/workflows/resources/simion_run_config.ps1"
SIMION_EXECUTION_SUPPORT = (
    REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_execution.ps1"
)
RUNTIME_ROOT = REPO_ROOT / "src/msplatform/workflows/resources"
RUN_ARTIFACT_SUPPORT = REPO_ROOT / "src" / "msplatform" / "execution" / "resources" / "run_artifact_support.ps1"
SHARED_SIMION_LUA = REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_transport.lua"
EXECUTION_PROFILES = PROJECT_ROOT / "config" / "execution_profiles.json"
OFFICIAL_RESOLVED = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_official.json"
MASS_FILTER_RESOLVED = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_mass_filter.json"
INTERFACE_MODE = (
    PROJECT_ROOT / "config" / "modes" / "quadrupole_transport_interface_readiness.json"
)
MASS_FILTER_MODE = PROJECT_ROOT / "config" / "modes" / "quadrupole_mass_filter_reference.json"
INTERFACE_CONTRACT = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_contract.json"
SIMION_SOLVER_NUMERICS = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "simion_solver_numerics.json"
SIMION_GEM = REPO_ROOT / "src/msplatform/adapters/simion/resources/quad_monolithic.gem"
PAIRED_BUNDLE_CORE = REPO_ROOT / "src/msplatform/components/rf_multipole/paired_particle_source_bundle.py"
INTERFACE_SOURCE_POLICY = (
    REPO_ROOT
    / "src/msplatform/workflows/rf_interface_readiness/particle_source_policy.py"
)
INTERFACE_SOURCE_CLI = (
    REPO_ROOT
    / "src/msplatform/workflows/rf_interface_readiness/generate_particle_table.py"
)

DEDICATED_RUNNERS = (INTERFACE_RUNNER, MASS_FILTER_RUNNER)
CONDITIONAL_LUA_FIELDS = {
    "mechanical_exit_csv",
    "mechanical_exit_plane_mm",
    "mechanical_exit_aperture_radius_mm",
    "mechanical_exit_guard_mm",
}
LATE_LUA_FIELDS = {"mode", "operating_point", "summary_json"}
PHYSICAL_PROFILE_SWITCHES = {
    "axialvoltagev",
    "dcamplitudev",
    "detectorradiusmm",
    "detectorvoltagev",
    "entrancevoltagev",
    "exitvoltagev",
    "frequencyhz",
    "handoffplanemm",
    "rfpeakv",
    "rodzmaxmm",
    "rodzminmm",
    "waveform",
}
NUMERICAL_OVERRIDE_SWITCHES = {"rfstepsperperiod", "trajectoryquality"}
DEDICATED_SIMION_PROFILE_IDS = {
    "quadrupole_transport_interface_readiness_candidate",
    "quadrupole_mass_filter_simion_functional_reference",
}
CONFIG_CORE_FUNCTIONS = {
    "Write-RfSimionPreparedFlyIdentity",
    "Get-VerifiedRfSimionWaveform",
    "Get-VerifiedRfSimionResolvedSha256",
    "Assert-RfSimionLuaConfigContract",
    "Assert-RfSimionEqualLength",
    "Get-RfSimionRequiredProperty",
    "Get-RfSimionRequiredFiniteNumber",
    "Get-RfSimionNumericsQualification",
    "New-RfSimionCoreRunConfig",
    "ConvertTo-RfSimionLuaLongString",
    "ConvertTo-RfSimionLuaConfig",
}
EXECUTION_SUPPORT_FUNCTIONS = {
    "Get-RfSimionStoppedWriterCompletion",
    "New-RfSimionLayoutSeedCompanion",
    "Remove-RfSimionLayoutSeedCompanion",
    "Get-RfSimionPaBasisArguments",
    "Invoke-RfSimionPreparationProcess",
    "Set-RfSimionExecutionPhase",
    "Protect-RfSimionContinuationEvidence",
    "Get-RfSimionFlyArgumentIdentity",
    "Write-RfSimionPreparedBatchCompletion",
    "Initialize-RfSimionPaBasis",
    "Initialize-RfSimionPreparedBatch",
    "New-RfSimionFlyProcessSpecification",
    "Invoke-RfSimionParticleBatchWave",
    "Invoke-RfSimionAdaptiveBatchWave",
    "Update-RfSimionDispatchAfterInitialObservation",
}

RETIRED_RUN_ARTIFACT_FUNCTIONS = {
    "Invoke-ArtifactWorkflowCapacityAdmission",
    "Invoke-CanonicalCapacitySession",
    "Enter-ArtifactWorkflowCapacitySession",
    "Update-ArtifactWorkflowCapacitySession",
    "Exit-ArtifactWorkflowCapacitySession",
    "Write-TerminalRunRecord",
    "Get-RunPackageCopiedSourcePaths",
    "Resolve-RunSourceExecutionInputs",
    "New-RunSourceExecutionContext",
    "Remove-RunSourceExecutionContext",
    "New-RunPackage",
    "Remove-RunPackageExecutionAlias",
    "Complete-FailedRun",
}
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _parameter_block(source: str) -> str:
    return source[: source.index("Set-StrictMode")]


def _without_host_budget_role(source: str) -> str:
    # Exempt only the registered host budget command's fixed SIMION category.
    return re.sub(r"\bGet-HostResourceBudget -Role SIMION\b", "Get-HostResourceBudget SIMION", source)


def _powershell_functions(source: str) -> set[str]:
    return set(re.findall(r"(?im)^\s*function\s+([A-Za-z0-9_-]+)\b", source))


def _runtime_function_names() -> set[str]:
    return set().union(
        *(_powershell_functions(_read(path)) for path in RUNTIME_ROOT.glob("*.ps1"))
    )


class WorkflowArchitectureContractTests(unittest.TestCase):
    def test_native_spec_executes_the_frozen_config_and_kernel_environment(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is required for the SIMION process-wave contract")
        with tempfile.TemporaryDirectory() as temporary_directory:
            temporary_path = Path(temporary_directory)
            execution_path = str(SIMION_EXECUTION_SUPPORT).replace("'", "''")
            working_directory = str(temporary_path).replace("'", "''")
            command = f"""
. '{execution_path}'
$specification = New-RfSimionFlyProcessSpecification `
    -Name 'contract_wave' -SimionExe '{pwsh}' -CandidateDir '{working_directory}' `
    -IobPath 'candidate.iob' -Fly2Path 'particles.fly2' -RunConfigLua 'isolated_config.lua' `
    -IobReport 'iob_report.json' -LogDir '{working_directory}' `
    -TrajectoryQuality 20 -RfStepsPerPeriod 40 -RfDriveKernelPath 'frozen_rf_kernel.lua'
$specification.argument_list = @('-NoProfile', '-NonInteractive', '-Command', 'Write-Output $env:MULTIPOLE_SIMION_RUN_CONFIG_LUA; Write-Output $env:MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA')
$child=Start-Process -FilePath $specification.file_path -ArgumentList $specification.argument_list `
 -WorkingDirectory $specification.working_directory -Environment $specification.environment `
 -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $specification.stdout -RedirectStandardError $specification.stderr
Get-Content $specification.stdout|Write-Output
@{{specification=$specification;exit_code=$child.ExitCode}}|ConvertTo-Json -Depth 6 -Compress
"""
            completed = subprocess.run(
                [pwsh, "-NoProfile", "-NonInteractive", "-Command", command],
                check=True,
                text=True,
                capture_output=True,
                cwd=REPO_ROOT,
                timeout=30,
            )
            self.assertIn("isolated_config.lua", completed.stdout)
            self.assertIn("frozen_rf_kernel.lua", completed.stdout)
            result = json.loads(completed.stdout.strip().splitlines()[-1])
            self.assertEqual(result["specification"]["name"], "contract_wave")
            self.assertEqual(result["exit_code"], 0)

    def test_active_production_entries_do_not_depend_on_tests(self) -> None:
        forbidden = re.compile(r"(?i)(?:^|[\"'])tests[/\\]")
        paths = (
            *PROJECT_ROOT.rglob("*"),
            *(REPO_ROOT / "src/msplatform/analysis").rglob("*"),
            *(REPO_ROOT / "src/msplatform/workflows").rglob("rf_*"),
            *(REPO_ROOT / "src/msplatform/backends").rglob("*"),
        )
        self.assertTrue(paths)
        for path in paths:
            if not path.is_file() or path.suffix.lower() not in {".py", ".ps1", ".m", ".lua"}:
                continue
            self.assertIsNone(
                forbidden.search(_read(path)),
                f"{path.relative_to(REPO_ROOT)} depends on a tests/ production entry",
            )
    def test_runtime_modules_keep_execution_safety_contract(self) -> None:
        for path in RUNTIME_ROOT.glob("*.ps1"):
            source = _read(path)
            self.assertRegex(source, r"\$ErrorActionPreference\s*=\s*'Stop'")
            self.assertNotRegex(source, r"(?i)tests[/\\](?:support|cross_solver)")

    def test_tests_do_not_redefine_runtime_mechanisms(self) -> None:
        runtime_functions = _runtime_function_names()
        for path in (REPO_ROOT / "tests/components/rf_multipole_ion_optics").rglob("*.ps1"):
            overlap = _powershell_functions(_read(path)) & runtime_functions
            self.assertEqual(
                overlap,
                set(),
                f"{path} redefines runtime mechanisms: {sorted(overlap)}",
            )
    def test_workflow_locations_and_dependency_direction_are_blocking(self) -> None:
        expected_entries = {
            "quadrupole_transport_runtime_functional": {
                "src/msplatform/workflows/rf_native_transport.py",
            },
            "quadrupole_transport_interface_readiness_candidate": {
                "src/msplatform/workflows/rf_native_transport.py",
            },
            "quadrupole_mass_filter_simion_functional_reference": {
                "src/msplatform/workflows/rf_native_transport.py",
            },
        }
        profiles = {
            profile["profile_id"]: profile
            for profile in json.loads(
                EXECUTION_PROFILES.read_text(encoding="utf-8")
            )["profiles"]
        }
        for profile_id, expected in expected_entries.items():
            entrypoints = {
                step["entrypoint"]
                for step in profiles[profile_id]["steps"]
                if step["kind"] in {"run", "analyze"}
            }
            self.assertEqual(entrypoints, expected)
            self.assertFalse(
                any(
                    entrypoint.startswith(("tests/", "analysis/", "../../common/"))
                    for entrypoint in entrypoints
                )
            )
        forbidden_locations = (
            PROJECT_ROOT / "tests" / "comsol" / "run_transport_candidate.ps1",
            PROJECT_ROOT / "tests" / "simion" / "run_transport_candidate.ps1",
            PROJECT_ROOT
            / "tests"
            / "cross_solver"
            / "verify_transport_candidate.ps1",
            PROJECT_ROOT
            / "tests"
            / "cross_solver"
            / "verify_no_collision_candidate.ps1",
            REPO_ROOT / "src/msplatform/analysis" / "compare_interface_readiness.py",
            REPO_ROOT / "src/msplatform/analysis" / "compare_no_collision_transport.py",
            REPO_ROOT / "src/msplatform/analysis" / "assess_interface_integration_gate.py",
        )
        self.assertFalse(any(path.exists() for path in forbidden_locations))
        for root in (
            PROJECT_ROOT / "tests" / "comsol",
            PROJECT_ROOT / "tests" / "simion",
        ):
            self.assertFalse(
                any(
                    "mass_filter" in path.stem
                    for path in (root.iterdir() if root.exists() else ())
                    if path.suffix.lower() in {".ps1", ".m"}
                )
            )
        self.assertFalse(
            any(
                "same_solver" in path.stem
                for path in (REPO_ROOT / "tests/components/rf_multipole_ion_optics/analysis").glob("*.ps1")
            )
        )
        active_prefixes = (
            "analyze_",
            "prepare_",
            "run_",
            "generate_",
            "render_",
            "compare_",
        )
        self.assertFalse(
            any(
                path.stem.startswith(active_prefixes)
                and (
                    "mass_filter" in path.stem
                    or "mass_scan" in path.stem
                    or "same_solver" in path.stem
                )
                for path in (REPO_ROOT / "src/msplatform/analysis").glob("*.py")
            )
        )
        reverse_dependency = re.compile(
            r"projects\.rf_multipole_ion_optics\.workflows|"
            r"Join-Path\s+\$(?!packageRoot\b)[\w.]+\s+['\"]workflows[/\\]"
        )
        self.assertIsNotNone(
            reverse_dependency.search("Join-Path $repoRoot 'workflows/rf_ideal_transport.py'")
        )
        self.assertIsNone(
            reverse_dependency.search("Join-Path $packageRoot 'workflows/rf_ideal_transport.py'")
        )
        for root in (
            REPO_ROOT / "src/msplatform/analysis",
            REPO_ROOT / "src/msplatform/adapters/comsol/matlab",
            REPO_ROOT / "src/msplatform/backends/simion",
        ):
            for path in root.rglob("*"):
                if path.suffix.lower() not in {".py", ".ps1", ".m"}:
                    continue
                self.assertIsNone(
                    reverse_dependency.search(_read(path)),
                    f"{path.relative_to(REPO_ROOT)} reverses workflow dependency",
                )

    def test_batch3_workflows_keep_scientific_boundaries(self) -> None:
        comsol_evaluator = _read(MASS_FILTER_WORKFLOW / "evaluate_comsol.py")
        simion_evaluator = _read(MASS_FILTER_WORKFLOW / "evaluate_simion.py")
        comparison_evaluator = _read(
            REPO_ROOT / "src/msplatform/components/rf_multipole/mass_response_comparison.py"
        )
        self.assertNotIn("evaluate_simion", comsol_evaluator)
        self.assertNotIn("theory_masses", comsol_evaluator)
        self.assertNotIn("simion", comsol_evaluator.lower())
        self.assertIn("msplatform.components.rf_multipole.mass_filter_reference import theory_masses", simion_evaluator)
        self.assertIn("msplatform.components.rf_multipole.mass_filter_reference import theory_masses", comparison_evaluator)
        comparison_owner = _read(REPO_ROOT/"src/msplatform/applications/rf_response_comparison.py")
        self.assertIn("comsol_manifest: Path, simion_manifest: Path, l1_manifest: Path", comparison_owner)
        self.assertIn("copy_portable_run_inputs", comparison_owner)
        self.assertIn("run_managed_stage", comparison_owner)
        self.assertFalse((RUNTIME_ROOT/"compare_responses.ps1").exists())
        same_owner = _read(REPO_ROOT/"src/msplatform/applications/rf_numerical_convergence.py")
        self.assertIn("run_managed_stage", same_owner)
        self.assertIn("compare_recorded_runs", same_owner)
        self.assertIn("copy_portable_run_inputs", same_owner)
        self.assertNotIn("workflows.rf_convergence_comparison", same_owner)
        self.assertFalse((SAME_SOLVER_WORKFLOW/"run_comparison.ps1").exists())

    def test_dedicated_runners_have_no_mode_switch_or_inline_lua_core(self) -> None:
        for runner_path in DEDICATED_RUNNERS:
            source = _read(runner_path)
            parameter_block = _parameter_block(source)
            self.assertNotRegex(parameter_block, r"(?i)\$Mode\b")
            self.assertNotRegex(
                parameter_block,
                r"(?i)\$(?:RfStepsPerPeriod|TrajectoryQuality)\s*=\s*\d",
                f"{runner_path.name} must source default numerics from its contract",
            )
            self.assertNotRegex(
                source,
                r"(?m)^\s*return\s*\{",
                f"{runner_path.name} must call the shared Lua config serializer",
            )
            self.assertNotRegex(source, r"function\s+New-LuaConfig\b")
            self.assertNotRegex(source, r"['\"]gem2pa['\"]")
            self.assertNotIn("Start-Process -FilePath $simion", source)

    def test_shared_lua_config_core_has_no_workflow_dispatch(self) -> None:
        source = _read(SIMION_CONFIG_CORE)
        branch = re.compile(
            r"(?im)^\s*(?:if|elseif|switch)\b[^\r\n]*"
            r"(?:workflow|mode|role|interface|mass[_-]?filter)"
        )
        self.assertIsNone(
            branch.search(source),
            "shared SIMION config core must not dispatch scientific workflows",
        )

    def test_particle_bundle_policy_is_owned_only_by_interface_workflow(self) -> None:
        core = _read(PAIRED_BUNDLE_CORE)
        policy = _read(INTERFACE_SOURCE_POLICY)
        cli = _read(INTERFACE_SOURCE_CLI)
        for forbidden in (
            "official_100amu_2eV",
            "rf_to_oatof_100amu_5eV",
            "rf_interface_paired_latent_family",
            "rf_quadrupole_paired_particle_source_bundle",
            "candidate",
            "interface",
            "threshold",
        ):
            self.assertNotIn(forbidden, core)
        for required in (
            "official_100amu_2eV",
            "rf_to_oatof_100amu_5eV",
            "rf_interface_paired_latent_family.v2",
            "rf_quadrupole_paired_particle_source_bundle",
            '"min": 1.8',
            '"max": 2.2',
            '"value": 5.0',
        ):
            self.assertIn(required, policy)
        self.assertIn("particle_source_policy import", cli)
        self.assertNotIn("generate_single_table", cli)
        for legacy_option in ("--operating-point", "--particles", "--output", "--metadata"):
            self.assertNotIn(legacy_option, cli)
        for consumer in (
            REPO_ROOT / "src/msplatform/components/rf_multipole/particle_source_binding.py",
        ):
            source = _read(consumer)
            self.assertIn("components.rf_multipole.paired_particle_source_bundle import", source)
            self.assertNotIn(".workflows.", source)
        for runner in (
            REPO_ROOT / "src/msplatform/workflows/resources/run_comsol.ps1",
            INTERFACE_RUNNER,
        ):
            source = _read(runner)
            self.assertIn("particle_source_policy.py", source)
            self.assertIn("paired_particle_source_bundle.py", source)
            self.assertIn("generate_particle_table", source)
            self.assertIn("--validate-bundle", source)

    def test_host_budget_role_exception_preserves_business_branch_rejection(self) -> None:
        allowed = "Get-HostResourceBudget -Role SIMION -Stage flight"
        self.assertNotRegex(_without_host_budget_role(allowed), r"(?i)\b(?:role|mode)\b")
        for forbidden in (
            "Invoke-Science -Role SIMION",
            "Get-HostResourceBudget -Role science",
            "Get-HostResourceBudget -Role SIMION_business",
            "if ($Role -eq 'transport') { Invoke-Science }",
            "if ($Mode -eq 'mass_filter') { Invoke-Science }",
        ):
            with self.subTest(source=forbidden):
                self.assertRegex(
                    _without_host_budget_role(allowed + "\n" + forbidden),
                    r"(?i)\b(?:role|mode)\b",
                )

    def test_shared_modules_have_registered_narrow_responsibilities(self) -> None:
        config_core = _read(SIMION_CONFIG_CORE)
        execution_support = _read(SIMION_EXECUTION_SUPPORT)
        artifact_support = _read(RUN_ARTIFACT_SUPPORT)

        self.assertEqual(_powershell_functions(config_core), CONFIG_CORE_FUNCTIONS)
        self.assertEqual(
            _powershell_functions(execution_support),
            EXECUTION_SUPPORT_FUNCTIONS,
        )
        for primitive in ("Start-Process", "Copy-Item", "Get-FileHash"):
            self.assertNotIn(primitive, config_core)
        for foreign_function in (
            "Invoke-RfSimionCoreRun",
            "Copy-VerifiedRunInput",
            "Write-RunDirectoryChecksumInventory",
        ):
            self.assertNotIn(foreign_function, config_core)

        for foreign_function in CONFIG_CORE_FUNCTIONS | {
            "Write-RunDirectoryChecksumInventory",
        }:
            self.assertNotIn(foreign_function, execution_support)
        self.assertNotRegex(
            _without_host_budget_role(execution_support),
            r"(?i)\b(?:mass[_-]?filter|interface_contract|rf_peak|waveform)\b",
        )
        # Owner mode/role metadata is carried to the verifier; it must never
        # select a scientific branch in the execution mechanism.
        self.assertNotRegex(execution_support, r"(?im)^\s*(?:if|elseif|switch)\b[^\r\n]*\$(?:Role|Mode)\b")

        artifact_functions = _powershell_functions(artifact_support)
        self.assertTrue(
            {
                "Copy-VerifiedRunInput",
                "Write-RunDirectoryChecksumInventory",
                "Get-RunFileSha256",
            }.issubset(artifact_functions)
        )
        self.assertTrue(RETIRED_RUN_ARTIFACT_FUNCTIONS.isdisjoint(artifact_functions))
        self.assertNotRegex(
            artifact_support,
            r"(?i)\b(?:rf_quadrupole|mass[_-]?filter|"
            r"transport_interface|rf_peak|waveform|operating_point)\b",
        )
        self.assertNotRegex(
            artifact_support,
            r"(?im)^\s*(?:if|elseif|switch)\b[^\r\n]*\$(?:Role|Mode)\b",
        )

    def test_runners_only_orchestrate_registered_mechanisms(self) -> None:
        for runner_path in DEDICATED_RUNNERS:
            source = _read(runner_path)
            self.assertLess(source.index("run_artifact_support.ps1"),
                            source.index("$entryScriptHash=Get-RunFileSha256 -Path $PSCommandPath"))
            self.assertIn("if((Get-RunFileSha256 -Path $workerSource)-cne$entryScriptHash)", source)
            for support_path in (
                "run_artifact_support.ps1",
                "simion_layout_template_support.ps1",
                "simion_run_config.ps1",
                "simion_execution.ps1",
            ):
                self.assertIn(support_path, source)
            for function in (
                "New-RfSimionCoreRunConfig",
                "ConvertTo-RfSimionLuaConfig",
                "Invoke-RfSimionAdaptiveBatchWave",
                "Resolve-MultipoleSimionLayoutTemplate",
                "Copy-VerifiedRunInput",
                "Write-RunDirectoryChecksumInventory",
            ):
                self.assertIn(function, source)
            for direct_primitive in (
                "Start-Process",
                "Copy-Item",
                "Get-FileHash",
            ):
                self.assertNotIn(direct_primitive, source)
            self.assertNotRegex(source, r"(?m)^\s*return\s*\{")
            self.assertRegex(
                source,
                r"-SharedProgramPath\s+\$programSource",
                "validator must bind the frozen runtime Lua program",
            )

    def test_runners_call_one_shared_full_lua_config_core(self) -> None:
        core = _read(SIMION_CONFIG_CORE)
        required_calls = {
            "New-RfSimionCoreRunConfig",
            "ConvertTo-RfSimionLuaConfig",
        }
        for function in required_calls:
            self.assertRegex(core, rf"(?im)^\s*function\s+{function}\b")
        self.assertRegex(
            core,
            r"(?im)^\s*function\s+Assert-RfSimionLuaConfigContract\b",
        )
        for runner_path in DEDICATED_RUNNERS:
            runner = _read(runner_path)
            for function in required_calls:
                self.assertRegex(runner, rf"\b{function}\b")

    def test_runners_call_shared_workflow_neutral_launcher(self) -> None:
        execution_support = _read(SIMION_EXECUTION_SUPPORT)
        artifact_support = _read(RUN_ARTIFACT_SUPPORT)
        self.assertRegex(
            execution_support,
            r"(?im)^\s*function\s+Invoke-RfSimionParticleBatchWave\b",
        )
        self.assertRegex(
            artifact_support,
            r"(?im)^\s*function\s+Write-RunDirectoryChecksumInventory\b",
        )
        for runner_path in DEDICATED_RUNNERS:
            runner = _read(runner_path)
            for function in (
                "Invoke-RfSimionAdaptiveBatchWave",
                "Write-RunDirectoryChecksumInventory",
            ):
                self.assertRegex(runner, rf"\b{function}\b")
            self.assertIn("initial_observation", execution_support)
            self.assertIn("Complete-ResourceUsage", execution_support)
            for retired_control in (
                "reserve_available_memory_bytes",
                "memory_safety_numerator",
                "memory_safety_denominator",
                "maximum_parallel_batches",
            ):
                self.assertNotIn(retired_control, runner)

    def test_shared_config_core_covers_complete_unconditional_lua_contract(self) -> None:
        lua = _read(SHARED_SIMION_LUA)
        required = set(re.findall(r"assert\(run_config\.([a-z0-9_]+)", lua))
        required.difference_update(CONDITIONAL_LUA_FIELDS)
        required.update(LATE_LUA_FIELDS)
        self.assertIn("parent_resolved_design_sha256", required)
        self.assertIn("waveform", required)

        core = _read(SIMION_CONFIG_CORE)
        missing = sorted(field for field in required if field not in core)
        self.assertEqual(
            missing,
            [],
            "shared config core does not validate/serialize the complete Lua contract",
        )

    def test_required_physics_cannot_silently_fall_back_to_zero(self) -> None:
        lua = _read(SHARED_SIMION_LUA)
        physics_fields = {
            "rf_peak_v",
            "dc_amplitude_v",
            "frequency_hz",
            "phase_rad",
            "waveform",
            "rod_electrodes",
            "static_electrodes",
            "rf_steps_per_period",
            "maximum_time_us",
        }
        for field in physics_fields:
            self.assertRegex(lua, rf"assert\(run_config\.{field}(?:\)|,)")
            self.assertNotRegex(lua, rf"run_config\.{field}\s+or\s+0(?:\.0)?\b")

    def test_profiles_bind_identity_not_repeated_physical_scalars(self) -> None:
        profiles = json.loads(EXECUTION_PROFILES.read_text(encoding="utf-8"))[
            "profiles"
        ]
        dedicated = {
            profile["profile_id"]: profile
            for profile in profiles
            if profile["profile_id"] in DEDICATED_SIMION_PROFILE_IDS
        }
        self.assertEqual(set(dedicated), DEDICATED_SIMION_PROFILE_IDS)
        for profile in dedicated.values():
            self.assertIn(
                "simion_solver_numerics_contract_path",
                profile["required_bindings"],
            )
            simion_steps = [
                step
                for step in profile["steps"]
                if step.get("kind") == "run"
                and step.get("entrypoint", "")
                == "src/msplatform/workflows/rf_native_transport.py"
                and step.get("arguments", [])[-1:] in (["interface-simion"], ["mass-filter-simion"])
            ]
            self.assertEqual(len(simion_steps), 1)
            simion_arguments = simion_steps[0]["arguments"]
            argument_values = dict(zip(simion_arguments[::2], simion_arguments[1::2]))
            self.assertEqual(
                argument_values["-SolverNumericsContractPath"],
                "{simion_solver_numerics_contract_path}",
            )
            self.assertTrue(
                set(argument_values).isdisjoint(
                    {"-RfStepsPerPeriod", "-TrajectoryQuality"}
                ),
                "ordinary profiles must take numerics only from the bound contract",
            )
            for step in profile["steps"]:
                arguments = step.get("arguments", [])
                switches = {
                    argument[1:].replace("-", "").lower()
                    for argument in arguments
                    if isinstance(argument, str) and argument.startswith("-")
                }
                self.assertTrue(
                    switches.isdisjoint(
                        PHYSICAL_PROFILE_SWITCHES | NUMERICAL_OVERRIDE_SWITCHES
                    ),
                    f"{profile['profile_id']} repeats governed physical/numerical values",
                )

        interface = dedicated["quadrupole_transport_interface_readiness_candidate"]
        self.assertIn("operating_point_id", interface["required_bindings"])
        for step in interface["steps"]:
            if step.get("kind") == "run":
                arguments = step.get("arguments", [])
                argument_values = dict(zip(arguments[::2], arguments[1::2]))
                self.assertEqual(
                    argument_values["-OperatingPoint"],
                    "{operating_point_id}",
                )

    def test_shared_geometry_and_scientific_contracts_do_not_drift(self) -> None:
        official = json.loads(OFFICIAL_RESOLVED.read_text(encoding="utf-8"))
        mass_resolved = json.loads(MASS_FILTER_RESOLVED.read_text(encoding="utf-8"))
        mass_mode = json.loads(MASS_FILTER_MODE.read_text(encoding="utf-8"))
        interface_mode = json.loads(INTERFACE_MODE.read_text(encoding="utf-8"))
        interface = json.loads(INTERFACE_CONTRACT.read_text(encoding="utf-8"))
        simion_numerics = json.loads(
            SIMION_SOLVER_NUMERICS.read_text(encoding="utf-8")
        )

        self.assertEqual(official["geometry_mm"], mass_resolved["geometry_mm"])
        self.assertEqual(official["interfaces_mm"], mass_resolved["interfaces_mm"])

        drive_pairs = {
            "frequency": (
                mass_mode["rf"]["frequency_Hz"],
                mass_resolved["drive"]["frequency_Hz"],
            ),
            "rf_amplitude": (
                mass_mode["rf"]["amplitude_V_zero_to_peak_per_group"],
                mass_resolved["drive"]["rf_amplitude_V_zero_to_peak_per_group"],
            ),
            "dc_amplitude": (
                mass_mode["rf"]["dc_amplitude_V_per_group"],
                mass_resolved["drive"]["dc_amplitude_V_per_group"],
            ),
            "common_mode": (
                mass_mode["rf"]["axis_common_mode_offset_V"],
                mass_resolved["drive"]["common_mode_offset_V"],
            ),
        }
        static_pairs = {
            "entrance": (
                mass_mode["static_electrodes_V"]["entrance_plate"],
                mass_resolved["static_electrodes_V"][
                    "entrance_aperture_plate_and_connector_V"
                ],
            ),
            "exit": (
                mass_mode["static_electrodes_V"]["exit_enclosure"],
                mass_resolved["static_electrodes_V"][
                    "exit_outer_enclosure_and_connector_V"
                ],
            ),
            "detector": (
                mass_mode["static_electrodes_V"]["physical_detector_V"],
                mass_resolved["static_electrodes_V"]["physical_detector_V"],
            ),
        }
        for label, pair in {**drive_pairs, **static_pairs}.items():
            self.assertEqual(pair[0], pair[1], label)

        self.assertEqual(
            interface_mode["operating_point_policy"]["rf_frequency_Hz"],
            official["drive"]["frequency_Hz"],
        )
        self.assertAlmostEqual(
            interface["planes"]["release"]["z_mm"],
            official["interfaces_mm"]["entrance"]["release_plane_z_mm"],
        )
        self.assertAlmostEqual(
            interface["planes"]["rod_exit"]["z_mm"],
            official["geometry_mm"]["rod_z_max"],
        )
        self.assertAlmostEqual(
            interface["planes"]["handoff"]["z_mm"],
            official["interfaces_mm"]["exit"]["handoff_plane_z_mm"],
        )
        self.assertAlmostEqual(
            interface["planes"]["census"]["z_mm"],
            official["interfaces_mm"]["exit"]["census_plane_z_mm"],
        )

        gem_cell = float(
            re.search(r"(?m)^# local mmgu = ([0-9.]+)$", _read(SIMION_GEM)).group(1)
        )
        self.assertEqual(simion_numerics["simion_cell_mm"], gem_cell)

    def test_remaining_rf_standalone_workers_use_store_lifecycle(self) -> None:
        from msplatform.applications.rf_numerical_convergence import run_numerical_convergence
        self.assertEqual(run_numerical_convergence.__module__, "msplatform.applications.rf_numerical_convergence")
        for relative in (
            "run_mass_filter_comsol.ps1",
            "compare_responses.ps1",
        ):
            source = _read(REPO_ROOT / "src/msplatform/workflows/resources" / relative)
            self.assertIn("New-RfStoreWorkerPackage", source)
            self.assertIn("Write-RfStoreWorkerCompletion", source)
            for retired in (
                "New-RunPackage",
                "Apply-RunArtifactRetention",
                "Write-VerifiedRunManifest",
                "Complete-FailedRun",
                "Enter-ArtifactWorkflowCapacitySession",
            ):
                self.assertNotIn(retired, source, relative)

    def test_runners_use_shared_run_lifecycle(self) -> None:
        for runner_path in DEDICATED_RUNNERS:
            source = _read(runner_path)
            self.assertIn("run_artifact_support.ps1", source)
            self.assertIn("rf_store_worker.ps1", source)
            self.assertIn("Write-RfStoreWorkerCompletion", source)
            for function in (
                "New-RunPackage",
                "Complete-FailedRun",
                "Initialize-RunArtifactPowerShellOwner",
                "Complete-RunArtifactPowerShellOwner",
                "Enter-ArtifactWorkflowCapacitySession",
                "Exit-ArtifactWorkflowCapacitySession",
            ):
                self.assertNotIn(function, source)

if __name__ == "__main__":
    unittest.main()
