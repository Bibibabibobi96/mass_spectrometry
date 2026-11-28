"""Real RF workers in an ordinary installed site-packages layout."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest

from msplatform.storage import ArtifactStore
from tests.components.rf_multipole_ion_optics.analysis.test_comsol_analysis_recovery import (
    engineering_budget,
    parent_fixture,
    private_host_environment,
)

REPO = Path(__file__).resolve().parents[4]


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell worker required")
class InstalledWorkerResourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rf-installed-worker-")
        self.root = Path(self.temporary.name)
        self.venv = self.root / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--system-site-packages", str(self.venv)],
                       cwd=self.root, check=True, capture_output=True, timeout=120)
        self.package = self.venv / "Lib/site-packages/msplatform"
        shutil.copytree(REPO / "src/msplatform", self.package)
        for dependency in ("referencing", "rpds", "attr", "attrs", "jsonschema", "jsonschema_specifications"):
            source = Path(sysconfig.get_path("purelib")) / dependency
            if source.is_dir():
                shutil.copytree(source, self.package.parent / dependency)
        self.python = self.venv / "Scripts/python.exe"
        self.environment = private_host_environment()
        self.environment.pop("PYTHONPATH", None)
        self.environment.pop("PYTHONHOME", None)
        self.environment["PYTHONIOENCODING"] = "utf-8"
        self.assertFalse((self.venv / "src").exists())
        resolved = subprocess.run([self.python, "-I", "-B", "-c",
            "from importlib.resources import files;print(files('msplatform'))"],
            cwd=self.root, capture_output=True, text=True, encoding="utf-8", check=True, timeout=30, env=self.environment)
        self.assertEqual(Path(resolved.stdout.strip()), self.package)
        stages = self.root / "stages.json"
        stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={})), encoding="utf-8")
        self.deployment = self.root / "environment.json"
        self.deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=str(self.python), powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(self.root / "host.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_finite_analysis_uses_installed_worker_and_frozen_resources(self):
        _parent, manifest = parent_fixture(self.root)
        budget = self.root / "analysis-budget.json"
        budget.write_text(json.dumps(engineering_budget(retention_class="compact")), encoding="utf-8")
        store_root = self.root / "store"
        run_id = "20261128_160000__analysis__python__installed-finite"
        completed = subprocess.run([self.python, "-m", "msplatform.workflows.rf_native_transport", "finite-comsol",
            "--workspace", str(self.root / "workspace"), "--execution-environment", str(self.deployment),
            "--environment-profile", "test", "--artifact-root", str(store_root),
            "-AnalyzeOnly", "-ParentManifestPath", str(manifest), "-EngineeringBudgetPath", str(budget),
            "-RunId", run_id], cwd=self.root, env=self.environment, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=300, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        store = ArtifactStore(store_root)
        with store._db() as db:
            asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
        run = store.asset_status(asset)["path"] / "runs" / run_id
        completion = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(completion["status"], "success")
        self.assertEqual([row["operation_id"] for row in completion["writer_completion"]["operations"]],
                         ["python-analysis-metrics", "python-analysis-exit_plot"])
        inventory = json.loads((run / "inputs/code_inventory.json").read_text(encoding="utf-8-sig"))
        self.assertIn("src/msplatform/workflows/resources/run_finite_3d_transport.ps1",
                      {row["path"] for row in inventory["files"]})
        self.assertTrue((run / "inputs/code/src/msplatform/execution/resources/frozen_python_package.ps1").is_file())

    def test_campaign_dry_run_resolves_installed_resources_without_checkout(self):
        campaign = REPO / "src/msplatform/components/rf_multipole/config/campaigns/20260914__host_dispatch_acceptance.json"
        worker = self.package / "workflows/resources/run_simion_transport_campaign.ps1"
        completed = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(worker),
            "-CampaignPath", str(campaign), "-ExperimentId", "quad_dispatch_acceptance", "-DryRun",
            "-RepoRoot", str(self.package.parent), "-WorkspaceRoot", str(self.root / "workspace"),
            "-PythonExe", str(self.python)], cwd=self.root, env=self.environment,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertIn("MULTIPOLE_CAMPAIGN=DRY_RUN", completed.stdout)
        self.assertIn("quad_dispatch_acceptance", completed.stdout)


if __name__ == "__main__":
    unittest.main()
