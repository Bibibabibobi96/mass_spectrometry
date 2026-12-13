"""Recorded aperture comparison fixtures: no native solver or external assets."""

from __future__ import annotations

import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.retention import file_record
from msplatform.applications import ip_prism_recorded_aperture as d
from msplatform.inputs.ip_prism_aperture import RecordedPrismApertureRequest
from msplatform.storage import ArtifactStore
from msplatform.results.ip_prism_recorded_aperture import open_aperture_table, read_aperture_table


def write_rows(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def rows(path: Path) -> list:
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def state(pid: int, index: int, z: float, event: str, reason: str) -> dict:
    return dict(
        event=event,
        reason=reason,
        particle_id=pid,
        t_us=20.0 + pid * 0.001 + index * 0.01,
        x_mm=pid * 0.1,
        y_mm=0.0,
        z_mm=z,
        vx_mm_us=0.01 * pid,
        vy_mm_us=0.02 * pid,
        vz_mm_us=-50.0,
        potential_v=0.0,
    )


def producer(root: Path, physical: bool, shape: str = "circle", extra_z: bool = True) -> Path:
    root.mkdir(parents=True)
    folder = root / "simion/case_01"
    folder.mkdir(parents=True)
    inputs = root / "inputs"
    inputs.mkdir()
    aperture = dict(
        frame_id="test",
        shape=shape,
        center_mm=[0.0, 0.0, -1.0],
        normal=[0, 0, -1],
        thickness_mm=1.0,
        outer_half_widths_mm=[2.0, 2.0],
        voltage_v=0.0,
        connection="isolated",
    )
    aperture.update(dict(radius_mm=0.25) if shape == "circle" else dict(half_widths_mm=[0.25, 0.25]))
    geometry = dict(frame_id="test", ion_processor_electrodes=[])
    if physical:
        geometry["aperture_electrodes"] = [dict(specification=aperture, grid_representation={"pitch_mm": 0.1})]
    (folder / "geometry.json").write_text(json.dumps(dict(geometry=geometry)))
    events, samples = [], []
    for pid in (1, 2, 3):
        trajectory = [state(pid, i, z, "sample", "cadence") for i, z in enumerate((0.0, -0.5, -1.0, -1.5, -2.0))]
        trajectory[0].update(event="birth", reason="release")
        # ID 1 is selected at the hole then moves outside its projected shadow;
        # ID 3 is outside at the selector but inside at the report plane.
        trajectory[-1]["x_mm"] = 0.9 if pid == 1 else 0.01
        if physical and pid == 2:
            trajectory = trajectory[:2]
            terminal = dict(trajectory[-1], event="terminal", reason="solver_stop")
        else:
            terminal = dict(trajectory[-1], event="terminal", reason="reached_exit")
        events.append(trajectory[0])
        for index, raw in enumerate(trajectory[1:], 1):
            if index == 4 or extra_z:
                events.append(dict(raw, event="plane", reason=("front", "center", "back", "p1_exit")[index - 1]))
        events.append(terminal)
        samples.extend(trajectory[1:])
    write_rows(folder / "events.csv", events)
    write_rows(folder / "samples.csv", samples)
    source = []
    for pid in (1, 2, 3):
        s = state(pid, 0, 0.0, "birth", "release")
        source.append(
            dict(
                particle_id=pid,
                instrument_time_us=s["t_us"],
                mass_amu=524.0,
                charge_state=1,
                **{f"position_{a}_mm": s[f"{a}_mm"] for a in "xyz"},
                **{f"velocity_{a}_m_s": s[f"v{a}_mm_us"] * 1000 for a in "xyz"},
            )
        )
    write_rows(inputs / "source.csv", source)
    write_rows(
        inputs / "census.csv",
        [
            dict(
                particle_id=i,
                transfer_status="transferred" if i < 4 else "not_transferred",
                reason="none" if i < 4 else "upstream_loss",
            )
            for i in range(1, 101)
        ],
    )
    projection = inputs / "native_sources/source_01/provider_voltage_projection.json"
    projection.parent.mkdir(parents=True)
    projection.write_text(json.dumps(dict(values_v15=[0.0] * 15, evaluation_time_us=10.0, basis="fixture_held")))
    spec = dict(
        case_id="case",
        label="synthetic",
        source_run="same-original-IP",
        directory=str(folder),
        source_csv=str(inputs / "source.csv"),
        source_census_csv=str(inputs / "census.csv"),
        physical_aperture=aperture if physical else None,
        distance_mm=10.0,
        exit_z_mm=0.0,
        delta_z_mm=0.0,
        gap_mm=1.0,
        source_epoch_us=20.001,
        pulse_time_us=20.0,
        mass_u=524.0,
        charge_state=1,
        source_count=3,
        mother_count=100,
        pitch_mm=[0.1, 0.1, 0.1],
        maximum_step_us=0.02,
        sample_interval_us=0.01,
    )
    planes = [
        dict(name=name, z_mm=z) for name, z in (("front", -0.5), ("center", -1.0), ("back", -1.5), ("p1_exit", -2.0))
    ]
    if not extra_z:
        planes = planes[-1:]
    resolved = dict(
        role="resolved_ip_prism_contour_focus_study",
        cases=[spec],
        prism_voltage_v=100.0,
        numerics=dict(convergence_v=1e-5),
        contract=dict(
            schema_version=6,
            electrode_collision_model="native_pa",
            observation_planes=planes,
            source_registration=dict(translation_mm=[0.0, 0.0, 0.0], from_frame_id="IP", to_frame_id="test"),
        ),
    )
    (inputs / "resolved_study.json").write_text(json.dumps(resolved))
    reseal(root)
    return root


def reseal(root: Path) -> None:
    config = root / "run_config.json"
    config.write_text(json.dumps(dict(inputs={})))
    outputs = [
        file_record(p)
        for p in root.rglob("*")
        if p.is_file() and p.name not in {"run_manifest.json", "run_config.json"}
    ]
    (root / "run_manifest.json").write_text(
        json.dumps(
            dict(
                project="multi_reflection_tof",
                status="success",
                run_config=file_record(config),
                inputs={},
                outputs=outputs,
            )
        )
    )


class ApertureDiagnosticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.baseline = producer(self.root / "baseline", False)
        self.physical = producer(self.root / "physical", True)
        self.run = self.root / "analysis"
        (self.run / "inputs").mkdir(parents=True)
        (self.run / "run_config.json").write_text(json.dumps(dict(inputs={}, parameters={})))
        self.contract = dict(
            schema_version=1,
            role=d.ROLE,
            committed_new_bytes=100_000_000,
            claim="Synthetic comparison",
            comparisons=[
                dict(
                    comparison_id="circle",
                    baseline_case=dict(producer_run=str(self.baseline), case_id="case"),
                    physical_case=dict(producer_run=str(self.physical), case_id="case"),
                    virtual_thin_plane="center",
                    downstream_plane_name="p1_exit",
                )
            ],
        )
        self.author = self.root / "author.json"
        self.author.write_text(json.dumps(self.contract))

    def test_store_publication_cold_read_and_full_mother_comparison(self) -> None:
        original = {
            str(p): p.read_bytes() for owner in (self.baseline, self.physical) for p in owner.rglob("*") if p.is_file()
        }
        # The public application owns Store publication and private source snapshots.
        expected = d._freeze_aperture_inputs(self.run, self.author)
        expected_tables = d._comparison_tables(expected["comparisons"][0], self.run)
        store = ArtifactStore(self.root / "store")
        result = d.analyze_recorded_aperture(
            RecordedPrismApertureRequest(self.author),
            artifact_store=store,
            budget_bytes=self.contract["committed_new_bytes"],
        )
        published = Path(result["store_run_path"])
        self.assertEqual(ArtifactStore(store.root).inspect_run(result["store_run_id"]), published)
        output = published / "results/aperture_comparison"
        report = result["summary"]
        self.assertEqual(report["status"], "success")
        self.assertFalse(report["new_solver_execution"])
        self.assertEqual(report["mother_decision_count"], 100)
        self.assertFalse(list(output.glob("*.csv")))
        metadata = file_record(output / "metadata.json")
        for name, expected_rows in expected_tables.items():
            actual = read_aperture_table(metadata, name, store_run_id=result["store_run_id"]).to_pylist()
            self.assertEqual(len(actual), len(expected_rows))
            for old, new in zip(expected_rows, actual):
                self.assertEqual(
                    {key: new[key] for key in old if not key.endswith("raw_path")},
                    {key: value for key, value in old.items() if not key.endswith("raw_path")},
                )
        final = {r["channel"]: r for r in report["downstream_statistics"]}
        typed_final = {
            row["channel"]: row
            for row in read_aperture_table(metadata, "population_statistics", store_run_id=result["store_run_id"]).to_pylist()
            if row["plane"] == "downstream"
        }
        self.assertEqual(typed_final["baseline_virtual"]["available_ids"], [1, 2])
        self.assertEqual(typed_final["baseline_virtual"]["missing_ids"], [3])
        self.assertEqual(typed_final["physical_actual"]["available_ids"], [1, 3])
        self.assertEqual(typed_final["physical_actual"]["missing_ids"], [2])
        self.assertEqual(list(final), list(typed_final))
        self.assertEqual(report["downstream_statistics_table"], "population_statistics.parquet; plane=downstream")
        for channel, row in final.items():
            self.assertNotIn("available_ids", row)
            self.assertNotIn("missing_ids", row)
            self.assertEqual(row, {k: v for k, v in typed_final[channel].items() if k not in {"available_ids", "missing_ids"}})
        self.assertEqual(final["baseline_virtual"]["transmission_mother"], 0.02)
        self.assertEqual(final["baseline_virtual"]["transmission_exit"], 2 / 3)
        self.assertAlmostEqual(final["baseline_virtual"]["time_sigma_ns"], 0.5)
        self.assertGreater(final["baseline_virtual"]["sigma_x_mm"], 0.4)
        for key in (
            "central68_ns",
            "central90_ns",
            "sigma_theta_x_deg",
            "sigma_theta_y_deg",
            "sigma_kinetic_energy_ev",
            "sigma_ky_ev",
        ):
            self.assertIsNotNone(final["baseline_virtual"][key])
        decisions = read_aperture_table(metadata, "mother_decisions", store_run_id=result["store_run_id"]).to_pylist()
        self.assertEqual(len(decisions), 100)
        self.assertEqual(decisions[1]["physical_outcome"], "solver_stop")
        self.assertEqual(decisions[2]["virtual_decision"], "aperture_rejected")
        self.assertEqual(decisions[-1]["physical_outcome"], "upstream_not_handed_off")
        self.assertIn("physical_terminal_raw_line_sha256", decisions[1])
        paired = read_aperture_table(metadata, "paired_statistics", store_run_id=result["store_run_id"]).to_pylist()
        self.assertTrue(all(r["paired_downstream_ids"] == [1] for r in paired))
        self.assertTrue(all(r["time_sigma_ns"] is None for r in paired))
        deltas = read_aperture_table(metadata, "paired_particle_deltas", store_run_id=result["store_run_id"]).to_pylist()
        self.assertEqual({int(r["particle_id"]) for r in deltas}, {1})
        self.assertEqual(len(report["figure_names"]), 2)
        self.assertTrue(all((output / name).is_file() for name in report["figure_names"]))
        for path, content in original.items():
            self.assertEqual(Path(path).read_bytes(), content)

    def test_actual_public_cli_and_shared_csv_export(self) -> None:
        from contextlib import redirect_stdout
        import io
        import importlib
        from msplatform.cli import main, _build_parser

        _build_parser()
        # The libraries may query the OS or font cache on first import.
        # Prohibit subprocesses during analysis itself.
        importlib.import_module("h5py")
        importlib.import_module("matplotlib.figure")

        store = self.root / "store"
        output = io.StringIO()
        original = {
            str(p): p.read_bytes() for owner in (self.baseline, self.physical) for p in owner.rglob("*") if p.is_file()
        }
        with patch("subprocess.Popen", side_effect=AssertionError("recorded analysis cannot launch native")):
            with redirect_stdout(output):
                self.assertEqual(
                    main(
                        [
                            "ip-prism-aperture",
                            "--request",
                            str(self.author),
                            "--artifact-root",
                            str(store),
                            "--reserve-bytes",
                            "100000000",
                        ]
                    ),
                    0,
                )
        result = json.loads(output.getvalue())
        self.assertEqual(result["summary"]["downstream_statistics_table"], "population_statistics.parquet; plane=downstream")
        self.assertEqual(len(result["summary"]["downstream_statistics"]), 3)
        self.assertTrue(all(
            not {"available_ids", "missing_ids"}.intersection(row)
            for row in result["summary"]["downstream_statistics"]
        ))
        exported = self.root / "external.csv"
        with redirect_stdout(io.StringIO()):
            self.assertEqual(
                main(
                    [
                        "results",
                        "export-csv",
                        "--kind",
                        "ip-prism-aperture",
                        "--reference",
                        result["metadata"],
                        "--table",
                        "population_statistics",
                        "--output",
                        str(exported),
                        "--artifact-root",
                        str(store),
                    ]
                ),
                0,
            )
        canonical = read_aperture_table(file_record(Path(result["metadata"])), "population_statistics", store_run_id=result["store_run_id"]).to_pylist()
        external = rows(exported)
        self.assertEqual(len(external), len(canonical))
        for expected, actual in zip(canonical, external):
            for key, value in expected.items():
                if value is None:
                    self.assertEqual(actual[key], "")
                elif isinstance(value, list):
                    self.assertEqual(json.loads(actual[key]), value)
                elif isinstance(value, (int, float)):
                    self.assertEqual(float(actual[key]), value)
                else:
                    self.assertEqual(actual[key], value)
        for path, content in original.items():
            self.assertEqual(Path(path).read_bytes(), content)
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("msplatform.workflows.mr_design.ip_prism_aperture_diagnostics")

    def test_empty_paired_table_preserves_schema_and_null_widths(self) -> None:
        resolved = self.physical / "inputs/resolved_study.json"
        contract = json.loads(resolved.read_text())
        contract["cases"][0]["physical_aperture"]["radius_mm"] = 0.01
        resolved.write_text(json.dumps(contract))
        geometry = self.physical / "simion/case_01/geometry.json"
        document = json.loads(geometry.read_text())
        document["geometry"]["aperture_electrodes"][0]["specification"]["radius_mm"] = 0.01
        geometry.write_text(json.dumps(document))
        reseal(self.physical)
        store = ArtifactStore(self.root / "store")
        result = d.analyze_recorded_aperture(
            RecordedPrismApertureRequest(self.author), artifact_store=store, budget_bytes=100_000_000
        )
        record = file_record(Path(result["metadata"]))
        empty = read_aperture_table(record, "paired_particle_deltas", store_run_id=result["store_run_id"])
        self.assertEqual(empty.num_rows, 0)
        self.assertIn("delta_t_ns", empty.column_names)
        paired = read_aperture_table(record, "paired_statistics", store_run_id=result["store_run_id"]).to_pylist()
        self.assertTrue(all(row["count"] == 0 and row["time_sigma_ns"] is None for row in paired))

    def test_public_refusal_before_store_registration_and_no_source_changes(self) -> None:
        store = ArtifactStore(self.root / "store")
        request = RecordedPrismApertureRequest(self.author)
        with self.assertRaisesRegex(ValueError, "outside original"):
            request.validate_artifact_root(self.baseline / "child")
        with patch.object(store, "begin_run", side_effect=AssertionError("must not register")):
            with self.assertRaisesRegex(ValueError, "below"):
                d.analyze_recorded_aperture(request, artifact_store=store, budget_bytes=1)
            (self.physical / "simion/case_01/events.csv").write_text("tampered")
            with self.assertRaises(AssertionError):
                d.analyze_recorded_aperture(request, artifact_store=store, budget_bytes=100_000_000)
        for malformed in (None, [], {**self.contract, "comparisons": [None]}, {**self.contract, "comparisons": [1]}):
            self.author.write_text(json.dumps(malformed))
            with self.assertRaises(ValueError):
                RecordedPrismApertureRequest(self.author)

    def test_closed_publication_reads_elsewhere_and_rejects_bad_source_closure(self):
        import os
        import shutil
        from msplatform.applications.results_export import export_csv

        store = ArtifactStore(self.root / "store")
        result = d.analyze_recorded_aperture(
            RecordedPrismApertureRequest(self.author), artifact_store=store, budget_bytes=100_000_000)
        original = Path(result["metadata"])
        expected = read_aperture_table(file_record(original), "population_statistics", store_run_id=result["store_run_id"])
        restored = self.root / "restored"
        shutil.copytree(store.root, restored)
        original_record = file_record(original)
        restored_metadata = restored / original.relative_to(store.root)

        self.assertNotEqual(restored_metadata.parents[2].name, result["store_run_id"])
        with self.assertRaisesRegex(ValueError, "Store identity differs"):
            read_aperture_table(file_record(restored_metadata), "population_statistics", store_run_id="0" * 32)
        store.root.rename(self.root / "offline-store")
        self.baseline.rename(self.root / "offline-baseline")
        self.physical.rename(self.root / "offline-physical")
        reference = dict(original_record, path=str(restored_metadata))
        self.assertTrue(read_aperture_table(reference, "population_statistics", store_run_id=result["store_run_id"]).equals(expected))
        with self.assertRaisesRegex(RuntimeError, "consumer stopped early"):
            with open_aperture_table(reference, "population_statistics", batch_size=1,
                                               store_run_id=result["store_run_id"]) as (_, batches):
                self.assertEqual(next(batches).to_pylist(), expected.slice(0, 1).to_pylist())
                raise RuntimeError("consumer stopped early")
        self.assertIsNone(next(batches, None))
        output = self.root / "portable.csv"
        export_csv("ip-prism-aperture", reference, output, table="population_statistics", artifact_root=restored)
        self.assertEqual(len(rows(output)), len(expected))
        metadata_bytes = restored_metadata.read_bytes()
        original_data = json.loads(metadata_bytes)
        source_records = original_data["source_records"]
        root = restored_metadata.parents[2]
        manifest = root / "run_manifest.json"
        manifest_bytes = manifest.read_bytes()
        first_copy = next(item for item in source_records if item["path"].endswith("source_01/events.csv"))
        second_copy = next(item for item in source_records if item["path"].endswith("source_02/events.csv"))
        for case in ("traversal", "incomplete", "swapped"):
            with self.subTest(case=case):
                broken = copy.deepcopy(original_data)
                if case == "incomplete":
                    broken["source_records"] = [r for r in broken["source_records"] if r["path"] != first_copy["path"]]
                elif case == "traversal":
                    broken["source_records"][0]["path"] = "../outside/inputs/events.csv"
                else:
                    for member in broken["source_records"]:
                        for selected, other in ((first_copy, second_copy), (second_copy, first_copy)):
                            if member["path"] == selected["path"]:
                                member["bytes"], member["sha256"] = other["bytes"], other["sha256"]
                                break
                restored_metadata.write_text(json.dumps(broken), encoding="utf-8")
                bad_reference = file_record(restored_metadata)
                # Reach the source binding check rather than rejecting only
                # the changed metadata bytes. No Store catalog is resealed.
                malformed = json.loads(manifest_bytes)
                metadata_key = restored_metadata.relative_to(root).as_posix()
                malformed["files"][metadata_key] = {key: bad_reference[key] for key in ("bytes", "sha256")}
                manifest.write_text(json.dumps(malformed), encoding="utf-8")
                reason = "differs from its Store manifest" if case == "swapped" else "source closure differs"
                with self.assertRaisesRegex(ValueError, reason):
                    read_aperture_table(bad_reference, "population_statistics", store_run_id=result["store_run_id"])
        restored_metadata.write_bytes(metadata_bytes)
        manifest.write_bytes(manifest_bytes)
        target = root / first_copy["path"]
        content = target.read_bytes()
        changed = content[:-1] + (b" " if content[-1:] != b" " else b"x")
        self.assertNotEqual(changed, content)
        self.assertEqual(len(changed), len(content))
        target.write_bytes(changed)
        mismatch = (
            (ValueError, "^guarded file SHA-256 does not match the file record$")
            if os.name == "nt" else (AssertionError, r"^manifest guarded input SHA-256 changed:")
        )
        with self.assertRaisesRegex(*mismatch):
            read_aperture_table(reference, "population_statistics", store_run_id=result["store_run_id"])
        target.write_bytes(content)
        self.assertTrue(read_aperture_table(reference, "population_statistics", store_run_id=result["store_run_id"]).equals(expected))
        other = self.root / "same-bytes.csv"
        other.write_bytes(content)
        target.unlink()
        os.link(other, target)
        with self.assertRaisesRegex(ValueError, "linked"):
            read_aperture_table(reference, "population_statistics", store_run_id=result["store_run_id"])

    def test_archived_v1_requires_original_location_even_if_original_bytes_still_exist(self):
        import shutil
        from msplatform.results import ip_prism_recorded_aperture as codec

        root = self.root / "archive"
        directory = root / "results/aperture_comparison"
        directory.mkdir(parents=True)
        config = root / "run_config.json"
        config.write_bytes(b"{}")
        name = "mother_decisions"
        record = codec._publish_recorded_prism_table(directory / (name+".parquet"), name, [{"particle_id": 7}],
            schema=codec.table_schema(name, table_format=codec._ARCHIVED_FORMAT),
            format_name=codec._ARCHIVED_FORMAT, label="archived test fixture")
        table_records = {key: {} for key in codec.FIELDS}
        table_records[name] = dict(record, path=name+".parquet")
        metadata = directory / "metadata.json"
        metadata.write_text(json.dumps(dict(role="ip_prism_recorded_aperture_comparison_summary",
            format=codec._ARCHIVED_FORMAT, run_config=file_record(config), source_records=[file_record(config)],
            tables=table_records)), encoding="utf-8")
        self.assertEqual(read_aperture_table(file_record(metadata), name)["particle_id"].to_pylist(), [7])
        copied = self.root / "archived-copy"
        shutil.copytree(root, copied)
        with self.assertRaisesRegex(ValueError, "original publication location"):
            read_aperture_table(file_record(copied / metadata.relative_to(root)), name)

    def test_cold_table_wrong_selection_and_tamper_refused(self) -> None:
        store = ArtifactStore(self.root / "store")
        result = d.analyze_recorded_aperture(
            RecordedPrismApertureRequest(self.author), artifact_store=store, budget_bytes=100_000_000
        )
        metadata = file_record(Path(result["metadata"]))
        with self.assertRaisesRegex(ValueError, "unknown"):
            read_aperture_table(metadata, "not_a_table", store_run_id=result["store_run_id"])
        table = Path(result["metadata"]).parent / "mother_decisions.parquet"
        table.write_bytes(table.read_bytes() + b"tampered")
        with self.assertRaises((AssertionError, ValueError)):
            read_aperture_table(metadata, "mother_decisions", store_run_id=result["store_run_id"])

    def test_source_or_numerical_or_nonaperture_geometry_changes_rejected(self) -> None:
        for field, value in (("pulse_time_us", 19.0), ("maximum_step_us", 0.01), ("pitch_mm", [0.2, 0.1, 0.1])):
            with self.subTest(field=field):
                path = self.physical / "inputs/resolved_study.json"
                original = path.read_text()
                data = json.loads(original)
                data["cases"][0][field] = value
                path.write_text(json.dumps(data))
                reseal(self.physical)
                with self.assertRaisesRegex(ValueError, "differ beyond aperture"):
                    d._freeze_aperture_inputs(self.root / f"rejected_{field}", self.author)
                path.write_text(original)
                reseal(self.physical)
        path = self.physical / "simion/case_01/geometry.json"
        geometry = json.loads(path.read_text())
        geometry["geometry"]["unrelated_electrode"] = {"voltage_v": 1}
        path.write_text(json.dumps(geometry))
        reseal(self.physical)
        with self.assertRaisesRegex(ValueError, "differ beyond aperture"):
            d._freeze_aperture_inputs(self.run, self.author)

    def test_manifest_tamper_and_private_tamper_fail_closed(self) -> None:
        path = self.physical / "simion/case_01/events.csv"
        original = path.read_bytes()
        path.write_bytes(original + b"changed")
        with self.assertRaises(AssertionError):
            d._freeze_aperture_inputs(self.root / "rejected_tampered_source", self.author)
        path.write_bytes(original)
        d._freeze_aperture_inputs(self.run, self.author)
        private = self.run / "inputs/sources/source_02/events.csv"
        private.write_bytes(original + b"changed")
        with self.assertRaises(AssertionError):
            d._write_aperture_result(self.run)

    def test_y_slit_boundary_and_empty_singleton_widths(self) -> None:
        aperture = dict(shape="y_slit", center_mm=[0, 0, -1], half_widths_mm=[0.2, 0.1])
        states = {1: dict(x_mm=0.2, y_mm=0.1), 2: dict(x_mm=0.2000001, y_mm=0), 3: dict(x_mm=0, y_mm=-0.1)}
        self.assertEqual(d._selected_ids(states, aperture), {1, 3})
        aperture.update(shape="circle", radius_mm=0.2)
        self.assertEqual(d._selected_ids({1: dict(x_mm=0.2, y_mm=0)}, aperture), {1})
        self.assertIsNone(d._stats([], 524.0)["time_sigma_ns"])
        self.assertIsNone(d._stats([state(1, 0, 0, "birth", "release")], 524.0)["central90_ns"])

    def test_baseline_copy_deduplicated_across_circle_and_y_slit(self) -> None:
        slit = producer(self.root / "slit", True, shape="y_slit")
        comparison = copy.deepcopy(self.contract["comparisons"][0])
        comparison.update(comparison_id="slit", physical_case=dict(producer_run=str(slit), case_id="case"))
        self.contract["comparisons"].append(comparison)
        self.author.write_text(json.dumps(self.contract))
        resolved = d._freeze_aperture_inputs(self.run, self.author)
        self.assertEqual(len(list((self.run / "inputs/sources").iterdir())), 3)
        self.assertEqual(
            resolved["comparisons"][0]["baseline"]["spec"]["directory"],
            resolved["comparisons"][1]["baseline"]["spec"]["directory"],
        )
        tables = d._comparison_tables(resolved["comparisons"][1], self.run)
        self.assertEqual(tables["population_statistics"][0]["aperture_shape"], "y_slit")

    def test_copy_budget_fails_before_copy(self) -> None:
        self.contract["committed_new_bytes"] = 1
        self.author.write_text(json.dumps(self.contract))
        with self.assertRaisesRegex(ValueError, "before copying"):
            d._freeze_aperture_inputs(self.run, self.author)
        self.assertEqual(list((self.run / "inputs").iterdir()), [])

    def test_missing_internal_events_use_bounded_track_support_without_extrapolation(self) -> None:
        base = producer(self.root / "sample_baseline", False, extra_z=False)
        physical = producer(self.root / "sample_physical", True, extra_z=False)
        self.contract["comparisons"][0]["baseline_case"]["producer_run"] = str(base)
        self.contract["comparisons"][0]["physical_case"]["producer_run"] = str(physical)
        self.author.write_text(json.dumps(self.contract))
        frozen = d._freeze_aperture_inputs(self.run, self.author)
        tables = d._comparison_tables(frozen["comparisons"][0], self.run)
        decision = next(r for r in tables["mother_decisions"] if r["particle_id"] == 2)
        self.assertTrue(decision["physical_front_reached"])
        self.assertFalse(decision["physical_center_reached"])
        self.assertFalse(decision["physical_back_reached"])
        self.assertEqual(
            len([r for r in tables["plane_particles"] if r["side"] == "baseline" and r["plane"] == "center"]), 3
        )

    def test_paired_statistics_use_shared_ids_when_only_one_middle_track_is_missing(self) -> None:
        physical = producer(self.root / "sparse_physical", True, extra_z=False)
        samples = physical / "simion/case_01/samples.csv"
        write_rows(samples, [r for r in rows(samples) if int(r["particle_id"]) != 1 or float(r["z_mm"]) == -2.0])
        reseal(physical)
        self.contract["comparisons"][0]["physical_case"]["producer_run"] = str(physical)
        self.author.write_text(json.dumps(self.contract))
        prepared = d._freeze_aperture_inputs(self.run, self.author)
        paired = d._comparison_tables(prepared["comparisons"][0], self.run)["paired_statistics"]
        middle = [r for r in paired if r["plane"] == "center"]
        self.assertTrue(
            all(r["paired_downstream_ids"] == [1] and r["available_ids"] == [] and r["count"] == 0 for r in middle)
        )
        self.assertEqual(middle[0]["side_available_ids"], [1])
        self.assertEqual(middle[1]["side_missing_ids"], [1])

    def test_author_unknown_fields_duplicate_and_invalid_selection_rejected(self) -> None:
        for mutate in (
            lambda c: c.update(extra=True),
            lambda c: c.update(committed_new_bytes=True),
            lambda c: c["comparisons"].append(copy.deepcopy(c["comparisons"][0])),
            lambda c: c["comparisons"][0].update(virtual_thin_plane="downstream"),
            lambda c: c["comparisons"][0]["physical_case"].update(case_id="../unsafe"),
        ):
            changed = copy.deepcopy(self.contract)
            mutate(changed)
            with self.assertRaises(ValueError):
                d.validate_aperture_contract(changed)

    def test_figure_uses_prepared_metrics_with_distinct_markers_and_units(self) -> None:
        prepared = d._freeze_aperture_inputs(self.run, self.author)
        table = d._comparison_tables(prepared["comparisons"][0], self.run)["population_statistics"]
        original = copy.deepcopy(table)
        figure, axes = d.build_aperture_comparison_figure(table, "circle")
        figure.canvas.draw()
        self.assertEqual(table, original)
        self.assertEqual(axes.shape, (3, 3))
        self.assertEqual([line.get_marker() for line in axes[0, 0].lines], ["D", "o", "s"])
        self.assertIn("(ns)", axes[0, 2].get_ylabel())
        self.assertEqual(len(axes[0, 0].lines[0].get_ydata()), 4)
        figure.clear()


if __name__ == "__main__":
    unittest.main()
