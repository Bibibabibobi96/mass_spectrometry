from __future__ import annotations

import json
import io
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from msplatform.execution import capacity_maintenance as capacity_ledger
from msplatform.execution import artifact_capacity_maintenance as capacity
from msplatform.backends.simion import capacity_maintenance as public_capacity
from msplatform.execution.capacity_protection import create_capacity_protection_lease


READY_DUTIES = {
    "owner": "fixture_owner",
    "retention_reason": "finite test fixture retention",
    "review_deadline": "2026-10-22",
    "retirement_route": "owner_managed_disposition",
}
WRITING_DUTIES = {
    **READY_DUTIES,
    "recovery_reason": "fixture interrupted write",
    "recovery_task": "fixture owner must recover or retire",
    "recovery_evidence_paths": ["incomplete"],
}


class DailyCapacityReconcileTest(unittest.TestCase):


    def test_startup_cli_apply_evaluates_admission_once(self) -> None:
        from msplatform.execution import capacity_admission
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[])
            create_capacity_protection_lease(
                root, lease_id="current", owner="test", ttl_seconds=60,
                protected_paths=[root / "future"], committed_new_bytes=1,
            )
            for free_bytes, accepted in ((10**15, True), (0, False)):
                with (self.subTest(accepted=accepted),
                      patch.object(capacity_admission.shutil, "disk_usage", return_value=Mock(free=free_bytes)) as disk,
                      patch.object(capacity_admission.capacity_ledger, "load_capacity_ledger", wraps=capacity_admission.capacity_ledger.load_capacity_ledger) as ledger,
                      patch.object(capacity_admission.protection, "load_capacity_protection_leases",
                                   wraps=capacity_admission.protection.load_capacity_protection_leases) as leases,
                      patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID": "1"}),
                      patch.object(sys, "argv", [
                          "capacity", "--artifact-root", str(root), "--capacity-protection-lease-id", "current", "--apply",
                      ]), redirect_stdout(io.StringIO()) as stdout):
                    public_capacity.main()
                rendered = json.loads(stdout.getvalue())
                self.assertEqual(rendered["satisfied_after_apply"], accepted)
                self.assertEqual(rendered["applied"], accepted)
                self.assertEqual(rendered["owner_actions"], {})
                self.assertTrue({"plan", "plan.disk_usage", "plan.ledger_and_leases"}.issubset(
                    rendered["timing"]["phases_seconds"],
                ))
                disk.assert_called_once()
                ledger.assert_called_once()
                leases.assert_called_once()

    def test_separate_startup_apply_rechecks_new_commitments(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[])
            create_capacity_protection_lease(
                root, lease_id="current", owner="test", ttl_seconds=60,
                protected_paths=[root / "future"], committed_new_bytes=1,
            )
            receipt = capacity.plan(root, target_bytes=1, minimum_free_bytes=0,
                                    capacity_protection_lease_id="current")
            self.assertTrue(receipt["satisfied"])
            create_capacity_protection_lease(
                root, lease_id="new", owner="other", ttl_seconds=60,
                protected_paths=[root / "other"], committed_new_bytes=1,
            )
            refreshed = capacity.apply(receipt)
            self.assertFalse(refreshed["satisfied_after_apply"])
            self.assertEqual(refreshed["blocking_reason"], "TARGET_CAPACITY_EXCEEDED")
            self.assertEqual(refreshed["total_active_lease_committed_new_bytes"], 2)

    def test_owner_recovers_only_stale_atomic_ledger_temp_without_payload_hash(self) -> None:
        for name in ("platform", "common"):
            with self.subTest(ledger_root=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                target = root / name / ".capacity_ledger.json.crashed"
                target.parent.mkdir(parents=True)
                target.write_bytes(b"truncated ledger")
                os.utime(target, (0, 0))
                capacity_ledger.initialize_capacity_ledger(root, objects=[{
                    "path": target.relative_to(root).as_posix(),
                    "class": "rebuildable_payload", "bytes": target.stat().st_size,
                    "status": "writing", "pin": False,
                    "owner": "common.capacity_lifecycle",
                    "recovery_reason": "stale_capacity_ledger_atomic_temp_requires_recovery",
                    "review_deadline": "2026-10-22",
                }])
                original_open = Path.open
                def deny_payload_open(path, *args, **kwargs):
                    if path == target:
                        raise AssertionError("payload read forbidden")
                    return original_open(path, *args, **kwargs)
                with patch.object(Path, "open", deny_payload_open):
                    with self.assertRaisesRegex(AssertionError, "payload read forbidden"):
                        target.read_bytes()
                    outcome = capacity_ledger.recover_stale_atomic_ledger_temps(root)
                self.assertEqual(outcome["retired_count"], 1)
                self.assertEqual(outcome["removed_bytes"], len(b"truncated ledger"))
                self.assertFalse(target.exists())
                entry = capacity_ledger.load_capacity_ledger(root)["objects"][0]
                self.assertEqual(entry["status"], "retired")
                receipt = next((root / "platform" / "capacity_disposal_receipts").glob("atomic-ledger-temp-*.json"))
                self.assertEqual(json.loads(receipt.read_text(encoding="utf-8"))["status"], "retired")

    def test_pa_runtime_directories_become_ready_without_removal(self) -> None:
        for name, prefix in (
            ("current", "platform/simion/pa_family_cache/"),
            ("historical", "common/simion/pa_family_cache/"),
        ):
            with self.subTest(prefix=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                paths = sorted(
                    path for path in capacity_ledger.PA_RUNTIME_STATE_RELATIVE_PATHS
                    if path.startswith(prefix)
                )
                self.assertEqual(len(paths), 3)
                for relative in paths:
                    (root / relative).mkdir(parents=True)
                (root / paths[1] / "key.lock").write_bytes(b"lock")
                capacity_ledger.initialize_capacity_ledger(root, objects=[{
                    "path": relative,
                    "class": "rebuildable_payload",
                    "bytes": 4 if relative == paths[1] else 0,
                    "status": "writing", "pin": False,
                    "owner": "common.simion.pa_family_cache",
                    "recovery_reason": "pa_runtime_state_recovery_required",
                    "review_deadline": "2026-10-22",
                } for relative in paths])
                outcome = capacity_ledger.reconcile_pa_runtime_state(root)
                self.assertEqual(outcome["ready_count"], 3)
                self.assertEqual(outcome["ready_bytes"], 4)
                self.assertTrue((root / paths[1] / "key.lock").exists())
                self.assertTrue(all(
                    item["status"] == "ready" and item["class"] == "light_evidence"
                    for item in capacity_ledger.load_capacity_ledger(root)["objects"]
                ))

    def test_loading_calibrated_ledger_does_not_resolve_payload_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[{
                "path": "components/p/runs/r1", "class": "light_evidence",
                "bytes": 1, "status": "ready", "pin": False,
                **READY_DUTIES,
            }])
            with patch.object(
                capacity_ledger, "capacity_object_path",
                side_effect=AssertionError("startup touched a payload path"),
            ):
                loaded = capacity_ledger.load_capacity_ledger(root)
            self.assertIsNotNone(loaded)

    def test_ledger_rejects_nested_ranges_even_when_names_sort_between_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            objects = [
                {"path": path, "class": "light_evidence", "bytes": 1,
                 "status": "ready", "pin": False, **READY_DUTIES}
                for path in ("a", "a-b", "a/c")
            ]
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=objects)

    def test_writing_recovery_responsibility_is_required_preserved_and_ready_forbids_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=[{
                    "path": "incomplete", "class": "rebuildable_payload", "bytes": 1,
                    "status": "writing", "pin": False,
                }])
            document = capacity_ledger.initialize_capacity_ledger(root, objects=[{
                "path": "incomplete", "class": "rebuildable_payload", "bytes": 1,
                "status": "writing", "pin": False, "owner": "workflow-a",
                "recovery_reason": "run_manifest_not_terminal",
                "review_deadline": "2026-09-27",
                "retention_reason": "finite test fixture retention",
                "retirement_route": "owner_managed_disposition",
                "recovery_task": "workflow-a must recover or retire",
                "recovery_evidence_paths": ["incomplete"],
                "consumers": ["components/p/runs/consumer"],
            }])
            self.assertEqual(document["objects"][0]["owner"], "workflow-a")
            self.assertEqual(document["objects"][0]["review_deadline"], "2026-09-27")
            self.assertEqual(
                document["objects"][0]["consumers"],
                ["components/p/runs/consumer"],
            )
            with self.assertRaisesRegex(ValueError, "ready ledger objects cannot carry"):
                capacity_ledger.record_capacity_object(
                    root, path="ready", object_class="rebuildable_payload",
                    bytes_count=1, status="ready", owner="workflow-a",
                    retention_reason="fixture", recovery_reason="not_allowed",
                    review_deadline="2026-09-27", retirement_route="owner_managed_disposition",
                )
            with self.assertRaisesRegex(ValueError, "baseline is invalid"):
                capacity_ledger.initialize_capacity_ledger(root, objects=[{
                    "path": "unknown", "class": "light_evidence", "bytes": 1,
                    "status": "ready", "pin": False, "arbitrary_extra": True,
                }], overwrite=True)
            ready = capacity_ledger.record_capacity_object(
                root, path="incomplete", object_class="light_evidence",
                bytes_count=1, status="ready", **READY_DUTIES,
            )
            self.assertTrue(capacity_ledger.RECOVERY_FIELDS.isdisjoint(ready))

    def test_policy_is_minimal_and_uses_exact_light_evidence_budget(self) -> None:
        policy = json.loads(capacity.POLICY_PATH.read_text(encoding="utf-8"))
        self.assertEqual(set(policy), {
            "schema_version", "role", "description", "target_gib",
            "minimum_free_gib", "light_evidence_budget_bytes",
            "startup_gate_target_seconds", "startup_gate_deadline_seconds",
            "eviction_order",
        })
        self.assertEqual(policy["light_evidence_budget_bytes"], 26_214_400)
        self.assertEqual(capacity._capacity_policy(), policy)

    def test_legacy_v1_ledger_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy = {
                "schema_version": 1, "role": "artifact_capacity_ledger",
                "status": "calibrated", "complete": True,
                "artifact_root": str(root), "resident_bytes": 0, "objects": [],
            }
            ledger = root / "platform" / "capacity_ledger.json"
            ledger.parent.mkdir()
            ledger.write_text(json.dumps(legacy), encoding="utf-8")
            self.assertIsNone(capacity_ledger.load_capacity_ledger(root))

    def test_external_scope_bytes_contribute_to_startup_resident_projection_without_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "artifacts"
            root.mkdir()
            workspace = parent / "simulation_repo"
            scratch = workspace / "scratch"
            generated = workspace / "generated"
            scratch.mkdir(parents=True)
            generated.mkdir()
            scopes = [
                {"role": "repository_scratch", "path": str(scratch.resolve()), "bytes": 40},
                {"role": "repository_generated", "path": str(generated.resolve()), "bytes": 60},
            ]
            capacity_ledger.initialize_capacity_ledger(root, objects=[], external_scopes=scopes)
            create_capacity_protection_lease(
                root, lease_id="current", owner="test", ttl_seconds=60,
                protected_paths=[root / "future"], committed_new_bytes=1,
            )
            with patch.object(capacity.shutil, "disk_usage", return_value=Mock(free=10_000)):
                receipt = capacity.plan(
                    root, target_bytes=100, minimum_free_bytes=0,
                    protected_paths=[root / "future"], capacity_protection_lease_id="current",
                )
            self.assertFalse(receipt["satisfied"])
            self.assertEqual(receipt["resident_bytes"], 100)
            self.assertEqual(receipt["projected_bytes"], 101)
            self.assertEqual(receipt["blocking_reason"], "TARGET_CAPACITY_EXCEEDED")

    def test_maintenance_registers_workspace_scratch_once_without_artifact_scan(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "artifacts"; root.mkdir()
            source = parent / "scratch"; source.mkdir(parents=True)
            (source / "payload.bin").write_bytes(b"source")
            capacity_ledger.initialize_capacity_ledger(root, objects=[], external_scopes=[
                {"role": "repository_scratch", "path": str((parent / "simulation_repo" / "scratch").resolve()), "bytes": 0},
                {"role": "repository_generated", "path": str((parent / "generated").resolve()), "bytes": 0},
            ])
            self.assertEqual(
                capacity._register_workspace_scratch_scope(root),
                {"registered_count": 1, "registered_bytes": 6},
            )
            ledger = capacity_ledger.load_capacity_ledger(root)
            self.assertEqual(ledger["resident_bytes"], 6)
            self.assertEqual(
                capacity._register_workspace_scratch_scope(root),
                {"registered_count": 0, "registered_bytes": 6},
            )

    def test_maintenance_completes_authorized_source_scratch_disposition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root = parent / "artifacts"; root.mkdir()
            source = parent / "scratch"; source.mkdir()
            (source / "obsolete.bin").write_bytes(b"obsolete")
            capacity_ledger.initialize_capacity_ledger(root, objects=[], external_scopes=[
                {"role": "repository_scratch", "path": str((parent / "simulation_repo" / "scratch").resolve()), "bytes": 0},
                {"role": "repository_generated", "path": str((parent / "simulation_repo" / "generated").resolve()), "bytes": 0},
                {"role": "repository_workspace_scratch", "path": str(source.resolve()), "bytes": 8},
            ])
            evidence = root / capacity.SCRATCH_DISPOSITION_DIRECTORY / "obsolete.json"
            evidence.parent.mkdir(parents=True)
            evidence.write_text(json.dumps({
                "schema_version": 1,
                "role": "historical_source_scratch_retirement_authorization",
                "status": "approved", "owner": "fixture-owner",
                "source_root": str(source), "retirement_authorized": True,
                "retirement_targets": ["obsolete.bin"], "active_consumers": [],
                "protected_paths": [],
            }), encoding="utf-8")
            self.assertEqual(
                capacity._resume_source_scratch_dispositions(root),
                {
                    "completed_count": 1,
                    "newly_removed_bytes": 8,
                    "evidence_archived_count": 1,
                },
            )
            self.assertFalse(evidence.exists())
            self.assertFalse(source.exists())
            self.assertEqual(capacity_ledger.load_capacity_ledger(root)["resident_bytes"], 0)

    def test_daily_module_has_no_legacy_imports(self) -> None:
        source = Path(capacity.__file__).read_text(encoding="utf-8")
        for forbidden in (
            "legacy_capacity_backfill", "reconcile_interrupted_compact_runs",
            "solver_review_retirement", "artifact_retention", "verify_run_manifest",
        ):
            self.assertNotIn(forbidden, source)
        script = """
import sys
from msplatform.execution import reconcile_artifact_capacity
for name in (
    'tools.repository.legacy_capacity_backfill',
    'tools.repository.reconcile_interrupted_compact_runs',
    'tools.repository.solver_review_retirement',
    'msplatform.execution.solver_review_retirement',
    'msplatform.execution.artifact_retention',
    'msplatform.execution.manifest_verification',
):
    assert name not in sys.modules, name
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[2], text=True,
            capture_output=True, check=False, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_startup_uses_ledger_plus_all_commitments_and_current_scope_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            required = root / "inputs" / "current"
            other = root / "inputs" / "other"
            capacity_ledger.initialize_capacity_ledger(root, objects=[{
                "path": "resident", "class": "rebuildable_payload", "bytes": 100,
                "status": "ready", "pin": False,
                **READY_DUTIES,
            }])
            create_capacity_protection_lease(
                root, lease_id="current", owner="workflow", ttl_seconds=3600,
                protected_paths=[required], committed_new_bytes=40,
            )
            create_capacity_protection_lease(
                root, lease_id="other", owner="other", ttl_seconds=3600,
                protected_paths=[other], committed_new_bytes=10,
            )
            with patch.object(capacity.shutil, "disk_usage", return_value=Mock(free=75)):
                receipt = capacity.plan(
                    root, target_bytes=150, minimum_free_bytes=25,
                    protected_paths=[required], execution_mode="startup",
                    capacity_protection_lease_id="current",
                )
            self.assertTrue(receipt["satisfied"])
            self.assertEqual(receipt["projected_bytes"], 150)
            self.assertEqual(receipt["required_free_bytes"], 75)
            self.assertEqual(receipt["current_lease_committed_new_bytes"], 40)
            self.assertEqual(receipt["other_leases_committed_new_bytes"], 10)
            self.assertEqual(receipt["total_active_lease_committed_new_bytes"], 50)

            with patch.object(capacity.shutil, "disk_usage", return_value=Mock(free=10_000)):
                blocked = capacity.plan(
                    root, target_bytes=10_000, minimum_free_bytes=0,
                    protected_paths=[other], execution_mode="startup",
                    capacity_protection_lease_id="current",
                )
            self.assertFalse(blocked["satisfied"])
            self.assertEqual(blocked["blocking_reason"], "CURRENT_LEASE_SCOPE_INCOMPLETE")
            self.assertEqual(blocked["missing_current_lease_paths"], [str(other.resolve())])

    def test_startup_requires_lease_and_rejects_active_legacy_unknown_commitment(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[])
            with self.assertRaisesRegex(ValueError, "requires capacity_protection_lease_id"):
                capacity.plan(root, target_bytes=1, minimum_free_bytes=0)
            create_capacity_protection_lease(
                root, lease_id="current", owner="workflow", ttl_seconds=3600,
                protected_paths=[root / "current"], committed_new_bytes=0,
            )
            create_capacity_protection_lease(
                root, lease_id="legacy", owner="legacy", ttl_seconds=3600,
                protected_paths=[root / "legacy"], committed_new_bytes=1,
            )
            legacy_path = root / "platform" / "capacity_protection_leases" / "legacy.json"
            document = json.loads(legacy_path.read_text(encoding="utf-8"))
            document.pop("committed_new_bytes")
            legacy_path.write_text(json.dumps(document), encoding="utf-8")
            receipt = capacity.plan(
                root, target_bytes=1, minimum_free_bytes=0,
                capacity_protection_lease_id="current",
            )
            self.assertFalse(receipt["satisfied"])
            self.assertEqual(receipt["blocking_reason"], "ACTIVE_LEASE_COMMITMENT_UNKNOWN")
            self.assertEqual(receipt["active_legacy_unknown_commitment_count"], 1)

    def test_startup_reports_writing_recovery_and_blocks_overdue_review(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[{
                "path": "active-run", "class": "rebuildable_payload", "bytes": 1,
                "status": "writing", "pin": False, "owner": "workflow-a",
                "recovery_reason": "run_manifest_not_terminal",
                "review_deadline": (date.today() - timedelta(days=1)).isoformat(),
                "retention_reason": "finite test fixture retention",
                "retirement_route": "owner_managed_disposition",
                "recovery_task": "workflow-a must recover or retire",
                "recovery_evidence_paths": ["active-run"],
            }])
            create_capacity_protection_lease(
                root, lease_id="current", owner="workflow-a", ttl_seconds=3600,
                protected_paths=[root / "active-run"], committed_new_bytes=0,
            )
            receipt = capacity.plan(
                root, target_bytes=100, minimum_free_bytes=0,
                protected_paths=[root / "active-run"],
                capacity_protection_lease_id="current",
            )
            self.assertFalse(receipt["satisfied"])
            self.assertEqual(receipt["blocking_reason"], "WRITING_RECOVERY_REVIEW_OVERDUE")
            self.assertEqual(receipt["writing_object_count"], 1)
            self.assertEqual(receipt["overdue_writing_object_count"], 1)
            self.assertEqual(receipt["overdue_writing_objects"][0]["owner"], "workflow-a")

    def test_overdue_admission_uses_current_lease_input_overlap_and_cache_family(self) -> None:
        key, generation, other_key = "a" * 64, "b" * 64, "c" * 64
        cases = [
            ("ancestor", "components/p/runs/old", ["components/p/runs/old/input.json"], [], True),
            ("descendant", "components/p/runs/old/input.json", ["components/p/runs/old"], [], True),
            ("other_lease", "components/p/runs/old", ["components/current"], [], False),
            ("generation", f"platform/simion/pa_family_cache/{key}/generations/{generation}", [], [key], True),
            ("transaction", f"platform/simion/pa_family_cache/.transactions/{key}/build-scratch", [], [key], True),
            ("staging", f"components/p/cache/simion_pa_basis/.staging/{key}/pending", [], [key], True),
            ("project_generation", f"components/p/cache/simion_pa_basis/{key}/generations/{generation}", [], [key], True),
            ("different_key", f"platform/simion/pa_family_cache/{other_key}/generations/{generation}", [], [key], False),
            ("generation_is_not_key", f"platform/simion/pa_family_cache/{key}/generations/{generation}", [], [generation], False),
            ("ordinary_sha_path", f"components/p/runs/{key}/results", [], [key], False),
        ]
        for name, relative, current_paths, current_keys, blocked in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                item = {
                    "path": relative, "class": "rebuildable_payload", "bytes": 7,
                    "status": "writing", "pin": False, **WRITING_DUTIES,
                    "review_deadline": "2000-01-01",
                }
                if name == "generation_is_not_key":
                    item.update({"class": "published_cache", "identity": generation})
                capacity_ledger.initialize_capacity_ledger(root, objects=[item])
                create_capacity_protection_lease(
                    root, lease_id="other", owner="other", ttl_seconds=3600,
                    protected_paths=[root / relative], protected_cache_keys=[key], committed_new_bytes=3,
                )
                create_capacity_protection_lease(
                    root, lease_id="current", owner="current", ttl_seconds=3600,
                    protected_paths=[root / value for value in current_paths],
                    protected_cache_keys=current_keys, committed_new_bytes=2,
                )
                ledger_path = root / "platform/capacity_ledger.json"
                original = ledger_path.read_bytes()
                # No explicit required arguments: the current lease itself is
                # still the declared input scope, while other leases are not.
                receipt = capacity.plan(root, target_bytes=100, minimum_free_bytes=0,
                                        capacity_protection_lease_id="current")
                self.assertEqual(receipt["satisfied"], not blocked)
                self.assertEqual(receipt["blocking_overdue_writing_object_count"], int(blocked))
                self.assertEqual(receipt["blocking_reason"], "WRITING_RECOVERY_REVIEW_OVERDUE" if blocked else None)
                self.assertEqual(receipt["resident_bytes"], 7)
                self.assertEqual(receipt["total_active_lease_committed_new_bytes"], 5)
                self.assertEqual(receipt["projected_bytes"], 12)
                self.assertEqual(len(receipt["warnings"]), int(not blocked))
                if not blocked:
                    self.assertEqual(receipt["warnings"][0]["path"], relative)
                    over_capacity = capacity.plan(root, target_bytes=11, minimum_free_bytes=0,
                                                  capacity_protection_lease_id="current")
                    self.assertFalse(over_capacity["satisfied"])
                    self.assertEqual(over_capacity["blocking_reason"], "TARGET_CAPACITY_EXCEEDED")
                self.assertEqual(ledger_path.read_bytes(), original)

    def test_normal_api_and_cli_do_not_accept_duplicate_budget_estimates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(TypeError):
                capacity.plan(
                    root, target_bytes=1, minimum_free_bytes=0,
                    maximum_new_artifact_bytes=1,
                )
            for option in (
                "--maximum-new-artifact-bytes", "--target-gib", "--minimum-free-gib",
            ):
                with self.subTest(option=option), patch.object(sys, "argv", [
                    "reconcile_artifact_capacity", "--artifact-root", str(root),
                    option, "1",
                ]):
                    with self.assertRaises(SystemExit) as raised:
                        public_capacity.main()
                    self.assertEqual(raised.exception.code, 2)

    def test_maintenance_reads_only_ready_unpinned_heavy_ledger_objects(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            capacity_ledger.initialize_capacity_ledger(root, objects=[
                {
                    "path": "evidence", "class": "light_evidence", "bytes": 1,
                    "status": "ready", "pin": False,
                    **READY_DUTIES,
                },
                {
                    "path": "cache", "class": "published_cache", "bytes": 2,
                    "status": "ready", "pin": False, "identity": "a" * 64,
                    "manager": capacity_ledger.PA_CACHE_MANAGER,
                    "owner": capacity_ledger.PA_CACHE_MANAGER,
                    "retention_reason": "finite PA fixture retention",
                    "review_deadline": "2026-10-22",
                    "retirement_route": "pa_manager_disposition",
                },
                {
                    "path": "writing", "class": "rebuildable_payload", "bytes": 4,
                    "status": "writing", "pin": False, "owner": "test",
                    "recovery_reason": "fixture_incomplete",
                    "review_deadline": "2026-09-27",
                    "retention_reason": "finite test fixture retention",
                    "retirement_route": "owner_managed_disposition",
                    "recovery_task": "test must recover or retire",
                    "recovery_evidence_paths": ["writing"],
                },
                {
                    "path": "rebuildable", "class": "rebuildable_payload", "bytes": 3,
                    "status": "ready", "pin": False,
                    **READY_DUTIES,
                },
            ])
            receipt = capacity.plan(
                root, target_bytes=1, minimum_free_bytes=0,
                execution_mode="maintenance",
            )
            self.assertEqual(
                [item["class"] for item in receipt["planned"]],
                ["rebuildable_payload", "published_cache"],
            )
            self.assertEqual(receipt["candidate_count"], 2)


class CapacityProtectionReadSynchronizationTest(unittest.TestCase):
    def test_public_read_serializes_create_renew_and_delete(self):
        import threading
        from contextlib import contextmanager
        from datetime import datetime, timezone
        from msplatform.execution import capacity_protection as protection

        for operation in ('create', 'renew', 'delete'):
            with self.subTest(operation=operation), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                now = datetime(2026, 11, 5, tzinfo=timezone.utc)
                lease = dict(lease_id='synchronized', owner='fixture', ttl_seconds=60,
                             protected_cache_keys=['a' * 64], now=now)
                if operation != 'create':
                    protection.create_capacity_protection_lease(root, **lease)
                target = root / protection.PROTECTION_LEASE_DIRECTORY / 'synchronized.json'
                paused = threading.Event()
                release = threading.Event()
                read_lock_requested = threading.Event()
                read_done = threading.Event()
                outcomes = {}
                real_dump = protection.json.dump
                real_unlink = Path.unlink
                real_lock = protection.capacity_decision_lock

                def pause_writer():
                    paused.set()
                    if not release.wait(10):
                        raise TimeoutError('fixture writer was not released')

                def dump(document, stream, *args, **kwargs):
                    if threading.current_thread().name == 'lease-writer':
                        # Create's final x-open and renewal's temporary x-open
                        # already happened under the real decision lock.
                        pause_writer()
                    return real_dump(document, stream, *args, **kwargs)

                def unlink(path, *args, **kwargs):
                    result = real_unlink(path, *args, **kwargs)
                    if threading.current_thread().name == 'lease-writer' and path == target:
                        pause_writer()  # actual deletion, still inside writer lock
                    return result

                @contextmanager
                def lock(path, **kwargs):
                    if threading.current_thread().name == 'lease-reader':
                        read_lock_requested.set()
                    with real_lock(path, **kwargs):
                        yield

                def writer():
                    try:
                        if operation == 'create':
                            outcomes['writer'] = protection.create_capacity_protection_lease(root, **lease)
                        elif operation == 'renew':
                            outcomes['writer'] = protection.renew_capacity_protection_lease(
                                root, **dict(lease, ttl_seconds=120))
                        else:
                            outcomes['writer'] = protection.delete_capacity_protection_lease(
                                root, lease_id=lease['lease_id'])
                    except BaseException as error:
                        outcomes['writer_error'] = error

                def reader():
                    try:
                        outcomes['reader'] = protection.load_capacity_protection_leases(root, now=now)
                    except BaseException as error:
                        outcomes['reader_error'] = error
                    finally:
                        read_done.set()

                first = threading.Thread(target=writer, name='lease-writer')
                second = threading.Thread(target=reader, name='lease-reader')
                with patch.object(protection.json, 'dump', side_effect=dump), patch.object(
                        Path, 'unlink', unlink), patch.object(protection, 'capacity_decision_lock', lock):
                    first.start()
                    try:
                        self.assertTrue(paused.wait(10), outcomes)
                        second.start()
                        self.assertTrue(read_lock_requested.wait(10), outcomes)
                        self.assertFalse(read_done.is_set(), 'reader bypassed paused writer lock')
                    finally:
                        release.set()
                        first.join(10)
                        if second.ident is not None:
                            second.join(10)
                    self.assertFalse(first.is_alive())
                    self.assertFalse(second.is_alive())
                self.assertNotIn('writer_error', outcomes)
                self.assertNotIn('reader_error', outcomes)
                view = outcomes['reader']
                self.assertEqual(len(view['audit']), 0 if operation == 'delete' else 1)
                self.assertEqual(view['protected_cache_keys'], set() if operation == 'delete' else {'a' * 64})
                if operation == 'renew':
                    self.assertEqual(view['audit'][0]['expires_at_utc'], '2026-11-05T00:02:00Z')

    def test_public_read_preserves_absent_root_without_creating_lock(self):
        from msplatform.execution import capacity_protection as protection
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'not-created'
            view = protection.load_capacity_protection_leases(root)
            self.assertEqual(view['audit'], [])
            self.assertEqual(view['protected_paths'], set())
            self.assertEqual(view['committed_new_bytes'], 0)
            self.assertFalse(root.exists())
            existing = Path(directory)
            self.assertEqual(protection.load_capacity_protection_leases(existing), view)
            self.assertFalse((existing / protection.PROTECTION_LEASE_DIRECTORY).exists())

    def test_absent_directory_read_linearizes_before_concurrent_lease_creation(self):
        import threading
        from datetime import datetime, timezone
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
                if threading.current_thread().name == 'absent-lease-reader':
                    # Public read has observed absence; creation after this point
                    # does not invalidate its already-linearized empty snapshot.
                    absence_observed.set()
                    if not release_reader.wait(10):
                        raise TimeoutError('fixture absent-directory reader was not released')
                return real_empty()

            def reader():
                try:
                    outcomes['reader'] = protection.load_capacity_protection_leases(root, now=now)
                except BaseException as error:
                    outcomes['reader_error'] = error

            def writer():
                try:
                    outcomes['writer'] = protection.create_capacity_protection_lease(
                        root, lease_id='created-after-absence', owner='fixture',
                        ttl_seconds=60, protected_cache_keys=['c' * 64], now=now)
                except BaseException as error:
                    outcomes['writer_error'] = error
                finally:
                    writer_done.set()

            first = threading.Thread(target=reader, name='absent-lease-reader')
            second = threading.Thread(target=writer, name='concurrent-lease-writer')
            self.assertFalse((root / protection.PROTECTION_LEASE_DIRECTORY).exists())
            with patch.object(protection, '_empty_capacity_protection_view', side_effect=empty_view):
                first.start()
                try:
                    self.assertTrue(absence_observed.wait(10), outcomes)
                    second.start()
                    self.assertTrue(writer_done.wait(10), outcomes)
                    self.assertNotIn('writer_error', outcomes)
                    self.assertNotIn('reader', outcomes, 'reader returned before explicit release')
                    self.assertTrue((root / protection.PROTECTION_LEASE_DIRECTORY /
                                     'created-after-absence.json').is_file())
                finally:
                    release_reader.set()
                    first.join(10)
                    if second.ident is not None:
                        second.join(10)
                self.assertFalse(first.is_alive())
                self.assertFalse(second.is_alive())
            self.assertNotIn('reader_error', outcomes)
            self.assertEqual(outcomes['reader'], real_empty())
            fresh = protection.load_capacity_protection_leases(root, now=now)
            self.assertEqual(fresh['protected_cache_keys'], {'c' * 64})
            self.assertEqual([item['lease_id'] for item in fresh['audit']], ['created-after-absence'])
            self.assertEqual(fresh['audit'][0]['status'], 'active')

    def test_public_read_still_rejects_corrupt_or_unknown_lease_files(self):
        from msplatform.execution import capacity_protection as protection
        for filename, text in (('broken.json', ''), ('broken.json', '{'), ('unrecognized.renewing', '{}')):
            with self.subTest(filename=filename, text=text), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                protection.create_capacity_protection_lease(root, lease_id='valid', owner='fixture',
                    ttl_seconds=60, protected_cache_keys=['b' * 64])
                path = root / protection.PROTECTION_LEASE_DIRECTORY / filename
                path.write_text(text, encoding='utf-8')
                with self.assertRaises(protection.CapacityProtectionLeaseError):
                    protection.load_capacity_protection_leases(root)
                self.assertEqual(path.read_text(encoding='utf-8'), text)


if __name__ == "__main__":
    unittest.main()
