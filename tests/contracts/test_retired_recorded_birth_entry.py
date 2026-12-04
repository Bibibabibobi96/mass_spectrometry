"""The retired single-reflection flight producer cannot be imported."""
import importlib
import unittest


class RetiredRecordedBirthEntryTests(unittest.TestCase):
    def test_old_producer_package_is_not_importable(self):
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module("msplatform.workflows.single_reflection_flight")
