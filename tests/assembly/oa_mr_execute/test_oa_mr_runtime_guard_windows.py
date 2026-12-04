"""Windows OA PA guard regression; no vendor or enclosing RunSession."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


_HELPER = (
    Path(__file__).resolve().parents[3]
    / "src/msplatform/adapters/simion/resources/native_corridor_runtime_support.ps1"
)
_PWSH = shutil.which("pwsh") if os.name == "nt" else None
_DRIVER = r"""
param(
  [string]$Helper, [string]$Provider, [string]$Admission, [string]$Digest,
  [string]$Python, [string]$Family, [string]$Case
)
$ErrorActionPreference='Stop'
. $Helper

# Only short-path allocation is replaced. Production admission/suspension,
# Windows streams, their SHA-256 checks and their disposal are real.
$script:created=0
$script:removed=0
function New-RunExecutionAlias {
  param([string]$TargetDirectory)
  $script:created++
  return [pscustomobject]@{execution_alias=$TargetDirectory}
}
function Remove-RunExecutionAlias {
  param([string]$ExecutionAlias,[string]$TargetDirectory)
  if($ExecutionAlias -cne $TargetDirectory){throw 'unexpected alias identity'}
  $script:removed++
}
function Open-ExclusiveRead {
  param([string]$Path)
  $stream=[IO.File]::Open($Path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::None)
  $stream.Dispose()
}

$session=[pscustomobject]@{}
$paths=@('orthogonal_accelerator_focus.pa0','orthogonal_accelerator_focus.pa1') |
  ForEach-Object {Join-Path $Family $_}
$state=[ordered]@{
  admitted=$false; protected=0; write_blocked=0; released=0; created=0; removed=0
  family_returned=$false; admission_error=$null; session_kept_guards=$false
}
$arguments=@{
  Session=$session; ProviderReceiptPath=$Provider; AdmissionPath=$Admission
  AdmissionSha256=$Digest; Python=$Python; RepoRoot=$Family
  SimionExe=(Join-Path $Family '__vendor_must_not_be_invoked__.exe')
  ResourceLease=[pscustomobject]@{token='not-a-live-lease'}; RunId='oa-guard-unit'
}
try {
  try {
    $runtime=Get-NativeAcceleratorRuntimeFamily @arguments
    $state.admitted=$true
  } catch {
    if($Case -ne 'tampered'){throw}
    $state.admission_error=$_.Exception.Message
    $state.session_kept_guards=($null -ne $session.PSObject.Properties['accelerator_guards'])
  }
  if($state.admitted){
    $state.family_returned=($runtime.reused -eq $true -and
      $runtime.persistent_controller_path -eq $paths[0])
    foreach($path in $paths){
      try {Open-ExclusiveRead $path}
      catch {
        $errorCode=$_.Exception.GetBaseException().HResult -band 0xffff
        if($errorCode -notin @(32,33)){throw}
        $state.protected++
      }
      # Clear the read-only attribute so only the real sharing handle can
      # explain refusal. A read-only file alone is not write-lock evidence.
      $item=Get-Item -LiteralPath $path
      $item.IsReadOnly=$false
      try {
        $writer=$null
        try {
          $writer=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Write,[IO.FileShare]::ReadWrite)
          throw 'admitted PA unexpectedly writable'
        } catch {
          $errorCode=$_.Exception.GetBaseException().HResult -band 0xffff
          if($errorCode -notin @(32,33)){throw}
          $state.write_blocked++
        } finally {if($null-ne$writer){$writer.Dispose()}}
      } finally {$item.IsReadOnly=$true}
    }
  }
} finally {
  Suspend-NativeCorridorRuntimeSession -Session $session
}
# Retry inside this child; process teardown cannot hide a leaked stream.
foreach($path in $paths){Open-ExclusiveRead $path; $state.released++}
$state.created=$script:created
$state.removed=$script:removed
$state | ConvertTo-Json -Compress
"""


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _record(path):
    return {"path": str(path), "bytes": path.stat().st_size, "sha256": _digest(path)}


def _write(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


@unittest.skipUnless(_PWSH, "requires Windows PowerShell 7 and real Windows sharing")
class OaAcceleratorRuntimeGuardTests(unittest.TestCase):
    def _invoke(self, *, tamper):
        with tempfile.TemporaryDirectory(prefix="oa pa custody ") as temp:
            root = Path(temp).resolve()
            family = root / "checkpoint family"
            family.mkdir()
            members = []
            for index in range(2):
                path = family / f"orthogonal_accelerator_focus.pa{index}"
                path.write_bytes(bytes((index + 1, 23, 45, 67, 89)))
                members.append(path)
            original = [_record(path) for path in members]
            checkpoint = _write(root / "checkpoint.json", {
                "schema_version": 2,
                "role": "orthogonal_accelerator_shared_runtime_checkpoint",
                "status": "prepared", "cache_key": "oa-fixture",
                "generation_sha256": "a" * 64, "directory": str(family),
                "members": [dict(record, name=path.name)
                            for record, path in zip(original, members)],
            })
            provider = _write(root / "provider.json", {
                "role": "orthogonal_accelerator_mrtof_runtime_receipt",
                "status": "published_standalone_response_bank",
                "standalone_response_bank": {"response_ids": [1]},
                "pa_family": {"cache_key": "oa-fixture", "generation_sha256": "a" * 64},
                "private_runtime_checkpoint": {
                    "checkpoint": _record(checkpoint),
                    "directory": str(family), "controller_path": str(members[0]),
                },
            })
            admission = _write(root / "admission.json", {
                "schema_version": 1, "provider": _record(provider),
                "checkpoint": _record(checkpoint), "members": original,
            })
            if tamper:
                # The last member fails after an earlier stream has been opened.
                members[1].write_bytes(b"wrong")
                self.assertEqual(members[1].stat().st_size, original[1]["bytes"])
                self.assertNotEqual(_digest(members[1]), original[1]["sha256"])
            observed_payload = [_record(path) for path in members]
            driver = root / "driver.ps1"
            driver.write_text(_DRIVER, encoding="utf-8")
            self.assertTrue(_HELPER.is_file(), _HELPER)
            try:
                for path in members:
                    path.chmod(stat.S_IREAD)
                result = subprocess.run(
                    [_PWSH, "-NoProfile", "-NonInteractive", "-File", str(driver),
                     str(_HELPER), str(provider), str(admission), _digest(admission),
                     sys.executable, str(family), "tampered" if tamper else "valid"],
                    cwd=root, capture_output=True, text=True, timeout=30, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual([_record(path) for path in members], observed_payload)
                return json.loads(result.stdout)
            finally:
                for path in members:
                    path.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_pa_admission_locks_both_members_until_suspend(self):
        self.assertEqual(self._invoke(tamper=False), {
            "admitted": True, "protected": 2, "write_blocked": 2, "released": 2, "created": 1, "removed": 1,
            "family_returned": True, "admission_error": None, "session_kept_guards": False,
        })

    def test_equal_size_corruption_refuses_and_drops_partial_handles_before_alias(self):
        self.assertEqual(self._invoke(tamper=True), {
            "admitted": False, "protected": 0, "write_blocked": 0, "released": 2, "created": 0, "removed": 0,
            "family_returned": False, "admission_error": "Accelerator runtime checkpoint member differs.",
            "session_kept_guards": False,
        })
