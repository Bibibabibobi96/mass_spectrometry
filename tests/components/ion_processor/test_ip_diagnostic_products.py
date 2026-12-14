"""Frozen diagnostic observations, typed populations and bounded cold reads only."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
import zlib

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.applications import ip_diagnostics as application
from msplatform.io.ip_sample_table import FORMAT, NAME, native_sample_rows, publish_samples
from msplatform.io.manifest_records import file_record
from msplatform.results import ip_diagnostics as product
from tests.components.ion_processor import test_diagnostics as fixtures
from tests.components.ion_processor.test_support.exporters_witness import decode_ip_exporters_witness


class DiagnosticProductTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix="ip-typed-diagnostics-")
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root/"original"
        cls.output = cls.root/"report"
        cls.witness_path = Path(__file__).parent/"fixtures/ip_exporters_old_witness.json"
        cls.witness_bytes = cls.witness_path.read_bytes()
        cls.witness = decode_ip_exporters_witness(cls.witness_bytes)["general_diagnostics"]
        for relative, record in cls.witness["inputs"].items():
            raw = zlib.decompress(base64.b64decode(record["zlib_base64"], validate=True))
            assert len(raw) == record["size"] and hashlib.sha256(raw).hexdigest() == record["sha256"]
            path = cls.source/relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        cls.before = {path: path.read_bytes() for path in cls.source.rglob("*") if path.is_file()}
        # The frozen pre-canonical witness has a three-column state index. Build
        # an explicit current event control, never alter/reinterpret that index.
        control = cls.root/"current-control"
        cls.control = control
        shutil.copytree(cls.source, control)
        config_path = control/"inputs/resolved_model.json"
        config = json.loads(config_path.read_text())
        config["particle_state_format"] = "ip_event_parquet_v1"
        config["source"]["particle_count"] = 3
        config_path.write_text(json.dumps(config), encoding="utf-8")
        (control/"results/particle_state.csv").unlink()
        with (control/"simion/events.csv").open(newline="") as stream:
            raw = list(csv.DictReader(stream))
        fixtures.DiagnosticsTests.write_canonical_events(SimpleNamespace(run=control), raw)
        canonical = control/"results/particle_state.parquet"
        historical_samples = file_record(cls.source/"simion/samples.csv")
        cls.data = application.prepare_data(cls.source, canonical_state=canonical,
                                            historical_sample_record=historical_samples)
        cls.summary = application.export_recorded_diagnostics(
            cls.source, cls.output, canonical_state=canonical, historical_sample_record=historical_samples)
        samples = control/"results"/NAME
        publish_samples(samples, native_sample_rows(control/"simion/samples.csv"))
        receipt = {"schema_version": 2, "role": "ion_processor_batch_merge", "all_ids_closed": True,
                   "sampled_trajectory": {**file_record(samples, recorded_path=f"results/{NAME}"), "format": FORMAT}}
        (control/"results/batch_merge_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
        cls.reference = file_record(cls.output/"diagnostics_summary.json")

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def test_original_csv_hashes_science_and_source_bytes_are_preserved(self):
        snapshots = []
        for label, time in self.data["snapshots"]:
            snapshots.extend(dict(snapshot=label, **row) for row in application.census(self.data, time)[1])
        times = sorted({*(float(t) for t in application.np.arange(0, self.data["config"]["baseline"]["schedule"]["terminal_us"], self.data["contract"]["evolution_interval_us"])),
                        self.data["config"]["baseline"]["schedule"]["terminal_us"], *(time for _, time in self.data["snapshots"])})
        census = [application.census(self.data, time)[0] for time in times]
        losses = [dict(particle_id=pid, **row) for pid, row in sorted(self.data["terminals"].items()) if row["reason"] != "acceptance_surface"]
        for name, rows in dict(snapshots=snapshots, census=census, losses=losses).items():
            fields = product.SNAPSHOTS if name == "snapshots" else ("particle_id", "t_us", *product.VALUES, "kinetic_energy_ev", "reason", "electrode_id") if name == "losses" else list(rows[0])
            stream = io.StringIO(newline="")
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader(); writer.writerows(rows)
            self.assertEqual(hashlib.sha256(stream.getvalue().encode()).hexdigest(),
                             self.witness["output_sha256"]["diagnostic_"+name+".csv"])
            if name == "losses":
                # The exact old loss CSV is a derived canonical-terminal subset.
                # Its original lexical hash remains an audit anchor, not a writer.
                self.assertFalse((self.output/'diagnostic_losses.parquet').exists())
                with self.assertRaises(ValueError):
                    product.read_ip_diagnostic_table(self.reference,name)
                continue
            actual = product.read_ip_diagnostic_table(self.reference, name)
            expected = [{key: str(value) if key == "electrode_id" else value for key, value in row.items()} for row in rows]
            self.assertEqual(actual.to_pylist(), expected)
            if name != "census":
                self.assertEqual(actual.schema.field("particle_id").type, pa.int64())
        scalars = {key: value for key, value in self.summary.items() if key not in {"kind", "tables", "table_context"}}
        scalars["schema_version"] = 1
        self.assertEqual(scalars, self.witness["outcome"])
        self.assertFalse(list(self.output.glob("diagnostic_*.csv")))
        self.assertTrue((self.output/"post_extraction_plane_states.parquet").is_file())
        for name, original in self.witness["output_sha256"].items():
            if name.endswith(".png"):
                self.assertEqual(hashlib.sha256((self.output/name).read_bytes()).hexdigest(), original, name)
        self.assertEqual(self.before, {path: path.read_bytes() for path in self.before})
        self.assertEqual(self.witness_path.read_bytes(), self.witness_bytes)

    def test_actual_population_render_requires_and_uses_its_typed_sample(self):
        run = self.root / "current-typed-render"
        shutil.copytree(self.control, run)
        legacy_wire = run / "simion/samples.csv"
        typed_path = run / "results" / NAME
        sample = dict(file_record(typed_path), format=FORMAT)
        # A stale conflicting raw file must never select inputs for current analysis.
        legacy_wire.write_text("invalid poisoned raw samples", encoding="utf-8")
        output = run / "results"
        received = application.export_diagnostics(run, output, sample_record=sample)
        self.assertEqual(received["exit_efficiencies"], self.summary["exit_efficiencies"])
        for table in product.TABLES:
            actual = product.read_ip_diagnostic_table(file_record(output/"diagnostics_summary.json"), table)
            expected = product.read_ip_diagnostic_table(self.reference, table)
            self.assertEqual(actual.to_pylist(), expected.to_pylist())
        for role in ("stage_phase_space", "post_extraction_packet"):
            metadata = json.loads((output/f"{role}.metadata.json").read_bytes())
            source_paths = {Path(row["path"]).name for row in metadata["source_records"]}
            self.assertIn(NAME, source_paths)
            self.assertNotIn("samples.csv", source_paths)
        self.assertFalse(list(output.rglob("*.csv")))
        from msplatform.applications.ip_gui_diagnostic_delivery import publish_gui_population_diagnostics
        from msplatform.io.manifest_records import verify_record
        from msplatform.results.ip_particle_state import read_particle_state

        roles = ("stage_phase_space", "cooling_stage_energy", "population_evolution")
        for role in roles:
            metadata = json.loads((output/f"{role}.metadata.json").read_bytes())
            self.assertEqual(metadata["schema_version"], 2)
            self.assertNotIn("displayed_particle_ids", metadata)
            self.assertNotIn("exit_efficiencies", metadata)
            selector = metadata["displayed_cohort"]
            state = selector["particle_state"]
            verify_record("figure particle source", state)
            rows = read_particle_state(Path(state["path"]), config=self.data["config"])
            ids = sorted(row["particle_id"] for row in rows if row["event"] == selector["event"])
            self.assertEqual(selector["order"], "ascending_particle_id")
            self.assertEqual(ids, sorted(self.data["sources"]))
            self.assertEqual(metadata["source_particle_count"], len(ids))
            verify_record("figure conditional statistics", metadata["efficiency_summary"], base_dir=output)
            self.assertEqual(metadata["efficiency_summary"]["path"], "diagnostics_summary.json")
        prepared = {name: file_record(run/"inputs"/name) for name in ("resolved_model.json", "diagnostics.json")}
        if (run/"inputs/source_context.json").is_file():
            prepared["source_context.json"] = file_record(run/"inputs/source_context.json")

        def gui_destination(name, source=output):
            target = self.root / name
            (target/"inputs").mkdir(parents=True)
            (target/"results").mkdir()
            for filename in ("particle_state.parquet", NAME):
                shutil.copyfile(source/filename, target/"results"/filename)
            return target

        final = gui_destination("gui-logical")
        publish_gui_population_diagnostics(run, final, prepared)
        for role in roles:
            document = json.loads((final/"results"/f"{role}.metadata.json").read_bytes())
            self.assertEqual(document["source_run"], "..")
            self.assertEqual(document["displayed_cohort"]["particle_state"]["path"], "particle_state.parquet")
            verify_record("GUI cohort", document["displayed_cohort"]["particle_state"], base_dir=final/"results")
            verify_record("GUI efficiencies", document["efficiency_summary"], base_dir=final/"results")
        summary = output/"diagnostics_summary.json"
        original = summary.read_bytes()
        self.assertTrue(original.endswith(b"\n"))
        summary.write_bytes(original[:-1] + b" ")
        with self.assertRaisesRegex(ValueError, "input digest no longer matches"):
            publish_gui_population_diagnostics(run, gui_destination("gui-wrong-summary"), prepared)
        summary.write_bytes(original)

        bad = {**sample, "sha256": "0"*64}
        rejected = self.root / "typed-rejected"
        with self.assertRaises((ValueError, AssertionError)):
            application.export_diagnostics(run, rejected, sample_record=bad)
        self.assertFalse(rejected.exists())

        # A recorded extraction event must also survive GUI publication and a cold read.
        from msplatform.results.ip_post_extraction import TABLES, read_ip_post_extraction_table

        extracted = self.root / "current-with-exit"
        results = extracted / "results"
        shutil.copytree(self.control, extracted)
        fixture = SimpleNamespace(run=extracted)
        events = fixtures.DiagnosticsTests.read_canonical_events(fixture)
        for row in events:
            if row["particle_id"] == 1:
                row["y_mm"] += 166
        terminal = next(row for row in events if row["particle_id"] == 1 and row["event"] == "terminal")
        terminal.update(z_mm=0., vz_mm_us=-1.)
        events.insert(events.index(terminal), {**terminal, "event": "extraction_exit"})
        fixtures.DiagnosticsTests.write_canonical_events(fixture, events)

        sample_path = results / NAME
        sample_path.unlink()
        rows = list(native_sample_rows(extracted/"simion/samples.csv"))
        for row in rows:
            if row["particle_id"] == 1:
                row["y_mm"] += 166
        rows.extend(dict(particle_id=1, t_us=t, x_mm=0., y_mm=166+t, z_mm=4-t,
                         vx_mm_us=0., vy_mm_us=1., vz_mm_us=-1.) for t in (3.99, 3.995))
        publish_samples(sample_path, rows)
        application.export_diagnostics(extracted, sample_record=dict(file_record(sample_path), format=FORMAT))

        packet = results / "post_extraction_statistics.json"
        original = json.loads(packet.read_bytes())
        accepted = {name: file_record(extracted/"inputs"/name) for name in prepared}
        target = gui_destination("gui-with-exit", results)
        publish_gui_population_diagnostics(extracted, target, accepted)
        public = target / "results" / packet.name
        rebound = json.loads(public.read_bytes())
        self.assertEqual((original["source_run"], rebound["source_run"], rebound["extracted_count"]),
                         (str(extracted), "..", 1))
        self.assertAlmostEqual(rebound["packet_time_us"], 3.9975)
        for name in TABLES:
            expected = read_ip_post_extraction_table(file_record(packet), name)
            self.assertEqual(expected["particle_id"].to_pylist(), [1])
            self.assertEqual(read_ip_post_extraction_table(file_record(public), name), expected)

        packet.write_text(json.dumps({**original, "source_run": str(run)}), encoding="utf-8")
        rejected = gui_destination("gui-wrong-packet-source", results)
        with self.assertRaisesRegex(ValueError, "records a different original analysis run"):
            publish_gui_population_diagnostics(extracted, rejected, accepted)
        self.assertFalse((rejected/"results"/packet.name).exists())

    def test_batched_read_and_rehashed_metadata_identity_refusals(self):
        with product.open_ip_diagnostic_table(self.reference, "snapshots", batch_size=2) as (schema, batches):
            batches = list(batches)
        self.assertGreater(len(batches), 1)
        self.assertEqual(pa.Table.from_batches(batches, schema=schema), product.read_ip_diagnostic_table(self.reference, "snapshots"))
        for arm in ("version", "units", "clock", "population", "duplicate", "path"):
            with self.subTest(arm=arm):
                output = self.root/arm
                shutil.copytree(self.output, output)
                path = output/"diagnostic_snapshots.parquet"
                table = pq.read_table(path)
                metadata = json.loads(table.schema.metadata[b"msplatform"])
                if arm == "duplicate":
                    rows = table.to_pylist(); rows[-1] = dict(rows[0])
                    table = pa.Table.from_pylist(rows, schema=table.schema)
                elif arm != "path":
                    if arm == "version": metadata["schema_version"] = True
                    elif arm == "units": metadata["units"]["vx_mm_us"] = "m/s"
                    elif arm == "clock": metadata["time_basis"] = "time_after_release_us"
                    else: metadata["context"]["source_count"] = True
                    table = table.replace_schema_metadata({b"msplatform": json.dumps(metadata, sort_keys=True).encode()})
                pq.write_table(table, path)
                summary_path = output/"diagnostics_summary.json"
                summary = json.loads(summary_path.read_text())
                summary["tables"]["snapshots"]["file"] = file_record(path, recorded_path=path.name)
                if arm == "path": summary["tables"]["snapshots"]["file"]["path"] = "../outside.parquet"
                summary_path.write_text(json.dumps(summary), encoding="utf-8")
                with self.assertRaises(ValueError):
                    with product.open_ip_diagnostic_table(file_record(summary_path), "snapshots", batch_size=2) as (_, batches):
                        next(batches)
        with self.assertRaises(ValueError):
            product.read_ip_diagnostic_table(dict(self.reference, sha256="0"*64), "snapshots")
        for value in (True, 0, -1, 1.0):
            with self.assertRaises(ValueError):
                with product.open_ip_diagnostic_table(self.reference, "snapshots", batch_size=value):
                    pass

    def test_native_recorded_consumer_reads_typed_and_refuses_missing_current_summary(self):
        from msplatform.results.ip_recorded_case import read_recorded_case
        run = self.root/"sealed-current"
        shutil.copytree(self.control, run)
        for path in self.output.glob("diagnostic_*.parquet"):
            shutil.copyfile(path, run/"results"/path.name)
        shutil.copyfile(self.output/"diagnostics_summary.json", run/"results/diagnostics_summary.json")
        config = run/"inputs/resolved_model.json"
        run_config = run/"run_config.json"
        run_config.write_text(json.dumps(dict(project="ion_processor", mode="native_electrode_functional", run_id=run.name)), encoding="utf-8")
        manifest_path = run/"run_manifest.json"
        manifest = dict(schema_version=2, role="simulation_run_manifest", project="ion_processor",
            mode="native_electrode_functional", run_id=run.name, status="success", run_config=file_record(run_config),
            inputs={"model":file_record(config)}, outputs=[file_record(path) for path in run.rglob("*") if path.is_file() and path != run_config])
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        case = read_recorded_case(run, "current", include_samples=True)
        self.assertEqual(case["snapshots"], product.read_ip_diagnostic_table(self.reference,"snapshots").to_pylist())
        self.assertEqual(set(case["sources"]), {1,2,3})
        self.assertEqual(case["sample_index_basis"], "one_based_parquet_data_row")
        summary_path=run/'results/diagnostics_summary.json'
        original_summary=summary_path.read_bytes()
        summary=json.loads(original_summary);summary['schema_version']=1
        summary_path.write_text(json.dumps(summary),encoding='utf-8')
        manifest['outputs']=[file_record(summary_path) if Path(record['path'])==summary_path else record for record in manifest['outputs']]
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'historical IP diagnostic CSV cannot select'):
            read_recorded_case(run,'mixed-refused')
        summary_path.write_bytes(original_summary)
        (run/"results/diagnostics_summary.json").unlink()
        manifest["outputs"] = [record for record in manifest["outputs"] if Path(record["path"]).name != "diagnostics_summary.json"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"typed IP diagnostics require"):
            read_recorded_case(run, "refused")

    def test_large_int64_identity_is_not_rounded_through_float(self):
        destination = self.root/"sparse-identity"
        destination.mkdir()
        mapping = {old:2**53+old for old in self.data["sources"]}
        # Codec-only sparse identity control, not a new native observation.
        data = dict(self.data, sources={mapping[old]:row for old,row in self.data["sources"].items()})
        tables = {name:product.read_ip_diagnostic_table(self.reference,name).to_pylist() for name in product.TABLES}
        for row in tables['snapshots']:
            row['particle_id'] = mapping[row['particle_id']]
        refs, context = product.write_diagnostic_tables(destination,tables,data)
        summary = dict(self.summary,tables=refs,table_context=context)
        path = destination/'diagnostics_summary.json'
        path.write_text(json.dumps(summary),encoding='utf-8')
        reference = file_record(path)
        ids = product.read_ip_diagnostic_table(reference,'snapshots')['particle_id'].to_pylist()
        self.assertEqual(set(ids),set(mapping.values()))
        shadow=self.root/'historical-shadow';shadow.mkdir()
        old_csv=shadow/'diagnostic_snapshots.csv';old_csv.write_bytes(b'original sealed CSV bytes\r\n')
        with self.assertRaises(FileExistsError):
            product.write_diagnostic_tables(shadow,tables,data)
        self.assertEqual(old_csv.read_bytes(),b'original sealed CSV bytes\r\n')
        self.assertFalse(list(shadow.glob('*.parquet')))


if __name__ == "__main__":
    unittest.main()
