from __future__ import annotations

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from dataclasses import replace
from msplatform.analysis.oa_connector_residual import compare_connector_residuals, DEFAULT_ROLE_UPPER_BOUNDS
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts

def compare_connector_gap_sources(*, first, second, cohort_salt, **kwargs):
    def roles(source):
        return {row.particle_id: row.role for row in assign_detector_blind_cohorts(
            source.particle_ids, salt=cohort_salt, role_upper_bounds=DEFAULT_ROLE_UPPER_BOUNDS
        )}
    return compare_connector_residuals(first=first, second=second, cohort_salt=cohort_salt,
                                       first_roles=roles(first), second_roles=roles(second), **kwargs)
from msplatform.results.oa_recorded_connector_source import hold_connector_source_records
from msplatform.inputs.oa_connector_residual import (
    ConnectorResidualArm,
    OaConnectorResidualPairRequest,
    OaConnectorResidualTripletRequest,
    parse_connector_residual_request,
)
from msplatform.applications.oa_connector_residual import (
    compare_recorded_connector_pair,
    compare_recorded_connector_triplet,
)
from msplatform.results.oa_recorded_working_point import PROJECT, MODE
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.results.oa_pre_pulse_source import load_frozen_pre_pulse_source, load_recorded_pre_pulse_checkpoint
from msplatform.storage import ArtifactStore


def load_governed_source(*, state_path, receipt_path, mother_count, screened_count, sample_index):
    with hold_connector_source_records(
        file_record(state_path),
        file_record(receipt_path),
        checkpoint_kind="pulse_disabled_time_series",
        mother_count=mother_count,
        screened_count=screened_count,
        sample_index=sample_index,
    ) as observed:
        assert observed["research_authorization"] is False
        return observed["source"]


def load_fixed_pulse_checkpoint_source(*, state_path, summary_path, run_manifest_path, mother_count, screened_count):
    with hold_connector_source_records(
        file_record(state_path),
        file_record(run_manifest_path),
        checkpoint_kind="integration_fixed_pulse",
        mother_count=mother_count,
        screened_count=screened_count,
        summary_record=file_record(summary_path),
    ) as observed:
        assert observed["research_authorization"] is False
        return observed["source"]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


class ConnectorGapResidualTests(unittest.TestCase):
    def _source(self, root: Path, name: str, *, residual_scale: float) -> tuple[Path, Path]:
        state_path = root / f"{name}_states.csv"
        receipt_path = root / f"{name}_receipt.json"
        generator = np.random.default_rng(20260825)
        fields = [
            "particle_id",
            "event",
            "sample_index",
            "instrument_time_us",
            "actual_instrument_time_us",
            "x_mm",
            "y_mm",
            "z_mm",
            "vx_mm_per_us",
            "vy_mm_per_us",
            "vz_mm_per_us",
            "kinetic_energy_eV",
            "survival_status",
        ]
        with state_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for particle_id in range(1, 257):
                z_mm = -62.0 + particle_id / 256.0
                noise_m_per_s = generator.normal(scale=residual_scale)
                vz_m_per_s = 25.0 + 85.0 * z_mm + 3.0 * z_mm * z_mm + noise_m_per_s
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "pre_pulse_time_series_state",
                        "sample_index": 3,
                        "instrument_time_us": 44.0,
                        "actual_instrument_time_us": 44.0,
                        "x_mm": -69.0,
                        "y_mm": 0.0,
                        "z_mm": z_mm,
                        "vx_mm_per_us": 4.0,
                        "vy_mm_per_us": 0.0,
                        "vz_mm_per_us": vz_m_per_s / 1000.0,
                        "kinetic_energy_eV": 10.0,
                        "survival_status": "alive",
                    }
                )
        receipt_path.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "role": "rf_oatof_pre_pulse_time_series_screening_receipt",
                    "status": "success",
                    "pulse_disabled": True,
                    "outputs": {"states": {"sha256": _sha256(state_path)}},
                    "sample_census": [
                        {"sample_index": 1, "alive_count": 256, "missing_count": 0},
                        {"sample_index": 2, "alive_count": 256, "missing_count": 0},
                        {"sample_index": 3, "alive_count": 256, "missing_count": 0},
                    ],
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return state_path, receipt_path

    def test_compares_locked_axial_residuals_without_detector_outcomes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_state, first_receipt = self._source(root, "gap0", residual_scale=8.0)
            second_state, second_receipt = self._source(root, "gap51", residual_scale=2.0)
            first = load_governed_source(
                state_path=first_state, receipt_path=first_receipt, mother_count=256, screened_count=256, sample_index=3
            )
            second = load_governed_source(
                state_path=second_state,
                receipt_path=second_receipt,
                mother_count=256,
                screened_count=256,
                sample_index=3,
            )
            result = compare_connector_gap_sources(
                first=first, second=second, cohort_salt="gap-residual-test", bootstrap_replicates=200, bootstrap_seed=71
            )
            self.assertEqual(result["qualification"], "DETECTOR_BLIND_SOURCE_ONLY")
            self.assertGreaterEqual(result["cohort"]["common_locked_test_count"], 32)
            self.assertLess(
                result["paired_locked_axial_residual"]["second_rms_m_per_s"],
                result["paired_locked_axial_residual"]["first_rms_m_per_s"],
            )
            self.assertLess(result["paired_locked_axial_residual"]["second_minus_first_mse_m2_per_s2"]["upper_95"], 0.0)
            self.assertIn("transmission", result["claims_prohibited"][0])

    def test_rejects_receipt_that_enables_pulse(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path, receipt_path = self._source(root, "bad", residual_scale=1.0)
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["pulse_disabled"] = False
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "pulse-disabled"):
                load_governed_source(
                    state_path=state_path,
                    receipt_path=receipt_path,
                    mother_count=256,
                    screened_count=256,
                    sample_index=3,
                )

    def _fixed_checkpoint(self, root: Path, name: str, *, residual_scale: float) -> tuple[Path, Path, Path]:
        owned = root / name
        results = owned / "results"
        results.mkdir(parents=True)
        state_path = results / "single_flight_particle_checkpoints.csv"
        summary_path = owned / "summary.json"
        manifest_path = owned / "run_manifest.json"
        generator = np.random.default_rng(20260826)
        fields = [
            "particle_id",
            "event",
            "instrument_time_us",
            "x_mm",
            "y_mm",
            "z_mm",
            "vx_mm_per_us",
            "vy_mm_per_us",
            "vz_mm_per_us",
            "kinetic_energy_eV",
            "pulse_eligibility",
        ]
        with state_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            for particle_id in range(1, 257):
                z_mm = -62.0 + particle_id / 256.0
                vz_m_per_s = 25.0 + 85.0 * z_mm + 3.0 * z_mm * z_mm + generator.normal(scale=residual_scale)
                writer.writerow(
                    {
                        "particle_id": particle_id,
                        "event": "pre_pulse_state",
                        "instrument_time_us": 44.0,
                        "x_mm": -69.0,
                        "y_mm": 0.0,
                        "z_mm": z_mm,
                        "vx_mm_per_us": 4.0,
                        "vy_mm_per_us": 0.0,
                        "vz_mm_per_us": vz_m_per_s / 1000.0,
                        "kinetic_energy_eV": 10.0,
                        "pulse_eligibility": "eligible",
                    }
                )
        ids = list(range(1, 257))
        ids_sha = hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode("utf-8")).hexdigest().upper()
        summary_path.write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "role": "rf_oatof_simion_single_flight_summary",
                    "status": "success",
                    "pulse_effective_time_us": 44.0,
                    "census": {"launched": 256, "pre_pulse_state": 256},
                    "observed_cohort_authority": {
                        "source_release": {
                            "ordered_particle_ids": ids,
                            "count": 256,
                            "ordered_particle_id_sha256": ids_sha,
                        },
                        "pre_pulse_state": {"count": 256},
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        manifest_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "role": "simulation_run_manifest",
                    "status": "success",
                    "outputs": [{"path": str(state_path), "sha256": _sha256(state_path)}],
                    "inputs": {
                        "mother_particle_source": {"sha256": "A" * 64},
                        "three_zone_t5_candidate": {"sha256": "B" * 64},
                        "resolved_source_contract": {"sha256": "C" * 64},
                        "resolved_region_field_contract": {"sha256": "D" * 64},
                        "resolved_single_flight_execution_profile": {"sha256": "E" * 64},
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        return state_path, summary_path, manifest_path

    def test_compares_fixed_integration_pulse_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_paths = self._fixed_checkpoint(root, "gap0", residual_scale=8.0)
            second_paths = self._fixed_checkpoint(root, "gap51", residual_scale=2.0)
            first = load_fixed_pulse_checkpoint_source(
                state_path=first_paths[0],
                summary_path=first_paths[1],
                run_manifest_path=first_paths[2],
                mother_count=256,
                screened_count=256,
            )
            second = load_fixed_pulse_checkpoint_source(
                state_path=second_paths[0],
                summary_path=second_paths[1],
                run_manifest_path=second_paths[2],
                mother_count=256,
                screened_count=256,
            )
            result = compare_connector_gap_sources(
                first=first,
                second=second,
                cohort_salt="fixed-pulse-gap-residual-test",
                bootstrap_replicates=200,
                bootstrap_seed=71,
            )
            self.assertEqual(result["arms"][0]["checkpoint"]["kind"], "integration_fixed_pulse")
            self.assertLess(
                result["paired_locked_axial_residual"]["second_rms_m_per_s"],
                result["paired_locked_axial_residual"]["first_rms_m_per_s"],
            )

    def test_rejects_fixed_checkpoint_with_different_screened_ids(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first_paths = self._fixed_checkpoint(root, "gap0", residual_scale=8.0)
            second_paths = self._fixed_checkpoint(root, "gap51", residual_scale=2.0)
            summary = json.loads(second_paths[1].read_text(encoding="utf-8"))
            summary["observed_cohort_authority"]["source_release"]["ordered_particle_ids"][-1] = 999
            ids = summary["observed_cohort_authority"]["source_release"]["ordered_particle_ids"]
            summary["observed_cohort_authority"]["source_release"]["ordered_particle_id_sha256"] = (
                hashlib.sha256(json.dumps(ids, separators=(",", ":")).encode("utf-8")).hexdigest().upper()
            )
            second_paths[1].write_text(json.dumps(summary), encoding="utf-8")
            load_fixed_pulse_checkpoint_source(
                state_path=first_paths[0],
                summary_path=first_paths[1],
                run_manifest_path=first_paths[2],
                mother_count=256,
                screened_count=256,
            )
            with self.assertRaisesRegex(ValueError, "source-release cohort"):
                load_fixed_pulse_checkpoint_source(
                    state_path=second_paths[0],
                    summary_path=second_paths[1],
                    run_manifest_path=second_paths[2],
                    mother_count=256,
                    screened_count=256,
                )

    def _seal(self, root, name, *, gap, scale, kind="integration_fixed_pulse", matched=True, mother_count=5000):
        if kind == "integration_fixed_pulse":
            state, summary, manifest = self._fixed_checkpoint(root, name, residual_scale=scale)
            owned = manifest.parent
            doc = json.loads(summary.read_text())
            doc.update(schema_version=3, software_fixture=True)
        else:
            owned = root / name
            results = owned / "results"
            results.mkdir(parents=True)
            raw, receipt = self._source(root, name, residual_scale=scale)
            state = results / "pre_pulse_time_series_states.csv"
            raw.replace(state)
            receipt_record = results / "pre_pulse_time_series_screening_receipt.json"
            receipt.replace(receipt_record)
            summary = owned / "summary.json"
            manifest = owned / "run_manifest.json"
            doc = dict(
                schema_version=1, role="rf_oatof_simion_single_flight_summary", status="success", software_fixture=True
            )
        summary.write_text(json.dumps(doc))
        inputs = owned / "inputs"
        inputs.mkdir()
        mother = inputs / "mother_particle_source.csv"
        mother.write_text("particle_id\n" + "".join(str(i) + "\n" for i in range(1, mother_count + 1)))
        schedule = dict(
            schema_version=1,
            role="rf_oatof_resolved_single_flight_pulse_schedule",
            pulse_effective_time_us=44.0 if matched else 44.1,
            layout_profile_id="three-zone",
            source_state_sha256="E" * 64,
        )
        (inputs / "pulse_schedule.json").write_text(json.dumps(schedule))
        (inputs / "resolved_connection.json").write_text(
            json.dumps(dict(schema_version=1, role="resolved_connection_do_not_edit", connector=dict(length_mm=gap)))
        )
        for role in (
            "three_zone_t5_candidate",
            "resolved_source_contract",
            "resolved_region_field_contract",
            "resolved_single_flight_execution_profile",
        ):
            (inputs / (role + ".json")).write_text(json.dumps(dict(software_fixture=True, identity=role)))
        if kind == "pulse_disabled_time_series":
            value = json.loads(receipt_record.read_text())
            value["schema_version"] = 1
            value["identities"] = dict(
                mother_particle_source_sha256=file_record(mother)["sha256"],
                ordered_particle_id_sha256="B" * 64,
                source_profile_id="s1",
                layout_profile_id="three-zone",
                architecture_generation_id="three-zone-v1",
                candidate_sha256="C" * 64,
                time_integration_profile_id="dt40",
                field_profile_id="real-pa",
                region_field_semantic_sha256="D" * 64,
                frontend_grid_profile_id="frontend-z005",
                oatof_numerical_profile_id="mesh",
                trajectory_quality_profile_id="tqual-8",
            )
            for census in value["sample_census"]:
                census["instrument_time_us"] = 44.0
            value.update(
                sample_times_us=[44.0, 44.0, 44.0],
                rf_time_grid=dict(
                    grid_origin_us=44.0, frequency_hz=1100000.0, rf_steps_per_period=40, waveform="cosine"
                ),
            )
            receipt_record.write_text(json.dumps(value))
        inputs_records = {path.stem: file_record(path) for path in inputs.iterdir()}
        (owned / "run_config.json").write_text(
            json.dumps(
                dict(
                    run_id=name,
                    project=PROJECT,
                    mode=MODE,
                    software_fixture=True,
                    inputs={name: record["path"] for name, record in inputs_records.items()},
                )
            )
        )
        outputs = [file_record(summary), file_record(state)] + (
            [] if kind == "integration_fixed_pulse" else [file_record(receipt_record)]
        )
        manifest.write_text(
            json.dumps(
                dict(
                    schema_version=2,
                    role="simulation_run_manifest",
                    status="success",
                    run_id=name,
                    project=PROJECT,
                    mode=MODE,
                    run_config=file_record(owned / "run_config.json"),
                    inputs=inputs_records,
                    outputs=outputs,
                )
            )
        )
        return ConnectorResidualArm(
            file_record(manifest), gap, mother_count, 256, kind, 3 if kind == "pulse_disabled_time_series" else None
        )

    def _triplet(self, root, *, kind="integration_fixed_pulse", matched=True):
        return OaConnectorResidualTripletRequest(
            tuple(
                self._seal(root, name, gap=gap, scale=scale, kind=kind, matched=matched or index != 1)
                for index, (name, gap, scale) in enumerate(
                    (("gap0", 0.0, 8.0), ("gap51", 51.2, 4.0), ("gap102", 102.4, 2.0))
                )
            ),
            kind,
            "triplet-fixed-pulse-test",
            100,
            71,
        )

    def _publish(self, request, root):
        result = compare_recorded_connector_triplet(
            request, artifact_store=ArtifactStore(root / "store"), budget_bytes=8000000
        )
        return result, json.loads(Path(result["report_path"]).read_text())

    def test_triplet_publishes_diagnostic_without_research_approval(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = self._triplet(root)
            before = {
                p: p.read_bytes()
                for arm in request.arms
                for p in Path(arm.manifest["path"]).parent.rglob("*")
                if p.is_file()
            }
            result, report = self._publish(request, root)
            self.assertTrue(report["scientific_checks_passed"])
            self.assertFalse(report["research_authorization"])
            self.assertEqual(len(report["metrics"]["adjacent_locked_residual_comparisons"]), 2)
            self.assertTrue(report["metrics"]["all_full_mother_denominators_retained"])
            self.assertNotIn("stage_id", report)
            self.assertFalse(any(Path(result["store_run_path"]).rglob("stage_report.json")))
            self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_triplet_records_an_explicit_blind_partition(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = replace(
                self._triplet(root),
                role_upper_bounds=(
                    ("development", 0.40),
                    ("validation", 0.55),
                    ("optimization", 0.65),
                    ("locked_test", 1.0),
                ),
            )
            _, report = self._publish(request, root)
            self.assertTrue(report["scientific_checks_passed"])
            self.assertEqual(report["metrics"]["cohort_partition"]["role_upper_bounds"]["locked_test"], 1.0)

    def test_triplet_fails_closed_for_mixed_checkpoint_modes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request = self._triplet(root)
            arms = list(request.arms)
            arms[1] = replace(arms[1], checkpoint_kind="pulse_disabled_time_series", sample_index=3)
            _, report = self._publish(replace(request, arms=tuple(arms)), root)
            self.assertFalse(report["scientific_checks_passed"])
            self.assertIn("uniform checkpoint kind", " ".join(report["failures"]))

    def test_triplet_accepts_pre_pulse_equivalent_time_series(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, report = self._publish(self._triplet(root, kind="pulse_disabled_time_series"), root)
            self.assertTrue(report["scientific_checks_passed"])
            self.assertTrue(
                all(
                    arm["source_mode"] == "PRE_PULSE_EQUIVALENT_TIME_SERIES" and "mode_equivalence" in arm
                    for arm in report["metrics"]["arms"]
                )
            )

    def test_triplet_rejects_time_series_not_at_resolved_epoch(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, report = self._publish(self._triplet(root, kind="pulse_disabled_time_series", matched=False), root)
            self.assertFalse(report["scientific_checks_passed"])
            self.assertIn("resolved pulse epoch", " ".join(report["failures"]))

    def test_full_checkpoint_selection_preserves_strict_reader_and_original_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, summary, manifest = self._fixed_checkpoint(root, "full", residual_scale=2.0)
            original = load_frozen_pre_pulse_source(state)
            content = state.read_text()
            row = content.splitlines()[1].replace("pre_pulse_state", "detector_crossing")
            state.write_text(content + row + "\n")
            before = state.read_bytes()
            with self.assertRaises(ValueError):
                load_frozen_pre_pulse_source(state)
            with guarded_input_records((file_record(state),)):
                selected = load_recorded_pre_pulse_checkpoint(state)
                np.testing.assert_array_equal(original.state, selected.state)
                np.testing.assert_array_equal(original.particle_ids, selected.particle_ids)
            self.assertEqual(before, state.read_bytes())
            state.write_text(content.splitlines()[0] + "\n" + row + "\n")
            with self.assertRaisesRegex(ValueError, "no pre_pulse_state"):
                load_recorded_pre_pulse_checkpoint(state)
            state.write_text(content + content.splitlines()[1] + "\n")
            with self.assertRaisesRegex(ValueError, "unique positive"):
                load_recorded_pre_pulse_checkpoint(state)
            lines = content.splitlines()
            fields = lines[2].split(",")
            fields[2] = "44.1"
            lines[2] = ",".join(fields)
            state.write_text("\n".join(lines) + "\n")
            with self.assertRaisesRegex(ValueError, "share one instrument time"):
                load_recorded_pre_pulse_checkpoint(state)

    def test_pair_current_store_and_source_tamper_are_distinct(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            left = self._seal(root, "left", gap=0.0, scale=8.0, mother_count=256)
            right = self._seal(root, "right", gap=51.2, scale=2.0, mother_count=256)
            request = OaConnectorResidualPairRequest(left, right, "gap-residual-test", 200, 71)
            store = ArtifactStore(root / "store")
            result = compare_recorded_connector_pair(request, artifact_store=store, budget_bytes=8000000)
            report = json.loads(Path(result["report_path"]).read_text())
            self.assertEqual(report["role"], "oa_connector_residual_pair")
            self.assertLess(report["paired_locked_axial_residual"]["second_minus_first_mse_m2_per_s2"]["upper_95"], 0.0)
            path = Path(left.manifest["path"]).parent / "results/single_flight_particle_checkpoints.csv"
            path.write_text(path.read_text() + "\n")
            with self.assertRaises(ValueError):
                compare_recorded_connector_pair(request, artifact_store=store, budget_bytes=8000000)

    def test_public_cli_pair_and_triplet_are_diagnostics_not_approvals(self):
        import subprocess, sys
        from dataclasses import asdict

        with tempfile.TemporaryDirectory() as temporary, tempfile.TemporaryDirectory() as external:
            root = Path(temporary)
            for triplet in (False, True):
                base = root / ("triplet" if triplet else "pair")
                base.mkdir()
                if triplet:
                    request = self._triplet(base)
                    arms = request.arms
                else:
                    arms = (
                        self._seal(base, "left", gap=0.0, scale=8.0, mother_count=256),
                        self._seal(base, "right", gap=51.2, scale=2.0, mother_count=256),
                    )
                    request = OaConnectorResidualPairRequest(*arms, "gap-residual-test", 100, 71)
                declared = []
                for arm in arms:
                    value = asdict(arm)
                    value["manifest"]["path"] = str(Path(value["manifest"]["path"]).relative_to(base))
                    declared.append(value)
                author = dict(
                    schema_version=1,
                    role="oa_connector_residual_triplet_request" if triplet else "oa_connector_residual_pair_request",
                    arms=declared,
                    cohort_salt=request.cohort_salt,
                    bootstrap_replicates=request.bootstrap_replicates,
                    bootstrap_seed=request.bootstrap_seed,
                )
                if triplet:
                    author["required_checkpoint_kind"] = request.required_checkpoint_kind
                path = base / "request.json"
                path.write_text(json.dumps(author))
                before = path.read_bytes()
                command = [
                    sys.executable,
                    "-I",
                    "-m",
                    "msplatform.cli",
                    "oa-connector-residual",
                    "--request",
                    str(path),
                    "--artifact-root",
                    str(base / "store"),
                    "--reserve-bytes",
                    "8000000",
                ]
                completed = subprocess.run(command, cwd=external, capture_output=True, text=True, check=False, timeout=60)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                result = json.loads(completed.stdout)
                report = json.loads(Path(result["report_path"]).read_text())
                self.assertTrue(report["scientific_checks_passed"])
                self.assertFalse(report["research_authorization"])
                self.assertNotIn("stage_id", report)
                self.assertEqual(before, path.read_bytes())
                if triplet:
                    self.assertEqual(report["conclusion"], "DIAGNOSTIC_COMPLETE")
                author["role"] = "oatof_paper1_c1_connector_gap_triplet_request"
                path.write_text(json.dumps(author))
                refused = subprocess.run(command, cwd=external, capture_output=True, text=True, check=False, timeout=60)
                self.assertNotEqual(refused.returncode, 0)

    def test_cold_record_schema_and_hash_are_not_authority(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state, receipt = self._source(root, "old", residual_scale=2.0)
            value = json.loads(receipt.read_text())
            value["schema_version"] = 99
            receipt.write_text(json.dumps(value))
            with self.assertRaisesRegex(ValueError, "receipt version"):
                load_governed_source(
                    state_path=state, receipt_path=receipt, mother_count=256, screened_count=256, sample_index=3
                )
            value["schema_version"] = 1
            receipt.write_text(json.dumps(value))
            identity = file_record(state)
            state.write_text(state.read_text() + "\n")
            with self.assertRaises(ValueError):
                with hold_connector_source_records(
                    identity,
                    file_record(receipt),
                    checkpoint_kind="pulse_disabled_time_series",
                    mother_count=256,
                    screened_count=256,
                    sample_index=3,
                ):
                    pass

    def test_archived_stage_requests_cannot_be_current_authors_or_executable(self):
        import subprocess, sys

        with self.assertRaisesRegex(ValueError, "archived stage"):
            parse_connector_residual_request(
                dict(schema_version=1, role="oatof_paper1_c1_connector_gap_triplet_request")
            )
        name = "msplatform.workflows.oa_tof_design.analyze_paper1_connector_gap_residual"
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [sys.executable, "-I", "-m", name, "--help"], cwd=temporary, capture_output=True, text=True, check=False, timeout=60
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(name in result.stderr or "No module named 'msplatform.workflows'" in result.stderr)
