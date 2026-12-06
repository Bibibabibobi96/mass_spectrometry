"""Actual RF metrics CLI consumes explicit canonical records without native work."""
import csv
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from msplatform.components.rf_multipole.transport_metrics import derive
from msplatform.io.file_identity import file_sha256
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, write_release_state_table
from msplatform.io.rf_transport_source import read_bound_rf_transport_source
from msplatform.results.rf_transport import read_rf_transport_rows
from tests.components.rf_multipole_ion_optics.domain.test_analyze_comsol_transport_metrics import scenario
from tests.test_support.retirement import module_is_retired


def _write_rows(path, rows):
    fields = list(dict.fromkeys(name for row in rows for name in row))
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


class RfTransportMetricsCliTests(unittest.TestCase):
    def test_retired_backend_modules_have_no_active_aliases(self):
        for retired in (
            "msplatform.backends.comsol.rf_transport_metrics",
            "msplatform.backends.simion.transport_result",
            "msplatform.particle_release.rf_transport_source",
        ):
            with self.subTest(module=retired):
                self.assertTrue(module_is_retired(retired))
                with self.assertRaises(ModuleNotFoundError) as error:
                    import_module(retired)
                missing = error.exception.name
                self.assertTrue(missing and (missing == retired or retired.startswith(missing + ".")))

    def test_current_cli_preserves_large_original_ids_and_all_inputs(self):
        state, events, resolved, numerics = scenario([
            (9007199254740993, "transmitted", "acceptance_surface", "accepted", "none"),
            (17, "unknown", "time_window_end", "rejected", "usable_radius_exceeded"),
        ])
        source = [dict(particle_id="9007199254740993"), dict(particle_id="17")]
        metadata = dict(particle_count=2, schema_version=1, role="multipole_canonical_particle_source_metadata",
                        source_storage_format=RELEASE_STATE_TABLE_FORMAT)
        expected = derive(events, state, state, resolved, numerics,
                          particle_source=source, source_metadata=metadata)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            records = {}
            for name, rows in (("events", events), ("primary-state", state),
                               ("control-state", state)):
                path = root / (name + ".csv")
                _write_rows(path, rows)
                records[name] = path
            source_path = root / "particle-source.parquet"
            typed = [dict(particle_id=int(row["particle_id"]), birth_time_s=0.0, x_mm=1.0,
                          y_mm=0.0, z_mm=0.0, vx_m_s=0.0, vy_m_s=0.0, vz_m_s=1.0,
                          mass_amu=100.0, charge_state=1) for row in source]
            metadata["source_sha256"] = write_release_state_table(source_path, typed)["sha256"]
            records["particle-source"] = source_path
            for name, value in (("resolved-design", resolved), ("numerics", numerics),
                                ("particle-source-metadata", metadata)):
                path = root / (name + ".json")
                path.write_text(json.dumps(value), encoding="utf-8-sig")
                records[name] = path
            before = {path: path.read_bytes() for path in records.values()}
            output = root / "results" / "metrics.json"
            working = root / "external-working-directory"
            working.mkdir()
            arguments = [sys.executable, "-I", "-m", "msplatform.compute.rf_transport_metrics"]
            for name, path in records.items():
                arguments += ["--" + name, str(path)]
            result = subprocess.run(arguments + ["--output", str(output)], cwd=working,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), expected)
            self.assertEqual(output.read_text(encoding="utf-8"), json.dumps(expected, indent=2) + "\n")
            self.assertEqual(before, {path: path.read_bytes() for path in records.values()})

    def test_old_source_read_is_hash_bound_and_never_typed_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "recorded-source.csv"
            path.write_bytes(b"particle_id\n9007199254740993\n")
            metadata = dict(schema_version=1, role="multipole_canonical_particle_source_metadata",
                            source_sha256=file_sha256(path))
            self.assertEqual(read_bound_rf_transport_source(path, metadata),
                             [dict(particle_id="9007199254740993")])
            with self.assertRaisesRegex(ValueError, "require.*parquet"):
                read_bound_rf_transport_source(path, dict(metadata, source_storage_format=RELEASE_STATE_TABLE_FORMAT))
            path.write_bytes(b"particle_id\n9007199254740994\n")
            with self.assertRaisesRegex(ValueError, "differs from the preflight identity"):
                read_bound_rf_transport_source(path, metadata)

    def test_reader_preserves_lexical_ids_and_refuses_empty_or_missing_csv(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "rows.csv"
            path.write_text("particle_id,event\n9007199254740993,source\n", encoding="utf-8-sig")
            self.assertEqual(read_rf_transport_rows(path), [dict(particle_id="9007199254740993", event="source")])
            path.write_text("particle_id,event\n", encoding="utf-8-sig")
            with self.assertRaisesRegex(ValueError, "CSV is empty"):
                read_rf_transport_rows(path)
            with self.assertRaises(FileNotFoundError):
                read_rf_transport_rows(path.with_name("missing.csv"))
