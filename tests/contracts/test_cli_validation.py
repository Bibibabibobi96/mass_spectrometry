"""The public validator uses the selected Store without creating an execution."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.cli import main
from msplatform.storage import ArtifactStore


class CliValidationTests(unittest.TestCase):
    def test_native_validation_passes_explicit_store_without_starting_run(self):
        recipe = Path(__file__).resolve().parents[2] / "src/msplatform/examples/oa_split_tof_native_small_v1.json"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "selected-store"
            ArtifactStore(root)

            def admission(resolved, *, context, artifact_store, check_host):
                self.assertIs(check_host, False)
                self.assertEqual(resolved["schema_version"], 4)
                self.assertIsNone(context)
                self.assertIsInstance(artifact_store, ArtifactStore)
                self.assertEqual(artifact_store.root, root.resolve())
                return {"native_verified": False}

            output = io.StringIO()
            with patch("msplatform.applications.native_tracing.preflight_native", admission), redirect_stdout(output):
                self.assertEqual(main(["validate", str(recipe), "--artifact-root", str(root)]), 0)
            self.assertFalse(json.loads(output.getvalue())["capabilities"]["native_verified"])
            self.assertEqual(list((root / "work").iterdir()), [])
            self.assertEqual(list((root / "runs").iterdir()), [])

    def test_results_inspect_does_not_initialize_store(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            missing = base / "missing" / "store"
            empty = base / "empty"
            empty.mkdir()
            for root in (missing, empty):
                with self.subTest(root=root):
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors:
                        with self.assertRaises(SystemExit) as result:
                            main(["results", "inspect", "1" * 32, "--artifact-root", str(root)])
                    self.assertEqual(result.exception.code, 2)
                    self.assertIn("requires an existing ArtifactStore", errors.getvalue())
            self.assertFalse(missing.parent.exists())
            self.assertEqual(list(empty.iterdir()), [])
