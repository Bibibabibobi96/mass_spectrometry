"""Prepared physical focus inputs reach native rendering without inverse selection."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from msplatform.components.orthogonal_accelerator.focus_design import prepare_focus_geometry
from msplatform.adapters.simion.oa_focus_plan import compile_focus_plan
from msplatform.applications.oa_focus_model import derive_focus_pa

ROOT=Path(__file__).resolve().parents[4]
PROJECT=ROOT/'src/msplatform/components/orthogonal_accelerator'


class FocusGeometryBoundaryTests(unittest.TestCase):
    def test_native_renderer_consumes_prepared_geometry_without_resolving_physics(self):
        witness=json.loads((Path(__file__).parent/'fixtures/oa_focus_design_retired_witness.json').read_text(encoding='utf8'))
        campaign=witness['campaign'];profile=json.loads((PROJECT/'component_contract.json').read_text(encoding='utf8'))['geometry_profiles'][campaign['geometry_profile_id']]
        prepared=prepare_focus_geometry(campaign,geometry_profile=profile,mesh_mm_per_gu=[.25,.25,.1])
        with patch('msplatform.adapters.simion.two_zone_electrodes.resolve_closed_two_zone_geometry',side_effect=AssertionError('adapter selected physical geometry')):
            actual=compile_focus_plan(prepared)
        self.assertEqual(actual,witness['pa_plan_scientific'])
        with self.assertRaisesRegex(TypeError,'prepared physical geometry'):
            compile_focus_plan(dict(prepared.requirements))

    def test_current_plan_reader_uses_same_owned_physical_preparation(self):
        path=PROJECT/'config/two_zone_component_focus_campaign.json'
        campaign=json.loads(path.read_text(encoding='utf8'))
        profile=json.loads((PROJECT/'component_contract.json').read_text(encoding='utf8'))['geometry_profiles'][campaign['geometry_profile_id']]
        plan=derive_focus_pa(path,geometry_profile=profile,mesh_mm_per_gu=[.25,.25,.1])
        self.assertEqual(plan['campaign_path'],str(path))
        self.assertEqual(plan['electrode_count'],4+profile['ring_count'])
        self.assertEqual(plan['numerical_domain']['mirror_axes'],['x'])

    def test_retired_backend_and_workflow_compilers_are_absent(self):
        for name in ('msplatform.backends.simion.oa_focus_plan','msplatform.backends.simion.oa_focus_model_projection','msplatform.workflows.oa_focus_model_projection'):
            self.assertIsNone(importlib.util.find_spec(name))


if __name__=='__main__':unittest.main()
