"""RF scientific-worker native identity and Store completion wiring."""
from pathlib import Path
import shutil
import subprocess
import unittest

REPO = Path(__file__).resolve().parents[4]
PROJECT = "rf_multipole_ion_optics"


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
class RfPowerShellOwnerTests(unittest.TestCase):
    def test_batch_completion_passes_original_native_identity_and_rejects_unknown_exit(self):
        support = REPO / "src/msplatform/adapters/simion/resources/simion_execution.ps1"
        text = support.read_text()
        callback = text[text.index("    $complete={"):text.index("    $receipt = Invoke-SimionBatchPhase", text.index("    $complete={"))]
        script = """$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$NativeOperations=[Collections.Generic.List[object]]::new();$CaseName=''
""" + callback + """
$record=@{exit_code=0;root_process_id=71;root_process_started_at_utc_ticks=[long]12345;specification=@{name='original-batch'}}
& $complete $record
if($NativeOperations.Count-ne1-or$NativeOperations[0].operation_id-cne'fly:original-batch'-or$NativeOperations[0].observation.process_id-ne71-or$NativeOperations[0].observation.process_started_at_utc_ticks-ne12345){throw 'Native identity was invented or lost'}
$record.exit_code=$null;$blocked=$false;try{& $complete $record}catch{$blocked=$true}
if(-not$blocked-or$NativeOperations.Count-ne1){throw 'Unknown native exit was recorded as stopped'}
"""
        process = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=REPO,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)

    def test_real_consumers_share_release_and_completion_and_remove_private_terminal_paths(self):
        for workflow in ("interface_readiness", "mass_filter_reference"):
            path = REPO / "src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1" if workflow == "mass_filter_reference" else REPO / "src/msplatform/applications/resources/rf_interface_simion_stage.ps1"
            source = path.read_text()
            for token in ("Write-RfStoreWorkerCompletion", "Get-RfSimionStoppedWriterCompletion",
                          "NativeOperations=$nativePreparation", "Initialize-RfStoreSimionPreparedField"):
                self.assertIn(token, source)
            for retired in ("Initialize-RunArtifactPowerShellOwner", "Complete-RunArtifactPowerShellOwner",
                            "$ownerContext.completion_written", "-CapacityOwner"):
                self.assertNotIn(retired, source)
            for removed in ("Apply-RunArtifactRetention", "Write-VerifiedRunManifest", "seal-stopped-payload"):
                self.assertNotIn(removed, source)
