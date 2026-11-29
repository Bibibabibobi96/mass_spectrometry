"""Managed-range requirements for capacity-ledger schema v3."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from msplatform.execution import capacity_ledger


IDENTITY = "a" * 64
READY_RANGE = {
    "owner": "multi_reflection_tof",
}
WRITING_RANGE = {
    **READY_RANGE,
    "review_deadline": "2026-10-22",
    "recovery_reason": "publication interrupted before verification",
    "recovery_task": "owner must resume or retire the exact transaction",
    "recovery_evidence_paths": ["transactions/tx/transaction.json"],
}


class CapacityLedgerV3Test(unittest.TestCase):
    def test_v3_rejects_resident_ranges_without_an_owner_or_writing_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            missing_ready = {
                "path": "cache/key", "class": "published_cache", "bytes": 1,
                "status": "ready", "pin": False, "identity": IDENTITY,
            }
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=[missing_ready])
            missing_writing = {
                "path": "transactions/tx", "class": "rebuildable_payload", "bytes": 1,
                "status": "writing", "pin": False, **READY_RANGE,
                "recovery_reason": "interrupted",
            }
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=[missing_writing])

    def test_v3_accepts_governed_ready_and_writing_objects(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = capacity_ledger.initialize_capacity_ledger(root, objects=[
                {
                    "path": "cache/key", "class": "published_cache", "bytes": 7,
                    "status": "ready", "pin": False, "identity": IDENTITY,
                    "manager": capacity_ledger.PA_CACHE_MANAGER, **READY_RANGE,
                },
                {
                    "path": "transactions/tx", "class": "rebuildable_payload", "bytes": 3,
                    "status": "writing", "pin": False, **WRITING_RANGE,
                },
            ])
            self.assertEqual(document["schema_version"], 3)
            self.assertEqual(document["resident_bytes"], 10)
            self.assertIsNotNone(capacity_ledger.load_capacity_ledger(root))

    def test_v3_requires_the_pa_manager_but_drops_duplicated_routes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            object_record = {
                "path": "cache/key", "class": "published_cache", "bytes": 1,
                "status": "ready", "pin": False, "identity": IDENTITY,
                "manager": "unknown.manager", **READY_RANGE,
            }
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=[object_record])
            object_record["manager"] = capacity_ledger.PA_CACHE_MANAGER
            object_record["retirement_route"] = "owner_managed_disposition"
            document = capacity_ledger.initialize_capacity_ledger(root, objects=[object_record])
            self.assertNotIn("retirement_route", document["objects"][0])


if __name__ == "__main__":
    unittest.main()
