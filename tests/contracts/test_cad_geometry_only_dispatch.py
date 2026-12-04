"""STEP requests must dispatch without legacy authoring or vendor modules."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

import msplatform


class GeometryOnlyCadDispatchTests(TestCase):
    def test_public_step_branch_does_not_load_simulation_or_authoring(self):
        code = """
import importlib.abc, sys
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
class Guard(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        forbidden = (
            'msplatform.research', 'msplatform.presets', 'msplatform.examples',
            'msplatform.inputs.tracing_author', 'msplatform.workflows',
            'msplatform.adapters.comsol', 'msplatform.adapters.simion',
            'msplatform.adapters.solidworks',
        )
        if any(name == root or name.startswith(root + '.') for root in forbidden):
            raise AssertionError('CAD imported an out-of-scope module: ' + name)
sys.meta_path.insert(0, Guard())
from msplatform.compute.api import calculate
from msplatform.compute.cad import CadExportRequest, CadInspectionRequest
for method, request in (
    ('run_cad_export', CadExportRequest(None, 'step', {})),
    ('inspect_cad', CadInspectionRequest({}, {})),
):
    with patch('msplatform.compute.cad.' + method, return_value='called') as dispatch:
        assert calculate(request) == 'called'
        dispatch.assert_called_once_with(request)
"""
        with TemporaryDirectory() as outside:
            result = subprocess.run(
                [sys.executable, "-I", "-c", code, str(Path(msplatform.__file__).resolve().parents[1])],
                cwd=outside, capture_output=True, text=True, timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
