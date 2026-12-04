"""An absent legacy subtree must not mask a broken surviving package."""

import unittest
from unittest.mock import patch

from tests.test_support.retirement import module_is_retired


class RetirementAssertionTests(unittest.TestCase):
    def test_absent_leaf_and_absent_parent(self):
        self.assertTrue(module_is_retired("json._retired_package_probe"))
        self.assertTrue(module_is_retired("json._retired_package_probe.child"))

    def test_present_module_cannot_be_reported_retired(self):
        self.assertFalse(module_is_retired("json.decoder"))

    def test_unrelated_dependencies_and_missing_top_level_package_propagate(self):
        target = "msplatform.workflows.former_entry"
        for missing in ("msplatform", "dependency", "msplatform.workflows_extra", None):
            with self.subTest(missing=missing):
                error = ModuleNotFoundError("probe import failed", name=missing)
                with patch("tests.test_support.retirement.find_spec", side_effect=error):
                    with self.assertRaises(ModuleNotFoundError) as error_context:
                        module_is_retired(target)
                    self.assertIs(error_context.exception, error)


if __name__ == "__main__":
    unittest.main()