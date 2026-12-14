"""Project gates delegate duplicate checks without claiming their result."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.contracts.test_support.source_copy import copy_workspace_path_support
from tests.test_support.standalone_lua import standalone_lua


REPO = Path(__file__).resolve().parents[2]
RUFF_PROJECTS = (
    "apertured_tube_electron_impact_ion_source",
    "transverse_helical_filament_wehnelt_electron_gun",
    "dual_cone_tandem_quadrupole",
)
OA = "orthogonal_accelerator"
MR = "multi_reflection_tof"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 required")
class ProjectGatePrevalidationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="project_gate_delegate_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.log = self.root / "calls.jsonl"
        copy_workspace_path_support(REPO, self.root)
        self.gate_scripts = {
            RUFF_PROJECTS[0]: "electron_source_verify.ps1",
            RUFF_PROJECTS[1]: "electron_source_verify.ps1",
            RUFF_PROJECTS[2]: "dual_cone_verify.ps1",
            OA: "oa_verify.ps1",
            MR: "mr_verify.ps1",
        }
        preflight = self.root / "src/msplatform/execution/resources/require_powershell7.ps1"
        preflight.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "src/msplatform/execution/resources/require_powershell7.ps1", preflight)
        # Admission is outside this fixture's responsibility. Actual project
        # dispatch, Python exits and PowerShell parsing remain real processes.
        (preflight.parent / "host_execution_lease.ps1").write_text(
            "function Enter-HostExecutionLease { param($Role) return @{} }\n"
            "function Exit-HostExecutionLease { param($Lease) }\n", encoding="utf-8")
        module = "import json,os,sys\nfrom pathlib import Path\n"
        module += "name=Path(__file__).stem\n"
        module += "with Path(os.environ['GATE_CALLS']).open('a') as f: f.write(json.dumps([name,*sys.argv[1:]])+'\\n')\n"
        module += "code=(7 if name=='gate_unittest' else 9) if os.environ.get('GATE_FAIL')==name else 0\n"
        module += "if code: print('GATE_FIXTURE_EXIT='+str(code), file=sys.stderr)\nraise SystemExit(code)\n"
        for name in ("ruff.py", "tools/repository/gate_unittest.py",
                     "tools/repository/owner_contracts.py"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(module, encoding="utf-8")
        for project, script_name in self.gate_scripts.items():
            target = self.root / "src/msplatform/components" / project
            target.mkdir(parents=True, exist_ok=True)
            source_path = REPO / "tools/repository" / script_name
            source = source_path.read_text(encoding="utf-8")
            destination = self.root / "tools/repository" / script_name
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source_path, destination)
            for resolver in ("resolve_contract", "resolve_geometry", "geometry"):
                (target / (resolver + ".py")).write_text(module, encoding="utf-8")
            required = re.search(r"\$required(?:Project|Component)Files = @\((.*?)\n    \)", source, re.S)
            if required:
                for relative in re.findall(r"'([^']+)'", required[1]):
                    path = target / relative.replace("\\", "/")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("# inert authority fixture\n", encoding="utf-8")
            required_core = re.search(r"\$requiredCoreFiles = @\((.*?)\n    \)", source, re.S)
            if required_core:
                for relative in re.findall(r"'([^']+)'", required_core[1]):
                    path = self.root / relative.replace("\\", "/")
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("# inert canonical authority fixture\n", encoding="utf-8")
            for relative in ("config/baseline.json", "config/numerical_modes.json",
                             "config/resolved_model.json", "config/resolved_geometry.json"):
                authority = REPO / "src/msplatform/components" / project / relative
                if authority.is_file():
                    (target / relative).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(authority, target / relative)
        # The MR preflight parses its real application resource closure without
        # executing those scripts; copy the same authority listed by the gate.
        mr_gate = (REPO / "tools/repository/mr_verify.ps1").read_text(encoding="utf-8")
        runner_section = mr_gate.split("$runnerPaths = @(", 1)[1].split("$runnerPaths |", 1)[0]
        relatives = re.findall(r"Join-Path \$repoRoot '([^']+\.ps1)'", runner_section)
        relatives += ["src/msplatform/adapters/simion/resources/" + name for name in
                      re.findall(r"'(run_native_[^'*]+\.ps1)'", runner_section)]
        for relative in relatives:
            source, target = REPO / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            self.assertEqual(target.read_bytes(), source.read_bytes())
        # The real MR gate imports its software Lua selector from this checkout.
        for relative in ("tests/__init__.py", "tests/test_support/standalone_lua.py"):
            source, target = REPO / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        (self.root/"lua_probe.ps1").write_text("exit 0\n", encoding="utf-8")
        lua = self.root / "tests/components" / MR / "simion"
        lua.mkdir(parents=True)
        for name in ("test_mr_transport_plane_events.lua", "test_mr_electrode_voltages.lua",
                     "test_mirror_cycle_counter.lua"):
            (lua / name).write_text("-- inert plain-Lua dispatch fixture\n", encoding="utf-8")

    def run_gate(self, project, *arguments, fail="", automatic_lua=False, lua_directory=None, lua_temporary=None):
        if project in RUFF_PROJECTS[:2]:
            arguments = ("-Component", project, *arguments)
        if project == OA and not automatic_lua:
            arguments = (*arguments, "-LuaExe", str(self.root/"lua_probe.ps1"))
        env = os.environ.copy()
        if automatic_lua:
            # Exercise PATH or the explicit CLI argument, not the caller's override.
            env.pop("SIMION_LUA_EXE", None)
        return subprocess.run(
            [PWSH, "-NoProfile", "-File", str(self.root / "tools/repository" / self.gate_scripts[project]),
             "-PythonExe", sys.executable, *arguments], cwd=self.root,
            env=dict(env, GATE_CALLS=str(self.log), GATE_FAIL=fail,
                     ProgramFiles=str(self.root / "no_vendor"),
                     PYTHONPATH=os.pathsep.join((str(self.root / "src"), str(self.root))),
                     TEMP=str(lua_temporary) if lua_temporary else os.environ.get("TEMP", ""),
                     PATH=(str(lua_directory) + os.pathsep + os.environ.get("PATH", "")) if lua_directory else os.environ.get("PATH", "")),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)

    def test_relocated_ei_wehnelt_keep_discovery_ruff_failures_and_reject_old_entry(self):
        for project in RUFF_PROJECTS[:2]:
            with self.subTest(project=project):
                self.log.unlink(missing_ok=True)
                direct = self.run_gate(project, "-RuffHandledByParent")
                self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
                self.assertIn(f"PROJECT_GATE=PASS PROJECT={project} LEVEL=Static", direct.stdout)
                calls = self.calls()
                self.assertEqual([row[1:] for row in calls if row[0] == "gate_unittest"],
                                 [["discover", "-s", f"tests/components/{project}", "-p", "test_*.py"]])
                self.assertFalse(any(row[0] == "ruff" for row in calls))
                for failed_stage, message in (("gate_unittest", "GATE_FIXTURE_EXIT=7"),
                                              ("ruff", "Ruff checks failed")):
                    self.log.unlink()
                    failed = self.run_gate(project, fail=failed_stage)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn(message, failed.stderr)
                    self.assertNotIn("PROJECT_GATE=PASS", failed.stdout)
                self.log.unlink()
                rejected = self.run_gate(project, "-Level", "Candidate")
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("Level", rejected.stderr)
                self.assertEqual(self.calls(), [])
                old_name = "ei_verify.ps1" if project == RUFF_PROJECTS[0] else "wehnelt_verify.ps1"
                for directory in ("src/msplatform/workflows/resources", "tools/repository"):
                    old = REPO / directory / old_name
                    self.assertFalse(old.exists())
                    absent = subprocess.run([PWSH, "-NoProfile", "-File", str(old)],
                                            cwd=self.root, capture_output=True, text=True, timeout=30)
                    self.assertNotEqual(absent.returncode, 0)
                self.assertEqual(self.calls(), [])
                retired = self.root / "projects" / project
                retired.mkdir(parents=True)
                rejected = self.run_gate(project)
                self.assertNotEqual(rejected.returncode, 0)
                self.assertIn("project tree remains active", rejected.stderr)
                self.assertNotIn("PROJECT_GATE=PASS", rejected.stdout)
                self.assertFalse(any(row[0] in {"gate_unittest", "ruff"} for row in self.calls()))
                retired.rmdir()

    def test_electron_source_gate_rejects_an_unregistered_component_before_dispatch(self):
        launcher = self.root / "tools/repository/electron_source_verify.ps1"
        rejected = subprocess.run(
            [PWSH, "-NoProfile", "-File", str(launcher), "-Component", "not_a_component"],
            cwd=self.root, capture_output=True, timeout=30)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn(b"not_a_component", rejected.stderr)
        self.assertEqual(self.calls(), [])

    def test_relocated_oa_gate_keeps_discovery_and_rejects_retired_entry(self):
        direct = self.run_gate(OA)
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        self.assertIn("PROJECT_GATE=PASS PROJECT=orthogonal_accelerator", direct.stdout)
        calls = [row for row in self.calls() if row[0] == "gate_unittest"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1:], ["discover", "-s",
                         str(self.root / "tests/components/orthogonal_accelerator/analysis"), "-p", "test_*.py"])
        self.log.unlink()
        failed = self.run_gate(OA, fail="gate_unittest")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("GATE_FIXTURE_EXIT=7", failed.stderr)
        self.assertNotIn("PROJECT_GATE=PASS", failed.stdout)
        self.log.unlink()
        rejected = self.run_gate(OA, "-Level", "Candidate")
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.calls(), [])
        old = REPO / "src/msplatform/workflows/resources/oa_verify.ps1"
        self.assertFalse(old.exists())
        absent = subprocess.run([PWSH, "-NoProfile", "-File", str(old)],
                                cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(absent.returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_relocated_dual_cone_selects_project_and_propagates_failure(self):
        project = RUFF_PROJECTS[2]
        result = self.run_gate(project, "-RuffHandledByParent")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"PROJECT_GATE=PASS PROJECT={project} LEVEL=Static", result.stdout)
        calls = [row for row in self.calls() if row[0] == "gate_unittest"]
        self.assertEqual(calls, [["gate_unittest", "discover", "-s", f"tests/components/{project}", "-p", "test_*.py"]])
        self.log.unlink()
        failed = self.run_gate(project, "-RuffHandledByParent", fail="gate_unittest")
        self.assertNotEqual(failed.returncode, 0)
        self.assertNotIn("PROJECT_GATE=PASS", failed.stdout)

    def test_ip_catalog_command_runs_real_discovery_and_propagates_failure(self):
        support = REPO / "tools/repository/gate_catalog_support.ps1"
        runner = "tools/repository/gate_unittest.py"
        shutil.copyfile(REPO / runner, self.root / runner)
        target = self.root / "tests/components/ion_processor/test_ip_dispatch_probe.py"
        target.parent.mkdir(parents=True)
        launcher = self.root / "ip_dispatch_probe.ps1"
        launcher.write_text(
            "param($Support,$Root,$PythonExe,$Catalog)\n"
            "$ErrorActionPreference = 'Stop'\n"
            "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
            ". $Support\n"
            "$command = (Get-Content -Raw -LiteralPath $Catalog | ConvertFrom-Json).routes |\n"
            "    Where-Object stage -eq 'ion_processor_static' | ForEach-Object command\n"
            "Invoke-GateCatalogCommand -Command $command -RepoRoot $Root -PythonExe $PythonExe\n"
            "exit $LASTEXITCODE\n", encoding="utf-8")
        for should_pass in (True, False):
            with self.subTest(should_pass=should_pass):
                target.write_text(
                    "import unittest\nclass Probe(unittest.TestCase):\n"
                    "    def test_selected(self):\n"
                    f"        self.assertTrue({should_pass!r}, 'IP_DISCOVERY_FAILURE')\n",
                    encoding="utf-8")
                result = subprocess.run(
                    [PWSH, "-NoProfile", "-File", str(launcher), str(support), str(self.root),
                     sys.executable, str(REPO / "tools/repository/gate_catalog.json")],
                    cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=30)
                output = result.stdout + result.stderr
                self.assertIn("Ran 1 test", output)
                self.assertEqual(result.returncode, 0 if should_pass else 1, output)
                if not should_pass:
                    self.assertIn("IP_DISCOVERY_FAILURE", output)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_project_ruff_default_and_parent_delegation_keep_exact_scope(self):
        for project in RUFF_PROJECTS:
            with self.subTest(project=project):
                self.log.unlink(missing_ok=True)
                direct = self.run_gate(project)
                self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
                ruff = [row for row in self.calls() if row[0] == "ruff"]
                expected_ruff = [f"src/msplatform/components/{project}"]
                if project == RUFF_PROJECTS[0]:
                    expected_ruff += ["src/msplatform/adapters/comsol/ei_model.py"]
                elif project == RUFF_PROJECTS[1]:
                    expected_ruff += ["src/msplatform/adapters/comsol/wehnelt_model.py"]
                else:
                    expected_ruff += [
                        "src/msplatform/adapters/simion/dual_cone_geometry.py",
                        "src/msplatform/adapters/simion/dual_cone_input_files.py",
                        "src/msplatform/inputs/sds_preparation.py",
                        "src/msplatform/applications/sds_preparation.py",
                        "src/msplatform/adapters/simion/dual_cone_transport_operations.py",
                        "src/msplatform/adapters/simion/dual_cone_model_projection.py",
                        "src/msplatform/adapters/simion/dual_cone_stage_operations.py",
                        "src/msplatform/adapters/comsol/gas_flow.py",
                        "src/msplatform/inputs/sds_collision_source.py",
                        "src/msplatform/applications/sds_collision_source.py",
                        "src/msplatform/applications/dual_cone_native.py",
                        "src/msplatform/results/dual_cone_stage_source.py",
                    ]
                expected_ruff.append(f"tests/components/{project}")
                self.assertEqual(ruff, [["ruff", "check", *expected_ruff]])
                self.log.unlink()
                delegated = self.run_gate(project, "-RuffHandledByParent", fail="ruff")
                self.assertEqual(delegated.returncode, 0, delegated.stdout + delegated.stderr)
                self.assertIn("RUFF=HANDLED_BY_PARENT", delegated.stdout)
                self.assertFalse(any(row[0] == "ruff" for row in self.calls()))
                self.assertTrue(any(row[0] == "gate_unittest" for row in self.calls()))
                failed = self.run_gate(project, fail="ruff")
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("Ruff checks failed", failed.stderr)

    def test_all_four_wrappers_use_public_runner_and_propagate_exit_seven(self):
        for project in (*RUFF_PROJECTS, OA):
            with self.subTest(project=project):
                self.log.unlink(missing_ok=True)
                direct = self.run_gate(project)
                self.assertEqual(direct.returncode, 0, direct.stdout+direct.stderr)
                calls = [row for row in self.calls() if row[0] == "gate_unittest"]
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][1], "discover")
                start = calls[0].index("-s")+1
                expected = self.root/"tests/components"/project
                if project == OA:
                    expected = expected/"analysis"
                selected = Path(calls[0][start])
                self.assertEqual((selected if selected.is_absolute() else self.root/selected).resolve(), expected.resolve())
                self.log.unlink()
                failed = self.run_gate(project, fail="gate_unittest")
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("GATE_FIXTURE_EXIT=7", failed.stderr)
                self.assertNotIn("PROJECT_GATE=PASS", failed.stdout)
                self.assertFalse(any(row[0] == "ruff" for row in self.calls()))

    def test_mr_owner_contracts_default_skip_and_failure_preserve_real_preflight(self):
        direct = self.run_gate(MR, "-PreflightOnly")
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        self.assertEqual(sum(row[0] == "owner_contracts" for row in self.calls()), 1)
        self.assertIn(["owner_contracts", "--validate-owners"], self.calls())
        self.log.unlink()
        delegated = self.run_gate(MR, "-PreflightOnly", "-OwnerContractsPrevalidated", fail="owner_contracts")
        self.assertEqual(delegated.returncode, 0, delegated.stdout + delegated.stderr)
        self.assertIn("OWNER_CONTRACTS=PREVALIDATED", delegated.stdout)
        self.assertFalse(any(row[0] == "owner_contracts" for row in self.calls()))
        failed = self.run_gate(MR, "-PreflightOnly", fail="owner_contracts")
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn("owner source contracts are invalid", failed.stderr)
        (self.root / "tools/repository/mr_verify.ps1").write_text("function incomplete {\n", encoding="utf-8")
        syntax = self.run_gate(MR, "-PreflightOnly", "-OwnerContractsPrevalidated")
        self.assertNotEqual(syntax.returncode, 0)
        self.assertIn("ParserError", syntax.stderr)
        self.assertIn("mr_verify.ps1", syntax.stderr)


    def test_mr_selected_partition_accepts_assembly_test_module(self):
        module = "tests.assembly.multi_reflection_tof.analysis.test_assembly_interface"
        result = self.run_gate(MR, "-SelectedTestModules", module, "-PreflightValidated", "-OwnerContractsPrevalidated")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [row for row in self.calls() if row[0] == "gate_unittest"]
        self.assertEqual(calls, [["gate_unittest", module]])
        self.assertFalse(any(row[0] == "owner_contracts" for row in self.calls()))
        self.assertNotIn("OWNER_CONTRACTS=PREVALIDATED", result.stdout)
        self.assertIn("MRTOF_TEST_PARTITION=PASS", result.stdout)


    def test_actual_plain_lua_scripts_use_path_and_keep_explicit_authority_and_failure(self):
        lua = standalone_lua()
        self.assertIsNotNone(lua, "standalone Lua software-test dependency required")
        print("PROJECT_GATE_SOFTWARE_LUA=" + str(lua.resolve()))
        resources = [
            *(f"tests/components/{MR}/simion/{name}" for name in (
                "test_mr_transport_plane_events.lua", "test_mr_electrode_voltages.lua", "test_mirror_cycle_counter.lua")),
            "src/msplatform/adapters/simion/resources/mr_transport.lua",
            "src/msplatform/adapters/simion/resources/mr_electrode_voltages.lua",
            "src/msplatform/adapters/simion/resources/mirror_cycle_counter.lua",
            "src/msplatform/adapters/simion/resources/scientific_event_csv.lua",
            "src/msplatform/adapters/simion/resources/scientific_event_reconciliation.lua",
            "src/msplatform/adapters/simion/resources/voltage_waveforms.lua",
            f"tests/components/{OA}/simion/test_required_parameters.lua",
            f"tests/components/{OA}/simion/test_component_focus_iob_arguments.lua",
            f"tests/components/{OA}/simion/test_component_focus_callbacks.lua",
            "src/msplatform/adapters/simion/resources/build_two_zone_pa.lua",
            "src/msplatform/adapters/simion/resources/two_zone_accelerator.gem",
            "src/msplatform/adapters/simion/resources/component_focus.lua",
            "src/msplatform/adapters/simion/resources/build_component_focus_iob.lua",
            "src/msplatform/applications/resources/run_corridor_field_provider.ps1",
        ]
        for relative in resources:
            source, target = REPO / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            self.assertEqual(target.read_bytes(), source.read_bytes())
        lua_temporary = self.root / "private_lua_outputs"
        lua_temporary.mkdir()
        for project in (MR, OA):
            args = ("-PreflightOnly", "-OwnerContractsPrevalidated") if project == MR else ()
            with self.subTest(project=project, case="path"):
                result = self.run_gate(project, *args, automatic_lua=True, lua_directory=lua.parent, lua_temporary=lua_temporary)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if project == MR:
                    for marker in ("MR_TRANSPORT_PLANE_EVENTS=PASS", "MR_ELECTRODE_VOLTAGES=PASS",
                                   "PASS mirror_cycle_counter:"):
                        self.assertIn(marker, result.stdout)
                    self.assertNotIn("MRTOF_PLAIN_LUA=SKIP", result.stdout)
                else:
                    self.assertIn("ACCELERATOR_REQUIRED_PARAMETERS=PASS cases=26", result.stdout)
                    if not (lua.parent / "examples/test_plane/testplanelib.lua").is_file():
                        self.assertIn("ACCELERATOR_COMPONENT_FOCUS_CALLBACKS=SKIP REASON=official_test_plane_library_unavailable", result.stdout)
            with self.subTest(project=project, case="explicit"):
                explicit = self.run_gate(project, *args, "-LuaExe", str(lua),
                                         automatic_lua=True, lua_directory=lua.parent, lua_temporary=lua_temporary)
                self.assertEqual(explicit.returncode, 0, explicit.stdout + explicit.stderr)
            with self.subTest(project=project, case="missing_explicit"):
                missing = self.run_gate(project, *args, "-LuaExe", str(self.root / "missing-lua.exe"),
                                        automatic_lua=True, lua_directory=lua.parent, lua_temporary=lua_temporary)
                self.assertNotEqual(missing.returncode, 0)
                self.assertIn("Explicit Lua executable is missing", missing.stderr)
                self.assertNotIn("PROJECT_GATE=PASS", missing.stdout)
            dependency = self.root / ("src/msplatform/adapters/simion/resources/mr_electrode_voltages.lua" if project == MR
                                      else "src/msplatform/adapters/simion/resources/two_zone_accelerator.gem")
            payload = dependency.read_bytes()
            dependency.unlink()
            try:
                with self.subTest(project=project, case="actual_script_nonzero"):
                    failed = self.run_gate(project, *args, automatic_lua=True, lua_directory=lua.parent, lua_temporary=lua_temporary)
                    self.assertNotEqual(failed.returncode, 0)
                    self.assertIn("plain-Lua regression failed" if project == MR else
                                  "Lua parameter-contract regression failed", failed.stderr)
                    self.assertNotIn("PROJECT_GATE=PASS", failed.stdout)
            finally:
                dependency.write_bytes(payload)
            self.assertEqual(dependency.read_bytes(), payload)
            self.assertEqual(list(lua_temporary.iterdir()), [])

    def test_total_grade_level_is_rejected_before_any_project_work(self):
        for project in RUFF_PROJECTS:
            with self.subTest(project=project):
                self.log.unlink(missing_ok=True)
                result = self.run_gate(project, "-Level", "Candidate")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Level", result.stderr)
                self.assertEqual(self.calls(), [])
                self.assertNotIn("PROJECT_GATE=PASS", result.stdout)


if __name__ == "__main__":
    unittest.main()
