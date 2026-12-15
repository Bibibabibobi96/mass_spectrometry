"""Original RF recovery selection, now backed only by ArtifactStore resume."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from msplatform.applications import rf_transport as transport
from tests.components.rf_multipole_ion_optics.analysis.test_rf_store_worker_lifecycle import (
    RfStoreWorkerFixture, publish_empty_recovery_fixture)


class OwnerFinalizationRecoveryTests(RfStoreWorkerFixture):
    def test_resume_cli_is_idempotent_and_rejects_tampering(self):
        run_id = "20261128_120006__sim__comsol__rf-store-resume-cli"
        asset, data = publish_empty_recovery_fixture(
            self.context, self.store, run_id, "resolved_design_transport")
        host = self.root/"host-context.json"
        host.write_text(json.dumps({key: str(getattr(self.context, key)) for key in (
            "workspace", "python_executable", "powershell_executable", "host_state_path", "policy_path")}))
        command = [sys.executable, "-m", "msplatform.cli", "recover-store-stage",
            "--stage-asset-id", asset, "--artifact-root", str(self.store.root),
            "--project", "rf_multipole_ion_optics", "--mode", "resolved_design_transport",
            "--host-context", str(host)]
        environment = dict(os.environ, PYTHONPATH=str(Path(transport.__file__).resolve().parents[2]),
            PYTHONIOENCODING="utf-8",
            MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        first = subprocess.run(command, cwd=self.root, env=environment, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        before = data.read_bytes()
        repeated = subprocess.run(command, cwd=self.root, env=environment, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
        self.assertEqual(repeated.returncode, 0, repeated.stdout + repeated.stderr)
        for accepted in (first, repeated):
            result = json.loads(accepted.stdout)
            self.assertEqual((result["stage"]["state"], result["stage_recovered"]), ("ready", False))
        self.assertEqual(data.read_bytes(), before)
        data.write_bytes(b"tampered")
        rejected = subprocess.run(command, cwd=self.root, env=environment, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
        self.assertEqual(rejected.returncode, 2, rejected.stdout + rejected.stderr)
        self.assertIn("published asset is incomplete or modified", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
