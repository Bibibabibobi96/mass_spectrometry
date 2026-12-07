"""Original source evidence is lossless and separate from the projected execution table."""
import copy
import json
import unittest

from msplatform.applications.simion_tracing_execution import _source_realization_evidence
from msplatform.contracts.clock import ClockIdentity
from msplatform.particle_release.authoring import author_release
from tests.particle_release.test_mt19937_disk_cone_rf_phase import _spec


def _wire(packet):
    return (json.dumps(packet, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()


def _author(count=3):
    return author_release(_spec(count), clock=ClockIdentity("instrument", "a" * 64),
                          instrument_origin_us=12.5, species_id="test_ion", source_component_id="rf",
                          relative_weights=None, particle_ids=[11 + 1009 * i for i in range(count)])


class SimionSourceRealizationEvidenceTests(unittest.TestCase):
    def test_exact_author_packet_roundtrips_with_no_repeated_mother_rows(self):
        for count in (3, 100):
            with self.subTest(count=count):
                original = _author(count)
                before = _wire(original)
                persisted = json.loads(_wire(_source_realization_evidence(original)))
                self.assertEqual(persisted["role"], "simion_source_realization_evidence")
                self.assertEqual(persisted["mother_record_encoding"], "source_rows_at_birth")
                compact = persisted["source_packet"]
                self.assertNotIn("records", compact["mother"])
                self.assertEqual(len(compact["mother"]["fates"]), count)
                self.assertEqual(compact["clock"], original["clock"])
                self.assertEqual(compact["realization"], original["realization"])
                restored = {**compact, "mother": {
                    "records": {str(row["particle_id"]): dict(row,
                                source_component_entry_time_us=row["particle_birth_time_us"])
                                for row in compact["rows"]},
                    "fates": compact["mother"]["fates"],
                }}
                self.assertEqual(_wire(restored), before)
                self.assertEqual(_wire(original), before)
                self.assertLess(len(_wire(persisted)), len(before))

    def test_preserves_nonduplicated_native_frame_time_sign_and_order(self):
        packet = _author()
        first = packet["rows"][0]["particle_id"]
        for reason in ("time", "numeric_sign", "order", "original_value"):
            with self.subTest(reason=reason):
                original = copy.deepcopy(packet)
                records = original["mother"]["records"]
                row = original["rows"][0]
                mother = records[first]
                if reason == "time":
                    mother["source_component_entry_time_us"] += .25
                elif reason == "numeric_sign":
                    row["position_x_mm"] = -0.0
                    mother["position_x_mm"] = 0.0
                elif reason == "order":
                    original["mother"]["records"] = dict(reversed(list(records.items())))
                else:
                    mother["position_x_mm"] += .25
                frozen = _source_realization_evidence(original)
                self.assertEqual(frozen["mother_record_encoding"], "as_authored")
                self.assertEqual(_wire(frozen["source_packet"]), _wire(original))

    def test_bad_nonfinite_row_is_not_written_as_a_compact_receipt(self):
        original = _author()
        original["mother"]["records"][11]["position_x_mm"] = float("nan")
        with self.assertRaises(ValueError):
            _source_realization_evidence(original)
