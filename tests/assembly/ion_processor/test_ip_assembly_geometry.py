"""Selected IP body serialization at the joint-model adapter boundary."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from msplatform.adapters.simion.ip_geometry import render_grouped_ip_body
from msplatform.assembly.factory import assemble
from msplatform.components.catalog import resolve_component as resolve_provider
from msplatform.components.model import ResolvedComponent
from msplatform.contracts.machine_contracts import ContractError
from unittest.mock import patch
from msplatform.adapters.simion.ip_geometry import render_projection_electrodes
from msplatform.components.ion_processor.native_geometry import represent_selected_ip_design
from msplatform.components.ion_processor.native_geometry import select_physical_design
from msplatform.components.ion_processor.provider import resolve_component

ROOT = Path(__file__).resolve().parents[3]


class IpAssemblyBodyTests(unittest.TestCase):
    def setUp(self):
        self.baseline = json.loads((ROOT / "src/msplatform/components/ion_processor/config/baseline.json").read_text(encoding="utf-8"))
        self.baseline["physical_design_selection"] = {"native_grid_mm": 0.1, "native_aux_segments": 60}
        self.selected = select_physical_design(self.baseline, selection_grid_mm=0.1, auxiliary_segments=60)
        self.ids = {row["name"]: row["electrode_id"] for row in self.selected["projection"]["electrodes"]}

    @staticmethod
    def groups(part):
        return [row['electrode_group_id'] for row in part.assembly_interface['component_electrodes']]

    def admit(self, selected, baseline):
        """Use the real current public Assembly guard, including forged foreign data."""
        part = resolve_provider(dict(provider_id='ion_processor', design=dict(baseline=baseline)))
        supplied = ResolvedComponent(part.provider_id, selected, part.assembly_interface, source_design=part.source_design)
        frame = part.assembly_interface['local_frame_id']
        composition = dict(schema_version=5, role='assembly_composition', assembly_definition_id='instrument_assembly',
            assembly_frame_id='world', position_tolerance_mm=1e-9, angular_tolerance_rad=1e-12,
            instances=[dict(instance_id='ip', component_id='ion_processor', transform=dict(schema_version=1,
                role='rigid_transform', from_frame_id=frame, to_frame_id='world',
                rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0]))], connections=[], containments=[])
        return assemble(composition, {'ip': supplied}).components['ip']

    def test_identity_preserves_complete_physical_body_and_selected_source(self):
        before = copy.deepcopy((self.baseline, self.selected, self.ids))
        part = self.admit(self.selected, self.baseline)
        body, mapping = render_grouped_ip_body(part.resolved_design["projection"],
            electrode_groups=self.groups(part), native_ids=self.ids)
        self.assertEqual(body, render_projection_electrodes(self.selected["projection"]))
        self.assertEqual(mapping, self.ids)
        self.assertEqual((self.baseline, self.selected, self.ids), before)
        self.assertEqual(len(mapping), 15)
        for pitch in (0.1, 0.2):
            represented = represent_selected_ip_design(self.selected, baseline=self.baseline, grid_mm=pitch)
            self.assertEqual(body, render_projection_electrodes(represented))
        self.assertNotIn("pa_define", body)

    def test_explicit_60mm_lp_rebuilds_complete_selected_design(self):
        before = copy.deepcopy(self.baseline)
        shorter = copy.deepcopy(self.baseline)
        shorter['geometry']['lp_length_mm'] = 60
        default = resolve_component({'baseline': self.baseline})
        selected = resolve_component({'baseline': shorter})
        default_rows = default['resolved_design']['projection']['electrodes']
        rows = selected['resolved_design']['projection']['electrodes']
        self.assertEqual([row['name'] for row in rows], [row['name'] for row in default_rows])
        self.assertEqual(len(rows), 15)
        self.assertEqual([row['electrode_group_id'] for row in selected['assembly_interface']['component_electrodes']],
                         [row['name'] for row in rows])
        self.assertEqual([len(row['solids']) for row in rows], [len(row['solids']) for row in default_rows])
        self.assertEqual({a['name'] for a,b in zip(rows,default_rows,strict=True) if a != b},
                         {'lp_pull','lp_push','lp_side_upper','lp_side_lower','lp_outer_auxiliary',
                          'exit_lens','lp_commonmode_shield'})
        by_name = {row['name']: row for row in rows}
        self.assertEqual(by_name['lp_pull']['solids'][0]['max_mm'][0], 189.5)
        self.assertEqual(by_name['exit_lens']['solids'][0]['min_mm'][0], 190.)
        self.assertEqual(by_name['lp_commonmode_shield']['cutouts'][0]['min_mm'][0], 166.)
        self.assertEqual(shorter['geometry']['lp_center_mm'], 170)
        self.assertEqual(selected['assembly_interface']['ports']['extraction_exit']['center_mm'], [170., 3.5, 0.])
        self.assertEqual(selected['assembly_interface']['ports']['guide_inlet'], default['assembly_interface']['ports']['guide_inlet'])
        self.assertNotEqual(selected['resolved_design']['baseline_sha256'], default['resolved_design']['baseline_sha256'])
        self.assertEqual(self.baseline, before)
        self.assertEqual(self.baseline['geometry']['lp_length_mm'], 80)
        self.assertEqual(resolve_component({'baseline': self.baseline}), default)
        with self.assertRaisesRegex(ContractError, 'differs from explicit source'):
            self.admit(selected['resolved_design'], self.baseline)
        broken = copy.deepcopy(shorter)
        broken['geometry']['lp_length_mm'] = 0
        with self.assertRaises(ValueError):
            resolve_component({'baseline': broken})

    def test_remap_preserves_all_ordered_solids_and_tools(self):
        remapped = {name: value + 20 for name, value in self.ids.items()}
        part = self.admit(self.selected, self.baseline)
        actual, mapping = render_grouped_ip_body(part.resolved_design["projection"],
            electrode_groups=self.groups(part), native_ids=remapped)
        expected = copy.deepcopy(self.selected["projection"])
        for row in expected["electrodes"]:
            row["electrode_id"] = remapped[row["name"]]
        self.assertEqual(actual, render_projection_electrodes(expected))
        self.assertEqual(mapping, remapped)
        self.assertIn("notin_inside", actual)

    def test_tampered_source_and_bad_mapping_fail(self):
        changed = copy.deepcopy(self.selected)
        changed["projection"]["electrodes"][0]["solids"].pop()
        with self.assertRaisesRegex(ValueError, "declared source"):
            represent_selected_ip_design(changed, baseline=self.baseline, grid_mm=.2)
        with patch("msplatform.adapters.simion.ip_geometry.render_projection_electrodes", side_effect=AssertionError("no native lowering before admission")):
            with self.assertRaisesRegex(ContractError, "differs from explicit source"):
                self.admit(changed, self.baseline)
        for mapping in ({}, {**self.ids, "guide_negative": self.ids["guide_positive"]},
                        {**self.ids, "guide_negative": True}, {**self.ids, "guide_negative": 0}):
            with self.subTest(mapping=mapping), self.assertRaises(ValueError):
                render_grouped_ip_body(self.selected["projection"],
                    electrode_groups=list(self.ids), native_ids=mapping)
        baseline = copy.deepcopy(self.baseline)
        del baseline["physical_design_selection"]
        with self.assertRaisesRegex(ValueError, "explicit physical design selection"):
            self.admit(self.selected, baseline)

    def test_foreign_numeric_type_refuses_at_registration_and_current_compiler(self):
        from msplatform.components.ion_processor.registration import validate
        from msplatform.applications.capability_planning import compile_admitted_simion_geometry
        from tests.assembly.rf_ip.test_ip_compiler import IpCompilerTests
        current = resolve_provider(dict(provider_id='ion_processor', design=dict(baseline=self.baseline)))
        changed = current.resolved_design
        changed['projection']['electrodes'][0]['electrode_id'] = 1.0
        with self.assertRaisesRegex(ContractError, 'differs from explicit source'):
            validate(current.source_design, changed, current.assembly_interface)
        fixture = IpCompilerTests()
        fixture.setUp()
        forged = copy.deepcopy(fixture.assembly)
        selected = forged._components['ion_processor']._resolved_design
        selected['projection']['electrodes'][0]['electrode_id'] = 1.0
        with patch('msplatform.adapters.simion.ip_geometry.render_projection_electrodes', side_effect=AssertionError('no native writer')):
            with self.assertRaisesRegex(ContractError, 'differs from explicit source'):
                compile_admitted_simion_geometry(forged, numerics=fixture.numerics)

    def test_old_selected_definition_refuses_at_real_public_admission(self):
        import importlib.util
        old = copy.deepcopy(self.selected)
        old['schema_version'] = 1
        with patch('msplatform.adapters.simion.ip_geometry.render_projection_electrodes', side_effect=AssertionError('no native writer')):
            with self.assertRaisesRegex(ContractError, 'version differs from its explicit source'):
                self.admit(old, self.baseline)
        try:
            old_spec = importlib.util.find_spec('msplatform.backends.simion.ip_assembly_geometry')
        except ModuleNotFoundError:
            old_spec = None
        self.assertIsNone(old_spec)


if __name__ == "__main__":
    unittest.main()
