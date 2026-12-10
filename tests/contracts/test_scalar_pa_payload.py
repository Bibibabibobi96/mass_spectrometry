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
