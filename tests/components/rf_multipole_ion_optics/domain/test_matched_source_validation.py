"""Private finite-worker CLI consumes frozen phase proof without another derivation."""
from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from msplatform.components.rf_multipole.source_validation import validate_source
from msplatform.components.rf_multipole import phase_matched_source
from msplatform.io.manifest_records import file_record
from tests.components.rf_multipole_ion_optics.domain import test_matched_source_profile as fixtures


class MatchedSourceValidationTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.MatchedSourceProfileTests('runTest');self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.source,self.proof=self.fixture.derive(5.)
        self.resolved=self.fixture.base['design_profile_resolution']['resolved_design']
        self.options=dict(phase_proof_path=self.proof,phase_baseline_path=fixtures.SOURCE,phase_reference_path=fixtures.REFERENCE)

    def test_api_uses_single_proof_reader_and_proven_energy(self):
        with patch.object(phase_matched_source,'read_phase_matched_source',wraps=phase_matched_source.read_phase_matched_source) as read:
            metadata=validate_source(self.source,self.resolved,**self.options)
        self.assertEqual(read.call_count,1)
        self.assertEqual(metadata['energy_model']['kinetic_energy_eV'],5.)
        self.assertEqual(metadata['energy_model_authority'],'phase_matched_source_proof')
        self.assertEqual(metadata['phase_matched_source']['proof_sha256'],file_record(self.proof)['sha256'])
        self.assertEqual(metadata['phase_matched_source']['baseline_source_sha256'],file_record(fixtures.SOURCE)['sha256'])
        self.assertEqual(metadata['phase_matched_source']['rf_phase_invariance']['verified_particle_count'],100)
        self.assertEqual(metadata['phase_matched_source']['reference_verification']['relationship'], 'prefix')

    def test_partial_conflicting_and_wrong_frequency_inputs_refuse(self):
        variants=[dict(phase_proof_path=self.proof),dict(phase_baseline_path=fixtures.SOURCE),dict(phase_reference_path=fixtures.REFERENCE)]
        variants.extend([dict(phase_reference_relationship='prefix'),
                         dict(self.options, phase_reference_relationship='same_source')])
        variants.extend(dict(self.options,**{field: value}) for field,value in (
            ('expected_kinetic_energy_ev',5.),('volume_snapshot_receipt_path',self.proof),('release_spec_path',self.proof),('release_receipt_path',self.proof)))
        for options in variants:
            with self.subTest(options=options),self.assertRaises(ValueError):validate_source(self.source,self.resolved,**options)
        resolved=json.loads(json.dumps(self.resolved));resolved['drive']['frequency_Hz']*=2
        with self.assertRaisesRegex(ValueError,'frequency differs'):validate_source(self.source,resolved,**self.options)

    def test_real_private_cli_freezes_proven_metadata_and_rejects_input_alias(self):
        root=self.fixture.root;resolved=root/'resolved.json';resolved.write_text(json.dumps(self.resolved))
        output=root/'metadata.json'
        args=[sys.executable,'-I','-B','-m','msplatform.components.rf_multipole.source_validation',
            '--source',str(self.source),'--resolved-design',str(resolved),'--phase-proof',str(self.proof),
            '--phase-baseline',str(fixtures.SOURCE),'--phase-reference',str(fixtures.REFERENCE)]
        originals={path:path.read_bytes() for path in (self.source,self.proof,fixtures.SOURCE,fixtures.REFERENCE,resolved)}
        accepted=subprocess.run([*args,'--output',str(output)],cwd=root,capture_output=True,text=True,timeout=30)
        self.assertEqual(accepted.returncode,0,accepted.stdout+accepted.stderr)
        self.assertEqual(json.loads(output.read_text())['phase_matched_source']['target_kinetic_energy_eV'],5.)
        rejected=subprocess.run([*args,'--output',str(self.proof)],cwd=root,capture_output=True,text=True,timeout=30)
        self.assertNotEqual(rejected.returncode,0)
        self.assertEqual({path:path.read_bytes() for path in originals},originals)

    def test_native_copy_preserves_proof_and_rejects_redirected_source(self):
        from msplatform.applications.rf_transport import _matched_source_records

        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 is unavailable")
        root = self.fixture.root
        binding = dict(source=file_record(self.source), proof=file_record(self.proof),
                       baseline_source=file_record(fixtures.SOURCE), n1000_reference=file_record(fixtures.REFERENCE))
        runtime = root / "runtime.json"
        runtime.write_text(json.dumps({"particle_source": dict(path=str(self.source),
            sha256=binding["source"]["sha256"], matched_source=dict(binding, reference_relationship="prefix"))}),
            encoding="utf-8")
        arguments = dict(ResolvedRuntimeProfilePath=runtime, ParticleSourcePath=self.source)
        profile = json.loads(runtime.read_bytes())
        self.assertEqual([record["sha256"] for record in _matched_source_records(arguments, profile)],
                         [record["sha256"] for record in binding.values()])
        with self.assertRaisesRegex(ValueError, "selected RF particle source differs"):
            _matched_source_records(dict(arguments, ParticleSourcePath=fixtures.SOURCE), profile)

        harness = root / "freeze.ps1"
        harness.write_text("""param($Runtime,$Destination,$CopyResources,$WorkerResources)
. $CopyResources
. $WorkerResources
$profile=Get-Content -LiteralPath $Runtime -Raw | ConvertFrom-Json
Copy-RfMatchedSourceInputs -Binding $profile.particle_source.matched_source -InputDirectory $Destination | ConvertTo-Json -Compress
""", encoding="utf-8")
        frozen_root = root / "frozen"
        frozen_root.mkdir()
        resources = files("msplatform.execution.resources")
        command = [pwsh, "-NoProfile", "-NonInteractive", "-File", str(harness), str(runtime), str(frozen_root),
                   str(resources.joinpath("run_artifact_support.ps1")), str(resources.joinpath("rf_store_worker.ps1"))]
        originals = {Path(record["path"]): Path(record["path"]).read_bytes() for record in binding.values()}
        result = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        projected = json.loads(result.stdout)
        validation_arguments = projected.pop("preflight_arguments")
        frozen = {role: Path(path) for role, path in projected.items()}
        self.assertEqual(frozen.keys(), binding.keys())
        for role, path in frozen.items():
            self.assertEqual(file_record(path)["sha256"], binding[role]["sha256"])
        self.assertEqual(validation_arguments[-2:], ["--phase-reference-relationship", "prefix"])
        resolved = root / "resolved.json"
        resolved.write_text(json.dumps(self.resolved), encoding="utf-8")
        report = root / "frozen_metadata.json"
        validation = subprocess.run([sys.executable, "-I", "-m", "msplatform.components.rf_multipole.source_validation",
            "--source", str(frozen["source"]), "--resolved-design", str(resolved), "--output", str(report),
            *validation_arguments], cwd=root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(validation.returncode, 0, validation.stdout + validation.stderr)
        metadata = json.loads(report.read_text(encoding="utf-8"))
        self.assertEqual(metadata["phase_matched_source"]["target_kinetic_energy_eV"], 5.0)
        self.assertEqual(metadata["phase_matched_source"]["reference_verification"]["reference_source_sha256"],
                         binding["n1000_reference"]["sha256"])

        retry = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertNotEqual(retry.returncode, 0)
        self.assertIn("already exists", retry.stderr)
        binding["proof"]["sha256"] = "0" * 64
        invalid = root / "invalid"
        invalid.mkdir()
        runtime.write_text(json.dumps({"particle_source": {"matched_source": binding}}), encoding="utf-8")
        command[6] = str(invalid)
        rejected = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", timeout=30)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Frozen RF input differs", rejected.stderr)
        self.assertIn("particle_source_phase_proof.json", rejected.stderr)
        self.assertEqual({path: path.read_bytes() for path in originals}, originals)
