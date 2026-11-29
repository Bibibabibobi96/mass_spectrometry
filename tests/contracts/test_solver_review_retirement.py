from __future__ import annotations

import copy
import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.execution.capacity_protection import create_capacity_protection_lease
from msplatform.execution.retention import classify_file, file_record
from msplatform.execution.solver_review_retirement import (
    LEGACY_INITIALIZATION_SUMMARY,
    RECEIPT_NAME,
    RetirementError,
    _downstream_references,
    main,
    structured_target_references,
    verify_retirement,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def _record(path: Path) -> dict[str, object]:
    return {
        "path": str(path),
        "exists": True,
        "bytes": path.stat().st_size,
        "sha256": _sha(path),
    }


class SolverReviewRetirementTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.artifacts = self.root / "artifacts"
        self.repo.mkdir()
        self.runs = self.artifacts / "projects" / "p" / "runs"
        self.target = self._run("20260101_000000__build__simion__old", "2026-01-01T00:00:00Z")
        self.replacement = self._run("20260102_000000__build__simion__new", "2026-01-02T00:00:00Z")
        initialize_capacity_ledger(self.artifacts, objects=[])

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _run(self, run_id: str, recorded: str, *, status: str = "success") -> Path:
        run = self.runs / run_id
        simion = run / "simion"
        simion.mkdir(parents=True, exist_ok=True)
        roles = {
            "candidate_contract": run / "candidate.json",
            "resolved_prototype_contract": run / "resolved.json",
            "analyzer_pa0": simion / "analyzer.pa0",
            "accelerator_pa0": simion / "accelerator.pa0",
            "detector_pa": simion / "detector.pa#",
            "three_instance_seed": simion / "seed.iob",
        }
        for name, path in roles.items():
            path.write_bytes(b"native" if path.suffix.lower().startswith(".pa") else name.encode())
        config = {
            "schema_version": 2,
            "run_id": run_id,
            "project": "p",
            "mode": "three_component_candidate_iob_assembly",
            "inputs": {name: str(path) for name, path in roles.items()},
            "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "GUI review"},
        }
        summary = {"run_id": run_id, "status": status}
        for name, value in (("run_config.json", config), ("summary.json", summary)):
            (run / name).write_text(json.dumps(value), encoding="utf-8")
        inputs = {name: _record(path) for name, path in roles.items()}
        manifest = {
            "schema_version": 2,
            "run_id": run_id,
            "project": "p",
            "mode": config["mode"],
            "status": status,
            "recorded_at_utc": recorded,
            "run_config": _record(run / "run_config.json"),
            "inputs": inputs,
            "outputs": [{**_record(run / "summary.json"), "retention_role": "required_evidence"}],
            "artifact_retention": config["artifact_retention"],
        }
        (run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return run

    def _fixture_manifest_records(self, run: Path) -> dict[Path, dict[str, object]]:
        records: dict[Path, dict[str, object]] = {}

        def add(current: Path, manifest: dict) -> None:
            entries = [("run_config", manifest["run_config"])]
            entries.extend((f"input:{name}", row) for name, row in manifest.get("inputs", {}).items())
            entries.extend((f"output:{index}", row) for index, row in enumerate(manifest.get("outputs", [])))
            for role, row in entries:
                path = Path(row["path"]).resolve()
                records[path] = {"manifest_role": role, "bytes": row["bytes"], "sha256": row["sha256"]}
                if (role.startswith("output:") and path.name == "run_manifest.json"
                        and path != run / "run_manifest.json" and path.is_relative_to(run)
                        and not path.is_relative_to(run / "inputs")):
                    add(path.parent, json.loads(path.read_text(encoding="utf-8")))

        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        records[manifest_path.resolve()] = {
            "manifest_role": "run_manifest", "bytes": manifest_path.stat().st_size, "sha256": _sha(manifest_path),
        }
        add(run, manifest)
        return records

    def _inventory(self, run: Path, records: dict[Path, dict[str, object]], *, include_receipts: bool = False):
        inventory = []
        for path in sorted((p for p in run.rglob("*") if p.is_file()), key=lambda p: p.as_posix()):
            if not include_receipts and (path.name == RECEIPT_NAME or path.name.startswith("solver_review_retirement_receipt_")):
                continue
            resolved = path.resolve()
            bound = records.get(resolved)
            role = classify_file(path, bytes_count=path.stat().st_size)
            heavy = role in {"solver_native_binary", "dense_trajectory"}
            digest = str(bound["sha256"]).upper() if heavy and bound else _sha(path)
            inventory.append({
                "path": path.relative_to(run).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": digest,
                "manifest_sha256": str(bound["sha256"]).upper() if bound else None,
                "manifest_identity_matches": bound is None or str(bound["sha256"]).upper() == digest,
                "identity_source": "sealed_manifest" if heavy and bound else "computed_before_retirement",
                "manifest_role": bound.get("manifest_role") if bound else None,
                "retention_role": role,
            })
        return inventory

    @staticmethod
    def _stopped_consumer_record(run: Path) -> dict[str, object]:
        manifest_path = run / "run_manifest.json"
        return {
            "run_path": str(run),
            "run_id": run.name,
            "owner": "p",
            "run_config": {key: value for key, value in _record(run / "run_config.json").items() if key != "exists"},
            "summary": {key: value for key, value in _record(run / "summary.json").items() if key != "exists"},
            "manifest": {"path": str(manifest_path), "bytes": manifest_path.stat().st_size, "sha256": _sha(manifest_path)},
        }

    def retire(
        self,
        selected: list[str] | None = None,
        *, replacement: Path | None = None,
        prepared_gui: bool = False,
        runtime_checkpoint: Path | None = None,
        stopped_consumers: list[Path] | None = None,
        closed_consumers: dict[Path, dict] | None = None,
        failed_equivalence: dict | None = None,
        target: Path | None = None,
    ) -> dict:
        """Construct a completed historical fixture without a production mutator."""
        run = target or self.target
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        records = self._fixture_manifest_records(run)
        if runtime_checkpoint is not None:
            checkpoint = json.loads(runtime_checkpoint.read_text(encoding="utf-8"))
            directory = Path(checkpoint["directory"])
            for member in checkpoint["members"]:
                path = (directory / member["name"]).resolve()
                records[path] = {
                    "manifest_role": "runtime_checkpoint_member",
                    "bytes": member["bytes"],
                    "sha256": member["sha256"],
                }
            selected = [path.relative_to(run).as_posix() for path in records
                        if records[path]["manifest_role"] == "runtime_checkpoint_member"]
        inventory = self._inventory(run, records)
        heavy = [row for row in inventory if row["retention_role"] in {"solver_native_binary", "dense_trajectory"}]
        removed = heavy if selected is None and runtime_checkpoint is None else [
            row for row in inventory if row["path"] in set(selected or [])
        ]
        preserved = [row for row in inventory if row not in removed]
        owner_mode = replacement is None
        status = manifest["status"]
        receipt = {
            "schema_version": 1,
            "role": "solver_review_retirement_receipt",
            "status": "complete",
            "lifecycle_status": "completed_experiment_payload_retired" if owner_mode else "superseded_payload_retired",
            "target_run_id": run.name,
            "target_run_path": str(run),
            "artifact_root": str(self.artifacts),
            "target_terminal_status": status,
            "target_legacy_initialization_summary": (
                json.loads((run / "summary.json").read_text(encoding="utf-8")) == LEGACY_INITIALIZATION_SUMMARY
            ),
            "target_manifest": {"bytes": manifest_path.stat().st_size, "sha256": _sha(manifest_path)},
            "replacement_run_id": replacement.name if replacement else None,
            "replacement_run_path": str(replacement) if replacement else None,
            "replacement_manifest": (
                {"bytes": (replacement / "run_manifest.json").stat().st_size,
                 "sha256": _sha(replacement / "run_manifest.json")} if replacement else None
            ),
            "compatibility_assertion": "historical supersession" if replacement else "",
            "compatibility_checks": {"historical": True} if replacement else None,
            "original_file_inventory": inventory,
            "removed_files": removed,
            "preserved_files": preserved,
            "removed_bytes": sum(row["bytes"] for row in removed),
            "historical_document_references": [],
        }
        if owner_mode:
            receipt.update(
                retirement_mode="completed_experiment",
                owner="p",
                owner_abandonment_reason="historical fixture owner decision",
            )
        if selected is not None and runtime_checkpoint is None:
            receipt["selected_heavy_paths"] = sorted(selected)
        if prepared_gui:
            receipt["prepared_gui_checkpoint"] = {"writing_stopped": True}
        if runtime_checkpoint is not None:
            receipt["stopped_checkpoint_runtime"] = {
                "writing_stopped": True,
                "checkpoint": {
                    "path": runtime_checkpoint.relative_to(run).as_posix(),
                    "bytes": runtime_checkpoint.stat().st_size,
                    "sha256": _sha(runtime_checkpoint),
                },
            }
        if stopped_consumers:
            receipt["approved_stopped_consumers"] = [self._stopped_consumer_record(run) for run in stopped_consumers]
        if closed_consumers:
            approved = []
            for consumer, authority in closed_consumers.items():
                closure = json.loads(Path(authority["closure"]["path"]).read_text(encoding="utf-8"))
                consumer_manifest = json.loads((consumer / "run_manifest.json").read_text(encoding="utf-8"))
                summary = next(row for row in consumer_manifest["outputs"]
                               if Path(row["path"]) == consumer / "summary.json")
                approved.append({
                    "run_path": str(consumer),
                    "run_id": consumer.name,
                    "owner": "p",
                    "mode": "capacity_sealed_owner_abandoned",
                    "authority": copy.deepcopy(authority),
                    "config": copy.deepcopy(closure["seal"]["run_config"]),
                    "summary": copy.deepcopy(summary),
                })
            receipt["approved_stopped_consumers"] = sorted(approved, key=lambda row: row["run_path"])
        if failed_equivalence is not None:
            proved = {row["target_path"] for row in failed_equivalence["files"]}
            for row in removed:
                if row["path"] in proved:
                    row["identity_source"] = "failed_equivalence"
            receipt["failed_payload_equivalence"] = failed_equivalence
        (run / RECEIPT_NAME).write_text(json.dumps(receipt), encoding="utf-8")
        for row in removed:
            (run / row["path"]).unlink()
        return receipt

    def append_retirement(self, selected: list[str]) -> dict:
        first_path = self.target / RECEIPT_NAME
        first = json.loads(first_path.read_text(encoding="utf-8"))
        records = self._fixture_manifest_records(self.target)
        inventory = self._inventory(self.target, records, include_receipts=True)
        removed = [row for row in inventory if row["path"] in selected]
        preserved = [row for row in inventory if row not in removed]
        second_path = self.target / "solver_review_retirement_receipt_0002.json"
        receipt = {
            **copy.deepcopy(first),
            "original_file_inventory": inventory,
            "removed_files": removed,
            "preserved_files": preserved,
            "removed_bytes": sum(row["bytes"] for row in removed),
            "selected_heavy_paths": sorted(selected),
            "retirement_batch": {
                "sequence": 2,
                "previous_receipt": {"path": first_path.name, "bytes": first_path.stat().st_size, "sha256": _sha(first_path)},
            },
        }
        second_path.write_text(json.dumps(receipt), encoding="utf-8")
        for row in removed:
            (self.target / row["path"]).unlink()
        return receipt

    def _set_status(self, run: Path, status: str) -> None:
        summary_path = run / "summary.json"
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        summary["status"] = status
        summary_path.write_text(json.dumps(summary), encoding="utf-8")
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["status"] = status
        row = next(item for item in manifest["outputs"] if Path(item["path"]).name == "summary.json")
        row.update(bytes=summary_path.stat().st_size, sha256=_sha(summary_path))
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def _make_legacy_initialization(self, run: Path) -> None:
        (run / "summary.json").write_text(json.dumps(LEGACY_INITIALIZATION_SUMMARY), encoding="utf-8")
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["outputs"] = [row for row in manifest["outputs"] if Path(row["path"]).name != "summary.json"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def _add_config_inputs(self, run: Path, values: dict[str, object]) -> None:
        config_path = run / "run_config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["inputs"].update(values)
        config_path.write_text(json.dumps(config), encoding="utf-8")
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["run_config"].update(bytes=config_path.stat().st_size, sha256=_sha(config_path))
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def _prepared_gui(self, run: Path, **summary_changes: object) -> None:
        config = json.loads((run / "run_config.json").read_text(encoding="utf-8"))
        config["inputs"] = {key: value for key, value in config["inputs"].items() if not Path(value).suffix.startswith(".pa")}
        for path in (run / "simion").glob("*.pa*"):
            path.unlink()
        for suffix in (".gem", ".iob", ".pa#", ".pa0", ".pa1", ".pa2"):
            path = run / "simion" / ("processor" + suffix)
            path.write_bytes(("frozen " + suffix).encode())
            config["inputs"]["native" + suffix] = str(path)
        baseline = run / "baseline_manifest.json"
        baseline.write_text(json.dumps({"project": "p", "run_id": "scientific-source", "status": "failed"}), encoding="utf-8")
        config["inputs"]["frozen_source"] = str(baseline)
        config["parameters"] = {
            "workflow": "native_gui_replay",
            "manual_gui_confirmed": False,
            "native_field_construction": "private_refine_and_native_IOB_prepared_not_flown",
            "baseline_run": str(self.runs / "scientific-source"),
            "baseline_manifest_sha256": _sha(baseline),
        }
        summary = {
            "status": "gui_replay_prepared",
            "gui_fly_completed": False,
            "trajectory_equivalence_verified": False,
            "field_construction": "new_private_refine_from_frozen_GEM",
            **summary_changes,
        }
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        (run / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
        manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
        manifest.update(
            status="checkpoint",
            run_config=_record(run / "run_config.json"),
            inputs={key: _record(Path(value)) for key, value in config["inputs"].items()},
            outputs=[_record(run / "summary.json")],
        )
        (run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    def _gui_with_surface(self) -> None:
        self._prepared_gui(self.target)
        surface = self.target / "simion/processor.pa-surf"
        surface.write_bytes(b"frozen surface")
        manifest_path = self.target / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["outputs"].append(_record(surface))
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def _checkpoint_runtime(self) -> Path:
        for path in (self.target / "simion").glob("*.pa*"):
            path.unlink()
        config = json.loads((self.target / "run_config.json").read_text(encoding="utf-8"))
        config["inputs"] = {}
        config["artifact_retention"] = {"policy_version": 1, "class": "compact", "reason": None}
        (self.target / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        (self.target / "summary.json").write_text(json.dumps({"status": "checkpoint", "run_id": self.target.name}), encoding="utf-8")
        directory = self.target / "runtime" / "native_family"
        directory.mkdir(parents=True)
        members = []
        for index in range(3):
            path = directory / f"analyzer.pa{index}"
            path.write_bytes(b"native" + bytes([index]))
            members.append({"name": path.name, "bytes": path.stat().st_size, "sha256": _sha(path)})
        checkpoint = self.target / "results" / "runtime_checkpoint.json"
        checkpoint.parent.mkdir()
        checkpoint.write_text(json.dumps({
            "schema_version": 1,
            "role": "fixture_native_runtime_checkpoint",
            "status": "prepared",
            "directory": str(directory),
            "members": members,
            "runtime_receipt": {
                "status": "prepared",
                "run_id": self.target.name,
                "controller_path": str(directory / "analyzer.pa0"),
                "source_responses": [{"response_id": 1}, {"response_id": 2}],
            },
        }), encoding="utf-8")
        manifest = json.loads((self.target / "run_manifest.json").read_text(encoding="utf-8"))
        manifest.update(
            status="checkpoint",
            inputs={},
            artifact_retention=config["artifact_retention"],
            run_config=_record(self.target / "run_config.json"),
            outputs=[_record(self.target / "summary.json"), _record(checkpoint)],
        )
        (self.target / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return checkpoint

    def _stopped_consumer(self, checkpoint: Path, name: str = "stopped-consumer") -> Path:
        run = self.runs / name
        run.mkdir()
        config = run / "run_config.json"
        config.write_text(json.dumps({
            "run_id": run.name, "project": "p", "inputs": {"native_checkpoint": str(checkpoint)},
        }), encoding="utf-8")
        summary = run / "summary.json"
        summary.write_text(json.dumps({"status": "checkpoint", "role": "iteration_summary"}), encoding="utf-8")
        (run / "run_manifest.json").write_text(json.dumps({
            "run_id": run.name,
            "project": "p",
            "status": "checkpoint",
            "run_config": _record(config),
            "outputs": [_record(summary)],
        }), encoding="utf-8")
        return run

    def _nested_window(self) -> Path:
        child = self.target / "windows/window-001"
        (child / "inputs").mkdir(parents=True)
        (child / "inputs/field_v.pa").write_bytes(b"window-native")
        config = json.loads((self.target / "run_config.json").read_text(encoding="utf-8"))
        config["inputs"] = {}
        (child / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        (child / "summary.json").write_text(json.dumps({"run_id": self.target.name, "status": "success"}), encoding="utf-8")
        manifest = json.loads((self.target / "run_manifest.json").read_text(encoding="utf-8"))
        manifest["run_config"] = _record(child / "run_config.json")
        manifest["inputs"] = {}
        manifest["outputs"] = [_record(child / "summary.json"), _record(child / "inputs/field_v.pa")]
        (child / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        parent = json.loads((self.target / "run_manifest.json").read_text(encoding="utf-8"))
        parent["outputs"].append(_record(child / "run_manifest.json"))
        (self.target / "run_manifest.json").write_text(json.dumps(parent), encoding="utf-8")
        return child

    def _bind_external_input_manifest(self, *, frozen: bool = False) -> Path:
        outside = self.replacement / "run_manifest.json"
        bound = outside
        if frozen:
            bound = self.target / "inputs/reference_parent/run_manifest.json"
            bound.parent.mkdir(parents=True)
            bound.write_bytes(outside.read_bytes())
        config_path = self.target / "run_config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["inputs"]["upstream_manifest"] = str(bound)
        config_path.write_text(json.dumps(config), encoding="utf-8")
        parent_path = self.target / "run_manifest.json"
        parent = json.loads(parent_path.read_text(encoding="utf-8"))
        parent["run_config"].update(bytes=config_path.stat().st_size, sha256=_sha(config_path))
        parent["inputs"]["upstream_manifest"] = _record(bound)
        parent_path.write_text(json.dumps(parent), encoding="utf-8")
        return bound

    def _real_failed_equivalence_fixture(self):
        source, keeper, proof, _ = self._failed_equivalence_fixture()
        from tests.test_support.historical_capacity_witness import register_writing, seal_checkpoint

        for run in (self.target, self.replacement):
            config_path = run / "run_config.json"
            config = json.loads(config_path.read_text(encoding="utf-8"))
            config["capacity_ledger_lifecycle"] = {
                "schema_version": 1,
                "enabled": True,
                "artifact_root": str(self.artifacts),
                "light_evidence_budget_bytes": 26_214_400,
            }
            config_path.write_text(json.dumps(config), encoding="utf-8")
            manifest_path = run / "run_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["run_config"] = _record(config_path)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            register_writing(self.artifacts, config_path)
            seal_checkpoint(
                self.artifacts, config_path, owner="p", writing_stopped=True,
                retain_payload=True, retention_reason="fixture closed owner",
            )
        proof["target_manifest_sha256"] = _sha(self.target / "run_manifest.json")
        proof["files"][0]["keeper_reference"]["manifest"] = _record(self.replacement / "run_manifest.json")
        return source, keeper, proof

    def _closed_diagnostic_fixture(self, suffix: str, *, with_completion: bool):
        from msplatform.execution.capacity_protection import delete_capacity_protection_lease
        from tests.test_support.historical_capacity_witness import register_writing, seal_checkpoint

        run = self._run(
            "20260104_00000" + suffix + "__test__simion__diagnostic",
            "2026-01-04T00:00:00Z",
            status="checkpoint",
        )
        manifest_path = run / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["role"] = "simulation_run_manifest"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        config_path = run / "run_config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["inputs"]["source_geometry"] = str(self.target / "simion/analyzer.pa0")
        config["capacity_ledger_lifecycle"] = {
            "schema_version": 1,
            "enabled": True,
            "artifact_root": str(self.artifacts),
            "light_evidence_budget_bytes": 26_214_400,
        }
        config_path.write_text(json.dumps(config), encoding="utf-8")
        request = run / "inputs/execution_request.json"
        request.parent.mkdir()
        request.write_text(json.dumps({"expected_operation_ids": ["probe"]}), encoding="utf-8")
        release = {
            "inherited": False,
            "token": "host-token-" + suffix,
            "error": None,
            "result": {"status": "released", "token": "host-token-" + suffix},
        }
        process = run / "logs/operation_0001.process.json"
        process.parent.mkdir()
        usage = run / "logs/operation_0001.usage.json"
        process.write_text(json.dumps({
            "observation": {
                "root_process_id": 123,
                "root_process_started_at_utc_ticks": 456,
                "exit_code": 0,
                "usage_path": str(usage),
            },
            "host_release": release,
            "error": None,
        }), encoding="utf-8")
        usage.write_text(json.dumps({
            "process_start": {"root_process_id": 123, "root_process_started_at_utc_ticks": 456},
            "last_process_observation": {
                "root_process_id": 123,
                "root_process_started_at_utc_ticks": 456,
                "root_exit_confirmed": True,
                "wait_phase": "immutable_drain_confirmed_empty",
                "sample": {"ancestry_complete": True, "active_process_ids": [], "unknown_ancestry_process_ids": []},
            },
        }), encoding="utf-8")
        completion_path = run / "results/execution_completion.json"
        completion_record = None
        if with_completion:
            completion_path.parent.mkdir()
            completion_path.write_text(json.dumps({
                "role": "run_artifact_workflow_completion",
                "run_id": run.name,
                "project": "p",
                "status": "success",
                "execution_request": _record(request),
                "writer_completion": {
                    "operations": [{"operation_id": "probe", "observation": {
                        "exit_confirmed": True, "returncode": 0, "process_id": 123,
                        "process_started_at_utc_ticks": 456,
                    }, "resource_release_id": "host-1"}],
                    "resource_releases": [{"release_id": "host-1", "completion_receipt": {"host_release": release}}],
                },
            }), encoding="utf-8")
            completion_record = _record(completion_path)
        workflow = self.artifacts / "projects/p/scratch/workflow_results" / run.name / "result.json"
        workflow.parent.mkdir(parents=True)
        workflow.write_text(json.dumps({
            "status": "failed",
            "stage": "finalization",
            "writers_confirmed": True,
            "run_directory": str(run),
            "execution_request": str(request),
        }), encoding="utf-8")
        session = run / "logs/capacity_session.json"
        lease_id = "workflow-fixture-" + suffix
        session.write_text(json.dumps({
            "role": "artifact_workflow_capacity_session",
            "status": "active",
            "owner": "run-artifact-workflow:p:" + run.name,
            "lease_id": lease_id,
            "source_protection_leases": [],
        }), encoding="utf-8")
        create_capacity_protection_lease(
            self.artifacts, lease_id=lease_id, ttl_seconds=600,
            owner="run-artifact-workflow:p:" + run.name,
            protected_paths=[run], committed_new_bytes=0,
        )
        release_receipt = delete_capacity_protection_lease(self.artifacts, lease_id=lease_id)
        register_writing(self.artifacts, config_path)
        closure = seal_checkpoint(
            self.artifacts, config_path, owner="p", writing_stopped=True,
            retain_payload=True, retention_reason="closed diagnostic fixture",
        )
        closure_path = self.root / ("closure-" + suffix + ".json")
        inventory = {item.relative_to(run).as_posix(): _record(item) for item in run.rglob("*") if item.is_file()}
        if with_completion:
            wrapper = {
                "schema_version": 1,
                "role": "capacity_only_stopped_diagnostic",
                "status": "capacity_sealed",
                "run_directory": str(run),
                "seal": closure,
                "release": release_receipt,
                "before_inventory": {
                    key: {"bytes": value["bytes"], "sha256": value["sha256"]}
                    for key, value in inventory.items()
                },
            }
        else:
            wrapper = {
                "role": "capacity_only_administrative_closure",
                "status": "capacity_sealed",
                "run_directory": str(run),
                "seal": closure,
                "lease_release": release_receipt,
                "files_before": {
                    key.replace("/", "\\"): [value["bytes"], value["sha256"]]
                    for key, value in inventory.items()
                },
            }
        closure_path.write_text(json.dumps(wrapper), encoding="utf-8")
        authority = {
            "manifest": _record(manifest_path),
            "closure": _record(closure_path),
            "workflow_result": _record(workflow),
            "process_receipt": _record(process),
            "usage": _record(usage),
            "execution_request": _record(request),
            "capacity_session": _record(session),
            "completion": completion_record,
            "writing_stopped": True,
            "abandonment_reason": "owner abandoned completed read-only diagnostic",
        }
        return run, authority

    def _failed_equivalence_fixture(self):
        target = self.target
        source = target / "simion/analyzer.pa0"
        keeper = self.replacement / "simion/analyzer.pa0"
        config_path = target / "run_config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["inputs"].pop("analyzer_pa0")
        config_path.write_text(json.dumps(config), encoding="utf-8")
        summary_path = target / "summary.json"
        summary_path.write_text(json.dumps({"run_id": target.name, "status": "failed", "writers_stopped": True}), encoding="utf-8")
        request = target / "request.json"
        request.write_text(json.dumps({"expected_operation_ids": ["geometry"]}), encoding="utf-8")
        completion = target / "results/execution_completion.json"
        completion.parent.mkdir()
        completion.write_text(json.dumps({
            "role": "run_artifact_workflow_completion",
            "status": "failed",
            "run_id": target.name,
            "project": "p",
            "execution_request": _record(request),
            "file_roles": {str(source): "solver_native_binary"},
            "writer_completion": {
                "operations": [{"operation_id": "geometry", "observation": {
                    "exit_confirmed": True, "returncode": 0, "process_id": 123, "process_started_at_utc_ticks": 1,
                }, "resource_release_id": "host-1"}],
                "resource_releases": [{"release_id": "host-1", "completion_receipt": {"host_release": {
                    "inherited": False, "token": "fixture-token", "error": None,
                    "result": {"status": "released", "token": "fixture-token"},
                }}}],
            },
        }), encoding="utf-8")
        manifest_path = target / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.update(status="failed", run_config=_record(config_path))
        manifest["inputs"].pop("analyzer_pa0")
        manifest["inputs"]["request"] = _record(request)
        manifest["outputs"] = [_record(summary_path), _record(completion)]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        keeper_manifest_path = self.replacement / "run_manifest.json"
        keeper_manifest = json.loads(keeper_manifest_path.read_text(encoding="utf-8"))
        keeper_record = _record(keeper)
        keeper_manifest.update(role="simulation_run_manifest", products={"geometry": {
            "schema_version": 1, "kind": "geometry_artifact", "status": "complete", "metadata": {},
            "data": {"analyzer": keeper_record},
        }})
        keeper_manifest["outputs"].append(keeper_record)
        keeper_manifest_path.write_text(json.dumps(keeper_manifest), encoding="utf-8")
        reference = {"manifest": _record(keeper_manifest_path), "product_id": "geometry"}
        proof = {
            "schema_version": 1,
            "role": "failed_payload_equivalence",
            "target_run": str(target),
            "target_manifest_sha256": _sha(manifest_path),
            "completion_sha256": _sha(completion),
            "files": [{
                "target_path": "simion/analyzer.pa0",
                "keeper_reference": reference,
                "keeper_member": "analyzer",
                "keeper_path": str(keeper),
                "bytes": source.stat().st_size,
                "sha256": _sha(source),
            }],
        }
        entries = [
            {"path": target.relative_to(self.artifacts).as_posix(), "owner": "p", "class": "rebuildable_payload",
             "status": "ready", "pin": True, "bytes": 1000,
             "retention_reason": "owner sealed stopped payload; fixture"},
            {"path": self.replacement.relative_to(self.artifacts).as_posix(), "owner": "p",
             "class": "rebuildable_payload", "status": "ready", "pin": True, "bytes": 1000},
        ]
        return source, keeper, proof, entries

    def test_structured_references_resolve_target_once_and_preserve_boundaries(self) -> None:
        resolved = self.target.resolve()
        value = {"paths": [str(self.target / "simion/analyzer.pa0")] * 100,
                 "nested": ({"run": self.target.name}, ["unrelated prose", "", None])}
        with mock.patch.object(Path, "resolve", autospec=True, return_value=resolved) as resolve:
            actual = structured_target_references(value, self.target, self.target.name)
        self.assertEqual(actual, {"", "simion/analyzer.pa0"})
        resolve.assert_called_once_with(self.target)
        cases = (
            (str(self.target / "simion/analyzer.pa0").upper(), {"simion/analyzer.pa0"}),
            (f"../projects/p/runs/{self.target.name}/summary.json", {"summary.json"}),
            (str(self.target) + "-other/simion/analyzer.pa0", set()),
            (f"../runs/{self.target.name}/../../foreign.pa0", set()),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(structured_target_references(value, self.target, self.target.name), expected)

    def test_downstream_scan_rereads_documents(self) -> None:
        self.assertEqual(_downstream_references(self.artifacts, self.target, self.target.name)["active"], [])
        manifest_path = self.replacement / "run_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["status"] = "running"
        manifest["inputs"]["late_dependency"] = {"path": str(self.target / "simion/analyzer.pa0")}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        result = _downstream_references(
            self.artifacts, self.target, self.target.name, removable_paths=["simion/analyzer.pa0"],
        )
        self.assertEqual([item["path"] for item in result["active"]], ["simion/analyzer.pa0"])

    def test_selected_scope_verifies_and_receipt_tampering_fails(self) -> None:
        receipt = self.retire(["simion/analyzer.pa0"])
        self.assertTrue((self.target / "simion/accelerator.pa0").is_file())
        self.assertTrue((self.target / "simion/detector.pa#").is_file())
        self.assertEqual(verify_retirement(self.target)["status"], "PASS")
        changed = copy.deepcopy(receipt)
        changed["selected_heavy_paths"] = ["simion/detector.pa#"]
        (self.target / RECEIPT_NAME).write_text(json.dumps(changed), encoding="utf-8")
        with self.assertRaises(RetirementError):
            verify_retirement(self.target)

    def test_explicit_consumption_scope_preserves_all_negative_checks(self) -> None:
        self.retire(["simion/analyzer.pa0"])
        unconsumed = self.target / "simion/detector.pa#"
        unconsumed.write_bytes(b"changed unrelated native payload")
        with self.assertRaises(RetirementError):
            verify_retirement(self.target)
        result = verify_retirement(self.target, consumed_paths=["candidate.json"])
        self.assertEqual((result["scope"], result["consumed_paths"]), ("consumer_projection", ["candidate.json"]))
        for paths in ([], ["candidate.json"] * 2, ["../candidate.json"], ["./candidate.json"],
                      ["missing.json"], ["simion/analyzer.pa0"], ["simion\\analyzer.pa0"]):
            with self.subTest(paths=paths), self.assertRaises(RetirementError):
                verify_retirement(self.target, consumed_paths=paths)
        candidate = self.target / "candidate.json"
        candidate.write_text(candidate.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaises(RetirementError):
            verify_retirement(self.target, consumed_paths=["candidate.json"])

    def test_full_owner_projection_still_verifies_run_config(self) -> None:
        self.retire()
        self.assertEqual(verify_retirement(self.target, consumed_paths=["candidate.json"])["scope"], "consumer_projection")
        config = self.target / "run_config.json"
        config.write_text(config.read_text(encoding="utf-8") + " ", encoding="utf-8")
        with self.assertRaisesRegex(RetirementError, "run evidence identity differs"):
            verify_retirement(self.target, consumed_paths=["candidate.json"])

    def test_owner_terminal_statuses_remain_distinct(self) -> None:
        for status in ("success", "failed", "interrupted"):
            with self.subTest(status=status):
                self._run(self.target.name, "2026-01-01T00:00:00Z", status=status)
                originals = {name: (self.target / name).read_bytes()
                             for name in ("run_config.json", "summary.json", "run_manifest.json")}
                self.retire()
                self.assertEqual(verify_retirement(self.target)["target_terminal_status"], status)
                self.assertEqual(originals, {name: (self.target / name).read_bytes() for name in originals})

    def test_superseded_and_legacy_receipts_verify(self) -> None:
        self.retire(replacement=self.replacement)
        self.assertEqual(verify_retirement(self.target)["status"], "PASS")
        receipt_path = self.target / RECEIPT_NAME
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt.pop("target_terminal_status")
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        self.assertEqual(verify_retirement(self.target)["target_terminal_status"], "success")

        self._run(self.target.name, "2026-01-01T00:00:00Z")
        self._make_legacy_initialization(self.target)
        self.retire(replacement=self.replacement)
        self.assertEqual(verify_retirement(self.target)["status"], "PASS")

    def test_legacy_summary_and_replacement_negatives_remain_closed(self) -> None:
        for changes in ({"unexpected": True}, {"reason": "changed"}, {"schema_version": 2}, {"status": "running"}):
            with self.subTest(changes=changes):
                self._run(self.target.name, "2026-01-01T00:00:00Z")
                self._make_legacy_initialization(self.target)
                summary = {**LEGACY_INITIALIZATION_SUMMARY, **changes}
                (self.target / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
                self.retire(replacement=self.replacement)
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
        self._run(self.target.name, "2026-01-01T00:00:00Z")
        self._set_status(self.replacement, "failed")
        self.retire(replacement=self.replacement)
        with self.assertRaisesRegex(RetirementError, "replacement is not a complete success"):
            verify_retirement(self.target)

    def test_receipt_identity_owner_and_pending_negatives(self) -> None:
        original = self.retire()
        cases = ("pending", "wrong_role", "wrong_target", "wrong_manifest", "wrong_status", "wrong_owner", "empty_reason")
        for case in cases:
            with self.subTest(case=case):
                changed = copy.deepcopy(original)
                if case == "pending":
                    changed["lifecycle_status"] = "retirement_pending"
                elif case == "wrong_role":
                    changed["role"] = "other"
                elif case == "wrong_target":
                    changed["target_run_id"] = "other"
                elif case == "wrong_manifest":
                    changed["target_manifest"]["sha256"] = "0" * 64
                elif case == "wrong_status":
                    changed["target_terminal_status"] = "failed"
                elif case == "wrong_owner":
                    changed["owner"] = "other"
                else:
                    changed["owner_abandonment_reason"] = ""
                (self.target / RECEIPT_NAME).write_text(json.dumps(changed), encoding="utf-8")
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
        (self.target / RECEIPT_NAME).unlink()
        with self.assertRaisesRegex(RetirementError, "missing"):
            verify_retirement(self.target)

    def test_preserved_missing_changed_and_retired_reappearance_fail(self) -> None:
        self.retire(["simion/analyzer.pa0"])
        receipt_path = self.target / RECEIPT_NAME
        original = receipt_path.read_bytes()
        for case in ("missing", "changed", "size", "reappeared"):
            with self.subTest(case=case):
                receipt_path.write_bytes(original)
                candidate = self.target / "candidate.json"
                bytes_before = candidate.read_bytes()
                if case == "missing":
                    candidate.unlink()
                elif case == "changed":
                    candidate.write_bytes(b"X" + bytes_before[1:])
                elif case == "size":
                    candidate.write_bytes(bytes_before + b" ")
                else:
                    (self.target / "simion/analyzer.pa0").write_bytes(b"native")
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
                if case == "missing":
                    candidate.write_bytes(bytes_before)
                elif case in {"changed", "size"}:
                    candidate.write_bytes(bytes_before)
                elif case == "reappeared":
                    (self.target / "simion/analyzer.pa0").unlink()

    def test_multiple_batches_verify_chain_and_reject_drift(self) -> None:
        self.retire(["simion/analyzer.pa0"])
        first_path = self.target / RECEIPT_NAME
        first = first_path.read_bytes()
        self.append_retirement(["simion/accelerator.pa0"])
        result = verify_retirement(self.target)
        self.assertEqual((result["retirement_batches"], result["removed_bytes"]), (2, 12))
        self.assertEqual(first_path.read_bytes(), first)
        second_path = self.target / "solver_review_retirement_receipt_0002.json"
        second = second_path.read_bytes()
        for case in ("previous", "binding", "inventory", "partition"):
            with self.subTest(case=case):
                first_path.write_bytes(first)
                second_path.write_bytes(second)
                if case == "previous":
                    first_path.write_bytes(first + b"\n")
                else:
                    changed = json.loads(second)
                    if case == "binding":
                        changed["retirement_batch"]["previous_receipt"]["sha256"] = "0" * 64
                    elif case == "inventory":
                        changed["original_file_inventory"] = changed["original_file_inventory"][:-1]
                    else:
                        changed["removed_bytes"] += 1
                    second_path.write_text(json.dumps(changed), encoding="utf-8")
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
        second_path.unlink()
        with self.assertRaises(RetirementError):
            verify_retirement(self.target)

    def test_prepared_gui_selected_owner_and_supersession_verify(self) -> None:
        self._gui_with_surface()
        selected = ["simion/processor.pa#", "simion/processor.pa0"]
        retained = ["simion/processor.pa1", "simion/processor.pa2", "simion/processor.pa-surf",
                    "simion/processor.iob", "simion/processor.gem", "summary.json", "run_manifest.json", "run_config.json"]
        before = {name: (self.target / name).read_bytes() for name in retained}
        self.retire(selected, prepared_gui=True)
        self.assertEqual(verify_retirement(self.target)["target_terminal_status"], "checkpoint")
        self.assertEqual(before, {name: (self.target / name).read_bytes() for name in retained})

        self._run(self.target.name, "2026-01-01T00:00:00Z")
        self._prepared_gui(self.target)
        self._prepared_gui(self.replacement)
        self.retire(replacement=self.replacement, prepared_gui=True)
        self.assertEqual(verify_retirement(self.target)["status"], "PASS")
        self.assertTrue((self.replacement / "simion/processor.pa0").exists())

    def test_prepared_gui_flown_summary_and_replacement_drift_fail(self) -> None:
        for changes in ({"gui_fly_completed": True}, {"status": "prepared"}, {"trajectory_equivalence_verified": True}):
            with self.subTest(changes=changes):
                self._run(self.target.name, "2026-01-01T00:00:00Z")
                self._prepared_gui(self.target, **changes)
                self.retire(prepared_gui=True)
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
        self._run(self.target.name, "2026-01-01T00:00:00Z")
        self._prepared_gui(self.target)
        self._prepared_gui(self.replacement)
        self.retire(replacement=self.replacement, prepared_gui=True)
        (self.replacement / "simion/processor.pa0").write_bytes(b"changed")
        with self.assertRaises(RetirementError):
            verify_retirement(self.target)

    def test_stopped_runtime_verifies_without_hashing_removed_pa(self) -> None:
        checkpoint = self._checkpoint_runtime()
        originals = {name: (self.target / name).read_bytes() for name in (
            "run_config.json", "summary.json", "run_manifest.json", "results/runtime_checkpoint.json")}
        from msplatform.execution.solver_review_retirement import file_sha256

        def small_only(path: Path) -> str:
            self.assertFalse(path.suffix.lower().startswith(".pa"))
            return file_sha256(path)

        with mock.patch("msplatform.execution.solver_review_retirement.file_sha256", side_effect=small_only):
            self.retire(runtime_checkpoint=checkpoint)
            self.assertEqual(verify_retirement(self.target)["status"], "PASS")
        self.assertEqual(originals, {name: (self.target / name).read_bytes() for name in originals})

    def test_stopped_runtime_scope_and_checkpoint_drift_fail(self) -> None:
        checkpoint = self._checkpoint_runtime()
        self.retire(runtime_checkpoint=checkpoint)
        receipt_path = self.target / RECEIPT_NAME
        original = receipt_path.read_bytes()
        for case in ("scope", "checkpoint", "member", "reappeared"):
            with self.subTest(case=case):
                receipt_path.write_bytes(original)
                if case == "scope":
                    changed = json.loads(original)
                    changed["stopped_checkpoint_runtime"]["checkpoint"]["sha256"] = "0" * 64
                    receipt_path.write_text(json.dumps(changed), encoding="utf-8")
                elif case == "checkpoint":
                    checkpoint.write_text("{}", encoding="utf-8")
                elif case == "member":
                    receipt_path.write_bytes(original)
                    (self.target / "results/runtime_checkpoint.json").write_text(
                        checkpoint.read_text(encoding="utf-8").replace("analyzer.pa2", "other.pa2"), encoding="utf-8")
                else:
                    (self.target / "runtime/native_family/analyzer.pa0").write_bytes(b"returned")
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target)
                if case == "reappeared":
                    (self.target / "runtime/native_family/analyzer.pa0").unlink()

    def test_stopped_consumer_verifies_and_drift_or_lease_fails(self) -> None:
        checkpoint = self._checkpoint_runtime()
        consumer = self._stopped_consumer(checkpoint)
        before = {path.name: path.read_bytes() for path in consumer.iterdir()}
        self.retire(runtime_checkpoint=checkpoint, stopped_consumers=[consumer])
        self.assertEqual(verify_retirement(self.target)["target_terminal_status"], "checkpoint")
        self.assertEqual(before, {path.name: path.read_bytes() for path in consumer.iterdir()})
        manifest = consumer / "run_manifest.json"
        original = manifest.read_bytes()
        manifest.write_bytes(original + b" ")
        with self.assertRaisesRegex(RetirementError, "evidence changed"):
            verify_retirement(self.target)
        manifest.write_bytes(original)
        create_capacity_protection_lease(
            self.artifacts, lease_id="stopped-consumer-reader", owner="test", ttl_seconds=3600,
            protected_paths=[consumer],
        )
        with self.assertRaisesRegex(RetirementError, "active protection lease"):
            verify_retirement(self.target)

    def test_failed_equivalence_verifies_keeper_and_rejects_drift(self) -> None:
        source, keeper, proof, entries = self._failed_equivalence_fixture()
        self.retire(["simion/analyzer.pa0"], failed_equivalence=proof)
        self.assertFalse(source.exists())
        with mock.patch("msplatform.execution.capacity_ledger.load_capacity_ledger", return_value={"objects": entries}):
            self.assertEqual(verify_retirement(self.target)["status"], "PASS")
            keeper.write_bytes(b"tamper")
            with self.assertRaises((AssertionError, ValueError, OSError)):
                verify_retirement(self.target)
        keeper.write_bytes(b"native")
        receipt_path = self.target / RECEIPT_NAME
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        receipt["failed_payload_equivalence"]["files"][0]["sha256"] = "0" * 64
        receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
        with mock.patch("msplatform.execution.capacity_ledger.load_capacity_ledger", return_value={"objects": entries}):
            with self.assertRaises((RetirementError, ValueError)):
                verify_retirement(self.target)

    def test_closed_diagnostic_receipt_verifies_and_rechecks_evidence(self) -> None:
        source, _, proof = self._real_failed_equivalence_fixture()
        first, first_authority = self._closed_diagnostic_fixture("1", with_completion=False)
        second, second_authority = self._closed_diagnostic_fixture("2", with_completion=True)
        originals = [(run / "run_manifest.json").read_bytes() for run in (first, second)]
        self.retire(
            ["simion/analyzer.pa0"],
            failed_equivalence=proof,
            closed_consumers={first: first_authority, second: second_authority},
        )
        self.assertFalse(source.exists())
        self.assertEqual(verify_retirement(self.target)["status"], "PASS")
        self.assertEqual(originals, [(run / "run_manifest.json").read_bytes() for run in (first, second)])

        usage_path = Path(first_authority["usage"]["path"])
        original_usage = usage_path.read_bytes()
        usage_path.write_bytes(original_usage + b" ")
        with self.assertRaisesRegex(RetirementError, "closed consumer evidence differs"):
            verify_retirement(self.target)
        usage_path.write_bytes(original_usage)
        create_capacity_protection_lease(
            self.artifacts, lease_id="closed-diagnostic-reader", owner="test",
            ttl_seconds=3600, protected_paths=[first],
        )
        with self.assertRaisesRegex(RetirementError, "active protection lease"):
            verify_retirement(self.target)

    def test_nested_and_external_manifest_records_verify_in_projection(self) -> None:
        child = self._nested_window()
        original = (child / "run_manifest.json").read_bytes()
        self.retire()
        self.assertEqual(verify_retirement(self.target, consumed_paths=["candidate.json"])["status"], "PASS")
        self.assertEqual((child / "run_manifest.json").read_bytes(), original)
        with (child / "run_manifest.json").open("a", encoding="utf-8") as stream:
            stream.write(" ")
        with self.assertRaises(RetirementError):
            verify_retirement(self.target, consumed_paths=[
                "candidate.json", "windows/window-001/run_manifest.json",
            ])

        self._run(self.target.name, "2026-01-01T00:00:00Z")
        outside = self._bind_external_input_manifest()
        before = outside.read_bytes()
        self.retire()
        self.assertEqual(verify_retirement(self.target, consumed_paths=["candidate.json"])["status"], "PASS")
        self.assertEqual(outside.read_bytes(), before)

        self._run(self.target.name, "2026-01-01T00:00:00Z")
        frozen = self._bind_external_input_manifest(frozen=True)
        original = frozen.read_bytes()
        self.retire()
        self.assertEqual(verify_retirement(self.target, consumed_paths=["candidate.json"])["status"], "PASS")
        self.assertEqual(frozen.read_bytes(), original)

    def test_external_manifest_cannot_authorize_child_output(self) -> None:
        for frozen in (False, True):
            with self.subTest(frozen=frozen):
                self._run(self.target.name, "2026-01-01T00:00:00Z")
                self._bind_external_input_manifest(frozen=frozen)
                manifest_path = self.target / "run_manifest.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                manifest["outputs"].append(dict(manifest["inputs"]["upstream_manifest"]))
                manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
                self.retire()
                with self.assertRaises(RetirementError):
                    verify_retirement(self.target, consumed_paths=["candidate.json"])

    def test_configured_file_record_validation_survives_retirement(self) -> None:
        configured = file_record(self.target / "candidate.json")
        configured["sha256"] = configured["sha256"].lower()
        self._add_config_inputs(self.target, {"frozen_record": configured})
        self.retire()
        self.assertEqual(verify_retirement(self.target, consumed_paths=["candidate.json"])["status"], "PASS")
        invalid = [
            {key: value for key, value in configured.items() if key != "bytes"},
            {**configured, "exists": False}, {**configured, "bytes": True}, {**configured, "bytes": -1},
            {**configured, "sha256": "x" * 64}, {**configured, "path": 1},
            {**configured, "source_path": {"unbound": "hidden.json"}},
            {**configured, "extra_dependency": "unbound.json"},
        ]
        for value in invalid:
            with self.subTest(value=value):
                self._run(self.target.name, "2026-01-01T00:00:00Z")
                self._add_config_inputs(self.target, {"frozen_record": value})
                self.retire()
                with self.assertRaisesRegex(RetirementError, "file record has an invalid shape"):
                    verify_retirement(self.target, consumed_paths=["candidate.json"])

    def test_unbound_configured_input_collection_fails_in_projection(self) -> None:
        self._add_config_inputs(self.target, {"grouped_inputs": [str(self.target / "unrecorded-input.json")]})
        self.retire()
        with self.assertRaisesRegex(RetirementError, "input collection"):
            verify_retirement(self.target, consumed_paths=["candidate.json"])

    def test_read_only_cli_verifies_and_rejects_old_actions(self) -> None:
        self.retire()
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--verify", str(self.target)]), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "PASS")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual(main(["--verify", str(self.replacement)]), 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "FAIL")
        for option in ("--apply", "--target-run", "--repair-preserved-file", "--artifact-root"):
            with self.subTest(option=option), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                main([option, "x"])

    def test_mutating_surface_and_wrapper_are_absent(self) -> None:
        from msplatform.execution import solver_review_retirement as module

        for name in ("plan_retirement", "apply_retirement", "repair_preserved_native_file", "_apply_retirement_locked"):
            self.assertFalse(hasattr(module, name), name)
        wrapper = Path(module.__file__).parent / "resources/invoke_solver_review_retirement.ps1"
        self.assertFalse(wrapper.exists())


def write_historical_retirement(run: Path, artifact_root: Path, **options) -> dict:
    fixture = SolverReviewRetirementTest()
    fixture.target = run
    fixture.artifacts = artifact_root
    return fixture.retire(**options)


def append_historical_retirement(run: Path, artifact_root: Path, selected: list[str]) -> dict:
    fixture = SolverReviewRetirementTest()
    fixture.target = run
    fixture.artifacts = artifact_root
    return fixture.append_retirement(selected)


if __name__ == "__main__":
    unittest.main()
