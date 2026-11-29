"""Real lease CRUD on two roots; metadata only, no solver or payload scan."""

from msplatform.backends.simion.native_completion import retention_api as _manifest_retention_api
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.execution.retention import file_record
from msplatform.execution.run_capacity_lifecycle import resolve_consumed_run_capacity_owner

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(sys.platform == "win32" and shutil.which("pwsh"), "Windows shared reader required")
class CrossRootProtectionTests(unittest.TestCase):
    def source(self, root):
        root.mkdir()
        initialize_capacity_ledger(root, objects=[])
        run = root / "projects/fixture/runs/20261030_010000__test__python__source"
        run.mkdir(parents=True)
        config = run / "run_config.json"
        config.write_text(json.dumps(dict(schema_version=1, run_id=run.name, project="fixture", mode="software",
            inputs={}, capacity_ledger_lifecycle=dict(schema_version=1, enabled=True,
                artifact_root=str(root), light_evidence_budget_bytes=1024))), encoding="utf-8")
        manifest = run / "run_manifest.json"
        manifest.write_text(json.dumps(build_run_manifest(config, "success", retention_api=_manifest_retention_api)), encoding="utf-8")
        return run, dict(manifest_record=file_record(manifest), protected_paths=[str(run)], protected_cache_keys=[])

    def test_source_owner_uses_bound_metadata_and_rejects_incomplete_or_conflicting_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source_root, target = base / "source", base / "target"
            run, reference = self.source(source_root)
            target.mkdir()
            manifest = run / "run_manifest.json"
            config_path = run / "run_config.json"
            with patch.dict("os.environ", {"MASS_SPECTROMETRY_ARTIFACT_ROOT": str(target)}), \
                    patch("msplatform.execution.run_capacity_lifecycle._inventory", side_effect=AssertionError("must not scan source payload")):
                self.assertEqual(resolve_consumed_run_capacity_owner(reference["manifest_record"]),
                                 dict(artifact_root=str(source_root.resolve()), run_directory=str(run.resolve())))
            journal = run / ".run_terminal_publication.json"
            journal.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "publication is incomplete"):
                resolve_consumed_run_capacity_owner(reference["manifest_record"])
            journal.unlink()
            manifest.write_bytes(manifest.read_bytes() + b"\n")
            with self.assertRaisesRegex(AssertionError, "byte count changed"):
                resolve_consumed_run_capacity_owner(reference["manifest_record"])
            config = json.loads(config_path.read_text())
            config["paths"] = dict(artifact_root=str(target))
            config_path.write_text(json.dumps(config), encoding="utf-8")
            manifest.write_text(json.dumps(build_run_manifest(config_path, "success", retention_api=_manifest_retention_api)), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "path context and capacity owner differ"):
                resolve_consumed_run_capacity_owner(file_record(manifest))
            config.pop("paths")
            config.pop("capacity_ledger_lifecycle")
            config_path.write_text(json.dumps(config), encoding="utf-8")
            manifest.write_text(json.dumps(build_run_manifest(config_path, "success", retention_api=_manifest_retention_api)), encoding="utf-8")
            legacy = file_record(manifest)
            self.assertEqual(resolve_consumed_run_capacity_owner(legacy, consumer_artifact_root=source_root)["artifact_root"], str(source_root.resolve()))
            with self.assertRaisesRegex(ValueError, "cross-root source has no frozen capacity owner"):
                resolve_consumed_run_capacity_owner(legacy, consumer_artifact_root=target)
