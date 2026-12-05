"""Real owner field witness with reverse-lexical registered Assembly identities."""
import unittest
from unittest.mock import patch
from tests.contracts import test_generic_scalar_managed as managed
from tests.contracts import test_generic_scalar_binding as binding

def _renamed_fixture(*args, _case_type=binding.GenericScalarTests, **kwargs):
    case = _case_type(*args, **kwargs)
    case.renamed = True
    return case


class RenamedNeutralManagedTests(unittest.TestCase):
    def test_renamed_reordered_public_field(self):
        case=managed.GenericScalarManagedTests(methodName="runTest")
        self.addCleanup(case.doCleanups)
        with patch.object(managed.fixture,"GenericScalarTests",_renamed_fixture):
            case.test_public_model_then_public_scalar_admission()
