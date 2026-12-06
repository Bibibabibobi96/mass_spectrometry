from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import patch

from msplatform.io import _windows_unbuffered_copy, immutable_inventory

from msplatform.execution.cache_generation import (
    generation_input,
    generation_sha256,
)
from msplatform.io.immutable_inventory import (
    inventory_direct_files,
    materialize_direct_inventory,
    payload_sha256,
    stable_inventory_direct_files,
    validate_direct_inventory,
)

REPO = Path(__file__).resolve().parents[2]


class CacheGenerationTests(unittest.TestCase):
    def test_windows_direct_copy_uses_fixed_argv_without_launching_process(self) -> None:
        source = PureWindowsPath(r"C:\source\a & b.pa")
        directory = PureWindowsPath(r"C:\private target")
        process = subprocess
        with patch.object(process, "run") as run:
            result = _windows_unbuffered_copy.copy_unbuffered(source, directory)
        self.assertIs(result, run.return_value)
        run.assert_called_once_with(
            ["robocopy", str(source.parent), str(directory), source.name,
             "/J", "/COPY:DAT", "/R:0", "/W:0", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"],
            capture_output=True, text=True, check=False, cwd=source.parent,
            timeout=6 * 60 * 60, creationflags=getattr(process, "CREATE_NO_WINDOW", 0),
        )

    def test_windows_copy_policy_flushes_only_writable_producer_before_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "source.pa"
            source.write_bytes(b"fixture")
            for enabled in (True, False):
                with self.subTest(flush_producer=enabled):
                    calls = []
                    destination = source.parent / str(enabled) / source.name
                    def copy_once(source_path, target_dir):
                        calls.append(("copy", source_path))
                        (target_dir / source_path.name).write_bytes(source_path.read_bytes())
                        return subprocess.CompletedProcess(args=(), returncode=1)
                    with (
                        patch.object(immutable_inventory, "running_on_windows", return_value=True),
                        patch.object(immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 0),
                        patch.object(immutable_inventory, "copy_unbuffered", side_effect=copy_once),
                        patch.object(immutable_inventory, "flush_writable_source",
                            side_effect=lambda path: calls.append(("flush", path))),
                    ):
                        immutable_inventory._copy_file_bytes(source, destination,
                                                             flush_source_before_copy=enabled)
                    expected = ([("flush", source)] if enabled else []) + [("copy", source)]
                    self.assertEqual(calls, expected)
                    self.assertEqual(destination.read_bytes(), source.read_bytes())

    @unittest.skipUnless(immutable_inventory.os.name == "nt", "Windows PA read authority")
    def test_owner_inventory_uses_one_unbuffered_hash_without_stale_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "field.pa").write_bytes(b"fixture")
            with (
                patch.object(immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 1),
                patch.object(immutable_inventory, "file_sha256", return_value="B" * 64) as buffered,
                patch.object(immutable_inventory, "file_sha256_unbuffered", return_value="A" * 64) as unbuffered,
            ):
                result = immutable_inventory.inventory_named_files(
                    root, ["field.pa"], unbuffered_large_files=True,
                )
                self.assertEqual(result[0]["sha256"], "A" * 64)
                unbuffered.assert_called_once_with(root / "field.pa")
                buffered.assert_not_called()
                unbuffered.side_effect = OSError("unbuffered read failed")
                with self.assertRaisesRegex(OSError, "unbuffered read failed"):
                    immutable_inventory.inventory_named_files(root, ["field.pa"], unbuffered_large_files=True)
                buffered.assert_not_called()

    def test_stable_inventory_accepts_a_transient_first_view(self) -> None:
        first = [{"name": "family.pa0", "bytes": 1, "sha256": "A" * 64}]
        second = [{"name": "family.pa0", "bytes": 1, "sha256": "B" * 64}]
        with patch.object(
            immutable_inventory,
            "inventory_direct_files",
            side_effect=[first, second, [dict(second[0])]],
        ) as inventory:
            stable = stable_inventory_direct_files("unused", exclude=("manifest.json",))
        self.assertEqual(stable, second)
        self.assertEqual(inventory.call_count, 3)

    def test_stable_inventory_rejects_a_continuously_changing_view(self) -> None:
        first = [{"name": "family.pa0", "bytes": 1, "sha256": "A" * 64}]
        second = [{"name": "family.pa0", "bytes": 1, "sha256": "B" * 64}]
        with patch.object(
            immutable_inventory,
            "inventory_direct_files",
            side_effect=[first, second, first, second],
        ) as inventory:
            with self.assertRaisesRegex(ValueError, "did not stabilize"):
                stable_inventory_direct_files("unused")
        self.assertEqual(inventory.call_count, 4)

    def test_stable_inventory_returns_the_second_matching_pass(self) -> None:
        records = [{"name": "family.pa0", "bytes": 1, "sha256": "A" * 64}]
        with patch.object(
            immutable_inventory,
            "inventory_direct_files",
            side_effect=[records, [dict(records[0])]],
        ) as inventory:
            stable = stable_inventory_direct_files("unused")
        self.assertEqual(stable, records)
        self.assertEqual(inventory.call_count, 2)

    def test_materialization_is_complete_writable_and_source_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            for name, payload in (
                ("family.pa0", b"zero"),
                ("family.pa36", b"mode-36"),
                ("family.pa43", b"mode-43"),
            ):
                (source / name).write_bytes(payload)
                (source / name).chmod(0o444)
            records = inventory_direct_files(source)
            copied = materialize_direct_inventory(source, destination, records)
            self.assertEqual(copied, records)
            for record in records:
                target = destination / record["name"]
                self.assertTrue(target.stat().st_mode & 0o200)
            (destination / "family.pa36").write_bytes(b"private mutation")
            self.assertEqual((source / "family.pa36").read_bytes(), b"mode-36")
            with self.assertRaisesRegex(ValueError, "overwrite"):
                materialize_direct_inventory(source, destination, records)

    def test_existing_destination_fails_before_payload_copy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            destination.mkdir(parents=True)
            (source / "family.pa0").write_bytes(b"payload")
            records = inventory_direct_files(source)
            with patch.object(immutable_inventory, "copy_verified_file") as copy_file:
                with self.assertRaisesRegex(ValueError, "overwrite"):
                    materialize_direct_inventory(source, destination, records)
            copy_file.assert_not_called()

    def test_materialization_accepts_uppercase_manifest_digests(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"payload")
            records = inventory_direct_files(source)
            records[0]["sha256"] = records[0]["sha256"].lower()
            copied = materialize_direct_inventory(source, destination, records)
            self.assertEqual(copied[0]["sha256"], records[0]["sha256"].upper())
            self.assertEqual((destination / "family.pa0").read_bytes(), b"payload")

    @unittest.skipUnless(__import__("os").name == "nt", "Windows path regression")
    def test_materialization_supports_run_length_windows_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "accelerator_main.processed.gem").write_bytes(b"payload")
            parent = root
            while len(str(parent / ".family.staging-" / "accelerator_main.processed.gem")) < 300:
                parent /= "run_path_padding"
            destination = parent / "family"
            copied = materialize_direct_inventory(
                source, destination, inventory_direct_files(source)
            )
            self.assertEqual(copied[0]["bytes"], len(b"payload"))

    def test_materialization_rejects_source_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"original")
            records = inventory_direct_files(source)
            (source / "family.pa0").write_bytes(b"changed")
            with self.assertRaisesRegex(RuntimeError, "differs"):
                materialize_direct_inventory(source, root / "run", records)

    def test_materialization_publishes_the_complete_directory_in_one_rename(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"zero")
            (source / "family.pa36").write_bytes(b"mode")
            records = inventory_direct_files(source)
            real_replace = immutable_inventory.os.replace
            replacements: list[tuple[Path, Path]] = []

            def recording_replace(old: str | Path, new: str | Path) -> None:
                replacements.append((Path(old), Path(new)))
                real_replace(old, new)

            with patch.object(immutable_inventory.os, "replace", side_effect=recording_replace):
                materialize_direct_inventory(source, destination, records)
            self.assertEqual(len(replacements), 1)
            self.assertEqual(replacements[0][1], destination)
            self.assertTrue(replacements[0][0].name.startswith(".family.staging-"))

    def test_source_drift_during_copy_leaves_no_destination_or_staging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            payload = source / "family.pa0"
            payload.write_bytes(b"original")
            records = inventory_direct_files(source)
            real_copy = immutable_inventory.snapshot_immutable_file

            def mutate_then_copy(
                old: Path, new: Path, record: dict[str, object]
            ) -> dict[str, object]:
                old.write_bytes(b"changed")
                return real_copy(old, new, record)

            with patch.object(immutable_inventory, "snapshot_immutable_file", side_effect=mutate_then_copy):
                with self.assertRaisesRegex(RuntimeError, "differs from manifest"):
                    materialize_direct_inventory(source, destination, records)
            self.assertFalse(destination.exists())
            self.assertEqual(list((root / "run").glob(".*.staging-*")), [])

    def test_copy_failure_cleans_a_read_only_staging_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            payload = source / "family.pa0"
            payload.write_bytes(b"original")
            payload.chmod(0o444)
            records = inventory_direct_files(source)
            with patch.object(
                immutable_inventory,
                "_make_file_writable",
                side_effect=RuntimeError("simulated writable-attribute failure"),
            ):
                with self.assertRaisesRegex(RuntimeError, "writable-attribute"):
                    materialize_direct_inventory(source, destination, records)
            self.assertFalse(destination.exists())
            self.assertEqual(list((root / "run").glob(".*.staging-*")), [])

    def test_persisted_copy_mismatch_fails_closed_and_cleans_staging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            destination = root / "run" / "family"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"source bytes")
            records = inventory_direct_files(source)

            def corrupt_stream_copy(
                old: Path, new: Path, *, flush_source_before_copy: bool
            ) -> None:
                del old, flush_source_before_copy
                new.write_bytes(b"wrong bytes!")

            with patch.object(
                immutable_inventory, "_copy_file_bytes", side_effect=corrupt_stream_copy
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "immutable source differs from its manifest"
                ):
                    materialize_direct_inventory(source, destination, records)
            self.assertFalse(destination.exists())
            self.assertEqual(list((root / "run").glob(".*.staging-*")), [])

    def test_persisted_copy_retries_one_late_source_change(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pa"
            destination = root / "destination.pa"
            source.write_bytes(b"settled bytes")
            real_copy = immutable_inventory._copy_file_bytes
            calls = 0

            def stale_then_stream(
                old: Path, new: Path, *, flush_source_before_copy: bool
            ) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    new.write_bytes(b"stale bytes!!")
                else:
                    real_copy(
                        old, new, flush_source_before_copy=flush_source_before_copy
                    )

            with patch.object(
                immutable_inventory, "_copy_file_bytes", side_effect=stale_then_stream
            ):
                record = immutable_inventory.copy_verified_file(source, destination)
            self.assertEqual(calls, 2)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(
                record["sha256"], hashlib.sha256(source.read_bytes()).hexdigest().upper()
            )

    @unittest.skipUnless(__import__("os").name == "nt", "Windows copy regression")
    def test_windows_large_file_path_uses_unbuffered_robocopy(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pa"
            destination = root / "published" / "source.pa"
            source.write_bytes(b"large-path-fixture")
            real_run = subprocess.run
            real_flush = immutable_inventory.flush_writable_source
            with patch.object(
                immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 0
            ), patch.object(
                subprocess, "run", wraps=real_run
            ) as run, patch.object(
                immutable_inventory, "flush_writable_source", wraps=real_flush
            ) as flush:
                record = immutable_inventory.copy_verified_file(source, destination)
            self.assertGreaterEqual(run.call_count, 2)
            self.assertTrue(all("/J" in call.args[0] for call in run.call_args_list))
            self.assertEqual(flush.call_count, 2)
            self.assertTrue(all(call.args == (source,) for call in flush.call_args_list))
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(record["bytes"], len(b"large-path-fixture"))

    @unittest.skipUnless(__import__("os").name == "nt", "Windows copy regression")
    def test_windows_large_copy_retries_when_buffered_and_persisted_views_differ(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pa"
            destination = root / "published" / "source.pa"
            source.write_bytes(b"settled-large-payload")
            real_copy = immutable_inventory._copy_file_bytes
            calls = 0

            def stale_first_persisted_projection(
                old: Path, new: Path, *, flush_source_before_copy: bool
            ) -> None:
                nonlocal calls
                calls += 1
                real_copy(old, new, flush_source_before_copy=flush_source_before_copy)
                if calls == 2:
                    new.write_bytes(b"different-durable-view")

            with patch.object(
                immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 0
            ), patch.object(
                immutable_inventory,
                "_copy_file_bytes",
                side_effect=stale_first_persisted_projection,
            ):
                record = immutable_inventory.copy_verified_file(source, destination)
            self.assertEqual(calls, 6)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(
                record["sha256"], hashlib.sha256(source.read_bytes()).hexdigest().upper()
            )

    @unittest.skipUnless(__import__("os").name == "nt", "Windows copy regression")
    def test_windows_large_copy_can_settle_after_three_transient_projections(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pa"
            destination = root / "published" / "source.pa"
            source.write_bytes(b"eventually-settled-large-payload")
            real_copy = immutable_inventory._copy_file_bytes
            calls = 0

            def three_stale_persisted_projections(
                old: Path, new: Path, *, flush_source_before_copy: bool
            ) -> None:
                nonlocal calls
                calls += 1
                real_copy(old, new, flush_source_before_copy=flush_source_before_copy)
                if calls in {2, 4, 6}:
                    new.write_bytes(f"transient-{calls}".encode())

            with patch.object(
                immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 0
            ), patch.object(
                immutable_inventory,
                "_copy_file_bytes",
                side_effect=three_stale_persisted_projections,
            ), patch.object(immutable_inventory.time, "sleep") as sleep:
                record = immutable_inventory.copy_verified_file(source, destination)
            self.assertEqual(calls, 10)
            self.assertEqual(sleep.call_count, 4)
            self.assertEqual(destination.read_bytes(), source.read_bytes())
            self.assertEqual(
                record["sha256"], hashlib.sha256(source.read_bytes()).hexdigest().upper()
            )

    @unittest.skipUnless(__import__("os").name == "nt", "Windows copy regression")
    def test_immutable_snapshot_never_flushes_source_that_lost_readonly_bit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.pa"
            destination = root / "snapshot" / source.name
            source.write_bytes(b"immutable-payload")
            record = inventory_direct_files(root)[0]
            with patch.object(
                immutable_inventory, "WINDOWS_UNBUFFERED_COPY_THRESHOLD_BYTES", 0
            ), patch.object(
                immutable_inventory,
                "flush_writable_source",
                side_effect=AssertionError("immutable source opened for write"),
            ):
                actual = immutable_inventory.snapshot_immutable_file(
                    source, destination, record
                )
            self.assertEqual(actual, record)

    def test_inventory_and_v3_digests_match_frozen_compact_json_protocol(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "b.pa1").write_bytes(b"b")
            (root / "a.pa0").write_bytes(b"aa")
            records = inventory_direct_files(root)
        self.assertEqual([record["name"] for record in records], ["a.pa0", "b.pa1"])
        expected_payload = hashlib.sha256(
            b'[{"name":"a.pa0","bytes":2,"sha256":"'
            + records[0]["sha256"].encode("ascii")
            + b'"},{"name":"b.pa1","bytes":1,"sha256":"'
            + records[1]["sha256"].encode("ascii")
            + b'"}]'
        ).hexdigest()
        self.assertEqual(payload_sha256(records), expected_payload)
        cache_key = "a" * 64
        input_text = generation_input(cache_key, expected_payload, "run-1")
        self.assertEqual(
            input_text,
            '{"schema_version":1,"cache_key":"' + cache_key
            + '","payload_sha256":"' + expected_payload + '","provider_run_id":"run-1"}',
        )
        self.assertEqual(
            generation_sha256(input_text), hashlib.sha256(input_text.encode("utf-8")).hexdigest()
        )

    def test_rejects_extra_fields_duplicate_and_nested_names(self) -> None:
        digest = "a" * 64
        for records in (
            [{"name": "x.pa0", "bytes": 1, "sha256": digest, "extra": 1}],
            [{"name": "x.pa0", "bytes": 1, "sha256": digest}, {"name": "x.pa0", "bytes": 1, "sha256": digest}],
            [{"name": "nested/x.pa0", "bytes": 1, "sha256": digest}],
        ):
            with self.assertRaises(ValueError):
                validate_direct_inventory(records)

    def test_cli_emits_the_same_v3_description(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "family.pa0").write_bytes(b"payload")
            completed = subprocess.run(
                [
                    sys.executable, "-m", "msplatform.execution.cache_generation",
                    "--directory", str(root), "--cache-key", "b" * 64,
                    "--provider-run-id", "run-2",
                ],
                text=True, encoding="utf-8", capture_output=True, check=True, cwd=REPO, timeout=30,
            )
        document = json.loads(completed.stdout)
        self.assertEqual(document["payload_sha256"], payload_sha256(document["files"]))
        self.assertEqual(document["generation_sha256"], generation_sha256(document["generation_input"]))

    def test_cli_rejects_stability_flag_in_materialization_mode(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"payload")
            manifest = root / "manifest.json"
            manifest.write_text(
                json.dumps({"files": inventory_direct_files(source)}), encoding="utf-8"
            )
            completed = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "msplatform.execution.cache_generation",
                    "--directory",
                    str(source),
                    "--materialize-manifest",
                    str(manifest),
                    "--destination",
                    str(root / "destination"),
                    "--require-stable-inventory",
                ],
                text=True,
                encoding="utf-8",
                capture_output=True,
                check=False,
                cwd=REPO,
                timeout=30,
            )
        self.assertEqual(completed.returncode, 2)
        self.assertIn(
            "materialization does not accept digest-generation arguments",
            completed.stderr,
        )


if __name__ == "__main__":
    unittest.main()
