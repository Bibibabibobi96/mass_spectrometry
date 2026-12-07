"""Independent recorded-field selection, with real software Store provenance."""

from __future__ import annotations

from contextlib import contextmanager
import copy
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from msplatform.applications.oa_source_assessment import (
    assess_source, hold_source_assessment, select_recorded_field_controls,
)
from msplatform.applications.oa_three_zone_design import compile_working_point_design
from msplatform.compute.api import calculate
from msplatform.assembly.models.oa_tof.physical_control import (
    BoundedControlPoolRequest, BoundedControlProposal, derive_bounded_control_pool,
)
from msplatform.assembly.models.oa_tof.real_field_selection import select_field_controls
from msplatform.assembly.models.oa_tof.real_field_sensitivity import STATE_NAMES, STATE_UNITS
from msplatform.inputs.oa_source_assessment import OaRealFieldSelectionRequest, OaSourceAssessmentRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_source_assessment import read_field_selection_rows
from msplatform.storage import ArtifactStore


def _json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8", newline="\n")
    return file_record(path)


class RealFieldSelectionTests(unittest.TestCase):
    @contextmanager
    def _fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / "store")
            state = root / "states.csv"
            rng = np.random.default_rng(42)
            with state.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=["particle_id", "event", "instrument_time_us",
                                                            *STATE_NAMES, "pulse_eligibility"])
                writer.writeheader()
                for i in range(1, 241):
                    values = rng.normal(size=6)
                    values[2] = i / 80
                    writer.writerow(dict(particle_id=i, event="pre_pulse_state", instrument_time_us=1.0,
                                         pulse_eligibility="eligible", **dict(zip(STATE_NAMES, values, strict=True))))
            source = assess_source(OaSourceAssessmentRequest(file_record(state), "source", "field-selection", 240,
                                                             bootstrap_replicates=4),
                                   artifact_store=store, budget_bytes=8000000)
            with hold_source_assessment(store, source["store_run_id"]) as (report, tables, reference):
                particle = next(row["particle_id"] for row in tables["state"].to_pylist()
                                if row["cohort_role"] == "optimization")
                source_state = file_record(Path(reference["report"]["path"]).parent / report["products"]["state"]["path"])
            author = Path(__file__).resolve().parents[4] / (
                "src/msplatform/components/single_reflection_oa_tof/config/experiments/three_zone_working_point.json")
            pool = derive_bounded_control_pool(compile_working_point_design(author), BoundedControlPoolRequest(
                request_id="recorded_controls", pool_id="paired_controls", adjustable_electrodes=("intermediate1", "intermediate2"),
                voltage_abs_bounds_v=dict(repeller=0., intermediate1=2., intermediate2=2., exit=0.),
                plane_abs_bounds_mm=dict(intermediate2=0., exit=0.),
                reflectron_abs_bounds=dict(u_r1_v=0., f_r2_v_per_mm=0.),
                proposals=tuple(BoundedControlProposal(name, dict(repeller=0., intermediate1=offset, intermediate2=0., exit=0.),
                    dict(intermediate2=0., exit=0.), dict(u_r1_v=0., f_r2_v_per_mm=0.)) for name, offset in (("a", 0.), ("b", 1.)))))
            pool_record = _json(root / "pool.json", pool)
            numerics = _json(root / "numerics.json", {"scope": "software_recorded_fixture_only"})
            field = _json(root / "field.json", {"scope": "declared_software_field_evidence_not_native"})
            observations = dict(schema_version=1, role="oa_paired_field_observations", source_id="source",
                                source_state=source_state, cohort_salt="field-selection", reference_particle_id=particle,
                                recorded_instrument_time_us=1.0, pool_sha256=pool_record["sha256"],
                                state_names=list(STATE_NAMES), state_units=list(STATE_UNITS), state_steps=[1.] * 6,
                                numerics=numerics, alternatives=[
                                    dict(alternative_id="a", field_evidence=field, plus_arrival_time_us=[10., 12., 10., 10., 10., 10.], minus_arrival_time_us=[10.] * 6),
                                    dict(alternative_id="b", field_evidence=field, plus_arrival_time_us=[13., 10., 10., 10., 10., 10.], minus_arrival_time_us=[10.] * 6),
                                ])
            request = OaRealFieldSelectionRequest(source["store_run_id"], pool_record,
                                                  _json(root / "pairs.json", observations), (1.,) * 6)
            yield root, store, request, observations

    def test_exact_original_scores_and_tie_break_on_one_ordered_pool(self):
        covariance = np.diag([1., 4., 9., 1., 1., 1.])
        bins = [dict(sample_count=count, covariance=covariance) for count in (2, 1)]
        gradients = [dict(alternative_id="a", time_gradient_us_per_state=[0., 1., 0., 0., 0., 0.]),
                     dict(alternative_id="b", time_gradient_us_per_state=[1.5, 0., 0., 0., 0., 0.])]
        result = select_field_controls(covariance_bins=bins, state_scale=[1.] * 6,
                                       gradients=gradients, alternative_ids=["a", "b"])
        self.assertEqual(result["unweighted_selection"], "a")
        self.assertEqual(result["source_whitened_selection"], "b")
        self.assertEqual([row["unweighted_score"] for row in result["rows"]], [1., 2.25])
        self.assertEqual([row["source_whitened_score"] for row in result["rows"]], [4., 2.25])
        gradients[1]["time_gradient_us_per_state"] = gradients[0]["time_gradient_us_per_state"]
        result = select_field_controls(covariance_bins=bins, state_scale=[1.] * 6,
                                       gradients=gradients[::-1], alternative_ids=["b", "a"])
        self.assertEqual(result["unweighted_selection"], "a")
        self.assertEqual([row["alternative_id"] for row in result["rows"]], ["b", "a"])

    def test_current_store_publication_is_typed_source_bound_and_not_authorization(self):
        with self._fixture() as (root, store, request, observations):
            before = {path: path.read_bytes() for path in root.glob("*.*")}
            with patch("msplatform.execution.run_session.RunSession.run_process", side_effect=AssertionError("no native")):
                result = calculate(request, artifact_store=store, budget_bytes=8000000)
            report_path = Path(result["report_path"])
            report = json.loads(report_path.read_text())
            self.assertEqual(report["role"], "oa_recorded_field_selection")
            self.assertEqual(report["evidence_tier"], "DEVELOPMENT_ONLY")
            self.assertFalse(report["research_authorization"])
            self.assertNotIn("stage_id", report)
            self.assertNotIn("scores", report)
            self.assertNotIn("pooled_source_covariance", report)
            self.assertEqual(report["source_reference"]["run_id"], request.source_run_id)
            rows = read_field_selection_rows(report_path.parent, report["scores_product"]).to_pylist()
            with hold_source_assessment(store, request.source_run_id) as (_, tables, _):
                bins = tables["covariance"].to_pylist()
                covariance = sum(row["sample_count"] * np.asarray(row["covariance"]).reshape(6, 6) for row in bins) / sum(row["sample_count"] for row in bins)
            for row, pair in zip(rows, observations["alternatives"], strict=True):
                gradient = (np.array(pair["plus_arrival_time_us"]) - pair["minus_arrival_time_us"]) / 2
                self.assertEqual(row["unweighted_score"], float(np.dot(gradient, gradient)))
                self.assertEqual(row["source_whitened_score"], float(gradient @ covariance @ gradient))
            self.assertEqual({path: path.read_bytes() for path in before}, before)
            manifest = json.loads((Path(result["store_run_path"]) / "run_manifest.json").read_text())
            self.assertEqual(len([name for name in manifest["files"] if name.startswith("results/") and name.endswith(".parquet")]), 1)
            self.assertFalse(any(name.endswith(("source_state.parquet", "source_covariance.parquet"))
                                 for name in manifest["files"]))
            product = report_path.parent / report["scores_product"]["path"]
            product.write_bytes(product.read_bytes() + b"tampered")
            with self.assertRaisesRegex(ValueError, "byte count"):
                read_field_selection_rows(report_path.parent, report["scores_product"])

    def test_wrong_hash_refuses_before_new_store_run(self):
        with self._fixture() as (_, store, request, _):
            invalid = copy.deepcopy(request.pool)
            invalid["sha256"] = "0" * 64
            altered = OaRealFieldSelectionRequest(request.source_run_id, invalid, request.paired_observations, request.state_scale)
            with patch.object(store, "begin_run", side_effect=AssertionError("must refuse before publication")):
                with self.assertRaises((ValueError, AssertionError)) as caught:
                    select_recorded_field_controls(altered, artifact_store=store, budget_bytes=8000000)
            self.assertNotIn("must refuse before publication", str(caught.exception))

    def test_source_cohort_clock_units_and_reordered_pool_refuse(self):
        with self._fixture() as (root, store, request, observations):
            for name, value in (("source_id", "foreign"), ("cohort_salt", "foreign"),
                                ("recorded_instrument_time_us", 2.), ("pool_sha256", "0" * 64),
                                ("state_units", ["mm"] * 6), ("alternatives", observations["alternatives"][::-1])):
                invalid = copy.deepcopy(observations)
                invalid[name] = value
                current = OaRealFieldSelectionRequest(request.source_run_id, request.pool,
                    _json(root / "invalid.json", invalid), request.state_scale)
                with self.subTest(name=name), patch.object(store, "begin_run", side_effect=AssertionError("no publication")):
                    with self.assertRaises(ValueError):
                        select_recorded_field_controls(current, artifact_store=store, budget_bytes=8000000)
            with self.assertRaises(Exception):
                select_recorded_field_controls(request, artifact_store=ArtifactStore(root / "foreign"), budget_bytes=8000000)

    def test_unrelated_state_file_reference_particle_and_field_bytes_refuse(self):
        with self._fixture() as (root, store, request, observations):
            wrong_source = root / "unrelated.parquet"
            wrong_source.write_bytes(Path(observations["source_state"]["path"]).read_bytes())
            with hold_source_assessment(store, request.source_run_id) as (_, tables, _):
                wrong_particle = next(row["particle_id"] for row in tables["state"].to_pylist()
                                      if row["cohort_role"] == "locked_test")
            for name, value in (("source_state", file_record(wrong_source)), ("reference_particle_id", wrong_particle)):
                invalid = copy.deepcopy(observations)
                invalid[name] = value
                current = OaRealFieldSelectionRequest(request.source_run_id, request.pool,
                    _json(root / "invalid.json", invalid), request.state_scale)
                with self.assertRaises(ValueError), patch.object(store, "begin_run", side_effect=AssertionError("no publication")):
                    select_recorded_field_controls(current, artifact_store=store, budget_bytes=8000000)
            Path(observations["alternatives"][0]["field_evidence"]["path"]).write_text("changed", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "byte count"), patch.object(store, "begin_run", side_effect=AssertionError("no publication")):
                select_recorded_field_controls(request, artifact_store=store, budget_bytes=8000000)

    def test_covariance_missing_asymmetric_or_indefinite_refuses(self):
        gradient = [dict(alternative_id=name, time_gradient_us_per_state=[1.] * 6) for name in ("a", "b")]
        invalid = [[], [dict(sample_count=1, covariance=np.eye(5))],
                   [dict(sample_count=1, covariance=np.diag([-1., 1., 1., 1., 1., 1.]))]]
        asymmetric = np.eye(6)
        asymmetric[0, 1] = 1.
        invalid.append([dict(sample_count=1, covariance=asymmetric)])
        for bins in invalid:
            with self.assertRaises(ValueError):
                select_field_controls(covariance_bins=bins, state_scale=[1.] * 6, gradients=gradient, alternative_ids=["a", "b"])

    def test_retired_selector_and_arbitrary_stage_writer_cannot_execute(self):
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))
        for leaf in ("paper1_j2_real_field_selection", "record_paper1_stage_evidence", "paper1_stage_evidence"):
            name = "msplatform.workflows.oa_tof_design." + leaf
            with tempfile.TemporaryDirectory() as outside:
                result = subprocess.run([sys.executable, "-I", "-m", name, "--help"], cwd=outside,
                                        capture_output=True, text=True, timeout=30, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(name, result.stderr)
            self.assertIn("No module named 'msplatform.workflows'", result.stderr)


if __name__ == "__main__":
    unittest.main()
