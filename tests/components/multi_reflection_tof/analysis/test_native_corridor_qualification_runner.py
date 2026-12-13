from __future__ import annotations

import os
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
RUNNER = PROJECT.parents[3] / "src/msplatform/applications/resources" / "run_native_corridor_qualification.ps1"
CONTROLLER = PROJECT.parents[3] / "src/msplatform/adapters/simion/resources/assemble_native_fast_adjust_family.lua"
REMOVED_STREAM = PROJECT.parents[3] / "src/msplatform/adapters/simion/resources" / "run_native_corridor_family_stream.ps1"


class NativeCorridorQualificationRunnerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = RUNNER.read_text(encoding="utf-8-sig")

    def test_native_runners_separate_installed_code_from_output_roots(self) -> None:
        runners = [RUNNER.parent / name for name in (
            "run_native_corridor_qualification.ps1",
            "run_native_corridor_response_bank.ps1",
        )]
        runners.append(RUNNER.with_name("run_native_analyzer_coarse_raw.ps1"))
        for runner in runners:
            source = runner.read_text(encoding="utf-8-sig")
            for parameter in ("WorkspaceRoot", "ArtifactRoot", "PythonExe"):
                self.assertIn(f"[Parameter(Mandatory)][string]${parameter}", source)
            self.assertIn("import msplatform", source)
            self.assertIn("Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1'", source)
            self.assertIn("Resolve-WorkspacePaths -SourceRoot $workspaceRoot -ArtifactRoot $artifactRoot", source)
            self.assertIn("host_state_path=[string]$pathContext.host_resource_state_path", source)
            self.assertNotIn("parallel_gate_support.ps1", source)
            self.assertNotIn(".venv", source)
            self.assertNotIn("Split-Path -Parent $repoRoot", source)
            self.assertNotIn("Join-Path $repoRoot 'src", source)
        self.assertIn("resource_process_support.ps1", self.source)

    def test_corridor_applications_do_not_register_as_native_resources(self) -> None:
        from msplatform.adapters.simion.resources import native_resource_path

        for name in (RUNNER.name, "run_native_corridor_response_bank.ps1", "run_native_analyzer_coarse_raw.ps1"):
            with self.subTest(name=name):
                self.assertFalse(CONTROLLER.with_name(name).exists())
                with self.assertRaisesRegex(ValueError, "unsupported SIMION native resource"):
                    native_resource_path(name)
                source = RUNNER.with_name(name).read_text(encoding="utf-8-sig")
                self.assertIn("$simionResources=Join-Path $packageRoot 'adapters/simion/resources'", source)
                self.assertIn("Join-Path $simionResources 'run_gem2pa.ps1'", source)
                self.assertNotIn("Join-Path $PSScriptRoot 'run_gem2pa.ps1'", source)
                self.assertNotIn("--entry-script", source)

    def test_native_pa_store_worker_rejects_an_explicit_script_before_creating_store(self) -> None:
        from msplatform.applications import pa_family_worker

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = root / "store"
            for action in ("run-coarse-raw", "run-corridor-qualification", "run-response-bank"):
                with self.subTest(action=action):
                    with self.assertRaises(SystemExit) as failure:
                        pa_family_worker.main([
                            "--action", action, "--store-root", str(store),
                            "--entry-script", str(root / "foreign.ps1"),
                        ])
                    self.assertEqual(failure.exception.code, 2)
                    self.assertFalse(store.exists())

    def test_one_owner_and_one_common_transaction(self) -> None:
        source = self.source
        self.assertFalse(REMOVED_STREAM.exists())
        self.assertIn("'--action','store-advance'", source)
        self.assertIn("Invoke-NativeCorridorTransactionLoop", source)
        self.assertIn("if([string]$probe.disposition-eq'miss')", source)
        self.assertIn("$writerLock=Enter-NativeCorridorWriterLock", source)
        self.assertNotIn("Enter-ArtifactWorkflowCapacitySession", source)
        self.assertNotIn("New-RunPackage", source)
        for retired in (
            "PreparedStageToken",
            "prepared_marker",
            "streamReceipt",
            "recoveryPath",
            "ResumePreparedStageReceiptPath",
            "prepare-adoption",
            "finalize-adoption",
            "preparedVerified",
            "buildComplete",
        ):
            self.assertNotIn(retired, source)

    def test_builder_only_fills_common_missing_members_atomically(self) -> None:
        source = self.source
        self.assertIn("$missing=@($State.missing_files", source)
        self.assertIn("$responseIds=@(1..8|Where-Object", source)
        self.assertIn("$scratchDirectory=[IO.Path]::GetFullPath([string]$State.scratch_directory)", source)
        self.assertIn("Move-Item -LiteralPath", source)
        self.assertIn("prebiased_response.pa-surf", source)
        self.assertIn("mrtof_analyzer_corridor.pa-surf", source)
        self.assertIn("Fractional native-corridor response is missing its surface companion", source)
        self.assertIn("Renamed fractional surface companion is missing", source)
        self.assertNotIn("& $python -m", source)
        self.assertNotIn("Remove-Item -LiteralPath $buildDirectory", source)
        self.assertNotIn("Remove-Item -LiteralPath $destination", source)
        build_source = source.split("function Invoke-NativeCorridorFamilyBuild", 1)[1].split("function Invoke-NativeCorridorFamilyPreverification", 1)[0]
        self.assertNotIn("NewGuid", build_source)
        self.assertNotIn(".staging", source)

    def test_physical_donors_are_published_read_only_inputs(self) -> None:
        source = self.source
        self.assertIn("function Ensure-CoarsePhysicalBasis", source)
        self.assertIn("scratch_basis_names", source)
        self.assertIn("Published coarse donor bank is incomplete", source)
        self.assertNotIn("Scratch coarse physical-basis generation failed", source)
        family_line = next(line for line in source.splitlines() if "$familyMembers=" in line)
        self.assertNotIn("mrtof_analyzer.pa", family_line)

    def test_controller_uses_one_scratch_prefix_without_lua_whole_file_copy(self) -> None:
        source = self.source
        controller = CONTROLLER.read_text(encoding="utf-8-sig")
        self.assertIn("$controllerDirectory=Join-Path $scratchDirectory 'controller'", source)
        self.assertIn("Copy-Item -LiteralPath (Join-Path $buildDirectory 'mrtof_analyzer_corridor.pa#')", source)
        self.assertIn("Remove-Item -LiteralPath $controllerRaw", source)
        self.assertIn("assert(raw_path == output:gsub", controller)
        self.assertIn("--controller $controllerRawExecution $controllerScratch 8", source)
        self.assertNotIn("read('*a')", controller)

    def test_response_members_queue_independently_under_public_host_admission(self) -> None:
        source = self.source
        self.assertIn("('response-{0:D2}'-f$ResponseId)", source)
        self.assertIn("-Stage dirichlet_response_refine", source)
        self.assertIn("Invoke-NativeCorridorResponseWave -ResponseIds $responseIds", source)
        self.assertIn("Start-Process -FilePath", source)
        self.assertIn("-InternalResponseId", source)
        self.assertIn("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN=''", source)

    def test_response_wave_preserves_started_workers_on_parent_failure(self) -> None:
        source = self.source
        wave = source.split("function Invoke-NativeCorridorResponseWave", 1)[1].split("function Invoke-NativeCorridorFamilyBuild", 1)[0]
        self.assertIn("$earlyFailures", wave)
        self.assertIn("awaiting natural completion", wave)
        self.assertIn("$record.process.WaitForExit()", wave)
        self.assertNotIn(".Kill($true)", wave)

    def test_transaction_loop_does_not_shadow_verifier_output_path(self) -> None:
        source = self.source
        self.assertIn("$transactionVerificationEvidence=''", source)
        self.assertIn('$state=&$Advance $transactionVerificationEvidence', source)
        self.assertIn('$preverificationOutput=[string](&$Preverify $state)', source)
        self.assertLess(source.index('&$Preverify $state'), source.index('&$BindEvidence $state'))
        self.assertNotIn("$verificationEvidence=''", source)
        self.assertNotIn("maximum_parallel", source.lower())
        release = source.index("Exit-HostExecutionLease -Lease $lease -Outcome success", source.index("function Invoke-NativeCorridorFamilyBuild"))
        dispatch = source.index("Invoke-NativeCorridorResponseWave -ResponseIds $responseIds")
        self.assertLess(release, dispatch)

    def test_worker_failure_cannot_remove_an_already_published_member(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            first_scratch = root / "response-01" / "corridor.pa1"
            first_scratch.parent.mkdir()
            first_scratch.write_bytes(b"complete")
            first_destination = root / "payload" / "corridor.pa1"
            first_destination.parent.mkdir()
            missing_second = root / "response-02" / "corridor.pa2"
            command = (
                "$tokens=$null;$errors=$null;"
                f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
                "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
                "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
                "-and $n.Name -eq 'Publish-NativeCorridorBuiltMember'},$true);"
                "Invoke-Expression ('function Publish-NativeCorridorBuiltMember '+$fn.Body.Extent.Text);"
                f"Publish-NativeCorridorBuiltMember -ScratchPath '{first_scratch.as_posix()}' -DestinationPath '{first_destination.as_posix()}';"
                f"try{{Publish-NativeCorridorBuiltMember -ScratchPath '{missing_second.as_posix()}' -DestinationPath '{(root / 'payload' / 'corridor.pa2').as_posix()}'}}catch{{}};"
                f"if(-not(Test-Path '{first_destination.as_posix()}')-or([IO.File]::ReadAllBytes('{first_destination.as_posix()}').Length)-ne8){{exit 3}};"
                "'PASS'"
            )
            completed = subprocess.run(
                [pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT,
                capture_output=True, text=True, timeout=30,
            )
            self.assertIn("PASS", completed.stdout)

    def test_verification_is_the_only_project_state_evidence(self) -> None:
        source = self.source
        self.assertIn("role='simion_pa_family_verification'", source)
        self.assertIn("inventory_sha256=[string]$State.inventory_sha256", source)
        self.assertIn("verification_output_path=$resolvedOutput", source)
        self.assertIn("--verification-evidence", source)
        self.assertNotIn("prepared_receipt_sha256", source)
        self.assertIn("native_corridor_family_verification.log", source)

    def test_transaction_arguments_fixture_always_carries_fixed_pin_reason(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        command = (
            "$tokens=$null;$errors=$null;"
            f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
            "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
            "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
            "-and $n.Name -eq 'Get-NativeCorridorTransactionArguments'},$true);"
            "Invoke-Expression ('function Get-NativeCorridorTransactionArguments '+$fn.Body.Extent.Text);"
            "$storeRoot='store';$identityPath='identity.json';$familyMembers=@('a','b');"
            "$publishedPinReason='MR-TOF native adjustable analyzer PA family; rebuild only on frozen geometry identity change';"
            "$a=@(Get-NativeCorridorTransactionArguments);"
            "$b=@(Get-NativeCorridorTransactionArguments -VerificationEvidence verify.json);"
            "$pin=[Array]::IndexOf($a,'--pin-reason');"
            "if($pin-lt0-or$a[$pin+1]-ne$publishedPinReason-or([Array]::IndexOf($b,'--pin-reason'))-lt0-or"
            "([Array]::IndexOf($b,'--verification-evidence'))-lt0-or([Array]::IndexOf($a,'--store-root'))-lt0){exit 3};'PASS'"
        )
        completed = subprocess.run(
            [pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT,
            capture_output=True, text=True, timeout=30,
        )
        self.assertIn("PASS", completed.stdout)

    def test_os_writer_lock_excludes_same_key_and_releases_on_handle_close(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            command = (
                "$tokens=$null;$errors=$null;"
                f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
                "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
                "foreach($name in @('Enter-NativeCorridorWriterLock','Exit-NativeCorridorWriterLock')){"
                "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
                "-and $n.Name -eq $name},$true);Invoke-Expression ('function '+$name+' '+$fn.Body.Extent.Text)};"
                f"$root='{root.as_posix()}';$key='simion-pa-family-v1:fixture';"
                "$first=Enter-NativeCorridorWriterLock -Root $root -StoreKey $key;$blocked=$false;"
                "try{$second=Enter-NativeCorridorWriterLock -Root $root -StoreKey $key}catch{$blocked=$_.Exception.Message-like'*active builder*'};"
                "if(-not$blocked){exit 3};Exit-NativeCorridorWriterLock -Lock $first;"
                "$third=Enter-NativeCorridorWriterLock -Root $root -StoreKey $key;"
                "if($null-eq$third){exit 4};Exit-NativeCorridorWriterLock -Lock $third;'PASS'"
            )
            completed = subprocess.run(
                [pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT,
                capture_output=True, text=True, timeout=30,
            )
            self.assertIn("PASS", completed.stdout)

    def test_atomic_member_fixture_never_overwrites_or_deletes_owned_payload(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            scratch = root / "scratch.pa1"
            destination = root / "payload.pa1"
            scratch.write_bytes(b"first")
            command = (
                "$tokens=$null;$errors=$null;"
                f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
                "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
                "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
                "-and $n.Name -eq 'Publish-NativeCorridorBuiltMember'},$true);"
                "Invoke-Expression ('function Publish-NativeCorridorBuiltMember '+$fn.Body.Extent.Text);"
                f"Publish-NativeCorridorBuiltMember -ScratchPath '{scratch.as_posix()}' -DestinationPath '{destination.as_posix()}';"
                f"if((Test-Path '{scratch.as_posix()}')-or-not(Test-Path '{destination.as_posix()}')){{exit 3}};"
                f"Set-Content -LiteralPath '{scratch.as_posix()}' -Value second;"
                f"try{{Publish-NativeCorridorBuiltMember -ScratchPath '{scratch.as_posix()}' -DestinationPath '{destination.as_posix()}';exit 4}}catch{{}};"
                f"if(-not(Test-Path '{scratch.as_posix()}')-or([IO.File]::ReadAllBytes('{destination.as_posix()}')[0])-ne102){{exit 5}};"
                "'PASS'"
            )
            completed = subprocess.run(
                [pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT,
                capture_output=True, text=True, timeout=30,
            )
            self.assertIn("PASS", completed.stdout)

    def test_transition_fixture_recovers_partial_complete_verified_and_published(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            command = (
                "$tokens=$null;$errors=$null;"
                f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
                "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
                "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
                "-and $n.Name -eq 'Invoke-NativeCorridorTransactionLoop'},$true);"
                "Invoke-Expression ('function Invoke-NativeCorridorTransactionLoop '+$fn.Body.Extent.Text);"
                "$states=@("
                "[pscustomobject]@{status='building';action_required='build';missing_files=@('pa2','pa3')},"
                "[pscustomobject]@{status='building';action_required='verify';inventory_sha256=('A'*64)},"
                "[pscustomobject]@{status='published';action_required='complete';generation_sha256=('B'*64)});"
                "$script:i=0;$script:builds=@();$script:preverifies=0;$script:binds=0;"
                "$advance={param($evidence)$s=$states[$script:i];$script:i++;$s};"
                "$build={param($state)$script:builds+=,@($state.missing_files)};"
                f"$preverify={{param($state)$script:preverifies++;'{(root / 'preverify.log').as_posix()}'}};"
                f"$bind={{param($state,$output)$script:binds++;'{(root / 'verify.json').as_posix()}'}};"
                "$final=Invoke-NativeCorridorTransactionLoop -Advance $advance -Build $build -Preverify $preverify -BindEvidence $bind;"
                "if($final.status-ne'published'-or$script:builds.Count-ne1-or$script:preverifies-ne1-or$script:binds-ne1){exit 3};"
                "if($script:builds[0].Count-ne2){exit 4};"
                "'PASS'"
            )
            completed = subprocess.run(
                [pwsh, "-NoProfile", "-Command", command],
                check=True,
                cwd=PROJECT,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertIn("PASS", completed.stdout)

    def test_published_fixture_does_not_build_or_verify(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        command = (
            "$tokens=$null;$errors=$null;"
            f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
            "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
            "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
            "-and $n.Name -eq 'Invoke-NativeCorridorTransactionLoop'},$true);"
            "Invoke-Expression ('function Invoke-NativeCorridorTransactionLoop '+$fn.Body.Extent.Text);"
            "$advance={param($evidence)[pscustomobject]@{status='published';action_required='complete'}};"
            "$build={throw 'unexpected build'};$preverify={throw 'unexpected preverify'};$bind={throw 'unexpected bind'};"
            "$final=Invoke-NativeCorridorTransactionLoop -Advance $advance -Build $build -Preverify $preverify -BindEvidence $bind;"
            "if($final.status-ne'published'){exit 3};'PASS'"
        )
        completed = subprocess.run(
            [pwsh, "-NoProfile", "-Command", command],
            check=True,
            cwd=PROJECT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertIn("PASS", completed.stdout)

    def test_verify_ready_without_preinventory_evidence_fails_closed(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        command = (
            "$tokens=$null;$errors=$null;"
            f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{RUNNER.as_posix()}',"
            "[ref]$tokens,[ref]$errors);if($errors.Count){exit 2};"
            "$fn=$ast.Find({param($n)$n -is [System.Management.Automation.Language.FunctionDefinitionAst] "
            "-and $n.Name -eq 'Invoke-NativeCorridorTransactionLoop'},$true);"
            "Invoke-Expression ('function Invoke-NativeCorridorTransactionLoop '+$fn.Body.Extent.Text);"
            "$states=@([pscustomobject]@{status='building';action_required='verify'},"
            "[pscustomobject]@{status='published';action_required='complete'});$script:i=0;$script:v=0;"
            "$advance={param($evidence)$s=$states[$script:i];$script:i++;$s};"
            "$build={throw 'unexpected build'};$preverify={throw 'unexpected preverify'};$bind={param($state,$output)$script:v++;'verify.json'};"
            "try{Invoke-NativeCorridorTransactionLoop -Advance $advance -Build $build -Preverify $preverify -BindEvidence $bind;exit 3}"
            "catch{if($_.Exception.Message-notlike'*without pre-inventory Fast Adjust evidence*'){exit 4}};'PASS'"
        )
        completed = subprocess.run(
            [pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT,
            capture_output=True, text=True, timeout=30,
        )
        self.assertIn("PASS", completed.stdout)

    def test_powershell_parses(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("pwsh is unavailable")
        command = (
            "$errors=$null;[void][System.Management.Automation.Language.Parser]::"
            f"ParseFile('{RUNNER.as_posix()}',[ref]$null,[ref]$errors);"
            "if($errors.Count){$errors|ForEach-Object{Write-Error $_};exit 1}"
        )
        subprocess.run([pwsh, "-NoProfile", "-Command", command], check=True, cwd=PROJECT, timeout=30)


class CoarseRawPreparationTests(unittest.TestCase):
    def test_coarse_stage_freezes_the_installed_action_and_its_native_resources(self):
        from msplatform.applications import native_pa_stages
        from msplatform.io.file_identity import file_sha256
        from msplatform.storage import ArtifactStore

        package = Path(native_pa_stages.__file__).resolve().parents[1]
        installed = package / "applications/resources/run_native_analyzer_coarse_raw.ps1"
        resources = package / "adapters/simion/resources"
        expected = (installed, resources / "run_gem2pa.ps1", resources / "short_pa_path_support.ps1",
                    resources / "verify_native_analyzer_coarse_raw.lua")

        with TemporaryDirectory(prefix="coarse_raw_owner_") as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / "store")
            fake = root / "simion-identity.bin"
            fake.write_bytes(b"fixture-only, never executed")
            common = dict(
                store=store, workspace=root, python_executable=Path(sys.executable),
                powershell_executable=fake, accelerator_contract=package / "components/orthogonal_accelerator/component_contract.json",
                accelerator_profile_id="closed_two_zone_compact_mr_axial_r3_gap1_4mm",
                run_id="20261129_000000__build__simion__coarse-store-owner", simion=fake,
                store_root=store.root, artifact_root=root / "payload",
                contract=package / "components/multi_reflection_tof/config/mr_physical_model_v2.json",
                host_state_path=root / "host.sqlite3",
                policy_path=package / "execution/resources/host_resource_policy.json", execution_root=root / "aliases",
            )
            with patch("msplatform.execution.owner.run_managed_stage", return_value={"admitted": True}) as managed:
                self.assertEqual(native_pa_stages.run_store_coarse_raw(**common), {"admitted": True})
                self.assertEqual(managed.call_args.kwargs["action"].keywords["script"], installed)
                self.assertNotIn('-PreparedIdentityPath', managed.call_args.kwargs['action'].keywords['action_arguments'])
                self.assertNotIn('-PreparedGemPath', managed.call_args.kwargs['action'].keywords['action_arguments'])
                records = {Path(row["path"]): row for row in managed.call_args.kwargs["commitment_inputs"]}
                for path in expected:
                    self.assertEqual(records[path]["sha256"], file_sha256(path))
            self.assertFalse((root / "host.sqlite3").exists())

    def test_explicit_preparation_preserves_pinned_native_geometry_and_plan(self):
        import hashlib
        import math
        from msplatform.adapters.simion.coarse_raw_pa import derive
        from msplatform.applications.mr_geometry_admission import mr_geometry_sources_sha256, resolve_mr_geometry
        from msplatform.applications.native_pa_stages import run_store_coarse_raw
        from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
        from msplatform.storage import ArtifactStore
        from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority
        from msplatform.inputs.mr_physical_model import read_current_physical_model
        repository = PROJECT.parents[3]
        contract = PROJECT/'config/mr_physical_model_v2.json'
        document = read_current_physical_model(contract).document
        provider = repository/'src/msplatform/components/orthogonal_accelerator/component_contract.json'
        profile = 'closed_two_zone_compact_mr_axial_r3_gap1_4mm'
        authority = read_accelerator_geometry_authority(document,
            component_contract_path=provider, geometry_profile_id=profile)
        with TemporaryDirectory(prefix='coarse_raw_plan_') as temporary:
            root = Path(temporary)
            executable_identity = root/'solver-identity.bin'
            executable_identity.write_bytes(b'identity-only input; never executed')
            identity, gem = derive(document, executable_identity, 'SIMION 2020',
                resolved_geometry=resolve_mr_geometry(document, accelerator_geometry_authority=authority),
                geometry_sources_sha256=mr_geometry_sources_sha256())
            self.assertEqual(identity['geometry']['grid_shape'], [181, 641, 721])
            self.assertEqual(identity['mesh']['mm_per_gu'], [1.0, 1.0, 1.0])
            self.assertEqual(identity['gem']['sha256'],
                'EBF5C659009E119B457C8761B514F1B4CA75A51D33CBC69DDB44D09C6682F7B6')
            self.assertEqual(hashlib.sha256(gem.encode('utf-8')).hexdigest().upper(), identity['gem']['sha256'])
            args = dict(store=ArtifactStore(root/'store'), workspace=root, python_executable=Path(sys.executable),
                powershell_executable=executable_identity, host_state_path=root/'host.sqlite3',
                policy_path=repository/'src/msplatform/execution/resources/host_resource_policy.json',
                execution_root=root/'aliases', accelerator_contract=provider, accelerator_profile_id=profile,
                run_id='20261129_000002__build__simion__coarse-plan', simion=executable_identity,
                store_root=root/'store', artifact_root=root/'payload', contract=contract)
            with patch('msplatform.execution.owner.run_managed_stage') as stage:
                run_store_coarse_raw(**args)
                action = stage.call_args.kwargs['action']
                self.assertEqual(action.keywords['prepared_identity'], identity)
                self.assertEqual(canonical_pa_family_cache_key(action.keywords['prepared_identity']),
                                 canonical_pa_family_cache_key(identity))
                self.assertEqual(action.keywords['prepared_gem'].encode('utf-8'), gem.encode('utf-8'))
                self.assertEqual(stage.call_args.kwargs['committed_new_bytes'],
                                 16 * math.prod(identity['geometry']['grid_shape']) + 1048576)
                stage.reset_mock()
                with self.assertRaisesRegex(ValueError, 'schema 2'):
                    run_store_coarse_raw(**dict(args, contract=Path(__file__).with_name('fixtures')/'mr_physical_model_v1.json'))
                stage.assert_not_called()

                selected = root/'selected-oa.json'
                selected.write_bytes(provider.read_bytes())
                def source_changed(*args, **kwargs):
                    value = derive(*args, **kwargs)
                    data = selected.read_bytes()
                    selected.write_bytes(data.replace(b'{', b'[', 1))
                    self.assertEqual(len(selected.read_bytes()), len(data))
                    return value
                with patch('msplatform.adapters.simion.coarse_raw_pa.derive', side_effect=source_changed):
                    with self.assertRaisesRegex(AssertionError, 'coarse-raw preparation source SHA-256 changed'):
                        run_store_coarse_raw(**dict(args, accelerator_contract=selected))
                stage.assert_not_called()

            with self.assertRaises(ValueError):
                read_accelerator_geometry_authority(document,
                    component_contract_path=provider, geometry_profile_id='missing-profile')


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell Core 7 is required")
class CoarseRawStoreVerticalTests(unittest.TestCase):
    def test_real_powershell_managed_stage_builds_then_reuses_store_assets(self):
        from msplatform.applications.native_pa_stages import run_store_coarse_raw
        from msplatform.storage import ArtifactStore
        from msplatform.execution.manifest_verification import verify_run_manifest
        from msplatform.io.manifest_records import record_path

        repository = PROJECT.parents[3]
        with TemporaryDirectory(prefix="coarse_store_vertical_") as temporary:
            root = Path(temporary)
            venv = root / "venv"
            subprocess.run([
                sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", str(venv),
            ], cwd=root, check=True, capture_output=True, text=True, timeout=60)
            python = venv / "Scripts/python.exe"
            package = venv / "Lib/site-packages/msplatform"
            shutil.copytree(repository / "src/msplatform", package,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            calls = root / "native-calls.txt"
            fake = root / "inert_simion.py"
            fake.write_text(
                "import pathlib,sys\n"
                f"pathlib.Path(r'{calls}').open('a').write(' '.join(sys.argv[1:])+'\\n')\n"
                "if 'gem2pa' in sys.argv:pathlib.Path(sys.argv[-1]).write_bytes(b'INERT-PA')\n",
                encoding="utf-8",
            )
            simion = root / "inert-simion.cmd"
            simion.write_text(f'@"{sys.executable}" "{fake}" %*\n', encoding="utf-8")
            accelerator = repository / 'src/msplatform/components/orthogonal_accelerator/component_contract.json'
            contract = PROJECT / 'config/mr_physical_model_v2.json'
            store = ArtifactStore(root / "store")
            prepared = {
                "geometry": {"grid_shape": [1, 1, 1]}, "gem": {}, "basis_namespace": {},
                "mesh": {"mm_per_gu": [1, 1, 1]},
                "grid_phase": {"analyzer_origin_mm": [0, 0, 0]}, "surface": "none",
                "simion_identity": {"release": "2020"}, "refine_policy": {}, "builder_identity": {},
            }
            common = dict(
                store=store, workspace=root, python_executable=python,
                powershell_executable=Path(shutil.which("pwsh") or "pwsh"),
                host_state_path=root / "host.sqlite3",
                policy_path=repository / "src/msplatform/execution/resources/host_resource_policy.json",
                execution_root=root / "aliases",
                accelerator_contract=accelerator, accelerator_profile_id="closed_two_zone_compact_mr_axial_r3_gap1_4mm", simion=simion,
                store_root=root / "store", artifact_root=root / "payload", contract=contract,
            )
            with patch("msplatform.adapters.simion.coarse_raw_pa.derive", return_value=(prepared, "INERT-GEM\n")), \
                 patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}):
                first = run_store_coarse_raw(
                    run_id="20261129_000000__build__simion__coarse-store-first", **common,
                )
                first_summary = json.loads((Path(first["run_directory"]) / "summary.json").read_text(encoding="utf-8"))
                native_calls = calls.read_text(encoding="utf-8")
                self.assertIn("gem2pa", native_calls)
                second = run_store_coarse_raw(
                    run_id="20261129_000001__build__simion__coarse-store-second", **common,
                )
            second_summary = json.loads((Path(second["run_directory"]) / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(first["status"], "success")
            self.assertFalse(first_summary["reused"])
            self.assertEqual(second["status"], "success")
            self.assertTrue(second_summary["reused"])
            self.assertEqual(second_summary["cache_key"], first_summary["cache_key"])
            self.assertEqual(second_summary["generation_sha256"], first_summary["generation_sha256"])
            self.assertEqual(calls.read_text(encoding="utf-8"), native_calls)
            store.inspect_run(first["store_run_id"])
            store.inspect_run(second["store_run_id"])

            for result in (first, second):
                manifest_path = Path(result['manifest']['path'])
                manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
                named = {key:record_path(manifest['inputs'][key], base_dir=manifest_path.parent)
                         for key in ('coarse_raw_identity', 'coarse_raw_gem')}
                identity, gem = named.values()
                self.assertEqual(identity, manifest_path.parent/'inputs/coarse_raw_identity.json')
                self.assertEqual(gem, manifest_path.parent/'inputs/mrtof_analyzer.gem')
                self.assertEqual(json.loads(identity.read_text(encoding='utf-8')), prepared)
                self.assertEqual(gem.read_bytes(), b'INERT-GEM\n')
                outputs = {record_path(row, base_dir=manifest_path.parent) for row in manifest['outputs']}
                self.assertTrue(outputs.isdisjoint(
                    record_path(row, base_dir=manifest_path.parent) for row in manifest['inputs'].values()))
                for key in (*named, 'capacity_policy', 'execution_request', 'native_action_package', 'owner_authority_0'):
                    self.assertEqual(manifest['inputs'][key]['retention_role'], 'required_evidence')
                self.assertTrue({'summary.json', 'pa_family_cache_publication.json',
                                 'global_fallback_cache_publication.json'} <= {path.name for path in outputs})
                verify_run_manifest(manifest_path, require_mode='native_analyzer_symmetric_coarse_raw')
            raw = gem.read_bytes()
            gem.write_bytes(b'X' + raw[1:])
            try:
                with self.assertRaisesRegex(AssertionError, 'coarse_raw_gem SHA-256 changed'):
                    verify_run_manifest(manifest_path)
                gem.unlink()
                with self.assertRaisesRegex(AssertionError, 'coarse_raw_gem is missing'):
                    verify_run_manifest(manifest_path)
            finally:
                gem.write_bytes(raw)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell Core 7 is required")
class NativeStartupBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = TemporaryDirectory(prefix="native_host_context_startup_")
        cls.root = Path(cls.temporary.name)
        cls.venv = cls.root / "venv"
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", "--system-site-packages", str(cls.venv)],
            cwd=cls.root, check=True, capture_output=True, text=True, timeout=60,
        )
        cls.python = cls.venv / "Scripts/python.exe"
        cls.package = cls.venv / "Lib/site-packages/msplatform"
        shutil.copytree(
            PROJECT.parents[3] / "src/msplatform", cls.package,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        cls.workspace = cls.root / "source"
        cls.workspace.mkdir()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_native_entrypoints_initialize_python_and_public_support_before_path_resolution(self) -> None:
        missing_simion = self.root / "missing-simion.exe"
        missing_contract = self.root / "missing-oa.json"
        missing_frozen = self.root / "missing-frozen"
        cases = (
            ("run_native_analyzer_coarse_raw.ps1", [
                "-AcceleratorComponentContractPath", str(missing_contract),
                "-AcceleratorGeometryProfileId", "fixture",
                "-RunId", "20261125_000000__test__python__host-context-coarse",
            ], "missing-oa.json"),
            ("run_native_corridor_response_bank.ps1", [], "Provide exactly one frozen input directory"),
            ("run_native_corridor_qualification.ps1", [
                "-FrozenInputDirectory", str(missing_frozen),
            ], missing_frozen.name),
        )
        for name, arguments, expected_error in cases:
            with self.subTest(entry=name):
                host_state = self.root / f"{name}.sqlite3"
                environment = dict(os.environ)
                environment.pop("MASS_SPECTROMETRY_HOST_CONTEXT_JSON", None)
                environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = str(host_state)
                result = subprocess.run(
                    [shutil.which("pwsh") or "pwsh", "-NoProfile", "-NonInteractive", "-File",
                     str(self.package / "applications/resources" / name),
                     "-WorkspaceRoot", str(self.workspace), "-ArtifactRoot", str(self.root / f"{name}-payload"),
                     "-StoreRoot", str(self.root / f"{name}-store"),
                     "-PythonExe", str(self.python), "-SimionExe", str(missing_simion), *arguments],
                    cwd=self.root, env=environment, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=30, check=False,
                )
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn(expected_error, output)
                self.assertNotIn("$python", output)
                self.assertFalse(host_state.exists())


if __name__ == "__main__":
    unittest.main()
