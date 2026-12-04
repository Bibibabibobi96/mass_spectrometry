from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest



class OaInstalledPathTests(unittest.TestCase):
    def test_modules_and_resources_use_the_installed_package_without_checkout_fallback(self) -> None:
        package_root = Path(str(files("msplatform"))).resolve(strict=True)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            install_root = root / "site-packages"
            installed_package = install_root / "msplatform"
            shutil.copytree(package_root, installed_package)
            outside = root / "outside"
            outside.mkdir()
            probe = r'''
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

install_root = Path(sys.argv[1])
sys.path.insert(0, str(install_root))
from msplatform.execution import native_source_guard, owner as store_owner, retention as store_retention
from msplatform.execution.context import execution_context_from_record
from msplatform.applications import oa_radial as radial
from msplatform.inputs import oa_detector_analysis as detector_input
from msplatform.applications import oa_detector_analysis as detector_events, oa_peak_analysis as peak_analysis
from msplatform.applications import reflectron_compensation as compensation
from msplatform.applications import oa_geometry_publication as sync
from msplatform.results import historical_comsol_source, historical_joint_source

modules = (native_source_guard, store_owner, store_retention, radial, detector_input, detector_events, peak_analysis, sync, compensation,
           historical_comsol_source, historical_joint_source)
for module in modules:
    assert Path(module.__file__).resolve().is_relative_to(install_root)
    if hasattr(module, "REPO_ROOT"):
        assert module.REPO_ROOT == install_root / "msplatform"
try:
    __import__("msplatform.workflows.oa_candidate.store_execution")
except ModuleNotFoundError as error:
    assert error.name in {"msplatform.workflows.oa_candidate.store_execution", "msplatform.workflows.oa_candidate"}
else:
    raise AssertionError("retired Candidate Store adapter remains importable")
for retired in (
    "msplatform.workflows.oa_tof_design.single_reflection_analysis",
    "msplatform.workflows.oa_tof_design.sync_geometry_contract",
    "msplatform.workflows.reflectron_compensation",
    "msplatform.workflows.oa_candidate.science_paths",
    "msplatform.workflows.oa_candidate.geometry_contract",
    "msplatform.workflows.oa_candidate.sync_geometry_contract",
    "msplatform.workflows.oa_candidate.radial_analysis",
    "msplatform.workflows.oa_candidate.solver_diagnostics",
    "msplatform.workflows.oa_candidate.reference_analysis_core",
    "msplatform.workflows.oa_candidate.analyze_comsol_detector_events",
    "msplatform.workflows.oa_tof_design.comsol_detector_events",
    "msplatform.analysis.radial_compaction",
    "msplatform.workflows.oa_candidate.radial_compaction",
    "msplatform.analysis.single_reflection_analysis",
    "msplatform.analysis.comsol_detector_events",
):
    try:
        __import__(retired)
    except ModuleNotFoundError as error:
        assert error.name == retired or retired.startswith(error.name + ".")
    else:
        raise AssertionError(f"retired Candidate support module remains importable: {retired}")
assert sync.load_contract()["role"] == "oa_tof_resolved_contract_do_not_edit"
assert peak_analysis.load_contract()[0]["schema_version"] == 3
assert callable(detector_events.analyze_detector_events)
assert callable(execution_context_from_record)
assert callable(store_owner.recover_store_stage)
assert callable(native_source_guard.guard_store_manifests)
assert callable(historical_comsol_source.guard_oa_failed_historical_run)
assert callable(historical_joint_source.guard_historical_measured_flight)
assert callable(historical_joint_source.guard_historical_joint_component)
assert not hasattr(native_source_guard, "guard_oa_failed_historical_run")
assert not hasattr(native_source_guard, "guard_historical_measured_flight")
assert not hasattr(native_source_guard, "guard_historical_joint_component")
assert Path(compensation.__file__).resolve().is_relative_to(install_root)
assert callable(compensation.prepare_compensated_author)
assert callable(compensation.compare_compensated_runs)
assert callable(peak_analysis.calculate_peak_comparison) and not hasattr(peak_analysis, 'analyze_comparison')
assert radial.PYTHON == Path(sys.executable).resolve()

run_id = "20261129_120000__test__python__installed-paths"
host = install_root.parent / "host.json"
host.write_text(json.dumps({
    "workspace": str(install_root.parent / "outside"), "python_executable": sys.executable,
    "host_state_path": str(install_root.parent / "host.sqlite3"),
    "policy_path": str(install_root / "msplatform/execution/resources/host_resource_policy.json")}), encoding="utf-8")
context = execution_context_from_record(host)
assert context.workspace == install_root.parent / "outside"
assert callable(radial.evaluate_recorded_radial_mode)
assert callable(radial.reanalyze_radial_whole_unit)
assert not hasattr(radial, 'execute_radial_compaction')
from importlib.util import find_spec
assert find_spec('msplatform.compute.oa_radial') is None
from msplatform.cli import main
try:
    main(['oa-radial-compaction', '--help'])
except SystemExit as error:
    assert error.code == 2
else:
    raise AssertionError('old radial command remains executable')

sync.CONTRACT_PATH.unlink()
try:
    sync.load_contract()
except FileNotFoundError as error:
    assert Path(error.filename) == sync.CONTRACT_PATH
else:
    raise AssertionError("missing installed baseline fell back to another source")
print(json.dumps({"modules": len(modules), "installed_root": str(install_root)}))
'''
            completed = subprocess.run(
                [sys.executable, "-I", "-B", "-c", probe, str(install_root)],
                cwd=outside,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertEqual(json.loads(completed.stdout)["modules"], 11)


if __name__ == "__main__":
    unittest.main()
