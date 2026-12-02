from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.workflows.oa_tof_design import sync_geometry_contract


class OaInstalledPathTests(unittest.TestCase):
    def test_modules_and_resources_use_the_installed_package_without_checkout_fallback(self) -> None:
        package_root = Path(sync_geometry_contract.__file__).resolve().parents[2]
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
from msplatform.workflows.oa_candidate import radial_compaction as radial
from msplatform.workflows.oa_tof_design import single_reflection_analysis as reference
from msplatform.compute import oa_detector_analysis as detector_events, oa_peak_analysis as peak_analysis
from msplatform.workflows import reflectron_compensation as compensation
from msplatform.workflows.oa_tof_design import sync_geometry_contract as sync
from msplatform.results import historical_comsol_source, historical_joint_source

modules = (native_source_guard, store_owner, store_retention, radial, reference, detector_events, peak_analysis, sync, compensation,
           historical_comsol_source, historical_joint_source)
for module in modules:
    assert Path(module.__file__).resolve().is_relative_to(install_root)
    if hasattr(module, "REPO_ROOT"):
        assert module.REPO_ROOT == install_root / "msplatform"
try:
    __import__("msplatform.workflows.oa_candidate.store_execution")
except ModuleNotFoundError as error:
    assert error.name == "msplatform.workflows.oa_candidate.store_execution"
else:
    raise AssertionError("retired Candidate Store adapter remains importable")
for retired in (
    "msplatform.workflows.oa_candidate.science_paths",
    "msplatform.workflows.oa_candidate.geometry_contract",
    "msplatform.workflows.oa_candidate.sync_geometry_contract",
    "msplatform.workflows.oa_candidate.radial_analysis",
    "msplatform.workflows.oa_candidate.solver_diagnostics",
    "msplatform.workflows.oa_candidate.reference_analysis_core",
    "msplatform.workflows.oa_candidate.analyze_comsol_detector_events",
    "msplatform.workflows.oa_tof_design.comsol_detector_events",
    "msplatform.analysis.radial_compaction",
    "msplatform.analysis.single_reflection_analysis",
    "msplatform.analysis.comsol_detector_events",
):
    try:
        __import__(retired)
    except ModuleNotFoundError as error:
        assert error.name == retired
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
assert callable(compensation.run_compensation_study)
assert radial.CONFIG_PATH.is_file()
assert radial.PYTHON == Path(sys.executable).resolve()

run_id = "20261129_120000__test__python__installed-paths"
host = install_root.parent / "host.json"
host.write_text(json.dumps({
    "workspace": str(install_root.parent / "outside"), "python_executable": sys.executable,
    "host_state_path": str(install_root.parent / "host.sqlite3"),
    "policy_path": str(install_root / "msplatform/execution/resources/host_resource_policy.json")}), encoding="utf-8")
context = execution_context_from_record(host)
assert context.workspace == install_root.parent / "outside"
from msplatform.storage import ArtifactStore
class EntryReached(Exception):
    pass
def reached(*args, **kwargs):
    raise EntryReached()
with patch.object(radial, "_prepare_execution_request", side_effect=reached):
    try:
        radial.run_radial_compaction(run_id, Path(sys.executable),
            artifact_store=ArtifactStore(install_root.parent / "store"), context=context)
    except EntryReached:
        pass
    else:
        raise AssertionError("installed radial Store entry did not reach its explicit planning boundary")
try:
    radial.run_radial_compaction(run_id, Path(sys.executable))
except ValueError as error:
    assert "explicit ArtifactStore and ExecutionContext" in str(error)
else:
    raise AssertionError("radial entry accepted a missing Store/context")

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
