"""Sealed inert three-mother records; no native producer or process is claimed."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import ip_recorded_comparison as application
from msplatform.components.ion_processor.observation_contracts import derive_numerical_boundaries
from msplatform.execution.retention import file_record
from tests.components.ion_processor.test_geometry_comparison import source_fixture, write_json


def recorded_inputs(root: Path):
    """Current FileRecords around synthetic rows, never evidence of a native solve."""
    configuration = Path(__file__).resolve().parents[3]/"src/msplatform/components/ion_processor/config"
    cells, planned, selected = [], {}, {}
    for index, (length, lift) in enumerate(((80., 4000.), (61.5, 4000.), (80., 4480.), (61.5, 4480.))):
        run = root/("recorded-case-" + str(index))
        source_fixture(run, "flat")
        config = {name: json.loads((configuration/(name+".json")).read_text(encoding="utf-8"))
                  for name in ("baseline", "native_operating_point", "source", "numerics", "coordinate_transform",
                               "diagnostics", "field_diagnostics", "acceptance")}
        config["source"]["particle_count"] = 3
        config["baseline"]["geometry"]["lp_length_mm"] = length
        config["baseline"]["electric"]["lift_v"] = lift
        config["native_operating_point"]["lift_v"] = lift
        config.update(native_timing={"pulse_start_us": 1.}, source_profile="functional",
                      qualification="INERT_TEST_ROWS_NO_NATIVE_MEASUREMENT")
        config["diagnostics"].update(snapshots=[{"label": "source"}, {"label": "pre_extraction"}],
                                     max_extraction_bracket_us=.02)
        config["native_projection"] = application.recorded_native_projection(config)
        config["numerical_boundaries"] = derive_numerical_boundaries(config["native_projection"])
        write_json(run/"inputs/resolved_model.json", config)
        write_json(run/"inputs/diagnostics.json", config["diagnostics"])
        snapshots = run/"results/diagnostic_snapshots.csv"
        with snapshots.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
        for row in rows:
            row["snapshot"] = "pre_extraction"
        with snapshots.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
        write_json(run/"run_config.json", dict(project="ion_processor", mode="native_electrode_functional",
            run_id=run.name, inputs={}, test_only=True, qualification="INERT_RECORDS_NO_NATIVE_PROCESS"))
        files = [p for p in run.rglob("*") if p.is_file() and p.name != "run_manifest.json"]
        write_json(run/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
            project="ion_processor", mode="native_electrode_functional", run_id=run.name, status="success",
            test_only=True, qualification="INERT_RECORDS_NO_NATIVE_PROCESS", inputs={},
            run_config=file_record(run/"run_config.json"), outputs=[file_record(p) for p in files if p.name != "run_config.json"]))
        key = str(index)
        cells.append(dict(cell=key, run_id=run.name, lp_length_mm=length, lift_v=lift))
        planned[key] = str(run)
        selected[key] = file_record(run/"run_manifest.json")
    archive = root/"recorded-analysis"
    study = dict(schema_version=1, role="ion_processor_extraction_control_study", cells=cells,
        factor_A=dict(field="baseline.geometry.lp_length_mm", levels=[80., 61.5]),
        factor_B=dict(authority="baseline.electric.lift_v", derived_projection="native_operating_point.lift_v", levels=[4000., 4480.]),
        execution={"particle_count": 3}, stages=["birth", "pre_extraction", "exit_z0"], analysis={},
        test_only=True, qualification="HISTORICAL_METADATA_FIXTURE_NO_STUDY_PRODUCTION")
    contract = archive/"inputs/recorded_contract.json"
    write_json(contract, study)
    write_json(archive/"run_config.json", dict(project="ion_processor", mode="extraction_controlled_phase_space",
        run_id=archive.name, inputs={"study_contract": str(contract)}, parameters={"planned_runs": planned}))
    write_json(archive/"run_manifest.json", dict(schema_version=2, role="simulation_run_manifest",
        project="ion_processor", mode="extraction_controlled_phase_space", run_id=archive.name, status="success",
        test_only=True, qualification="INERT_ARCHIVED_METADATA_NO_SOLVER", run_config=file_record(archive/"run_config.json"),
        inputs={"study_contract": file_record(contract)}, outputs=[]))
    return file_record(archive/"run_manifest.json"), selected, study, archive


class RecordedComparisonTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="ip_extraction_response_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def request(self):
        from msplatform.inputs.ip_extraction_response import IonProcessorExtractionCase, IonProcessorExtractionResponseRequest
        _, selected, _, _ = recorded_inputs(self.root)
        return IonProcessorExtractionResponseRequest(cases=tuple(IonProcessorExtractionCase(key, "Cell "+key, ref)
            for key, ref in selected.items()), reference_case_id="0", lp_lengths_mm=(80., 61.5),
            lift_voltages_v=(4000., 4480.), particle_count=3)

    def test_public_recorded_comparisons_preserve_cancelled_status_and_primary_error(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from msplatform.applications import ip_geometry_comparison as geometry
        from msplatform.io.manifest_records import verify_record
        from msplatform.storage import ArtifactStore
        from tests.components.ion_processor.test_ip_geometry_comparison import comparison_inputs

        geometry_root = self.root / "geometry-sources"
        geometry_root.mkdir()
        routes = (
            (application, application.calculate_extraction_response, self.request(), "_write_extraction_response"),
            (geometry, geometry.compare_ion_processor_geometry, comparison_inputs(geometry_root), "_write_geometry_report"),
        )
        for module, publish, request, writer_name in routes:
            for outcome in ("cancelled", "secondary"):
                with self.subTest(publish=publish.__name__, outcome=outcome):
                    store = ArtifactStore(self.root / f"{publish.__name__}-{outcome}")
                    original_begin = store.begin_run
                    runs = []
                    source_checks = []
                    primary = (KeyboardInterrupt("stop recorded analysis") if outcome == "cancelled"
                               else ValueError("first science error"))

                    def begin():
                        runs.append(original_begin())
                        return runs[-1]

                    def admit(held, record, selected_store):
                        self.assertIs(selected_store, store)
                        verify_record("inert source", record)
                        source_checks.append(record)
                        if outcome == "secondary" and len(source_checks) == 1:
                            def fail_release():
                                raise OSError("secondary source cleanup error")
                            held.callback(fail_release)
                        return SimpleNamespace(root=Path(record["path"]).parent,
                            _hold=lambda artifact: verify_record("inert source member", artifact))

                    before = {Path(case.source_manifest["path"]): case.source_manifest for case in request.cases}
                    status_guard = (patch.object(store, "finish_run", side_effect=OSError("secondary status error"))
                                    if outcome == "secondary" else nullcontext())
                    with (patch.object(store, "begin_run", side_effect=begin),
                          patch.object(module, "hold_recorded_ip_source", side_effect=admit),
                          patch.object(module, writer_name, side_effect=primary) as renderer,
                          status_guard):
                        with self.assertRaises(type(primary)) as raised:
                            publish(request, artifact_store=store, budget_bytes=64 * 1024**2)
                    self.assertIs(raised.exception, primary)
                    self.assertEqual(renderer.call_count, 1)
                    self.assertEqual(len(source_checks), len(request.cases))
                    run_id, work = runs[0]
                    self.assertIn("Store run_id: " + run_id, primary.__notes__)
                    self.assertTrue(work.is_dir())
                    status = store.run_status(run_id)
                    self.assertEqual(status["publication_status"], "unpublished")
                    if outcome == "cancelled":
                        self.assertEqual(status["execution_status"], "cancelled")
                        self.assertEqual(status["reason"], str(primary))
                    else:
                        notes = "\n".join(primary.__notes__)
                        self.assertIn("secondary status error", notes)
                        self.assertIn("secondary source cleanup error", notes)
                    for path, record in before.items():
                        verify_record(str(path), record)

    def test_typed_store_keeps_all_science_and_inputs_without_default_csv(self):
        from msplatform.storage import ArtifactStore
        from msplatform.results.ip_extraction_response import COLUMNS, open_extraction_response_table
        request = self.request()
        original = {p:p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        cases = [application.load_recorded_case(Path(c.source_manifest["path"]).parent, c.label) for c in request.cases]
        cases.sort(key=lambda c:(-c["lp_length_mm"],c["lift_v"]))
        stats, intervals, common = application.prepare_statistics(cases)
        expected = dict(stage_particles=[r for c in cases for r in c["states"]], stage_statistics=stats,
            stage_variance_budget=intervals, factorial_effects=application.factorial_effects(stats,cases))
        changes, decompositions, correlations = application.prepare_velocity_changes(cases, common)
        expected.update(stage_particle_velocity_changes=changes, pre_exit_velocity_variance_decomposition=decompositions,
                        pre_exit_angle_correlations=correlations)
        # The source guard is real: attempted writes fail while analysis renders.
        original_figures = application.build_comparison_figures
        def held(*args):
            for c in request.cases:
                with self.assertRaises(PermissionError):
                    Path(c.source_manifest["path"]).write_bytes(b"blocked")
            return original_figures(*args)
        with patch.object(application, "build_comparison_figures", side_effect=held):
            result = application.calculate_extraction_response(request,
                artifact_store=ArtifactStore(self.root/"store"), budget_bytes=64*1024**2)
        published=Path(result["store_run_path"])
        self.assertFalse(list(published.rglob("*.csv")))
        self.assertEqual(len(list(published.rglob("summary.json"))),1)
        self.assertEqual(set(result["tables"]),set(COLUMNS))
        self.assertEqual(result["common_extracted_ids"],[1,2])

        self.assertNotEqual(published.name, result["store_run_id"])
        with self.assertRaisesRegex(ValueError, "Store identity differs"):
            with open_extraction_response_table(result["summary"], "factorial_effects", batch_size=2,
                                                store_run_id="0" * 32):
                pass
        from msplatform.applications.results_export import export_csv

        exported = self.root / "effects.csv"
        export_csv("ip-extraction-response", result["summary"], exported,
                   table="factorial_effects", artifact_root=self.root / "store")
        with exported.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(list(csv.reader(stream))[0], COLUMNS["factorial_effects"])
        for name, rows in expected.items():
            with open_extraction_response_table(result["summary"], name, batch_size=2,
                                                store_run_id=result["store_run_id"]) as (_,batches):
                actual=[row for batch in batches for row in batch.to_pylist()]
            self.assertEqual(actual,rows,name)
        for path, data in original.items():
            self.assertEqual(path.read_bytes(),data)
        self.assertFalse(hasattr(application,"compare_recorded_extraction"))
        self.assertFalse(hasattr(application,"_write_csv"))

    def test_old_contract_bad_identity_and_incomplete_conditions_refuse_before_run(self):
        from dataclasses import replace
        from msplatform.storage import ArtifactStore
        request=self.request(); store=ArtifactStore(self.root/"store")
        with self.assertRaisesRegex(TypeError,"typed request"):
            application.calculate_extraction_response({"role":"ion_processor_extraction_control_study"},artifact_store=store,budget_bytes=1000)
        with self.assertRaisesRegex(ValueError,"complete|levels|incomplete"):
            application.calculate_extraction_response(replace(request,lp_lengths_mm=(80.,60.)),artifact_store=store,budget_bytes=1000)
        path=Path(request.cases[0].source_manifest["path"]);path.write_bytes(path.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            application.calculate_extraction_response(request,artifact_store=store,budget_bytes=1000)
        self.assertFalse(list((store.root/"runs").rglob("summary.json")))

    def test_bad_table_and_changed_canonical_payload_refuse(self):
        from msplatform.storage import ArtifactStore
        from msplatform.results.ip_extraction_response import open_extraction_response_table
        result=application.calculate_extraction_response(self.request(),artifact_store=ArtifactStore(self.root/"store"),budget_bytes=64*1024**2)
        with self.assertRaises(ValueError):
            with open_extraction_response_table(result["summary"], "not-a-table", batch_size=2,
                                                store_run_id=result["store_run_id"]):
                pass
        path=Path(result["store_run_path"])/result["tables"]["factorial_effects"]["file"]["path"]
        path.write_bytes(path.read_bytes()+b" ")
        with self.assertRaises(ValueError):
            with open_extraction_response_table(result["summary"], "factorial_effects", batch_size=2,
                                                store_run_id=result["store_run_id"]):
                pass

    def test_current_csvless_spatial_evidence_preserves_crossings(self):
        import pyarrow.parquet as pq

        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
        from msplatform.io.ip_sample_table import FORMAT, NAME, native_sample_rows, publish_samples
        from msplatform.results.ip_diagnostics import KIND, SNAPSHOTS, write_diagnostic_tables
        from msplatform.results.ip_particle_state import FORMAT as STATE_FORMAT, write_particle_state

        request = self.request()
        run = Path(request.cases[0].source_manifest["path"]).parent.resolve()
        legacy = application.load_recorded_case(run, "Cell 0", include_samples=True)
        old = application.prepare_spatial_crossings(legacy, [7., 0.])
        wire = run/"simion/samples.csv"
        wire_bytes = wire.read_bytes()
        wire.write_bytes(wire_bytes+b"\n")
        with self.assertRaises((ValueError, AssertionError)):
            application.prepare_spatial_crossings(legacy, [7., 0.])
        wire.write_bytes(wire_bytes)
        target = run/"results"/NAME
        publish_samples(target, native_sample_rows(wire))

        config = legacy["config"] | {"particle_state_format": STATE_FORMAT}
        write_json(run/"inputs/resolved_model.json", config)
        events = []
        snapshots = []
        for pid, source in legacy["sources"].items():
            for kind, row in (("source", source), ("extraction_exit", legacy["exits"].get(pid)),
                              ("terminal", legacy["terminals"][pid])):
                if row is None:
                    continue
                state = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
                state.update(particle_id=pid, event=kind, status="alive", terminal_reason=row["reason"],
                    time_us=float(row["t_us"]), axial_z_mm=float(row["z_mm"]),
                    transverse_x_mm=float(row["x_mm"]), transverse_y_mm=float(row["y_mm"]),
                    velocity_axial_m_s=1000*float(row["vz_mm_us"]), velocity_x_m_s=1000*float(row["vx_mm_us"]),
                    velocity_y_m_s=1000*float(row["vy_mm_us"]))
                events.append(state)
            for label, time in (("source", 0.), ("pre_extraction", 1.)):
                snap = dict.fromkeys(SNAPSHOTS)
                snap.update(snapshot=label, particle_id=pid, t_us=time, status="alive", reason="none",
                            electrode_id="", **{key: float(source[key]) for key in application.VALUES})
                snapshots.append(snap)
        state_path = write_particle_state(run, events, config)
        for path in run.rglob("*.csv"):
            path.unlink()
        refs, context = write_diagnostic_tables(run/"results", dict(snapshots=snapshots, census=[]),
            dict(config=config, sources=legacy["sources"], snapshots=[("source", 0.), ("pre_extraction", 1.)]))
        write_json(run/"results/diagnostics_summary.json", dict(schema_version=2, kind=KIND,
            role="ion_processor_diagnostics_summary", source_particle_count=3, tables=refs, table_context=context))
        receipt = run/"results/batch_merge_receipt.json"
        sample = {**file_record(target), "format": FORMAT}
        write_json(receipt, dict(schema_version=2, role="ion_processor_batch_merge",
                                 all_ids_closed=True, sampled_trajectory=sample))
        manifest = run/"run_manifest.json"
        document = json.loads(manifest.read_bytes())
        def seal(excluded=()):
            document["outputs"] = [file_record(path) for path in sorted(run.rglob("*")) if path.is_file()
                                   and path not in (manifest, run/"run_config.json", *excluded)]
            write_json(manifest, document)

        seal()
        self.assertFalse(list(run.rglob("*.csv")))
        current = application.load_recorded_case(run, "Cell 0", include_samples=True)
        self.assertEqual(current["sample_index_basis"], "one_based_parquet_data_row")
        self.assertEqual(current["sample_record"], sample)
        self.assertIn(str(receipt), {record["path"] for record in current["source_records"]})
        updated = application.prepare_spatial_crossings(current, [7., 0.])
        self.assertEqual(len(updated), len(old))
        for before, after in zip(old, updated, strict=True):
            for key, value in before.items():
                self.assertEqual(after[key], value-1 if key.endswith("_sample_line") and value is not None else value)

        # Byte identity alone does not bind the typed event axes to the model.
        table = pq.read_table(state_path)
        metadata = json.loads(table.schema.metadata[b"msplatform"])
        frame = metadata["frame"]
        for different in (dict(frame, frame_id=frame["frame_id"] + "_different"),
                          dict(frame, axes="axial=x,transverse_x=z,transverse_y=y")):
            with self.subTest(frame=different):
                changed = json.dumps({**metadata, "frame": different}).encode()
                pq.write_table(table.replace_schema_metadata({b"msplatform": changed}), state_path)
                seal()
                with self.assertRaisesRegex(ValueError, "IP particle state frame differs"):
                    application.load_recorded_case(run, "Cell 0", include_samples=True)
        pq.write_table(table, state_path)

        # A usable legacy file, even manifest-bound, cannot rescue current evidence.
        wire.write_bytes(wire_bytes)
        seal((target,))
        with self.assertRaisesRegex(ValueError, "current IP sample evidence not manifest-bound"):
            application.load_recorded_case(run, "Cell 0", include_samples=True)
        seal((receipt,))
        with self.assertRaisesRegex(ValueError, "current IP sample evidence not manifest-bound"):
            application.load_recorded_case(run, "Cell 0", include_samples=True)
        seal()
        receipt.write_bytes(receipt.read_bytes()+b" ")
        with self.assertRaises((ValueError, AssertionError)):
            application.load_recorded_case(run, "Cell 0", include_samples=True)

    def test_explicit_planes_and_stopped_failed_source_keep_identity(self):
        from dataclasses import replace
        from msplatform.storage import ArtifactStore
        from msplatform.results.ip_extraction_response import open_extraction_response_table
        from tests.components.ion_processor.test_ip_geometry_comparison import seal_source
        request = self.request()
        failed = Path(request.cases[0].source_manifest["path"]).parent
        seal_source(failed, status="failed", stopped_wire=True)
        request = replace(request, extraction_planes_z_mm=(10., 0.), cases=(
            replace(request.cases[0], source_manifest=file_record(failed/"run_manifest.json")), *request.cases[1:]))
        original = (failed/"run_manifest.json").read_bytes()
        result = application.calculate_extraction_response(request,
            artifact_store=ArtifactStore(self.root/"store"), budget_bytes=64*1024**2)
        self.assertEqual(result["source_run_statuses"]["Cell 0"], "failed")
        self.assertEqual((failed/"run_manifest.json").read_bytes(), original)
        with open_extraction_response_table(result["summary"], "spatial_plane_particles", batch_size=2,
                                            store_run_id=result["store_run_id"]) as (_, batches):
            self.assertEqual(sum(batch.num_rows for batch in batches), 24)
