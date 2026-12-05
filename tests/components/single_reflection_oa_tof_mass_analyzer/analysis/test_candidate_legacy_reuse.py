"""Unproved historical native facts do not prevent sealed CSV cold reading."""
from pathlib import Path
import tempfile
import unittest

from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.io.manifest_records import file_record
from msplatform.results.historical_comsol_request import validate_detector_cohort
from msplatform.results.historical_comsol_source import guard_oa_failed_historical_run
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_support.oa_historical_comsol import postprocess_source_fixture


class CandidateLegacyBoundaryTests(unittest.TestCase):
    def test_unphased_parent_keeps_csv_readable_without_inventing_saved_native_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, parent, _, _ = postprocess_source_fixture(Path(temporary))
            before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
            with guard_oa_failed_historical_run(file_record(parent/"run_manifest.json"),
                    writer_validator=validate_writer_completion) as source:
                self.assertEqual(source.manifest["status"], "failed")
                events = source.output("results/comsol_detector_events_Fixture.csv")
                request = source.output("results/comsol_detector_events_Fixture.analysis_request.json")
                validate_detector_cohort(Path(events["path"]), Path(request["path"]))
                with self.assertRaisesRegex(ValueError, "missing or ambiguous"):
                    source.output("comsol/model.mph")
            self.assertEqual(before, {path: path.read_bytes() for path in before})


if __name__ == "__main__":
    unittest.main()
