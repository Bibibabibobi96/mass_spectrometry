from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from msplatform.execution import capacity_ledger
from tests.test_support.historical_capacity_witness import record_historical_object
from tests.test_support.capacity_protection_witness import write_lease
from msplatform.execution.verify_artifact_layout import (
    legacy_identity,
    verify_cache,
    verify_formal,
    verify_integration_cache_entry,
    verify_project,
    verify_verified_pulse_cache_entry,
)
from msplatform.applications.artifact_layout_verification import (
    add_layout_verification_arguments, run_layout_verification, verify_artifacts_root,
)
from tests.contracts.test_artifact_identity_archive import (
    CURRENT,
    LEGACY,
    retirement_fixture,
)
from msplatform.adapters.simion.pa_family_records import validate_pa_family_cache_generation
from msplatform.adapters.simion.recorded_pa_family import read_recorded_pa_family
from tests.simion.test_pa_family_cache import write_historical_family


RUN_ID = "20260721_120000__sim__cross__formal-validation__n100"


def main():
    parser = argparse.ArgumentParser()
    add_layout_verification_arguments(parser)
    run_layout_verification(parser.parse_args(), parser)


def write_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")


def record(path: Path, root: Path) -> dict[str, object]:
    return {
        "path": path.relative_to(root).as_posix(),
        "bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper(),
    }


class ArtifactLayoutIdentityTests(unittest.TestCase):
    def test_current_public_layout_command_and_retired_module(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repo / "src")
        result = subprocess.run(
            [sys.executable, "-m", "msplatform", "verify-artifact-layout", "--help"],
            cwd=repo, env=env, capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--verify-hashes", result.stdout)
        self.assertIn("--archived-releases-only", result.stdout)
        retired = subprocess.run(
            [sys.executable, "-m", "msplatform.backends.simion.verify_artifact_layout", "--help"],
            cwd=repo, env=env, capture_output=True, text=True, check=False, timeout=30,
        )
        self.assertNotEqual(retired.returncode, 0)
        self.assertIn("No module named", retired.stderr)

    def test_public_cli_current_and_historical_inventory_are_separate(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as directory:
            workspace = Path(directory)
            artifacts = workspace / "explicit inventory"
            owner = artifacts / "components" / "rf_multipole"
            owner.mkdir(parents=True)
            (owner / "00_README.txt").write_text("owner", encoding="utf-8")
            command = [sys.executable, "-m", "msplatform", "verify-artifact-layout"]
            env = {**os.environ, "PYTHONPATH": str(repo / "src")}

            def invoke(root, *extra):
                return subprocess.run([*command, str(root), *extra], cwd=workspace, env=env,
                                      capture_output=True, text=True, check=False, timeout=30)

            current = invoke(artifacts)
            self.assertEqual(current.returncode, 0, current.stderr)
            self.assertIn("ARTIFACT_LAYOUT=PASS PROJECTS=1", current.stdout)
            self.assertIn("SCOPE=current", current.stdout)
            self.assertFalse((artifacts / "projects").exists())
            self.assertFalse((artifacts / "common").exists())
            self.assertFalse((artifacts / ".msplatform-store").exists())

            legacy = artifacts / "projects"
            old_owner = legacy / "rf_multipole"
            old_owner.mkdir(parents=True)
            (old_owner / "00_README.txt").write_text("history", encoding="utf-8")
            witness = old_owner / "not-a-registered-file.txt"
            witness.write_bytes(b"historical corruption is read-only")
            current = invoke(artifacts)
            self.assertEqual(current.returncode, 0, current.stderr)
            self.assertIn("ARTIFACT_LAYOUT=PASS PROJECTS=1", current.stdout)
            wrong_root = invoke(legacy)
            self.assertNotEqual(wrong_root.returncode, 0)
            self.assertIn("Pass the artifact total root", wrong_root.stderr)
            self.assertIn("--historical", wrong_root.stderr)
            historical = invoke(artifacts, "--historical")
            self.assertNotEqual(historical.returncode, 0)
            self.assertIn(witness.name, historical.stderr)
            self.assertEqual(witness.read_bytes(), b"historical corruption is read-only")
            witness.unlink()
            historical = invoke(artifacts, "--historical")
            self.assertEqual(historical.returncode, 0, historical.stderr)
            self.assertIn("SCOPE=historical", historical.stdout)
            (owner / "00_README.txt").unlink()
            owner.rmdir()
            owner.parent.rmdir()
            current = invoke(artifacts)
            self.assertNotEqual(current.returncode, 0)
            self.assertIn("No current artifact layout collections", current.stderr)

    @staticmethod
    def _common_pa_family_identity() -> dict[str, object]:
        return {
            "geometry": {"resolved_sha256": "A" * 64},
            "gem": {"source_sha256": "B" * 64},
            "basis_namespace": "analyzer",
            "mesh": {"mm_per_grid_unit": [2, 1, 1]},
            "grid_phase": {"origin_mm": [0, 0, 0]},
            "surface": "none",
            "simion_identity": {"product_version": "2020"},
            "refine_policy": {"mode": "standard"},
            "builder_identity": {"source_sha256": "C" * 64},
        }

    def write_common_pa_family_cache(self, artifacts: Path, *, recovery_policy: str = "none") -> Path:
        cache_root = artifacts / "common" / "simion" / "pa_family_cache"
        producer = artifacts / "projects" / "fixture" / "runs" / RUN_ID
        config = producer / "run_config.json"
        write_json(config, {
            "run_id": RUN_ID, "project": "fixture",
            "capacity_ledger_lifecycle": {
                "schema_version": 1, "enabled": True,
                "artifact_root": str(artifacts.resolve()),
            },
        })
        capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
        record_historical_object(
            artifacts, path=producer, object_class="light_evidence",
            bytes_count=config.stat().st_size, owner="layout-test",
        )
        source = producer/'source'
        source.mkdir(parents=True)
        (source/'family.pa0').write_text('PA family\n', encoding='utf-8')
        publication = write_historical_family(
            cache_root, self._common_pa_family_identity(), source, ('family.pa0',),
            recovery_policy=recovery_policy, owner='layout-test', producer_run_config=config,
        )
        return publication.generation_directory

    def write_reusable_cache(
        self,
        entry: Path,
        role: str,
        project_id: str,
        names: tuple[str, ...],
        *,
        critical_options: dict | None = None,
    ) -> Path:
        identity = {
            "schema_version": 2,
            "role": role,
            "project_id": project_id,
            "solver": {
                "name": "SIMION",
                "product_version": "2020",
                "executable_sha256": "E" * 64,
            },
            "critical_options": critical_options or {"refine_convergence": "5e-7"},
        }
        key_input = json.dumps(identity, separators=(",", ":"))
        cache_key = hashlib.sha256(key_input.encode()).hexdigest()
        key_directory = entry.parent / cache_key
        staging = key_directory / "generations" / "staging"
        staging.mkdir(parents=True)
        records = []
        for name in names:
            path = staging / name
            path.write_text(f"cached {name}\n", encoding="utf-8")
            item = record(path, staging)
            item.pop("path")
            records.append({"name": name, **item})
        payload_sha256 = hashlib.sha256(
            json.dumps(records, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        generation_input = json.dumps(
            {
                "schema_version": 1,
                "cache_key": cache_key,
                "payload_sha256": payload_sha256,
                "provider_run_id": None,
            },
            separators=(",", ":"),
        )
        generation_sha256 = hashlib.sha256(generation_input.encode("utf-8")).hexdigest()
        entry = staging.parent / generation_sha256
        staging.rename(entry)
        write_json(
            entry / "cache_manifest.json",
            {
                "schema_version": 3,
                "role": role,
                "cache_key": cache_key,
                "provider_run_id": None,
                "cache_key_input": key_input,
                "identity": identity,
                "payload_sha256": payload_sha256,
                "generation_sha256": generation_sha256,
                "generation_input": generation_input,
                "files": records,
            },
        )
        write_json(
            key_directory / "current_generation.json",
            {
                "schema_version": 1,
                "role": role,
                "cache_key": cache_key,
                "generation_sha256": generation_sha256,
                "payload_sha256": payload_sha256,
                "generation_relative_path": f"generations/{generation_sha256}",
            },
        )
        return entry

    def test_artifacts_root_rejects_files_beside_projects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            verify_artifacts_root(projects.parent, historical=True)
            (artifacts / "probe.txt").write_text("stray\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "unexpected top-level"):
                verify_artifacts_root(projects.parent, historical=True)

    @unittest.skipUnless(os.name == "nt", "execution aliases use Windows directory junctions")
    def test_common_execution_aliases_require_bounded_directory_junctions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            aliases = artifacts / "common" / "execution_aliases"
            aliases.mkdir(parents=True)
            target = projects / "fixture"
            target.mkdir()
            sentinel = target / "payload.txt"
            sentinel.write_text("target stays untouched", encoding="utf-8")
            alias = aliases / "run_fixture"
            for destination in (target, Path(directory)):
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-Command",
                     "New-Item -ItemType Junction -Path $env:LAYOUT_ALIAS -Target $env:LAYOUT_TARGET | Out-Null"],
                    cwd=directory,
                    env={**os.environ, "LAYOUT_ALIAS": str(alias), "LAYOUT_TARGET": str(destination)},
                    text=True, capture_output=True, check=False, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                try:
                    verify_artifacts_root(projects.parent, historical=True)
                finally:
                    os.rmdir(alias)
                self.assertEqual(sentinel.read_text(encoding="utf-8"), "target stays untouched")
            alias.mkdir()
            with self.assertRaisesRegex(AssertionError, "invalid execution aliases"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_common_host_resource_database_is_exact_regular_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            projects = Path(directory) / "artifacts" / "projects"
            projects.mkdir(parents=True)
            common = projects.parent / "common"
            common.mkdir()
            database = common / "host_resources.sqlite3"
            database.write_bytes(b"layout does not open the mutable resource database")
            verify_artifacts_root(projects.parent, historical=True)
            backup = common / "host_resources.pre-reboot-20260924.sqlite3"
            backup.write_bytes(b"unregistered historical snapshot")
            with self.assertRaisesRegex(AssertionError, "unexpected common artifact entries"):
                verify_artifacts_root(projects.parent, historical=True)
            backup.unlink()
            database.unlink()
            database.mkdir()
            with self.assertRaisesRegex(AssertionError, "host resource database must be a regular file"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_artifacts_root_accepts_only_valid_common_pa_family_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)

            verify_artifacts_root(projects.parent, historical=True)

            runtime = generation.parents[2] / ".staging"
            (runtime / "partial-generation").mkdir(parents=True)
            with self.assertRaisesRegex(AssertionError, "runtime directory is not empty"):
                verify_artifacts_root(projects.parent, historical=True)
            (runtime / "partial-generation").rmdir()
            family = generation / "family.pa0"
            family.chmod(family.stat().st_mode | 0o200)
            family.write_text("tampered\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "generation differs"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_common_layout_reads_metadata_by_default_and_deep_audit_rejects_same_size_change(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)
            with patch("msplatform.adapters.simion.pa_family_records._verify_payload_record",
                       side_effect=AssertionError("layout read payload bytes")):
                verify_artifacts_root(projects.parent, historical=True)
            family = generation / "family.pa0"
            family.chmod(family.stat().st_mode | 0o200)
            before = family.read_bytes()
            family.write_bytes(b"X" + before[1:])
            verify_artifacts_root(projects.parent, historical=True)  # Metadata PASS does not assert payload content.
            with self.assertRaisesRegex(AssertionError, "generation differs"):
                verify_artifacts_root(projects.parent, historical=True, verify_hashes=True)
            family.write_bytes(before)
            verify_artifacts_root(projects.parent, historical=True, verify_hashes=True)

    def test_common_layout_accepts_published_parity_without_default_payload_reads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts, recovery_policy="xor")
            manifest = validate_pa_family_cache_generation(generation, verify_payload=False)
            with patch("msplatform.adapters.simion.pa_family_records._verify_payload_record",
                       side_effect=AssertionError("metadata read PA or parity payload")):
                verify_artifacts_root(projects.parent, historical=True)
            with patch("msplatform.adapters.simion.recorded_pa_layout.read_recorded_pa_family",
                       wraps=read_recorded_pa_family) as verify:
                verify_artifacts_root(projects.parent, historical=True, verify_hashes=True)
            self.assertEqual(verify.call_count, 1)
            self.assertTrue(verify.call_args.kwargs["verify_payload"])
            parity = generation.parents[1] / "recovery" / generation.name / manifest["redundancy"]["groups"][0]["bundle"] / "payload.xor"
            parity.chmod(parity.stat().st_mode | 0o200)
            before = parity.read_bytes()
            parity.write_bytes(b"X" + before[1:])
            verify_artifacts_root(projects.parent, historical=True)
            with self.assertRaisesRegex(AssertionError, "generation differs"):
                verify_artifacts_root(projects.parent, historical=True, verify_hashes=True)

    def test_common_layout_rejects_unregistered_recovery_tree_entries(self) -> None:
        for mutation in ("empty", "unregistered", "generation", "group", "file", "manifest"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as directory:
                artifacts = Path(directory) / "artifacts"
                projects = artifacts / "projects"
                projects.mkdir(parents=True)
                policy = "none" if mutation in {"empty", "unregistered"} else "xor"
                generation = self.write_common_pa_family_cache(artifacts, recovery_policy=policy)
                recovery = generation.parents[1] / "recovery"
                if mutation == "empty":
                    recovery.mkdir()
                elif mutation == "unregistered":
                    (recovery / generation.name / "unregistered").mkdir(parents=True)
                elif mutation == "generation":
                    (recovery / ("A" * 64)).mkdir()
                elif mutation == "group":
                    (recovery / generation.name / "unregistered").mkdir()
                else:
                    group = next((recovery / generation.name).iterdir())
                    if mutation == "file":
                        (group / "unregistered.txt").write_text("not declared", encoding="utf-8")
                    else:
                        metadata = group / "xor_parity_manifest.json"
                        metadata.chmod(metadata.stat().st_mode | 0o200)
                        metadata.write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(AssertionError, "generation differs"):
                    verify_artifacts_root(projects.parent, historical=True)

    @unittest.skipUnless(os.name == "nt", "directory reparse test uses Windows junctions")
    def test_common_layout_rejects_recovery_directory_reparse_points(self) -> None:
        for level in ("root", "generation", "group", "broken-root"):
            with self.subTest(level=level), tempfile.TemporaryDirectory() as directory:
                artifacts = Path(directory) / "artifacts"
                projects = artifacts / "projects"
                projects.mkdir(parents=True)
                policy = "none" if level == "broken-root" else "xor"
                generation = self.write_common_pa_family_cache(artifacts, recovery_policy=policy)
                recovery = generation.parents[1] / "recovery"
                if level == "broken-root":
                    recovery.mkdir()
                target = recovery if level in {"root", "broken-root"} else recovery / generation.name
                if level == "group":
                    target = next(target.iterdir())
                moved = Path(directory) / "original-recovery"
                target.rename(moved)
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-Command",
                     "New-Item -ItemType Junction -Path $env:LAYOUT_ALIAS -Target $env:LAYOUT_TARGET | Out-Null"],
                    env={**os.environ, "LAYOUT_ALIAS": str(target), "LAYOUT_TARGET": str(moved)},
                    cwd=directory, capture_output=True, text=True, check=False, timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                if level == "broken-root":
                    moved.rmdir()
                try:
                    with self.assertRaisesRegex(AssertionError, "generation differs"), patch(
                        "msplatform.adapters.simion.recorded_pa_layout.read_recorded_pa_family",
                        side_effect=AssertionError("followed recovery reparse before rejecting it"),
                    ):
                        verify_artifacts_root(projects.parent, historical=True)
                finally:
                    os.rmdir(target)
                    if moved.exists():
                        moved.rename(target)

    def test_common_layout_rejects_casefold_duplicate_recovery_generation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts, recovery_policy="xor")
            recovery = generation.parents[1] / "recovery"
            recovered = next(recovery.iterdir())
            original_iterdir = Path.iterdir

            def case_sensitive_listing(path: Path):
                if path == recovery:
                    # Windows cannot create this pair; model a case-sensitive filesystem's listing.
                    return iter((recovered, recovered.with_name(recovered.name.swapcase())))
                return original_iterdir(path)

            with patch.object(Path, "iterdir", case_sensitive_listing):
                with self.assertRaisesRegex(AssertionError, "generation differs") as caught:
                    verify_artifacts_root(projects.parent, historical=True)
            self.assertIn("duplicate case-insensitive", str(caught.exception.__cause__))

    def test_recovery_projection_validates_noncurrent_generations_only_by_metadata(self) -> None:
        from msplatform.adapters.simion.recorded_pa_layout import _verify_pa_family_recovery_tree

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            (source / "family.pa0").write_bytes(b"PA family\n")
            old = write_historical_family(root/'cache', self._common_pa_family_identity(), source,
                ('family.pa0',), recovery_policy='xor').generation_directory
            (source/'family.pa0').write_bytes(b'PA successor\n')
            current = write_historical_family(root/'cache', self._common_pa_family_identity(), source,
                ('family.pa0',), recovery_policy='xor').generation_directory
            damaged = old / "family.pa0"
            damaged.chmod(damaged.stat().st_mode | 0o200)
            damaged.write_bytes(b"bad")
            with patch("msplatform.adapters.simion.recorded_pa_layout.read_recorded_pa_family",
                       wraps=read_recorded_pa_family) as verify:
                manifest = _verify_pa_family_recovery_tree(
                    current.parents[1], [old, current], current, verify_hashes=True
                )
            self.assertEqual(manifest["generation_sha256"], current.name)
            calls = {Path(call.args[0]["path"]).parent: call.kwargs["verify_payload"] for call in verify.call_args_list}
            self.assertEqual(calls, {old: False, current: True})
            self.assertEqual(verify.call_count, 2)

    def test_cli_propagates_explicit_hash_scope_to_common_cache(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)
            family = generation / "family.pa0"
            family.chmod(family.stat().st_mode | 0o200)
            data = family.read_bytes()
            family.write_bytes(b"X" + data[1:])
            # Formal-only avoids requiring an unrelated producer run fixture
            # while still exercising main's real common-root hash forwarding.
            for arguments, rejects in (([], False), (["--verify-hashes"], True)):
                with patch.object(sys, "argv", ["layout", str(artifacts), "--historical", "--archived-releases-only", *arguments]), redirect_stdout(io.StringIO()):
                    if rejects:
                        with self.assertRaisesRegex(AssertionError, "generation differs"):
                            main()
                    else:
                        main()

    def test_artifacts_root_preserves_disposal_receipts_but_rejects_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            receipts = artifacts / "common" / "capacity_disposal_receipts"
            receipt = receipts / "cleanup.json"
            write_json(receipt, {"role": "artifact_capacity_disposal_receipt", "status": "complete"})
            verify_artifacts_root(projects.parent, historical=True)
            payload = receipts / "array.pa"
            payload.write_bytes(b"not an audit record")
            with self.assertRaisesRegex(AssertionError, "only direct JSON"):
                verify_artifacts_root(projects.parent, historical=True)
            payload.unlink()
            receipt.write_text("invalid JSON", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "invalid capacity disposal receipt"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_common_pa_transaction_metadata_is_read_only_and_payloads_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)
            cache = generation.parents[2]
            transaction = cache / ".transactions" / generation.parents[1].name
            metadata = transaction / "transaction.json"
            original = metadata.read_bytes()
            ledger = artifacts / capacity_ledger.CAPACITY_LEDGER_RELATIVE_PATH
            ledger_before = ledger.read_bytes()
            verify_artifacts_root(projects.parent, historical=True)
            self.assertEqual(metadata.read_bytes(), original)
            self.assertEqual(ledger.read_bytes(), ledger_before)
            payload = transaction / "unexpected.pa0"
            payload.write_bytes(b"unregistered payload")
            with self.assertRaisesRegex(AssertionError, "unexpected PA-family transaction payload"):
                verify_artifacts_root(projects.parent, historical=True)
            payload.unlink()
            metadata.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "invalid PA-family transaction"):
                verify_artifacts_root(projects.parent, historical=True)
            metadata.write_bytes(original)
            invalid_lock = cache / ".locks" / "unregistered.pa0"
            invalid_lock.write_bytes(b"not a lock")
            with self.assertRaisesRegex(AssertionError, "invalid PA-family lock file"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_common_pa_build_locks_follow_the_registered_lock_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            locks = artifacts / "common" / "simion" / "pa_family_cache" / ".build-locks"
            locks.mkdir(parents=True)
            lock = locks / ("A" * 64 + ".lock")
            original = b"kernel lock storage"
            lock.write_bytes(original)
            verify_artifacts_root(projects.parent, historical=True)
            self.assertEqual(lock.read_bytes(), original)

            invalid = locks / "unregistered.lock"
            invalid.write_bytes(b"")
            with self.assertRaisesRegex(AssertionError, "invalid PA-family lock file"):
                verify_artifacts_root(projects.parent, historical=True)
            invalid.unlink()
            non_file = locks / ("B" * 64 + ".lock")
            non_file.mkdir()
            with self.assertRaisesRegex(AssertionError, "invalid PA-family lock file"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_artifacts_root_validates_public_ledger_and_rejects_extra_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            artifacts.mkdir()
            capacity_ledger.initialize_capacity_ledger(artifacts, objects=[])
            verify_artifacts_root(artifacts)
            extra = artifacts / "platform" / "unexpected.json"
            extra.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "unexpected platform artifact entries"):
                verify_artifacts_root(artifacts)
            extra.unlink()
            ledger = artifacts / capacity_ledger.CAPACITY_LEDGER_RELATIVE_PATH
            ledger.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "invalid capacity ledger"):
                verify_artifacts_root(artifacts)

    def test_artifacts_root_accepts_capacity_protection_leases(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            artifacts.mkdir()
            write_lease(
                artifacts, lease_id="layout", owner="test",
                protected_cache_keys=["a" * 64],
            )

            verify_artifacts_root(artifacts)

            lease = artifacts / "platform" / "capacity_protection_leases" / "layout.json"
            document = json.loads(lease.read_text(encoding="utf-8"))
            document["unexpected"] = True
            lease.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "active lease fields differ"):
                verify_artifacts_root(artifacts)

    def test_common_pa_family_cache_accepts_lowercase_key_and_generation_paths(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)
            key = generation.parents[1]
            lower_generation = generation.with_name(generation.name.lower())
            generation.rename(lower_generation)
            lower_key = key.with_name(key.name.lower())
            key.rename(lower_key)

            verify_artifacts_root(projects.parent, historical=True)

    def test_common_pa_family_cache_rejects_unregistered_common_nodes_and_extra_key_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "artifacts"
            projects = artifacts / "projects"
            projects.mkdir(parents=True)
            generation = self.write_common_pa_family_cache(artifacts)
            key = generation.parents[1]
            (key / "unexpected.txt").write_text("no\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "key layout differs"):
                verify_artifacts_root(projects.parent, historical=True)

            (key / "unexpected.txt").unlink()
            (artifacts / "common" / "other").mkdir()
            with self.assertRaisesRegex(AssertionError, "unexpected common artifact entries"):
                verify_artifacts_root(projects.parent, historical=True)

    def test_content_addressed_pa_cache_is_narrow_and_verified(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "rf_hexapole_ion_optics"
            basis = project / "cache" / "simion_pa_basis" / ("A" * 64)
            basis.mkdir(parents=True)
            records = []
            for index in range(3):
                path = basis / f"quad_monolithic.pa{index}"
                path.write_text(f"basis {index}\n", encoding="utf-8")
                records.append({"name": path.name, **record(path, basis)})
                records[-1].pop("path")
            write_json(
                basis / "manifest.json",
                {
                    "schema_version": 1,
                    "role": "multipole_simion_pa_basis_cache",
                    "fingerprint_sha256": "A" * 64,
                    "identity": {"project_id": project.name},
                    "files": records,
                },
            )

            verify_cache(project, verify_hashes=True)
            (basis / "unexpected.bin").write_bytes(b"unexpected")
            with self.assertRaisesRegex(AssertionError, "cache inventory differs"):
                verify_cache(project, verify_hashes=True)

    def test_integration_pa_caches_are_registered_and_content_addressed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            frontend = (
                project / "cache" / "simion_single_flight_frontend" / ("a" * 64)
            )
            downstream = (
                project / "cache" / "simion_oatof_downstream_pa" / ("b" * 64)
            )
            overlay = (
                project / "cache" / "simion_accelerator_overlay" / ("c" * 64)
            )
            frontend.mkdir(parents=True)
            downstream.mkdir(parents=True)
            overlay.mkdir(parents=True)
            (frontend / "frontend.pa0").write_text("pa\n", encoding="utf-8")
            (downstream / "reflectron.pa0").write_text("pa\n", encoding="utf-8")
            (downstream / "reflectron.pa1").write_text("basis\n", encoding="utf-8")
            (overlay / "accelerator_overlay.gem").write_text(
                "gem\n", encoding="utf-8"
            )
            for electrode in range(20):
                (overlay / f"accelerator_overlay.pa{electrode}").write_text(
                    f"basis {electrode}\n", encoding="utf-8"
                )
            write_json(
                overlay / "cache_manifest.json",
                {
                    "schema_version": 1,
                    "role": "simion_accelerator_overlay_pa_cache",
                    "cache_key": "c" * 64,
                    "basis_count": 20,
                },
            )
            write_json(
                overlay / "basis_build.json",
                {
                    "schema_version": 1,
                    "role": "simion_accelerator_overlay_basis_build",
                    "status": "pass",
                    "basis_array_count": 20,
                },
            )
            verify_cache(project)
            (frontend.parent / "not-a-hash").mkdir()
            with self.assertRaisesRegex(AssertionError, "content-addressed"):
                verify_cache(project)

    def test_accelerator_overlay_cache_rejects_wrong_basis_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            overlay = (
                project / "cache" / "simion_accelerator_overlay" / ("d" * 64)
            )
            overlay.mkdir(parents=True)
            (overlay / "accelerator_overlay.gem").write_text(
                "gem\n", encoding="utf-8"
            )
            for electrode in range(20):
                (overlay / f"accelerator_overlay.pa{electrode}").write_text(
                    f"basis {electrode}\n", encoding="utf-8"
                )
            write_json(
                overlay / "cache_manifest.json",
                {
                    "schema_version": 1,
                    "role": "simion_accelerator_overlay_pa_cache",
                    "cache_key": "d" * 64,
                    "basis_count": 20,
                },
            )
            write_json(
                overlay / "basis_build.json",
                {
                    "schema_version": 1,
                    "role": "simion_accelerator_overlay_pa_cache",
                    "status": "pass",
                    "basis_array_count": 20,
                },
            )
            with self.assertRaisesRegex(AssertionError, "cache identity differs"):
                verify_cache(project)

    def test_reusable_integration_cache_verifies_identity_and_file_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            entry = project / "cache" / "simion_single_flight_frontend" / ("e" * 64)
            entry = self.write_reusable_cache(
                entry,
                "simion_single_flight_frontend_pa_cache",
                project.name,
                ("frontend.gem", "frontend.pa#", "frontend.pa0"),
            )
            verify_cache(project, verify_hashes=True)
            verify_integration_cache_entry(
                entry,
                expected_role="simion_single_flight_frontend_pa_cache",
                expected_key=entry.parents[1].name,
                expected_project_id=project.name,
            )
            (entry / "frontend.pa0").write_text("changed\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "byte count differs"):
                verify_cache(project, verify_hashes=True)

    def test_cli_cache_entry_ignores_unrelated_tree_damage_but_checks_pointer(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            projects = root / "artifacts" / "projects"
            project = projects / "integration"
            entry = self.write_reusable_cache(
                project / "cache" / "simion_single_flight_frontend" / ("e" * 64),
                "simion_single_flight_frontend_pa_cache",
                project.name,
                ("frontend.gem", "frontend.pa#", "frontend.pa0"),
            )
            unrelated_staging = (
                root
                / "artifacts"
                / "common"
                / "simion"
                / "pa_family_cache"
                / ".staging"
                / "b-corrupt-unrelated"
            )
            unrelated_staging.mkdir(parents=True)
            argv = [
                "verify_artifact_layout.py",
                str(projects.parent),
                "--historical",
                "--cache-entry",
                str(entry),
                "--expected-cache-role",
                "simion_single_flight_frontend_pa_cache",
                "--expected-cache-key",
                entry.parents[1].name,
                "--expected-cache-owner",
                project.name,
            ]

            output = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                main()
            self.assertIn("CACHE_ENTRY=PASS", output.getvalue())

            pointer_path = entry.parents[1] / "current_generation.json"
            pointer = json.loads(pointer_path.read_text(encoding="utf-8"))
            pointer["generation_sha256"] = "F" * 64
            write_json(pointer_path, pointer)
            with patch.object(sys, "argv", argv), self.assertRaisesRegex(
                AssertionError, "cache generation pointer differs"
            ):
                main()

    def test_cli_cache_entry_accepts_registered_domain_split_main_role(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            projects = Path(directory) / "artifacts" / "projects"
            project = projects / "integration"
            entry = self.write_reusable_cache(
                project
                / "cache"
                / "simion_single_flight_accelerator_main"
                / ("a" * 64),
                "simion_single_flight_accelerator_main_pa_cache",
                project.name,
                (
                    "accelerator_main.gem",
                    "accelerator_main.pa#",
                    "accelerator_main.pa+",
                    "accelerator_main.pa0",
                    "basis_build.json",
                    "refinement_complete.json",
                    *(f"accelerator_main.pa{electrode}" for electrode in range(36, 44)),
                ),
            )
            argv = [
                "verify_artifact_layout.py",
                str(projects.parent),
                "--historical",
                "--cache-entry",
                str(entry),
                "--expected-cache-role",
                "simion_single_flight_accelerator_main_pa_cache",
                "--expected-cache-key",
                entry.parents[1].name,
                "--expected-cache-owner",
                project.name,
            ]
            output = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                main()
            self.assertIn("CACHE_ENTRY=PASS", output.getvalue())

    def test_cli_cache_entry_current_owner_never_falls_back_to_old_projects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            artifacts = Path(directory) / "explicit inventory"
            project = artifacts / "assemblies" / "instrument_assembly"
            role = "simion_single_flight_accelerator_main_pa_cache"
            entry = self.write_reusable_cache(
                project / "cache" / "simion_single_flight_accelerator_main" / ("a" * 64),
                role, project.name,
                ("accelerator_main.gem", "accelerator_main.pa#", "accelerator_main.pa+",
                 "accelerator_main.pa0", "basis_build.json", "refinement_complete.json",
                 *(f"accelerator_main.pa{electrode}" for electrode in range(36, 44))),
            )
            argv = ["layout", str(artifacts), "--cache-entry", str(entry), "--expected-cache-role", role,
                    "--expected-cache-key", entry.parents[1].name, "--expected-cache-owner", project.name,
                    "--expected-cache-owner-kind", "assembly"]
            output = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                main()
            self.assertIn("CACHE_ENTRY=PASS", output.getvalue())
            self.assertFalse((artifacts / "projects").exists())

            old = artifacts / "projects" / "instrument_assembly" / "cache" / entry.parents[2].name
            old = old / entry.parents[1].name / "generations" / entry.name
            old.mkdir(parents=True)
            with patch.object(sys, "argv", [str(old) if x == str(entry) else x for x in argv]), self.assertRaisesRegex(
                AssertionError, "cache entry path differs"
            ):
                main()

    def test_full_tree_accepts_all_domain_split_cache_roots(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            upstream_ids = list(range(21))
            cases = (
                (
                    "simion_single_flight_upstream_bridge",
                    "simion_single_flight_upstream_bridge_pa_cache",
                    (
                        "upstream_bridge.gem",
                        "upstream_bridge.pa#",
                        "basis_build.json",
                        "refinement_complete.json",
                        *(f"upstream_bridge.pa{electrode}" for electrode in upstream_ids),
                    ),
                    {"solution_ids": upstream_ids},
                ),
                (
                    "simion_single_flight_connector_collision",
                    "simion_single_flight_connector_collision_pa_cache",
                    ("connector_collision.gem", "connector_collision.pa0"),
                    None,
                ),
                (
                    "simion_single_flight_accelerator_main",
                    "simion_single_flight_accelerator_main_pa_cache",
                    (
                        "accelerator_main.gem",
                        "accelerator_main.pa#",
                        "accelerator_main.pa+",
                        "accelerator_main.pa0",
                        "basis_build.json",
                        "refinement_complete.json",
                        *(f"accelerator_main.pa{electrode}" for electrode in range(36, 44)),
                    ),
                    None,
                ),
                (
                    "simion_single_flight_accelerator_entrance_local",
                    "simion_single_flight_accelerator_entrance_local_pa_cache",
                    (
                        "accelerator_entrance_local.gem",
                        "accelerator_entrance_local.pa#",
                        "accelerator_entrance_local.pa+",
                        "accelerator_entrance_local.pa0",
                        "basis_build.json",
                        "refinement_complete.json",
                        *(
                            f"accelerator_entrance_local.pa{electrode}"
                            for electrode in range(36, 44)
                        ),
                    ),
                    None,
                ),
                (
                    "simion_single_flight_accelerator_entrance_zone_collision",
                    "simion_single_flight_accelerator_entrance_zone_collision_pa_cache",
                    ("accelerator_main.gem", "accelerator_main.pa0"),
                    None,
                ),
            )
            entries = []
            for cache_root, role, names, critical_options in cases:
                entries.append(
                    self.write_reusable_cache(
                        project / "cache" / cache_root / ("a" * 64),
                        role,
                        project.name,
                        names,
                        critical_options=critical_options,
                    )
                )

            verify_cache(project, verify_hashes=True)
            (entries[-1] / "accelerator_main.pa0").write_text(
                "changed\n", encoding="utf-8"
            )
            with self.assertRaisesRegex(AssertionError, "byte count differs"):
                verify_cache(project, verify_hashes=True)

    def test_upstream_family_follows_declared_solution_ids_exactly(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            declared_ids = list(range(21))
            base_names = (
                "upstream_bridge.gem",
                "upstream_bridge.pa#",
                "basis_build.json",
                "refinement_complete.json",
            )
            entry = self.write_reusable_cache(
                project
                / "cache"
                / "simion_single_flight_upstream_bridge"
                / ("a" * 64),
                "simion_single_flight_upstream_bridge_pa_cache",
                project.name,
                (*base_names, *(f"upstream_bridge.pa{item}" for item in declared_ids)),
                critical_options={"solution_ids": declared_ids},
            )
            verify_integration_cache_entry(
                entry,
                expected_role="simion_single_flight_upstream_bridge_pa_cache",
                expected_key=entry.parents[1].name,
                expected_project_id=project.name,
            )

            incomplete_declaration = declared_ids[:-1]
            extra_entry = self.write_reusable_cache(
                project
                / "cache"
                / "simion_single_flight_upstream_bridge"
                / ("b" * 64),
                "simion_single_flight_upstream_bridge_pa_cache",
                project.name,
                (*base_names, *(f"upstream_bridge.pa{item}" for item in declared_ids)),
                critical_options={"solution_ids": incomplete_declaration},
            )
            with self.assertRaisesRegex(AssertionError, "solution inventory differs"):
                verify_integration_cache_entry(
                    extra_entry,
                    expected_role="simion_single_flight_upstream_bridge_pa_cache",
                    expected_key=extra_entry.parents[1].name,
                    expected_project_id=project.name,
                )

    def test_cli_cache_entry_accepts_local_and_collision_roles(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            projects = Path(directory) / "artifacts" / "projects"
            project = projects / "integration"
            cases = (
                (
                    "simion_single_flight_accelerator_entrance_local",
                    "simion_single_flight_accelerator_entrance_local_pa_cache",
                    (
                        "accelerator_entrance_local.gem",
                        "accelerator_entrance_local.pa#",
                        "accelerator_entrance_local.pa+",
                        "accelerator_entrance_local.pa0",
                        "basis_build.json",
                        "refinement_complete.json",
                        *(
                            f"accelerator_entrance_local.pa{electrode}"
                            for electrode in range(36, 44)
                        ),
                    ),
                ),
                (
                    "simion_single_flight_connector_collision",
                    "simion_single_flight_connector_collision_pa_cache",
                    ("connector_collision.gem", "connector_collision.pa0"),
                ),
                (
                    "simion_single_flight_accelerator_entrance_zone_collision",
                    "simion_single_flight_accelerator_entrance_zone_collision_pa_cache",
                    ("accelerator_main.gem", "accelerator_main.pa0"),
                ),
            )
            for cache_root, role, names in cases:
                with self.subTest(role=role):
                    entry = self.write_reusable_cache(
                        project / "cache" / cache_root / ("a" * 64),
                        role,
                        project.name,
                        names,
                    )
                    argv = [
                        "verify_artifact_layout.py",
                        str(projects.parent),
                        "--historical",
                        "--cache-entry",
                        str(entry),
                        "--expected-cache-role",
                        role,
                        "--expected-cache-key",
                        entry.parents[1].name,
                        "--expected-cache-owner",
                        project.name,
                    ]
                    output = io.StringIO()
                    with patch.object(sys, "argv", argv), redirect_stdout(output):
                        main()
                    self.assertIn("CACHE_ENTRY=PASS", output.getvalue())

    def test_reusable_downstream_cache_role_must_match_registered_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            entry = (
                project
                / "cache"
                / "simion_oatof_downstream_pa"
                / ("f" * 64)
            )
            entry = self.write_reusable_cache(
                entry,
                "simion_single_flight_frontend_pa_cache",
                project.name,
                ("flight_tube_ground.pa0",),
            )
            with self.assertRaisesRegex(AssertionError, "not registered"):
                verify_cache(project, verify_hashes=True)

    def test_reusable_two_local_accelerator_overlay_roles_are_registered(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            root = project / "cache" / "simion_accelerator_overlay"
            for role, stem in (
                ("simion_accelerator_entrance_overlay_pa_cache", "accelerator_entrance_overlay"),
                ("simion_accelerator_intermediate_overlay_pa_cache", "accelerator_intermediate_overlay"),
            ):
                with self.subTest(role=role):
                    entry = self.write_reusable_cache(
                        root / (role[-1] * 64),
                        role,
                        project.name,
                        (
                            f"{stem}.gem",
                            f"{stem}.pa#",
                            "basis_build.json",
                            *(f"{stem}.pa{index}" for index in range(20)),
                        ),
                    )
                    verify_integration_cache_entry(
                        entry,
                        expected_role=role,
                        expected_key=entry.parents[1].name,
                        expected_project_id=project.name,
                    )

    def test_reusable_cache_rejects_missing_solver_or_extra_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "integration"
            entry = (
                project / "cache" / "simion_accelerator_overlay" / ("1" * 64)
            )
            entry = self.write_reusable_cache(
                entry,
                "simion_accelerator_overlay_pa_cache",
                project.name,
                ("accelerator_overlay.pa0",),
            )
            manifest_path = entry / "cache_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["identity"]["solver"].pop("product_version")
            write_json(manifest_path, manifest)
            with self.assertRaisesRegex(AssertionError, "identity differs"):
                verify_integration_cache_entry(
                    entry,
                    expected_role="simion_accelerator_overlay_pa_cache",
                    expected_key=entry.parents[1].name,
                    expected_project_id=project.name,
                )
            manifest["identity"]["solver"]["product_version"] = "2020"
            write_json(manifest_path, manifest)
            (entry / "unexpected.bin").write_bytes(b"unexpected")
            with self.assertRaisesRegex(AssertionError, "inventory differs"):
                verify_integration_cache_entry(
                    entry,
                    expected_role="simion_accelerator_overlay_pa_cache",
                    expected_key=entry.parents[1].name,
                    expected_project_id=project.name,
                )

    def write_verified_pulse_cache(self, root: Path) -> tuple[Path, list[Path]]:
        workspace = root
        project = workspace / "artifacts" / "projects" / "integration"
        authority_root = project / "runs" / RUN_ID
        authority_paths = []
        for name in (
            "candidate_parent_manifest.json",
            "candidate_selection_receipt.json",
            "confirmation_child_manifest.json",
            "resolved_pulse_schedule.json",
            "confirmation_summary.json",
        ):
            path = authority_root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{name}\n", encoding="utf-8")
            authority_paths.append(path)
        content_key = "B" * 64
        entry = project / "cache" / "verified_pulse" / content_key
        entry.mkdir(parents=True)
        bindings = [record(path, workspace) for path in authority_paths]
        write_json(
            entry / "verified_pulse_timing_receipt.json",
            {
                "schema_version": 1,
                "role": "rf_oatof_verified_pulse_timing_receipt",
                "status": "success",
                "qualification": "FUNCTIONAL_ONLY",
                "decision": "PASS_FOR_IDENTICAL_IDENTITY_REUSE",
                "reusable_verified_pulse": True,
                "content_key": content_key,
                "selected_time_us": 47.45133445865456,
                "candidate_authority": {
                    "parent_manifest": bindings[0],
                    "selection_receipt": bindings[1],
                    "selection_preregistered": False,
                },
                "verification_authority": {
                    "child_manifest": bindings[2],
                    "pulse_schedule": bindings[3],
                    "summary": bindings[4],
                },
                "census": {
                    "launched": 100,
                    "multipole_handoff": 95,
                    "pre_pulse_state": 80,
                    "accelerator_grid1_forward": 81,
                    "accelerator_intermediate2_forward": 80,
                    "local_accelerator_exit": 69,
                    "detector_crossing": 69,
                },
                "claim_limit": "IDENTICAL_IDENTITY_FUNCTIONAL_REUSE_ONLY",
            },
        )
        return entry, authority_paths

    def test_verified_pulse_cache_is_registered_and_binds_authorities(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, _ = self.write_verified_pulse_cache(root)
            project = root / "artifacts" / "projects" / "integration"
            verify_cache(project, verify_hashes=True)
            receipt = verify_verified_pulse_cache_entry(
                entry, workspace_root=root, verify_hashes=True
            )
            self.assertEqual(receipt["content_key"], entry.name)

    def test_cli_dispatches_verified_pulse_role_to_receipt_verifier(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, _ = self.write_verified_pulse_cache(root)
            projects = root / "artifacts" / "projects"
            argv = [
                "verify_artifact_layout.py",
                str(projects.parent),
                "--historical",
                "--cache-entry", str(entry),
                "--expected-cache-role",
                "rf_oatof_verified_pulse_timing_receipt",
                "--expected-cache-key", entry.name,
                "--expected-cache-owner", "integration",
            ]
            output = io.StringIO()
            with patch.object(sys, "argv", argv), redirect_stdout(output):
                main()
            self.assertIn(
                "CACHE_ENTRY=PASS ROLE=rf_oatof_verified_pulse_timing_receipt",
                output.getvalue(),
            )

    def test_verified_pulse_cache_rejects_tampering_or_extra_files(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, authority_paths = self.write_verified_pulse_cache(root)
            authority_paths[-1].write_text("tampered summary\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "authority file differs"):
                verify_verified_pulse_cache_entry(
                    entry, workspace_root=root, verify_hashes=True
                )

    def test_verified_pulse_cache_rejects_invalid_downstream_census(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, _ = self.write_verified_pulse_cache(root)
            receipt_path = entry / "verified_pulse_timing_receipt.json"
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["census"]["accelerator_intermediate2_forward"] = 82
            write_json(receipt_path, receipt)
            with self.assertRaisesRegex(AssertionError, "cache identity differs"):
                verify_verified_pulse_cache_entry(
                    entry, workspace_root=root, verify_hashes=True
                )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, _ = self.write_verified_pulse_cache(root)
            (entry / "unexpected.json").write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "inventory differs"):
                verify_cache(
                    root / "artifacts" / "projects" / "integration",
                    verify_hashes=True,
                )

    def test_verified_pulse_cache_accepts_non_nested_handoff_and_grid1_counts(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry, _ = self.write_verified_pulse_cache(root)
            receipt_path = entry / "verified_pulse_timing_receipt.json"
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            receipt["census"]["multipole_handoff"] = 70
            write_json(receipt_path, receipt)
            verified = verify_verified_pulse_cache_entry(
                entry, workspace_root=root, verify_hashes=True
            )
            self.assertEqual(
                verified["census"]["accelerator_grid1_forward"], 81
            )

    def make_formal(
        self,
        artifacts: Path,
        project_id: str,
        validation_record: dict[str, object],
        *,
        legacy_primary_name: bool = False,
    ) -> tuple[Path, Path]:
        project = artifacts / project_id
        run = project / "runs" / RUN_ID
        run.mkdir(parents=True)
        for name in ("run_config.json", "summary.json", "run_manifest.json"):
            (run / name).write_text(f"{name}\n", encoding="utf-8")
        formal = project / "formal"
        formal.mkdir()
        asset = formal / "results.sha256"
        asset.write_text("formal result identity\n", encoding="utf-8")
        assets = {"formal_results_manifest": record(asset, formal)}
        if legacy_primary_name:
            legacy_model = formal / "comsol" / "old_model.mph"
            legacy_model.parent.mkdir()
            legacy_model.write_text("legacy model identity\n", encoding="utf-8")
            assets["comsol_model"] = record(legacy_model, formal)
        manifest = {
            "schema_version": 1,
            "role": "formal_asset_manifest",
            "project": project_id,
            "source_run": {
                "run_id": RUN_ID,
                "path": f"runs/{RUN_ID}",
                "run_config": record(run / "run_config.json", project),
                "summary": record(run / "summary.json", project),
                "run_manifest": record(run / "run_manifest.json", project),
            },
            "validation_contract": validation_record,
            "assets": assets,
        }
        write_json(formal / "asset_manifest.json", manifest)
        return project, asset

    def test_active_project_requires_and_hashes_repository_validation_contract(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            artifacts = root / "artifacts" / "projects"
            validation = repository / "src/msplatform/components/active/config/formal.json"
            validation.parent.mkdir(parents=True)
            validation.write_text("active validation\n", encoding="utf-8")
            write_json(
                validation.parent / "project.json",
                {"project_id": "active"},
            )
            project, _ = self.make_formal(
                artifacts, "active", record(validation, repository)
            )

            verify_formal(project, verify_hashes=True, repository_root=repository)
            validation.write_text("tampered validation\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "byte count differs"):
                verify_formal(
                    project, verify_hashes=True, repository_root=repository
                )

    def test_read_only_renamed_root_keeps_asset_checks_without_retired_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            artifacts = root / "artifacts" / "projects"
            descriptor_path = (
                repository / "src/msplatform/components/current/config/project.json"
            )
            descriptor = {
                "project_id": "current",
                "legacy_identities": [
                    {
                        "project_id": "retired",
                        "artifact_location": {
                            "schema_version": 1,
                            "state": "source_pending_relocation",
                            "source_root": "artifacts/projects/retired",
                            "archive_id": "20260801_130000__migration-snapshot__repo__retired",
                            "archive_root": (
                                "artifacts/projects/current/archive/"
                                "20260801_130000__migration-snapshot__repo__retired/"
                                "legacy-project-root"
                            ),
                            "migration_manifest": (
                                "artifacts/projects/current/archive/"
                                "20260801_130000__migration-snapshot__repo__retired/"
                                "identity_migration_manifest.json"
                            ),
                        },
                        "migration_kind": "administrative_rename_only",
                        "artifact_access": "read_only",
                        "new_runs_allowed": False,
                        "verification_identity": "recorded_project_id",
                        "claim_policy": "preserve_original_status_and_claim_limits_no_promotion",
                    }
                ],
            }
            write_json(descriptor_path, descriptor)
            historical_validation = {
                "path": "projects/retired/config/formal_validation.json",
                "bytes": 123,
                "sha256": "A" * 64,
            }
            project, asset = self.make_formal(
                artifacts,
                "retired",
                historical_validation,
                legacy_primary_name=True,
            )
            self.assertFalse(
                (
                    repository
                    / "projects"
                    / "retired"
                    / "config"
                    / "formal_validation.json"
                ).exists()
            )

            verify_formal(project, verify_hashes=True, repository_root=repository)
            descriptor["legacy_identities"][0]["artifact_access"] = "write"
            write_json(descriptor_path, descriptor)
            with self.assertRaisesRegex(
                AssertionError, "invalid legacy identity field artifact_access"
            ):
                verify_formal(
                    project, verify_hashes=True, repository_root=repository
                )
            descriptor["legacy_identities"][0]["artifact_access"] = "read_only"
            write_json(descriptor_path, descriptor)
            asset.write_text("tampered asset\n", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "byte count differs"):
                verify_formal(
                    project, verify_hashes=True, repository_root=repository
                )

    def test_consolidated_owner_keeps_original_formal_identity_and_asset_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            descriptor, frozen = retirement_fixture(repository)
            frozen_before = frozen.read_bytes()
            reference = {"path": f"projects/{CURRENT}/config/formal_validation.json",
                         "bytes": 123, "sha256": "A" * 64}
            project, asset = self.make_formal(
                root / "artifacts/projects", CURRENT, reference, legacy_primary_name=True
            )
            manifest = project / "formal/asset_manifest.json"
            original = manifest.read_bytes()
            verify_formal(project, verify_hashes=True, repository_root=repository)
            self.assertEqual(legacy_identity(repository, CURRENT), descriptor["retired_project_descriptors"][0])
            alias = legacy_identity(repository, LEGACY)
            self.assertIn(f"projects/{CURRENT}/archive/", alias["artifact_location"]["archive_root"])
            self.assertEqual(manifest.read_bytes(), original)
            self.assertEqual(frozen.read_bytes(), frozen_before)
            asset.write_text("tampered", encoding="utf-8")
            with self.assertRaisesRegex(AssertionError, "byte count differs"):
                verify_formal(project, verify_hashes=True, repository_root=repository)

    def test_retired_run_rejects_relabeling_to_successor(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            descriptor, _ = retirement_fixture(repository)
            project = root / "artifacts/projects" / CURRENT
            run = project / "runs" / RUN_ID
            for name in ("run_config.json", "summary.json", "run_manifest.json"):
                write_json(run / name, {"schema_version": 1, "run_id": RUN_ID, "project": CURRENT})
            (project / "00_README.txt").write_text("Recorded owner", encoding="utf-8")
            before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
            self.assertEqual(verify_project(project, repository_root=repository), (1, 0))
            self.assertEqual(before, {path: path.read_bytes() for path in project.rglob("*") if path.is_file()})
            for name in ("run_config.json", "summary.json", "run_manifest.json"):
                with self.subTest(name=name):
                    write_json(run / name, {
                        "schema_version": 1, "run_id": RUN_ID, "project": descriptor["project_id"]
                    })
                    with self.assertRaisesRegex(AssertionError, "recorded project identity differs"):
                        verify_project(project, repository_root=repository)
                    (run / name).write_bytes(before[run / name])

    def test_unmapped_retired_source_is_not_silently_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / "repo"
            artifacts = root / "artifacts" / "projects"
            (repository / "projects").mkdir(parents=True)
            project, _ = self.make_formal(
                artifacts,
                "retired",
                {
                    "path": "projects/retired/config/formal_validation.json",
                    "bytes": 123,
                    "sha256": "A" * 64,
                },
            )
            with self.assertRaisesRegex(AssertionError, "manifest file is missing"):
                verify_formal(
                    project, verify_hashes=True, repository_root=repository
                )


if __name__ == "__main__":
    unittest.main()
