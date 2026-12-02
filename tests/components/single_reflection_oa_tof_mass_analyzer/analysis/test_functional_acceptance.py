"""Finite OA acceptance ownership and real file-product consumption checks."""
from __future__ import annotations

import copy
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.components.single_reflection_oa_tof.functional_acceptance import assess_functional_transport
from msplatform.compute.oa_acceptance import TransportAcceptanceRequest, assess_transport_files
from msplatform.io.file_identity import file_sha256


class FunctionalAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.summary = {"status": "success", "expected_particle_count": 100, "trajectory_quality": 8,
                        "emitted": 100, "crossed": 100, "hit": 100,
                        "ion": {"sha256": "A" * 64}, "particle_csv": {"sha256": "B" * 64}}
        self.arguments = dict(particle_count=100, expected_particle_count=100, expected_trajectory_quality=8,
                              source_sha256="A" * 64, particle_sha256="B" * 64,
                              reference_source_sha256="A" * 64)

    def test_domain_kernel_preserves_inputs_and_limits_qualification(self):
        before = copy.deepcopy(self.summary)
        result = assess_functional_transport(self.summary, **self.arguments)
        self.assertEqual(result["simion_transport_particles"], 100)
        self.assertTrue(result["simion_transport_evidence_only"])
        self.assertEqual(result["comsol_simion_particle_level_comparison"], "not_run")
        self.assertEqual(self.summary, before)

    def test_failed_partial_missing_and_wrong_quality_observations_fail_closed(self):
        for field in ("expected_particle_count", "emitted", "crossed", "hit", "trajectory_quality", "status"):
            for value in (None, False, 99, "success" if field != "status" else "failed"):
                with self.subTest(field=field, value=value):
                    summary = {**self.summary, field: value}
                    with self.assertRaises(RuntimeError):
                        assess_functional_transport(summary, **self.arguments)
        for role in ("ion", "particle_csv"):
            with self.subTest(role=role), self.assertRaises(RuntimeError):
                assess_functional_transport({**self.summary, role: {"sha256": "C" * 64}}, **self.arguments)
        with self.assertRaisesRegex(RuntimeError, "particle tables differ"):
            assess_functional_transport(self.summary, **{**self.arguments, "reference_source_sha256": "D" * 64})

    def test_acceptance_owner_is_an_actual_simion_reuse_dependency_only(self):
        from msplatform.workflows.oa_candidate.run_candidate_workflow import _stage_source_paths
        source_ids = ["src/msplatform/components/single_reflection_oa_tof/functional_acceptance.py",
                      "src/msplatform/compute/oa_acceptance.py",
                      "src/msplatform/backends/comsol/example.py", "src/msplatform/exporters/solidworks/example.py"]
        closure = {"code_root": "frozen", "sources": [{"source_id": name} for name in source_ids]}
        simion = _stage_source_paths(closure, "simion_candidate")
        for source_id in source_ids[:2]:
            self.assertIn(Path("frozen") / source_id, simion)
            self.assertNotIn(Path("frozen") / source_id, _stage_source_paths(closure, "comsol_candidate"))
            self.assertNotIn(Path("frozen") / source_id, _stage_source_paths(closure, "cad_candidate"))

    def test_direct_existing_product_consumption_detects_tamper_without_mutation_or_solver(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, reference, particles, summary = [root / name for name in ("source.ion", "reference.ion", "particles.csv", "summary.json")]
            source.write_text("particle\n" * 100, encoding="utf-8")
            reference.write_bytes(source.read_bytes())
            particles.write_text("Ion\n" + "\n".join(map(str, range(1, 101))), encoding="utf-8")
            record = {**self.summary, "ion": {"sha256": file_sha256(source)},
                      "particle_csv": {"sha256": file_sha256(particles)}}
            summary.write_text(json.dumps(record), encoding="utf-8")
            before = {path: path.read_bytes() for path in root.iterdir()}
            request = TransportAcceptanceRequest(summary, source, particles, 100, 8, reference)
            with patch("subprocess.Popen", side_effect=AssertionError("acceptance must not execute a solver")):
                self.assertEqual(assess_transport_files(request)["status"], "success")
                self.assertEqual(before, {path: path.read_bytes() for path in root.iterdir()})
                particles.write_text("Ion\n1", encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "transport evidence is incomplete or changed"):
                    assess_transport_files(request)
                particles.write_bytes(before[particles])
                self.assertEqual(assess_transport_files(request)["status"], "success")
                with self.assertRaises(FileNotFoundError):
                    assess_transport_files(replace(request, particles=root / "absent"))
            self.assertEqual(before, {path: path.read_bytes() for path in root.iterdir()})


if __name__ == "__main__":
    unittest.main()
