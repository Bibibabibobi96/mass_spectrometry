"""Keep Assembly outside independent SIMION renderers; no solver or file writes."""
import copy
from dataclasses import asdict
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from msplatform import assembly
from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators
from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.io.file_identity import canonical_json_sha256
from tests.contracts.test_oa_geometry_compiler import oa_inputs
from tests.contracts.test_simion_geometry_compiler import independent_rf_inputs


class IndependentSimionRendererAdmissionTests(unittest.TestCase):
    def test_oa_and_rf_full_and_local_renderers_take_only_admitted_parent_plan(self):
        cases = (
            ('OA', oa_inputs, compile_independent_accelerators, 'three',
             'CCB9E3211858AEBBCA58AB631830A4EEF1BF4DA03018B7FC2435633CD0F1D975',
             '0DEB09ABBE1BE9F5D8038D5F523C6BF1F52564E93418A1358B879DD986DD6DEC'),
            ('RF', independent_rf_inputs, compile_independent_multipoles, 'second',
             '8BA04BD22FB573DB2CA0F7154533BDA455CE783F4ABC1FF82246A6D44AC97DDA',
             '4B761E1EA89A28E02E071121228D3F8A635E8F3D78858D2B8952D2F7181978C7'),
        )
        for label, source, render, member, whole_sha, local_sha in cases:
            instrument, numerics = source()
            scoped = assembly.assemble(instrument.composition_plan['composition'], instrument.components,
                local_scope=dict(instance_ids=[member], research_scope='one-geometry-proof',
                                 boundary_assumptions='retain parent'))
            for is_local, design, sha in ((False, instrument, whole_sha), (True, scoped, local_sha)):
                with self.subTest(component=label, local=is_local):
                    plan = design.composition_plan
                    canonical = compile_assembly_layout(plan['composition'], plan['components'],
                                                        local_scope=plan.get('local_scope'))
                    selected = plan['scope']['instance_ids']
                    values = design.components_resolved
                    if label == 'OA':
                        values = {name: values[name] for name in selected}
                    request = dict(component_domains={name: numerics['component_domains'][name]
                                                      for name in selected})
                    source_snapshot = dict(composition_plan=plan, components_resolved=values)
                    before = copy.deepcopy((source_snapshot, request, canonical))
                    with patch('msplatform.assembly.resolve_assembly.compile_assembly_layout',
                               side_effect=AssertionError('renderer must never invoke Assembly')):
                        actual = render(source_snapshot, numerics=request, canonical_plan=canonical)
                        with self.assertRaisesRegex(TypeError, 'canonical_plan'):
                            render(source_snapshot, numerics=request)
                        with self.assertRaisesRegex(ValueError, 'canonical'):
                            render(source_snapshot, numerics=request, canonical_plan=None)
                        wrong = copy.deepcopy(canonical)
                        wrong['scope']['instance_ids'].clear()
                        with self.assertRaisesRegex(ValueError, 'canonical'):
                            render(source_snapshot, numerics=request, canonical_plan=wrong)
                    self.assertEqual(canonical_json_sha256(asdict(actual)), sha)
                    self.assertEqual((source_snapshot, request, canonical), before)
                    self.assertEqual(set(actual.frontend_gems), set(selected))
                    self.assertEqual(set(actual.components_resolved), set(values))

    def test_adapter_imports_without_any_assembly_or_application_package(self):
        probe = """
import importlib, importlib.abc, sys

class DenyUpperLayers(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[:2] in (['msplatform','assembly'], ['msplatform','applications']):
            raise AssertionError('technical projector tried to import '+name)

sys.meta_path.insert(0,DenyUpperLayers())
for name in ('oa_compiler','rf_compiler','oa_focus_model_projection'):
    importlib.import_module('msplatform.adapters.simion.'+name)
"""
        result = subprocess.run([sys.executable, '-B', '-c', probe],
            cwd=Path(__file__).resolve().parents[2], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
