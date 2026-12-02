from __future__ import annotations

import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from msplatform.analysis.rf_transport_evidence import evaluate
from msplatform.applications import rf_transport_evidence as application


class TransportEvidenceTest(unittest.TestCase):
    @staticmethod
    def cli_fixture(root):
        metrics = dict(primary_case_id='rf_on', control_case_id='zero_rf_control', cases={
            'rf_on': dict(transmission_fraction=0.9),
            'zero_rf_control': dict(transmission_fraction=0.2)})
        evidence = dict(schema_version=1, role='multipole_transport_evidence_contract',
            project_id='fixture', design_profile_id='baseline', evaluation='rf_vs_zero_rf',
            thresholds=dict(minimum_primary_transmission=0.8, minimum_transmission_improvement=0.5))
        paths = root/'metrics.json', root/'evidence.json'
        for path, value in zip(paths, (metrics, evidence)):
            path.write_text(json.dumps(value), encoding='utf-8')
        arguments = ['--metrics', str(paths[0]), '--evidence', str(paths[1]),
            '--project-id', 'fixture', '--design-profile-id', 'baseline']
        return metrics, evidence, paths, arguments

    def test_actual_cli_success_and_scientific_failure_preserve_decision(self):
        self.assertIs(application.evaluate, evaluate)
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows.rf_transport_evidence'))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metrics, evidence, paths, arguments = self.cli_fixture(root)
            for expected_exit, threshold in ((0, 0.8), (1, 0.95)):
                evidence['thresholds']['minimum_primary_transmission'] = threshold
                paths[1].write_text(json.dumps(evidence), encoding='utf-8')
                before = {p: p.read_bytes() for p in paths}
                output = root/'decision.json'
                result = subprocess.run([sys.executable, '-I', '-B', '-m',
                    'msplatform.applications.rf_transport_evidence', *arguments, '--output', str(output)],
                    cwd=root, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, expected_exit, result.stderr)
                self.assertEqual(result.stdout, b'')
                self.assertEqual(result.stderr, b'')
                decision = evaluate(metrics, evidence, project_id='fixture', design_profile_id='baseline')
                expected = root/'expected.json'
                expected.write_text(json.dumps(decision, indent=2)+'\n', encoding='utf-8')
                self.assertEqual(output.read_bytes(), expected.read_bytes())
                self.assertEqual({p: p.read_bytes() for p in paths}, before)

    def test_decision_refuses_exact_resolved_and_hardlink_input_aliases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, _, paths, arguments = self.cli_fixture(root)
            (root/'nested').mkdir()
            before = {p: p.read_bytes() for p in paths}
            for source in paths:
                link = root/('link-'+source.name)
                os.link(source, link)
                for output in (source, root/'nested'/'..'/source.name, link):
                    with self.subTest(output=output), self.assertRaisesRegex(ValueError, 'aliases a declared input'):
                        application.main([*arguments, '--output', str(output)])
                self.assertEqual(link.read_bytes(), before[source])
            self.assertEqual({p: p.read_bytes() for p in paths}, before)

    def test_invalid_identity_is_not_replaced_by_output_alias_error(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, _, paths, arguments = self.cli_fixture(Path(temporary))
            before = {p: p.read_bytes() for p in paths}
            arguments[arguments.index('baseline')] = 'wrong-profile'
            with self.assertRaisesRegex(ValueError, 'identity differs'):
                application.main([*arguments, '--output', str(paths[0])])
            self.assertEqual({p: p.read_bytes() for p in paths}, before)

    def test_rf_metrics_are_scored_only_by_explicit_evidence(self) -> None:
        metrics = {
            "primary_case_id": "rf_on",
            "control_case_id": "zero_rf_control",
            "cases": {
                "rf_on": {"transmission_fraction": 0.9},
                "zero_rf_control": {"transmission_fraction": 0.2},
            },
        }
        evidence = {
            "schema_version": 1,
            "role": "multipole_transport_evidence_contract",
            "project_id": "fixture",
            "design_profile_id": "baseline",
            "evaluation": "rf_vs_zero_rf",
            "thresholds": {
                "minimum_primary_transmission": 0.8,
                "minimum_transmission_improvement": 0.5,
            },
        }
        self.assertEqual(
            evaluate(
                metrics,
                evidence,
                project_id="fixture",
                design_profile_id="baseline",
            )["status"],
            "PASS",
        )
        failed = copy.deepcopy(evidence)
        failed["thresholds"]["minimum_primary_transmission"] = 0.95
        self.assertEqual(
            evaluate(
                metrics,
                failed,
                project_id="fixture",
                design_profile_id="baseline",
            )["status"],
            "FAIL",
        )

    def test_evidence_identity_cannot_be_reused_for_another_profile(self) -> None:
        evidence = {
            "schema_version": 1,
            "role": "multipole_transport_evidence_contract",
            "project_id": "fixture",
            "design_profile_id": "baseline",
            "evaluation": "rf_vs_zero_rf",
            "thresholds": {
                "minimum_primary_transmission": 0.0,
                "minimum_transmission_improvement": -1.0,
            },
        }
        with self.assertRaisesRegex(ValueError, "identity differs"):
            evaluate(
                {
                    "primary_case_id": "a",
                    "control_case_id": "b",
                    "cases": {
                        "a": {"transmission_fraction": 1.0},
                        "b": {"transmission_fraction": 0.0},
                    },
                },
                evidence,
                project_id="fixture",
                design_profile_id="other",
            )

    def test_axial_evidence_requires_schema_valid_paired_metrics(self) -> None:
        evidence = {
            "schema_version": 1,
            "role": "multipole_transport_evidence_contract",
            "project_id": "fixture",
            "design_profile_id": "explicit_axial_reference",
            "evaluation": "axial_drop_vs_zero_drop",
            "thresholds": {
                "minimum_primary_transmission": 0.8,
                "minimum_mean_energy_gain_eV": 2.5,
                "maximum_mean_output_energy_error_eV": 0.5,
            },
        }
        metrics = {
            "schema_version": 1,
            "role": "multipole_paired_axial_drive_metrics",
            "status": "UNQUALIFIED",
            "project_id": "fixture",
            "parent_resolved_design_sha256": "A" * 64,
            "axial_drive_topology": "segmented_rod_axial_acceleration",
            "primary_case_id": "axial_acceleration_rf_on",
            "control_case_id": "zero_axial_drop_rf_on",
            "observation_event": "handoff",
            "paired_population_policy": "intersection_of_transmitted_particle_ids",
            "particles": 100,
            "accelerated_transmitted_particles": 90,
            "control_transmitted_particles": 85,
            "paired_transmitted_particles": 82,
            "accelerated_transmission": 0.9,
            "control_transmission": 0.85,
            "mean_control_output_energy_eV": 2.0,
            "mean_accelerated_output_energy_eV": 5.0,
            "mean_energy_gain_eV": 3.0,
            "expected_axial_energy_gain_eV": 3.0,
            "paired_expected_mean_output_energy_eV": 5.0,
            "nominal_source_energy_eV": 2.0,
            "sample_source_mean_energy_eV": 2.0,
            "source_model_predicted_mean_energy_eV": None,
            "nominal_predicted_output_energy_eV": 5.0,
            "absolute_mean_output_energy_error_eV": 0.0,
            "mean_control_divergence_angle_deg": 1.0,
            "mean_accelerated_divergence_angle_deg": 1.2,
            "mean_divergence_change_deg": 0.2,
            "control_rms_radial_position_mm": 0.4,
            "accelerated_rms_radial_position_mm": 0.5,
            "rms_radial_position_change_mm": 0.1,
            "claim_limit": "functional only",
        }
        result = evaluate(
            metrics,
            evidence,
            project_id="fixture",
            design_profile_id="explicit_axial_reference",
        )
        self.assertEqual(result["status"], "PASS")
        invalid = copy.deepcopy(metrics)
        del invalid["paired_population_policy"]
        with self.assertRaises(Exception):
            evaluate(
                invalid,
                evidence,
                project_id="fixture",
                design_profile_id="explicit_axial_reference",
            )


if __name__ == "__main__":
    unittest.main()
