"""Bounded optional-CAD pair and equal-static contact contracts."""
import copy
import importlib.util
import unittest
from unittest.mock import patch

from msplatform.adapters.simion import assembly_geometry
from msplatform.applications import linear_scalar_fields
from msplatform.contracts.electrode_sources import validate_contact_voltages
from msplatform.adapters.simion import rf_fields as rf_field_execution_plan
from msplatform.adapters.cadquery import geometry as cad_geometry


def member(shape, translation=(0, 0, 0)):
    return dict(shape=shape, transform=dict(schema_version=1, role='rigid_transform',
        from_frame_id='local', to_frame_id='world', rotation=[[1,0,0],[0,1,0],[0,0,1]],
        translation_mm=list(translation)))


def polygon(y0, y1):
    return dict(kind='extruded_yz_polygon', x=[-2,2],
                polygon_yz_mm=[[y0,0],[y1,0],[y1,2],[y0,2]])


def contact_model_requests():
    """Current Assembly with a proven touching pair contained in one domain."""
    from msplatform import assembly, components
    from msplatform.components.registry import ProviderDescriptor, register_provider
    from tests.contracts.test_support import registered_component as toy

    def resolve(source, profile):
        resolved, interface = toy.resolve(source, profile)
        interface.update(component_id='toy_contact_pair', variant_id='adjacent_conductors',
                         component_electrodes=[dict(electrode_group_id=key, role=key) for key in ('left', 'right')])
        return resolved, interface

    def validate(source, resolved, interface):
        if resolve(source, interface['geometry_profile_id']) != (resolved, interface):
            raise ValueError('contact fixture source and interface differ')

    def members(resolved, interface):
        width = resolved['width_mm']
        rows = []
        for key, lo, hi in (('left', 0, width), ('right', width, 2*width)):
            rows.append(dict(member_id=key, electrode_group_id=key, representation_role='physical_solid',
                             local_frame_id=interface['local_frame_id'], length_unit='mm',
                             source_refs=['/width_mm'], shape=polygon(lo, hi)))
        return rows

    toy.ensure_registered()
    register_provider(ProviderDescriptor('toy_contact_pair', 'toy_contact_pair', resolve, validate, members,
                                         ('tests.contracts.test_cad_contact_geometry',)))
    parts = {key: components.resolve_component(dict(provider_id=provider, design=dict(width_mm=2)))
             for key, provider in (('pair', 'toy_contact_pair'), ('remote', 'toy_registered'))}
    instances = [dict(instance_id=key, component_id=provider,
                      transform=member({}, translation=(x, 0, 0))['transform'])
                 for key, provider, x in (('pair', 'toy_contact_pair', 0), ('remote', 'toy_registered', 12))]
    for instance in instances:
        instance['transform']['from_frame_id'] = 'toy_local'
    design = assembly.assemble(dict(schema_version=5, role='assembly_composition',
        assembly_definition_id='contact_voltage_fixture', assembly_frame_id='world',
        position_tolerance_mm=1e-6, angular_tolerance_rad=1e-6,
        instances=instances, connections=[], containments=[]), parts)

    def domain(lo, hi, witnesses):
        return dict(domain=dict(frame_id='world', minimum_mm=lo, maximum_mm=hi), pitch_mm=1,
                    boundary='native_zero_neumann', void_witnesses=[[0, 0, 0]],
                    metal_witnesses=[dict(instance_id=key, electrode_group_id=group, gu=coordinate)
                                     for key, group, coordinate in witnesses])

    world = dict(representation='neutral_world_collision', **domain([-8,-8,-8], [18,8,8], (
        ('pair','left',[8,9,9]), ('pair','right',[8,11,9]), ('remote','body',[20,8,8]))))
    multi = dict(representation='neutral_multi_domain_collision', domains=[
        dict(domain_id='pair', owner_instance_id='pair', member_ids=['left','right'],
             **domain([-5,-5,-5], [5,6,5], (('pair','left',[5,6,6]), ('pair','right',[5,8,6])))),
        dict(domain_id='remote', owner_instance_id='remote', member_ids=['body'],
             **domain([7,-5,-5], [17,5,5], (('remote','body',[5,5,5]),)))])
    drive = dict(groups={'pair': {key: dict(kind='static', voltage_v=-7.) for key in ('left','right')},
                         'remote': {'body': dict(kind='static', voltage_v=2.)}},
                 clock=dict(clock_epoch_id='contact_fixture', authority_sha256='0'*64, phase_reference_instrument_time_us=0.))
    return design, world, multi, drive


class ContactGeometryTests(unittest.TestCase):
    def test_canonical_edge_and_serialized_edge_require_separation(self):
        a=member(polygon(0,2));b=member(polygon(2,4))
        self.assertTrue(assembly_geometry._polygon_contact_proof(a,b))
        overlapping=member(polygon(1,4))
        self.assertFalse(assembly_geometry._polygon_contact_proof(a,overlapping))
        shifted=member(polygon(2,4),translation=(0,1,0))
        self.assertFalse(assembly_geometry._polygon_contact_proof(a,shifted))
        cut=copy.deepcopy(b)
        cut['shape']=dict(kind='difference',base=cut['shape'],tools=[polygon(1,3)])
        self.assertFalse(assembly_geometry._polygon_contact_proof(a,cut))

    def test_exact_equal_static_required(self):
        contacts=[dict(first=dict(instance_id='a',electrode_group_id='x'),
                       second=dict(instance_id='b',electrode_group_id='y'))]
        groups={'a':{'x':dict(kind='static',voltage_v=0.)},'b':{'y':dict(kind='static',voltage_v=0.)}}
        validate_contact_voltages(contacts,groups)
        for bad in (dict(kind='static',voltage_v=1.),dict(kind='rf',voltage_v=0.)):
            changed=copy.deepcopy(groups);changed['b']['y']=bad
            with self.subTest(bad=bad),self.assertRaisesRegex(ValueError,'equal static'):
                validate_contact_voltages(contacts,changed)

    def test_exact_box_face_contact_accounts_for_both_subtractions(self):
        proof = assembly_geometry._box_face_contact_proof
        def box(x, z, dx=4, dz=2):
            return dict(kind='box', center_mm=[x,0,z], size_mm=[dx,4,dz])
        def cut(base, *tools):
            return member(dict(kind='difference', base=base, tools=list(tools)))
        first = cut(box(0,1), box(-1,0,dx=2))
        self.assertTrue(proof(first, cut(box(0,-1), box(1.5,0,dx=1))))
        self.assertFalse(proof(first, cut(box(0,-1), box(1,0,dx=2))))
        self.assertFalse(proof(first, cut(box(0,-1.00000001), box(1,0,dx=1))))
        self.assertFalse(proof(first, cut(box(0,-0.99999999), box(1,0,dx=1))))
        # The authored binary64 faces are identical; 12-significant-digit GEM
        # centers and widths place them on different exact planes.
        from fractions import Fraction
        high, low = map(float.fromhex, ('0x1.383280859f000p+0', '0x1.83280859b0000p-4'))
        widths = (2.25, 2.0**-37)
        self.assertEqual(Fraction(high)-Fraction(widths[0])/2,
                         Fraction(low)+Fraction(widths[1])/2)
        self.assertFalse(proof(member(box(0,high,dz=widths[0])), member(box(0,low,dz=widths[1]))))


    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_authored_and_sealed_world_and_multidomain_reject_contact_mismatch(self):
        from math import inf, nextafter
        from msplatform.adapters.simion import prepared_model as model
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        from msplatform.applications.capability_planning import compile_admitted_simion_geometry
        from msplatform.applications.simion_operations import _seal_neutral_geometry_for_publication, admit_published_neutral_layout

        source, world, multi, drive = contact_model_requests()
        components = source.components_resolved
        for tag, request in (('world', world), ('multi', multi)):
            compiled = compile_admitted_simion_geometry(source, numerics=request)
            domain = compiled.frontend_geometry if tag == 'world' else compiled.frontend_geometry['domains']['pair']
            self.assertEqual(domain['contact_obligations'], [
                dict(first=dict(instance_id='pair',electrode_group_id='left'),
                     second=dict(instance_id='pair',electrode_group_id='right'))])
            sealed = _seal_neutral_geometry_for_publication(compiled)
            canonical = admit_published_neutral_layout(sealed)
            for form, build in (
                ('authored', lambda voltage: compile_admitted_prepared_model(compiled, components, drive=voltage,
                                                                          physics=model.RF_PHYSICS)),
                ('published', lambda voltage: model._compile_static_world_published_model(
                    sealed, components, drive=voltage, physics=model.RF_PHYSICS,
                    canonical_neutral_layout=canonical)),
            ):
                with self.subTest(role=tag, form=form):
                    document = build(drive).document
                    by_group = {(row['instance_id'], row['electrode_group_id']): row['voltage_v']
                                for row in document['native_drive_rows']}
                    self.assertEqual(by_group, {('pair','left'): -7., ('pair','right'): -7., ('remote','body'): 2.})
                    for bad in (dict(kind='static', voltage_v=nextafter(-7., inf)),
                                dict(kind='rf', waveform='sine', frequency_hz=1e6, phase_rad=0.,
                                     rf_amplitude_v=1., polarity=1, common_mode_v=0., dc_v=-7.)):
                        unequal = copy.deepcopy(drive)
                        unequal['groups']['pair']['right'] = bad
                        with self.assertRaisesRegex(ValueError, '^contacting conductor groups require exactly equal static voltages$'):
                            build(unequal)

    def test_existing_primitive_serialized_bounds_on_all_axes(self):
        from msplatform.contracts.rigid_transform import RigidTransform
        rotations=(((1,0,0),(0,1,0),(0,0,1)),((0,0,1),(0,1,0),(-1,0,0)),((1,0,0),(0,0,1),(0,-1,0)))
        shapes=(dict(kind='box',center_mm=[0,0,0],size_mm=[2,4,6]),
                dict(kind='cylinder',center_mm=[0,0,0],radius_mm=1,height_mm=4),
                dict(kind='ip_cylinder_x',x_min_mm=-2,x_max_mm=2,center_y_mm=0,center_z_mm=0,radius_mm=1))
        for rotation in rotations:
            transform=RigidTransform('local','world',rotation,(0,0,0))
            for shape in shapes:
                with self.subTest(rotation=rotation,kind=shape['kind']):
                    primitive,lo,hi=assembly_geometry._world_primitive(shape,transform,[])
                    actual_lo,actual_hi=assembly_geometry._serialized_primitive_bounds(primitive)
                    self.assertTrue(all(actual_lo[i]<=lo[i] and actual_hi[i]>=hi[i] for i in range(3)))
        with self.assertRaisesRegex(ValueError,'unsupported serialized'):
            assembly_geometry._serialized_primitive_bounds('unknown(1,2,3)')

    def test_serialized_domain_containment_uses_exact_bounds(self):
        row=member(dict(kind='box',center_mm=[8.999999999999,0,0],size_mm=[2,2,2]))
        row.update(instance_id='a',electrode_group_id='metal',member_id='body',
                   representation_role='physical_solid',source_refs=[])
        snapshot=dict(composition_plan=dict(composition=dict(assembly_frame_id='world')))
        domain=dict(frame_id='world',minimum_mm=[-10,-10,-10],maximum_mm=[10,10,10])
        with self.assertRaisesRegex(ValueError,'serialized GEM physical member'):
            assembly_geometry._render_assembly_members_gem(snapshot,[row],domain=domain,pitch_mm=1,boundary='native_zero_neumann')
        row['shape']['center_mm'][0]=8.
        assembly_geometry._render_assembly_members_gem(snapshot,[row],domain=domain,pitch_mm=1,boundary='native_zero_neumann')
        exact_lo,exact_hi=assembly_geometry._serialized_primitive_bounds('centered_box3D(0,0,0,2,2,2)',exact=True)
        from fractions import Fraction
        self.assertEqual((exact_lo[0],exact_hi[0]),(Fraction(-1),Fraction(1)))

    def test_nonoverlap_needs_no_optional_cad(self):
        rows=[]
        for name, x in (('left', -3), ('right', 3)):
            row=member(dict(kind='box',center_mm=[x,0,0],size_mm=[2,2,2]))
            row.update(instance_id=name,electrode_group_id='metal',member_id='body',
                       representation_role='physical_solid',source_refs=[])
            rows.append(row)
        snapshot=dict(composition_plan=dict(composition=dict(assembly_frame_id='world')))
        with patch.object(cad_geometry,'placed_physical_solid',side_effect=AssertionError('unexpected CAD')):
            rendered=assembly_geometry._render_assembly_members_gem(snapshot,rows,
                domain=dict(frame_id='world',minimum_mm=[-10,-10,-10],maximum_mm=[10,10,10]),
                pitch_mm=1,boundary='native_zero_neumann')
        self.assertEqual(len(rendered['electrode_mapping']),2)
        self.assertNotIn('contact_obligations',rendered)

    def test_every_sample_workpoint_must_respect_contacts(self):
        contacts=[dict(first=dict(instance_id='a',electrode_group_id='x'),
                       second=dict(instance_id='b',electrode_group_id='y'))]
        def row(x,y):
            return dict(request=dict(group_voltages=[dict(instance_id='a',electrode_group_id='x',voltage_v=x),
                                                    dict(instance_id='b',electrode_group_id='y',voltage_v=y)]))
        linear_scalar_fields._validate_contact_sample_workpoints(contacts,{'first':row(0.,0.),'second':row(3.,3.)})
        with self.assertRaisesRegex(ValueError,'equal-potential'):
            linear_scalar_fields._validate_contact_sample_workpoints(contacts,{'valid':row(0.,0.),'invalid':row(1.,0.)})
        with self.assertRaisesRegex(ValueError,'equal-potential'):
            linear_scalar_fields._validate_contact_sample_workpoints(contacts,{'missing':dict(request=dict(group_voltages=[]))})

    def test_independent_unit_family_and_reuse_refuse_contact(self):
        from types import SimpleNamespace
        geometry=dict(role='simion_neutral_world_collision_geometry',contact_obligations=[{'first':{},'second':{}}])
        with patch.object(rf_field_execution_plan,'model_geometry',return_value=SimpleNamespace(frontend_geometry=geometry)), \
             patch.object(rf_field_execution_plan,'_field_contract', return_value=('field', 'identity')), \
             patch.object(rf_field_execution_plan,'require_prepared_model',return_value={'physics':rf_field_execution_plan.RF_PHYSICS}):
            for reuse in (None,{'manifest':'existing'}):
                with self.subTest(reuse=reuse),self.assertRaisesRegex(ValueError,'independent electrode field family'):
                    rf_field_execution_plan.plan_rf_fields(object(),numerics={'refine_policy':'vendor_default'},reuse_fields_reference=reuse)

    def test_optional_cad_missing_is_explicit(self):
        real_import=__import__
        def deny(name,*args,**kwargs):
            if name=='cadquery':raise ImportError('controlled missing dependency')
            return real_import(name,*args,**kwargs)
        with patch('builtins.__import__',side_effect=deny),self.assertRaisesRegex(RuntimeError,'optional cad-step'):
            cad_geometry.placed_physical_solid(member(polygon(0,2)))

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_source_gap_rounded_into_contact_is_not_fast_pathed(self):
        for case,left,right,width in (('contact',0.,2.000000000001,2.),
                                      ('overlap',1.0000000000051,3.000000000011,2.0000000000051)):
            rows=[]
            for name,x in (('left',left),('right',right)):
                row=member(dict(kind='box',center_mm=[x,0,0],size_mm=[width,2,2]))
                row.update(instance_id=name,electrode_group_id='metal',member_id='body',
                           representation_role='physical_solid',source_refs=[])
                rows.append(row)
            with self.subTest(case=case),self.assertRaisesRegex(ValueError,'ambiguous'):
                assembly_geometry._render_assembly_members_gem(
                    dict(composition_plan=dict(composition=dict(assembly_frame_id='world'))),rows,
                    domain=dict(frame_id='world',minimum_mm=[-10,-10,-10],maximum_mm=[10,10,10]),
                    pitch_mm=1,boundary='native_zero_neumann')

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_serialized_existing_primitive_solids_preserve_axes_and_pose(self):
        rotations=(((1,0,0),(0,1,0),(0,0,1)),((0,0,1),(0,1,0),(-1,0,0)),((1,0,0),(0,0,1),(0,-1,0)))
        shapes=(dict(kind='box',center_mm=[1,2,3],size_mm=[2,4,6]),
                dict(kind='ip_box',min_mm=[-1,-2,-3],max_mm=[1,2,3]),
                dict(kind='cylinder',center_mm=[1,2,3],radius_mm=1,height_mm=4),
                dict(kind='ip_cylinder_x',x_min_mm=-2,x_max_mm=2,center_y_mm=1,center_z_mm=2,radius_mm=1),
                dict(kind='rod',center_xy_mm=[1,2],z_min_mm=-2,z_max_mm=2,radius_mm=1))
        for rotation in rotations:
            for shape in shapes:
                with self.subTest(rotation=rotation,kind=shape['kind']):
                    row=member(shape,translation=(3,4,5));row['transform']['rotation']=[list(x) for x in rotation]
                    original=cad_geometry.placed_physical_solid(row)
                    represented=assembly_geometry._serialized_member_solid(row)
                    self.assertAlmostEqual(original.Volume(),represented.Volume(),places=8)
                    a,b=original.BoundingBox(),represented.BoundingBox()
                    for key in ('xmin','xmax','ymin','ymax','zmin','zmax'):
                        self.assertAlmostEqual(getattr(a,key),getattr(b,key),places=8)

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_renderer_records_contact_without_merging_groups(self):
        rows=[]
        for name, shape in (('left',polygon(0,2)),('right',polygon(2,4))):
            row=member(shape);row.update(instance_id=name,electrode_group_id='metal',member_id='body',
                                         representation_role='physical_solid',source_refs=[])
            rows.append(row)
        rendered=assembly_geometry._render_assembly_members_gem(
            dict(composition_plan=dict(composition=dict(assembly_frame_id='world'))),rows,
            domain=dict(frame_id='world',minimum_mm=[-10,-10,-10],maximum_mm=[10,10,10]),
            pitch_mm=1,boundary='native_zero_neumann')
        self.assertEqual(len(rendered['electrode_mapping']),2)
        self.assertEqual(rendered['contact_obligations'],[dict(first=dict(instance_id='left',electrode_group_id='metal'),
                                                               second=dict(instance_id='right',electrode_group_id='metal'))])

    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_full_csg_rejects_overlap_and_uncertainty(self):
        a=cad_geometry.placed_physical_solid(member(polygon(0,2)))
        b=cad_geometry.placed_physical_solid(member(polygon(2,4)))
        self.assertEqual(cad_geometry.classify_solid_pair(a,b,proven_contact=True),'contact')
        with self.assertRaisesRegex(ValueError,'topology is unproved'):
            cad_geometry.classify_solid_pair(a,b)
        with self.assertRaisesRegex(ValueError,'overlap'):
            cad_geometry.classify_solid_pair(a,cad_geometry.placed_physical_solid(member(polygon(1,4))))
        with self.assertRaisesRegex(ValueError,'ambiguous'):
            cad_geometry.classify_solid_pair(a,cad_geometry.placed_physical_solid(member(polygon(2.0000005,4))))


    @unittest.skipUnless(importlib.util.find_spec('cadquery'), 'optional cad-step unavailable')
    def test_selected_canonical_mr_pair_relations(self):
        from msplatform.assembly.factory import assemble
        from msplatform.components.catalog import resolve_component
        from msplatform.assembly.factory import assembly_geometry_members
        from tests.contracts.test_ip_mr_model import current_fixture
        fixture=current_fixture()
        assembly=assemble(fixture['composition'],{k:resolve_component(v) for k,v in fixture['component_requests'].items()})
        snapshot=dict(composition_plan=assembly.composition_plan,components_resolved=assembly.components_resolved,
                      components_source=assembly.components_source)
        members={m['member_id']:m for m in assembly_geometry_members(snapshot) if m['instance_id']=='mrtof'}
        pairs=[('central_ground_electrodes','prism_ground_shields/1'),('central_ground_electrodes','stripe_electrodes/2'),
               ('central_ground_electrodes','stripe_electrodes/3'),('mirror_electrodes/0','mirror_ground_shields/0'),
               ('mirror_electrodes/1','mirror_ground_shields/1'),('prism_electrodes/0','prism_ground_shields/0'),
               ('prism_electrodes/1','prism_ground_shields/1'),('prism_ground_shields/1','stripe_electrodes/0'),
               ('prism_ground_shields/1','stripe_electrodes/1'),('prism_ground_shields/1','stripe_electrodes/2'),
               ('prism_ground_shields/1','stripe_electrodes/3'),('stripe_electrodes/0','stripe_electrodes/2'),
               ('stripe_electrodes/1','stripe_electrodes/3')]
        contacts={('mirror_electrodes/0','mirror_ground_shields/0'),('mirror_electrodes/1','mirror_ground_shields/1')}
        original={};serialized={}
        for left,right in pairs:
            with self.subTest(left=left,right=right):
                a,b=members[left],members[right]
                for name,row in ((left,a),(right,b)):
                    if name not in original:original[name]=cad_geometry.placed_physical_solid(row)
                proof=assembly_geometry._canonical_contact_proof(a,b)
                expected='contact' if (left,right) in contacts else 'separated'
                self.assertEqual(cad_geometry.classify_solid_pair(original[left],original[right],proven_contact=proof),expected)
                if expected=='contact':self.assertTrue(proof)
                else:
                    for name,row in ((left,a),(right,b)):
                        if name not in serialized:
                            serialized[name]=assembly_geometry._serialized_member_solid(row)
                    self.assertEqual(cad_geometry.classify_solid_pair(serialized[left],serialized[right]),'separated')
