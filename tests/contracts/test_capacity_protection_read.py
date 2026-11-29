from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests.test_support.capacity_protection_witness import write_lease


class CapacityProtectionReadSynchronizationTest(unittest.TestCase):
    def test_public_read_serializes_with_decision_lock(self):
        from msplatform.execution import capacity_protection as protection

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_lease(root, lease_id="synchronized", owner="fixture",
                        protected_cache_keys=["a" * 64])
            read_lock_requested = threading.Event()
            read_done = threading.Event()
            outcomes = {}
            real_lock = protection.capacity_decision_lock

            @contextmanager
            def observed_lock(path, **kwargs):
                if threading.current_thread().name == "lease-reader":
                    read_lock_requested.set()
                with real_lock(path, **kwargs):
                    yield

            def reader():
                try:
                    outcomes["reader"] = protection.load_capacity_protection_leases(root)
                except BaseException as error:
                    outcomes["reader_error"] = error
                finally:
                    read_done.set()

            with patch.object(protection, "capacity_decision_lock", observed_lock):
                with real_lock(root):
                    thread = threading.Thread(target=reader, name="lease-reader")
                    thread.start()
                    self.assertTrue(read_lock_requested.wait(10), outcomes)
                    self.assertFalse(read_done.is_set(), "reader bypassed the decision lock")
                thread.join(10)
            self.assertFalse(thread.is_alive())
            self.assertNotIn("reader_error", outcomes)
            self.assertEqual(outcomes["reader"]["audit"][0]["status"], "active")

    def test_public_read_preserves_absent_root_without_creating_lock(self):
        from msplatform.execution import capacity_protection as protection

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "not-created"
            view = protection.load_capacity_protection_leases(root)
            self.assertEqual(view["audit"], [])
            self.assertEqual(view["protected_paths"], set())
            self.assertEqual(view["committed_new_bytes"], 0)
            self.assertFalse(root.exists())
            existing = Path(directory)
            self.assertEqual(protection.load_capacity_protection_leases(existing), view)
            self.assertFalse((existing / protection.PROTECTION_LEASE_DIRECTORY).exists())

    def test_absent_directory_read_linearizes_before_concurrent_lease_creation(self):
        from msplatform.execution import capacity_protection as protection

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = datetime(2026, 11, 5, tzinfo=timezone.utc)
            absence_observed = threading.Event()
            release_reader = threading.Event()
            writer_done = threading.Event()
            outcomes = {}
            real_empty = protection._empty_capacity_protection_view

            def empty_view():
                if threading.current_thread().name == "absent-lease-reader":
                    absence_observed.set()
                    if not release_reader.wait(10):
                        raise TimeoutError("fixture absent-directory reader was not released")
                return real_empty()

            def reader():
                try:
                    outcomes["reader"] = protection.load_capacity_protection_leases(root, now=now)
                except BaseException as error:
                    outcomes["reader_error"] = error

            def writer():
                try:
                    outcomes["writer"] = write_lease(
                        root, lease_id="created-after-absence", owner="fixture",
                        protected_cache_keys=["c" * 64],
                    )
                except BaseException as error:
                    outcomes["writer_error"] = error
                finally:
                    writer_done.set()

            first = threading.Thread(target=reader, name="absent-lease-reader")
            second = threading.Thread(target=writer, name="concurrent-lease-writer")
            self.assertFalse((root / protection.PROTECTION_LEASE_DIRECTORY).exists())
            with patch.object(protection, "_empty_capacity_protection_view", side_effect=empty_view):
                first.start()
                try:
                    self.assertTrue(absence_observed.wait(10), outcomes)
                    second.start()
                    self.assertTrue(writer_done.wait(10), outcomes)
                    self.assertNotIn("writer_error", outcomes)
                    self.assertNotIn("reader", outcomes)
                    self.assertTrue((root / protection.PROTECTION_LEASE_DIRECTORY /
                                     "created-after-absence.json").is_file())
                finally:
                    release_reader.set()
                    first.join(10)
                    if second.ident is not None:
                        second.join(10)
                self.assertFalse(first.is_alive())
                self.assertFalse(second.is_alive())
            self.assertNotIn("reader_error", outcomes)
            self.assertEqual(outcomes["reader"], real_empty())
            fresh = protection.load_capacity_protection_leases(root, now=now)
            self.assertEqual(fresh["protected_cache_keys"], {"c" * 64})
            self.assertEqual(fresh["audit"][0]["status"], "active")

    def test_active_and_legacy_leases_preserve_commitment_and_closure_semantics(self):
        from msplatform.execution import capacity_protection as protection

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            created = "2026-11-05T00:00:00Z"
            write_lease(root, lease_id="current", owner="fixture",
                        protected_cache_keys=["A" * 64], protected_paths=[root / "current"],
                        created_at_utc=created, expires_at_utc="2026-11-05T00:01:00Z",
                        closure_deadline_at_utc="2026-11-05T00:02:00Z", committed_new_bytes=3)
            write_lease(root, lease_id="legacy", owner="fixture",
                        protected_cache_keys=["b" * 64], created_at_utc=created,
                        expires_at_utc="2026-11-05T00:02:00Z",
                        closure_deadline_at_utc=None, committed_new_bytes=None)
            view = protection.load_capacity_protection_leases(
                root, now=datetime(2026, 11, 5, 0, 0, 30, tzinfo=timezone.utc),
            )
            self.assertEqual(view["protected_cache_keys"], {"a" * 64, "b" * 64})
            self.assertEqual(view["committed_new_bytes"], 3)
            self.assertEqual(view["legacy_unknown_commitment_count"], 1)
            audit = {item["lease_id"]: item for item in view["audit"]}
            self.assertEqual(audit["current"]["closure_deadline_status"], "declared")
            self.assertEqual(audit["legacy"]["closure_deadline_status"],
                             "legacy_expiry_is_closure_deadline")
            self.assertEqual(audit["legacy"]["commitment_status"],
                             "legacy_unknown_treated_as_zero")

    def test_expired_lease_is_ignored(self):
        from msplatform.execution import capacity_protection as protection

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_lease(root, lease_id="expired", owner="fixture",
                        protected_cache_keys=["d" * 64],
                        created_at_utc="2020-01-01T00:00:00Z",
                        expires_at_utc="2021-01-01T00:00:00Z",
                        closure_deadline_at_utc="2021-01-01T00:00:00Z")
            view = protection.load_capacity_protection_leases(root)
            self.assertEqual(view["protected_cache_keys"], set())
            self.assertEqual(view["audit"][0]["status"], "expired_ignored")

    def test_active_lease_rejects_invalid_schema_identity_paths_and_times(self):
        from msplatform.execution import capacity_protection as protection

        for case in ("schema", "filename", "absolute_path", "commitment", "naive_expiry", "closure"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                created = write_lease(root, lease_id="valid", owner="fixture",
                                      protected_cache_keys=["b" * 64])
                path = Path(created["path"])
                document = json.loads(path.read_text(encoding="utf-8"))
                if case == "schema":
                    document["schema_version"] = 2
                elif case == "filename":
                    path = path.with_name("other.json")
                elif case == "absolute_path":
                    document["protected_paths"] = [str(root / "absolute")]
                elif case == "commitment":
                    document["committed_new_bytes"] = True
                elif case == "naive_expiry":
                    document["expires_at_utc"] = "2027-01-01T00:00:00"
                elif case == "closure":
                    document["closure_deadline_at_utc"] = "not-a-time"
                path.write_text(json.dumps(document), encoding="utf-8")
                with self.assertRaises(protection.CapacityProtectionLeaseError):
                    protection.load_capacity_protection_leases(root)

    def test_public_read_still_rejects_corrupt_or_unknown_lease_files(self):
        from msplatform.execution import capacity_protection as protection

        for filename, text in (("broken.json", ""), ("broken.json", "{"), ("unrecognized.renewing", "{}")):
            with self.subTest(filename=filename, text=text), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                write_lease(root, lease_id="valid", owner="fixture",
                            protected_cache_keys=["b" * 64])
                path = root / protection.PROTECTION_LEASE_DIRECTORY / filename
                path.write_text(text, encoding="utf-8")
                with self.assertRaises(protection.CapacityProtectionLeaseError):
                    protection.load_capacity_protection_leases(root)
                self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_path_is_protected_covers_parent_child_and_missing_descendant(self):
        from msplatform.execution.capacity_protection import path_is_protected

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / "parent"
            child = parent / "child" / "missing"
            self.assertTrue(path_is_protected(child, {parent}))
            self.assertTrue(path_is_protected(parent, {child}))
            self.assertFalse(path_is_protected(root / "other", {parent}))


if __name__ == "__main__":
    unittest.main()
