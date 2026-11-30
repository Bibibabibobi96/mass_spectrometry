"""Reverse-lexical registered providers through the public sampled tracking owner."""
import unittest
from unittest.mock import patch

from tests.contracts import test_generic_scalar_tracing_managed as managed
from tests.contracts.test_support import generic_scalar_renamed as renamed


class RenamedSampledTracingTests(unittest.TestCase):
    def test_renamed_reordered_tracing(self):
        case = managed.GenericScalarTracingManagedTests(methodName="runTest")
        self.addCleanup(case.doCleanups)
        with patch.object(managed.fixture, "GenericScalarTests", renamed.GenericScalarTests):
            case.test_public_sampled_tracing()
