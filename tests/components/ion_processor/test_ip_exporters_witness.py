"""Lossless fixture-decoding tests; no solver or production imports."""
import hashlib
import json
from pathlib import Path
import unittest

from tests.components.ion_processor.test_support.exporters_witness import decode_ip_exporters_witness


_FIXTURE = Path(__file__).with_name("fixtures") / "ip_exporters_old_witness.json"
_ORDERED_EXACT_SHA256 = "2285678cd5fc0b71f5976cd2b8708bdc310ee0f2014f46be5377371b0f222400"


class IpExportersWitnessTests(unittest.TestCase):
    def test_exact_original_order_type_identity(self):
        witness = decode_ip_exporters_witness(_FIXTURE.read_bytes())
        payload = json.dumps(witness, separators=(",", ":"), allow_nan=False).encode()
        self.assertEqual(hashlib.sha256(payload).hexdigest(), _ORDERED_EXACT_SHA256)

    def test_repeated_views_are_independent_copies(self):
        packet = decode_ip_exporters_witness(_FIXTURE.read_bytes())["packet_extracted"]
        self.assertEqual(packet["statistics"], packet["outcome"])
        packet["statistics"]["observed_crossing"].clear()
        self.assertTrue(packet["outcome"]["observed_crossing"])
        self.assertEqual(packet["scientific_metadata"]["cohort"], packet["outcome"])

    def test_shadowed_or_missing_projection_rejected(self):
        for mutation in ("shadow", "missing"):
            with self.subTest(mutation=mutation):
                witness = json.loads(_FIXTURE.read_bytes())
                packet = witness["packet_extracted"]
                if mutation == "shadow":
                    packet["statistics"] = packet["outcome"]
                else:
                    del packet["statistics"]
                with self.assertRaisesRegex(ValueError, "missing or shadowed"):
                    decode_ip_exporters_witness(json.dumps(witness).encode())

    def test_duplicate_key_cannot_hide_a_shadow(self):
        raw = _FIXTURE.read_bytes().replace(b'"statistics": null', b'"statistics": {}, "statistics": null', 1)
        self.assertNotEqual(raw, _FIXTURE.read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate frozen IP witness key"):
            decode_ip_exporters_witness(raw)

    def test_changed_authority_fails_original_digest(self):
        witness = json.loads(_FIXTURE.read_bytes())
        witness["packet_extracted"]["outcome"]["observed_crossing"].clear()
        with self.assertRaisesRegex(ValueError, "frozen IP exporters witness identity differs"):
            decode_ip_exporters_witness(json.dumps(witness).encode())

    def test_second_covariance_invalid_coordinate_or_duplicate_rejected(self):
        for mutation in ("bad_index", "duplicate"):
            with self.subTest(mutation=mutation):
                witness = json.loads(_FIXTURE.read_bytes())
                covariance = witness["force_budget"]["scientific_metadata"]["covariance"]
                entries = covariance["matrix_m2_s2"]["nonzero_entries"]
                if mutation == "bad_index":
                    entries[0][0] = 54
                else:
                    entries.insert(1, entries[0])
                with self.assertRaisesRegex(ValueError, "invalid frozen IP covariance entry"):
                    decode_ip_exporters_witness(json.dumps(witness).encode())
