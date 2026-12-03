"""Retired RF author selectors cannot parse or start new work."""
from pathlib import Path
import importlib.util
import subprocess
import sys
import tempfile
import unittest

from msplatform.inputs import rf_runtime

REPO=Path(__file__).resolve().parents[4]

class RetiredRFSelectionTests(unittest.TestCase):
    def test_removed_python_author_surface_has_no_execution_alias(self):
        for name in ('resolve_campaign_path','resolve_campaign_experiment','resolve_runtime_selection',
                     'semantic_diff_campaign_experiments','_compile_applied_design_request','_resolve_execution_profile'):
            self.assertFalse(hasattr(rf_runtime,name),name)
        self.assertIsNone(importlib.util.find_spec('msplatform.results.rf_campaign_status'))
        with self.assertRaises(TypeError):
            rf_runtime.resolve_runtime_profile(REPO,'rf_multipole_ion_optics','quadrupole_no_acceleration_full_length',campaign_path=Path('old.json'),experiment_id='old')

    def test_old_cli_and_raw_author_files_are_not_current_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);original=root/'original.json';original.write_bytes(b'{"frozen":true}')
            for args in (['rf-campaign','--campaign',str(original)],
                         ['rf-finite-transport','--request',str(original),'--campaign',str(original)]):
                result=subprocess.run([sys.executable,'-I','-B','-m','msplatform.cli',*args],cwd=root,capture_output=True,text=True,timeout=20)
                self.assertEqual(result.returncode,2,result.stdout+result.stderr)
                self.assertEqual(original.read_bytes(),b'{"frozen":true}')
        for relative in ('src/msplatform/components/rf_multipole/config/campaigns',
                         'src/msplatform/components/rf_multipole/config/contracts/analysis_capabilities.json',
                         'src/msplatform/contracts/schemas/multipole_transport_experiment_campaign.schema.json'):
            self.assertFalse((REPO/relative).exists(),relative)
