"""Sealed old/current trajectory products, without native tools or byte migration."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.terminal_publication import publish_terminal_state
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.trajectory_product import read_trajectory_product, trajectory_particle_tracer


class TrajectoryProductTests(unittest.TestCase):
    def sealed(self, root, *, version, metadata, kind="trajectory_result"):
        data = root / "events.csv"
        data.write_bytes(b"particle_id,time_us\n7,10\n42,12\n")
        record = file_record(data)
        manifest = dict(schema_version=2, role="simulation_run_manifest", status="success",
            inputs={}, outputs=[record], products={"flight": dict(schema_version=version,
                kind=kind, status="complete", metadata=metadata, data={"observations": record})})
        publish_terminal_state(root, {"status": "success"}, manifest)
        return dict(manifest=file_record(root / "run_manifest.json"), product_id="flight")

    def test_exact_sealed_v1_and_v2_read_without_rewriting_original_bytes(self):
        for version in (1, 2):
            for tracer in ("comsol", "simion"):
                with self.subTest(version=version, tracer=tracer), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    key = "backend" if version == 1 else "particle_tracer"
                    metadata = {key: tracer, "scientific_qualification": "not_granted"}
                    reference = self.sealed(root, version=version, metadata=metadata)
                    original = {path: path.read_bytes() for path in root.iterdir() if path.is_file()}
                    with patch("subprocess.Popen", side_effect=AssertionError("native process")):
                        source = read_trajectory_product(reference)
                        self.assertEqual(source.product_schema_version, version)
                        self.assertEqual(source.metadata, metadata)
                        self.assertEqual(trajectory_particle_tracer(source), tracer)
                        self.assertEqual(read_trajectory_product(source).metadata, metadata)
                    for path, payload in original.items():
                        self.assertEqual(path.read_bytes(), payload)

    def test_mixed_renamed_missing_and_unknown_versions_have_no_fallback(self):
        cases = ((1, {"particle_tracer": "simion"}),
                 (1, {"backend": "simion", "particle_tracer": "simion"}),
                 (2, {"backend": "simion"}),
                 (2, {"backend": "simion", "particle_tracer": "simion"}),
                 (2, {}), (2, {"particle_tracer": "unknown"}),
                 (3, {"particle_tracer": "simion"}), (True, {"backend": "simion"}))
        for version, metadata in cases:
            with self.subTest(version=version, metadata=metadata), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                reference = self.sealed(root, version=version, metadata=metadata)
                original = (root / "run_manifest.json").read_bytes()
                with self.assertRaises(ValueError):
                    read_trajectory_product(reference)
                self.assertEqual((root / "run_manifest.json").read_bytes(), original)
        with tempfile.TemporaryDirectory() as directory:
            reference = self.sealed(Path(directory), version=2,
                metadata={"particle_tracer": "simion"}, kind="field_bundle")
            with self.assertRaisesRegex(ValueError, "unknown-version"):
                open_artifact(reference, expected_kind="field_bundle")

    def test_opened_version_is_authenticated_and_manifest_or_data_tamper_refuses(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = self.sealed(root, version=2, metadata={"particle_tracer": "simion"})
            source = read_trajectory_product(reference)
            with self.assertRaises(AttributeError):
                source.product_schema_version = 1
            manifest_bytes = (root / "run_manifest.json").read_bytes()
            document = json.loads(manifest_bytes)
            document["products"]["flight"]["schema_version"] = 1
            (root / "run_manifest.json").write_text(json.dumps(document), encoding="utf8")
            with self.assertRaises(AssertionError):
                read_trajectory_product(source)
            (root / "run_manifest.json").write_bytes(manifest_bytes)
            (root / "events.csv").write_bytes(b"changed")
            with self.assertRaises(AssertionError):
                read_trajectory_product(source).data_path("observations")

    def test_verified_role_check_rechecks_manifest_without_rehashing_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reference = self.sealed(root, version=2, metadata={"particle_tracer": "simion"})
            source = read_trajectory_product(reference)
            from msplatform.io.manifest_records import verify_record as actual_verify
            checked = []
            def verify(label, record, **kwargs):
                checked.append(Path(record["path"]))
                self.assertEqual(Path(record["path"]), root / "run_manifest.json")
                return actual_verify(label, record, **kwargs)
            with patch("msplatform.results.artifacts.verify_record", side_effect=verify):
                self.assertIs(read_trajectory_product(source), source)
            self.assertEqual(checked, [root / "run_manifest.json"])
