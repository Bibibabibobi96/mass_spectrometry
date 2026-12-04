"""One finite Assembly domain remains independent of the selected solver."""

import copy
import json
from pathlib import Path
import unittest

import msplatform
from msplatform.assembly.electrostatic_domain import ElectrostaticDomain
from msplatform.inputs.native_trace_author import resolve_native


def _domain():
    return {
        'schema_version': 1,
        'role': 'finite_electrostatic_domain',
        'frame_id': 'oatof_global',
        'outer_box_mm': {'min': [-400, -400, -100], 'max': [400, 400, 920]},
        'relative_permittivity': 1,
        'exterior': {'kind': 'zero_normal_displacement', 'surface': 'all_outer_faces', 'normal_displacement_c_m2': 0},
    }


class SharedElectrostaticDomainTests(unittest.TestCase):
    def test_domain_keeps_numeric_geometry_and_rejects_fixed_potential(self):
        document = _domain()
        expected = ElectrostaticDomain.from_document(document, frame_id='oatof_global')
        document['outer_box_mm']['min'][0] = 0
        self.assertEqual(expected.outer_box_mm['min'], [-400, -400, -100])
        potential = dict(_domain(), exterior={'kind': 'fixed_potential', 'surface': 'all_outer_faces', 'voltage_v': 0})
        with self.assertRaisesRegex(ValueError, 'unsupported explicit exterior condition'):
            ElectrostaticDomain.from_document(potential, frame_id='oatof_global')

    def test_explicit_bounds_scope_units_and_zero_are_required(self):
        for field, value in (
            ('frame_id', 'wrong'), ('schema_version', True), ('relative_permittivity', False),
            ('relative_permittivity', 10**400), ('outer_box_mm', {'min': [0, 0, 0], 'max': [1, 0, 1]}),
            ('exterior', {'kind': 'zero_normal_displacement', 'surface': 'all_outer_faces'}),
            ('exterior', {'kind': 'zero_normal_displacement', 'surface': 'all_outer_faces', 'normal_displacement_c_m2': 1}),
            ('exterior', {'kind': 'fixed_potential', 'surface': 'only_ends', 'voltage_v': 0}),
        ):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ElectrostaticDomain.from_document(dict(_domain(), **{field: value}), frame_id='oatof_global')

    def test_both_native_authors_accept_the_same_frozen_domain_without_a_second_boundary(self):
        root = Path(msplatform.__file__).parent / 'examples'
        resolved = []
        for name in ('oa_split_tof_native_small_v1', 'oa_split_tof_comsol_small_v1'):
            path = root / (name + '.json')
            author = json.loads(path.read_bytes())
            authority = copy.deepcopy(author)
            authority['physics'].pop('boundary_policy')
            authority['physics']['field_domain'] = _domain()
            resolved.append(resolve_native(authority, path))
            authority['physics']['boundary_policy'] = author['physics']['boundary_policy']
            with self.assertRaisesRegex(ValueError, 'finite electrostatic physics'):
                resolve_native(authority, path)
        for field in ('assembly', 'physics', 'drive', 'resolved_release', 'gas_environment'):
            self.assertEqual(resolved[0][field], resolved[1][field], field)
