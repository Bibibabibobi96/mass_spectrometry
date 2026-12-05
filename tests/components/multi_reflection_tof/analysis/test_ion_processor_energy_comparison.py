"""Pure descriptive energy comparison; no statistical acceptance is invented."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.results.mr_bunch_source import bunch_source_state_schema
from msplatform.contracts.particle_state import write_component_particle_state_csv, load_component_particle_state_csv
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.results.mr_interface_energy import compare_measured_exit_energy
from msplatform.io.manifest_records import file_record


class IonProcessorEnergyComparisonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        witness_path = Path(__file__).parents[1] / 'fixtures/mr_measured_source_old_witness.json'
        artifacts = json.loads(witness_path.read_text(encoding='utf-8'))['stages']['population']['artifacts']
        for name in ('component_particle_state.csv', 'source_census.csv', 'upstream_clock_authority.json'):
            evidence = artifacts[name]
            payload = base64.b64decode(evidence['base64'], validate=True)
            self.assertEqual(hashlib.sha256(payload).hexdigest(), evidence['sha256'])
            (self.root / name).write_bytes(payload)
        self.source = self.root / 'component_particle_state.csv'
        self.rows = load_component_particle_state_csv(self.source).rows
        self.receipt_path = self.root / 'component_exit_receipt.json'
        self.receipt = dict(schema_version=2, role='ion_processor_component_exit_export', status='prepared',
            source_project='ion_processor', source_instance_id='processor_a', target_instance_id='analyzer_b',
            frame_id='mr_frame.v2', clock_epoch_id='ion_processor_epoch_zero_v1',
            inputs={'clock_authority': self._identity(self.root / 'upstream_clock_authority.json')},
            counts=dict(source=3, transferred=2, not_transferred=1),
            transferred_particle_ids=[1, 7], lost_particle_ids=[9],
            observation_surface=dict(center_mm=[0, -55, 0], normal=[0, 0, -1]),
            outputs=dict(component_states=self._identity(self.source),
                         mother_census=self._identity(self.root / 'source_census.csv')))
        self._write(self.receipt_path, self.receipt)
        self.reference = self.root / "reference"
        self.reference.mkdir()
        self._write(self.reference / "run_manifest.json", {"status": "synthetic_fixture"})
        self.provider = self.reference / "provider.json"
        self._write(self.provider, {"mrtof_projection": {"target_axial_energy_per_charge_v": 4372.010347796}})
        self.states = self.reference / "states.parquet"
        rows = [
            dict(particle_id=ion, tob_us=0.0, mass_th=524.0, charge_e=1, kinetic_energy_ev=energy,
                x_mm=0.0, y_mm=-55.0, z_mm=0.0, direction_x=0.0, direction_y=1.0, direction_z=0.0)
            for ion, energy in ((7, 5.2), (64, 5.5))
        ]
        pq.write_table(pa.Table.from_pylist(rows, schema=bunch_source_state_schema()), self.states)
        self.reference_source = self.reference / "source.json"
        self._write(self.reference_source, {"expected_particle_ids": [7, 64], "particle_count": 2,
                                         "state_table": self._identity(self.states),
                                         "release_energy_distribution": {"kind": "gaussian", "sigma_ev": .15}})
        self.log = self.reference / "flight.log"
        self.log.write_text("\n".join(
            f"MRTOF_EVENT accelerator_geometric_exit ion={particle} localization=linear_bracket t_us=1.5 x_mm=0 y_mm=-55 z_mm=0 vx_mm_us=0 vy_mm_us={vy} vz_mm_us={vz}"
            for particle, vy, vz in ((7, 1.4, -40), (64, 1.5, -40.2))) + "\n", encoding="utf-8")
        self.paths = {"simion/accelerator_provider_runtime_receipt.json": self.provider,
                      "simion/bunch_source_receipt.json": self.reference_source,
                      "logs/native_two_prism_flight.log": self.log}

    @staticmethod
    def _write(path, document):
        path.write_text(json.dumps(document), encoding='utf-8')

    @staticmethod
    def _identity(path):
        return file_record(path)

    def _compare(self) -> dict:
        with patch("msplatform.results.mr_interface_energy.verified_reference",
                   side_effect=lambda run, name: self.paths[name]):
            return compare_measured_exit_energy(self.receipt_path, self.reference)

    def test_retired_matching_writer_is_absent(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.assembly.ip_mr_handoff'))

    def test_axis_total_census_and_reference_distinction(self) -> None:
        before = self.source.read_bytes()
        report = self._compare()
        self.assertEqual(report["ip_counts"], {"source": 3, "transferred": 2, "not_transferred": 1})
        self.assertEqual(report["ip_not_transferred_particle_ids"], [9])
        self.assertEqual(report["ip_transferred_particle_ids"], [1, 7])
        self.assertIsNone(report["centroid_match_accepted"])
        measured = report["ip_exit"]["directional_energy"]
        expected = kinetic_energy_ev(524, 0, 0, -37800)
        self.assertEqual(measured["z"]["mean"], expected)
        self.assertNotEqual(report["ip_exit"]["total_energy"]["mean"], expected)
        self.assertEqual(report["centroid_residual_to_target"], expected-4372.010347796)
        self.assertNotEqual(report["centroid_residual_to_target"], report["centroid_residual_to_reference_oa_mean"])
        self.assertEqual(report["reference_oa"]["counts"], {"source": 2, "geometric_exit": 2})
        self.assertAlmostEqual(report["reference_oa"]["source_release_total_energy_per_charge"]["population_sigma"], .15)
        self.assertEqual(report["reference_oa"]["exit"]["velocity"]["z"]["mean"], -40100)
        self.assertEqual(report["total_energy_centroid_difference_to_reference_oa"],
                         report["ip_exit"]["total_energy"]["mean"]-report["reference_oa"]["exit"]["total_energy"]["mean"])
        self.assertEqual(report["directional_energy_centroid_difference_to_reference_oa"]["y"],
                         measured["y"]["mean"]-report["reference_oa"]["exit"]["directional_energy"]["y"]["mean"])
        self.assertIsNone(report["nominal_total_energy_target"]["value"])
        self.assertIn("undefined", report["nominal_total_energy_target"]["status"])
        self.assertFalse(report["electrostatic_energy_reference"]["potential_difference_compensated"])
        self.assertIn("historical_OA", report["target_basis"])
        self.assertIn("no tolerance or acceptance", report["matching_criterion"])
        self.assertTrue(any("not a mismatch" in caveat for caveat in report["caveats"]))
        self.assertEqual(self.source.read_bytes(), before)

    def test_wrong_direction_and_changed_source_bytes_rejected(self) -> None:
        self.rows[0]["velocity_z_m_s"] *= -1
        write_component_particle_state_csv(self.source, self.rows)
        self.receipt["outputs"]["component_states"] = self._identity(self.source)
        self._write(self.receipt_path, self.receipt)
        with self.assertRaisesRegex(ValueError, "negative-z"):
            self._compare()
        self.source.write_bytes(self.source.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self._compare()

    def test_missing_reference_exit_rejected(self) -> None:
        self.log.write_text(self.log.read_text().splitlines()[0] + "\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "geometric-exit IDs"):
            self._compare()

    def test_incomplete_upstream_census_rejected(self) -> None:
        self.receipt["counts"]["source"] = 2
        self._write(self.receipt_path, self.receipt)
        with self.assertRaisesRegex(ValueError, "mother census"):
            self._compare()

    def test_per_charge_energy_uses_primary_velocity_not_total_scalar(self) -> None:
        rows = self.rows
        for row in rows:
            row["charge_state"] = 2
            row["mass_to_charge_Th"] = 262
        write_component_particle_state_csv(self.source, rows)
        self.receipt["outputs"]["component_states"] = self._identity(self.source)
        self._write(self.receipt_path, self.receipt)
        report = self._compare()
        self.assertEqual(report["ip_exit"]["directional_energy"]["z"]["mean"], kinetic_energy_ev(524, 0, 0, -37800)/2)
        self.assertEqual(report["ip_exit"]["velocity"]["z"]["mean"], -37800)


if __name__ == "__main__":
    unittest.main()
