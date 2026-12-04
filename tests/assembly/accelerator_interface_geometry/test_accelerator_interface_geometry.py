"""Current canonical scope and exact historical IP–MR bytes, without old authoring."""
from tests.test_support.retirement import module_is_retired
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.assembly.model import Assembly
from msplatform.assembly.resolve_assembly import derive_assembly_scope
from tests.test_support.ip_mr_seed_capture import CAPTURE, load_capture


class AcceleratorGeometryTests(unittest.TestCase):
    def test_three_component_parent_preserves_explicit_downstream_scope(self):
        from tests.contracts.test_support.ip_mr_sampled_field_fixture import _fixture_geometry
        assembly, compiled, _ = _fixture_geometry()
        full = assembly.composition_plan
        self.assertEqual(set(full['scope']['instance_ids']), {'multipole', 'ion_processor', 'mrtof'})
        local = derive_assembly_scope(full, local_scope=dict(
            instance_ids=['ion_processor','mrtof'],research_scope='downstream joint field',
            boundary_assumptions='upstream metal excluded from this numerical domain'))
        self.assertEqual(set(local['scope']['instance_ids']), {'ion_processor','mrtof'})
        self.assertEqual(local['composition'],full['composition'])
        self.assertEqual(compiled.frontend_geometry['composition_plan'],full)

    def test_current_provider_interface_drift_refuses_before_native_projection(self):
        from tests.contracts.test_support.ip_mr_sampled_field_fixture import _fixture_geometry
        assembly, _, _ = _fixture_geometry()
        for kind in ('guide_port','electrode_group'):
            forged = copy.deepcopy(assembly)
            interface = forged._components['ion_processor']._assembly_interface
            if kind == 'guide_port':
                interface['ports']['guide_inlet']['center_mm'][0] += 1.
            else:
                interface['component_electrodes'][0]['electrode_group_id'] = 'foreign'
            with self.subTest(kind=kind), patch('msplatform.adapters.simion.ip_geometry.render_projection_electrodes',side_effect=AssertionError('no native writer')):
                with self.assertRaises(ValueError):
                    Assembly(forged.composition_plan,forged.components)

    def test_exact_capture_retains_original_software_gem_vectors_without_author(self):
        witness, files = load_capture()
        self.assertEqual(witness['source_sha256'],'9A3F65DC4FD25F7074437E142CEC999D7CA5B5C1275BD646BD982BD1EF90F857')
        expected = {'parent/assembly.gem':'b15310d8960c9e288d848315917a07e5414114234020cff9d0a8ede23554a691',
            'collision.gem':'52bbd4a4985878a29777182aa599c22577d342d5f5bc01d75e5dfdc0bd9e45d9',
            'ion_processor_seed/processor.gem':'f96a5284b324f84d66f536b99cdb03cb1ea726e45ef8ddf8502c208bb8889a9a'}
        for name, digest in expected.items():
            self.assertEqual(hashlib.sha256(files['output/'+name]).hexdigest(),digest)
        report=json.loads(files['output/assembly_preparation.json'])
        self.assertEqual(report['status'],'prepared_unvalidated_seed')
        self.assertFalse(report['solver_executed'])
        self.assertFalse(report['joint_simulation_executed'])
        self.assertTrue(module_is_retired('msplatform.backends.simion.ip_mr_geometry'))

    def test_exact_capture_cold_decodes_without_repository_or_old_generator(self):
        from tests.test_support import ip_mr_seed_capture
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            helper=root/'capture_reader.py';capture=root/'capture.json'
            shutil.copyfile(ip_mr_seed_capture.__file__,helper)
            shutil.copyfile(CAPTURE,capture)
            program="""import hashlib,json,runpy,sys
reader=runpy.run_path(sys.argv[1])
witness,files=reader['load_capture'](sys.argv[2])
print(json.dumps(dict(role=witness['role'],gem_sha256=hashlib.sha256(files['output/parent/assembly.gem']).hexdigest())))
"""
            command=[sys.executable,'-I','-B','-c',program,str(helper),str(capture)]
            completed=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=30)
            self.assertEqual(completed.returncode,0,completed.stderr)
            self.assertEqual(json.loads(completed.stdout)['gem_sha256'],'b15310d8960c9e288d848315917a07e5414114234020cff9d0a8ede23554a691')
            capture.write_bytes(capture.read_bytes()+b' ')
            refused=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=30)
            self.assertNotEqual(refused.returncode,0)
            self.assertIn('captured witness bytes differ',refused.stderr)


if __name__ == '__main__':
    unittest.main()
