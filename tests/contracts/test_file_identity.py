from __future__ import annotations

import msplatform.execution.retention as _canonical_retention

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from msplatform.io.file_identity import HASH_CHUNK_BYTES, canonical_json_sha256, file_sha256, file_sha256_unbuffered, files_have_same_identity, files_match_manifest_records
from msplatform.io.file_identity import repository_text_sha256
from msplatform.io import file_identity
from msplatform.io import file_identity as execution_file_identity


def legacy_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest().upper()


class FileIdentityTest(unittest.TestCase):
    def test_frozen_json_preserves_bytes_and_rejects_conflicting_publishers(self):
        import json
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / 'nested' / 'source.json'
            value = {'name': '离子', 'count': 1}
            file_identity.write_frozen_json(path, value)
            expected = (json.dumps(value, indent=2, allow_nan=False) + '\n').encode('utf-8')
            self.assertEqual(path.read_bytes(), expected)
            file_identity.write_frozen_json(path, value)
            with self.assertRaisesRegex(ValueError, 'refuse to replace'):
                file_identity.write_frozen_json(path, {'count': 2})
            self.assertEqual(path.read_bytes(), expected)
            race = root / 'race.json'
            def other_writer(_temporary, destination):
                Path(destination).write_bytes(expected)
                raise FileExistsError(destination)
            with patch.object(file_identity, 'publish_new_file', side_effect=other_writer):
                file_identity.write_frozen_json(race, value)
            self.assertEqual(race.read_bytes(), expected)
            conflict = root / 'conflict.json'
            def conflicting_writer(_temporary, destination):
                Path(destination).write_bytes(b'{"other": true}')
                raise FileExistsError(destination)
            with patch.object(file_identity, 'publish_new_file', side_effect=conflicting_writer):
                with self.assertRaisesRegex(ValueError, 'refuse to replace'):
                    file_identity.write_frozen_json(conflict, value)
            self.assertEqual(conflict.read_bytes(), b'{"other": true}')
            self.assertEqual(sorted(p.name for p in root.iterdir()), ['conflict.json', 'nested', 'race.json'])

    @unittest.skipUnless(os.name == "nt", "requires Windows read-share exclusion")
    def test_held_read_file_denies_write_replace_without_hash_or_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'historical.pa'
            replacement = Path(directory) / 'replacement.pa'
            path.write_bytes(b'original payload')
            replacement.write_bytes(b'new payload')
            with mock.patch.object(file_identity,'file_sha256',side_effect=AssertionError('read hold must not hash')):
                with self.assertRaisesRegex(RuntimeError,'original reader failure'):
                    with file_identity.held_read_file(path) as held:
                        self.assertEqual(held,path.resolve())
                        self.assertFalse(isinstance(held,file_identity.FileIdentityGuard))
                        with self.assertRaises(PermissionError):path.write_bytes(b'changed')
                        with self.assertRaises(PermissionError):replacement.replace(path)
                        self.assertEqual(path.read_bytes(),b'original payload')
                        raise RuntimeError('original reader failure')
            replacement.replace(path)
            self.assertEqual(path.read_bytes(),b'new payload')
            with path.open('r+b'):
                with self.assertRaises(OSError):
                    with file_identity.held_read_file(path):
                        pass

    @unittest.skipUnless(os.name == "nt", "requires Windows unbuffered file API")
    def test_unbuffered_cli_reports_digest_and_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cli file.bin"
            payload = b"cli unbuffered identity" * 257
            path.write_bytes(payload)
            command = [sys.executable, "-m", "msplatform.io.file_identity", "--unbuffered"]
            repo_root = Path(__file__).resolve().parents[2]
            result = subprocess.run(command + [str(path)], cwd=repo_root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), hashlib.sha256(payload).hexdigest().upper())
            missing = subprocess.run(command + [str(path.with_name("missing.bin"))], cwd=repo_root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(missing.returncode, 0)
            self.assertEqual(missing.stdout, "")
            conflict = subprocess.run(command + [str(path), "--left", str(path)], cwd=repo_root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(conflict.returncode, 0)

    @unittest.skipUnless(os.name == "nt", "requires Windows unbuffered file API")
    def test_selected_cli_preserves_non_ascii_missing_path_diagnostic(self) -> None:
        import ctypes

        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "不存在的文件.bin"
            repo_root = Path(__file__).resolve().parents[2]
            command = [sys.executable, "-I", "-S", "-B", "-X", "utf8",
                       str(repo_root / "src/msplatform/io/file_identity.py")]
            for arguments in (("--unbuffered", str(missing)),
                              ("--left", str(missing), "--right", str(missing))):
                with self.subTest(mode=arguments[0]):
                    result = subprocess.run(command + list(arguments), cwd=repo_root,
                                            capture_output=True, timeout=30)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, b"")
                    diagnostic = result.stderr.decode("utf-8", errors="strict")
                    self.assertIn("WinError 2", diagnostic)
                    if arguments[0] == "--unbuffered":
                        expected_error = ctypes.WinError(2)
                    else:
                        with self.assertRaises(FileNotFoundError) as expected:
                            missing.stat()
                        expected_error = expected.exception
                        self.assertIn(repr(str(missing)), diagnostic)
                    self.assertIn(str(expected_error), diagnostic)

    @unittest.skipUnless(os.name == "nt", "requires Windows unbuffered file API")
    def test_unbuffered_matches_hashlib_at_sector_and_chunk_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unbuffered.bin"
            for size in (0, 1, 511, 512, 513, 4095, 4096, 4097,
                         HASH_CHUNK_BYTES - 1, HASH_CHUNK_BYTES, HASH_CHUNK_BYTES + 1,
                         2 * HASH_CHUNK_BYTES + 37):
                with self.subTest(size=size):
                    payload = (bytes(range(256)) * ((size + 255) // 256))[:size]
                    path.write_bytes(payload)
                    self.assertEqual(file_sha256_unbuffered(path), hashlib.sha256(payload).hexdigest().upper())
                    self.assertEqual(path.read_bytes(), payload)

    @unittest.skipUnless(os.name == "nt", "requires Windows unbuffered file API")
    def test_unbuffered_failures_release_handle_and_allocation(self) -> None:
        import ctypes

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "failure.bin"
            path.write_bytes(b"fixture")
            for stage in ("GetFileSizeEx", "GetFileInformationByHandleEx", "VirtualAlloc", "ReadFile", "short_read", "digest"):
                with self.subTest(stage=stage):
                    api = execution_file_identity._windows_file_api()
                    wrapped = mock.Mock(wraps=api)
                    if stage == "short_read":
                        wrapped.ReadFile.return_value = 1
                    elif stage != "digest":
                        def fail(*args):
                            ctypes.set_last_error(5)
                            return 0
                        getattr(wrapped, stage).side_effect = fail
                    with mock.patch.object(execution_file_identity, "_windows_file_api", return_value=wrapped):
                        if stage == "digest":
                            with mock.patch.object(execution_file_identity.hashlib, "sha256", side_effect=RuntimeError("digest failure")):
                                with self.assertRaisesRegex(RuntimeError, "digest failure"):
                                    file_sha256_unbuffered(path)
                        else:
                            with self.assertRaises(OSError):
                                file_sha256_unbuffered(path)
                    self.assertEqual(wrapped.CloseHandle.call_count, 1)
                    self.assertEqual(wrapped.VirtualFree.call_count, int(stage in {"ReadFile", "short_read", "digest"}))
                    # The fixture is writable again only after the denied-write handle closes.
                    path.write_bytes(b"fixture")

    @unittest.skipUnless(os.name == "nt", "requires Windows unbuffered file API")
    def test_unbuffered_denies_writers_and_replacement_while_reading(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "protected.bin"
            path.write_bytes(b"fixture")
            api = execution_file_identity._windows_file_api()
            wrapped = mock.Mock(wraps=api)

            def read(*args):
                with self.assertRaises(OSError):
                    path.write_bytes(b"changed")
                with self.assertRaises(OSError):
                    path.unlink()
                return api.ReadFile(*args)

            wrapped.ReadFile.side_effect = read
            with mock.patch.object(execution_file_identity, "_windows_file_api", return_value=wrapped):
                self.assertEqual(file_sha256_unbuffered(path), hashlib.sha256(b"fixture").hexdigest().upper())
            with path.open("r+b"):
                with self.assertRaises(OSError):
                    file_sha256_unbuffered(path)

    @unittest.skipUnless(os.name == "nt", "requires Windows write exclusion")
    def test_owned_producer_establishes_one_identity_and_properties_expire(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "owned.bin"
            path.write_bytes(b"fresh-output")
            with mock.patch.object(execution_file_identity, "file_sha256", wraps=file_sha256) as establish:
                with file_identity.guarded_file_identity(path) as guard:
                    self.assertEqual(guard.bytes_count, len(b"fresh-output"))
                    self.assertEqual(guard.sha256, hashlib.sha256(b"fresh-output").hexdigest().upper())
                    guard.assert_matches(path, expected_bytes=guard.bytes_count, expected_sha256=guard.sha256)
                    with self.assertRaises(OSError):
                        path.write_bytes(b"not allowed while protected")
                self.assertEqual(establish.call_count, 1)
            for attribute in ("bytes_count", "sha256"):
                with self.subTest(attribute=attribute), self.assertRaisesRegex(RuntimeError, "no longer active"):
                    getattr(guard, attribute)
            path.write_bytes(b"writable after release")

    @unittest.skipUnless(os.name == "nt", "requires Windows write exclusion")
    def test_owned_producer_expected_identity_must_be_supplied_as_a_pair(self) -> None:
        with mock.patch.object(execution_file_identity, "_windows_file_api") as native:
            for arguments in ({"expected_bytes": 0}, {"expected_sha256": "0" * 64}):
                with self.subTest(arguments=arguments), self.assertRaisesRegex(ValueError, "supplied together"):
                    with file_identity.guarded_file_identity("unused", **arguments):
                        self.fail("partial expectation must fail before opening")
            native.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "requires Windows write exclusion")
    def test_guarded_identity_denies_write_replace_and_hashes_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path, replacement = root / "protected.bin", root / "replacement.bin"
            path.write_bytes(b"fixture")
            replacement.write_bytes(b"replace")
            digest = legacy_sha256(path)
            with mock.patch.object(execution_file_identity, "file_sha256", wraps=file_sha256) as hash_once:
                with file_identity.guarded_file_identity(path, expected_bytes=7, expected_sha256=digest) as guard:
                    self.assertEqual(path.read_bytes(), b"fixture")
                    with self.assertRaises(OSError):
                        path.write_bytes(b"changed")
                    with self.assertRaises(OSError):
                        replacement.replace(path)
                    with self.assertRaises(OSError):
                        path.unlink()
                    for _ in range(3):
                        guard.assert_matches(path, expected_bytes=7, expected_sha256=digest.lower())
                    with self.assertRaises(ValueError):
                        guard.assert_matches(replacement, expected_bytes=7, expected_sha256=digest)
                    with self.assertRaises(ValueError):
                        guard.assert_matches(path, expected_bytes=7, expected_sha256="0" * 64)
                self.assertEqual(hash_once.call_count, 1)
            with self.assertRaisesRegex(RuntimeError, "no longer active"):
                guard.assert_matches(path, expected_bytes=7, expected_sha256=digest)
            replacement.replace(path)
            self.assertEqual(path.read_bytes(), b"replace")

    @unittest.skipUnless(os.name == "nt", "requires Windows write exclusion")
    def test_guarded_identity_failures_and_body_exception_release_handle(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "protected.bin"
            path.write_bytes(b"fixture")
            digest = legacy_sha256(path)
            for size, sha in ((6, digest), (7, "0" * 64)):
                with self.subTest(size=size, sha=sha):
                    with self.assertRaises(ValueError):
                        with file_identity.guarded_file_identity(path, expected_bytes=size, expected_sha256=sha):
                            self.fail("invalid identity was yielded")
                    path.write_bytes(b"fixture")
            with mock.patch.object(execution_file_identity, "file_sha256", side_effect=RuntimeError("hash failed")):
                with self.assertRaisesRegex(RuntimeError, "hash failed"):
                    with file_identity.guarded_file_identity(path, expected_bytes=7, expected_sha256=digest):
                        self.fail("hash failure was yielded")
            path.write_bytes(b"fixture")
            with self.assertRaisesRegex(RuntimeError, "consumer failed"):
                with file_identity.guarded_file_identity(path, expected_bytes=7, expected_sha256=digest) as guard:
                    raise RuntimeError("consumer failed")
            with self.assertRaisesRegex(RuntimeError, "no longer active"):
                guard.assert_matches(path, expected_bytes=7, expected_sha256=digest)
            path.write_bytes(b"fixture")
            with path.open("r+b"):
                with self.assertRaises(OSError):
                    with file_identity.guarded_file_identity(path, expected_bytes=7, expected_sha256=digest):
                        self.fail("existing writer must block guard")

    def test_guarded_identity_non_windows_fails_without_hashing(self) -> None:
        with mock.patch.object(execution_file_identity.os, "name", "posix"):
            with mock.patch.object(execution_file_identity, "file_sha256") as hash_file:
                with self.assertRaisesRegex(OSError, "Windows write exclusion"):
                    with file_identity.guarded_file_identity("unused", expected_bytes=0, expected_sha256="0" * 64):
                        self.fail("unsupported guard was yielded")
                hash_file.assert_not_called()

    def test_fixed_content_and_empty_file_match_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in (("empty.bin", b""), ("fixed.bin", b"mass-spectrometry\n")):
                path = root / name
                path.write_bytes(content)
                self.assertEqual(file_sha256(path), hashlib.sha256(content).hexdigest().upper())

    def test_cross_chunk_file_is_streamed_without_digest_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cross_chunk.bin"
            content = b"A" * HASH_CHUNK_BYTES + b"B" * 37
            path.write_bytes(content)
            self.assertEqual(file_sha256(path), hashlib.sha256(content).hexdigest().upper())

    def test_path_and_string_inputs_preserve_uppercase_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "identity.bin"
            path.write_bytes(b"case-sensitive-hex")
            expected = legacy_sha256(path)
            self.assertEqual(file_sha256(path), expected)
            self.assertEqual(file_sha256(str(path)), expected)
            self.assertEqual(file_sha256(path), file_sha256(path).upper())
            self.assertTrue(any(character in "ABCDEF" for character in expected))

    def test_missing_file_preserves_file_not_found_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                file_sha256(Path(directory) / "missing.bin")

    def test_repository_text_identity_is_line_ending_invariant(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lf = root / "lf.json"
            crlf = root / "crlf.json"
            legacy_cr = root / "cr.json"
            lf.write_bytes(b'{"value": 1}\n')
            crlf.write_bytes(b'{"value": 1}\r\n')
            legacy_cr.write_bytes(b'{"value": 1}\r')
            expected = repository_text_sha256(lf)
            self.assertEqual(repository_text_sha256(crlf), expected)
            self.assertEqual(repository_text_sha256(legacy_cr), expected)
            self.assertNotEqual(file_sha256(crlf), expected)

    def test_canonical_json_identity_ignores_mapping_order_and_rejects_nan(self) -> None:
        self.assertEqual(
            canonical_json_sha256({"a": [1, 2], "b": "ion"}),
            canonical_json_sha256({"b": "ion", "a": [1, 2]}),
        )
        with self.assertRaises(ValueError):
            canonical_json_sha256({"nonfinite": float("nan")})

    def test_manifest_record_fields_are_byte_for_byte_unchanged(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / "payload.bin"
            path.write_bytes(b"manifest-record-contract")
            digest = legacy_sha256(path)
            expected_absolute = {
                "path": str(path),
                "exists": True,
                "bytes": path.stat().st_size,
                "sha256": digest,
            }
            self.assertEqual(
                json.dumps(_canonical_retention.file_record(path), separators=(",", ":")),
                json.dumps(expected_absolute, separators=(",", ":")),
            )

    def test_manifest_record_comparison_is_shared_byte_identity_primitive(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = root / "payload.bin"
            payload.write_bytes(b"cached-pa-bytes")
            record = {
                "name": payload.name,
                "bytes": payload.stat().st_size,
                "sha256": file_sha256(payload),
            }
            self.assertTrue(files_match_manifest_records(root, [record]))
            record["sha256"] = "0" * 64
            self.assertFalse(files_match_manifest_records(root, [record]))

    def test_pair_comparison_uses_size_then_shared_byte_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            left, same, different = root / "left.bin", root / "same.bin", root / "other.bin"
            left.write_bytes(b"same bytes")
            same.write_bytes(b"same bytes")
            different.write_bytes(b"different!")
            self.assertTrue(files_have_same_identity(left, same))
            self.assertFalse(files_have_same_identity(left, different))


if __name__ == "__main__":
    unittest.main()
