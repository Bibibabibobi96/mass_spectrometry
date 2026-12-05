"""Explicit three-zone author input and physical projection contracts."""
import copy
import json
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path

from msplatform.applications import oa_three_zone_design as app
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource, OuterGeometry, derive_three_zone_state

ROOT = Path(__file__).resolve().parents[4]
WORKING_POINT = ROOT / 'src/msplatform/components/single_reflection_oa_tof/config/experiments/three_zone_working_point.json'

class WorkingPointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'working_point.json'
        self.author = json.loads(WORKING_POINT.read_text(encoding='utf-8'))
        self.write()

    def write(self):
        self.path.write_text(json.dumps(self.author),encoding='utf-8')

    def test_explicit_point_derives_same_fields_and_planes(self):
        out=app.compile_working_point_design(self.path)
        a=self.author; f=a['source']; o=a['outer']; inner=a['inner']
        source=AffineSource.from_velocity(mass_to_charge_th=f['mass_to_charge_th'],center_extraction_position_mm=f['center_x_mm'],center_velocity_m_per_s=f['center_velocity_m_per_s'],velocity_slope_m_per_s_per_mm=f['velocity_slope_m_per_s_per_mm'])
        state=derive_three_zone_state(source,OuterGeometry(o['d1_mm'],o['l23_mm'],o['lambda'],o['delta_v1_v'],f['nominal_energy_per_charge_v']),inner['eta'])
        self.assertEqual(list(out['accelerator_physics']['fields_v_per_mm'].values()),[state.field1_v_per_mm,state.field2_v_per_mm,state.field3_v_per_mm])
        self.assertEqual(list(out['accelerator_topology']['potentials_v'].values()),[state.repeller_v,state.grid1_v,state.grid2_v,state.exit_v])
        planes=out['accelerator_topology']['planes_global_z_mm']; lengths=out['accelerator_physics']['lengths_mm']
        for left,right,key in [('repeller','intermediate1','d1'),('intermediate1','intermediate2','d2'),('intermediate2','exit','d3')]:
            self.assertAlmostEqual(planes[right]-planes[left],lengths[key])
        self.assertEqual(out['scientific_qualification'],'not_granted')
        self.assertEqual((type(out['schema_version']),out['schema_version'],out['owner_kind'],out['owner_id']),
                         (int,3,'assembly','instrument_assembly'))
        self.assertNotIn('project_id',out)
        self.assertNotIn('t5_evidence',out)
        validate_schema(out,'oa_three_zone_resolved_design.schema.json')

    def test_strict_input_and_old_role_rejected(self):
        original=copy.deepcopy(self.author)
        for change in (lambda a:a.update(t5_receipt={}),lambda a:a['outer'].update(d1_mm=-1),lambda a:a['inner'].pop('eta'),lambda a:a['source'].update(charge_sign=-1)):
            self.author=copy.deepcopy(original);change(self.author);self.write()
            with self.assertRaises((ValueError,TypeError)):
                app.compile_working_point_design(self.path)
        self.assertFalse(hasattr(app,'compile_t5_resolved_design'))

    def test_exclusive_output_and_identity(self):
        output=Path(self.tmp.name)/'out.json';before=self.path.read_bytes()
        doc=app.write_working_point_design(self.path,output)
        self.assertEqual(json.loads(output.read_text(encoding='utf-8')),doc)
        with self.assertRaises(FileExistsError):app.write_working_point_design(self.path,output)
        self.assertEqual(self.path.read_bytes(),before)
        old=dict(doc,derivation_method='T5_FROZEN_PRIMARY_AND_BRANCH_V2')
        with self.assertRaises(ValueError):validate_schema(old,'oa_three_zone_resolved_design.schema.json')

    def test_public_cli_explicit_and_old_flags_rejected(self):
        output=Path(self.tmp.name)/'cli.json'
        command=[sys.executable,'-I','-m','msplatform','oa-three-zone-design','--working-point',str(self.path),'--output',str(output)]
        result=subprocess.run(command,cwd=self.tmp.name,capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        document=json.loads(output.read_text(encoding='utf-8'))
        self.assertEqual(document['derivation_method'],'EXPLICIT_WORKING_POINT_V2')
        self.assertEqual((document['schema_version'],document['owner_kind'],document['owner_id']),
                         (3,'assembly','instrument_assembly'))
        self.assertNotIn('project_id',document)
        old=subprocess.run([sys.executable,'-I','-m','msplatform','oa-three-zone-design','--campaign',str(self.path),'--t5-receipt',str(self.path),'--output',str(output)],cwd=self.tmp.name,capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertNotEqual(old.returncode,0)

    def test_explicit_design_consumed_by_real_layout_and_old_rejected(self):
        from msplatform.components.single_reflection_oa_tof.layout import _compile_three_zone_design
        from msplatform.io.file_identity import file_sha256
        cfg=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'
        base=json.loads((cfg/'resolved_geometry.json').read_text(encoding='utf-8'))
        profile=json.loads((cfg/'single_flight_layout_profiles.json').read_text(encoding='utf-8'))['profiles'][0]
        catalog=json.loads((cfg/'design_variables.json').read_text(encoding='utf-8'))
        output=Path(self.tmp.name)/'design.json'; design=app.write_working_point_design(self.path,output)
        binding={'path':str(output),'sha256':file_sha256(output)}
        geometry,receipt=_compile_three_zone_design(base,profile,design,binding,design_catalog=catalog)
        self.assertEqual(geometry['accelerator_topology']['planes_global_z_mm'],design['accelerator_topology']['planes_global_z_mm'])
        self.assertEqual(geometry['accelerator_topology']['potentials_v'],design['accelerator_topology']['potentials_v'])
        self.assertEqual(receipt['source_working_point_sha256'],file_sha256(self.path))
        old=dict(design,derivation_method='T5_FROZEN_PRIMARY_AND_BRANCH_V2')
        with self.assertRaises(ValueError):
            _compile_three_zone_design(base,profile,old,binding,design_catalog=catalog)

    def test_both_direct_current_readers_reject_old_v2_and_wrong_owner(self):
        from msplatform.assembly.models.oa_tof.physical_control import _base_values
        from msplatform.components.single_reflection_oa_tof.layout import _compile_three_zone_design
        from msplatform.io.file_identity import file_sha256

        cfg=ROOT/'src/msplatform/components/single_reflection_oa_tof/config'
        base=json.loads((cfg/'resolved_geometry.json').read_bytes())
        profile=json.loads((cfg/'single_flight_layout_profiles.json').read_bytes())['profiles'][0]
        catalog=json.loads((cfg/'design_variables.json').read_bytes())
        output=Path(self.tmp.name)/'bound-resolved.json'
        design=app.write_working_point_design(self.path,output)
        binding={'path':str(output),'sha256':file_sha256(output)}
        def layout(record):
            return _compile_three_zone_design(base,profile,record,binding,design_catalog=catalog)
        _base_values(design)
        layout(design)

        v2={k:v for k,v in design.items() if k not in ('owner_kind','owner_id')}
        v2.update(schema_version=2,project_id='single_reflection_oa_tof_mass_analyzer')
        for reader in (_base_values,layout):
            for bad in (v2,dict(design,schema_version=3.0),
                        dict(design,owner_kind='component'),dict(design,owner_id='single_reflection_tof'),
                        dict(design,project_id='single_reflection_oa_tof_mass_analyzer')):
                with self.subTest(reader=reader.__name__,bad=bad), self.assertRaises(ValueError):
                    reader(bad)
