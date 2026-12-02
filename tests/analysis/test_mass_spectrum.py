"""Pure paired spectral estimates preserve the recorded numerical witness."""
import base64
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from msplatform.analysis.spectra.mass_spectrum import compute_mass_spectrum_tables
from msplatform.results.historical_mass_spectrum import read_mass_spectrum_inputs


class MassSpectrumTablesTests(unittest.TestCase):
    def test_generic_pair_labels_and_original_inputs_are_preserved(self):
        species, selected = [], {}
        for index, center in enumerate((2., 3., 4.)):
            name = f"species{index}"
            species.append(dict(species_id=name, mass_amu=center**2, charge_state=1,
                                mz=center**2, particle_count=4, relative_abundance=1.))
            selected[name] = {}
            for label, offset in (("reference", 0.), ("candidate", 0.01)):
                selected[name][label] = pd.DataFrame({
                    "particle_id": [2**53 + 1, 2**53 + 2, 2**53 + 3],
                    "tof_us": np.array([center - .1, center, center + .1]) + offset,
                    "detector_x_mm": [-1., 0., 1.], "detector_y_mm": [0., 0., 0.],
                })
        result = compute_mass_spectrum_tables(species, selected,
                                               solver_order=("reference", "candidate"))
        summary = result["species"]
        self.assertEqual(len(result["particles"]), 18)
        self.assertEqual(summary.detected.tolist(), [3] * 6)
        self.assertEqual(summary.transmission.tolist(), [.75] * 6)
        np.testing.assert_allclose(summary.mean_tof_difference_right_minus_left_ns, 10., atol=1e-12)
        for frames in selected.values():
            for frame in frames.values():
                self.assertNotIn("calibrated_mz", frame)
                self.assertEqual(frame.particle_id.tolist(), [2**53 + 1, 2**53 + 2, 2**53 + 3])

    def test_original_frozen_witness_matches_all_table_estimates_exactly(self):
        fixture = Path(__file__).resolve().parents[1] / "components" / "single_reflection_oa_tof_mass_analyzer" / "fixtures" / "tof_mass_spectrum_old_witness.json"
        witness = json.loads(fixture.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name, record in witness["inputs"].items():
                (root / name).write_bytes(base64.b64decode(record["base64"], validate=True))
            inputs = read_mass_spectrum_inputs(root / "mode.json", root, root / "simion.csv",
                                               root / "resolved_geometry.json")
            species = inputs["mode"]["species"]
            simion = inputs["simion_particles"]
            selected = {item["species_id"]: {
                "COMSOL": inputs["comsol_particles"][item["species_id"]],
                "SIMION": simion[np.isclose(simion.mass_amu, item["mass_amu"], rtol=0, atol=1e-9)
                                  & (simion.charge_state == item["charge_state"]) & simion.hit],
            } for item in species}
            result = compute_mass_spectrum_tables(species, selected, solver_order=("COMSOL", "SIMION"))
        expected = witness["result"]
        self.assertEqual(result["calibration"], expected["calibration"])
        self.assertEqual(result["fit_samples"], expected["analysis_metadata"]["fit_samples"])
        for kind, renames in (("species", {
                "simion_minus_comsol_mean_tof_ns": "mean_tof_difference_right_minus_left_ns"}),
                ("peak_shape_comparisons", {"comsol_particles": "left_particles",
                "simion_particles": "right_particles",
                "simion_minus_comsol_mean_tof_ns": "mean_tof_difference_right_minus_left_ns"})):
            pd.testing.assert_frame_equal(result[kind], pd.DataFrame(expected[kind]).rename(columns=renames),
                                          check_exact=True)
