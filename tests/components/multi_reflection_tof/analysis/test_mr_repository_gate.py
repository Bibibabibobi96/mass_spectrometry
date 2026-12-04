"""Repository dispatch/parsing fixtures, with no host admission or real test gate."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[4]
GATE = REPO / "tools/repository/mr_verify.ps1"
PWSH = shutil.which("pwsh")


@unittest.skipUnless(PWSH, "PowerShell 7 required")
class MrRepositoryGateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="mr_repo_gate_dispatch_")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.calls_path = self.root / "calls.jsonl"
        self.gate = self.root / "tools/repository/mr_verify.ps1"
        self.gate.parent.mkdir(parents=True)
        shutil.copyfile(GATE, self.gate)
        resources = self.root / "src/msplatform/execution/resources"
        resources.mkdir(parents=True)
        shutil.copyfile(REPO / "src/msplatform/execution/resources/require_powershell7.ps1",
                        resources / "require_powershell7.ps1")
        (resources / "workspace_paths.ps1").write_text("# Explicit fixture host path only.\n")
        # Admission is deliberately outside this protocol fixture's authority.
        (resources / "host_execution_lease.ps1").write_text(
            "param($HostContext)\n"
            "function Enter-HostExecutionLease { param($Role) "
            "Add-Content $env:MR_GATE_CALLS ('[\"enter\",\"'+$Role+'\"]');return @{} }\n"
            "function Exit-HostExecutionLease { param($Lease) Add-Content $env:MR_GATE_CALLS '[\"exit\"]' }\n")
        module = (
            "import json,os,sys\nfrom pathlib import Path\n"
            "name=Path(__file__).stem\n"
            "with Path(os.environ['MR_GATE_CALLS']).open('a') as f: f.write(json.dumps([name,*sys.argv[1:]])+'\\n')\n"
            "raise SystemExit(7 if os.environ.get('MR_GATE_FAIL')==name else 0)\n"
        )
        for name in ("gate_unittest.py", "build_project_registry.py"):
            (self.gate.parent / name).write_text(module)
        self.runner = self.root / "src/msplatform/applications/resources/mr_condition.ps1"
        self.runner.parent.mkdir(parents=True)
        self.runner.write_text("# Inert syntax fixture, never executed.\n")
        runner_section = GATE.read_text(encoding="utf-8").split("$runnerPaths = @(", 1)[1].split(
            "$runnerPaths |", 1)[0]
        for relative in re.findall(r"Join-Path \$repoRoot '([^']+\.ps1)'", runner_section):
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text("# Inert syntax fixture, never executed.\n")
        native = self.root / "src/msplatform/adapters/simion/resources"
        native.mkdir(parents=True, exist_ok=True)
        comsol = self.root / "src/msplatform/adapters/comsol/launcher/run_corridor_field_provider.ps1"
        comsol.parent.mkdir(parents=True, exist_ok=True)
        comsol.write_text("# Inert syntax fixture, never executed.\n")
        self.test_root = self.root / "tests/components/multi_reflection_tof"
        for relative in ("analysis/test_one.py", "contracts/test_two.py"):
            path = self.test_root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Dispatch fixture, never imported.\n")
        lua_root = self.test_root / "simion"
        lua_root.mkdir()
        for name in ("test_mr_transport_plane_events.lua", "test_mr_electrode_voltages.lua", "test_mirror_cycle_counter.lua"):
            (lua_root / name).write_text("-- Dispatch fixture, never evaluated as Lua.\n")
        self.lua = self.root / "lua-probe.ps1"
        self.lua.write_text(
            "param($Source,$RepoRoot)\n"
            "Add-Content $env:MR_GATE_CALLS (ConvertTo-Json -Compress @('lua',[IO.Path]::GetFileName($Source),$RepoRoot))\n"
            "if($env:MR_GATE_FAIL-eq'lua'){exit 7};exit 0\n")

    def run_gate(self, *, level="Static", selected=(), changed=(), preflight=False,
                 validated=False, registry=False, fail=""):
        self.calls_path.unlink(missing_ok=True)
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        command = f"& {quote(self.gate)} -PythonExe {quote(sys.executable)} -LuaExe {quote(self.lua)} -Level {quote(level)}"
        for name, enabled in (("PreflightOnly", preflight), ("PreflightValidated", validated), ("RegistryPrevalidated", registry)):
            if enabled:
                command += " -" + name
        for name, modules in (("SelectedTestModules", selected), ("ChangedTestModules", changed)):
            if modules:
                command += " -" + name + " @(" + ",".join(map(quote, modules)) + ")"
        result = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-Command", command], cwd=self.root,
            env=dict(os.environ, MR_GATE_CALLS=str(self.calls_path), MR_GATE_FAIL=fail,
                MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(self.root / "never-created-host.sqlite3"),
                ProgramFiles=str(self.root / "no-vendor")),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        calls = [json.loads(line) for line in self.calls_path.read_text().splitlines()] if self.calls_path.exists() else []
        self.assertFalse((self.root / "never-created-host.sqlite3").exists())
        return result, calls

    def test_gate_is_repository_only_and_not_packaged(self):
        from importlib.resources import files
        self.assertTrue(GATE.is_file())
        self.assertFalse((REPO / "src/msplatform/workflows/resources/mr_verify.ps1").exists())
        self.assertFalse(files("msplatform.workflows").joinpath("resources/mr_verify.ps1").is_file())
        source = GATE.read_text(encoding="utf-8")
        self.assertIn("(Join-Path $PSScriptRoot '../..')", source)
        self.assertIn("Get-Item -LiteralPath $PSCommandPath", source)

    def test_core_static_and_partition_keep_actual_dispatch_scope(self):
        extra = "tests.assembly.multi_reflection_tof.test_scope"
        result, calls = self.run_gate(level="Core", changed=(extra,))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        tests = next(call[1:] for call in calls if call[0] == "gate_unittest")
        self.assertEqual(len(tests), 5)
        self.assertIn(extra, tests)
        self.assertIn("tests.components.multi_reflection_tof.analysis.test_native_corridor_plan", tests)
        self.assertEqual(sum(call[0] == "lua" for call in calls), 3)
        self.assertEqual(calls[0], ["enter", "GATE"])
        self.assertEqual(calls[-1], ["exit"])

        result, calls = self.run_gate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(next(call[1:] for call in calls if call[0] == "gate_unittest"), [
            "tests.components.multi_reflection_tof.analysis.test_one",
            "tests.components.multi_reflection_tof.contracts.test_two",
        ])
        module = "tests.components.multi_reflection_tof.analysis.test_one"
        result, calls = self.run_gate(selected=(module,), validated=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([call for call in calls if call[0] == "gate_unittest"], [["gate_unittest", module]])
        self.assertFalse(any(call[0] in {"lua", "build_project_registry"} for call in calls))
        self.assertIn("FULL_PROJECT_GATE=False", result.stdout)
        self.assertNotIn("PROJECT_GATE=PASS", result.stdout)

    def test_preflight_syntax_and_failures_are_not_success_claims(self):
        result, calls = self.run_gate(preflight=True, registry=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any(call[0] in {"gate_unittest", "build_project_registry"} for call in calls))
        self.assertIn("MRTOF_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED", result.stdout)
        self.assertNotIn("PROJECT_GATE=PASS", result.stdout)
        self.runner.write_text("function incomplete {\n")
        result, calls = self.run_gate(preflight=True, registry=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PowerShell syntax gate failed", result.stderr)
        self.assertEqual(calls[-1], ["exit"])
        self.runner.write_text("# Inert syntax fixture.\n")
        for failed, message in (("build_project_registry", "registration is stale"), ("gate_unittest", "core contract tests failed"), ("lua", "plain-Lua regression failed")):
            result, calls = self.run_gate(level="Core", fail=failed)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertEqual(calls[-1], ["exit"])
            self.assertNotIn("PROJECT_GATE=PASS", result.stdout)

    def test_mr_preflight_has_no_retired_solidworks_writer_dependency(self):
        self.assertNotIn("mr_cad_worker.ps1", self.gate.read_text(encoding="utf-8"))
        self.assertFalse((self.root / "src/msplatform/adapters/solidworks").exists())
        result, calls = self.run_gate(preflight=True, registry=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(any(call[0] == "gate_unittest" for call in calls))
        self.assertFalse((self.root / "src/msplatform/adapters/solidworks").exists())

    def test_partition_duplicates_foreign_and_mixed_modes_refuse(self):
        module = "tests.components.multi_reflection_tof.analysis.test_one"
        for options in (dict(selected=(module, module), validated=True), dict(selected=("tests.foreign.test_case",), validated=True),
                        dict(preflight=True, selected=(module,)), dict(validated=True)):
            with self.subTest(options=options):
                result, calls = self.run_gate(**options)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any(call[0] == "gate_unittest" for call in calls))
                self.assertNotIn("PROJECT_GATE=PASS", result.stdout)
