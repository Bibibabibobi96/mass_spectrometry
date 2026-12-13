"""Pure local diagnostics fixtures; no solver or external artifact dependency."""
from __future__ import annotations
from msplatform.analysis import ip_prism_phase_space as phase_space
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS
from msplatform.results.ip_prism_records import read_particle_rows
from msplatform.results.ip_prism_contacts import _validate_lens_contacts

import csv
import copy
import json
import os
import stat
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from msplatform.analysis import ip_prism_distance_observations as diagnostics
from msplatform.applications import ip_prism_distance_observations as publication
from msplatform.visualization.ip_prism_transport import build_time_energy_figure
from msplatform.applications.ip_prism_recorded_focus import _export_focus_figures
from msplatform.results.ip_prism_distance_observations import open_distance_table, read_distance_table
from msplatform.io.manifest_records import file_record

def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _state(pid: int, time: float, event: str, reason: str, z: float) -> dict:
    return dict(event=event, particle_id=pid, reason=reason, t_us=time, x_mm=pid * .1,
                y_mm=-55 + pid * .2, z_mm=z, vx_mm_us=pid * .01,
                vy_mm_us=-pid * .02, vz_mm_us=-40., potential_v=0.)


class LocalPrismDiagnosticsTests(unittest.TestCase):
    def _seal_recorded_fixture(self):
        self.contract["role"] = "resolved_ip_prism_distance_study"
        self._write_contract()
        config = self.run / "run_config.json"
        config.write_text(json.dumps(dict(project="multi_reflection_tof", run_id=self.run.name, inputs={})))
        (self.run / "run_manifest.json").write_text(json.dumps(dict(project="multi_reflection_tof",
            status="success", run_id=self.run.name, run_config=file_record(config), inputs={},
            outputs=[file_record(p) for p in self.run.rglob("*") if p.is_file()
                and p.name not in {"run_config.json", "run_manifest.json"}])))

    def _publish_fixture(self):
        from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
        from msplatform.storage import ArtifactStore
        self._seal_recorded_fixture()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        result = publication.analyze_recorded_distance_observations(
            RecordedPrismDistanceObservationsRequest(self.run, include_field_figures=False),
            artifact_store=ArtifactStore(Path(temporary.name) / "store"), budget_bytes=2_000_000,
        )
        self.published_metadata = file_record(Path(result["metadata"]))
        self.published_store_run_id = result["store_run_id"]
        return result["summary"]

    def _table_rows(self, name):
        return read_distance_table(self.published_metadata, name, store_run_id=self.published_store_run_id).to_pylist()

    def test_public_store_action_cold_read_no_csv_and_source_unchanged(self):
        from msplatform.compute.api import calculate
        from msplatform.applications.results_export import export_csv
        from msplatform.storage import ArtifactStore
        from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
        self._seal_recorded_fixture()
        producer_manifest = self.run / "run_manifest.json"
        producer_config = self.run / "run_config.json"
        manifest_document = json.loads(producer_manifest.read_text())
        config_document = json.loads(producer_config.read_text())
        # One legitimate producer member is declared only in the held run config.
        relative = "case_short/samples.csv"
        config_document["inputs"]["samples"] = file_record(self.run / relative, recorded_path=relative)
        producer_config.write_text(json.dumps(config_document), encoding="utf-8")
        manifest_document["run_config"] = file_record(producer_config)
        manifest_document["outputs"] = [
            record for record in manifest_document["outputs"] if Path(record["path"]) != self.run / relative
        ]
        producer_manifest.write_text(json.dumps(manifest_document), encoding="utf-8")
        original = {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()}
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = ArtifactStore(Path(temporary.name) / "store")
        request = RecordedPrismDistanceObservationsRequest(self.run, include_field_figures=False)
        with patch.object(publication, "export_figures"):
            result = calculate(request, artifact_store=store, budget_bytes=2_000_000)
        store.inspect_run(result["store_run_id"])
        metadata = file_record(Path(result["metadata"]))
        run_id = result["store_run_id"]
        self.assertNotEqual(Path(result["store_run_path"]).name, run_id)
        census = read_distance_table(metadata, "mother_census", store_run_id=run_id)
        self.assertEqual(len(census), 6)
        with open_distance_table(metadata, "mother_census", batch_size=1, store_run_id=run_id) as (schema, batches):
            self.assertTrue(schema.equals(census.schema, check_metadata=True))
            self.assertEqual(next(batches).to_pylist(), census.slice(0, 1).to_pylist())
        self.assertIsNone(next(batches, None))
        csv_output = Path(temporary.name) / 'external.csv'
        export_csv('ip-prism-distance-observations', metadata, csv_output, table='mother_census', artifact_root=store.root)
        with csv_output.open(encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream)
            self.assertEqual(next(reader), census.column_names)
            self.assertEqual(list(reader), [['' if row[name] is None else str(row[name]) for name in census.column_names]
                                            for row in census.to_pylist()])
        self.assertEqual(len(read_distance_table(metadata, "simultaneous_positions", store_run_id=run_id)), 20)
        self.assertFalse(list(Path(result["metadata"]).parent.glob("*.csv")))
        self.assertFalse(result["new_solver_execution"])
        with self.assertRaises(ValueError):
            read_distance_table(metadata, "unknown", store_run_id=run_id)
        self.assertEqual(original, {p: p.read_bytes() for p in self.run.rglob("*") if p.is_file()})
        from shutil import copytree
        moved = ArtifactStore(Path(temporary.name) / "moved")
        copytree(store.root, moved.root, dirs_exist_ok=True)
        moved_run = moved.inspect_run(result["store_run_id"])
        moved_meta = file_record(moved_run / "results/recorded_distance_observations/metadata.json")
        offline = self.run.with_name(self.run.name + "-offline")
        self.run.rename(offline)
        self.addCleanup(offline.rename, self.run)
        self.assertTrue(read_distance_table(moved_meta, "mother_census", store_run_id=run_id).equals(census))
        self.assertFalse(any(path.suffix == ".csv" for path in moved_run.rglob("*")))
        cold_csv = Path(temporary.name) / "cold.csv"
        export_csv('ip-prism-distance-observations', moved_meta, cold_csv, table='mother_census', artifact_root=moved.root)
        self.assertEqual(cold_csv.read_bytes(), csv_output.read_bytes())
        inputs = moved_run / "inputs"
        receipt = inputs / "source_binding.json"
        if os.name != "nt":  # Windows links can require administrator/developer privileges.
            moved_inputs = inputs.with_name("redirected-inputs")
            inputs.rename(moved_inputs)
            inputs.symlink_to(moved_inputs, target_is_directory=True)
            try:
                with self.assertRaisesRegex(ValueError, "linked"):
                    read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
            finally:
                inputs.unlink()
                moved_inputs.rename(inputs)
            moved_receipt = receipt.with_name("redirected-source-binding.json")
            receipt.rename(moved_receipt)
            receipt.symlink_to(moved_receipt)
            try:
                with self.assertRaisesRegex(ValueError, "linked"):
                    read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
            finally:
                receipt.unlink()
                moved_receipt.rename(receipt)

        original_lstat = Path.lstat
        for reparse in (inputs, receipt):
            def windows_lstat(path):
                info = original_lstat(path)
                if path == reparse:
                    return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink,
                                           st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                return info
            with self.subTest(reparse=reparse.name), patch.object(Path, "lstat", windows_lstat):
                with self.assertRaisesRegex(ValueError, "linked"):
                    read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
        manifest = moved_run / "run_manifest.json"
        original_manifest = manifest.read_bytes()
        manifest.unlink()
        with self.assertRaisesRegex(ValueError, "recorded distance .* is missing"):
            read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
        foreign = json.loads(original_manifest)
        foreign["run_id"] = "0" * 32
        manifest.write_text(json.dumps(foreign))
        with self.assertRaisesRegex(ValueError, "Store identity differs"):
            read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
        manifest.write_bytes(original_manifest)
        receipt = moved_run / "inputs/source_binding.json"
        original_receipt = receipt.read_bytes()
        receipt.unlink()
        with self.assertRaisesRegex(ValueError, "recorded distance .* is missing"):
            read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
        receipt.write_bytes(original_receipt + b"tampered")
        with self.assertRaises((ValueError, AssertionError)):
            read_distance_table(moved_meta, "mother_census", store_run_id=run_id)
        receipt.write_bytes(original_receipt)
        table = Path(moved_meta["path"]).parent / "mother_census.parquet"
        table.write_bytes(table.read_bytes() + b"tampered")
        with self.assertRaises((ValueError, AssertionError)):
            read_distance_table(moved_meta, "mother_census", store_run_id=run_id)

    def test_bad_source_and_output_alias_rejected_before_registration(self):
        from msplatform.storage import ArtifactStore
        from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
        self._seal_recorded_fixture()
        request = RecordedPrismDistanceObservationsRequest(self.run, include_field_figures=False)
        with self.assertRaisesRegex(ValueError, "outside"):
            request.validate_artifact_root(self.run / "nested")
        source = self.run / "case_current/events.csv"
        source.write_bytes(source.read_bytes() + b"tampered")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        store = ArtifactStore(Path(temporary.name) / "store")
        with patch.object(store, "begin_run") as begin, self.assertRaises((ValueError, AssertionError)):
            publication.analyze_recorded_distance_observations(request, artifact_store=store, budget_bytes=2_000_000)
        begin.assert_not_called()

    def test_retired_prism_csv_writer_is_absent(self) -> None:
        from msplatform.results import ip_prism_records

        self.assertFalse(hasattr(ip_prism_records, "write_diagnostic_rows"))

    def test_recorded_source_projection_keeps_exact_authority_and_does_not_mutate(self) -> None:
        source = {7: dict(mass_amu=524., charge_state=1, instrument_time_us=2.,
            position_x_mm=.1, position_y_mm=.2, position_z_mm=0.,
            velocity_x_m_s=10., velocity_y_m_s=20., velocity_z_m_s=-40000.)}
        cases = [dict(births={7: dict(t_us=2., x_mm=.1, y_mm=.2, z_mm=-3.,
            vx_mm_us=.01, vy_mm_us=.02, vz_mm_us=-40.)}, case={"exit_z_mm": -3.})]
        original = copy.deepcopy((cases, source))
        self.assertEqual(phase_space.validate_recorded_source_projection(cases, source, 524.), 1)
        for key, value in (("mass_amu", 525.), ("charge_state", 0), ("instrument_time_us", 2.1),
                           ("position_x_mm", .2), ("position_z_mm", 1.), ("velocity_z_m_s", -39999.)):
            changed = copy.deepcopy(source)
            changed[7][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                phase_space.validate_recorded_source_projection(cases, changed, 524.)
        with self.assertRaisesRegex(ValueError, "Birth identity differs"):
            phase_space.validate_recorded_source_projection(cases, {8: source[7]}, 524.)
        self.assertEqual((cases, source), original)

    def test_admitted_distance_analysis_needs_no_recorded_files(self) -> None:
        prepared = publication._prepare_recorded_distance_observations(self.run, self.contract)
        census = read_particle_rows(self.run / 'inputs/source_census.csv')
        source = read_particle_rows(self.run / 'inputs/component_particle_state.csv')
        with patch.object(Path, 'open', side_effect=AssertionError('analysis opened a file')):
            actual = diagnostics.prepare_distance_observations(self.contract,
                cases=prepared['cases'], census_rows=census, source_rows=source)
        self.assertEqual(actual['summary'], prepared['summary'])
        self.assertEqual(actual['tables'], prepared['tables'])

    def test_scientific_and_recorded_readers_have_single_owners(self) -> None:
        for name in ("_load_case", "_validate_lens_contacts", "read_particle_rows", "_unique", "_quantities", "compute_plane_statistics", "project_field_free_births",
                     "compute_longitudinal_chirp", "compute_arrival_time_energy_correlations", "_load_rows", "_write_csv", "_validate_source", "STATE_FIELDS"):
            self.assertFalse(hasattr(diagnostics, name), name)
        self.assertEqual(phase_space.project_field_free_births.__module__, "msplatform.analysis.ip_prism_phase_space")
        self.assertEqual(read_particle_rows.__module__, "msplatform.results.ip_prism_records")

    def test_figure_export_preserves_names_dpi_and_closes(self) -> None:
        from matplotlib import pyplot as plt
        from PIL import Image
        from xml.etree import ElementTree

        figure, axis = plt.subplots(figsize=(2, 1))
        self.addCleanup(plt.close, figure)
        axis.plot([0, 1], [1, 0])
        _export_focus_figures(self.run, [("local", figure)])
        with Image.open(self.run / "local.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertEqual(image.size, (400, 200))
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255, 255))
        svg = ElementTree.parse(self.run / "local.svg").getroot()
        self.assertEqual((svg.attrib["width"], svg.attrib["height"]), ("144pt", "72pt"))
        self.assertFalse(plt.fignum_exists(figure.number))

    def test_figure_export_failure_preserves_existing_files_and_closes(self) -> None:
        from matplotlib import pyplot as plt

        for collision in (True, False):
            with self.subTest(collision=collision):
                directory = self.run / str(collision)
                directory.mkdir()
                target = directory / "figure"
                figure, _ = plt.subplots(figsize=(2, 1))
                self.addCleanup(plt.close, figure)
                if collision:
                    protected = target.with_suffix(".svg")
                    protected.write_bytes(b"existing figure")
                    with self.assertRaises(FileExistsError):
                        _export_focus_figures(target.parent, [(target.name, figure)])
                    self.assertEqual(protected.read_bytes(), b"existing figure")
                    self.assertFalse(target.with_suffix(".png").exists())
                else:
                    original = figure.savefig

                    def fail_svg(stream, **kwargs):
                        if kwargs["format"] == "svg":
                            raise OSError("render failure")
                        return original(stream, **kwargs)

                    with patch.object(figure, "savefig", side_effect=fail_svg), \
                         self.assertRaisesRegex(OSError, "render failure"):
                        _export_focus_figures(target.parent, [(target.name, figure)])
                    self.assertEqual(list(directory.iterdir()), [])
                self.assertFalse(plt.fignum_exists(figure.number))

    def test_table_snapshot_reads_once_and_preserves_raw_byte_provenance(self) -> None:
        import hashlib

        fields = ["particle_id", *PROJECT_TIMED_STATE_FIELDS]
        values = ["7", "7500.125", "1", "2", "3", "4", "5", "-6", "0"]
        read_bytes = Path.read_bytes
        for ending in (b"\n", b"\r\n"):
            for bom in (b"", b"\xef\xbb\xbf"):
                with self.subTest(ending=ending, bom=bom):
                    raw_line = ",".join(values).encode() + ending
                    payload = bom + ",".join(fields).encode() + ending + raw_line
                    path = self.run / "snapshot.csv"
                    path.write_bytes(payload)
                    with patch.object(Path, "read_bytes", autospec=True, side_effect=read_bytes) as read, \
                         patch.object(Path, "read_text", side_effect=AssertionError("table reread")), \
                         patch.object(diagnostics, "file_sha256", side_effect=AssertionError("table rehashed from disk"), create=True):
                        rows = read_particle_rows(path, states=True)
                    read.assert_called_once_with(path)
                    self.assertEqual(len(rows), 1)
                    row = rows[0]
                    self.assertEqual(row["particle_id"], 7)
                    self.assertEqual([row[key] for key in PROJECT_TIMED_STATE_FIELDS], list(map(float, values[1:])))
                    self.assertEqual(row["raw_sha256"], hashlib.sha256(payload).hexdigest().upper())
                    self.assertEqual(row["raw_line_sha256"], hashlib.sha256(raw_line).hexdigest())
                    self.assertEqual(row["raw_line_number"], 2)
                    self.assertEqual(row["raw_line"], ",".join(values))
                    self.assertEqual(row["raw_path"], str(path.resolve()))

    def test_zero_field_projection_preserves_individual_birth_clock_and_noncommon_z(self) -> None:
        rows = [_state(1, 7.5, "birth", "measured_exit", 2.), _state(2, 8., "birth", "measured_exit", 0.)]
        rows[0].update(x_mm=3., y_mm=4., vx_mm_us=1., vy_mm_us=2., vz_mm_us=-2., potential_v=12.)
        rows[1].update(x_mm=3., y_mm=4., vx_mm_us=-2., vy_mm_us=.5, vz_mm_us=-1.)
        original = copy.deepcopy(rows)
        result = phase_space.project_field_free_births(rows, -2.)
        self.assertEqual(rows, original)
        self.assertEqual(result["missing_ids"], [])
        first, second = result["crossings"]
        self.assertEqual((first["t_us"], first["x_mm"], first["y_mm"], first["z_mm"]), (9.5, 5., 8., -2.))
        self.assertEqual((second["t_us"], second["x_mm"], second["y_mm"]), (10., -1., 5.))
        self.assertEqual(first["birth_z_mm"], 2.)
        self.assertEqual(first["birth_t_us"], 7.5)
        self.assertEqual(first["potential_v"], 0.)
        self.assertEqual(first["birth_potential_v"], 12.)
        self.assertAlmostEqual(phase_space.compute_plane_statistics(result["crossings"], 524.)["time_sigma_ns"], 250.)

    def test_zero_field_unreachable_and_invalid_sources_remain_explicit(self) -> None:
        rows = [_state(i, 7., "birth", "measured_exit", 0.) for i in range(1, 6)]
        rows[0]["vz_mm_us"] = 0.
        rows[1]["vz_mm_us"] = 1.
        rows[2]["z_mm"] = -3.
        rows[3]["z_mm"] = -2.
        del rows[4]["t_us"]
        result = phase_space.project_field_free_births(rows, -2.)
        self.assertEqual(result["missing_ids"], [1, 2, 3, 4, 5])
        self.assertEqual(result["source_count"], 5)
        self.assertEqual(len(result["particle_decisions"]), 5)
        self.assertIn("not physical losses", result["scope"])
        rows[4]["t_us"] = float("nan")
        self.assertEqual(phase_space.project_field_free_births(rows, -2.)["particle_decisions"][-1]["reason"], "missing_or_nonfinite_birth_state")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            phase_space.project_field_free_births([rows[0], rows[0]], -2.)
        with self.assertRaises(ValueError):
            phase_space.project_field_free_births([], float("nan"))
        self.assertEqual(phase_space.project_field_free_births([], -2.)["crossing_count"], 0)

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name)
        (self.run / "inputs").mkdir()
        self.contract = dict(schema_version=1, mass_u=524., mother_particle_count=3, source_count=2,
                             source_epoch_us=7500., pulse_time_us=7500., contract={"numerics": {"maximum_step_us": .004}},
                             cases=[dict(case_id="current", distance_mm=52.828, directory="case_current", exit_z_mm=0.),
                                    dict(case_id="short", distance_mm=10., directory="case_short", exit_z_mm=-42.828)])
        self._write_contract()
        _write_csv(self.run / "inputs/source_census.csv", [dict(particle_id=i, transfer_status="transferred" if i < 3 else "not_transferred") for i in (1, 2, 3)])
        source = []
        for pid in (1, 2):
            row = _state(pid, 7500 + pid * .002, "birth", "release", 0.)
            source.append(dict(particle_id=pid, mass_amu=524., charge_state=1,
                               instrument_time_us=row["t_us"], position_x_mm=row["x_mm"],
                               position_y_mm=row["y_mm"], position_z_mm=0.,
                               velocity_x_m_s=row["vx_mm_us"] * 1000,
                               velocity_y_m_s=row["vy_mm_us"] * 1000, velocity_z_m_s=-40000.))
        _write_csv(self.run / "inputs/component_particle_state.csv", source)
        self._write_case(0)
        self._write_case(1)

    def _write_contract(self) -> None:
        (self.run / "inputs/resolved_study.json").write_text(json.dumps(self.contract), encoding="utf-8")

    def _write_case(self, index: int, *, empty_exit: bool = False, nonfinite: bool = False, duplicate: bool = False) -> None:
        case = self.contract["cases"][index]
        events, samples = [], []
        for pid in (1, 2):
            birth_time = 7500 + pid * .002
            birth = _state(pid, birth_time, "birth", "release", case["exit_z_mm"])
            if nonfinite:
                birth["vx_mm_us"] = float("nan")
            events.append(birth)
            if duplicate:
                events.append(birth.copy())
            for offset, plane, z in ((.5, "p1_near", -52.828), (.8, "p1_far", -82.), (1., "p1_exit", -98.)):
                if not empty_exit:
                    events.append(_state(pid, birth_time + offset, "plane", plane, z))
            events.append(_state(pid, birth_time + 1.1, "terminal", "solver_stop" if empty_exit else "reached_exit", -99.))
            samples.extend([_state(pid, birth_time + offset, "sample", "cadence", -offset * 40 + case["exit_z_mm"])
                            for offset in (.2, .4, .6, .8, 1.)])
        _write_csv(self.run / case["directory"] / "events.csv", events)
        _write_csv(self.run / case["directory"] / "samples.csv", samples)

    def test_population_time_width_keeps_source_clock(self) -> None:
        rows = [_state(1, 7500., "plane", "p1_exit", -98.), _state(2, 7500.004, "plane", "p1_exit", -98.)]
        stats = phase_space.compute_plane_statistics(rows, 524.)
        self.assertAlmostEqual(stats["time_sigma_ns"], 2., places=6)
        self.assertAlmostEqual(stats["time_range_ns"], 4., places=6)
        self.assertGreater(stats["sigma_theta_x_deg"], 0.)
        cancellation_bound = np.sqrt(np.finfo(float).eps) * stats["sigma_x_mm"] * np.radians(stats["sigma_theta_x_deg"]) * 1000
        self.assertLessEqual(stats["emittance_x_mm_mrad"], cancellation_bound)

    def test_empty_statistics_do_not_invent_fwhm(self) -> None:
        stats = phase_space.compute_plane_statistics([], 524.)
        self.assertEqual(stats["count"], 0)
        self.assertIsNone(stats["time_sigma_ns"])
        self.assertIsNone(stats["emittance_y_mm_mrad"])

    def test_complete_census_losses_and_common_time_support(self) -> None:
        with patch.object(publication, "export_figures") as save:
            result = self._publish_fixture()
        self.assertEqual(result["common_plane_counts"]["p1_exit"], 2)
        self.assertEqual(save.call_count, 5)
        census = self._table_rows("mother_census")
        self.assertEqual(len(census), 6)
        losses = self._table_rows("all_losses")
        self.assertEqual(len(losses), 2)
        self.assertTrue(all(row["outcome"] == "upstream_not_handed_off" for row in losses))
        snapshots = self._table_rows("simultaneous_positions")
        self.assertEqual(len(snapshots), 20)
        self.assertGreaterEqual(min(float(row["t_us"]) for row in snapshots), 7500.004)
        self.assertEqual(result["maximum_observed_hamiltonian_drift_ev"], 0.)
        from matplotlib import pyplot as plt
        plt.close("all")

    def test_no_arrivals_is_explicit_and_terminal_raw_evidence_is_preserved(self) -> None:
        self._write_case(1, empty_exit=True)
        with patch.object(publication, "export_figures"):
            result = self._publish_fixture()
        self.assertEqual(result["status"], "no_arrival_in_one_or_more_cases")
        self.assertEqual(result["common_plane_counts"]["p1_exit"], 0)
        losses = self._table_rows("all_losses")
        local = [row for row in losses if row["outcome"] == "solver_stop"]
        self.assertEqual(len(local), 2)
        self.assertEqual(len(local[0]["terminal_raw_line_sha256"]), 64)
        self.assertIn("terminal,", local[0]["terminal_raw_line"])
        from matplotlib import pyplot as plt
        plt.close("all")

    def test_nonfinite_state_and_duplicate_birth_fail_closed(self) -> None:
        for kwargs in (dict(nonfinite=True), dict(duplicate=True)):
            self._write_case(0, **kwargs)
            with self.assertRaises(ValueError):
                self._publish_fixture()

    def test_source_time_correlation_cannot_be_erased(self) -> None:
        events = self.run / "case_current/events.csv"
        rows = list(csv.DictReader(events.read_text().splitlines()))
        rows[0]["t_us"] = "7500.0"
        _write_csv(events, rows)
        with self.assertRaisesRegex(ValueError, "Changed source t_us"):
            self._publish_fixture()

    def test_snapshot_interpolation_is_bounded_and_uses_common_instrument_time(self) -> None:
        cases = [publication._load_recorded_case(self.run, case, 2, .004) for case in self.contract["cases"]]
        snapshots = diagnostics.prepare_common_time_snapshots(cases)
        first = snapshots[0]
        self.assertAlmostEqual(first["t_us"], 7500.004)
        track = cases[0]["tracks"][1]
        self.assertGreaterEqual(first["z_mm"], min(row["z_mm"] for row in track))
        self.assertLessEqual(first["z_mm"], max(row["z_mm"] for row in track))
        self.assertTrue(np.isfinite(first["z_mm"]))

    def _append_exit_halo(self, *, delta_us: float = .002, reason: str = "reached_exit", reverse: bool = False,
                          count: int = 1) -> None:
        directory = self.run / "case_current"
        events = list(csv.DictReader((directory / "events.csv").read_text().splitlines()))
        for row in events:
            if row["particle_id"] == "1" and row["event"] == "terminal":
                row.update(t_us=7501.002, z_mm=-98., reason=reason)
        if reason != "reached_exit":
            events = [row for row in events if not (row["particle_id"] == "1" and row["reason"] == "p1_exit")]
        _write_csv(directory / "events.csv", events)
        samples = list(csv.DictReader((directory / "samples.csv").read_text().splitlines()))
        for index in range(count):
            row = _state(1, 7501.002 + delta_us + index * .0001, "sample", "cadence", -98. - .08)
            if reverse:
                row["vz_mm_us"] = 40.
            samples.append(row)
        _write_csv(directory / "samples.csv", samples)

    def test_last_actual_step_halo_is_preserved_but_not_extrapolated_into_packet(self) -> None:
        self._append_exit_halo()
        case = publication._load_recorded_case(self.run, self.contract["cases"][0], 2, .004)
        self.assertEqual(len(case["overshoots"]), 1)
        self.assertAlmostEqual(case["overshoots"][0]["delta_after_terminal_us"], .002, places=9)
        self.assertEqual(len(case["overshoots"][0]["raw_line_sha256"]), 64)
        self.assertTrue(all(row["t_us"] <= case["terminals"][1]["t_us"] for row in case["tracks"][1]))
        self.assertGreater(case["raw_tracks"][1][-1]["t_us"], case["terminals"][1]["t_us"])
        with patch.object(publication, "export_figures"):
            result = self._publish_fixture()
        self.assertEqual(result["event_interpolation_halo_count"], 1)
        self.assertIn("last_actual_step_after_interpolated_exit", str(self._table_rows("observation_overshoot")))
        from matplotlib import pyplot as plt
        plt.close("all")

    def test_event_halo_rejects_overlong_multiple_wrong_direction_or_nonexit(self) -> None:
        for kwargs in (dict(delta_us=.005), dict(count=2), dict(reverse=True), dict(reason="solver_stop")):
            self._write_case(0)
            self._append_exit_halo(**kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, "halo"):
                publication._load_recorded_case(self.run, self.contract["cases"][0], 2, .004)

    def test_simultaneous_linear_chirp_gives_spatial_waist_sign_and_units(self) -> None:
        rows = [_state(pid, 7500., "sample", "cadence", -s)
                for pid, s in enumerate((9., 10., 11.), 1)]
        for row, u in zip(rows, (41., 40., 39.)):
            row["vz_mm_us"] = -u
        chirp = phase_space.compute_longitudinal_chirp(rows)
        self.assertEqual(chirp["ballistic_tau_star_us"], 1.)
        self.assertEqual(chirp["regression_u_on_s_per_us"], -1.)
        self.assertEqual(chirp["correlation_s_u"], -1.)
        self.assertEqual(chirp["ballistic_waist_mean_z_mm"], -50.)
        self.assertEqual(chirp["ballistic_minimum_sigma_s_mm"], 0.)
        for row in rows:
            row["vz_mm_us"] = -(80 + row["z_mm"] * -1)
        self.assertEqual(phase_space.compute_longitudinal_chirp(rows)["ballistic_tau_star_us"], -1.)

    def test_arrival_ballistic_length_preserves_clock_and_negative_length_is_mathematical(self) -> None:
        # t = 7500 - 20/u reaches a common time after +20 mm free drift.
        rows = [_state(pid, 7500 - 20 / u, "plane", "p1_exit", -98.)
                for pid, u in enumerate((39., 40., 41.), 1)]
        for row, u in zip(rows, (39., 40., 41.)):
            row["vz_mm_us"] = -u
        before = [dict(row) for row in rows]
        result = phase_space.compute_arrival_time_energy_correlations(rows, 524.)
        # Absolute-time subtraction loses at most ulp(t)/span(1/u).
        bound_mm = 8 * np.spacing(7500.) / np.ptp(1 / np.array([39., 40., 41.]))
        self.assertLessEqual(abs(result["ballistic_best_length_mm"] - 20), bound_mm)
        self.assertEqual(rows, before)
        self.assertIn("mathematical_upstream_only", result["interpretation"])
        for row, u in zip(rows, (39., 40., 41.)):
            row["t_us"] = 7500 + 20 / u
        result = phase_space.compute_arrival_time_energy_correlations(rows, 524.)
        self.assertLessEqual(abs(result["ballistic_best_length_mm"] + 20), bound_mm)

    def test_centered_time_display_keeps_raw_times_and_resolves_width(self) -> None:
        cases = [publication._load_recorded_case(self.run, case, 2, .004) for case in self.contract["cases"]]
        before = [row["t_us"] for case in cases for row in case["planes"]["p1_exit"].values()]
        figure = build_time_energy_figure(cases, 524., 7500.)
        self.assertIn("display only", figure.axes[2].get_xlabel())
        after = [row["t_us"] for case in cases for row in case["planes"]["p1_exit"].values()]
        self.assertEqual(before, after)
        from matplotlib import pyplot as plt
        plt.close(figure)


class LensContactWitnessTests(unittest.TestCase):
    def test_identity_failures_precede_geometry_read_and_empty_witness_needs_no_geometry(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/"geometry.json").write_text("invalid geometry must not be read")
            path = root/"lens_contacts.csv"
            terminal = _state(3, 10., "terminal", "lens_contact", -2.)
            _write_csv(path, [{"particle_id": 3}, {"particle_id": 3}])
            with self.assertRaisesRegex(ValueError, "Duplicate particle identity"):
                _validate_lens_contacts(root, {3: terminal})
            _write_csv(path, [{"particle_id": 4}])
            with self.assertRaisesRegex(ValueError, "witnesses/terminals disagree"):
                _validate_lens_contacts(root, {3: terminal})
            path.write_bytes(b"particle_id\n")
            self.assertEqual(_validate_lens_contacts(root, {}), [])


    def test_witness_preserves_component_native_flag_and_bracket(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            terminal = _state(3, 10.5, "terminal", "lens_contact", -.6)
            row = {key: value for key, value in terminal.items() if key in PROJECT_TIMED_STATE_FIELDS[:-1]}
            row.update(particle_id=3, electrode_id=1007, component_name="Q2_y_positive",
                       face="cap_end", fraction=.5, native_splat_before=0)
            for key in PROJECT_TIMED_STATE_FIELDS[:-1]:
                stem, unit = key.split("_", 1)
                row[f"{stem}0_{unit}"] = row[key] - .5
                row[f"{stem}1_{unit}"] = row[key] + .5
            (root/"geometry.json").write_text(json.dumps(dict(geometry=dict(lens_electrodes=[
                dict(electrode_id=1007, name="Q2_y_positive")]))))
            path = root/"lens_contacts.csv"
            _write_csv(path, [row])
            self.assertEqual(len(_validate_lens_contacts(root, {3: terminal})), 1)
            original = copy.deepcopy((row, terminal))
            with patch.object(Path, "read_bytes", side_effect=AssertionError("pure admission read a file")), \
                 patch.object(Path, "read_text", side_effect=AssertionError("pure admission read geometry")):
                admitted = phase_space.validate_lens_contact_states({3: row}, {3: terminal},
                    {1007: {"name": "Q2_y_positive"}})
            self.assertEqual(admitted, [row])
            self.assertEqual((row, terminal), original)
            for changes in (dict(native_splat_before=-4), dict(component_name="wrong"),
                            dict(fraction=2), dict(t0_us=11), dict(x1_mm=99)):
                with self.subTest(changes=changes):
                    _write_csv(path, [dict(row, **changes)])
                    with self.assertRaises(ValueError):
                        _validate_lens_contacts(root, {3: terminal})
            path.unlink()
            with self.assertRaises(ValueError):
                _validate_lens_contacts(root, {3: terminal})
            self.assertEqual(_validate_lens_contacts(root, {}), [])


if __name__ == "__main__":
    unittest.main()
