"""Exercise owner test selection and failure propagation through public verification."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from tests.contracts.test_support.source_copy import copy_workspace_path_support


REPO_ROOT = Path(__file__).resolve().parents[2]
MR = "tests/components/multi_reflection_tof"
RF = "tests/components/rf_multipole_ion_optics"
RF_COMSOL_NUMERICS_CONSUMERS = (
    "test_analyze_comsol_particle_state_metrics",
    "test_comsol_mass_filter_contract",
    "test_comsol_workflow_architecture_contract",
    "test_frozen_particle_policy_package",
    "test_rf_mass_filter_comsol_worker",
)


def copy_common_script(common: Path, name: str) -> None:
    source = REPO_ROOT / ("src/msplatform/execution/resources" if name == "require_powershell7.ps1" else "tools/repository") / name
    if name == "verify.ps1":
        content = source.read_text(encoding="utf-8").replace(
            "(Get-Command python -ErrorAction Stop).Source",
            "(Get-Command python -ErrorAction Stop).Path",
        )
        (common / name).write_text(content, encoding="utf-8")
    else:
        shutil.copyfile(source, common / name)
    if name in {"require_powershell7.ps1", "parallel_gate_support.ps1"}:
        resources = common.parent.parent / "src/msplatform/execution/resources"
        resources.mkdir(parents=True, exist_ok=True)
        if name == "parallel_gate_support.ps1":
            shutil.copyfile(REPO_ROOT / "src/msplatform/execution/resources/resource_process_support.ps1",
                            resources / "resource_process_support.ps1")
    if name == "require_powershell7.ps1":
        resources = common.parent.parent / "src/msplatform/execution/resources"
        resources.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, resources / name)
        (resources / "host_execution_lease.ps1").write_text(
            ". (Join-Path $PSScriptRoot '../../../../tools/repository/host_execution_lease.ps1') @args\n",
            encoding="utf-8",
        )


def powershell_literal(value: str | Path) -> str:
    """Quote a literal PowerShell argument without interpolation."""
    return "'" + str(value).replace("'", "''") + "'"


def write_planned_request(root: Path, request: Path, paths: list[str] | None) -> None:
    """Use the parent's real selector once, then exercise only resolved dispatch."""
    command = ("& " + powershell_literal(root / "tools/repository/verify.ps1") +
               " -PythonExe " + powershell_literal(sys.executable) +
               " -PlanOnly -InternalRequestPath " + powershell_literal(request))
    command += " -FullScope" if paths is None else " -ChangedPath @(" + ",".join(map(powershell_literal, paths)) + ")"
    result = subprocess.run(["pwsh", "-NoProfile", "-Command", command], cwd=root,
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    if result.returncode:
        raise AssertionError(result.stdout + result.stderr)


def selected_stages(root: Path, request: Path, paths: list[str]) -> dict:
    write_planned_request(root, request, paths)
    return {row["name"]: row for row in json.loads(
        request.read_text(encoding="utf-8-sig"))["stages"] if row["selected"]}


def common_stage(stages):
    rows = [row for name, row in stages.items()
            if name == "machine_contracts" or name.startswith("machine_contracts__tests_")]
    if not rows:
        raise AssertionError("common-contract stage is missing")
    merged = dict(rows[0])
    arguments = []
    for row in rows:
        arguments.extend(row["command"]["arguments"])
    arguments = [argument[:-3].replace("/", ".") if argument.startswith("tests/contracts/test_")
                 and argument.endswith(".py") else argument for argument in arguments]
    arguments += [argument.replace(".", "/") + ".py" for argument in arguments
                  if argument.startswith("tests.contracts.test_")]
    merged["command"] = dict(merged["command"], arguments=arguments)
    return merged


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell Core is required")
class ChangedTestSelectionTests(unittest.TestCase):
    def test_ip_and_single_reflection_owners_report_failure_and_per_test_duration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="project_gate_fixture_") as directory:
            root = Path(directory) / "checkout"
            self.copy_checkout(root)
            single = "single_reflection_oa_tof_mass_analyzer"
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            catalog = json.loads((root / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
            for project, stage in (("ion_processor", "ion_processor_static"),
                                   (single, "orthogonal_accelerator__single_reflection_tof_static")):
                command = next(route["command"] for route in catalog["routes"] if route["stage"] == stage)
                if project == single:
                    self.assertEqual(command["runner"], "powershell")
                    owner_script = root / command["script"]
                    self.assertTrue(owner_script.is_file(), owner_script)
                    arguments = ["pwsh", "-NoProfile", "-File", str(owner_script),
                                 "-PythonExe", sys.executable, "-SelectedTestModules",
                                 f"tests.components.{project}.test_probe", "-PreflightValidated"]
                else:
                    self.assertEqual(command["runner"], "python")
                    arguments = [sys.executable, *command["arguments"]]
                tests = root / "tests/components" / project
                shutil.rmtree(tests)
                tests.mkdir(parents=True)
                for fails in (False, True):
                    with self.subTest(project=project, fails=fails):
                        (tests / "test_probe.py").write_text(
                            "import unittest\nclass Probe(unittest.TestCase):\n"
                            f"    def test_probe(self): self.assertFalse({fails!r}, 'PROJECT_OWNER_PROBE')\n",
                            encoding="utf-8")
                        result = subprocess.run(arguments, cwd=root, env=environment, capture_output=True, text=True,
                                                encoding="utf-8", errors="replace", timeout=60)
                        output = result.stdout + result.stderr
                        self.assertEqual(result.returncode != 0, fails, output)
                        self.assertIn("TEST_DURATION_SECONDS=", output)
                        self.assertIn("Ran 1 test", output)
                        if fails:
                            self.assertIn("TEST_FAILURE_IMMEDIATE=", output)
                            self.assertIn("PROJECT_OWNER_PROBE", output)
                        elif project == single:
                            self.assertIn("OA_TEST_PARTITION=PASS", output)
                        else:
                            self.assertRegex(output, r"(?m)^OK\r?$")

    def test_integration_owner_reports_failure_and_per_test_duration(self) -> None:
        with tempfile.TemporaryDirectory(prefix="integration_gate_fixture_") as directory:
            root = Path(directory)
            for subdir in ("tools/repository", "tests/execution", "tests/assembly"):
                (root / subdir).mkdir(parents=True)
            (root / "tests/__init__.py").write_text("", encoding="utf-8")
            shutil.copyfile(REPO_ROOT / "tools/repository/verify_integration.ps1", root / "tools/repository/verify_integration.ps1")
            for name in ("require_powershell7.ps1", "gate_unittest.py"):
                copy_common_script(root / "tools/repository", name)
            (root / "tools/repository/host_execution_lease.ps1").write_text(
                "function Enter-HostExecutionLease { param($Role) return @{} }\n"
                "function Exit-HostExecutionLease { param($Lease) }\n", encoding="utf-8")
            (root / "ruff").mkdir()
            (root / "ruff/__init__.py").write_text("", encoding="utf-8")
            (root / "ruff/__main__.py").write_text("# Inert lint prerequisite.\n", encoding="utf-8")
            (root / "tests/execution/test_probe.py").write_text(
                "import unittest\nclass Probe(unittest.TestCase):\n"
                "    def test_failure(self): self.fail('INTEGRATION_OWNER_PROBE')\n", encoding="utf-8")
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify_integration.ps1"),
                 "-PythonExe", sys.executable], cwd=root, env=environment, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=60,
            )
            output = result.stdout + result.stderr
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn("TEST_FAILURE_IMMEDIATE=", output)
            self.assertIn("INTEGRATION_OWNER_PROBE", output)
            self.assertIn("TEST_DURATION_SECONDS=", output)

    def test_integration_selected_partition_admits_only_existing_owned_dependency_modules(self) -> None:
        with tempfile.TemporaryDirectory(prefix="integration_dependency_fixture_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            for folder in (common, *(root / ("tests/" + name) for name in ("assembly", "execution", "contracts"))):
                folder.mkdir(parents=True)
            for name in ("verify_integration.ps1", "gate_catalog_support.ps1", "parallel_gate_support.ps1",
                         "require_powershell7.ps1", "gate_unittest.py"):
                copy_common_script(common, name)
            (common / "host_execution_lease.ps1").write_text(
                "function Enter-HostExecutionLease { param($Role) return @{} }\n"
                "function Exit-HostExecutionLease { param($Lease) }\n", encoding="utf-8",
            )
            catalog = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
            route = next(route for route in catalog["routes"] if route["stage"] == "instrument_assembly")
            route.pop("runtime_dependencies_path")
            catalog["routes"] = [route]
            (common / "gate_catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            direct = "tests.execution.test_owner_probe"
            shared = "tests.contracts.test_assembly_pulse_workbench"
            native = "tests.contracts.test_simion_assembly_collision_carrier_plan"
            foreign = "tests.contracts.test_foreign_probe"
            for package in ("tests", "tests/assembly", "tests/execution", "tests/contracts"):
                (root / package / "__init__.py").write_text("", encoding="utf-8")
            for name in (direct, shared, native, foreign):
                (root / (name.replace(".", "/") + ".py")).write_text(
                    "import unittest\nclass Probe(unittest.TestCase):\n"
                    "    def test_probe(self): self.assertTrue(True)\n", encoding="utf-8",
                )

            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)

            def run(modules: list[str]) -> subprocess.CompletedProcess[str]:
                arguments = ("& " + powershell_literal(common / "verify_integration.ps1") +
                             " -PythonExe " + powershell_literal(sys.executable) +
                             " -PreflightValidated -SelectedTestModules @(" +
                             ",".join(map(powershell_literal, modules)) + ")")
                return subprocess.run(["pwsh", "-NoProfile", "-Command", arguments], cwd=root, env=environment,
                                      capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace")

            result = run([direct, shared, native])
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("Ran 3 tests", output)
            self.assertIn("INTEGRATION_TEST_PARTITION=PASS", output)
            (root / (shared.replace(".", "/") + ".py")).unlink()
            for modules in ([direct, native, native], [direct, foreign], [direct, shared],
                            ["tests.execution.test_missing"], ["tests.execution..test_owner_probe"]):
                with self.subTest(modules=modules):
                    result = run(modules)
                    output = result.stdout + result.stderr
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn("duplicate, missing or foreign modules", output)
                    self.assertNotIn("TEST_DURATION_SECONDS=", output)

    def check_integration_partitions(self, gate_name: str) -> None:
        with tempfile.TemporaryDirectory(prefix="integration_partition_fixture_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            tests = root / "tests/execution"
            for path in (common, tests, root / "tests/assembly",
                         root / "temporary", root / "ruff", root / "src/msplatform/components"):
                path.mkdir(parents=True)
            # Match the checked-out test packages for dotted shard imports.
            (root / "tests/__init__.py").write_text("", encoding="utf-8")
            (tests / "__init__.py").write_text("", encoding="utf-8")
            for name in ("verify.ps1", "parallel_gate_support.ps1",
                         "gate_catalog_support.ps1", "require_powershell7.ps1", "gate_unittest.py"):
                copy_common_script(common, name)
            shutil.copyfile(REPO_ROOT / "tools/repository/verify_integration.ps1",
                            root / "tools/repository/verify_integration.ps1")
            catalog = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
            route = next(route for route in catalog["routes"] if route["stage"] == "instrument_assembly")
            # The source inventory is tested separately; this fixture isolates
            # the real catalog's partition and the real owner's execution.
            route.pop("runtime_dependencies_path")
            route["matches"].append(dict(exact="src/msplatform/workflows/fixture.py", reason="fixture_workflow_changed"))
            catalog["routes"] = [route]
            (common / "gate_catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
            (common / "host_execution_lease.ps1").write_text(
                "function Get-HostResourceBudget {param($Stage,$Role) @{}}\n"
                "function Enter-HostResourceStage {param($Stage,$Role,$Budget) @{}}\n"
                "function Exit-HostResourceStage {param($Lease)}\n"
                "function Enter-HostExecutionLease {param($Role) Set-Content (Join-Path $env:FIXTURE_OWNER_EVENTS ($PID.ToString()+'.enter')) $Role; @{}}\n"
                "function Exit-HostExecutionLease {param($Lease) Set-Content (Join-Path $env:FIXTURE_OWNER_EVENTS ($PID.ToString()+'.exit')) 'released'}\n", encoding="utf-8")
            (common / "verify_documentation.ps1").write_text("param($PythonExe,$StructureOnly,[string[]]$ChangedPath)\n", encoding="utf-8")
            (common / "verify_repository_hygiene.ps1").write_text("# inert hygiene fixture\n", encoding="utf-8")
            (root / "src/msplatform/workflows").mkdir()
            (root / "src/msplatform/workflows/fixture.py").write_text("pass\n", encoding="utf-8")
            (root / "fixture_extra.py").write_text(
                "import unittest\nclass Extra(unittest.TestCase):\n"
                "    def test_extra(self): self.assertTrue(True)\n", encoding="utf-8")
            for name in ("verify_repository_text_bytes", "verify_development_standards"):
                (common / (name + ".py")).write_text("pass\n", encoding="utf-8")
            (root / "ruff/__init__.py").write_text("", encoding="utf-8")
            (root / "ruff/__main__.py").write_text(
                "import os,sys\nfrom pathlib import Path\n"
                "owner = 'src/msplatform/workflows' in sys.argv\n"
                "if owner: (Path(os.environ['FIXTURE_OWNER_EVENTS'])/(str(os.getpid())+'.ruff')).write_text('owner')\n"
                "print('RUFF_OWNER_CHECK' if owner else 'RUFF_GLOBAL_CHECK')\n"
                "raise SystemExit(1 if os.environ.get('FIXTURE_RUFF_FAIL') else 0)\n",
                encoding="utf-8")
            for name in "abcdef":
                (tests / f"test_{name}.py").write_text(
                    "import os,unittest\nclass Probe(unittest.TestCase):\n"
                    f"    def test_probe(self): self.assertFalse({name!r} == 'b' and "
                    "bool(os.environ.get('FIXTURE_SHARD_FAIL')), 'INTEGRATION_SHARD_FAILURE')\n",
                    encoding="utf-8")
            environment = dict(os.environ, TEMP=str(root / "temporary"), TMP=str(root / "temporary"))
            environment.pop("PYTHONPATH", None)
            environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
            for failure in (("", "shard", "ruff", "thin") if gate_name == "Changed" else ("", "shard", "ruff")):
                with self.subTest(failure=failure):
                    events = root / ((failure or "success") + "_events")
                    events.mkdir()
                    environment["FIXTURE_OWNER_EVENTS"] = str(events)
                    environment.pop("FIXTURE_RUFF_FAIL", None)
                    environment.pop("FIXTURE_SHARD_FAIL", None)
                    if failure in {"shard", "ruff"}:
                        environment["FIXTURE_" + failure.upper() + "_FAIL"] = "1"
                    summary = root / ((failure or "success") + ".json")
                    arguments = ["pwsh", "-NoProfile", "-File", str(common / "verify.ps1"), "-Scope", gate_name,
                                 "-PythonExe", sys.executable, "-MaxConcurrency", "4", "-SummaryPath", str(summary)]
                    if gate_name == "Changed":
                        arguments.extend(["-ChangedPath", "tests/execution/test_a.py" if failure == "thin"
                                          else "src/msplatform/workflows/fixture.py"])
                    result = subprocess.run(
                        arguments,
                        cwd=root, env=environment, capture_output=True, text=True, encoding="utf-8",
                        errors="replace", timeout=90,
                    )
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode != 0, failure in {"shard", "ruff"}, output)
                    report = json.loads(summary.read_text(encoding="utf-8"))
                    stages = {stage["name"]: stage for stage in report["stages"]}
                    parts = [stage for name, stage in stages.items()
                             if name.startswith("instrument_assembly__tests_")]
                    modules = [module for part in parts for module in part["command"]["parameters"]["SelectedTestModules"]]
                    if failure == "thin":
                        self.assertFalse(parts, output)
                        selected = stages["instrument_assembly"]
                        self.assertEqual(selected["command"]["arguments"], ["-m", "tools.repository.gate_unittest", "tests/execution/test_a.py"])
                        self.assertEqual(len(selected["test_durations"]), 1, output)
                        self.assertFalse(list(events.glob("*.ruff")), output)
                        continue
                    self.assertEqual(len(parts), 4)
                    self.assertCountEqual(modules, [f"tests.execution.test_{name}" for name in "abcdef"])
                    self.assertEqual(len(modules), len(set(modules)))
                    self.assertFalse(list(events.glob("*.ruff")), output)
                    entered = {path.stem for path in events.glob("*.enter")}
                    exited = {path.stem for path in events.glob("*.exit")}
                    if gate_name == "Changed" and failure:
                        self.assertLessEqual(len(entered), 4, output)
                    else:
                        self.assertEqual(len(entered), 4, output)
                    self.assertEqual(exited, entered, output)
                    self.assertTrue(all(path.read_text(encoding="utf-8-sig").strip() == "GATE"
                                        for path in events.glob("*.enter")), output)
                    self.assertEqual(stages["instrument_assembly"]["status"], "NOT_APPLICABLE", output)
                    if not (gate_name == "Changed" and failure == "ruff"):
                        self.assertEqual(sum(part["status"] == "FAIL" for part in parts), int(failure == "shard"), output)
                    if not (gate_name == "Changed" and failure):
                        self.assertEqual(sum(len(part["test_durations"]) for part in parts), 6, output)
                    if failure == "shard":
                        self.assertIn("TEST_FAILURE_IMMEDIATE=", output)
                        self.assertIn("INTEGRATION_SHARD_FAILURE", output)

    def test_repository_partitions_run_each_module_once_without_ruff_preflight(self) -> None:
        self.check_integration_partitions("Repository")

    def test_changed_scope_partitions_preserve_thin_selection_and_failure_policy(self) -> None:
        self.check_integration_partitions("Changed")


    def partial_python_partition_fixture(self, root: Path) -> tuple[str, list[str]]:
        """Real planner/dispatch with five tiny tests and an unselected failing peer."""
        common = root / "tools/repository"
        common.mkdir(parents=True)
        tests = root / "tests/contracts"
        tests.mkdir(parents=True)
        (root / "tests/__init__.py").write_text("", encoding="utf-8")
        (tests / "__init__.py").write_text("", encoding="utf-8")
        (root / "src/msplatform/components").mkdir(parents=True)
        for test_root in ("tests/assembly", "tests/execution"):
            (root / test_root).mkdir(parents=True)
        for name in ("verify.ps1", "parallel_gate_support.ps1", "gate_catalog_support.ps1",
                     "require_powershell7.ps1", "gate_unittest.py"):
            copy_common_script(common, name)
        (common / "host_execution_lease.ps1").write_text(
            "function Get-HostResourceBudget {param($Role,$Stage) @{}}\n"
            "function Enter-HostResourceStage {param($Role,$Stage,$Budget) @{}}\n"
            "function Exit-HostResourceStage {param($Lease)}\n", encoding="utf-8")
        (common / "verify_repository_hygiene.ps1").write_text("# Inert global check.\n", encoding="utf-8")
        (common / "verify_documentation.ps1").write_text(
            "param($PythonExe,$StructureOnly,[string[]]$ChangedPath)\n", encoding="utf-8")
        for name in ("verify_repository_text_bytes", "verify_development_standards"):
            (common / (name + ".py")).write_text("# Inert global check.\n", encoding="utf-8")
        (root / "ruff").mkdir()
        (root / "ruff/__init__.py").write_text("", encoding="utf-8")
        (root / "ruff/__main__.py").write_text("# Inert global lint.\n", encoding="utf-8")
        leaf = "tools/repository/partition_leaf.py"
        (root / leaf).parent.mkdir(parents=True, exist_ok=True)
        (root / leaf).write_text("# Explicit fixture dependency.\n", encoding="utf-8")
        (tests / "fixture_import.py").write_text("VALUE = 17\n", encoding="utf-8")
        (common / "prerequisite.py").write_text(
            "import os\nfrom pathlib import Path\n"
            "(Path(os.environ['PARTIAL_EVENTS'])/'prerequisite').write_text('ready')\n", encoding="utf-8")
        body = """import json,os,time,unittest
from pathlib import Path
from fixture_import import VALUE
KEY = '__KEY__'
def event(kind):
    root=Path(os.environ['PARTIAL_EVENTS'])
    (root/(KEY+'.'+kind)).write_text(json.dumps({'time':time.perf_counter_ns(),'pid':os.getpid()}))
class Probe(unittest.TestCase):
    def test_probe(self):
        root=Path(os.environ['PARTIAL_EVENTS'])
        self.assertEqual((root/'prerequisite').read_text(), 'ready')
        self.assertEqual(VALUE, 17)
        event('start')
        try:
            if KEY in ('a','b'):
                buddy='b' if KEY=='a' else 'a'
                deadline=time.monotonic()+5
                while not (root/(buddy+'.start')).exists() and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertTrue((root/(buddy+'.start')).exists(), 'SECOND_WORKER_NOT_STARTED')
            time.sleep(1.0 if KEY=='b' and os.environ.get('PARTIAL_FAIL') else .2)
            self.assertFalse(KEY=='a' and os.environ.get('PARTIAL_FAIL'), 'PARTIAL_FAILURE')
        finally:
            event('done')
"""
        modules = ["tests/contracts/test_" + name + ".py" for name in "abcde"]
        for name, relative in zip("abcde", modules):
            (root / relative).write_text(body.replace("__KEY__", name), encoding="utf-8")
        (tests / "test_unselected.py").write_text(
            "raise AssertionError('UNSELECTED_OWNER_TEST_MUST_NOT_RUN')\n", encoding="utf-8")
        catalog = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
        route = next(x for x in catalog["routes"] if x["stage"] == "machine_contracts")
        route["owner"] = "tests/contracts"
        route["matches"] = [dict(exact=leaf, reason="fixture_leaf"),
                            dict(prefix="tests/contracts/", reason="fixture_test_changed")]
        route["requires_stages"] = ["partition_prerequisite"]
        route["test_selection"]["dependencies"] = [dict(matches=[dict(exact=leaf, reason="fixture_leaf")],
                                                       modules=modules, dependency_profile="stdlib")]
        route["repository_gate_partition"]["count"] = 3
        route["repository_gate_partition"]["measured_seconds"] = {
            "test_a": 120, "test_b": 110, "test_c": 100, "test_d": 10, "test_e": 1}
        prerequisite = dict(stage="partition_prerequisite", dependency_profile="stdlib",
                            matches=[dict(exact="tools/repository/prerequisite.py", reason="fixture_prerequisite")],
                            command=dict(runner="python", arguments=["tools/repository/prerequisite.py"]))
        catalog["routes"] = [prerequisite, route]
        (common / "gate_catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        return leaf, modules

    def test_heavy_partial_python_dispatch_preserves_union_prerequisite_and_failure_drain(self) -> None:
        with tempfile.TemporaryDirectory(prefix="heavy_partial_dispatch_") as directory:
            root = Path(directory)
            leaf, modules = self.partial_python_partition_fixture(root)
            # Hold b until the real parent records failure, rather than assuming
            # its relative sleep exceeds a's process/receipt completion delay.
            for relative in modules:
                path = root / relative
                body = path.read_text(encoding="utf-8").replace(
                    "            time.sleep(1.0 if KEY=='b' and os.environ.get('PARTIAL_FAIL') else .2)",
                    """            if KEY=='b' and os.environ.get('PARTIAL_FAIL'):
                deadline=float(os.environ['PARTIAL_DISPATCH_DEADLINE'])
                while not (root/'parent.observed_failure').exists():
                    if time.monotonic() >= deadline:
                        raise AssertionError('PARENT_FAILURE_NOT_OBSERVED')
                    time.sleep(.01)
            else:
                time.sleep(.2)""")
                path.write_text(body, encoding="utf-8")
            with (root / "tools/repository/parallel_gate_support.ps1").open("a", encoding="utf-8") as stream:
                stream.write(r"""
$script:FixtureOriginalStageRecorder=${function:Set-GateStageResult}
function Set-GateStageResult {
    param($Summary, [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][Collections.IDictionary]$Result)
    & $script:FixtureOriginalStageRecorder @PSBoundParameters
    if($env:PARTIAL_FAIL-and$null-ne$Summary-and$Name.StartsWith('machine_contracts__tests_')-and
        $Result.Contains('status')-and$Result.status-eq'FAIL'){
        $observed=@{time=[long]([Diagnostics.Stopwatch]::GetTimestamp()*(1.0e9/[Diagnostics.Stopwatch]::Frequency));pid=$PID;stage=$Name}
        [IO.File]::WriteAllText((Join-Path $env:PARTIAL_EVENTS 'parent.observed_failure'),
            ($observed|ConvertTo-Json -Compress),[Text.UTF8Encoding]::new($false))
    }
}
""")
            catalog_path = root / "tools/repository/gate_catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            (root / "tools/repository/original_owner.ps1").write_text(
                "param($PythonExe,[switch]$PreflightOnly,[string[]]$SelectedTestModules)\n"
                "throw 'Original owner must not execute for a pure Python test subset'\n", encoding="utf-8")
            # Once compiled, all three cases use the same Python partition
            # runner. Check an omitted wrapper flag at planning time, then run
            # one converted-owner failure/drain and one Python-owner success.
            cases = (("missing", None), (True, True), (False, False))
            for preflight, failed in cases:
                with self.subTest(partition_preflight=preflight, failed=failed):
                    current = json.loads(json.dumps(catalog))
                    route = next(row for row in current["routes"] if row["stage"] == "machine_contracts")
                    if preflight is not False:
                        # Match a real PS owner whose pure test selection is
                        # converted to Python; a Python discovery owner itself
                        # must declare preflight=false to be a valid catalog.
                        route["command"] = dict(runner="powershell", script="tools/repository/original_owner.ps1",
                                                parameters=dict(PythonExe="{python}"))
                        route["repository_gate_command"] = dict(
                            runner="powershell", script="tools/repository/original_owner.ps1",
                            parameters=dict(PythonExe="{python}", PreflightOnly=True))
                        route["repository_gate_partition"]["parameter"] = "SelectedTestModules"
                    if preflight == "missing":
                        route.pop("partition_preflight", None)
                    else:
                        route["partition_preflight"] = preflight
                    catalog_path.write_text(json.dumps(current), encoding="utf-8")
                    plan_only = failed is None
                    case = f"{preflight}_{'plan' if plan_only else 'failed' if failed else 'success'}"
                    events = root / (case + "_events")
                    events.mkdir()
                    environment = dict(os.environ, PARTIAL_EVENTS=str(events),
                                       PARTIAL_DISPATCH_DEADLINE=str(time.monotonic() + 45))
                    environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
                    environment.pop("PARTIAL_FAIL", None)
                    if failed:
                        environment["PARTIAL_FAIL"] = "1"
                    summary = root / (case + ".json")
                    output_args = ["-PlanOnly", "-InternalRequestPath"] if plan_only else ["-SummaryPath"]
                    command = ["pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify.ps1"),
                               "-PythonExe", sys.executable, "-ChangedPath", leaf, "-MaxConcurrency", "2",
                               *output_args, str(summary)]
                    if preflight is not False:
                        command = ["pwsh", "-NoProfile", "-Command",
                                   "& " + powershell_literal(root / "tools/repository/verify.ps1") +
                                   " -PythonExe " + powershell_literal(sys.executable) + " -ChangedPath @(" +
                                   ",".join(map(powershell_literal, modules)) + ") -MaxConcurrency 2 " +
                                   " ".join(output_args) + " " + powershell_literal(summary)]
                    result = subprocess.run(
                        command, cwd=root, env=environment,
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode != 0, bool(failed), output)
                    receipt = json.loads(summary.read_text(encoding="utf-8"))
                    stages = {row["name"]: row for row in receipt["stages"] + receipt.get("skipped_stages", [])}
                    parent = stages["machine_contracts"]
                    decision = "reason" if plan_only else "selection_reason"
                    if plan_only:
                        self.assertFalse(parent["selected"], output)
                    else:
                        self.assertEqual(parent["status"], "NOT_APPLICABLE", output)
                    self.assertEqual(parent[decision], "selected_partial_python_tests_partitioned")
                    parts = [x for name, x in stages.items() if name.startswith("machine_contracts__tests_")]
                    self.assertEqual(len(parts), 3)
                    actual = [m for part in parts for m in part["command"]["arguments"][2:]]
                    self.assertCountEqual(actual, [m[:-3].replace("/", ".") for m in modules])
                    self.assertEqual(len(actual), len(set(actual)))
                    for part in parts:
                        self.assertEqual(part[decision], "selected_partial_python_test_partition")
                        self.assertEqual(part["dependency_profile"], "stdlib" if preflight is False else "locked")
                        self.assertEqual(part["requires_stages"], ["partition_prerequisite"])
                        self.assertEqual(part["command"]["python_path_roots"], [".", "tests/contracts/"])
                    if plan_only:
                        self.assertTrue(all(part["selected"] for part in parts))
                        self.assertTrue(stages["partition_prerequisite"]["selected"])
                        self.assertFalse(any(events.iterdir()), output)
                        continue
                    self.assertEqual(stages["partition_prerequisite"]["status"], "PASS", output)
                    starts = {p.stem: json.loads(p.read_text()) for p in events.glob("*.start")}
                    done = {p.stem: json.loads(p.read_text()) for p in events.glob("*.done")}
                    self.assertEqual(set(starts), set(done), output)
                    executed = [row["test"] for stage in stages.values() for row in stage["test_durations"]]
                    self.assertEqual(len(executed), len(set(executed)), output)
                    self.assertEqual(len(executed), len(starts), output)
                    self.assertIn("a", starts)
                    self.assertIn("b", starts)
                    timeline = sorted([(v["time"], 1) for v in starts.values()] +
                                      [(v["time"], -1) for v in done.values()])
                    active = peak = 0
                    for _, delta in timeline:
                        active += delta
                        peak = max(peak, active)
                    self.assertEqual(peak, 2, output)
                    if failed:
                        self.assertIn("PARTIAL_FAILURE", output)
                        self.assertCountEqual([part["status"] for part in parts], ["FAIL", "PASS", "BLOCKED"])
                        self.assertGreater(done["b"]["time"], done["a"]["time"])
                        observed = json.loads((events / "parent.observed_failure").read_text())
                        self.assertLess(done["a"]["time"], observed["time"])
                        self.assertLess(observed["time"], done["b"]["time"])
                        self.assertNotIn("c", starts, output)
                    else:
                        self.assertEqual(set(starts), set("abcde"))
                        self.assertEqual(sum(len(p["test_durations"]) for p in parts), 5)

    @unittest.skipUnless(os.name == "nt", "Windows gate subprocess dispatch is required")
    def test_installed_core_waits_for_selected_source_guards(self) -> None:
        with tempfile.TemporaryDirectory(prefix="installed_source_guard_") as directory:
            scratch = Path(directory)
            root = scratch / "checkout"
            leaf, _ = self.partial_python_partition_fixture(root)
            common = root / "tools/repository"
            gate = common / "verify.ps1"
            target = "tests/contracts/test_installed_scientific_core.py"
            (root / target).write_text(
                "import os, unittest\nfrom pathlib import Path\n"
                "class InstalledScientificCoreTests(unittest.TestCase):\n"
                "    def test_source_fixture(self): pass\n"
                "    def verify_single_wheel_smoke_outside_worktree(self):\n"
                "        events = Path(os.environ['SOURCE_GUARD_EVENTS'])\n"
                "        (events / 'install-start').touch()\n"
                "        self.assertTrue((events / 'standards').is_file())\n", encoding="utf-8")
            (common / "verify_development_standards.py").write_text(
                "import os, sys\nfrom pathlib import Path\n"
                "Path(os.environ['SOURCE_GUARD_EVENTS'], 'standards').touch()\n"
                "if os.environ['SOURCE_GUARD_RED'] == 'True': sys.exit('REJECT_SOURCE')\n", encoding="utf-8")
            catalog_path = common / "gate_catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            route = next(row for row in catalog["routes"] if row["stage"] == "machine_contracts")
            route["test_selection"]["dependencies"][0]["modules"] = [target]
            installed = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))["routes"]
            catalog["routes"].append(next(row for row in installed if row["stage"] == "installed_distribution"))
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")

            def git(*args):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, timeout=30)

            git("init", "--quiet")
            git("add", ".")
            git("-c", "user.name=Gate Test", "-c", "user.email=gate-test@example.invalid", "commit", "-qm", "fixture")
            (root / leaf).write_text("# Changed source selects the same installed test.\n", encoding="utf-8")
            (root / "src/msplatform/__init__.py").write_text("# Changed package entry.\n", encoding="utf-8")
            smoke = ("tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests."
                     "verify_single_wheel_smoke_outside_worktree")
            args = ["pwsh", "-NoProfile", "-File", str(gate), "-PythonExe", sys.executable, "-MaxConcurrency", "4"]
            request = scratch / "plan.json"
            planned = subprocess.run([*args, "-PlanOnly", "-InternalRequestPath", str(request)], cwd=root,
                                     capture_output=True, encoding="utf-8", errors="strict", timeout=45)
            self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
            stages = {row["name"]: row for row in json.loads(request.read_text(encoding="utf-8-sig"))["stages"]}
            self.assertEqual(stages["machine_contracts"]["command"]["arguments"][2:], [target])
            self.assertEqual(stages["installed_distribution"]["command"]["arguments"][2:], [smoke])
            self.assertIn("development_standards", stages["installed_distribution"]["requires_stages"])
            for red in (True, False):
                with self.subTest(red=red):
                    events = scratch / str(red)
                    events.mkdir()
                    summary = events / "summary.json"
                    env = dict(os.environ, SOURCE_GUARD_EVENTS=str(events), PARTIAL_EVENTS=str(events),
                               SOURCE_GUARD_RED=str(red))
                    env.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
                    result = subprocess.run([*args, "-InternalRequestPath", str(request), "-SummaryPath", str(summary)],
                                            cwd=root, env=env, capture_output=True, timeout=45)
                    # Windows PowerShell error decoration may mix encodings.
                    # Preserve any non-UTF-8 diagnostics; the JSON is read strictly below.
                    output = (result.stdout + result.stderr).decode("utf-8", errors="backslashreplace")
                    self.assertEqual(result.returncode != 0, red, output)
                    self.assertTrue((events / "standards").is_file(), output)
                    self.assertEqual((events / "install-start").is_file(), not red, output)
                    actual = {row["name"]: row for row in json.loads(summary.read_text(encoding="utf-8-sig"))["stages"]}
                    self.assertEqual(actual["installed_distribution"]["status"], "BLOCKED" if red else "PASS", output)
                    if red:
                        self.assertEqual(actual["installed_distribution"]["reason_code"], "PREREQUISITE_NOT_PASSED", output)

    def test_partial_python_partition_cost_guards_and_complete_owner_remain_distinct(self) -> None:
        with tempfile.TemporaryDirectory(prefix="partial_partition_plans_") as directory:
            root = Path(directory)
            leaf, modules = self.partial_python_partition_fixture(root)
            weights = {"test_a": 120, "test_b": 110, "test_c": 100, "test_d": 10, "test_e": 1}
            cases = [dict(name="heavy", weights=weights),
                     dict(name="short", weights={k: v / 100 for k, v in weights.items()}),
                     dict(name="unknown", weights={k: v for k, v in weights.items() if k != "test_e"}),
                     dict(name="estimated", weights={}, default_seconds=120),
                     dict(name="estimated_short", weights={}, default_seconds=1),
                     dict(name="serial", weights=weights, concurrency=1),
                     dict(name="inherited", weights=weights, token="inherited_fixture_grant"),
                     dict(name="no_benefit", weights={"test_a": 341}, modules=modules[:1]),
                     dict(name="only_tests", weights=weights, paths=modules),
                     dict(name="owner", weights=weights, scope="Owner"),
                     dict(name="repository", weights=weights, scope="Repository")]
            request = root / "cases.json"
            request.write_text(json.dumps(cases), encoding="utf-8")
            script = r"""
$ErrorActionPreference='Stop'
$catalog=Get-Content tools/repository/gate_catalog.json -Raw|ConvertFrom-Json -AsHashtable
$originalToken=$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN
try {
 foreach($case in @(Get-Content __CASES__ -Raw|ConvertFrom-Json -AsHashtable)) {
  $current=$catalog|ConvertTo-Json -Depth 32|ConvertFrom-Json -AsHashtable
  $route=$current.routes|Where-Object stage -eq machine_contracts
  $route.repository_gate_partition.measured_seconds=$case.weights
  if($case.ContainsKey('default_seconds')){$route.repository_gate_partition.default_seconds=$case.default_seconds}
  if($case.ContainsKey('modules')){$route.test_selection.dependencies[0].modules=$case.modules}
  $current|ConvertTo-Json -Depth 32|Set-Content tools/repository/gate_catalog.json -Encoding UTF8
  $env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN=if($case.ContainsKey('token')){$case.token}else{$null}
  $arguments=@{PythonExe=__PYTHON__;PlanOnly=$true;PlanPath=(Join-Path $PWD ($case.name+'.json'));
    MaxConcurrency=$(if($case.ContainsKey('concurrency')){$case.concurrency}else{2})}
  if($case.ContainsKey('scope')){
   $arguments.Scope=$case.scope
   if($case.scope-eq'Owner'){$arguments.Owner=@('tests/contracts')}
  }else{$arguments.ChangedPath=if($case.ContainsKey('paths')){$case.paths}else{@(__LEAF__)}}
  & tools/repository/verify.ps1 @arguments|Out-Null
 }
}finally{$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN=$originalToken}
"""
            script = script.replace("__CASES__", powershell_literal(request)).replace(
                "__PYTHON__", powershell_literal(sys.executable)).replace("__LEAF__", powershell_literal(leaf))
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root, env=environment,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for case in cases:
                with self.subTest(case=case["name"]):
                    plan = json.loads((root / (case["name"] + ".json")).read_text(encoding="utf-8-sig"))
                    parts = [s for s in plan["stages"] if s["name"].startswith("machine_contracts__tests_")]
                    is_complete = case["name"] in {"owner", "repository"}
                    partitioned = case["name"] in {"heavy", "unknown", "estimated", "only_tests"} or is_complete
                    self.assertEqual(len(parts), 3 if partitioned else 0)
                    stages = {s["name"]: s for s in plan["stages"] + plan["skipped_stages"]}
                    if partitioned:
                        actual = [m for part in parts for m in part["command"]["arguments"][2:]]
                        expected = [m[:-3].replace("/", ".") for m in modules]
                        if is_complete:
                            expected.append("tests.contracts.test_unselected")
                        self.assertCountEqual(actual, expected)
                        expected_reason = "complete_owner_test_partition" if is_complete else "selected_partial_python_test_partition"
                        self.assertTrue(all(p["reason"] == expected_reason for p in parts))
                        if not is_complete:
                            self.assertTrue(all(p["dependency_profile"] == ("locked" if case["name"] == "only_tests" else "stdlib") for p in parts))
                    else:
                        selected = common_stage(stages)
                        self.assertTrue(selected["selected"])
                        expected = case.get("modules", modules)
                        self.assertEqual(
                            [argument for argument in selected["command"]["arguments"][2:]
                             if argument.endswith(".py")],
                            expected,
                        )
                        self.assertEqual(selected["dependency_profile"], "stdlib")
                        self.assertEqual(selected["requires_stages"], ["partition_prerequisite"])


    def test_partial_partition_rejects_invalid_declared_default_before_dispatch(self) -> None:
        with tempfile.TemporaryDirectory(prefix="partial_invalid_cost_") as directory:
            root = Path(directory)
            leaf, _ = self.partial_python_partition_fixture(root)
            catalog_path = root / "tools/repository/gate_catalog.json"
            original = json.loads(catalog_path.read_text(encoding="utf-8"))
            for invalid in (0, -1):
                with self.subTest(default_seconds=invalid):
                    catalog = json.loads(json.dumps(original))
                    route = next(row for row in catalog["routes"] if row["stage"] == "machine_contracts")
                    route["repository_gate_partition"]["default_seconds"] = invalid
                    route["repository_gate_partition"]["measured_seconds"] = {}
                    catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
                    result = subprocess.run(["pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify.ps1"),
                        "-PythonExe", sys.executable, "-ChangedPath", leaf, "-MaxConcurrency", "2", "-PlanOnly"],
                        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                    self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("Invalid repository gate test partition", result.stdout + result.stderr)
                    self.assertFalse((root / "events").exists())

    def selected_powershell_fixture(self, root: Path) -> tuple[str, list[str]]:
        """Reuse the small Python fixture with the real integration replacement CLI."""
        _, originals = self.partial_python_partition_fixture(root)
        tests = root / "tests/execution"
        tests.mkdir(exist_ok=True)
        for relative in originals + ["tests/contracts/test_unselected.py"]:
            source = root / relative
            body = source.read_text(encoding="utf-8").replace(
                "from fixture_import import VALUE", "from tests.execution.fixture_import import VALUE")
            body = body.replace("if KEY in ('a','b'):", "if KEY in ('a','b') and os.environ.get('PARTIAL_PARALLEL'):")
            body = body.replace("class Probe(unittest.TestCase):", """def wait_for_event(name):
    deadline=float(os.environ['PARTIAL_DISPATCH_DEADLINE'])
    while not (Path(os.environ['PARTIAL_EVENTS'])/name).exists():
        if time.monotonic() >= deadline:
            raise AssertionError('DISPATCH_EVENT_NOT_OBSERVED: '+name)
        time.sleep(.01)
class Probe(unittest.TestCase):""")
            body = body.replace("            time.sleep(1.0 if KEY=='b' and os.environ.get('PARTIAL_FAIL') else .2)", """            if os.environ.get('PARTIAL_FAIL'):
                late=bool(os.environ.get('PARTIAL_LATE_FAILURE'))
                if KEY=='a' and late:
                    wait_for_event('c.start')
                elif (KEY=='b' and not late) or (KEY=='c' and late):
                    wait_for_event('parent.observed_failure')
            elif os.environ.get('PARTIAL_PARALLEL'):
                time.sleep(.2)""")
            body = body.replace("self.assertEqual(VALUE, 17)",
                                "self.assertEqual(VALUE, 17); self.assertEqual(len(list(root.glob('ruff.*'))), 1)")
            (tests / source.name).write_text(body, encoding="utf-8")
        with (root / "tools/repository/parallel_gate_support.ps1").open("a", encoding="utf-8") as stream:
            stream.write(r"""
$script:FixtureOriginalStageRecorder=${function:Set-GateStageResult}
function Set-GateStageResult {
    param($Summary, [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][Collections.IDictionary]$Result)
    & $script:FixtureOriginalStageRecorder @PSBoundParameters
    if($env:PARTIAL_FAIL-and$null-ne$Summary-and$Name.StartsWith('instrument_assembly__tests_')-and
        $Result.Contains('status')-and$Result.status-eq'FAIL'){
        $observed=@{time=[long]([Diagnostics.Stopwatch]::GetTimestamp()*(1.0e9/[Diagnostics.Stopwatch]::Frequency));pid=$PID;stage=$Name}
        [IO.File]::WriteAllText((Join-Path $env:PARTIAL_EVENTS 'parent.observed_failure'),
            ($observed|ConvertTo-Json -Compress),[Text.UTF8Encoding]::new($false))
    }
}
""")
        shutil.copyfile(root / "tests/contracts/fixture_import.py", tests / "fixture_import.py")
        shutil.copyfile(REPO_ROOT / "tools/repository/verify_integration.ps1", root / "tools/repository/verify_integration.ps1")
        with (root / "tools/repository/host_execution_lease.ps1").open("a", encoding="utf-8") as stream:
            stream.write("function Enter-HostExecutionLease {param($Role,$Stage) @{}}\n"
                         "function Exit-HostExecutionLease {param($Lease)}\n")
        (root / "ruff/__main__.py").write_text(
            "import os,sys\nfrom pathlib import Path\n"
            "kind='owner' if 'src/msplatform' in sys.argv else 'root'\n"
            "(Path(os.environ['PARTIAL_EVENTS'])/('ruff.'+kind)).write_text('ready')\n",
            encoding="utf-8")
        leaf = "src/msplatform/workflows/field_plan.py"
        (root / leaf).parent.mkdir()
        (root / leaf).write_text("# Known small source for the replacement consumer.\n", encoding="utf-8")
        modules = ["tests/execution/test_" + name + ".py" for name in "abcde"]
        path = root / "tools/repository/gate_catalog.json"
        catalog = json.loads(path.read_text(encoding="utf-8"))
        current = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
        route = next(x for x in current["routes"] if x["stage"] == "instrument_assembly")
        route.pop("runtime_dependencies_path")
        route["matches"] = [dict(exact=leaf, reason="fixture_field_plan"),
                            dict(prefix="tests/execution/", reason="fixture_test_changed")]
        route["requires_stages"] = ["partition_prerequisite"]
        route["test_selection"]["module_parameter"] = "SelectedTestModules"
        route["test_selection"]["dependencies"] = [dict(matches=[dict(exact=leaf, reason="fixture_field_plan")],
                                                       modules=modules, dependency_profile="stdlib")]
        route["repository_gate_partition"]["count"] = 4
        route["repository_gate_partition"]["measured_seconds"] = {
            "test_a": 120, "test_b": 110, "test_c": 100, "test_d": 10, "test_e": 1}
        catalog["routes"] = [catalog["routes"][0], route]
        path.write_text(json.dumps(catalog), encoding="utf-8")
        return leaf, modules

    def check_selected_powershell_dispatch(self, mode: str) -> None:
        with tempfile.TemporaryDirectory(prefix="powershell_subset_" + mode + "_") as directory:
            root = Path(directory)
            leaf, modules = self.selected_powershell_fixture(root)
            catalog_path = root / "tools/repository/gate_catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            route = catalog["routes"][1]
            if mode == "short":
                weights = route["repository_gate_partition"]["measured_seconds"]
                route["repository_gate_partition"]["measured_seconds"] = {k: v / 100 for k, v in weights.items()}
            elif mode == "no_shared_ruff":
                leaf = "src/msplatform/workflows/field_plan.json"
                (root / leaf).write_text("{}", encoding="utf-8")
                route["test_selection"]["dependencies"][0]["matches"][0]["exact"] = leaf
                route["matches"][0]["exact"] = leaf
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8")
            events = root / "events"
            events.mkdir()
            environment = dict(os.environ, PARTIAL_EVENTS=str(events))
            for key in ("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", "PARTIAL_PARALLEL", "PARTIAL_FAIL", "PARTIAL_LATE_FAILURE", "PARTIAL_DISPATCH_DEADLINE"):
                environment.pop(key, None)
            parallel = mode in {"heavy", "failed", "late_failure"}
            if parallel:
                environment["PARTIAL_PARALLEL"] = "1"
            if mode in {"failed", "late_failure"}:
                environment["PARTIAL_FAIL"] = "1"
            if mode == "late_failure":
                environment["PARTIAL_LATE_FAILURE"] = "1"
            if mode == "inherited":
                environment["MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN"] = "fixture_inherited_grant"
            summary = root / "summary.json"
            # Keep the existing 60s total subprocess budget; reserve its last 5s
            # for ordinary child/owner shutdown after a failed event condition.
            environment["PARTIAL_DISPATCH_DEADLINE"] = str(time.monotonic() + 55)
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify.ps1"),
                 "-PythonExe", sys.executable, "-ChangedPath", leaf, "-MaxConcurrency", "2",
                 "-SummaryPath", str(summary)], cwd=root,
                env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode != 0, mode in {"failed", "late_failure"}, output)
            stages = {x["name"]: x for x in json.loads(summary.read_text(encoding="utf-8"))["stages"]}
            parent = stages["instrument_assembly"]
            parts = [x for name, x in stages.items() if name.startswith("instrument_assembly__tests_")]
            self.assertEqual(len(parts), 4 if parallel else 0, output)
            executed = parts if parallel else [parent]
            actual = [m for part in executed for m in part["command"]["parameters"]["SelectedTestModules"]]
            self.assertCountEqual(actual, [m[:-3].replace("/", ".") for m in modules])
            for part in executed:
                self.assertEqual(part["command"]["script"], "tools/repository/verify_integration.ps1")
                self.assertNotIn("ChangedTestModules", part["command"]["parameters"])
                self.assertEqual(part["command"]["parameters"]["PythonExe"], sys.executable)
                self.assertEqual(part["dependency_profile"], "stdlib")
                self.assertIn("partition_prerequisite", part["requires_stages"])
                if mode != "no_shared_ruff":
                    self.assertTrue(part["command"]["parameters"]["PreflightValidated"])
                    self.assertIn("ruff_changed_python", part["requires_stages"])
                    self.assertEqual(stages["ruff_changed_python"]["status"], "PASS")
                    if part["started_at"]:
                        self.assertLessEqual(stages["ruff_changed_python"]["finished_at"], part["started_at"])
                else:
                    self.assertFalse(part["command"]["parameters"].get("PreflightValidated", False))
            self.assertEqual(len(list(events.glob("ruff.*"))), 1, output)
            self.assertTrue((events / ("ruff.owner" if mode == "no_shared_ruff" else "ruff.root")).exists())
            starts = {p.stem: json.loads(p.read_text()) for p in events.glob("*.start")}
            done = {p.stem: json.loads(p.read_text()) for p in events.glob("*.done")}
            self.assertEqual(set(starts), set(done), output)
            self.assertTrue({"a", "b"}.issubset(starts))
            if not parallel:
                self.assertEqual(len({row["pid"] for row in starts.values()}), 1, output)
            timeline = sorted([(v["time"], 1) for v in starts.values()] + [(v["time"], -1) for v in done.values()])
            active = peak = 0
            for _, delta in timeline:
                active += delta
                peak = max(peak, active)
            self.assertEqual(peak, 2 if parallel else 1, output)
            if mode in {"failed", "late_failure"}:
                observed = json.loads((events / "parent.observed_failure").read_text(encoding="utf-8"))
                print("SELECTED_POWERSHELL_DISPATCH_EVIDENCE=" + json.dumps(dict(
                    mode=mode, source=str(Path(__file__).resolve()), starts=starts, done=done,
                    observed_failure=observed, statuses=[p["status"] for p in parts])), flush=True)
                self.assertIn("PARTIAL_FAILURE", output)
                self.assertGreater(observed["time"], done["a"]["time"])
                if mode == "failed":
                    self.assertCountEqual([p["status"] for p in parts], ["FAIL", "PASS", "BLOCKED", "BLOCKED"])
                    self.assertEqual(set(starts), {"a", "b"})
                    self.assertGreater(done["b"]["time"], observed["time"])
                else:
                    self.assertCountEqual([p["status"] for p in parts], ["FAIL", "PASS", "PASS", "BLOCKED"])
                    self.assertEqual(set(starts), {"a", "b", "c"})
                    self.assertLess(done["b"]["time"], starts["c"]["time"])
                    self.assertLess(starts["c"]["time"], done["a"]["time"])
                    self.assertGreater(done["c"]["time"], observed["time"])
            else:
                self.assertEqual(set(starts), set("abcde"))
                self.assertEqual(sum(len(p["test_durations"]) for p in executed), 5)

    def test_selected_powershell_heavy_subset_partitions_and_failure_drain(self) -> None:
        for mode in ("heavy", "failed"):
            with self.subTest(mode=mode):
                self.check_selected_powershell_dispatch(mode)

    def test_selected_powershell_dispatches_ready_work_before_a_late_failure(self) -> None:
        self.check_selected_powershell_dispatch("late_failure")

    def test_selected_powershell_cost_fallbacks_keep_one_real_subset_and_ruff(self) -> None:
        # The shared planner's unknown-weight and one-worker cases are in the batched cost matrix.
        for mode in ("short", "inherited", "no_shared_ruff"):
            with self.subTest(mode=mode):
                self.check_selected_powershell_dispatch(mode)

    def test_selected_powershell_full_owner_and_repository_keep_complete_coverage(self) -> None:
        with tempfile.TemporaryDirectory(prefix="powershell_complete_plan_") as directory:
            root = Path(directory)
            _, modules = self.selected_powershell_fixture(root)
            script = r"""
$ErrorActionPreference='Stop'
foreach($scope in @('Owner','Repository')){
 $arguments=@{Scope=$scope;PythonExe=__PYTHON__;PlanOnly=$true;MaxConcurrency=2;
   PlanPath=(Join-Path $PWD ($scope+'.json'))}
 if($scope-eq'Owner'){$arguments.Owner=@('instrument_assembly')}
 & tools/repository/verify.ps1 @arguments|Out-Null
}
""".replace("__PYTHON__", powershell_literal(sys.executable))
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for scope in ("Owner", "Repository"):
                plan = json.loads((root / (scope + ".json")).read_text(encoding="utf-8"))
                parts = [p for p in plan["stages"] if p["name"].startswith("instrument_assembly__tests_")]
                self.assertEqual(len(parts), 4)
                actual = [m for p in parts for m in p["command"]["parameters"]["SelectedTestModules"]]
                self.assertCountEqual(actual, [m[:-3].replace("/", ".") for m in modules] +
                                      ["tests.execution.test_unselected"])
                self.assertEqual(len(actual), len(set(actual)))
                for part in parts:
                    self.assertEqual(part["reason"], "complete_owner_test_partition")
                    self.assertEqual(part["command"]["script"], "tools/repository/verify_integration.ps1")
                    self.assertTrue(part["command"]["parameters"]["PreflightValidated"])
                    self.assertNotIn("ChangedTestModules", part["command"]["parameters"])

    def selections(self, root: Path, cases: list[dict], *, owner_filter: bool = False) -> list[dict]:
        """Evaluate read-only cases in one host; cross-process tests remain separate."""
        with tempfile.TemporaryDirectory(prefix="selection_cases_") as directory:
            request = Path(directory) / "cases.json"
            request.write_text(json.dumps(cases), encoding="utf-8")
            script = (
                ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                "$routes=@(Read-GateCatalog -RepoRoot $PWD.Path); "
                "$roots=@($routes | Where-Object { $null -ne $_.PSObject.Properties['test_selection'] } "
                "| ForEach-Object { @($_.test_selection.roots) }); "
                "$cases=Get-Content -Raw -LiteralPath " + powershell_literal(request) + "|ConvertFrom-Json; "
                "$results=@(foreach($case in $cases){ "
                "$route=@($routes | Where-Object { $_.stage -eq $case.stage }); "
                "if($route.Count-ne1){throw 'selection case must have one real catalog owner'}; "
                "$paths=@($case.paths); " +
                ("$paths=@((Get-ChangedRouteReason -Route $route[0] -Paths $paths -CollectPaths).Paths); " if owner_filter else "") +
                "Get-GateChangedTests -Route $route[0] -RepoRoot $PWD.Path -KnownTestRoots $roots -ChangedPaths $paths "
                "}); ConvertTo-Json -InputObject $results -Depth 8"
            )
            environment = os.environ.copy()
            environment.pop("PYTHONPATH", None)
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root, env=environment,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            selected = json.loads(result.stdout)
            self.assertEqual(len(selected), len(cases))
            return selected

    def test_machine_contract_route_table_preserves_actual_consumers(self):
        core = 'src/msplatform/'
        cases = {
            ('test_canonical_clock_authority', 'test_simion_model_execution', 'test_simion_trajectory_analysis'): (
                core + 'io/clock_authority.py',),
            ('test_installed_scientific_core',): (
                'tests/components/ion_processor/fixtures/ip_exporters_old_witness.json',
                'tests/components/rf_multipole_ion_optics/fixtures/rf_convergence_old_witness.json',
                'tests/components/ion_processor/fixtures/ip_reader_old_witness.json',
                'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/tof_mass_spectrum_old_witness.json',
                'tests/components/rf_multipole_ion_optics/fixtures/rf_event_old_capture.json',
                'tests/components/ion_processor/fixtures/ip_analyzer_old_witness.json',
                'tests/components/multi_reflection_tof/fixtures/mr_measured_source_old_witness.json',
                'tests/contracts/fixtures/strict_json_old_witness.json',
                'tests/components/multi_reflection_tof/fixtures/mr_prepared_field_old_witness.json',
                'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/ion_reader_old_witness.json',
                'tests/components/multi_reflection_tof/fixtures/mr_interface_coverage_vectors.json',
                'tests/components/single_reflection_oa_tof_mass_analyzer/test_support/detector_census_old_witness.json',
                'tests/components/rf_multipole_ion_optics/fixtures/rf_transport_comparison_old_witness.json',
                'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/reflectron_fit_capture.json',
                core + 'particle_release/release.py',
                core + 'particle_release/__init__.py',
                core + 'assembly/resolve_assembly.py',
                core + 'assembly/__init__.py',
                core + 'analysis/peak_metrics.py',
                core + 'contracts/particle_physics.py',
                core + 'contracts/schemas/composition_plan.schema.json',
            ),
            ('test_carrier_rf_pulse_scalar_refinement', 'test_ip_mr_scalar_windows', 'test_ip_mr_tracing_program'): (
                core + 'applications/scalar_samples.py',
                core + 'applications/pulsed_scalar_fields.py',
                core + 'applications/ip_mr_scalar_sources.py',
                core + 'applications/scalar_world_tracing.py',
                core + 'assembly/scalar_representation.py',
                core + 'results/scalar_sample_lineage.py',
                core + 'adapters/simion/scalar_samples.py',
                core + 'adapters/simion/tracing_program.py',
                core + 'adapters/simion/tracing_execution.py',
                core + 'adapters/simion/rf_tracing_program.py',
            ),
            ('test_frozen_inputs',): (core + 'execution/inputs.py',),
            ('test_expected_values',): (core + 'contracts/expected_values.py',),
            ('test_report_cloc_delta',): ('tools/repository/report_cloc_delta.ps1',),
            ('test_verify_changed',): (
                'tools/repository/verify.ps1',
                'tools/repository/gate_catalog.json',
            ),
            ('test_installed_scientific_core', 'test_python_dependency_contract'): ('pyproject.toml',),
            ('test_machine_contracts_paths',): (core + 'contracts/schemas/oa_ideal_numerics.schema.json',),
            ('test_oa_named_design_applications',): (core + 'applications/oa_three_zone_robustness.py',),
            ('test_architecture_inventory',): (
                'tools/repository/build_architecture_inventory.py',
                'tests/contracts/test_architecture_inventory.py',
            ),
            ('test_particle_physics', 'test_physics_resources'): (
                core + 'physics/data/reference.json',
                'tools/repository/build_physics_resources.py',
                core + 'adapters/comsol/matlab/repository_particle_physics.m',
                'tests/contracts/test_physics_resources.py',
                'tests/contracts/test_particle_physics.py',
            ),
        }
        wanted = [(path, modules) for modules, paths in cases.items() for path in paths]
        route = 'machine_contracts'
        rows = self.selections(REPO_ROOT, [dict(stage=route, paths=[path]) for path, _ in wanted], owner_filter=True)
        inventory = 'tests.contracts.test_architecture_inventory'
        for (path, required), row in zip(wanted, rows, strict=True):
            with self.subTest(path=path):
                actual = [value.removesuffix('.py').replace('/', '.') for value in row['Modules']]
                expected = {'tests.contracts.' + item for item in required}
                self.assertTrue(expected <= set(actual), (path, actual))
                self.assertEqual(len(actual), len(set(actual)))
                self.assertEqual(inventory in actual, inventory in expected)
                if inventory in expected:
                    self.assertEqual(actual, [inventory])

    def test_comsol_python_owner_executes_new_leaf_and_rediscovers_after_rename_or_delete(self) -> None:
        stage = "livelink_resource_stages_tests"
        original = "tests/comsol/test_livelink_resource_stages.py"
        with tempfile.TemporaryDirectory(prefix="comsol_python_selection_") as directory:
            root = Path(directory) / "checkout"
            self.copy_checkout(root)
            added = "tests/comsol/test_new_owner_probe.py"
            renamed = "tests/comsol/test_renamed_owner_probe.py"
            (root / added).write_text(
                "import unittest\nclass Probe(unittest.TestCase):\n"
                "    def test_probe(self): self.fail('COMSOL_SELECTED_OWNER_PROBE')\n", encoding="utf-8")
            selected, = self.selections(root, [dict(stage=stage, paths=[added])], owner_filter=True)
            self.assertTrue(selected["OnlyTestModules"])
            self.assertEqual(selected["Modules"], [added])
            result = subprocess.run([sys.executable, "-m", "tools.repository.gate_unittest", *selected["Modules"]],
                                    cwd=root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("COMSOL_SELECTED_OWNER_PROBE", result.stdout + result.stderr)
            (root / added).rename(root / renamed)
            moved, = self.selections(root, [dict(stage=stage, paths=[added, renamed])], owner_filter=True)
            self.assertCountEqual(moved["Modules"], [original, renamed])
            self.assertFalse(moved["OnlyTestModules"])
            (root / renamed).unlink()
            removed, = self.selections(root, [dict(stage=stage, paths=[renamed])], owner_filter=True)
            self.assertEqual(removed["Modules"], [original])
            self.assertFalse(removed["OnlyTestModules"])

    def test_mr_event_wire_selects_only_declared_mr_consumer_groups(self) -> None:
        source = "src/msplatform/io/mr_event_wire.py"
        sibling = "src/msplatform/io/mr_event_wire_extra.py"
        expected = {
            "machine_contracts": {
                "tests/contracts/test_installed_scientific_core.py",
                "tests/contracts/test_scientific_core_boundaries.py",
            },
            "instrument_assembly": {
                "tests/assembly/oa_mr_execute/test_completed_batch_events.py",
                "tests/assembly/oa_mr_execute/test_oa_mr_execute.py",
                "tests/execution/test_dependencies.py",
            },
            "multi_reflection_tof_static": {
                f"{MR}/analysis/test_mrtof_batch_continuation.py",
                f"{MR}/analysis/test_mr_transport_physics.py",
                f"{MR}/analysis/test_scientific_event_io.py",
                f"{MR}/analysis/test_simion_event_analysis.py",
            },
        }
        cases = [dict(stage=stage, paths=[path]) for stage in expected for path in (source, sibling)]
        results = self.selections(REPO_ROOT, cases, owner_filter=True)
        for index, (stage, modules) in enumerate(expected.items()):
            with self.subTest(stage=stage):
                selected, unmatched = results[2 * index:2 * index + 2]
                self.assertIsNotNone(selected)
                self.assertTrue(modules <= set(selected["Modules"]), selected)
                self.assertEqual(len(selected["Modules"]), len(set(selected["Modules"])))
                self.assertFalse(selected["CompleteOwner"])
                self.assertIsNone(unmatched)

    def test_reference_chain_and_research_requests_select_contracts(self) -> None:
        paths = ["research/reference_trace/inputs/uniform_e.toml",
                 "research/reference_field_response/requests.toml",
                 "research/reference_injection_velocity/requests.toml",
                 "src/msplatform/contracts/particle_physics.py",
                 "src/msplatform/inputs/reference_trace_contract.py", "src/msplatform/fields/__init__.py",
                 "src/msplatform/tracing/__init__.py", "src/msplatform/storage/store.py",
                 "src/msplatform/results/particle_data.py", "src/msplatform/results/model.py",
                 "src/msplatform/applications/tracing.py", "src/msplatform/applications/reference_trace.py",
                 "src/msplatform/compute/reference_trace.py",
                 "src/msplatform/cli.py", "src/msplatform/__main__.py"]
        expected = {f"tests/contracts/test_{name}.py" for name in
                    ("reference_trace_input", "reference_tracing", "artifact_store", "reference_trace_execution")}
        cases = [dict(stage="machine_contracts", paths=[path]) for path in paths]
        for path, result in zip(paths, self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):
            with self.subTest(path=path):
                self.assertIsNotNone(result)
                self.assertTrue(expected <= set(result["Modules"]))

    def test_store_owner_and_public_dispatch_select_their_actual_contracts(self) -> None:
        store_tests = {f"tests/contracts/test_{name}.py" for name in (
            "artifact_store", "store_run_identity", "store_accounting_boundaries", "release_evidence")}
        paths = ["src/msplatform/storage/store.py", "src/msplatform/execution/owner.py",
                 "src/msplatform/execution/run_session.py", "src/msplatform/execution/processes.py",
                 "src/msplatform/execution/native_source_guard.py", "src/msplatform/cli.py",
                 "src/msplatform/applications/tracing.py", "src/msplatform/inputs/tracing_author.py",
                 "src/msplatform/analysis/peak_metrics.py"]
        selected = self.selections(REPO_ROOT, [dict(stage="machine_contracts", paths=[path])
                                               for path in paths])
        for path, row in zip(paths[:5], selected[:5], strict=True):
            with self.subTest(path=path):
                self.assertTrue(store_tests <= set(row["Modules"]))
                self.assertEqual(len(row["Modules"]), len(set(row["Modules"])))
        public_tests = {"tests/contracts/test_cli_validation.py",
                        "tests/contracts/test_public_trace_entry.py"}
        for row in selected[5:8]:
            self.assertTrue(public_tests <= set(row["Modules"]))
        self.assertFalse((store_tests | public_tests) & set(selected[-1]["Modules"]))

    def test_sampled_ip_mr_field_changes_select_actual_consumers(self) -> None:
        paths = [
            "src/msplatform/applications/ip_mr_collision.py",
            "src/msplatform/assembly/ip_mr_collision_priority.py",
            "src/msplatform/applications/simion_operations.py",
        ] + ["src/msplatform/adapters/simion/resources.py", "src/msplatform/adapters/simion/ip_mr_field_transport.py",
             "src/msplatform/applications/ip_mr_fields.py", "src/msplatform/applications/ip_mr_scalar_sources.py",
             "src/msplatform/applications/field_admission.py", "src/msplatform/adapters/simion/field_binding.py",
             "src/msplatform/results/field_solution_product.py"] + [
            "src/msplatform/adapters/simion/resources/" + name + ".lua"
            for name in ("raw_collision_pa", "create_numerical_background",
                         "reopen_numerical_background", "iob_core", "build_geometry_iob")
        ]
        expected = {"tests/contracts/" + name + ".py" for name in (
            "test_ip_mr_sampled_dispatch", "test_ip_mr_sampled_field_execution",
            "test_ip_mr_tracing_producer_admission", "test_ip_mr_collision_priority", "test_ip_mr_collision_iob",
            "test_raw_collision_pa", "test_numerical_background")}
        cases = [dict(stage="machine_contracts", paths=[path]) for path in paths]
        for path, result in zip(paths, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(path=path):
                self.assertTrue(expected <= set(result["Modules"]))
                self.assertEqual(result["Reason"], "declared_owner_module_dependencies")

    def test_dual_cone_operation_and_terminal_analysis_select_actual_consumers(self) -> None:
        paths = ["src/msplatform/adapters/simion/dual_cone_stage_operations.py",
                 "src/msplatform/applications/dual_cone_native.py",
                 "src/msplatform/applications/sds_collision_source.py",
                 "src/msplatform/inputs/sds_collision_source.py",
                 "src/msplatform/applications/sds_preparation.py",
                 "src/msplatform/inputs/sds_preparation.py",
                 "src/msplatform/adapters/simion/dual_cone_input_files.py",
                 "src/msplatform/results/dual_cone_stage_source.py",
                 "src/msplatform/adapters/simion/dual_cone_model_projection.py",
                 "src/msplatform/adapters/simion/dual_cone_transport_operations.py",
                 "src/msplatform/adapters/simion/dual_cone_geometry.py",
                 "src/msplatform/adapters/simion/dual_cone_grid.py",
                 "src/msplatform/analysis/terminal_plane.py"]
        cases = [dict(stage="machine_contracts", paths=[path]) for path in paths]
        cases.append(dict(stage="simion_backend", paths=[paths[-1]]))
        selected = self.selections(REPO_ROOT, cases)
        for result in selected[:-1]:
            for name in ("test_dual_cone_transport_execution", "test_dual_cone_transport",
                         "test_dual_cone_stages", "test_dual_cone_managed_stages", "test_sds_preparation"):
                self.assertIn(f"tests/components/dual_cone_tandem_quadrupole/{name}.py", result["Modules"])
        self.assertEqual(selected[-1]["Modules"], ["tests/simion/test_analyze_terminal_plane.py"])

    def test_single_reflection_workflow_changes_select_actual_owner_consumers(self) -> None:
        birth = ('public_recorded_birth', 'installed_scientific_core')
        consumers = {
            'adapters/simion/field_validation.py': ('simion_field_workbench',),
            'adapters/simion/tracing_execution.py': ('simion_tracing_execution',),
            'applications/native_tracing.py': birth,
            'applications/simion_operations.py': birth,
            'adapters/simion/geometry_compiler.py': birth,
        }
        cases = [dict(stage='machine_contracts', paths=['src/msplatform/' + path]) for path in consumers]
        for (path, modules), result in zip(consumers.items(), self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):
            with self.subTest(path=path):
                self.assertTrue({f'tests/contracts/test_{name}.py' for name in modules} <= set(result['Modules']))

    def test_sfi_retired_entries_and_current_configs_have_distinct_selection(self) -> None:
        retired = ['src/msplatform/workflows/single_reflection_flight/recorded_birth.py',
                   'src/msplatform/workflows/resources/single_reflection_flight.ps1',
                   'src/msplatform/workflows/config/assembly_registry.json']
        inventory = 'src/msplatform/execution/resources/runtime_dependencies.json'
        cases = [dict(stage='machine_contracts', paths=[path]) for path in [inventory, *retired]]
        current, *absent = self.selections(REPO_ROOT, cases)
        self.assertTrue((REPO_ROOT / inventory).is_file())
        self.assertIn('tests/contracts/test_legacy_composite_retirement.py', current['Modules'])
        self.assertIn('tests/contracts/test_execution_compiler.py', current['Modules'])
        for path, result in zip(retired, absent, strict=True):
            self.assertFalse((REPO_ROOT / path).exists(), path)
            self.assertIsNone(result, path)

    def test_unmapped_simion_source_preserves_native_exclusions(self) -> None:
        paths = ["src/msplatform/execution/recovery.py",
                 "src/msplatform/adapters/simion/gem_primitives.py"]
        cases = [dict(stage="simion_backend", paths=[path]) for path in paths]
        excluded = "tests/simion/test_dirichlet_patch_basis.py"
        expected = {path.relative_to(REPO_ROOT).as_posix()
                    for path in (REPO_ROOT / "tests/simion").rglob("test_*.py")} - {excluded}
        for path, result in zip(paths, self.selections(REPO_ROOT, cases, owner_filter=True)):
            with self.subTest(path=path):
                self.assertEqual(result["Reason"], "explicit_discovery_preserves_native_exclusions")
                self.assertTrue(result["OnlyTestModules"])
                self.assertFalse(result["CompleteOwner"])
                self.assertCountEqual(result["Modules"], expected)
        # Exercise the public command planner as well as its actual owner filter.
        with tempfile.TemporaryDirectory(prefix="native_exclusion_plan_") as directory:
            request = Path(directory) / "plan.json"
            write_planned_request(REPO_ROOT, request, [paths[0]])
            plan = json.loads(request.read_text(encoding="utf-8"))
        stage = next(stage for stage in plan["stages"] if stage["name"] == "simion_backend")
        self.assertEqual(stage["command"]["arguments"][:2], ["-m", "tools.repository.gate_unittest"])
        self.assertCountEqual(stage["command"]["arguments"][2:], expected)
        self.assertEqual(stage["resource_role"], "GATE")

    def test_current_native_owners_select_specific_consumers_without_blanket_adapter_scope(self) -> None:
        cases = [
            ("machine_contracts", "src/msplatform/adapters/simion/oa_compiler.py",
             "tests/contracts/test_oa_geometry_compiler.py"),
            ("machine_contracts", "src/msplatform/adapters/simion/rf_compiler.py",
             "tests/contracts/test_simion_rf_prepared_model.py"),
            ("multi_reflection_tof_static", "src/msplatform/applications/mr_native_field.py",
             MR + "/analysis/test_native_static_field_provider_runner.py"),
            ("multi_reflection_tof_static", "src/msplatform/adapters/simion/mr_static_field.py",
             MR + "/analysis/test_static_field_binding.py"),
            ("simion_backend", "src/msplatform/applications/pa_family_store.py",
             "tests/simion/test_pa_family_cache.py"),
            ("rf_multipole_domain_tests", "src/msplatform/adapters/simion/aperture.py",
             RF + "/domain/test_grounded_shield.py"),
            ("machine_contracts", "research/reference_field_response/requests.toml",
             "tests/contracts/test_compute_sampling.py"),
            ("machine_contracts", "research/reference_injection_velocity/requests.toml",
             "tests/contracts/test_compute_sampling.py"),
        ]
        inputs = [dict(stage=stage, paths=[path]) for stage, path, _ in cases]
        inputs.append(dict(stage="multi_reflection_tof_static",
                           paths=["src/msplatform/adapters/simion/oa_compiler.py"]))
        actual = self.selections(REPO_ROOT, inputs, owner_filter=True)
        for (stage, path, module), row in zip(cases, actual[:-1], strict=True):
            with self.subTest(stage=stage, path=path):
                self.assertTrue((REPO_ROOT / path).is_file())
                self.assertIn(module, row["Modules"])
                self.assertEqual(row["Reason"], "declared_owner_module_dependencies")
                self.assertNotIn("tests/simion/test_dirichlet_patch_basis.py", row["Modules"])
        self.assertIsNone(actual[-1])

    def test_existing_modules_and_support_have_explicit_selection(self) -> None:
        cases = []
        for prefix, production, stage, filename in (
            (MR, "src/msplatform/components/multi_reflection_tof/bunch_timing.py",
             "multi_reflection_tof_static", "test_simion_event_analysis.py"),
            (RF, "src/msplatform/components/rf_multipole/variants/quadrupole/config/design_variables.json",
             "rf_multipole_quadrupole_static", "test_mass_filter_l1.py"),
            ("tests/components/single_reflection_oa_tof_mass_analyzer",
             "src/msplatform/components/single_reflection_oa_tof/accelerator_electrical.py",
             "orthogonal_accelerator__single_reflection_tof_static", "test_simion_delivery_source.py"),
        ):
            changed = f"{prefix}/analysis/{filename}"
            self.assertTrue((REPO_ROOT / production).is_file(), production)
            cases.extend(dict(stage=stage, paths=paths) for paths in (
                [changed], [changed, production],
                [f"{prefix}/analysis/test_deleted.py"],
                [f"{prefix}/analysis/__init__.py"], [f"{prefix}/test_support/fixture.py"],
            ))
        results = self.selections(REPO_ROOT, cases)
        for offset in range(0, len(cases), 5):
            changed = cases[offset]["paths"][0]
            self.assertEqual(results[offset]["Modules"], [changed])
            self.assertFalse(results[offset]["Expanded"])
            # Augmentation keeps the original owner command and must still
            # include explicitly changed tests in mixed production changes.
            if offset < 10:
                self.assertEqual(results[offset + 1]["Modules"], [changed])
                self.assertFalse(results[offset + 1]["OnlyTestModules"])
                self.assertFalse(results[offset + 1]["CompleteOwner"])
            else:
                # Replacement subsets cannot narrow unknown production scope.
                self.assertIsNone(results[offset + 1])
            for index in range(offset + 2, offset + 5):
                with self.subTest(paths=cases[index]["paths"]):
                    self.assertTrue(results[index]["Expanded"])
                    self.assertIn(changed, results[index]["Modules"])

    def test_augmentation_does_not_override_a_replacement_partition_parameter(self) -> None:
        changed = f"{MR}/analysis/test_workpoint_controller_state.py"
        script = r"""
. __SUPPORT__
$route=(Read-GateCatalog -RepoRoot $PWD.Path)|Where-Object stage -eq 'multi_reflection_tof_static'
$route.repository_gate_partition.parameter='ChangedTestModules'
$selected=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path -KnownTestRoots @($route.test_selection.roots) `
 -ChangedPaths @(__TEST__, 'src/msplatform/components/multi_reflection_tof/analysis/unknown_source.py')
@{selection=$selected}|ConvertTo-Json -Depth 8 -Compress
""".replace("__SUPPORT__", powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1"))
        script = script.replace("__TEST__", powershell_literal(changed))
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIsNone(json.loads(result.stdout)["selection"])

    def test_joint_and_continuous_rf_consumers(self):
        rf_ip = {'test_rf_ip_' + name for name in
                 ('composed', 'gas_selection', 'tracing_iob', 'tracing_plan', 'tracing_program')}
        common = {
            'src/msplatform/applications/prepared_model_admission.py': {
                'test_simion_rf_prepared_model', 'test_oa_mr_model', 'test_ip_mr_model',
                'test_ip_mr_native_model', 'test_ip_mr_scalar_basis', 'test_joint_ip_model'},
            'src/msplatform/applications/simion_operations.py': rf_ip,
            'src/msplatform/adapters/simion/resources/rf_ip_tracing_hs1.lua': rf_ip,
            'src/msplatform/components/ion_processor/gas_regions.py': rf_ip,
            **{f'tests/contracts/{name}.py': {name} for name in
               ('test_oa_mr_model', 'test_rf_oa_geometry_iob', 'test_rf_ip_composed')},
        }
        compiler = 'tests/assembly/rf_oa_compiler/test_rf_oa_compiler.py'
        cases = [dict(stage='machine_contracts', paths=[path]) for path in common]
        cases.extend(dict(stage='instrument_assembly', paths=[path]) for path in
                     ('src/msplatform/adapters/simion/rf_oa_compiler.py', compiler))
        for case, row in zip(cases, self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):
            path, = case['paths']
            with self.subTest(path=path):
                expected = ({f'tests/contracts/{name}.py' for name in common[path]}
                            if path in common else {compiler})
                self.assertTrue(expected <= set(row['Modules']), row)

    def test_mr_provider_source_consumers(self):
        base = 'src/msplatform/components/multi_reflection_tof/'
        native_system = 'src/msplatform/adapters/simion/native_system_geometry.py'
        sources = ('src/msplatform/components/catalog.py', base+'provider.py', base+'physical_model.py',
                   base+'assembly_interface.py', base+'resolved_geometry.py', 'src/msplatform/adapters/simion/mr_geometry.py',
                   native_system)
        cases = [dict(stage=stage, paths=[path]) for path in sources
                 for stage in ('multi_reflection_tof_static', 'machine_contracts')]
        leaves = [f'{MR}/analysis/test_mr_provider_{name}.py' for name in ('freeze', 'trial_transport')]
        cases.extend(dict(stage='multi_reflection_tof_static', paths=[path]) for path in leaves)
        *rows, freeze, transport = self.selections(REPO_ROOT, cases, owner_filter=True)
        for path, row in zip(leaves, (freeze, transport), strict=True):
            self.assertIn(path, row['Modules'])
        required = {f'{MR}/analysis/{name}.py' for name in (
            'test_mr_provider_freeze', 'test_mr_provider_trial_transport',
            'test_mr_transport_physics', 'test_two_prism_simion_trial')}
        required.add('tests/assembly/multi_reflection_tof/analysis/test_assembly_interface.py')
        for path, mr, common in zip(sources, rows[::2], rows[1::2], strict=True):
            with self.subTest(path=path):
                if path == native_system:
                    self.assertCountEqual(mr['Modules'], required | {f'{MR}/analysis/test_gap2_fixed_design.py'})
                else:
                    self.assertTrue(required <= set(mr['Modules']), mr)
                    self.assertEqual(len(mr['Modules']), len(set(mr['Modules'])))
                    self.assertIn('tests/contracts/test_installed_scientific_core.py', common['Modules'])

    def test_mr_workpoint_sources_augment_core_with_actual_consumers(self) -> None:
        stage = "multi_reflection_tof_static"
        dependencies = (
            ("src/msplatform/applications/mr_workpoint_control.py", (
                "test_workpoint_controller_state", "test_downstream_workpoint_iteration_runner")),
            ("src/msplatform/applications/mr_workpoint_observation.py", ("test_downstream_workpoint_iteration",
             "test_downstream_workpoint_checkpoint", "test_downstream_workpoint_iteration_runner",
             "test_mr_prism_model", "test_recorded_joint_trial")),
            ("src/msplatform/applications/mr_workpoint_recovery.py", (
                "test_downstream_workpoint_checkpoint", "test_downstream_workpoint_iteration_runner")),
            ("src/msplatform/components/multi_reflection_tof/workpoint_decisions.py", ("test_downstream_workpoint_iteration",
             "test_downstream_workpoint_checkpoint", "test_downstream_workpoint_iteration_runner",
             "test_workpoint_controller_state")),
            ("src/msplatform/results/historical_joint_source.py",
             ("test_recorded_joint_trial", "test_historical_centroid_projection")),
            ("src/msplatform/applications/resources/mr_workpoint_iteration.ps1",
             ("test_downstream_workpoint_iteration_runner", "test_static_workpoint_iteration", "test_prism_runner_contract_matrix")),
        )
        cases = [dict(stage=stage, paths=[source]) for source, _ in dependencies]
        selected = self.selections(REPO_ROOT, cases, owner_filter=True)
        for (source, modules), result in zip(dependencies, selected, strict=True):
            with self.subTest(source=source):
                self.assertIsNotNone(result)
                self.assertCountEqual(result["Modules"], [f"{MR}/analysis/{name}.py" for name in modules])
                self.assertEqual(len(result["Modules"]), len(set(result["Modules"])))
        # One public plan verifies selection dispatch for the union of the same sources.
        with tempfile.TemporaryDirectory(prefix="mr_source_augmentation_") as directory:
            request = Path(directory) / "plan.json"
            write_planned_request(REPO_ROOT, request, [source for source, _ in dependencies])
            plan = json.loads(request.read_text(encoding="utf-8"))
        item = next(item for item in plan["stages"] if item["name"] == stage)
        self.assertTrue(item["selected"])
        self.assertEqual(item["command"]["parameters"]["Level"], "Core")
        selected_modules = item["command"]["parameters"]["ChangedTestModules"]
        expected = {f"{MR}/analysis/{name}.py"[:-3].replace("/", ".")
                    for _, modules in dependencies for name in modules}
        self.assertCountEqual(selected_modules, expected)
        self.assertEqual(len(selected_modules), len(set(selected_modules)))

    def test_installed_mirror_l0_and_search_augment_core_with_actual_consumers(self) -> None:
        stage = 'multi_reflection_tof_static'
        domain = 'src/msplatform/components/multi_reflection_tof/mirror_l0.py'
        workflow = 'src/msplatform/applications/mr_mirror_search.py'
        math_modules = sorted(f"{MR}/analysis/{name}.py" for name in (
            'test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff',
            'test_joint_mirror_stripe_l0', 'test_mirror_exact_k_operating_point',
            'test_mr_transport_physics', 'test_two_prism_segmented_transport',
            'test_two_prism_segmented_voltage_seed', 'test_mirror_l0_l1_runner',
            'test_prism_runner_contract_matrix'))
        search_modules = sorted(f"{MR}/analysis/{name}.py" for name in (
            'test_mr_transport_physics', 'test_mirror_l0_l1_runner',
            'test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff',
            'test_prism_runner_contract_matrix', 'test_mirror_family_dispatch', 'test_mirror_geometry_action'))
        runner_modules = sorted(f"{MR}/analysis/{name}.py" for name in (
            'test_mirror_l0_l1_runner', 'test_prism_runner_contract_matrix'))
        stripe_runner_modules = sorted([*runner_modules,
            f"{MR}/analysis/test_managed_analysis_runner_contracts.py",
            f"{MR}/analysis/test_mr_condition_execution.py"])
        changed_test = f"{MR}/analysis/test_two_prism_segmented_coverage.py"
        cases = [
            dict(stage=stage, paths=[domain], modules=math_modules),
            dict(stage=stage, paths=[workflow], modules=search_modules),
            dict(stage=stage, paths=[domain, workflow, changed_test],
                 modules=sorted({*math_modules, *search_modules, changed_test})),
        ]
        theory = "src/msplatform/applications/resources/mr_theory_action.ps1"
        geometry = "src/msplatform/applications/resources/mr_mirror_geometry_action.ps1"
        cases.extend((
            dict(stage=stage, paths=[theory], modules=stripe_runner_modules),
            dict(stage=stage, paths=[geometry], modules=runner_modules),
            dict(stage=stage, paths=[theory, geometry],
                 modules=sorted(set(stripe_runner_modules + runner_modules))),
        ))
        # Combination and runner mappings use the existing selector boundary in
        # one host. Keep real public CLI coverage for each new canonical path.
        for case, selected in zip(cases, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(paths=case['paths']):
                self.assertCountEqual(selected['Modules'], case['modules'])
                self.assertEqual(len(selected['Modules']), len(set(selected['Modules'])))
                self.assertFalse(selected['CompleteOwner'])
                self.assertFalse(selected['OnlyTestModules'])
        with tempfile.TemporaryDirectory(prefix='mr_l0_public_plans_') as directory:
            for index, case in enumerate(cases[:2]):
                with self.subTest(public_path=case['paths'][0]):
                    request = Path(directory) / f'plan-{index}.json'
                    write_planned_request(REPO_ROOT, request, case['paths'])
                    plan = json.loads(request.read_text(encoding='utf-8-sig'))
                    selected = [row for row in plan['stages'] if row['selected'] and row['name'] == stage]
                    self.assertEqual(len(selected), 1)
                    command = selected[0]['command']
                    self.assertEqual(command['runner'], 'powershell')
                    self.assertEqual(command['script'], 'tools/repository/mr_verify.ps1')
                    self.assertEqual(command['parameters']['Level'], 'Core')
                    self.assertNotIn('SelectedTestModules', command['parameters'])
                    modules = command['parameters']['ChangedTestModules']
                    self.assertCountEqual(modules, [name[:-3].replace('/', '.') for name in case['modules']])
                    self.assertEqual(len(modules), len(set(modules)))

    def test_installed_operating_pa_cache_and_composer_select_actual_consumers(self) -> None:
        identity = 'src/msplatform/adapters/simion/pa_identity.py'
        composer = 'src/msplatform/adapters/simion/resources/compose_standalone_pa.lua'
        common = 'tests/simion/'
        common_composer = [common + name for name in (
            'test_operating_pa_cache.py', 'test_standalone_pa_composition_tools.py',
            'test_export_standalone_pa.py')]
        mr = [MR + '/analysis/test_static_field_binding.py']
        local = ['tests/execution/test_dependencies.py']
        for path in (identity, composer):
            self.assertTrue((REPO_ROOT / path).is_file(), path)
        cases = [
            dict(stage='simion_backend', paths=[identity], modules=[common + 'test_operating_pa_cache.py']),
            dict(stage='simion_backend', paths=[composer], modules=common_composer),
            dict(stage='multi_reflection_tof_static', paths=[identity], modules=mr),
            dict(stage='multi_reflection_tof_static', paths=[composer], modules=mr),
            dict(stage='instrument_assembly', paths=[composer], modules=local),
        ]
        for case, selected in zip(cases, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(stage=case['stage'], paths=case['paths']):
                self.assertCountEqual(selected['Modules'], case['modules'])
                self.assertEqual(len(selected['Modules']), len(set(selected['Modules'])))
                self.assertFalse(selected['CompleteOwner'])
                self.assertFalse(selected['OnlyTestModules'])

    def test_installed_mr_prism_phase_sources_augment_core_with_actual_consumers(self) -> None:
        stage = 'multi_reflection_tof_static'
        canonical = 'src/msplatform/components/multi_reflection_tof/'
        dependencies = {
            'drift_phase_contract': [
                'test_downstream_fixed_grid_workpoint',
                'test_drift_phase_contract',
                'test_dual_stripe_l0_math',
                'test_fixed_grid_mirror_stripe_handoff',
                'test_ip_prism_distance_study',
                'test_joint_flight_preparation',
                'test_joint_mirror_stripe_l0',
                'test_mirror_exact_k_operating_point',
                'test_mirror_l0_l1_runner',
                'test_recorded_joint_trial',
                'test_prism_analytic',
                'test_prism_mirror_transport',
                'test_prism_runner_contract_matrix',
                'test_mr_transport_physics',
                'test_simion_event_analysis',
                'test_static_field_binding',
                'test_static_workpoint_iteration',
                'test_two_prism_segmented_coverage',
                'test_two_prism_segmented_transport',
                'test_two_prism_segmented_voltage_continuation',
                'test_two_prism_segmented_voltage_seed',
                'test_two_prism_simion_trial',
            ],
            'prism_analytic': [
                'test_mirror_l0_l1_runner',
                'test_prism_analytic',
                'test_prism_mirror_transport',
                'test_prism_runner_contract_matrix',
                'test_two_prism_segmented_coverage',
                'test_two_prism_segmented_transport',
                'test_two_prism_segmented_voltage_continuation',
                'test_two_prism_segmented_voltage_seed',
            ],
            'prism_l0': [
                'test_mirror_l0_l1_runner',
                'test_prism_analytic',
                'test_prism_l0',
                'test_prism_mirror_transport',
                'test_prism_runner_contract_matrix',
                'test_two_prism_segmented_coverage',
                'test_two_prism_segmented_transport',
                'test_two_prism_segmented_voltage_continuation',
                'test_two_prism_segmented_voltage_seed',
            ],
        }
        cases = [dict(stage=stage, paths=[('src/msplatform/contracts/drift_phase_contract.py'
                      if name == 'drift_phase_contract' else canonical + name + '.py')],
                      modules=sorted(f"{MR}/analysis/{module}.py" for module in modules))
                 for name, modules in dependencies.items()]
        cases.append(dict(stage=stage, paths=[path for case in cases for path in case['paths']],
                          modules=sorted({module for case in cases for module in case['modules']})))
        stripe_consumers = [
            'test_downstream_fixed_grid_workpoint', 'test_downstream_workpoint_iteration',
            'test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff',
            'test_joint_mirror_stripe_l0', 'test_managed_analysis_runner_contracts',
            'test_measured_component_source', 'test_mirror_exact_k_operating_point',
            'test_mirror_l0_l1_runner', 'test_mr_condition_execution',
            'test_recorded_joint_trial', 'test_prism_runner_contract_matrix',
            'test_mr_transport_physics', 'test_static_field_binding',
            'test_static_workpoint_iteration', 'test_two_prism_simion_trial',
        ]
        consumers = {
            'dual_stripe_l0': stripe_consumers,
            'dual_stripe_operating_seed': ['test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff', 'test_mirror_l0_l1_runner'],
            'mirror_exact_k_operating_point': ['test_mirror_exact_k_operating_point', 'test_mirror_l0_l1_runner', 'test_prism_runner_contract_matrix'],
            'simion_event_analysis': [
                'test_scientific_event_io',
                'test_mr_transport_physics',
                'test_simion_event_analysis',
            ],
            'two_prism_segmented_transport': ['test_two_prism_segmented_coverage', 'test_two_prism_segmented_transport', 'test_two_prism_segmented_voltage_continuation', 'test_two_prism_segmented_voltage_seed'],
            'two_prism_simion_trial': [
                'test_downstream_fixed_grid_workpoint',
                'test_mr_provider_trial_transport',
                'test_recorded_joint_trial',
                'test_static_field_binding',
                'test_static_workpoint_iteration',
                'test_two_prism_simion_trial',
            ],
        }
        prepared = {"dual_stripe_operating_seed": "src/msplatform/applications/mr_stripe_seed.py",
                    "mirror_exact_k_operating_point": "src/msplatform/applications/mr_exact_k.py",
                    "two_prism_segmented_transport": "src/msplatform/components/multi_reflection_tof/two_prism_transport.py",
                    "drift_phase_contract": "src/msplatform/contracts/drift_phase_contract.py",
                    "simion_event_analysis": "src/msplatform/analysis/mr_event_analysis.py",
                    "two_prism_simion_trial": "src/msplatform/applications/oa_mr_trial.py"}
        def source_path(name):
            if name in prepared:
                return prepared[name]
            if name in dependencies or name == 'dual_stripe_l0':
                return canonical + name + '.py'
            raise AssertionError('unmapped active MR consumer: ' + name)
        for name in consumers:
            self.assertTrue((REPO_ROOT / source_path(name)).is_file(), source_path(name))
        cases.extend(dict(stage=stage, paths=[source_path(name)],
                          modules=sorted(f"{MR}/analysis/{module}.py" for module in modules))
                     for name, modules in consumers.items())
        for case, selected in zip(cases, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(paths=case['paths']):
                self.assertCountEqual(selected['Modules'], case['modules'])
                self.assertEqual(len(selected['Modules']), len(set(selected['Modules'])))
                self.assertFalse(selected['CompleteOwner'])
                self.assertFalse(selected['OnlyTestModules'])

    def test_installed_mr_stripe_and_native_analysis_select_actual_consumers(self) -> None:
        stage = 'multi_reflection_tof_static'
        canonical = 'src/msplatform/components/multi_reflection_tof/dual_stripe_l0.py'
        workflow = 'src/msplatform/applications/mr_mirror_search.py'
        stripe_names = [
            'test_downstream_fixed_grid_workpoint',
            'test_downstream_workpoint_iteration',
            'test_dual_stripe_l0_math',
            'test_fixed_grid_mirror_stripe_handoff',
            'test_joint_mirror_stripe_l0',
            'test_managed_analysis_runner_contracts',
            'test_measured_component_source',
            'test_mirror_exact_k_operating_point',
            'test_mirror_l0_l1_runner',
            'test_mr_condition_execution',
            'test_recorded_joint_trial',
            'test_prism_runner_contract_matrix',
            'test_mr_transport_physics',
            'test_static_field_binding',
            'test_static_workpoint_iteration',
            'test_two_prism_simion_trial',
        ]
        search_names = [
            'test_dual_stripe_l0_math',
            'test_fixed_grid_mirror_stripe_handoff',
            'test_mirror_l0_l1_runner',
            'test_prism_runner_contract_matrix',
            'test_mr_transport_physics',
            'test_mirror_family_dispatch',
            'test_mirror_geometry_action',
        ]
        runner_names = [
            'test_managed_analysis_runner_contracts',
            'test_mirror_l0_l1_runner',
            'test_mr_condition_execution',
            'test_prism_runner_contract_matrix',
        ]
        cases = [
            dict(stage=stage, paths=[canonical], modules=stripe_names),
            dict(stage=stage, paths=[workflow], modules=search_names),
            dict(stage=stage, paths=[canonical, workflow],
                 modules=sorted(set(stripe_names + search_names))),
        ]
        theory = 'src/msplatform/applications/resources/mr_theory_action.ps1'
        cases.extend((
            dict(stage=stage, paths=[theory], modules=runner_names),
            dict(stage=stage, paths=[theory, canonical], modules=sorted(set(runner_names + stripe_names))),
            dict(stage=stage, paths=[theory, workflow], modules=sorted(set(runner_names + search_names))),
        ))
        for case in cases:
            case['modules'] = sorted(f"{MR}/analysis/{name}.py" for name in case['modules'])
        for case, selected in zip(cases, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(paths=case['paths']):
                self.assertCountEqual(selected['Modules'], case['modules'])
                self.assertEqual(len(selected['Modules']), len(set(selected['Modules'])))
                self.assertFalse(selected['CompleteOwner'])
                self.assertFalse(selected['OnlyTestModules'])

    def test_recorded_prism_actions_select_the_direct_and_cold_read_contracts(self) -> None:
        stage = 'multi_reflection_tof_static'
        modules = [f'{MR}/analysis/test_mr_prism_actions.py', f'{MR}/analysis/test_mr_prism_records.py']
        scientific_modules = [f'{MR}/analysis/test_two_prism_segmented_{name}.py' for name in (
            'coverage', 'transport', 'voltage_continuation', 'voltage_seed')]
        sources = [f'src/msplatform/applications/mr_prism_{kind}.py' for kind in ('coverage', 'continuation')]
        cases = [dict(stage=stage, paths=[path]) for path in (*sources, 'src/msplatform/results/mr_prism_records.py')]
        cases.append(dict(stage=stage, paths=['src/msplatform/workflows/resources/two_prism_segmented_coverage_action.ps1']))
        selections = self.selections(REPO_ROOT, cases)
        for case, selected in zip(cases[:-1], selections[:-1], strict=True):
            expected = modules + scientific_modules if case['paths'][0] in sources else modules
            self.assertCountEqual(selected['Modules'], expected)
            self.assertFalse(selected['CompleteOwner'])
        retired = selections[-1]
        self.assertTrue(retired['OwnerFallback'])
        self.assertTrue(retired['CompleteOwner'])
        self.assertFalse(retired['OnlyTestModules'])
        self.assertTrue(set(modules + scientific_modules) <= set(retired['Modules']))

    def test_full_scope_skips_a_missing_discovery_root(self) -> None:
        with tempfile.TemporaryDirectory(prefix="missing_test_root_") as directory:
            script = r"""
. __SUPPORT__
$route=[pscustomobject]@{
 dependency_profile='stdlib'
 test_selection=[pscustomobject]@{roots=@('tests/missing/');scope='tests/missing/'}
}
$selected=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path -KnownTestRoots @() -FullScope -ChangedPaths @()
@{modules=@($selected.Modules);expanded=$selected.Expanded}|ConvertTo-Json -Compress
""".replace("__SUPPORT__", powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1"))
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=directory,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            selected = json.loads(result.stdout)
            self.assertEqual(selected["modules"], [])
            self.assertTrue(selected["expanded"])


    def test_weighted_partitions_cover_each_actual_owner_scope_once(self) -> None:
        script = r"""
. __SUPPORT__
$routes=(Get-Content -LiteralPath __CATALOG__ -Raw|ConvertFrom-Json).routes
$roots=@($routes|ForEach-Object {if($null-ne$_.PSObject.Properties['test_selection']){$_.test_selection.roots}})
$results=@{}
foreach($route in @($routes|Where-Object stage -in @('multi_reflection_tof_static',
 'instrument_assembly','orthogonal_accelerator__single_reflection_tof_static','rf_multipole_quadrupole_static'))){
$selection=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path -KnownTestRoots $roots -FullScope -ChangedPaths @()
# MR also covers the partitioner's discovery without a precomputed roster.
$partitionArgs=@{Route=$route;RepoRoot=$PWD.Path}
if($route.stage-ne'multi_reflection_tof_static'){$partitionArgs.Modules=$selection.Modules}
$partitions=@(Get-GateRepositoryTestPartitions @partitionArgs)
$results[$route.stage]=@{partitions=$partitions;selected=@($selection.Modules);expanded=$selection.Expanded;
 only_tests=$selection.OnlyTestModules;preflight=$route.repository_gate_command.parameters.PreflightOnly;
 parent_preserved=($null-eq$route.PSObject.Properties['partition_preflight'] -or $route.partition_preflight)}
}
$planPath=Join-Path ([IO.Path]::GetTempPath()) (([guid]::NewGuid().ToString('N'))+'.json')
try{
 & (Join-Path $PWD.Path 'tools/repository/verify.ps1') -Scope Repository -PlanOnly -PlanPath $planPath|Out-Null
 if($LASTEXITCODE-ne0){throw 'Actual Repository planning failed'}
 $plan=Get-Content -LiteralPath $planPath -Raw|ConvertFrom-Json
 foreach($name in @($results.Keys)){
  $children=@($plan.stages|Where-Object {$_.name.StartsWith($name+'__tests_')})
  $results[$name].actual_planned_modules=@($children|ForEach-Object {$_.command.parameters.SelectedTestModules})
 }
}finally{Remove-Item -LiteralPath $planPath -ErrorAction SilentlyContinue}
$results|ConvertTo-Json -Depth 12 -Compress
"""
        script = script.replace('__SUPPORT__', powershell_literal(REPO_ROOT / 'tools/repository/gate_catalog_support.ps1'))
        script = script.replace('__CATALOG__', powershell_literal(REPO_ROOT / 'tools/repository/gate_catalog.json'))
        result = subprocess.run(['pwsh', '-NoProfile', '-Command', script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        routes = json.loads((REPO_ROOT / 'tools/repository/gate_catalog.json').read_text(encoding='utf-8'))['routes']
        known_roots = {root for row in routes for root in row.get('test_selection', {}).get('roots', [])}
        for name, selected in data.items():
            with self.subTest(owner=name):
                route = next(row for row in routes if row['stage'] == name)
                owned_roots = set(route['test_selection']['roots'])
                expected = {path.relative_to(REPO_ROOT).as_posix()[:-3].replace('/', '.')
                            for owned_root in owned_roots
                            for path in (REPO_ROOT / owned_root).rglob('test_*.py')
                            if not any(path.relative_to(REPO_ROOT).as_posix().startswith(root)
                                       for root in known_roots - owned_roots)}
                actual = [module for part in selected['partitions'] for module in part['modules']]
                self.assertEqual(len(selected['partitions']), route['repository_gate_partition']['count'])
                self.assertTrue(all(group['seconds'] > 0 for group in selected['partitions']))
                self.assertEqual(set(actual), expected)
                self.assertEqual(len(actual), len(set(actual)))
                self.assertCountEqual(selected['actual_planned_modules'], actual)
                self.assertEqual({path[:-3].replace('/', '.') for path in selected['selected']}, expected)
                self.assertTrue(selected['expanded'])
                self.assertFalse(selected['only_tests'])
                self.assertTrue(selected['preflight'])
                self.assertEqual(selected['parent_preserved'], name != 'instrument_assembly')

    def test_partition_weights_are_owner_local_and_unknown_modules_keep_default(self) -> None:
        script = r"""
. __SUPPORT__
$results=@{}
foreach($owner in @('first','second')){
 $weight=if($owner-eq'first'){100}else{10}
 $route=[pscustomobject]@{stage=$owner;test_selection=[pscustomobject]@{scope='unused/'};
  repository_gate_partition=[pscustomobject]@{count=2;default_seconds=7;
   measured_seconds=[pscustomobject]@{test_same_name=$weight}}}
 $results[$owner]=@(Get-GateRepositoryTestPartitions -Route $route -RepoRoot $PWD.Path `
  -Modules @("$owner/tests/test_same_name.py","$owner/tests/new_area/test_unknown.py"))
}
$results|ConvertTo-Json -Depth 8 -Compress
""".replace('__SUPPORT__', powershell_literal(REPO_ROOT / 'tools/repository/gate_catalog_support.ps1'))
        result = subprocess.run(['pwsh', '-NoProfile', '-Command', script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for owner, groups in json.loads(result.stdout).items():
            self.assertCountEqual([module for group in groups for module in group['modules']],
                                  [f'{owner}.tests.test_same_name', f'{owner}.tests.new_area.test_unknown'])
            self.assertCountEqual([group['seconds'] for group in groups], [100 if owner == 'first' else 10, 7])

    def test_rf_science_and_executor_select_their_actual_consumers(self) -> None:
        science = {f"{RF}/analysis/{name}.py" for name in (
            "test_quadrupole_l0", "test_mass_filter_l1",
            "test_mass_filter_response_comparison", "test_workflow_architecture_contract")}
        executor = {f"{RF}/analysis/{name}.py" for name in (
            "test_compare_particle_state_evidence", "test_frozen_matlab_closure",
            "test_frozen_particle_policy_package", "test_interface_postprocess_child",
            "test_interface_public_owner", "test_same_solver_numerical_convergence")}
        domain = {f"{RF}/domain/{name}.py" for name in (
            "test_published_design_freshness", "test_simion_runner_contract")}
        cases = [("src/msplatform/components/rf_multipole/" + name + ".py", science)
                 for name in ("mass_filter_theory", "finite_length_transport")]
        response = {f"{RF}/analysis/{name}.py" for name in (
            "test_mass_filter_response_comparison", "test_rf_response_product",
            "test_same_solver_numerical_convergence")}
        cases += [("src/msplatform/components/rf_multipole/" + name + ".py", response)
                  for name in ("mass_filter_reference", "mass_filter_functional")]
        cases += [("src/msplatform/execution/" + name, executor) for name in (
            "inputs.py", "resources/__init__.py", "resources/frozen_python_package.ps1")]
        transport = {f"{RF}/analysis/{name}.py" for name in (
            "test_compare_particle_state_evidence", "test_phase4_design_consumer", "test_cross_solver_gate_contract")}
        cases.append(("src/msplatform/components/rf_multipole/transport_comparison.py", transport))
        cases.append(("src/msplatform/analysis/particle_state_comparison.py",
                      transport | {f"{RF}/analysis/test_same_solver_numerical_convergence.py"}))
        cases.append(("src/msplatform/applications/rf_cross_solver.py", transport))
        cases.append(("src/msplatform/results/rf_cross_solver.py", transport))
        selections = self.selections(REPO_ROOT, [
            dict(stage='rf_multipole_quadrupole_static', paths=[path]) for path, _ in cases
        ], owner_filter=True)
        for (path, expected), selection in zip(cases, selections, strict=True):
            with self.subTest(path=path):
                self.assertCountEqual(selection['Modules'], expected)
                self.assertEqual(len(selection['Modules']), len(set(selection['Modules'])))
        # Exercise the public planner once for each distinct consumer group.
        representatives = (cases[0], cases[2], cases[4], cases[8])
        with tempfile.TemporaryDirectory(prefix="installed_rf_consumer_plans_") as directory:
            for index, (path, expected) in enumerate(representatives):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    parameters = stages["rf_multipole_quadrupole_static"]["command"]["parameters"]
                    self.assertEqual(parameters["Level"], "Core")
                    self.assertCountEqual(parameters["ChangedTestModules"],
                        [name[:-3].replace("/", ".") for name in expected])
                    if transport <= expected or expected == executor:
                        common = common_stage(stages)["command"]["arguments"]
                        self.assertIn("tests/contracts/test_scientific_core_boundaries.py", common)
                        if distribution := stages.get("installed_distribution"):
                            self.assertTrue(distribution["command"]["arguments"][-1].endswith(
                                ".verify_single_wheel_smoke_outside_worktree"))
                    if expected == executor:
                        arguments = stages["rf_multipole_domain_tests"]["command"]["arguments"]
                        self.assertEqual(arguments[:2], ["-m", "tools.repository.gate_unittest"])
                        self.assertCountEqual(arguments[2:], domain)
                        if path.endswith("/inputs.py"):
                            self.assertIn("tests/contracts/test_frozen_inputs.py", common)

    def test_rf_event_and_axis_exporter_select_actual_consumers(self) -> None:
        rf_paths = (
            "src/msplatform/components/rf_multipole/event_table.py",
            "src/msplatform/adapters/simion/rf_ion11_source.py",
            "src/msplatform/applications/rf_event_validation.py",
            "src/msplatform/results/rf_event_validation.py",
        )
        axis = "src/msplatform/adapters/simion/resources/export_axis_basis.lua"
        cases = [dict(stage=stage, paths=[path]) for path in (*rf_paths, axis)
                 for stage in ('machine_contracts', 'rf_multipole_quadrupole_static')]
        rows = self.selections(REPO_ROOT, cases, owner_filter=True)
        for path, common, rf in zip((*rf_paths, axis), rows[::2], rows[1::2], strict=True):
            with self.subTest(path=path):
                modules = common['Modules']
                if path in rf_paths:
                    self.assertEqual(modules.count('tests/contracts/test_particle_state.py'), 1)
                    for name in ('test_rf_event_original_witness', 'test_frozen_particle_policy_package',
                                 'test_cross_solver_gate_contract'):
                        self.assertEqual(rf['Modules'].count(f'{RF}/analysis/{name}.py'), 1)
                else:
                    for name in ('test_reflectron_response_binding', 'test_reflectron_compensation_analysis',
                                 'test_compensation_source_guard'):
                        self.assertEqual(modules.count(f'tests/contracts/{name}.py'), 1)
        # Retain full public plans for the cross-owner path and the native resource.
        with tempfile.TemporaryDirectory(prefix="rf_event_consumer_plans_") as directory:
            for index, path in enumerate((rf_paths[0], axis)):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    common = common_stage(stages)["command"]["arguments"]
                    if path == axis or "installed_distribution" in stages:
                        self.assertTrue(stages["installed_distribution"]["command"]["arguments"][-1].endswith(
                            ".verify_single_wheel_smoke_outside_worktree"))
                    if path in rf_paths:
                        self.assertEqual(common.count("tests/contracts/test_particle_state.py"), 1)
                        rf = stages["rf_multipole_quadrupole_static"]["command"]["parameters"]
                        self.assertEqual(rf["Level"], "Core")
                        for name in ("test_rf_event_original_witness", "test_frozen_particle_policy_package",
                                     "test_cross_solver_gate_contract"):
                            self.assertEqual(rf["ChangedTestModules"].count(
                                f"tests.components.rf_multipole_ion_optics.analysis.{name}"), 1)
                        if path == rf_paths[0]:
                            ip = stages["ion_processor_static"]
                            self.assertEqual(ip["command"]["arguments"][2:],
                                             ["discover", "-s", "tests/components/ion_processor", "-p", "test_*.py"])
                            self.assertTrue((REPO_ROOT / "tests/components/ion_processor/test_functional.py").is_file())
                            self.assertFalse(any(name.startswith("instrument_assembly") for name in stages))
                    else:
                        for name in ("test_reflectron_response_binding", "test_reflectron_compensation_analysis",
                                     "test_compensation_source_guard"):
                            self.assertEqual(common.count(f"tests/contracts/{name}.py"), 1)

    def test_canonical_file_identity_selects_frozen_project_consumers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="file_identity_project_plan_") as directory:
            request = Path(directory) / "plan.json"
            stages = selected_stages(REPO_ROOT, request, ["src/msplatform/io/file_identity.py"])
            rf = stages["rf_multipole_quadrupole_static"]["command"]["parameters"]
            self.assertIn("tests.components.rf_multipole_ion_optics.analysis.test_frozen_particle_policy_package",
                          rf["ChangedTestModules"])
            tof = stages["orthogonal_accelerator__single_reflection_tof_static"]["command"]["parameters"]
            self.assertIn("tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_recorded_aperture_analysis",
                          tof["SelectedTestModules"])

    def test_rf_convergence_leaves_select_scientific_consumers_without_dual_install(self) -> None:
        expected = {f"{RF}.analysis.{name}".replace("/", ".") for name in (
            "test_cross_solver_gate_contract", "test_frozen_particle_policy_package",
            "test_generate_interface_particle_table", "test_same_solver_numerical_convergence",
            "test_simion_transport_runner_source", "test_workflow_architecture_contract")}
        paths = (
            "src/msplatform/applications/rf_numerical_convergence.py",
            "src/msplatform/components/rf_multipole/paired_particle_source_bundle.py",
            "src/msplatform/components/rf_multipole/particle_source_binding.py",
        )
        rows = self.selections(REPO_ROOT, [
            dict(stage='rf_multipole_quadrupole_static', paths=[path]) for path in paths
        ], owner_filter=True)
        for path, row in zip(paths, rows, strict=True):
            with self.subTest(path=path):
                modules = [module[:-3].replace('/', '.') for module in row['Modules']]
                for module in expected:
                    self.assertEqual(modules.count(module), 1)
        with tempfile.TemporaryDirectory(prefix="rf_convergence_consumer_plans_") as directory:
            for index, path in enumerate(paths[:1]):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    parameters = stages["rf_multipole_quadrupole_static"]["command"]["parameters"]
                    self.assertEqual(parameters["Level"], "Core")
                    for module in expected:
                        self.assertEqual(parameters["ChangedTestModules"].count(module), 1)
                    common = common_stage(stages)["command"]["arguments"]
                    self.assertIn("tests/contracts/test_scientific_core_boundaries.py", common)
                    if distribution := stages.get("installed_distribution"):
                        self.assertTrue(distribution["command"]["arguments"][-1].endswith(
                            ".verify_single_wheel_smoke_outside_worktree"))

    def test_mr_prepared_field_selects_its_actual_project_consumer(self) -> None:
        with tempfile.TemporaryDirectory(prefix="mr_prepared_field_plan_") as directory:
            request = Path(directory) / "plan.json"
            stages = selected_stages(REPO_ROOT, request, ["src/msplatform/adapters/simion/static_field_codec.py"])
            parameters = stages["multi_reflection_tof_static"]["command"]["parameters"]
            self.assertIn("tests.components.multi_reflection_tof.analysis.test_recorded_joint_trial",
                          parameters["ChangedTestModules"])
            self.assertIn("tests.components.multi_reflection_tof.analysis.test_joint_flight_preparation",
                          parameters["ChangedTestModules"])
            self.assertTrue(any(name.startswith("instrument_assembly") for name in stages))

    def test_measured_source_dependencies_select_their_real_consumers(self) -> None:
        paths = (
            "src/msplatform/assembly/ip_mr_connection.py",
            "src/msplatform/io/strict_json.py",
        )
        with tempfile.TemporaryDirectory(prefix="measured_source_consumer_plans_") as directory:
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    mr = [module for name, stage in stages.items()
                          if name.startswith("multi_reflection_tof_static")
                          for parameter in ("SelectedTestModules", "ChangedTestModules")
                          for module in stage["command"].get("parameters", {}).get(parameter, [])]
                    self.assertIn(
                        "tests.components.multi_reflection_tof.analysis.test_recorded_joint_trial",
                        mr)
                    integration = set()
                    for name, stage in stages.items():
                        if name.startswith("instrument_assembly"):
                            integration.update(stage["command"]["parameters"].get("SelectedTestModules", []))
                    self.assertIn("tests.execution.test_historical_joint_publication", integration)
                    if path.endswith("strict_json.py"):
                        self.assertIn("rf_multipole_domain_tests", stages)
                    self.assertIn(
                        "tests.components.multi_reflection_tof.analysis.test_measured_component_source",
                        mr)
                    self.assertIn("tests.assembly.accelerator_interface.test_accelerator_interface", integration)

    def test_installed_ip_reader_selects_its_actual_project_and_installation(self) -> None:
        paths = ("src/msplatform/results/ip_continuation.py",
                 "src/msplatform/results/ip_source.py")
        with tempfile.TemporaryDirectory(prefix="ip_reader_consumer_plans_") as directory:
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    self.assertIn("ion_processor_static", stages)
                    common = common_stage(stages)["command"]["arguments"]
                    self.assertIn("tests/contracts/test_installed_scientific_core.py", common)
                    self.assertIn("tests/contracts/test_scientific_core_boundaries.py", common)

    def test_current_mass_spectrum_pipeline_selects_its_actual_product_consumers(self) -> None:
        paths = ('src/msplatform/analysis/spectra/calibration.py', 'src/msplatform/analysis/spectra/mass_spectrum.py',
                 'src/msplatform/applications/mass_spectrum.py', 'src/msplatform/results/mass_spectrum.py')
        expected = {'tests/contracts/test_historical_mass_analysis.py',
                    'tests/contracts/test_mass_spectrum_products.py',
                    'tests/contracts/test_retired_comsol_execution.py'}
        for path in paths:
            self.assertTrue((REPO_ROOT / path).is_file())
        selected = self.selections(REPO_ROOT, [dict(stage='machine_contracts', paths=[path]) for path in paths])
        for row in selected:
            self.assertTrue(expected <= set(row['Modules']))
            self.assertEqual(len(row['Modules']), len(set(row['Modules'])))
            self.assertTrue(all((REPO_ROOT / module).is_file() for module in row['Modules']))

    def test_oa_ideal_grid_selects_only_its_geometry_store_contract(self) -> None:
        stage = "orthogonal_accelerator__single_reflection_tof_static"
        paths = [f"src/msplatform/{layer}/oa_ideal_grid.py"
                 for layer in ("applications", "adapters/simion", "compute")]
        expected = ("tests/components/single_reflection_oa_tof_mass_analyzer"
                    "/analysis/test_parameterized_geometry_smoke_store.py")
        for path, row in zip(paths, self.selections(REPO_ROOT, [
                dict(stage=stage, paths=[path]) for path in paths], owner_filter=True), strict=True):
            with self.subTest(path=path):
                self.assertEqual(row["Modules"], [expected])
                self.assertFalse(row["CompleteOwner"])

    def test_oa_dependencies_select_current_consumers_in_real_plans(self) -> None:
        cases = {
            'src/msplatform/execution/resources/frozen_python_package.ps1': {
                'test_two_zone_comsol_calculation', 'test_managed_oa_pa'},
            'tests/contracts/test_support/source_copy.py': {'test_managed_oa_pa'},
            'src/msplatform/adapters/comsol/matlab/add_comsol_size_feature.m': {
                'test_two_zone_comsol_calculation', 'test_paired_accelerator_field_adapters'},
        }
        paths = tuple(cases)
        prefix = 'tests.components.single_reflection_oa_tof_mass_analyzer.analysis.'
        with tempfile.TemporaryDirectory(prefix='candidate_split_plans_') as directory:
            # Each request is still the real public PlanOnly entry with a distinct
            # output; script invocations have independent PowerShell script scope.
            requests = [Path(directory) / f'plan-{index}.json' for index in range(len(paths))]
            calls = []
            for index, (path, request) in enumerate(zip(paths, requests, strict=True)):
                command = ("& " + powershell_literal(REPO_ROOT / 'tools/repository/verify.ps1') +
                           " -PythonExe " + powershell_literal(sys.executable) +
                           " -PlanOnly -InternalRequestPath " + powershell_literal(request) +
                           " -ChangedPath @(" + powershell_literal(path) + ")")
                calls.append("try { " +
                             "$global:LASTEXITCODE=0; " +
                             "if ($null -eq $initialPython) { Remove-Item Env:SIMULATION_PYTHON_EXE -ErrorAction SilentlyContinue } " +
                             "else { $env:SIMULATION_PYTHON_EXE=$initialPython }; " + command + " | Out-Null; " +
                             "if ($global:LASTEXITCODE -ne 0) { throw ('planner returned nonzero exit code: ' + $global:LASTEXITCODE) }; " +
                             "if (-not (Test-Path -LiteralPath " + powershell_literal(request) + ")) " +
                             "{ throw 'planner did not write the request' }; " +
                             "$cases += @{index=" + str(index) + "; error=$null} } " +
                             "catch { $cases += @{index=" + str(index) + "; error=$_.ToString()} }")
            script = "$ErrorActionPreference='Stop'; $initialPython=[Environment]::GetEnvironmentVariable('SIMULATION_PYTHON_EXE','Process'); $cases=@(); " + '; '.join(calls) + "; ConvertTo-Json -InputObject @($cases) -Depth 5 -Compress"
            result = subprocess.run(['pwsh', '-NoProfile', '-Command', script], cwd=REPO_ROOT,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=240)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            outcomes = json.loads(result.stdout)
            self.assertEqual([case['index'] for case in outcomes], list(range(len(paths))))
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    self.assertIsNone(outcomes[index]['error'], outcomes[index]['error'])
                    request = requests[index]
                    stages = [row for row in json.loads(request.read_text(encoding='utf-8-sig'))['stages']
                              if row['selected'] and (row['name']=='orthogonal_accelerator__single_reflection_tof_static'
                              or row['name'].startswith('orthogonal_accelerator__single_reflection_tof_static__tests_'))]
                    self.assertTrue(stages)
                    modules = [module for row in stages for module in row['command'].get('parameters', {}).get('SelectedTestModules', [])]
                    expected = {prefix + name for name in cases[path]}
                    self.assertTrue(expected <= set(modules), (path, modules))
                    self.assertEqual(len(modules), len(set(modules)))

    def test_migrated_ip_tof_paths_select_real_consumers(self) -> None:
        project = "tests.components.single_reflection_oa_tof_mass_analyzer.analysis."
        particle_table = "src/msplatform/results/single_reflection_particle_table.py"
        with tempfile.TemporaryDirectory(prefix="migrated_ip_tof_plans_") as directory:
            for index, path in enumerate((particle_table, "src/msplatform/analysis/particle_styles.py")):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    if path == particle_table:
                        selected = {module for name, stage in stages.items()
                            if name.startswith("orthogonal_accelerator__single_reflection_tof_static")
                            for module in stage["command"].get("parameters", {}).get("SelectedTestModules", [])}
                        expected = {project + name for name in (
                            "test_two_zone_comsol_calculation", "test_peak_metrics",
                            "test_candidate_postprocess_workflow", "test_analyze_comsol_detector_events",
                            "test_solver_diagnostics")}
                        self.assertTrue(expected <= selected, (path, selected))
                    else:
                        self.assertIn("ion_processor_static", stages)
                        args = stages["rf_multipole_domain_tests"]["command"]["arguments"]
                        self.assertIn("tests/components/rf_multipole_ion_optics/domain/test_exit_state_plot.py", args)

    def test_installed_reflectron_fit_selects_its_workflow_and_installation_consumers(self) -> None:
        project = "tests/components/single_reflection_oa_tof_mass_analyzer"
        expected = [f"{project}.analysis.test_reflectron_voltage_fit".replace("/", ".")]
        paths = (
            "src/msplatform/adapters/simion/resources/reflectron_voltage_fit_authoring.json",
            "src/msplatform/analysis/reflectron_voltage_fit.py",
            "src/msplatform/analysis/reflectron_compensation.py",
        )
        with tempfile.TemporaryDirectory(prefix="installed_reflectron_consumer_plans_") as directory:
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan-{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    owner_rows = [row for name, row in stages.items()
                                  if name.startswith("orthogonal_accelerator__single_reflection_tof_static")]
                    self.assertTrue(owner_rows)
                    modules = [module for row in owner_rows
                               for module in row["command"].get("parameters", {}).get("SelectedTestModules", [])]
                    self.assertCountEqual(modules, expected)
                    common = common_stage(stages)["command"]["arguments"]
                    self.assertIn("tests/contracts/test_installed_scientific_core.py", common)
                    self.assertIn("tests/contracts/test_scientific_core_boundaries.py", common)

    def test_unknown_production_expands_owner_but_test_changes_keep_core(self) -> None:
        mr_test = f"{MR}/analysis/test_mirror_fixed_grid_voltage_correction.py"
        rf_test = f"{RF}/analysis/test_mass_filter_l1.py"
        cases = [("mr_mixed", ["src/msplatform/components/multi_reflection_tof/unknown_partition_probe.py",
                               "src/msplatform/applications/resources/mr_workpoint_assessment.ps1", mr_test]),
                 ("rf_mixed", ["src/msplatform/components/rf_multipole/variants/quadrupole/unknown_partition_probe.ps1",
                               "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1", rf_test]),
                 ("rf_gate", ["tools/repository/verify_rf_multipole.ps1"]),
                 ("rf_deleted", [f"{RF}/analysis/test_deleted_partition_probe.py"]),
                 ("rf_shared", [f"{RF}/test_support/partition_probe.py"])]
        with tempfile.TemporaryDirectory(prefix="partition_core_plans_") as directory:
            root = Path(directory)
            probes = root / "probes.json"
            probes.write_text(json.dumps(cases), encoding="utf-8")
            script = r"""
$results=@{}
foreach($probe in (Get-Content __PROBES__ -Raw|ConvertFrom-Json)){
 $plan=Join-Path __OUTPUT__ ($probe[0]+'.json')
 & __GATE__ -PlanOnly -ChangedPath @($probe[1]) -PlanPath $plan|Out-Null
 if($LASTEXITCODE-ne0){throw 'Changed planning failed'}
 $results[$probe[0]]=(Get-Content $plan -Raw|ConvertFrom-Json).stages
}
$results|ConvertTo-Json -Depth 20 -Compress
""".replace('__PROBES__', powershell_literal(probes)).replace('__OUTPUT__', powershell_literal(root))
            script = script.replace('__GATE__', powershell_literal(REPO_ROOT / 'tools/repository/verify.ps1'))
            result = subprocess.run(['pwsh', '-NoProfile', '-Command', script], cwd=REPO_ROOT,
                                    capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected_rf = {path.relative_to(REPO_ROOT).with_suffix('').as_posix().replace('/', '.')
                           for path in (REPO_ROOT / RF / 'analysis').rglob('test_*.py')}
            for name, stages in json.loads(result.stdout).items():
                owner = 'multi_reflection_tof_static' if name == 'mr_mixed' else 'rf_multipole_quadrupole_static'
                selected = [stage for stage in stages if stage['name'].startswith(owner) and stage['selected']]
                parameters = selected[0]['command']['parameters']
                if name.endswith('_mixed'):
                    self.assertEqual(len(selected), 5, name)
                    self.assertEqual(parameters['Level'], 'Static', name)
                    self.assertTrue(parameters['PreflightOnly'])
                    modules = [module for part in selected[1:]
                               for module in part['command']['parameters']['SelectedTestModules']]
                    roots = (f'{MR}/analysis', f'{MR}/simion') if name == 'mr_mixed' else (f'{RF}/analysis',)
                    expected = {p.relative_to(REPO_ROOT).with_suffix('').as_posix().replace('/', '.')
                                for root in roots for p in (REPO_ROOT / root).rglob('test_*.py')}
                    self.assertCountEqual(modules, expected)
                    self.assertEqual(parameters['ChangedTestModules'], [
                        'tests.contracts.test_mr_condition_terminal' if name == 'mr_mixed' else
                        'tests.components.rf_multipole_ion_optics.domain.test_simion_runner_contract'])
                    continue
                self.assertEqual(len(selected), 1, name)
                self.assertEqual(parameters['Level'], 'Core', name)
                self.assertNotIn('SelectedTestModules', parameters)
                self.assertNotIn('PreflightOnly', parameters)
                expected = ({f"{RF}/analysis/test_cross_solver_gate_contract".replace('/', '.')}
                            if name == 'rf_gate' else expected_rf)
                self.assertCountEqual(parameters['ChangedTestModules'], expected, name)

    def test_unknown_fixture_and_deleted_test_execute_the_remaining_owner_tests(self) -> None:
        with tempfile.TemporaryDirectory(prefix="changed_owner_discovery_") as directory:
            root = Path(directory)
            known = root / "owner/tests/analysis/test_known.py"
            unknown = root / "owner/tests/new_area/test_remaining.py"
            known.parent.mkdir(parents=True)
            unknown.parent.mkdir(parents=True)
            known.write_text("import unittest\nclass Known(unittest.TestCase):\n"
                             "    def test_pass(self): self.assertTrue(True)\n", encoding="utf-8")
            unknown.write_text("import unittest\nclass Remaining(unittest.TestCase):\n"
                               "    def test_failure(self): self.fail('UNKNOWN_OWNER_TEST_EXECUTED')\n",
                               encoding="utf-8")
            for changed in ("owner/tests/new_area/helper.py", "owner/tests/new_area/test_deleted.py"):
                with self.subTest(changed=changed):
                    script = (
                        ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                        "$route=[pscustomobject]@{dependency_profile='stdlib';test_selection=[pscustomobject]@{"
                        "roots=@('owner/tests/analysis/');scope='owner/tests/'}}; "
                        "$selection=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path "
                        "-KnownTestRoots @('owner/tests/analysis/') -ChangedPaths @(" +
                        powershell_literal(changed) + "); "
                        "$selection | ConvertTo-Json -Depth 8"
                    )
                    result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root,
                                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    selection = json.loads(result.stdout)
                    self.assertTrue(selection["Expanded"])
                    self.assertIn("owner/tests/new_area/test_remaining.py", selection["Modules"])
                    executed = subprocess.run([sys.executable, "-m", "unittest", *selection["Modules"]],
                                              cwd=root, capture_output=True, text=True,
                                              encoding="utf-8", errors="replace", timeout=30)
                    self.assertNotEqual(executed.returncode, 0)
                    self.assertIn("UNKNOWN_OWNER_TEST_EXECUTED", executed.stderr)
                    self.assertIn("Ran 2 tests", executed.stderr)

    def test_quadrupole_numerics_dependency_is_precise_and_unknown_runtime_stays_conservative(self) -> None:
        script = r"""
. __SUPPORT__
$routes=(Get-Content -LiteralPath __CATALOG__ -Raw|ConvertFrom-Json).routes
$roots=@($routes|Where-Object{$null-ne$_.PSObject.Properties['test_selection']}|ForEach-Object{@($_.test_selection.roots)})
$compiler='src/msplatform/applications/resources/rf_comsol_numerics.ps1'
$four=@('src/msplatform/components/rf_multipole/docs/COMSOL.md',$compiler,
 'tests/components/rf_multipole_ion_optics/analysis/test_comsol_workflow_architecture_contract.py',
 'src/msplatform/components/rf_multipole/variants/quadrupole/config/comsol_solver_numerics.json')
$cases=@(@{name='four';paths=$four},@{name='deleted';paths=@($compiler)},
 @{name='renamed';paths=@($compiler,'src/msplatform/components/rf_multipole/runtime/unknown_new_name.ps1')},
 @{name='other';paths=@('src/msplatform/inputs/rf_runtime.py')},
 @{name='docs';paths=@('src/msplatform/components/rf_multipole/docs/COMSOL.md')})
$result=@(foreach($case in $cases){
 $selected=@{};foreach($stage in @('rf_multipole_domain_tests','instrument_assembly',
  'rf_multipole_quadrupole_static','rf_multipole_hexapole_static','rf_multipole_octupole_static')){
  $route=$routes|Where-Object stage -eq $stage
  $selected[$stage]=[bool](Get-ChangedRouteReason -Route $route -Paths $case.paths)
 }
 $quad=$routes|Where-Object stage -eq 'rf_multipole_quadrupole_static'
 $paths=@((Get-ChangedRouteReason -Route $quad -Paths $case.paths -CollectPaths).Paths)
 $selection=Get-GateChangedTests -Route $quad -ChangedPaths $paths -KnownTestRoots $roots -RepoRoot $PWD.Path
 @{name=$case.name;selected=$selected;modules=if($null-ne$selection){@($selection.Modules)}else{@()}}
})
ConvertTo-Json -InputObject $result -Depth 12 -Compress
"""
        script = script.replace("__SUPPORT__", powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1"))
        script = script.replace("__CATALOG__", powershell_literal(REPO_ROOT / "tools/repository/gate_catalog.json"))
        outcome = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        cases = {case["name"]: case for case in json.loads(outcome.stdout)}
        expected = sorted(f"{RF}/analysis/{name}.py" for name in RF_COMSOL_NUMERICS_CONSUMERS)
        for name in ("four", "deleted"):
            with self.subTest(case=name):
                selected = cases[name]["selected"]
                self.assertTrue(selected["rf_multipole_quadrupole_static"])
                self.assertEqual(selected["rf_multipole_domain_tests"], name == "four")
                self.assertEqual(selected["instrument_assembly"], name == "four")
                self.assertEqual(selected["rf_multipole_hexapole_static"], name == "four")
                self.assertEqual(selected["rf_multipole_octupole_static"], name == "four")
                self.assertEqual(sorted(cases[name]["modules"]), expected)
        for name in ("renamed", "other"):
            with self.subTest(case=name):
                self.assertTrue(all(cases[name]["selected"].values()))
        self.assertFalse(any(cases["docs"]["selected"].values()))

    def test_common_mesh_helpers_select_real_consumers_and_unknown_stays_conservative(self) -> None:
        script = r"""
. __SUPPORT__
$routes=@(Read-GateCatalog -RepoRoot $PWD.Path)
$roots=@($routes|Where-Object{$null-ne$_.PSObject.Properties['test_selection']}|ForEach-Object{@($_.test_selection.roots)})
$configure='src/msplatform/adapters/comsol/matlab/configure_comsol_mesh.m'
$cases=@(@{name='matlab_test';paths=@('tests/comsol/matlab/ComsolMeshSizeTest.m')},
 @{name='recorder';paths=@('tests/comsol/matlab/test_support/MeshSizeRecorder.m')},
 @{name='unknown';paths=@('src/msplatform/adapters/comsol/matlab/unknown_new_helper.m')},
 @{name='renamed';paths=@($configure,'src/msplatform/adapters/comsol/matlab/unknown_new_helper.m')})
$results=@(foreach($case in $cases){
 $selected=@{};foreach($name in @('rf_multipole_generated_publications','rf_multipole_domain_tests',
 'rf_multipole_quadrupole_static','rf_multipole_hexapole_static','rf_multipole_octupole_static',
 'orthogonal_accelerator__single_reflection_tof_static','transverse_helical_filament_wehnelt_electron_gun_static','instrument_assembly')){
  $route=$routes|Where-Object stage -eq $name;$selected[$name]=[bool](Get-ChangedRouteReason -Route $route -Paths $case.paths)
 }
 $quad=$routes|Where-Object stage -eq 'rf_multipole_quadrupole_static'
 $paths=@((Get-ChangedRouteReason -Route $quad -Paths $case.paths -CollectPaths).Paths)
 $tests=Get-GateChangedTests -Route $quad -ChangedPaths $paths -KnownTestRoots $roots -RepoRoot $PWD.Path
 @{name=$case.name;selected=$selected;modules=if($null-ne$tests){@($tests.Modules)}else{@()}}
})
ConvertTo-Json -InputObject $results -Depth 12 -Compress
""".replace("__SUPPORT__", powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1"))
        outcome = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        cases = {item["name"]: item for item in json.loads(outcome.stdout)}
        expected = sorted(f"{RF}/analysis/{name}.py" for name in (
            "test_frozen_matlab_closure", "test_comsol_mesh_report"))
        for name in ("matlab_test", "recorder"):
            with self.subTest(case=name):
                selected = cases[name]["selected"]
                self.assertTrue(selected["rf_multipole_quadrupole_static"])
                for nonconsumer in ("rf_multipole_domain_tests", "rf_multipole_hexapole_static",
                                    "rf_multipole_octupole_static", "transverse_helical_filament_wehnelt_electron_gun_static"):
                    self.assertFalse(selected[nonconsumer], (name, nonconsumer))
                self.assertFalse(selected["orthogonal_accelerator__single_reflection_tof_static"])
                self.assertFalse(selected["instrument_assembly"])
                self.assertEqual(sorted(cases[name]["modules"]), expected)
        for name in ("unknown", "renamed"):
            with self.subTest(case=name):
                selected = cases[name]["selected"]
                self.assertTrue(all(value for key, value in selected.items() if key != "instrument_assembly"))

    def test_mapped_numerics_modules_keep_real_dispatch_failure_propagation(self) -> None:
        self._assert_mapped_modules_keep_real_dispatch_failure_propagation(
            RF_COMSOL_NUMERICS_CONSUMERS,
            "src/msplatform/applications/resources/rf_comsol_numerics.ps1")

    def test_mesh_modules_keep_real_dispatch_failure_propagation(self) -> None:
        self._assert_mapped_modules_keep_real_dispatch_failure_propagation(
            ["test_frozen_matlab_closure", "test_comsol_mesh_report"],
            "src/msplatform/adapters/comsol/matlab/configure_comsol_mesh.m", verify_deleted=True)

    def test_rf_gate_consumer_mapping_keeps_real_dispatch_failure_propagation(self) -> None:
        self._assert_mapped_modules_keep_real_dispatch_failure_propagation(
            ["test_cross_solver_gate_contract"], "tools/repository/verify_rf_multipole.ps1")

    def _assert_mapped_modules_keep_real_dispatch_failure_propagation(
            self, names, changed_path, *, verify_deleted=False) -> None:
        with tempfile.TemporaryDirectory(prefix="numerics_route_dispatch_") as directory:
            root = Path(directory)
            common = root / "tools/repository"
            common.mkdir(parents=True)
            shutil.copyfile(REPO_ROOT / "tools/repository/gate_unittest.py", common / "gate_unittest.py")
            tests = root / RF / "analysis"
            tests.mkdir(parents=True)
            (root / "tests/__init__.py").write_text("", encoding="utf-8")
            for name in names:
                (tests / (name + ".py")).write_text(
                    "import os,unittest\nclass Probe(unittest.TestCase):\n"
                    " def test_boundary(self): self.assertFalse(os.environ.get('NUMERICS_ROUTE_RED'), 'NUMERICS_ROUTE_RED')\n",
                    encoding="utf-8", newline="\n")
            # Declared leaf mappings apply only to an existing authority.
            # This opaque fixture file is selected, never executed.
            authority = root / changed_path
            authority.parent.mkdir(parents=True, exist_ok=True)
            authority.write_text("# Test-only mapped authority, never executed.\n", encoding="utf-8")
            setup = r"""
. __SUPPORT__
$routes=(Get-Content __CATALOG__ -Raw|ConvertFrom-Json).routes
$route=$routes|Where-Object stage -eq 'rf_multipole_quadrupole_static'
$roots=@($routes|ForEach-Object { if ($null -ne $_.PSObject.Properties['test_selection']) {$_.test_selection.roots} })
$parameters=@{Route=$route;RepoRoot=$PWD.Path;KnownTestRoots=$roots}
"""
            script = setup + r"""
$selection=Get-GateChangedTests @parameters -ChangedPaths @(__CHANGED_PATH__)
$modules=@($selection.Modules|ForEach-Object{$_.Substring(0,$_.Length-3).Replace('/','.')})
$command=[pscustomobject]@{runner='python';arguments=@('-m','tools.repository.gate_unittest')+$modules}
Invoke-GateCatalogCommand -Command $command -RepoRoot $PWD.Path -PythonExe __PYTHON__
"""
            for token, value in (
                ("__SUPPORT__", REPO_ROOT / "tools/repository/gate_catalog_support.ps1"),
                ("__CATALOG__", REPO_ROOT / "tools/repository/gate_catalog.json"),
                ("__PYTHON__", sys.executable), ("__CHANGED_PATH__", changed_path),
            ):
                script = script.replace(token, powershell_literal(value))
                setup = setup.replace(token, powershell_literal(value))
            if verify_deleted:
                extra_names = ["test_other_owner_reader", "test_other_owner_writer"]
                for name in extra_names:
                    (tests / (name + ".py")).write_text("# discovery fixture", encoding="utf-8")
                external = "src/msplatform/applications/rf_observations.py"
                (root / external).parent.mkdir(parents=True, exist_ok=True)
                (root / external).touch()
                foreign = root / RF / 'domain/test_component_port.py'
                foreign.parent.mkdir(parents=True, exist_ok=True)
                foreign.touch()
                original = authority.read_bytes()
                authority.unlink()
                try:
                    deleted_plan = setup + r"""
$selection=Get-GateChangedTests @parameters -ChangedPaths @(__DELETED__, __EXTERNAL__)
$parts=@(Get-GateRepositoryTestPartitions -Route $route -RepoRoot $PWD.Path -Modules $selection.Modules)
@{complete=$selection.CompleteOwner;fallback=$selection.OwnerFallback;
  parts=$parts;external=$selection.SupplementalModules}|ConvertTo-Json -Depth 8 -Compress
"""
                    deleted_plan = deleted_plan.replace("__DELETED__", powershell_literal(changed_path))
                    deleted_plan = deleted_plan.replace("__EXTERNAL__", powershell_literal(external))
                    result = subprocess.run(["pwsh", "-NoProfile", "-Command", deleted_plan],
                        cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    selected = json.loads(result.stdout)
                    self.assertTrue(selected["complete"] and selected["fallback"])
                    self.assertEqual(len(selected["parts"]), 4)
                    self.assertCountEqual([m for part in selected["parts"] for m in part["modules"]],
                        [f"{RF.replace('/', '.')}.analysis.{name}" for name in [*names, *extra_names]])
                    self.assertEqual(selected["external"], [f"{RF}/domain/test_component_port.py"])
                finally:
                    authority.write_bytes(original)
            for red in (False, True):
                environment = os.environ.copy()
                environment.pop("PYTHONPATH", None)
                environment.pop("NUMERICS_ROUTE_RED", None)
                if red:
                    environment["NUMERICS_ROUTE_RED"] = "1"
                outcome = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root, env=environment,
                                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                with self.subTest(red=red):
                    output = outcome.stdout + outcome.stderr
                    self.assertEqual(outcome.returncode != 0, red, output)
                    self.assertCountEqual(
                        re.findall(r"TEST_DURATION_SECONDS=\S+ TEST=(\S+)", output),
                        [f"{RF.replace('/', '.')}.analysis.{name}.Probe.test_boundary" for name in names],
                    )
                    if red:
                        self.assertIn("TEST_FAILURE_IMMEDIATE=", output)
                        self.assertIn("NUMERICS_ROUTE_RED", output)

    def test_shared_rf_support_keeps_owner_module_sets_disjoint(self) -> None:
        owners = (("quadrupole_static", "analysis"), ("hexapole_static", "hexapole"),
                  ("octupole_static", "octupole"), ("domain_tests", "domain"))
        cases = [dict(stage="rf_multipole_" + owner, paths=[changed])
                 for changed in (f"{RF}/test_support/fixture.py", f"{RF}/__init__.py")
                 for owner, _ in owners]
        selected = self.selections(REPO_ROOT, cases)
        for offset in (0, 4):
            all_modules: set[str] = set()
            for index, (_, directory) in enumerate(owners):
                modules = set(selected[offset + index]["Modules"])
                self.assertTrue(modules)
                self.assertTrue(all(path.startswith(f"{RF}/{directory}/") for path in modules))
                self.assertFalse(all_modules.intersection(modules))
                all_modules.update(modules)

    def test_integration_ip_provider_tests_keep_only_real_fixture_consumers(self) -> None:
        integration = ["tests/assembly/single_reflection/test_single_reflection_geometry.py"]
        ip = "tests/components/ion_processor/"
        production = "src/msplatform/components/ion_processor/"
        consumers = integration + [
            RF + "/analysis/test_comsol_owner_finalization.py",
            RF + "/analysis/test_owner_finalization_recovery.py",
            RF + "/analysis/test_simion_powershell_owner.py",
            "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_managed_oa_pa.py",
            "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_compensation_powershell_adapter.py",
            ip + "test_owner_finalization_recovery.py",
        ]
        # Missing ordinary test paths are classified without deleting real files.
        cases = [consumers, consumers + [ip + "test_removed.py"],
                 consumers + [ip + "nested/test_removed.py"]]
        shared = (production + "retained_provider.py", production + "unknown_provider.py",
                  ip + "test_support/unknown_helper.py", ip + "test_support/test_helper.py",
                  ip + "nested/support/test_helper.py", ip + "__init__.py",
                  ip + "test_functional.py")
        cases.extend(consumers + [path] for path in shared)
        selected = self.selections(REPO_ROOT, [
            dict(stage="instrument_assembly", paths=paths) for paths in cases
        ], owner_filter=True)
        for index, selection in enumerate(selected):
            with self.subTest(paths=cases[index]):
                if index < 3:
                    self.assertIsNotNone(selection)
                    self.assertCountEqual(selection["Modules"], integration)
                    self.assertTrue(selection["OnlyTestModules"])
                    self.assertFalse(selection["CompleteOwner"])
                    self.assertFalse(selection["Expanded"])
                else:
                    self.assertIsNone(selection, "Unmapped inputs must leave the complete owner command intact")

        # The leaf selector's None is not a skipped owner. The Windows gate
        # planner must retain all of the actual integration test modules.
        if os.name != "nt":
            return
        expected = [path.relative_to(REPO_ROOT).with_suffix("").as_posix().replace("/", ".")
                    for root in ("tests/assembly", "tests/execution")
                    for path in (REPO_ROOT / root).rglob("test_*.py")]
        with tempfile.TemporaryDirectory(prefix="ip_integration_owner_plan_") as directory:
            root = Path(directory)
            request = root / "cases.json"
            request.write_text(json.dumps([{"paths": paths} for paths in cases[5:]]), encoding="utf-8")
            script = r"""
$ErrorActionPreference='Stop'
$index=0
$results=@(foreach($case in (Get-Content -LiteralPath __CASES__ -Raw|ConvertFrom-Json)){
 $plan=Join-Path __OUT__ ("plan-$index.json")
 & __VERIFY__ -PythonExe __PYTHON__ -ChangedPath @($case.paths) -PlanOnly -PlanPath $plan|Out-Null
 $parts=@((Get-Content -LiteralPath $plan -Raw|ConvertFrom-Json).stages |
    Where-Object { $_.selected -and $_.name -like 'instrument_assembly__tests_*' })
 @{parts=$parts}
 $index++
})
ConvertTo-Json -InputObject $results -Depth 16 -Compress
"""
            for token, value in (("__CASES__", request), ("__OUT__", root),
                                 ("__VERIFY__", REPO_ROOT / "tools/repository/verify.ps1"),
                                 ("__PYTHON__", sys.executable)):
                script = script.replace(token, powershell_literal(value))
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for paths, plan in zip(cases[5:], json.loads(result.stdout), strict=True):
                with self.subTest(paths=paths):
                    self.assertEqual(len(plan["parts"]), 4)
                    self.assertCountEqual(
                        [module for part in plan["parts"]
                         for module in part["command"]["parameters"]["SelectedTestModules"]], expected)
                    for part in plan["parts"]:
                        self.assertEqual(part["reason"], "complete_owner_test_partition")
                        self.assertEqual(part["command"]["script"], "tools/repository/verify_integration.ps1")
                        self.assertTrue(part["command"]["parameters"]["PreflightValidated"])
                        self.assertNotIn("ChangedTestModules", part["command"]["parameters"])

    def test_simion_owner_impact_selection_matrix(self) -> None:
        test = "tests/simion/test_voltage_waveforms.py"
        cases = (
            ([test, "tests/contracts/test_particle_state.py"], True, False),
            ([test, "tests/simion/README.md"], True, False),
            ([test, "tests/simion/pa_asset.py"], False, True),
            ([test, "tests/simion/helper.py"], False, True),
            ([test, "tests/simion/test_removed.py"], False, True),
            ([test, "tests/simion/unknown/new.py"], False, True),
        )
        selected = self.selections(REPO_ROOT, [dict(stage="simion_backend", paths=paths)
                                             for paths, _, _ in cases], owner_filter=True)
        for (paths, only, expanded), selection in zip(cases, selected, strict=True):
            with self.subTest(paths=paths):
                self.assertEqual(selection["OnlyTestModules"], only)
                self.assertEqual(selection["Expanded"], expanded)
                self.assertIn(test, selection["Modules"])

    def test_native_completion_selects_parser_and_actual_consumers(self) -> None:
        current = "src/msplatform/adapters/simion/native_completion.py"
        retired = "src/msplatform/analysis/native_completion.py"
        selected, recovery, old_selection = self.selections(REPO_ROOT, [
            dict(stage="simion_backend", paths=[current]),
            dict(stage="machine_contracts", paths=[current]),
            dict(stage="simion_backend", paths=[retired]),
        ], owner_filter=True)
        self.assertIsNotNone(selected)
        self.assertCountEqual(selected["Modules"], [
            "tests/simion/test_native_completion.py",
            "tests/components/multi_reflection_tof/analysis/test_mrtof_batch_flight.py",
        ])
        self.assertEqual(recovery["Modules"].count("tests/contracts/test_simion_tracing_units.py"), 1)
        self.assertIsNone(old_selection)

    def test_recorded_rf_owners_select_existing_domain_tests(self) -> None:
        prefix = "tests/components/rf_multipole_ion_optics/domain/"
        cases = (
            ("src/msplatform/applications/rf_series_comparison.py", "test_recorded_rf_analysis.py"),
            ("src/msplatform/results/rf_run_status.py", "test_recorded_run_status.py"),
            ("src/msplatform/inputs/rf_runtime.py", "test_retired_rf_author_selection.py"),
            ("src/msplatform/applications/resources/run_finite_3d_transport.ps1",
             "test_simion_runner_contract.py"),
        )
        requests = [dict(stage="rf_multipole_domain_tests", paths=[path]) for path, _ in cases]
        for (path, test), selected in zip(cases, self.selections(REPO_ROOT, requests), strict=True):
            with self.subTest(path=path):
                self.assertTrue((REPO_ROOT / path).is_file())
                self.assertIsNotNone(selected)
                self.assertIn(prefix + test, selected["Modules"])
                self.assertTrue(all((REPO_ROOT / module).is_file() for module in selected["Modules"]))
                self.assertEqual(len(selected["Modules"]), len(set(selected["Modules"])))

    def test_dual_cone_test_changes_select_owning_static_gate(self) -> None:
        paths = ["tests/components/dual_cone_tandem_quadrupole/" + name for name in (
            "test_gas_flow_contract.py", "test_project_contract.py", "test_simion_layer.py")]
        with tempfile.TemporaryDirectory(prefix="dual_cone_test_plan_") as directory:
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    request = Path(directory) / f"plan_{index}.json"
                    stages = selected_stages(REPO_ROOT, request, [path])
                    self.assertEqual(stages["dual_cone_tandem_quadrupole_static"]["command"]["script"],
                                     "tools/repository/dual_cone_verify.ps1")

    def test_standalone_lua_helper_selects_its_software_consumers(self) -> None:
        with tempfile.TemporaryDirectory(prefix="standalone_lua_plan_") as directory:
            request = Path(directory) / "plan.json"
            stages = selected_stages(REPO_ROOT, request, ["tests/test_support/standalone_lua.py"])

        def modules(stage):
            arguments = stage["command"]["arguments"]
            self.assertEqual(arguments[:2], ["-m", "tools.repository.gate_unittest"])
            return [module.removesuffix(".py").replace("/", ".") for module in arguments[2:]]

        machine = [module for name, stage in stages.items()
                   if name == "machine_contracts" or name.startswith("machine_contracts__tests_")
                   for module in modules(stage)]
        self.assertCountEqual(machine, [f"tests.contracts.test_{name}" for name in (
            "ip_mr_geometry", "joint_geometry_iob", "neutral_collision_iob",
            "rf_ip_tracing_iob", "rf_oa_geometry_iob", "static_world_iob")])
        self.assertCountEqual(modules(stages["rf_multipole_domain_tests"]), [
            f"tests.components.rf_multipole_ion_optics.domain.test_{name}"
            for name in ("simion_rf_drive_kernel", "simion_transport_callbacks")])
        self.assertEqual(stages["dual_cone_tandem_quadrupole_static"]["command"]["script"],
                         "tools/repository/dual_cone_verify.ps1")
        mr = stages["multi_reflection_tof_static"]["command"]
        self.assertEqual(mr["script"], "tools/repository/mr_verify.ps1")
        self.assertEqual(mr["parameters"]["Level"], "Core")
        self.assertEqual(mr["parameters"]["ChangedTestModules"], [
            "tests.components.multi_reflection_tof.analysis.test_mr_repository_gate",
            "tests.components.multi_reflection_tof.analysis.test_scientific_event_io"])
        for name in ("simion_dirichlet_native", "livelink_environment", "livelink_resource_stages_tests"):
            self.assertNotIn(name, stages)

    def test_simion_stage_adapters_select_their_moved_consumers(self) -> None:
        prefix = "src/msplatform/adapters/simion/"
        runtime = "src/msplatform/applications/resources/build_oatof_simion_runtime.ps1"
        completion = prefix + "rf_batch_completion.py"
        modules = {
            prefix + "field_worker.py": ["tests/contracts/test_simion_field_worker.py",
                                         "tests/contracts/test_store_field_worker.py",
                                         "tests/contracts/test_compensated_store_action.py",
                                         "tests/contracts/test_simion_field_action.py",
                                         "tests/contracts/test_simion_fields_execution.py"],
            prefix + "geometry_execution.py": ["tests/contracts/test_geometry_execution.py",
                                               "tests/contracts/test_joint_geometry_plan.py",
                                               "tests/contracts/test_platform_api.py"],
            runtime: [
                "tests/contracts/test_oa_two_zone_simion.py",
                "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_historical_simion_delivery.py"],
            completion: ["tests/contracts/test_simion_tracing_units.py"],
        }
        cases = [dict(stage="machine_contracts", paths=[path]) for path in modules]
        cases.append(dict(stage="rf_multipole_domain_tests", paths=[completion]))
        *machine, rf = self.selections(REPO_ROOT, cases)
        shared = [f"tests/contracts/test_{name}.py" for name in (
            "python_dependency_contract", "scientific_core_boundaries")]
        for (path, expected), selection in zip(modules.items(), machine, strict=True):
            with self.subTest(path=path):
                self.assertIsNotNone(selection)
                self.assertCountEqual(selection["Modules"], expected + shared)
                self.assertTrue(all((REPO_ROOT / module).is_file() for module in selection["Modules"]))

        self.assertCountEqual(rf["Modules"], [
            f"{RF}/domain/test_simion_batch_{kind}.py" for kind in ("completion", "continuation")])

        # The shipped PowerShell resource needs the named off-checkout smoke,
        # not discovery of the installation test module in machine contracts.
        with tempfile.TemporaryDirectory(prefix="simion_runtime_install_plan_") as directory:
            request = Path(directory) / "plan.json"
            stages = selected_stages(REPO_ROOT, request, [runtime])
        installation = stages["installed_distribution"]
        self.assertEqual(installation["command"]["arguments"], [
            "-m", "tools.repository.gate_unittest",
            "tests.contracts.test_installed_scientific_core.InstalledScientificCoreTests."
            "verify_single_wheel_smoke_outside_worktree"])
        self.assertIn("development_standards", installation["requires_stages"])

    def test_independent_oa_and_downstream_field_select_actual_readers_and_workers(self) -> None:
        oa_owner = "orthogonal_accelerator__single_reflection_tof_static"
        oa_tests = "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/"
        cases = (
            ("machine_contracts", "src/msplatform/results/oa_two_zone_products.py",
             {"tests/contracts/test_artifact_reader.py", "tests/contracts/test_installed_scientific_core.py"}),
            (oa_owner, "src/msplatform/applications/oa_three_zone_search.py",
             {oa_tests + "test_three_zone_ideal_theory.py"}),
            ("machine_contracts", "src/msplatform/adapters/simion/downstream_fields_worker.py",
             {"tests/contracts/test_simion_fields_execution.py", "tests/contracts/test_compensated_full_store.py"}),
            ("machine_contracts", "src/msplatform/applications/rf_fields.py",
             {"tests/contracts/test_simion_rf_fields.py"}),
        )
        requests = [dict(stage=stage, paths=[path]) for stage, path, _ in cases]
        for (_, path, expected), selection in zip(cases, self.selections(REPO_ROOT, requests), strict=True):
            with self.subTest(path=path):
                self.assertIsNotNone(selection)
                self.assertTrue(expected <= set(selection["Modules"]), selection)
                self.assertEqual(len(selection["Modules"]), len(set(selection["Modules"])))

    def test_static_field_and_pa_codecs_select_real_readers_and_source_freezers(self) -> None:
        cases = [
            dict(stage="simion_backend", paths=["src/msplatform/adapters/simion/standalone_pa_response_set.py"]),
            dict(stage="machine_contracts", paths=["src/msplatform/adapters/simion/scalar_pa_payload.py"]),
            dict(stage="multi_reflection_tof_static", paths=["src/msplatform/adapters/comsol/static_field_source.py"]),
            dict(stage="machine_contracts", paths=["src/msplatform/adapters/simion/scalar_binding_transport.py"]),
            dict(stage="multi_reflection_tof_static", paths=["src/msplatform/adapters/simion/scalar_binding_transport.py"]),
            dict(stage="machine_contracts", paths=["src/msplatform/results/field_solution_product.py"]),
            dict(stage="machine_contracts", paths=["src/msplatform/results/simion_trajectory.py"]),
        ]
        required = [
            {"tests/simion/test_standalone_pa_response_set.py"},
            {"tests/contracts/test_scalar_pa_payload.py", "tests/contracts/test_installed_scientific_core.py"},
            {MR + "/analysis/test_static_field_binding.py", MR + "/analysis/test_native_static_field_provider_runner.py"},
            {"tests/contracts/test_installed_scientific_core.py"},
            {MR + "/analysis/test_static_field_binding.py", MR + "/analysis/test_native_static_field_provider_runner.py",
             MR + "/analysis/test_two_prism_simion_trial.py"},
            {"tests/contracts/test_field_solution_product.py", "tests/contracts/test_comsol_world_scalar_managed.py",
             "tests/contracts/test_installed_scientific_core.py"},
            {"tests/contracts/test_simion_trajectory_analysis.py", "tests/contracts/test_simion_trajectory_comparison.py",
             "tests/contracts/test_installed_scientific_core.py"},
        ]
        for expected, selection in zip(required, self.selections(REPO_ROOT, cases), strict=True):
            self.assertIsNotNone(selection)
            self.assertTrue(expected <= set(selection["Modules"]))
            self.assertEqual(len(selection["Modules"]), len(set(selection["Modules"])))

    def test_public_step_writer_selects_optional_cad_but_not_vendor_stages(self) -> None:
        paths = (
            "src/msplatform/adapters/cadquery/step.py",
            "src/msplatform/applications/cad_execution.py",
            "src/msplatform/applications/cad_projection.py",
            "src/msplatform/compute/cad.py",
            "src/msplatform/analysis/peak_metrics.py",
        )
        with tempfile.TemporaryDirectory(prefix="cad_step_selection_") as temp:
            for index, path in enumerate(paths):
                with self.subTest(path=path):
                    request = Path(temp) / f"plan-{index}.json"
                    write_planned_request(REPO_ROOT, request, [path])
                    rows = {row["name"]: row
                            for row in json.loads(request.read_text(encoding="utf-8-sig"))["stages"]
                            if row["selected"]}
                    selected = {name: row["command"] for name, row in rows.items()}
                    self.assertNotIn("simion_dirichlet_native", selected)
                    if path == "src/msplatform/compute/cad.py":
                        arguments = common_stage(rows)["command"]["arguments"]
                        self.assertIn("tests/contracts/test_single_step_outlet.py", arguments)
                        self.assertIn("tests/contracts/test_cad_geometry_only_dispatch.py", arguments)
                    if "installed_distribution" in selected:
                        self.assertTrue(selected["installed_distribution"]["arguments"][-1].endswith(
                            ".verify_single_wheel_smoke_outside_worktree"))
                    if path == paths[-1]:
                        self.assertNotIn("cad_step_geometry", selected)
                    else:
                        self.assertEqual(selected["cad_step_geometry"]["arguments"], [
                            "-m", "tools.repository.gate_unittest", "tests.cad_step.test_geometry",
                            "tests.cad_step.test_simion_assembly_ideal_grids",
                        ])
    def test_support_file_matches_exact_path(self) -> None:
        script = (
            ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
            "$route=[pscustomobject]@{test_selection=[pscustomobject]@{"
            "roots=@('owner/tests/analysis/');support_paths=@('owner/tests/__init__.py')}}; "
            "$selection=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path "
            "-KnownTestRoots @('owner/tests/analysis/') "
            "-ChangedPaths @('owner/tests/__init__.py.other'); "
            "if ($null -ne $selection) { throw 'support file matched unrelated path' }"
        )
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_catalog_import_roots_preserve_and_restore_pythonpath(self) -> None:
        with tempfile.TemporaryDirectory(prefix="changed_import_environment_") as directory:
            root = Path(directory)
            (root / "src").mkdir()
            names = ("owner first", "owner second", "existing first", "existing second")
            for index, name in enumerate(names):
                path = root / name
                path.mkdir()
                (path / f"import_root_{index}.py").write_text(f"VALUE = {index}\n", encoding="utf-8")
                (path / "import_precedence.py").write_text(f"VALUE = {index}\n", encoding="utf-8")
            for inherited in (None, "", os.pathsep.join(str(root / name) for name in names[2:])):
                for include_roots in (False, True):
                    for exit_code in (0, 7):
                        with self.subTest(inherited=inherited, roots=include_roots, exit_code=exit_code):
                            paths = [str(root / "src")]
                            if include_roots:
                                paths.extend(str(root / name) for name in names[:2])
                            if inherited is not None:
                                paths.append(inherited)
                            expected = os.pathsep.join(paths)
                            probe = ["import os, sys", f"assert os.environ.get('PYTHONPATH') == {expected!r}"]
                            if include_roots:
                                probe.extend(["import import_root_0, import_root_1, import_precedence",
                                              "assert import_root_0.VALUE == 0 and import_root_1.VALUE == 1",
                                              "assert import_precedence.VALUE == 0"])
                            if inherited:
                                probe.extend(["import import_root_2, import_root_3",
                                              "assert import_root_2.VALUE == 2 and import_root_3.VALUE == 3"])
                            probe.extend(["print('IMPORT_ROOTS_OBSERVED')", f"sys.exit({exit_code})"])
                            initial = "$null" if inherited is None else powershell_literal(inherited)
                            initial_value = "[NullString]::Value" if inherited is None else "$initial"
                            roots_property = ("; python_path_roots=@('owner first','owner second')"
                                              if include_roots else "")
                            script = (
                                ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                                "$initial=" + initial + "; "
                                "[Environment]::SetEnvironmentVariable('PYTHONPATH'," + initial_value + ",'Process'); "
                                "$command=[pscustomobject]@{runner='python';arguments=@('-c'," +
                                powershell_literal("; ".join(probe)) + ")" + roots_property + "}; "
                                "$failed=$false; try { Invoke-GateCatalogCommand -Command $command "
                                "-RepoRoot " + powershell_literal(root) + " -PythonExe " +
                                powershell_literal(sys.executable) + " } catch { $failed=$true }; "
                                "if ($failed -ne " + ("$true" if exit_code else "$false") +
                                ") { throw 'Unexpected command result' }; "
                                "if ([Environment]::GetEnvironmentVariable('PYTHONPATH','Process') -cne $initial) "
                                "{ throw 'PYTHONPATH was not restored' }; "
                                "Write-Output 'PYTHONPATH_RESTORED'; exit 0"
                            )
                            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root,
                                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
                            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                            self.assertIn("IMPORT_ROOTS_OBSERVED", result.stdout)
                            self.assertIn("PYTHONPATH_RESTORED", result.stdout)

    def test_catalog_source_import_prefers_selected_checkout(self) -> None:
        with tempfile.TemporaryDirectory(prefix="gate_selected_checkout_") as directory:
            root = Path(directory)
            selected, foreign = root / "selected", root / "foreign"
            for checkout, value in ((selected, "selected"), (foreign, "foreign")):
                package = checkout / "src" / "gate_probe_package"
                package.mkdir(parents=True)
                (package / "__init__.py").write_text(f"VALUE = {value!r}\n", encoding="utf-8")
            probe = (
                "import gate_probe_package as package; from pathlib import Path; "
                f"assert package.VALUE == 'selected'; assert Path(package.__file__).resolve().is_relative_to({str(selected / 'src')!r}); "
                "print('SELECTED_SOURCE_ORIGIN')"
            )
            script = (
                ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                "[Environment]::SetEnvironmentVariable('PYTHONPATH'," + powershell_literal(foreign / "src") + ",'Process'); "
                "$command=[pscustomobject]@{runner='python';arguments=@('-c'," + powershell_literal(probe) + ")}; "
                "Invoke-GateCatalogCommand -Command $command -RepoRoot " + powershell_literal(selected) +
                " -PythonExe " + powershell_literal(sys.executable)
            )
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=root,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("SELECTED_SOURCE_ORIGIN", result.stdout)
            (selected / "probe.ps1").write_text(
                "param([string]$PythonExe)\n& $PythonExe -c " + powershell_literal(probe) + "\n",
                encoding="utf-8",
            )
            ps_script = (
                ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                "[Environment]::SetEnvironmentVariable('PYTHONPATH'," + powershell_literal(foreign / "src") + ",'Process'); "
                "$command=[pscustomobject]@{runner='powershell';script='probe.ps1';parameters=[pscustomobject]@{PythonExe=" +
                powershell_literal(sys.executable) + "}}; Invoke-GateCatalogCommand -Command $command -RepoRoot " +
                powershell_literal(selected) + " -PythonExe " + powershell_literal(sys.executable) + "; "
                "if ([Environment]::GetEnvironmentVariable('PYTHONPATH','Process') -cne " +
                powershell_literal(foreign / "src") + ") { throw 'PYTHONPATH was not restored' }"
            )
            ps_result = subprocess.run(["pwsh", "-NoProfile", "-Command", ps_script], cwd=root,
                                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                       env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            self.assertEqual(ps_result.returncode, 0, ps_result.stdout + ps_result.stderr)
            self.assertIn("SELECTED_SOURCE_ORIGIN", ps_result.stdout)
            for failure, action, expected_error in (
                ("native", "& $PythonExe -c 'import sys; sys.exit(7)'", "Gate catalog command failed with exit code 7."),
                ("throw", "throw 'STAGE_THROW_SENTINEL'", "STAGE_THROW_SENTINEL"),
            ):
                with self.subTest(powershell_failure=failure):
                    (selected / "probe.ps1").write_text(
                        "param([string]$PythonExe)\n& $PythonExe -c " + powershell_literal(probe) +
                        "\n" + action + "\n", encoding="utf-8",
                    )
                    failure_script = (
                        ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
                        "[Environment]::SetEnvironmentVariable('PYTHONPATH'," + powershell_literal(foreign / "src") + ",'Process'); "
                        "$command=[pscustomobject]@{runner='powershell';script='probe.ps1';parameters=[pscustomobject]@{PythonExe=" +
                        powershell_literal(sys.executable) + "}}; $caught=$null; try { Invoke-GateCatalogCommand -Command $command -RepoRoot " +
                        powershell_literal(selected) + " -PythonExe " + powershell_literal(sys.executable) +
                        " } catch { $caught=$_.Exception.Message }; if ($caught -cne " + powershell_literal(expected_error) +
                        ") { throw ('Wrong failure: ' + $caught) }; if ([Environment]::GetEnvironmentVariable('PYTHONPATH','Process') -cne " +
                        powershell_literal(foreign / "src") + ") { throw 'PYTHONPATH was not restored' }; Write-Output 'FAILURE_RESTORED'"
                    )
                    failed = subprocess.run(["pwsh", "-NoProfile", "-Command", failure_script], cwd=root,
                                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
                    self.assertEqual(failed.returncode, 0, failed.stdout + failed.stderr)
                    self.assertIn("SELECTED_SOURCE_ORIGIN", failed.stdout)
                    self.assertIn("FAILURE_RESTORED", failed.stdout)
            isolated = subprocess.run(
                [sys.executable, "-I", "-c", "import importlib.util; assert importlib.util.find_spec('gate_probe_package') is None"],
                cwd=selected, env=dict(os.environ, PYTHONPATH=str(selected / "src")),
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
            )
            self.assertEqual(isolated.returncode, 0, isolated.stdout + isolated.stderr)

    def test_exact_selection_retains_existing_discovery_imports_in_real_dispatch(self) -> None:
        with tempfile.TemporaryDirectory(prefix="changed_existing_imports_") as directory:
            root = Path(directory)
            modules = ["test_artifact_naming.py", "test_artifact_project.py",
                       "test_particle_state.py", "test_owner_contracts.py"]
            request = root / "request.json"
            write_planned_request(REPO_ROOT, request, ["tests/contracts/" + name for name in modules])
            log = root / "stage.log"
            environment = dict(os.environ, TEMP=directory, TMP=directory, PYTHONDONTWRITEBYTECODE="1")
            environment.pop("PYTHONPATH", None)
            environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = os.environ.get(
                "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH",
                str(REPO_ROOT.parent / "artifacts/common/host_resources.sqlite3"),
            )
            result = subprocess.run([
                "pwsh", "-NoProfile", "-File", str(REPO_ROOT / "tools/repository/verify.ps1"),
                "-InternalStage", "machine_contracts", "-InternalRequestPath", str(request),
                "-InternalLogPath", str(log),
            ], cwd=REPO_ROOT, env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
            output = result.stdout + result.stderr + log.read_text(encoding="utf-8")
            self.assertEqual(result.returncode, 0, output)
            executed_modules = {
                test_id.rsplit(".", 2)[0]
                for test_id in re.findall(r"TEST_DURATION_SECONDS=\S+ TEST=(\S+)", output)
            }
            self.assertEqual(executed_modules, {
                "tests.contracts." + Path(name).stem for name in modules
            })
            self.assertIn("GATE_STAGE=PASS NAME=machine_contracts", output)

    def campaign_leaf_fixture(self, root: Path) -> tuple[str, list[str], str]:
        """Tiny catalog fixture, real planner and SFI owner, inert prerequisites."""
        copy_workspace_path_support(REPO_ROOT, root)
        common = root / "tools/repository"
        common.mkdir(parents=True)
        for name in ("verify.ps1", "parallel_gate_support.ps1", "gate_catalog_support.ps1",
                     "require_powershell7.ps1", "gate_unittest.py"):
            copy_common_script(common, name)
        owner = "src/msplatform/components/single_reflection_oa_tof"
        project = root / owner
        for directory in ("config", "docs"):
            (project / directory).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO_ROOT / "tools/repository/oatof_verify.ps1",
                        common / "oatof_verify.ps1")
        (common / "verify_oa_geometry.ps1").write_text(
            "param($PythonExe)\n"
            "Add-Content -LiteralPath $env:LEAF_EVENTS -Value 'preflight' -Encoding utf8\n",
            encoding="utf-8")
        for source in ("src/msplatform/applications/oa_geometry_publication.py",
                       "src/msplatform/components/single_reflection_tof/reflectron_theory.py",
                       "src/msplatform/assembly/models/oa_tof/accelerator_reflectron.py",
                       "src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py"):
            path = root / source
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Inert theory prerequisite for owner transport only.\n", encoding="utf-8")
        for package in ("src/msplatform",
                        "src/msplatform/components", "src/msplatform/components/single_reflection_oa_tof",
                        "src/msplatform/components/single_reflection_tof", "src/msplatform/components/orthogonal_accelerator",
                        "src/msplatform/assembly", "src/msplatform/assembly/models", "src/msplatform/assembly/models/oa_tof"):
            directory = root / package
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "__init__.py").write_text("", encoding="utf-8")
        for relative in (
            "components/registry.py", "assembly/identity.py",
            "components/orthogonal_accelerator/registration.py",
            "components/single_reflection_tof/registration.py",
            "components/single_reflection_tof/provider.py",
            "components/single_reflection_tof/geometry.py",
            "components/single_reflection_tof/geometry_members.py",
            "contracts/__init__.py",
            "contracts/electrode_sources.py",
        ):
            target = root / "src/msplatform" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_ROOT / "src/msplatform" / relative, target)
        catalog = json.loads((REPO_ROOT / "tools/repository/gate_catalog.json").read_text(encoding="utf-8"))
        route = next(x for x in catalog["routes"] if x["stage"] == "orthogonal_accelerator__single_reflection_tof_static")
        for path in route["owner_input_roots"]:
            (root / path).mkdir(parents=True)
        peer = next(x for x in catalog["routes"] if x["stage"] == "machine_contracts")
        for item in (route, peer):
            item.pop("runtime_dependencies_path", None)
        peer["matches"] = [dict(exact="tests/contracts/test_cross_owner.py", reason="fixture_cross_owner_test")]
        catalog["routes"] = [route, peer]
        design = "src/msplatform/applications"
        dependency = next(x for x in route["test_selection"]["dependencies"]
                          if any(m.get("reason") == "named_oa_ideal_calculations_changed" for m in x["matches"]))
        modules = dependency["modules"]
        unrelated = "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_unrelated.py"
        (root / "tests/components/single_reflection_oa_tof_mass_analyzer/simion").mkdir(parents=True)
        (root / "tests/__init__.py").write_text("", encoding="utf-8")
        for relative in [*modules, unrelated, "tests/contracts/test_cross_owner.py"]:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("import os,unittest\nclass Probe(unittest.TestCase):\n"
                            " def test_probe(self): self.assertFalse(os.environ.get('LEAF_FAIL') == __name__, 'LEAF_FAILURE_PROPAGATED')\n", encoding="utf-8")
        leaf = design + "/oa_three_zone_search.py"
        second = design + "/second_leaf.py"
        (root / leaf).write_text("# Declared production leaf.\n", encoding="utf-8")
        (root / second).write_text("# Fixture-only second declared dependency.\n", encoding="utf-8")
        (project / "unmapped.py").write_text("# Unknown production change.\n", encoding="utf-8")
        (project / "docs/PROJECT.md").write_text("# Fixture docs\n", encoding="utf-8")
        route["matches"].append(dict(exact=second, reason="fixture_second_leaf"))
        route["test_selection"]["dependencies"].append(dict(
            matches=[dict(exact=second, reason="fixture_second_leaf")],
            modules=[unrelated], dependency_profile="locked"))
        (common / "gate_catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
        (common / "host_execution_lease.ps1").write_text(
            "function Get-HostResourceBudget {param($Role,$Stage) @{}}\n"
            "function Enter-HostResourceStage {param($Role,$Stage,$Budget) @{}}\n"
            "function Exit-HostResourceStage {param($Lease)}\n"
            "function Enter-HostExecutionLease {param($Role,$Stage) @{}}\n"
            "function Exit-HostExecutionLease {param($Lease)}\n", encoding="utf-8")
        (common / "verify_repository_hygiene.ps1").write_text("# Inert hygiene prerequisite.\n", encoding="utf-8")
        (common / "verify_documentation.ps1").write_text("param($PythonExe,$StructureOnly,[string[]]$ChangedPath)\n", encoding="utf-8")
        for name in ("verify_repository_text_bytes", "verify_development_standards"):
            (common / (name + ".py")).write_text("# Inert global prerequisite.\n", encoding="utf-8")
        (root / "ruff").mkdir()
        (root / "ruff/__init__.py").write_text("", encoding="utf-8")
        (root / "ruff/__main__.py").write_text("# Inert lint prerequisite.\n", encoding="utf-8")
        return leaf, modules, second

    def test_campaign_leaf_subset_complete_union_and_fallbacks_use_real_planner(self) -> None:
        with tempfile.TemporaryDirectory(prefix="campaign_leaf_plan_") as directory:
            root = Path(directory)
            leaf, modules, second = self.campaign_leaf_fixture(root)
            owner = "src/msplatform/components/single_reflection_oa_tof"
            requests = [dict(name="leaf", paths=[leaf]),
                        dict(name="docs_and_test", paths=[leaf, owner + "/docs/PROJECT.md", modules[0]]),
                        dict(name="pure_test", paths=[modules[0]]),
                        dict(name="cross_owner", paths=[leaf, "tests/contracts/test_cross_owner.py"]),
                        dict(name="mapped_union", paths=[leaf, second]),
                        dict(name="complete_test_union", paths=[leaf, "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_unrelated.py"]),
                        dict(name="unknown", paths=["src/msplatform/components/single_reflection_oa_tof/unmapped.py"]),
                        dict(name="mixed_unknown", paths=[leaf, "src/msplatform/components/single_reflection_oa_tof/unmapped.py"]),
                        dict(name="deleted", paths=[leaf]), dict(name="owner", scope="Owner"),
                        dict(name="repository", scope="Repository")]
            (root / "probes.json").write_text(json.dumps(requests), encoding="utf-8")
            script = root / "plan_matrix.ps1"
            script.write_text(r"""param($Root,$Python)
$ErrorActionPreference='Stop';$reports=@{}
foreach($probe in (Get-Content (Join-Path $Root 'probes.json') -Raw|ConvertFrom-Json)){
 $plan=Join-Path $Root ($probe.name+'.json');$source=Join-Path $Root 'src/msplatform/applications/oa_three_zone_search.py'
 if($probe.name-eq'deleted'){Remove-Item -LiteralPath $source}
 try{
  if($probe.name-eq'owner'){& (Join-Path $Root 'tools/repository/verify.ps1') -Scope Owner -Owner orthogonal_accelerator__single_reflection_tof -PythonExe $Python -PlanOnly -PlanPath $plan|Out-Null}
  elseif($probe.name-eq'repository'){& (Join-Path $Root 'tools/repository/verify.ps1') -Scope Repository -PythonExe $Python -PlanOnly -PlanPath $plan|Out-Null}
  else{& (Join-Path $Root 'tools/repository/verify.ps1') -ChangedPath @($probe.paths) -PythonExe $Python -PlanOnly -PlanPath $plan|Out-Null}
  $reports[$probe.name]=Get-Content -LiteralPath $plan -Raw|ConvertFrom-Json -Depth 100
 }finally{if($probe.name-eq'deleted'){'# Restored fixture leaf'|Set-Content -LiteralPath $source}}
}
$reports|ConvertTo-Json -Depth 100|Set-Content -LiteralPath (Join-Path $Root 'plans.json') -Encoding utf8
""", encoding="utf-8")
            outcome = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(root), sys.executable],
                                     cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
            plans = json.loads((root / "plans.json").read_text(encoding="utf-8-sig"))
            stage = "orthogonal_accelerator__single_reflection_tof_static"
            expected = {x[:-3].replace("/", ".") for x in modules}
            for name in ("leaf", "docs_and_test", "cross_owner"):
                selected = [x for x in plans[name]["stages"] if x["name"].startswith(stage)]
                self.assertEqual(len(selected), 1, name)
                self.assertEqual(selected[0]["command"]["runner"], "powershell")
                self.assertEqual(set(selected[0]["command"]["parameters"]["SelectedTestModules"]), expected)
                self.assertNotIn("PreflightValidated", selected[0]["command"]["parameters"])
            pure = next(x for x in plans["pure_test"]["stages"] if x["name"] == stage)
            self.assertEqual(pure["command"]["runner"], "python")
            for name in ("mapped_union", "complete_test_union", "unknown", "mixed_unknown", "deleted", "owner", "repository"):
                selected = [x for x in plans[name]["stages"] if x["name"].startswith(stage)]
                parent = next(x for x in selected if x["name"] == stage)
                self.assertTrue(parent["command"]["parameters"]["PreflightOnly"], name)
                shards = [x for x in selected if x["name"] != stage]
                self.assertEqual(len(shards), min(len(expected) + 1, 4), name)
                actual = [m for x in shards for m in x["command"]["parameters"]["SelectedTestModules"]]
                self.assertEqual(len(actual), len(set(actual)), name)
                self.assertEqual(set(actual), expected | {"tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_unrelated"}, name)
            self.assertTrue(any(x["name"] == "machine_contracts" for x in plans["cross_owner"]["stages"]))

    def test_campaign_leaf_real_owner_runs_preflight_and_propagates_selected_failure(self) -> None:
        with tempfile.TemporaryDirectory(prefix="campaign_leaf_dispatch_") as directory:
            root = Path(directory)
            leaf, modules, _ = self.campaign_leaf_fixture(root)
            for relative in (
                "src/msplatform/contracts/particle_physics.py",
                "src/msplatform/contracts/expected_values.py",
                "src/msplatform/physics/data/reference.json",
                "src/msplatform/physics/data/electron.json",
                "src/msplatform/components/orthogonal_accelerator/accelerator_time_focus.py",
                "src/msplatform/components/orthogonal_accelerator/two_zone_geometry.py",
                "src/msplatform/components/single_reflection_tof/reflectron_theory.py",
                "src/msplatform/assembly/models/oa_tof/accelerator_reflectron.py",
                "src/msplatform/components/single_reflection_oa_tof/config/validation/accelerator_grid_aligned_strict_focus.json",
                "src/msplatform/components/single_reflection_oa_tof/config/validation/oatof_longitudinal_coupled_reference.json",
                "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oatof_longitudinal_theory.py",
            ):
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO_ROOT / relative, target)
            for failed in (False, True):
                environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LEAF_EVENTS=str(root / (str(failed)+".events")))
                environment.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
                environment.pop("PYTHONPATH", None)
                environment["LEAF_FAIL"] = modules[0][:-3].replace("/", ".") if failed else ""
                command = ["pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify.ps1"), "-ChangedPath", leaf,
                           "-PythonExe", sys.executable, "-MaxConcurrency", "2", "-SummaryPath", str(root / (str(failed)+".json"))]
                outcome = subprocess.run(command, cwd=root, env=environment, capture_output=True,
                                         text=True, encoding="utf-8", errors="replace", timeout=90)
                self.assertEqual(outcome.returncode != 0, failed, outcome.stdout + outcome.stderr)
                events = Path(environment["LEAF_EVENTS"])
                self.assertTrue(events.is_file(), outcome.stdout + outcome.stderr)
                self.assertEqual(events.read_text(encoding="utf-8-sig").splitlines(), ["preflight"])
                summary = json.loads((root / (str(failed)+".json")).read_text(encoding="utf-8-sig"))
                stages = [x for x in summary["stages"] if x["selected"]
                          and x["name"] == "orthogonal_accelerator__single_reflection_tof_static"]
                self.assertEqual(len(stages), 1)
                self.assertEqual(stages[0]["status"], "FAIL" if failed else "PASS")
                self.assertEqual(len(stages[0]["test_durations"]), len(modules))
                if failed:
                    self.assertIn("LEAF_FAILURE_PROPAGATED", outcome.stdout + outcome.stderr)
                    self.assertIn("TEST_FAILURE_IMMEDIATE=", outcome.stdout + outcome.stderr)

    def test_owner_plan_includes_canonical_source_test_roots_and_prefix_matches(self) -> None:
        cases = {
            "orthogonal_accelerator": {
                "src/msplatform/components/orthogonal_accelerator/provider.py",
                "tests/components/orthogonal_accelerator/analysis/test_component_focus_workflow.py",
            },
        }
        for owner, expected in cases.items():
            with self.subTest(owner=owner):
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-File", str(REPO_ROOT / "tools/repository/verify.ps1"),
                     "-Scope", "Owner", "-Owner", owner, "-PlanOnly", "-PythonExe", sys.executable],
                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                inputs = next(line for line in result.stdout.splitlines() if line.startswith("CHANGED_GATE_INPUTS="))
                selected = set(inputs.split(" PATHS=", 1)[1].split(","))
                self.assertTrue(expected <= selected, sorted(expected - selected))

    def copy_checkout(self, root: Path) -> None:
        # These explicit-path dispatch fixtures need the live source, including
        # new tests and deletions. Never bring a Git database into the fixture.
        paths = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
             "src/msplatform", "tests", "tools/repository", "pyproject.toml", "requirements*-lock.txt"],
            cwd=REPO_ROOT, timeout=30)
        for relative in paths.decode("utf-8").split("\0")[:-1]:
            source = REPO_ROOT / relative
            if source.is_file():
                self.assertEqual(source.resolve(), source.absolute())
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)

    def test_expanded_and_full_scope_use_namespace_modules_in_real_dispatch(self) -> None:
        with tempfile.TemporaryDirectory(prefix="changed_dispatch_checkout_") as workspace, \
                tempfile.TemporaryDirectory(prefix="changed_dispatch_logs_") as logs:
            root = Path(workspace) / "checkout"
            self.copy_checkout(root)
            fixture_root = "tools/repository/selection_fixture/"
            known = root / fixture_root / "test_known.py"
            unknown = root / fixture_root / "new_area/test_failure.py"
            unknown.parent.mkdir(parents=True)
            (known.parent / "selection_import_probe.py").write_text("VALUE = 17\n", encoding="utf-8")
            known.write_text("import unittest\nfrom selection_import_probe import VALUE\n"
                             "class Known(unittest.TestCase):\n"
                             "    def test_pass(self): self.assertEqual(VALUE, 17)\n", encoding="utf-8")
            unknown.write_text("import unittest\nfrom selection_import_probe import VALUE\n"
                               "class Remaining(unittest.TestCase):\n"
                               "    def test_failure(self): self.fail('NAMESPACE_TEST_EXECUTED')\n",
                               encoding="utf-8")
            catalog_path = root / "tools/repository/gate_catalog.json"
            catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
            owner = next(row for row in catalog["routes"] if row["stage"] == "machine_contracts")
            owner["matches"] = [dict(prefix=fixture_root, reason="fixture_selection_changed")]
            owner["test_selection"] = {"roots": [fixture_root]}
            # This tiny fixture dispatches one owner stage, not repository shards.
            owner.pop("repository_gate_partition", None)
            catalog_path.write_text(json.dumps(catalog), encoding="utf-8", newline="\n")
            environment = dict(os.environ, TEMP=logs, TMP=logs, PYTHONDONTWRITEBYTECODE="1")
            environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = os.environ.get(
                "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH",
                str(REPO_ROOT.parent / "artifacts/common/host_resources.sqlite3"),
            )
            for index, changed in enumerate((fixture_root + "new_area/helper.py",
                                             fixture_root + "new_area/test_deleted.py", None)):
                with self.subTest(changed=changed):
                    request = Path(logs) / f"request_{index}.json"
                    write_planned_request(root, request, [changed] if changed else None)
                    log = Path(logs) / f"stage_{index}.log"
                    result = subprocess.run([
                        "pwsh", "-NoProfile", "-File", str(root / "tools/repository/verify.ps1"),
                        "-InternalStage", "machine_contracts", "-InternalRequestPath", str(request),
                        "-InternalLogPath", str(log),
                    ], cwd=root, env=environment, capture_output=True, text=True,
                        encoding="utf-8", errors="replace", timeout=180)
                    output = result.stdout + result.stderr + (log.read_text(encoding="utf-8") if log.is_file() else "")
                    self.assertNotEqual(result.returncode, 0, output)
                    self.assertIn("NAMESPACE_TEST_EXECUTED", output)
                    self.assertIn("Ran 2 tests", output)

    def test_changed_mr_rf_modules_reach_owner_and_propagate_failure(self) -> None:
        cases = (
            dict(stage="multi_reflection_tof_static", paths=[f"{MR}/analysis/test_simion_event_analysis.py"]),
            dict(stage="rf_multipole_quadrupole_static", paths=[f"{RF}/analysis/test_mass_filter_l1.py"]),
        )
        for case, selected in zip(cases, self.selections(REPO_ROOT, list(cases), owner_filter=True), strict=True):
            self.assertTrue(selected["OnlyTestModules"], case)
            self.assertEqual(selected["Modules"], case["paths"])
        # Actual new leaves and failed assertions still go through both real owners.
        with tempfile.TemporaryDirectory(prefix="changed_test_checkout_") as workspace, \
                tempfile.TemporaryDirectory(prefix="changed_test_logs_") as logs:
            root = Path(workspace) / "checkout"
            self.copy_checkout(root)
            environment = dict(os.environ, TEMP=logs, TMP=logs, PYTHONDONTWRITEBYTECODE="1")
            environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = os.environ.get(
                "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH",
                str(REPO_ROOT.parent / "artifacts/common/host_resources.sqlite3"),
            )
            # Check both actual project gates still consume and propagate a new test.
            for index, (prefix, stage) in enumerate((
                (MR, "multi_reflection_tof_static"),
                (RF, "rf_multipole_quadrupole_static"),
            )):
                if prefix == MR:
                    # This test exercises the changed-module wiring, not the
                    # unrelated scientific Core suite, which its owner gate runs.
                    # Retain the real owner's exact Core names and assert that
                    # the selected module is merged without duplicate execution.
                    for core in ("test_drift_phase_contract", "test_prism_analytic"):
                        (root / prefix / "analysis" / f"{core}.py").write_text(
                            "import unittest\nclass CoreProbe(unittest.TestCase):\n"
                            "    def test_core(self): self.assertTrue(True)\n", encoding="utf-8")
                relative = f"{prefix}/analysis/test_changed_gate_probe.py"
                (root / relative).write_text(
                    "import os, unittest\nclass Probe(unittest.TestCase):\n"
                    "    def test_failure(self):\n"
                    "        self.assertEqual(os.environ['MR_RF_OWNER_PROBE_FAIL'], '0', 'REAL_OWNER_PROBE')\n",
                    encoding="utf-8")
                changed_paths = [relative]
                if prefix == MR:
                    second = f"{prefix}/analysis/test_mixed_gate_second.py"
                    (root / second).write_text(
                        "import unittest\nclass SecondProbe(unittest.TestCase):\n"
                        "    def test_second(self): self.assertTrue(True)\n", encoding="utf-8")
                    unknown_source = "src/msplatform/components/multi_reflection_tof/unknown_gate_fixture.py"
                    (root / unknown_source).write_text("# Unmapped production authority.\n", encoding="utf-8")
                    # An explicitly changed Core module must still run once.
                    changed_paths += [second, f"{prefix}/analysis/test_prism_analytic.py",
                                      unknown_source, "src/msplatform/components/multi_reflection_tof/docs/PROJECT.md"]
                # Use the same frozen source plan for both MR outcomes.
                request = Path(logs) / f"real_{index}.json"
                write_planned_request(root, request, changed_paths)
                for fails in ((True, False) if prefix == MR else (True,)):
                    with self.subTest(actual_owner=prefix, mixed=prefix == MR, fails=fails):
                        log = Path(logs) / f"real_{index}_{fails}.log"
                        # pwsh initializes ProgramFiles at startup; isolate the
                        # optional installed-Lua discovery inside that process.
                        command = ("$env:ProgramFiles=" + powershell_literal(Path(logs) / "no_installed_lua") +
                                   "; & " + powershell_literal(root / "tools/repository/verify.ps1") +
                                   " -InternalStage " + powershell_literal(stage) +
                                   " -InternalRequestPath " + powershell_literal(request) +
                                   " -InternalLogPath " + powershell_literal(log))
                        result = subprocess.run([
                            "pwsh", "-NoProfile", "-Command", command,
                        ], cwd=root, env=dict(environment, MR_RF_OWNER_PROBE_FAIL=str(int(fails))),
                            capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=300)
                        output = result.stdout + result.stderr + (log.read_text(encoding="utf-8") if log.is_file() else "")
                        self.assertEqual(result.returncode != 0, fails, output)
                        if fails:
                            self.assertIn("REAL_OWNER_PROBE", output)
                        if prefix == MR:
                            module_line = next(line for line in output.splitlines() if "PROJECT_TEST_MODULES=" in line)
                            modules = module_line.split("PROJECT_TEST_MODULES=", 1)[1].strip().split(",")
                            self.assertEqual(len(modules), 4, module_line)
                            self.assertEqual(len(modules), len(set(modules)), module_line)
                            for name in ("test_changed_gate_probe", "test_mixed_gate_second",
                                         "test_drift_phase_contract", "test_prism_analytic"):
                                self.assertEqual(sum(module.endswith("." + name) for module in modules), 1, module_line)
                            self.assertIn("Ran 4 tests", output)

    def test_scalar_adapter_and_freezers_augment_core_with_actual_consumers(self) -> None:
        stage = "multi_reflection_tof_static"
        adapter = "src/msplatform/adapters/simion/resources/scalar_field_adapter.lua"
        lookup = "src/msplatform/adapters/simion/resources.py"
        prepared = "src/msplatform/analysis/recorded_joint_trial.py"
        provider = "src/msplatform/applications/resources/run_native_static_field_provider.ps1"
        consumers = [MR + "/analysis/" + name + ".py" for name in (
            "test_static_field_binding", "test_native_memory_consumer_crop",
            "test_recorded_joint_trial", "test_native_static_field_provider_runner")]
        corridor = [MR + "/analysis/test_native_corridor_" + name + ".py" for name in
                    ("plan", "freeze", "qualification_runner", "response_bank")]
        cases = [
            dict(stage=stage, paths=[adapter], modules=consumers),
            dict(stage=stage, paths=[lookup], modules=consumers + corridor),
            dict(stage=stage, paths=[prepared], modules=[consumers[2]]),
            dict(stage=stage, paths=[provider], modules=[consumers[3]]),
            dict(stage=stage, paths=["src/msplatform/adapters/simion/native_corridor_plan.py"], modules=corridor),
            dict(stage=stage, paths=[adapter, lookup, prepared, provider, consumers[1]], modules=consumers + corridor),
        ]
        for case, selected in zip(cases, self.selections(REPO_ROOT, cases), strict=True):
            with self.subTest(paths=case["paths"]):
                self.assertIsNotNone(selected)
                self.assertCountEqual(selected["Modules"], case["modules"])
                self.assertEqual(len(selected["Modules"]), len(set(selected["Modules"])))
                self.assertFalse(selected["CompleteOwner"])
                self.assertFalse(selected["OnlyTestModules"])

    def test_mr_reference_and_analysis_contracts_select_actual_consumers(self) -> None:
        direct = [MR + "/analysis/" + name + ".py" for name in (
            "test_ip_prism_distance_study", "test_ip_prism_aperture_diagnostics",
            "test_joint_flight_preparation", "test_prepare_accelerator_interface",
            "test_recorded_joint_trial")]
        controller_consumers = [MR + "/analysis/" + name + ".py" for name in (
            "test_dual_stripe_l0_math", "test_fixed_grid_mirror_stripe_handoff",
            "test_mirror_l0_l1_runner", "test_prism_runner_contract_matrix",
            "test_mr_transport_physics")]
        paths = ["src/msplatform/results/mr_reference.py",
                 "src/msplatform/applications/mr_interface_proposal.py",
                 "src/msplatform/analysis/mr_field_audit.py"]
        for path, selected in zip(paths, self.selections(REPO_ROOT,
                [dict(stage="multi_reflection_tof_static", paths=[path]) for path in paths]), strict=True):
            with self.subTest(path=path):
                expected = direct + (controller_consumers if path.endswith("execution_contract.py") else [])
                if path.endswith("mr_reference.py"):
                    expected += [MR + "/analysis/" + name + ".py" for name in (
                        "test_corridor_field_provider", "test_native_static_field_provider",
                        "test_mr_workpoint_assessment", "test_downstream_workpoint_iteration_runner")]
                self.assertCountEqual(selected["Modules"], expected)
                self.assertEqual(len(selected["Modules"]), len(set(selected["Modules"])))



    def test_neutral_ip_geometry_and_schedule_select_real_consumers(self) -> None:
        expected = {
            'tests/contracts/test_neutral_ip_primitives.py',
            'tests/contracts/test_neutral_ip_schedule.py',
            'tests/contracts/test_neutral_ip_schedule_span.py',
            'tests/contracts/test_neutral_ip_schedule_managed.py',
            'tests/contracts/test_neutral_multi_ip_schedule.py',
            'tests/contracts/test_neutral_multi_ip_managed.py',
        }
        paths = [
            'src/msplatform/adapters/simion/assembly_geometry.py',
            'src/msplatform/applications/linear_scalar_fields.py',
            'src/msplatform/adapters/simion/model_execution.py',
            'src/msplatform/adapters/simion/native_plans.py',
            'src/msplatform/adapters/simion/resources/build_model_iob.lua',
            'src/msplatform/adapters/simion/resources/native_drive.lua',
            'src/msplatform/components/ion_processor/timing.py',
            'tests/contracts/test_support/ip_mr_current_requests.json',
            'tests/contracts/test_support/ip_mr_requests.py',
            'tests/contracts/test_support/generic_scalar_owner_harness.py',
            'tests/contracts/test_neutral_ip_schedule_managed.py',
        ]
        selections = self.selections(REPO_ROOT, [dict(stage='machine_contracts', paths=[path]) for path in paths])
        for path, selected in zip(paths, selections, strict=True):
            with self.subTest(path=path):
                self.assertTrue(expected <= set(selected['Modules']))
                self.assertEqual(len(selected['Modules']), len(set(selected['Modules'])))
        unrelated = self.selections(REPO_ROOT, [dict(stage='machine_contracts', paths=['src/msplatform/analysis/peak_metrics.py'])])[0]
        self.assertFalse(expected & set(unrelated['Modules']))

    def test_contact_geometry_and_drives_select_actual_consumer(self) -> None:
        consumer = 'tests/contracts/test_cad_contact_geometry.py'
        paths = ['src/msplatform/components/cad_geometry.py',
                 'src/msplatform/adapters/cadquery/step.py',
                 'src/msplatform/adapters/cadquery/geometry.py',
                 'src/msplatform/adapters/simion/assembly_geometry.py',
                 'src/msplatform/applications/linear_scalar_fields.py',
                 'src/msplatform/adapters/simion/prepared_model.py',
                 'src/msplatform/applications/neutral_sampled_fields.py',
                 'src/msplatform/analysis/peak_metrics.py']
        selected = self.selections(REPO_ROOT, [dict(stage='machine_contracts', paths=[path]) for path in paths])
        for row in selected[:-1]:
            self.assertIn(consumer, row['Modules'])
        self.assertNotIn(consumer, selected[-1]['Modules'])
        self.assertTrue({'tests/contracts/test_step_export.py',
                         'tests/contracts/test_ip_step_projection.py',
                         'tests/contracts/test_mr_step_projection.py',
                         'tests/contracts/test_generic_scalar_managed.py',
                         'tests/contracts/test_generic_scalar_tracing_recovery.py'} <= set(selected[0]['Modules']))
        self.assertIn('tests/contracts/test_generic_scalar_tracing_recovery.py', selected[-2]['Modules'])
        electrode, unrelated = self.selections(REPO_ROOT, [
            dict(stage='machine_contracts', paths=['src/msplatform/contracts/electrode_sources.py']),
            dict(stage='machine_contracts', paths=['src/msplatform/analysis/peak_metrics.py']),
        ])
        consumers = {'tests/contracts/test_electrode_sources.py', 'tests/contracts/test_split_tof_simion.py'}
        self.assertTrue(consumers <= set(electrode['Modules']))
        self.assertFalse(consumers & set(unrelated['Modules']))

    def test_neutral_polygon_and_inert_grouping_select_actual_consumers(self) -> None:
        paths = [
            'src/msplatform/adapters/simion/mr_geometry.py',
            'src/msplatform/components/shape_query.py',
            'tests/contracts/test_support/generic_scalar_owner_harness.py',
        ]
        selected = self.selections(REPO_ROOT, [dict(stage='machine_contracts', paths=[path]) for path in paths])
        for row in selected[:2]:
            self.assertIn('tests/contracts/test_neutral_mr_primitives.py', row['Modules'])
        self.assertTrue({
            'tests/contracts/test_inert_tracing_grouping.py',
            'tests/contracts/test_neutral_ip_schedule_managed.py',
            'tests/contracts/test_generic_scalar_tracing_recovery.py',
        } <= set(selected[2]['Modules']))

    def test_rf_ip_consumer_and_birth_admission_select_actual_consumers(self) -> None:
        source = 'src/msplatform/applications/native_tracing.py'
        backend = 'src/msplatform/adapters/simion/tracing_execution.py'
        public = 'tests/contracts/test_public_rf_ip_input.py'
        selected = self.selections(REPO_ROOT, [
            dict(stage='machine_contracts', paths=[source]),
            dict(stage='machine_contracts', paths=[backend]),
            dict(stage='machine_contracts', paths=[public])])
        self.assertTrue({'tests/contracts/test_simion_birth_admission.py',
                         'tests/contracts/test_public_rf_ip_input.py',
                         'tests/contracts/test_public_rf_ip_store.py',
                         'tests/contracts/test_installed_scientific_core.py'} <= set(selected[0]['Modules']))
        self.assertIn('tests/contracts/test_simion_tracing_execution.py', selected[1]['Modules'])
        self.assertEqual(selected[2]['Modules'], [public])
        with tempfile.TemporaryDirectory() as directory:
            request = Path(directory) / 'plan.json'
            write_planned_request(REPO_ROOT, request, ['src/msplatform/workflows/multipole_ip/continuous.py'])
            stages = json.loads(request.read_text(encoding='utf-8-sig'))['stages']
            shards = [row for row in stages if row['selected'] and row['name'].startswith('machine_contracts__tests_')]
            self.assertTrue(shards)
            modules = [argument for row in shards for argument in row['command']['arguments']
                       if argument.startswith('tests.contracts.')]
            expected = {path.relative_to(REPO_ROOT).with_suffix('').as_posix().replace('/', '.')
                        for path in (REPO_ROOT / 'tests/contracts').rglob('test_*.py')}
            self.assertCountEqual(modules, expected)
            installation = next(row for row in stages if row["name"] == "installed_distribution")
            self.assertTrue(installation["command"]["arguments"][-1].endswith(".verify_single_wheel_smoke_outside_worktree"))

    def test_scalar_support_changes_select_actual_consumers(self) -> None:
        paths = ['src/msplatform/components/shape_query.py',
                 'src/msplatform/io/cartesian_scalar_fill.py',
                 'src/msplatform/assembly/scalar_interiors.py',
                 'src/msplatform/adapters/comsol/assembly_field_export.py',
                 'src/msplatform/adapters/comsol/matlab/sample_scalar_grid_blocks.m',
                 'src/msplatform/adapters/comsol/matlab/export_assembly_world_scalar_field.m']
        cases = [dict(stage='machine_contracts', paths=[path]) for path in paths]
        cases.extend([
            dict(stage='instrument_assembly', paths=['src/msplatform/adapters/simion/oa_compiler.py']),
            dict(stage='multi_reflection_tof_static', paths=[paths[0]]),
        ])
        *selected, oa, mr = self.selections(REPO_ROOT, cases, owner_filter=True)
        fill = {'tests/contracts/test_assembly_scalar_fill.py', 'tests/contracts/test_cartesian_scalar_fill.py',
                'tests/contracts/test_assembly_scalar_owner_fill.py',
                'tests/contracts/test_prepared_scalar_support.py',
                'tests/contracts/test_offline_scalar_managed.py'}
        self.assertTrue((fill | {'tests/contracts/test_shape_query.py', 'tests/contracts/test_oa_geometry_compiler.py',
                                 'tests/contracts/test_installed_scientific_core.py'}) <= set(selected[0]['Modules']))
        for row in selected[1:3]:
            self.assertTrue((fill | {'tests/contracts/test_comsol_derived_hdf5_managed.py',
                                     'tests/contracts/test_installed_scientific_core.py'}) <= set(row['Modules']))
        for row in selected[3:]:
            self.assertTrue({'tests/contracts/test_comsol_world_scalar_contract.py',
                             'tests/contracts/test_comsol_world_scalar_managed.py',
                             'tests/contracts/test_comsol_scalar_multigrid.py',
                             'tests/contracts/test_comsol_multigrid_managed.py',
                             'tests/contracts/test_assembly_scalar_owner_fill.py',
                             'tests/contracts/test_installed_scientific_core.py'} <= set(row['Modules']))
        self.assertTrue({'tests/contracts/test_python_dependency_contract.py',
                         'tests/contracts/test_scientific_core_boundaries.py'} <= set(selected[2]['Modules']))
        self.assertIn('tests/assembly/rf_oa_compiler/test_rf_oa_compiler.py', oa['Modules'])
        self.assertCountEqual(mr['Modules'], [
            MR + '/analysis/test_mr_compiler.py',
            MR + '/analysis/test_two_prism_simion_trial.py',
            MR + '/analysis/test_loss_acceptance_diagnostics.py',
            MR + '/analysis/test_recorded_joint_diagnostics.py',
        ])

    def test_sampled_field_fixture_selects_its_installed_and_inert_consumers(self) -> None:
        transport = 'tests/contracts/test_ip_mr_inert_transport.py'
        cases = [dict(stage='machine_contracts', paths=[path]) for path in (
            'tests/contracts/test_support/ip_mr_sampled_field_fixture.py',
            'src/msplatform/applications/ip_mr_fields.py',
            'src/msplatform/adapters/simion/native_io.py', transport)]
        selected = self.selections(REPO_ROOT, cases)
        with tempfile.TemporaryDirectory() as directory:
            stages = selected_stages(REPO_ROOT, Path(directory) / 'plan.json',
                                     ['tests/contracts/test_support/ip_mr_inert_prefix.lua'])
        self.assertFalse(any(stage.startswith(('instrument_assembly', 'orthogonal_accelerator', 'rf_multipole'))
                             for stage in stages))
        arguments = common_stage(stages)['command']['arguments']
        self.assertEqual({arg for arg in arguments if arg.endswith('.py')}, {f'tests/contracts/test_{name}.py' for name in (
            'ip_mr_tracing_program', 'neutral_ip_schedule', 'neutral_multi_ip_schedule',
            'neutral_hs1_canonical', 'installed_scientific_core')})
        self.assertTrue({transport, 'tests/contracts/test_ip_mr_fixture_mask.py',
                         'tests/contracts/test_ip_mr_sampled_field_execution.py',
                         'tests/contracts/test_ip_mr_tracing_producer_admission.py',
                         'tests/contracts/test_installed_scientific_core.py'} <= set(selected[0]['Modules']))
        self.assertFalse(selected[0]['CompleteOwner'])
        for row in selected[1:3]:
            self.assertIn(transport, row['Modules'])
        self.assertEqual(selected[3]['Modules'], [transport])

    def test_shared_geometry_changes_select_cad_and_comsol_consumers(self) -> None:
        paths = ["src/msplatform/components/geometry_members.py",
                 "src/msplatform/assembly/resolve_assembly.py",
                 "src/msplatform/adapters/comsol/assembly_geometry.py",
                 "src/msplatform/adapters/comsol/geometry_execution.py",
                 "src/msplatform/applications/comsol_tracing.py",
                 "src/msplatform/adapters/comsol/ip_prism.py",
                 "src/msplatform/components/ion_processor/convex_geometry.py",
                 "src/msplatform/adapters/comsol/matlab/assembly_geometry_stage.m"]
        selected = self.selections(REPO_ROOT, [dict(stage="machine_contracts", paths=[path]) for path in paths])
        for path, row in zip(paths, selected, strict=True):
            with self.subTest(path=path):
                self.assertTrue({"tests/contracts/test_comsol_assembly_geometry.py",
                                 "tests/contracts/test_comsol_assembly_geometry_execution.py",
                                 "tests/contracts/test_ip_comsol_projection.py",
                                 "tests/contracts/test_installed_scientific_core.py"} <= set(row["Modules"]))
        self.assertTrue({"tests/contracts/test_geometry_members.py", "tests/contracts/test_step_export.py",
                         "tests/contracts/test_ip_step_projection.py", "tests/contracts/test_mr_step_projection.py",
                         "tests/contracts/test_step_probe_culling.py",
                         "tests/contracts/test_step_probe_culling_kernel.py"} <= set(selected[0]["Modules"]))
        self.assertTrue(set(selected[0]["Modules"]) <= set(selected[1]["Modules"]))
        app = selected[paths.index("src/msplatform/applications/comsol_tracing.py")]
        consumers = {"tests/contracts/test_comsol_native_scope.py",
                     "tests/contracts/test_comsol_assembly_electrostatic_model_managed.py",
                     "tests/contracts/test_comsol_stationary_managed_failure.py",
                     "tests/contracts/test_comsol_stationary_recovery_managed.py",
                     "tests/contracts/test_comsol_workflow.py",
                     "tests/contracts/test_comsol_particle_tracing.py"}
        self.assertTrue(consumers <= set(app["Modules"]))
        self.assertFalse(consumers & set(selected[-1]["Modules"]))

    def test_joint_geometry_changes_select_actual_consumers(self) -> None:
        common = "machine_contracts"
        integration = "instrument_assembly"
        mr = "multi_reflection_tof_static"
        mr_test = MR + "/analysis/test_mr_compiler.py"
        cases = [
            dict(stage=common, paths=["src/msplatform/applications/simion_operations.py"]),
            dict(stage=common, paths=["src/msplatform/adapters/simion/resources/iob_core.lua"]),
            dict(stage=common, paths=["tests/assembly/rf_ip/test_ip_compiler.py"]),
            dict(stage=common, paths=["tests/components/dual_cone_tandem_quadrupole/test_dual_cone_iob.py"]),
            dict(stage=integration, paths=["src/msplatform/adapters/simion/ip_compiler.py"]),
            dict(stage=integration, paths=["src/msplatform/components/ion_processor/provider.py"]),
            dict(stage=mr, paths=["src/msplatform/adapters/simion/mr_compiler.py"]),
            dict(stage=mr, paths=[MR + "/analysis/fixtures/mr_legacy_analyzer.gem.txt"]),
            dict(stage=common, paths=["src/msplatform/gas/field.py"]),
        ]
        selected = self.selections(REPO_ROOT, cases)
        for row in selected[:2]:
            for module in ("test_joint_geometry_plan.py", "test_joint_geometry_iob.py"):
                self.assertIn("tests/contracts/" + module, row["Modules"])
        self.assertIn("tests/contracts/test_joint_geometry_plan.py", selected[2]["Modules"])
        self.assertIn("tests/components/dual_cone_tandem_quadrupole/test_dual_cone_iob.py", selected[3]["Modules"])
        self.assertIn("tests/contracts/test_joint_geometry_iob.py", selected[3]["Modules"])
        for row in selected[4:6]:
            self.assertIn("tests/assembly/rf_ip/test_ip_compiler.py", row["Modules"])
            self.assertIn("tests/assembly/rf_ip/test_selected_ip_provider.py", row["Modules"])
        for row in selected[6:8]:
            self.assertIn(mr_test, row["Modules"])
        self.assertIn("tests/contracts/test_gas.py", selected[8]["Modules"])
        self.assertNotIn("tests/contracts/test_joint_geometry_plan.py", selected[8]["Modules"])
        extra_cases = [
            dict(stage=common, paths=["src/msplatform/adapters/simion/prepared_model.py"]),
            dict(stage=common, paths=["src/msplatform/adapters/simion/rf_fields.py"]),
            dict(stage=common, paths=["src/msplatform/adapters/simion/resources/model_drive.lua"]),
            dict(stage=common, paths=["tests/assembly/rf_ip/test_ip_compiler.py"]),
            dict(stage=common, paths=["src/msplatform/components/orthogonal_accelerator/provider.py"]),
            dict(stage=common, paths=["src/msplatform/components/orthogonal_accelerator/two_zone_geometry.py"]),
            dict(stage=mr, paths=["src/msplatform/components/orthogonal_accelerator/provider.py"]),
            dict(stage=mr, paths=["src/msplatform/components/orthogonal_accelerator/two_zone_geometry.py"]),
            dict(stage=mr, paths=[MR + "/analysis/test_mr_provider_trial_transport.py"]),
        ]
        extra = self.selections(REPO_ROOT, extra_cases)
        for row in extra[:4]:
            self.assertIn("tests/contracts/test_joint_ip_model.py", row["Modules"])
        for row in extra[4:6]:
            self.assertIn("tests/contracts/test_geometry_members.py", row["Modules"])
        for row in extra[6:9]:
            self.assertIn(MR + "/analysis/test_mr_provider_trial_transport.py", row["Modules"])
        self.assertIn(mr_test, extra[8]["Modules"])
        script = (
            ". " + powershell_literal(REPO_ROOT / "tools/repository/gate_catalog_support.ps1") + "; "
            "$r=@(Read-GateCatalog -RepoRoot $PWD.Path|Where-Object stage -eq "
            "'ion_processor_static')[0]; "
            "foreach($p in @('src/msplatform/adapters/simion/ip_geometry.py',"
            "'src/msplatform/components/ion_processor/registration.py',"
            "'src/msplatform/components/ion_processor/assembly_interface.py')) "
            "{if(-not (Get-ChangedRouteReason -Route $r -Paths @($p))){throw $p}}"
        )
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

if __name__ == "__main__":
    unittest.main()
