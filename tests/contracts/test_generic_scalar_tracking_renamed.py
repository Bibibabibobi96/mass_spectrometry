"""Reverse-lexical registered providers through the public sampled tracking owner."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.owner import standalone_native_store
from msplatform.storage import ArtifactStore
from tests.contracts import test_generic_scalar_tracking_managed as managed
from tests.contracts.test_support import generic_scalar_renamed as renamed


class RenamedSampledTrackingTests(unittest.TestCase):
    def test_renamed_reordered_tracking(self):
        case = managed.GenericScalarTrackingManagedTests(methodName="runTest")
        self.addCleanup(case.doCleanups)
        with tempfile.TemporaryDirectory(prefix="renamed-scalar-store-") as directory:
            store = ArtifactStore(Path(directory) / "store")
            with patch("msplatform.storage.ArtifactStore", return_value=store), \
                    patch.object(managed.fixture, "GenericScalarTests", renamed.GenericScalarTests), \
                    standalone_native_store(store, task_key="renamed-scalar-tracking", budget=2 * 1024**3):
                case.test_public_sampled_tracking()
