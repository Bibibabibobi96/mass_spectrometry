"""Recorded axial-source reader: blind population and unit fidelity."""

import json
import tempfile
import unittest
from pathlib import Path

from msplatform.results.oa_recorded_axial_source import hold_recorded_axial_source
from msplatform.io.manifest_records import file_record


class RecordedAxialSourceTests(unittest.TestCase):
    def test_selects_alive_sample_and_preserves_ids_and_units(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            table = root / "state.csv"
            table.write_text(
                "particle_id,sample_index,survival_status,z_mm,vz_mm_per_us\n1,2,alive,1.5,0.25\n2,2,lost,2,3\n3,1,alive,4,5\n",
                encoding="utf-8",
            )
            record = {
                "schema_version": 1,
                "role": "oatof_paper1_c1_source_assessment",
                "qualification": "DETECTOR_BLIND_SOURCE_ONLY",
                "source_id": "source_a",
                "anchor": {"time_series_sample_index": 2},
                "state_table": file_record(table),
                "selected_model": {"degree": 1},
                "cohort": {"salt": "a"},
            }
            assessment = root / "assessment.json"
            assessment.write_text(json.dumps(record), encoding="utf-8")
            with hold_recorded_axial_source(file_record(assessment), file_record(table)) as actual:
                self.assertFalse(actual["prospective_authority"])
            self.assertEqual(actual["particle_ids"].tolist(), [1])
            self.assertEqual(actual["z_mm"].tolist(), [1.5])
            self.assertEqual(actual["vz_m_per_s"].tolist(), [250.0])
            self.assertEqual(actual["cohort_salt"], "a")
            for change in (
                {"qualification": "unknown"},
                {"source_id": ""},
                {"selected_model": {"degree": 3}},
                {"cohort": {"salt": ""}},
            ):
                assessment.write_text(json.dumps(record | change), encoding="utf-8")
                with self.subTest(change=change), self.assertRaises(ValueError):
                    with hold_recorded_axial_source(file_record(assessment), file_record(table)):
                        pass
            table.write_text(
                "particle_id,sample_index,survival_status,z_mm,vz_mm_per_us\n1,2,alive,nan,0.25\n", encoding="utf-8"
            )
            record["state_table"] = file_record(table)
            assessment.write_text(json.dumps(record), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "non-finite"):
                with hold_recorded_axial_source(file_record(assessment), file_record(table)):
                    pass

    def test_explicit_state_digest_is_required_before_cold_read(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            table = root / "state.csv"
            assessment = root / "assessment.json"
            table.write_text("particle_id,sample_index,survival_status,z_mm,vz_mm_per_us\n1,2,alive,1.5,.25\n")
            record = dict(
                schema_version=1,
                role="oatof_paper1_c1_source_assessment",
                state_table=dict(file_record(table), sha256="0" * 64),
            )
            assessment.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "digest"):
                with hold_recorded_axial_source(file_record(assessment), file_record(table)):
                    pass
