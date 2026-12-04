"""Application admission precedes SIMION geometry translation."""
import ast
import copy
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.applications.capability_planning import compile_admitted_simion_geometry
from msplatform.contracts.machine_contracts import ContractError
from msplatform import assembly, components, examples
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts

def current_design():
    case = examples.load_example_document("rf_split_oatof_native_small_v1")
    parts = {name: components.resolve_component(request) for name, request in case["component_requests"].items()}
    return assembly.assemble(case["composition"], parts), case["numerics"]["geometry"]


class SimionGeometryAdmissionTests(unittest.TestCase):
    def test_translation_keeps_accepted_snapshot_and_gem(self):
        from msplatform.adapters.simion.geometry_compiler import compile_assembly_geometry
        design, numerics = current_design()
        facts = admit_split_geometry_facts(design)
        before = copy.deepcopy((design.composition_plan, design.components_resolved, numerics))
        expected = compile_assembly_geometry(design, numerics=numerics, split_facts=facts)
        actual = compile_admitted_simion_geometry(design, numerics=numerics, split_facts=facts)
        self.assertEqual(actual, expected)
        self.assertEqual((design.composition_plan, design.components_resolved, numerics), before)

    def test_wrong_type_and_historical_plan_rejected_before_adapter(self):
        from msplatform.assembly.model import Assembly
        with patch('msplatform.adapters.simion.geometry_compiler.compile_assembly_geometry') as compile_native:
            with self.assertRaisesRegex(ContractError, 'explicitly assembled design'):
                compile_admitted_simion_geometry({}, numerics={})
            design, _ = current_design()
            old = design.composition_plan
            name = old['scope']['instance_ids'][0]
            old['components'][name]['component_id'] = 'single_reflection_oa_tof_mass_analyzer'
            with patch.object(Assembly, 'composition_plan', new_callable=unittest.mock.PropertyMock, return_value=old):
                with self.assertRaisesRegex(ContractError, 'historical read-only'):
                    compile_admitted_simion_geometry(design, numerics={})
            compile_native.assert_not_called()

    def test_changed_pose_rejected_by_assembly_owner(self):
        from msplatform.assembly.model import Assembly
        design, _ = current_design()
        plan = design.composition_plan
        plan['composition']['instances'][0]['transform']['translation_mm'][0] += 1.0
        with self.assertRaises(ContractError):
            Assembly(plan, design.components)

    def test_adapter_import_does_not_depend_on_assembly(self):
        from msplatform.adapters.simion import geometry_compiler
        tree = ast.parse(Path(geometry_compiler.__file__).read_text(encoding='utf-8'))
        self.assertFalse(any(isinstance(node, ast.ImportFrom) and (node.module or '').startswith('msplatform.assembly') for node in ast.walk(tree)))
        code = '''import builtins, importlib
old=builtins.__import__
def denied(name,*args,**kwargs):
 if name == 'msplatform.assembly' or name.startswith('msplatform.assembly.'): raise ModuleNotFoundError('assembly blocked',name=name)
 return old(name,*args,**kwargs)
builtins.__import__=denied
module=importlib.import_module('msplatform.adapters.simion.geometry_compiler')
print(module.__file__)
'''
        root = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).resolve(), root / 'src/msplatform/adapters/simion/geometry_compiler.py')
