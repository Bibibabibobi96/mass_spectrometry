"""Shared physical voltage source parsing retains the original lookup contract."""
import unittest
from msplatform.contracts.electrode_sources import physical_voltage_value, require_grounded_potential


class ElectrodeSourceTests(unittest.TestCase):
    def test_escaped_keys_lists_and_finite_values(self):
        source = {'a/b': {'~key': [3, -2.5]}}
        self.assertEqual(physical_voltage_value(source, '/a~1b/~0key/0'), 3.0)
        self.assertEqual(physical_voltage_value(source, '/a~1b/~0key/1'), -2.5)

    def test_missing_and_nonfinite_or_boolean_values_fail(self):
        for pointer in ('/missing', '/items/2', '/items/-1'):
            with self.subTest(pointer=pointer), self.assertRaisesRegex(ValueError, 'voltage source is missing'):
                physical_voltage_value({'items': [1]}, pointer)
        for value in (True, False, float('nan'), float('inf'), float('-inf'), '1'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'voltage source is not finite'):
                physical_voltage_value({'v': value}, '/v')
    def test_voltage_contract_rejects_every_nonzero_or_nonfinite_value(self) -> None:
        for value in (0, 0.0, -0.0):
            with self.subTest(value=value):
                result = require_grounded_potential(value, "shield")
                self.assertIs(type(result), float)
                self.assertEqual(result, 0.0)
        for value in (3.0, -1e-15, float("nan"), float("inf"), False, True, "0", None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, r"^shield must be exactly 0 V \(grounded\)$"):
                    require_grounded_potential(value, "shield")
