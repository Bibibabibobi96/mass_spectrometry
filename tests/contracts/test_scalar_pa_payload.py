"""Scalar PA finalization uses the installed shared format authority."""
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.scalar_pa_payload import finalize_scalar_pair
from msplatform.adapters.simion.collision_pa import (
    COLLISION_NOTREFINABLE_FLAG, collision_pa_header, contact_electrode_number, contact_member,
)
from msplatform.adapters.simion.standalone_pa_composition import HEADER, PaHeader


class ScalarPaPayloadTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.v=self.root/'v.pa';self.mask=self.root/'mask.pa'
        self.grid={'dimensions':[3,4,5],'pitch_mm':[.25,.5,1.5],'point_count':60}

    def raw(self,values,mask):
        self.v.write_bytes(bytes(HEADER.size)+b''.join(struct.pack('<d',v) for v in values))
        self.mask.write_bytes(bytes(HEADER.size)+b''.join(struct.pack('<d',v) for v in mask))

    def test_exact_shared_header_x_fastest_and_signed_zero(self):
        values=[float(i-30) for i in range(60)];values[0]=-0.0;valid=[float(i%2) for i in range(60)]
        self.raw(values,valid);before_v=self.v.read_bytes()[HEADER.size:];before_mask=self.mask.read_bytes()[HEADER.size:]
        finalize_scalar_pair(self.v,self.mask,self.grid)
        expected=PaHeader(-2,1,29.0,3,4,5,COLLISION_NOTREFINABLE_FLAG,.25,.5,1.5)
        self.assertEqual(self.v.read_bytes()[:HEADER.size],expected.pack());self.assertEqual(collision_pa_header(self.v),expected)
        self.assertEqual(self.v.read_bytes()[HEADER.size:],before_v);self.assertEqual(self.mask.read_bytes()[HEADER.size:],before_mask)
        self.assertEqual(struct.unpack_from('<Q',self.v.read_bytes(),HEADER.size)[0],1<<63)
        self.assertEqual(collision_pa_header(self.mask).max_voltage,1.0)

    def test_two_z_planes_preserve_existing_grid_contract(self):
        self.grid={'dimensions':[3,3,2],'pitch_mm':[1,1,1],'point_count':18}
        values=[float(i) for i in range(18)]
        self.raw(values,[1.0]*18)
        expected=self.v.read_bytes()[HEADER.size:]
        finalize_scalar_pair(self.v,self.mask,self.grid)
        self.assertEqual(collision_pa_header(self.v).nz,2)
        self.assertEqual(self.v.read_bytes()[HEADER.size:],expected)
        self.assertEqual(collision_pa_header(self.mask).nz,2)

    def test_contact_reads_only_unambiguous_labels_from_actual_collidable_nodes(self):
        carrier = self.root / 'carrier.pa'
        definition = self.root / 'electrodes.pa#'
        head = PaHeader(-2, 1, 100., 3, 3, 2, 0, 1., 1., 1.).pack()
        carrier_values = [0.] * 18
        label_values = [0.] * 18
        carrier_values[1] = carrier_values[4] = 200.  # Both conductors are at 0 V.
        label_values[1], label_values[4], label_values[7] = 217., 229., 245.
        carrier.write_bytes(head + struct.pack('<18d', *carrier_values))
        definition.write_bytes(head + struct.pack('<18d', *label_values))
        self.assertEqual(contact_electrode_number(carrier, definition, (.99, 0., 0.)), 17)
        self.assertEqual(contact_electrode_number(carrier, definition, (1., 1.1, 0.)), 29)
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., .5, 0.)))
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., 2., 0.)))
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., 1., 2.)))
        first = dict(instance_id='input', electrode_group_id='ground', member_id='shield')
        second = dict(instance_id='mirror', electrode_group_id='ground', member_id='entry')
        geometry = dict(electrode_mapping=[dict(first, native_id=17), dict(second, native_id=29)],
                        members=[first, second])
        instance = dict(source_record=dict(path=carrier), placement=dict(x_mm=9., y_mm=0., z_mm=0.),
                        grid=dict(dx_mm=1., dy_mm=1., dz_mm=1.))
        sources = {2: (instance, dict(path=definition), geometry)}
        terminal = dict(instance=2, x_mm=10., y_mm=1.1, z_mm=0.)
        self.assertEqual(contact_member(sources, terminal),
                         dict(component_id='mirror', electrode_id='entry', native_entity_id='29'))
        self.assertIsNone(contact_member(sources, dict(terminal, instance=1)))
        geometry['members'].append(dict(second, member_id='another_plate'))
        self.assertIsNone(contact_member(sources, terminal)['electrode_id'])
        geometry['same_static_voltage_overlaps'] = [dict(first=first, second=second)]
        self.assertIsNone(contact_member(sources, terminal))
        label_values[4] = 0.
        definition.write_bytes(head + struct.pack('<18d', *label_values))
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., 1., 0.)))

    def test_shared_voltage_contact_is_local_to_the_collidable_nodes(self):
        carrier = self.root / 'carrier.pa'
        definition = self.root / 'electrodes.pa#'
        header = PaHeader(-2, 1, 100., 3, 3, 2, 0, 1., 1., 1.).pack()
        collision, labels = [0.] * 18, [0.] * 18
        for index in (1, 4):
            collision[index], labels[index] = 200., 226.
        carrier.write_bytes(header + struct.pack('<18d', *collision))
        definition.write_bytes(header + struct.pack('<18d', *labels))
        pose = dict(schema_version=1, role='rigid_transform', from_frame_id='component', to_frame_id='assembly',
                    rotation=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], translation_mm=[9, 0, 0])

        def member(component, group, name, center):
            return dict(instance_id=component, electrode_group_id=group, member_id=name, transform=pose,
                        representation_role='physical_solid',
                        shape=dict(kind='box', center_mm=center, size_mm=[.5, .5, .5]))

        shield = member('tof', 'ground', 'shield', [1., 0., 0.])
        plate = member('tof', 'ground', 'plate', [1., 1., 0.])
        neighbor = member('oa', 'ground', 'neighbor', [1., 1., 0.])
        geometry = dict(domain=dict(frame_id='assembly'),
                        electrode_mapping=[dict(instance_id='tof', electrode_group_id='ground', native_id=26)],
                        members=[shield, plate], physical_members=[shield, plate],
                        ideal_surface_projection=[dict(native_id=26)])
        instance = dict(source_record=dict(path=carrier), placement=dict(x_mm=9., y_mm=0., z_mm=0.),
                        grid=dict(dx_mm=1., dy_mm=1., dz_mm=1.))
        sources = {2: (instance, dict(path=definition), geometry)}

        def identify(y):
            return contact_member(sources, dict(instance=2, x_mm=9.9, y_mm=y, z_mm=0.))

        self.assertEqual(identify(0.)['electrode_id'], 'shield')
        self.assertEqual(identify(1.)['electrode_id'], 'plate')
        self.assertEqual(identify(.5),
                         dict(component_id='tof', electrode_id=None, native_entity_id='26'))
        geometry['same_static_voltage_overlaps'] = [dict(first=plate, second=neighbor)]
        geometry['members'].append(neighbor)
        geometry['physical_members'].append(neighbor)
        self.assertIsNone(identify(1.))
        self.assertEqual(identify(0.)['electrode_id'], 'shield')

    def test_x_mirrored_contact_requires_bound_symmetry_and_unique_occupancy_label(self):
        carrier, definition = self.root / 'mirror.pa', self.root / 'mirror.pa#'
        payload = [0.] * 18
        labels = [0.] * 18
        payload[1] = payload[4] = 200.
        labels[1], labels[4] = 225., 217.

        def write(path, values, flags, symmetry=1):
            header = PaHeader(-2, symmetry, 100., 3, 3, 2, flags, .5, 1., 1.)
            path.write_bytes(header.pack() + struct.pack('<18d', *values))

        write(carrier, payload, COLLISION_NOTREFINABLE_FLAG | 1)
        write(definition, labels, 1)
        for x in (-1., 1.):
            self.assertEqual(contact_electrode_number(carrier, definition, (x, 0., 0.), x_mirror=True), 25)
        self.assertIsNone(contact_electrode_number(carrier, definition, (-1., .5, 0.), x_mirror=True))
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., 0., 0.)))
        self.assertIsNone(contact_electrode_number(carrier, definition, (-2.1, 0., 0.), x_mirror=True))

        member = dict(instance_id='mr', electrode_group_id='detector', member_id='detector')
        geometry = dict(electrode_mapping=[dict(member, native_id=25)], members=[member])
        placement = dict(x_mm=0., y_mm=4., z_mm=5., az_deg=0., el_deg=0., rt_deg=0., scale=1.)
        instance = dict(source_record=dict(path=carrier), placement=placement, x_mirror=True,
                        grid=dict(dx_mm=.5, dy_mm=1., dz_mm=1.))
        source = {1: (instance, dict(path=definition), geometry)}
        terminal = dict(instance=1, x_mm=-.5, y_mm=4., z_mm=5.)
        self.assertEqual(contact_member(source, terminal),
                         dict(component_id='mr', electrode_id='detector', native_entity_id='25'))
        for field, value in (('x_mm', 1.), ('az_deg', 90.), ('scale', 2.)):
            with self.subTest(field=field):
                instance['placement'] = dict(placement, **{field: value})
                self.assertIsNone(contact_member(source, terminal))

        for flags in (0, 2, 3, 4, 5):
            with self.subTest(flags=flags):
                write(definition, labels, flags)
                self.assertIsNone(contact_electrode_number(carrier, definition, (-1., 0., 0.), x_mirror=True))
        write(carrier, payload, 2)
        write(definition, labels, 2)
        self.assertIsNone(contact_electrode_number(carrier, definition, (1., 0., 0.), x_mirror=True))
        write(carrier, payload, 1, symmetry=0)
        write(definition, labels, 1, symmetry=0)
        with self.assertRaisesRegex(ValueError, 'invalid ordinary collision occupancy'):
            contact_electrode_number(carrier, definition, (-1., 0., 0.), x_mirror=True)

    def test_zero_values_choose_positive_header_maximum(self):
        self.raw([0.0]*60,[0.0]*60);finalize_scalar_pair(self.v,self.mask,self.grid)
        self.assertEqual(collision_pa_header(self.v).max_voltage,1.0)

    def test_invalid_payloads_refuse_without_any_header_change(self):
        for failure in ('nonfinite','bad_mask','truncated','trailing','already_finalized','bad_grid'):
            with self.subTest(failure=failure):
                values=[0.0]*60;mask=[1.0]*60
                if failure=='nonfinite':values[-1]=math.nan
                if failure=='bad_mask':mask[-1]=.5
                self.raw(values,mask)
                if failure=='truncated':self.mask.write_bytes(self.mask.read_bytes()[:-1])
                if failure=='trailing':self.mask.write_bytes(self.mask.read_bytes()+b'x')
                if failure=='already_finalized':self.v.write_bytes(b'X'+self.v.read_bytes()[1:])
                grid=dict(self.grid)
                if failure=='bad_grid':grid['point_count']=59
                before=(self.v.read_bytes(),self.mask.read_bytes())
                with self.assertRaises(ValueError):finalize_scalar_pair(self.v,self.mask,grid)
                self.assertEqual((self.v.read_bytes(),self.mask.read_bytes()),before)

    def test_write_error_preserves_original_exception_and_unmodified_second_header(self):
        self.raw([0.0]*60,[1.0]*60);failure=OSError('synthetic encoder write failure')
        with patch.object(PaHeader,'pack',side_effect=failure):
            with self.assertRaises(OSError) as caught:finalize_scalar_pair(self.v,self.mask,self.grid)
        self.assertIs(caught.exception,failure);self.assertEqual(self.mask.read_bytes()[:HEADER.size],bytes(HEADER.size))

    def test_multigrid_later_failure_does_not_hide_completed_first_or_change_bad_pair(self):
        self.raw([2.0]*60,[1.0]*60);finalize_scalar_pair(self.v,self.mask,self.grid);first=self.v.read_bytes()
        other=self.root/'other';other.mkdir();p=other/'v.pa';m=other/'mask.pa';p.write_bytes(bytes(HEADER.size)+struct.pack('<60d',*([3.0]*60)));m.write_bytes(bytes(HEADER.size)+struct.pack('<60d',*([2.0]*60)))
        with self.assertRaisesRegex(ValueError,'zero or one'):finalize_scalar_pair(p,m,self.grid)
        self.assertEqual(self.v.read_bytes(),first);self.assertEqual(p.read_bytes()[:HEADER.size],bytes(HEADER.size))
