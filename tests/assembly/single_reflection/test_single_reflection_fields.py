"""Current admitted split fields; historical private geometry remains read-only.

The frozen witnesses lack the current neutral drive/model inputs, so they are
identity-checked data, never passed back into an obsolete field compiler.
"""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
import unittest

from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.adapters.simion.frontend_field_design import prepare_split_field_design
from msplatform.adapters.simion.geometry_compiler import compile_geometry
from msplatform.adapters.simion.prepared_model import PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
from msplatform.components.rf_multipole.drive import scientific_multipole_drive
from tests.contracts.test_simion_prepared_model import model_inputs
from tests.contracts.test_retained_split_geometry import retained_inputs
from tests.assembly.single_reflection.test_support.legacy_fields import load_field_case


class SingleReflectionFieldsTests(unittest.TestCase):
    def source(self, *, count=1, fine=False, reverse=False, pulse=None, reference=10000.):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        assembly, numerics, compiled, drive = model_inputs(root)
        if count != 1 or fine or reverse:
            assembly, numerics = retained_inputs(root, count=count, fine=fine, reverse=reverse)
            facts = admit_split_geometry_facts(assembly)
            compiled = compile_geometry(facts, numerics=numerics)
            drive['groups'].pop('multipole')
            for name, component in assembly['components_resolved'].items():
                if name not in {'oa', 'tof'}:
                    drive['groups'][name] = scientific_multipole_drive(component)
        if pulse is not None:
            drive['pulse'] = pulse
        model = compile_admitted_prepared_model(compiled, assembly['components_resolved'],
            drive=drive, physics=PHYSICS, split_facts=admit_split_geometry_facts(assembly))
        facts = admit_split_field_facts(model, rf_reference_voltage_v=reference)
        domains = copy.deepcopy(numerics['frontend_domains'])
        for domain in domains.values():
            domain['refine_convergence_v'] = dict(carrier_off=.1, rf_reference=.2, pulse_delta=.3)
        return assembly, compiled, model, facts, domains

    def design(self, source):
        _, compiled, _, facts, domains = source
        return prepare_split_field_design(compiled.frontend_geometry,
            field_facts=facts, frontend_domains=domains)

    def test_historical_geometry_identity_remains_read_only(self):
        recorded = load_field_case('octupole')
        original = copy.deepcopy(recorded)
        recorded['geometry'].clear()
        self.assertEqual(load_field_case('octupole'), original)

    def test_actual_physical_tables_samples_and_convergence(self):
        source = self.source()
        _, compiled, model, facts, _ = source
        design = self.design(source)
        self.assertEqual(design['working_points'], facts.document['workpoints']['working_points'])
        self.assertEqual(design['accelerator_voltage_states'], facts.document['workpoints']['accelerator_voltage_states'])
        self.assertEqual([p['kind'] for p in design['working_points']],
                         ['carrier_off', 'rf_reference', 'pulse_delta'])
        expected = [r for r in compiled.frontend_geometry['raw_physical_samples']['parent'] if 'electrode_id' in r]
        actual = design['domains'][0]['physical_samples']
        self.assertEqual([(r['label'],r['electrode_id'],r['gu']) for r in actual],
                         [(r['label'],r['electrode_id'],r['gu']) for r in expected])
        self.assertTrue(any(r['kind']=='ideal_sheet' for r in actual))
        self.assertTrue(any(r['kind']=='physical_solid' for r in actual))
        self.assertEqual(design['domains'][0]['refine_convergence_v'],
                         dict(carrier_off=.1,rf_reference=.2,pulse_delta=.3))
        rf = model.document['electrical_projection']['rf_groups']['multipole']
        values = design['working_points'][1]['electrode_voltages_v']
        self.assertEqual({key:value for key,value in values.items() if value},
                         {key:10000. if group==1 else -10000. for key,group in rf.items()})

    def test_provider_order_does_not_change_physical_field_tables(self):
        first = self.design(self.source(count=2))
        second = self.design(self.source(count=2,reverse=True))
        self.assertEqual(first, second)

    def test_multiple_providers_keep_disjoint_rf_and_real_carrier(self):
        for count in (2,3):
            with self.subTest(count=count):
                source = self.source(count=count)
                design = self.design(source)
                projection = source[2].document['electrical_projection']
                self.assertEqual(len(design['working_points']), count+2)
                self.assertEqual([p['working_point_id'] for p in design['working_points'][1:-1]],
                                 [f'rf_reference_{i:02d}' for i in range(1,count+1)])
                carrier = design['working_points'][0]['electrode_voltages_v']
                for key,value in projection['carrier'].items():
                    self.assertEqual(carrier[key],value)
                for point, groups in zip(design['working_points'][1:-1],projection['rf_groups'].values(),strict=True):
                    self.assertEqual({k:v for k,v in point['electrode_voltages_v'].items() if v},
                                     {key:10000. if group==1 else -10000. for key,group in groups.items()})

    def test_reference_scale_changes_only_rf_response(self):
        first = self.design(self.source(reference=10000.))
        second = self.design(self.source(reference=250.))
        self.assertEqual(first['domains'],second['domains'])
        for i in (0,2):
            self.assertEqual(first['working_points'][i],second['working_points'][i])
        self.assertEqual({k:v/40 for k,v in first['working_points'][1]['electrode_voltages_v'].items()},
                         second['working_points'][1]['electrode_voltages_v'])

    def test_held_off_omits_only_pulse_for_multiple_providers(self):
        for count in (2,3):
            normal = self.design(self.source(count=count))
            held = self.design(self.source(count=count,pulse=dict(mode='held_off')))
            self.assertEqual(held['working_points'],normal['working_points'][:-1])
            self.assertEqual(held['accelerator_voltage_states'],normal['accelerator_voltage_states'])
            self.assertEqual(held['domains'][0]['physical_samples'],normal['domains'][0]['physical_samples'])

    def test_missing_and_mixed_geometry_facts_rejected(self):
        source = self.source()
        _, compiled, _, facts, domains = source
        geometry = compiled.frontend_geometry
        with self.assertRaisesRegex(ValueError,'explicit admitted'):
            prepare_split_field_design(geometry,field_facts=None,frontend_domains=domains)
        geometry = copy.deepcopy(geometry)
        geometry['numerical_domains']['parent']['instance_origin_mm']['z'] += .025
        with self.assertRaisesRegex(ValueError,'facts differ'):
            prepare_split_field_design(geometry,field_facts=facts,frontend_domains=domains)

    def test_invalid_refine_convergence_and_reference_fail_closed(self):
        source = self.source()
        for kind in ('carrier_off','rf_reference','pulse_delta'):
            for value in (0,-1,True,float('inf'),float('nan'),'0.1'):
                with self.subTest(kind=kind,value=value):
                    changed = copy.deepcopy(source[4])
                    changed['parent']['refine_convergence_v'][kind] = value
                    with self.assertRaisesRegex(ValueError,'convergence'):
                        prepare_split_field_design(source[1].frontend_geometry,
                            field_facts=source[3],frontend_domains=changed)
        for value in (0,-1,True,float('inf'),float('nan'),'0.1'):
            with self.subTest(reference=value),self.assertRaisesRegex(ValueError,'finite and positive'):
                admit_split_field_facts(source[2],rf_reference_voltage_v=value)

    def test_nonzero_exit_drive_is_rejected_without_mutating_source(self):
        assembly, compiled, model, _, _ = self.source()
        from msplatform.adapters.simion.frontend import frontend_electrode_maps
        _, ids = frontend_electrode_maps(compiled.frontend_geometry)
        oa = compiled.frontend_geometry['oa_instance_id']
        document = model.document
        group = next(group for group,label in compiled.frontend_geometry['electrode_bindings'][oa].items()
                     if label == ids['accelerator_grid2_id'])
        document['drive']['groups'][oa][group] = dict(kind='pulse',off_voltage_v=0.,on_voltage_v=1.)
        invalid = compile_admitted_prepared_model(compiled,assembly['components_resolved'],
            drive=document['drive'],physics=PHYSICS,split_facts=admit_split_geometry_facts(assembly))
        original = invalid.document
        with self.assertRaisesRegex(ValueError,'actual ON'):
            admit_split_field_facts(invalid,rf_reference_voltage_v=10000.)
        self.assertEqual(invalid.document,original)

    def test_fine_domain_keeps_actual_metal_samples(self):
        source = self.source(count=2,fine=True)
        design = self.design(source)
        self.assertEqual([d['domain_id'] for d in design['domains']],['parent','entrance_refinement'])
        self.assertEqual(design['domains'][1]['boundary_policy'],'parent_dirichlet')
        for domain in design['domains']:
            raw = source[1].frontend_geometry['raw_physical_samples'][domain['domain_id']]
            self.assertEqual([(r['label'],r['gu']) for r in domain['physical_samples']],
                             [(r['label'],r['gu']) for r in raw if 'electrode_id' in r])

    def test_box_intersection_distinguishes_absent_metal_and_unrepresented_metal(self):
        from msplatform.adapters.simion.physical_samples import box_sample
        box = dict(x_min_mm=-2.,x_max_mm=2.,y_min_mm=-2.,y_max_mm=2.,z_min_mm=.2,z_max_mm=.3)
        kwargs = dict(rotation=[[1,0,0],[0,1,0],[0,0,1]], translation=[0.,0.,0.],
                      origin=dict(x=-3.,y=-3.,z=0.),pitch=dict(x=1.,y=1.,z=1.),dimensions=dict(nx=7,ny=7,nz=3))
        bounds = dict(x_min=-3.,x_max=3.,y_min=-3.,y_max=3.,z_min=1.,z_max=2.)
        self.assertIsNone(box_sample(box,None,**kwargs,local_bounds_mm=bounds))
        bounds.update(z_min=0.,z_max=1.)
        with self.assertRaisesRegex(ValueError,'strictly inside'):
            box_sample(box,None,**kwargs,local_bounds_mm=bounds)
    def test_narrow_box_intersection_samples_present_metal_and_skips_absent_axes(self):
        from msplatform.adapters.simion.physical_samples import box_sample
        box = dict(x_min_mm=-4.,x_max_mm=4.,y_min_mm=-4.,y_max_mm=4.,z_min_mm=-1.,z_max_mm=1.)
        hole = dict(x_min_mm=-2.,x_max_mm=2.,y_min_mm=-2.,y_max_mm=2.,z_min_mm=-2.,z_max_mm=2.)
        bounds = dict(x_min=-4.,x_max=-2.5,y_min=-1.,y_max=1.,z_min=-1.,z_max=1.)
        kwargs = dict(rotation=[[1,0,0],[0,1,0],[0,0,1]],translation=[0.,0.,0.],
            origin=dict(x=-4.,y=-4.,z=-2.),pitch=dict(x=.5,y=.5,z=.5),dimensions=dict(nx=17,ny=17,nz=9))
        gu = box_sample(box,hole,**kwargs,local_bounds_mm=bounds)
        self.assertLess(-4.+gu[0]*.5,-2.)
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,x_min=5.,x_max=6.)))
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,y_min=5.,y_max=6.)))
        self.assertIsNone(box_sample(box,hole,**kwargs,local_bounds_mm=dict(bounds,x_min=-1.,x_max=1.)))
        # There is real metal here, but neither neighboring grid node belongs
        # to this numerical intersection. A guard node must not substitute.
        with self.assertRaisesRegex(ValueError,'local numerical bounds'):
            box_sample(box,None,**kwargs,local_bounds_mm=dict(bounds,x_min=.2,x_max=.3))


if __name__ == "__main__":
    unittest.main()
