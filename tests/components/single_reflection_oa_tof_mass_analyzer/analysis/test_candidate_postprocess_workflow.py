"""Read small sealed historical COMSOL records; never execute native stages."""
from contextlib import contextmanager
import csv
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.io.manifest_records import file_record
from msplatform.results.historical_comsol_request import validate_detector_cohort
from msplatform.results.historical_comsol_source import guard_oa_failed_historical_run
from msplatform.storage import ArtifactStore
from msplatform.applications.oa_historical_detector import publish_failed_historical_comsol_report
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.oa_historical_comsol import (
    cold_export_failed_child_fixture, postprocess_source_fixture,
)


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def refresh_manifest(parent):
    """Seal deliberately authored small fixture changes before its first read."""
    path = parent/"run_manifest.json"
    manifest = json.loads(path.read_text())
    manifest["run_config"] = file_record(parent/"run_config.json")
    manifest["inputs"] = {key: file_record(Path(record["path"])) for key, record in manifest["inputs"].items()}
    manifest["outputs"] = [file_record(Path(record["path"])) for record in manifest["outputs"]]
    write_json(path, manifest)


@contextmanager
def historical(parent):
    with guard_oa_failed_historical_run(file_record(parent/"run_manifest.json"),
            writer_validator=validate_writer_completion) as source:
        yield source


class CandidatePostprocessTests(unittest.TestCase):
    def test_stopped_scientific_gate_failure_preserves_complete_raw_exports(self):
        with tempfile.TemporaryDirectory() as directory:
            _, parent, _, _ = postprocess_source_fixture(Path(directory))
            events = parent/"results/comsol_detector_events_Fixture.csv"
            with events.open(newline="") as stream:
                rows = list(csv.DictReader(stream))
            rows[-1].update(Hit="False", Status="unresolved", Event="no_plane_event")
            with events.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
            refresh_manifest(parent)
            before = {p: p.read_bytes() for p in parent.rglob("*") if p.is_file()}
            with historical(parent) as source:
                self.assertEqual(source.manifest["status"], "failed")
                request = source.output("results/comsol_detector_events_Fixture.analysis_request.json")
                validate_detector_cohort(Path(source.output(events.relative_to(parent).as_posix())["path"]), Path(request["path"]))
                self.assertEqual(sum(row["Hit"] == "True" for row in rows), 99)
                self.assertEqual(len(rows), 100)
            self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_completion_request_content_identity_rejects_rebound_records(self):
        for case in ("role_only", "same_bytes_wrong_path", "wrong_bytes", "wrong_hash"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                def author_request(record):
                    if case == "same_bytes_wrong_path":
                        duplicate = Path(directory)/"same_request.json"
                        duplicate.write_bytes(Path(record["path"]).read_bytes()); record["path"] = str(duplicate)
                    elif case == "wrong_bytes": record["bytes"] += 1
                    elif case == "wrong_hash": record["sha256"] = "0"*64
                    return record
                _, parent, _, _ = postprocess_source_fixture(Path(directory), request_record_transform=author_request)
                if case == "role_only":
                    with historical(parent) as source: self.assertEqual(source.manifest["status"], "failed")
                else:
                    with self.assertRaisesRegex(ValueError, "public completion differs"), historical(parent): pass

    def test_saved_dependency_aliases_require_complete_identity_consensus(self):
        for mutation in (None, "lower", "bytes", "sha256", "exists"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                _, parent, _, _ = postprocess_source_fixture(Path(directory), resolved_alias=True)
                path = parent/"run_manifest.json"; manifest = json.loads(path.read_text())
                alias = manifest["inputs"]["simion_candidate_input_001"]
                if mutation == "lower": alias["sha256"] = alias["sha256"].lower()
                elif mutation == "bytes": alias["bytes"] += 1
                elif mutation == "sha256": alias["sha256"] = "0"*64
                elif mutation == "exists": alias["exists"] = False
                write_json(path, manifest)
                def read_aliases():
                    with historical(parent) as source:
                        source.input("candidate_resolved_geometry.json")
                        source.input("simion_candidate_input_001")
                if mutation in (None, "lower"): read_aliases()
                else:
                    with self.assertRaises(ValueError): read_aliases()

    def test_sealed_exports_need_no_model_and_unknown_writer_is_rejected(self):
        for unknown in (False, True):
            with self.subTest(unknown=unknown), tempfile.TemporaryDirectory() as directory:
                _, parent, _, _ = postprocess_source_fixture(Path(directory), unknown=unknown)
                if unknown:
                    with self.assertRaises(ValueError), historical(parent): pass
                else:
                    with historical(parent) as source:
                        source.output("results/comsol_detector_events_Fixture.csv")
                        self.assertFalse(list(parent.rglob("*.mph")))

    def test_postprocess_export_parent_rejects_missing_unknown_and_tampered_exports(self):
        for case in ("missing", "tampered", "unknown"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                _, parent, _, _ = postprocess_source_fixture(Path(directory), unknown=case=="unknown")
                events = parent/"results/comsol_detector_events_Fixture.csv"
                if case == "missing": events.unlink()
                elif case == "tampered": events.write_text("tampered")
                with self.assertRaises((ValueError, OSError)), historical(parent) as source:
                    source.output(events.relative_to(parent).as_posix())

    def test_csv_child_science_aliases_require_original_consensus(self):
        for conflict in (False, True):
            with self.subTest(conflict=conflict), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                _, producer, child, events = cold_export_failed_child_fixture(root)
                # Explicit zero observed hits produces an unavailable report,
                # retaining the full 100-row raw cohort and original failed status.
                with events.open(newline="") as stream: rows = list(csv.DictReader(stream))
                for row in rows: row.update(Hit="False", Status="unknown", Event="no_plane_event")
                with events.open("w", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
                if conflict:
                    path = child/"inputs/postprocess_source_selection.json"; selection = json.loads(path.read_text())
                    selection["source_reference"]["manifest_record"] = file_record(child/"run_config.json")
                    write_json(path, selection)
                refresh_manifest(child)
                before = {p:p.read_bytes() for source in (producer, child) for p in source.rglob("*") if p.is_file()}
                store = ArtifactStore(root/"store", high_water_bytes=100_000_000, low_water_bytes=80_000_000, safety_bytes=0)
                args = (file_record(child/"run_manifest.json"), file_record(producer/"run_manifest.json"))
                kwargs = dict(events_output="results/comsol_detector_events_Fixture.csv",
                    request_output="results/comsol_detector_events_Fixture.analysis_request.json",
                    analysis_contract_input="analysis_contract", geometry_input="candidate_resolved_geometry.json",
                    store=store, reserve_bytes=20_000_000)
                if conflict:
                    with self.assertRaisesRegex(ValueError, "source references disagree"):
                        publish_failed_historical_comsol_report(*args, **kwargs)
                else:
                    run, path = publish_failed_historical_comsol_report(*args, **kwargs)
                    result = json.loads((path/"results/metrics.json").read_text())
                    self.assertEqual(path, store.inspect_run(run))
                    self.assertEqual(result["source_execution_status"], "failed")
                    self.assertEqual(result["status"], "unavailable")
                    self.assertEqual(result["detector_observation"]["raw_cohort_rows"], 100)
                    self.assertIsNone(result["detector_observation"]["expected_mother_count"])
                self.assertEqual(before, {p:p.read_bytes() for p in before})

    def test_flat_exporter_cannot_substitute_another_science_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _, producer, child, _ = cold_export_failed_child_fixture(root/"first")
            _, foreign, _, _ = postprocess_source_fixture(root/"foreign")
            with self.assertRaisesRegex(ValueError, "explicit original producer"):
                publish_failed_historical_comsol_report(file_record(child/"run_manifest.json"),
                    file_record(foreign/"run_manifest.json"), events_output="unused", request_output="unused",
                    analysis_contract_input="unused", geometry_input="unused", store=None, reserve_bytes=1)


if __name__ == "__main__":
    unittest.main()
