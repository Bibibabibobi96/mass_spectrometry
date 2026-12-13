"""Bounded tests for the explicit two-source axial scientific calculation."""

import csv
import json
import tempfile
import unittest
from dataclasses import asdict
from unittest.mock import patch
import numpy as np
from msplatform.storage import ArtifactStore
from msplatform.compute.api import calculate
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record
from msplatform.inputs.oa_source_assessment import (
    OaSourceAssessmentRequest,
    OaAxialFocusabilityRequest,
    parse_axial_designs,
)
from msplatform.applications.oa_source_assessment import (
    assess_source,
    hold_source_assessment,
)
from msplatform.results.oa_source_assessment import read_axial_rows
from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusSource
from pathlib import Path

from msplatform.assembly.models.oa_tof.axial_focusability import evaluate_axial_focusability
from msplatform.assembly.models.oa_tof.axial_focusability import AxialFocusDesign
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource, OuterGeometry
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry, InnerSolution


class AxialCalculationTests(unittest.TestCase):
    def test_explicit_calculation_matches_original_recorded_renderer(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / "store")
            runs = []
            raw = {}
            sources = []
            for k in range(2):
                table = root / f"source{k}.csv"
                with table.open("w", encoding="utf-8", newline="") as stream:
                    w = csv.DictWriter(
                        stream,
                        fieldnames=[
                            "particle_id",
                            "event",
                            "sample_index",
                            "instrument_time_us",
                            "x_mm",
                            "y_mm",
                            "z_mm",
                            "vx_mm_per_us",
                            "vy_mm_per_us",
                            "vz_mm_per_us",
                            "survival_status",
                        ],
                    )
                    w.writeheader()
                    for i in range(1, 241):
                        z = -61 + (i - 120) / 200
                        w.writerow(
                            {
                                "event": "pre_pulse_time_series_state",
                                "instrument_time_us": 1.0,
                                "x_mm": 0.0,
                                "y_mm": 0.0,
                                "vx_mm_per_us": 0.0,
                                "vy_mm_per_us": 0.0,
                                "particle_id": i,
                                "sample_index": 1,
                                "survival_status": "alive",
                                "z_mm": z,
                                "vz_mm_per_us": 0.01 + 0.0001 * z + (i % 5) * 0.00001 * (k + 1),
                            }
                        )
                raw[table] = table.read_bytes()
                published = assess_source(
                    OaSourceAssessmentRequest(
                        file_record(table),
                        f"source_{k}",
                        "c2-test",
                        240,
                        time_series_sample_index=1,
                        bootstrap_replicates=10,
                    ),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
                runs.append(published["store_run_id"])
                with hold_source_assessment(store, runs[-1]) as (report, tables, _):
                    state = tables["state"]
                    sources.append(
                        AxialFocusSource(
                            report["source_id"],
                            state["particle_id"].to_numpy(),
                            state["z_mm"].to_numpy(),
                            state["vz_m_per_s"].to_numpy(),
                            np.asarray(state["cohort_role"].to_pylist()),
                            report["selected_model"]["degree"],
                            100.0,
                            1.498375640839315,
                        )
                    )
            source = AffineSource.from_velocity(
                mass_to_charge_th=100.0,
                center_extraction_position_mm=1.498375640839315,
                center_velocity_m_per_s=-2.9323518410018137,
                velocity_slope_m_per_s_per_mm=228.80604377795845,
            )
            designs = tuple(
                AxialFocusDesign(
                    source,
                    OuterGeometry(3.25, 17.0, 0.3, 250.0, 2000.0),
                    ReflectronGeometry(120.0, 96.1563, 600.0, 600.0),
                    InnerSolution(1701.7426470171715, 9.880402594968652, -1.0391326394747527),
                    eta,
                    np.asarray(scale),
                )
                for eta, scale in ((False, [50.0, 1.0]), (True, [50.0, 1.0, 0.2]))
            )
            document = dict(
                schema_version=1,
                role="oa_axial_focusability_designs",
                mass_to_charge_th=100.0,
                designs=[asdict(x) for x in designs],
            )
            for d in document["designs"]:
                d["parameter_scale"] = d["parameter_scale"].tolist()
            designs = parse_axial_designs(json.loads(json.dumps(document)))
            expected = evaluate_axial_focusability(sources, designs, bootstrap_replicates=10)
            authored = root / "expected_designs.json"
            write_json_atomic(authored, document, allow_nan=False)
            forbidden_temp = root / "ambient-temp-must-not-be-used"
            with patch.object(tempfile, "tempdir", str(forbidden_temp)):
                result = calculate(
                    OaAxialFocusabilityRequest(*runs, designs, 100.0, bootstrap_replicates=10),
                    artifact_store=store,
                    budget_bytes=8000000,
                )
            self.assertFalse(forbidden_temp.exists())
            published_designs = Path(result["store_run_path"]) / "inputs/designs.json"
            self.assertEqual(published_designs.read_bytes(), authored.read_bytes())
            report = json.loads(Path(result["report_path"]).read_text())
            rows = read_axial_rows(Path(result["report_path"]).parent, report["rows_product"]).to_pylist()
            self.assertEqual(report["conclusion"], expected["conclusion"])
            self.assertEqual(report["failures"], expected["failures"])

            def compare(actual, expected):
                if isinstance(expected, dict):
                    for key, value in expected.items():
                        compare(actual[key], value)
                    self.assertTrue(all(actual[k] is None for k in actual.keys() - expected.keys()))
                elif isinstance(expected, (list, tuple)):
                    self.assertEqual(len(actual), len(expected))
                    for a, b in zip(actual, expected, strict=True):
                        compare(a, b)
                else:
                    self.assertEqual(actual, expected)

            # Arrow union structs add null-only fields to the other architecture;
            # every original scalar and complete locked-array element is exact.
            compare(rows, expected["metrics"]["rows"])
            self.assertEqual({k: v for k, v in expected["metrics"].items() if k != "rows"}, report["metrics"])
            self.assertFalse(report["research_authorization"])
            self.assertNotIn("rows", report["metrics"])
            self.assertNotIn("stage_id", report)
            self.assertEqual(len(rows), 4)
            self.assertEqual(raw, {p: p.read_bytes() for p in raw})
            with self.assertRaises(ValueError):
                OaAxialFocusabilityRequest(*runs, tuple(reversed(designs)), 100.0)
            with self.assertRaises(ValueError):
                OaAxialFocusabilityRequest(*runs, designs, 524.0)
            with self.assertRaises(ValueError):
                evaluate_axial_focusability(sources[:1], designs, bootstrap_replicates=10)
            with self.assertRaises(ValueError):
                evaluate_axial_focusability(sources, designs, bootstrap_replicates=0)
            document["schema_version"] = 2
            with self.assertRaises(ValueError):
                parse_axial_designs(document)
