"""Pure pulse workbench projection; no native execution."""
import copy
import os
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_tracing_workbench


class AssemblyPulseWorkbenchTests(unittest.TestCase):
    def arguments(self, root):
        def record(name):
            return dict(path=str(root/name), exists=True, bytes=1, sha256='A'*64)
        rows=[]
        for name,origin,size,box in [('background',0,41,[[0,40]]*3),
                                    ('oa',2,9,[[3,9]]*3),('tof',22,9,[[23,29]]*3)]:
            rows.append(dict(role=name,source_record=record(name+'.pa'),
                witness_record=record(name+'.csv'),state_record=record(name+'.json'),
                grid=dict(nx=size,ny=size,nz=size,dx_mm=1.,dy_mm=1.,dz_mm=1.),
                placement=dict(x_mm=origin,y_mm=origin,z_mm=origin,az_deg=0.,el_deg=0.,rt_deg=0.,scale=1.),
                active_box_mm=box,physical_samples=[dict(gu=[1,1,1],potential_v=0.,metal=False)]))
        probes=[dict(label=f'{scope}-{index}',scope=scope,point_mm=[point]*3,
                     expected_instance=index,expected_electrode=False)
                for scope in ('raw_domain','disjoint_interior') for index,point in [(1,15),(2,5),(3,25)]]
        return dict(instances=rows,geometry_identity=record('geometry.json'),source_identity=record('births.h5'),
                    cold_probes=probes,run_directory=root/'run',program='-- explicit Program',
                    native_source_rows=[{}],native_path_resource=root/'native.lua')

    def plan(self,args):
        with patch('msplatform.adapters.simion.tracing_workbench.render_restart_fly2',return_value='particles{coordinates=0}'):
            return plan_assembly_pulse_tracing_workbench(**args)

    def test_exact_three_slot_projection_and_cold_protocol(self):
        with tempfile.TemporaryDirectory() as directory:
            args=self.arguments(Path(directory)); plan=self.plan(args)
            spec=plan.materializations[str(args['run_directory']/'inputs/tracing_iob.lua')]
            self.assertIn('assembly_pulse_tracing_iob',spec)
            self.assertIn('3_instance_seed.iob',spec)
            self.assertIn('cold_static_probes',spec)
            self.assertIn('births.h5',spec)
            self.assertEqual(len(plan.input_copies),1)
            self.assertEqual(len(plan.operations),2)
            self.assertEqual(plan.operations[1]['success_marker'],'ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS')
            self.assertEqual(args['instances'][0].keys(),self.arguments(Path(directory))['instances'][0].keys())
            self.assertFalse(any('refine' in str(op).lower() for op in plan.operations))

    def test_native_path_is_only_an_exact_named_view_of_the_borrowed_pa(self):
        from msplatform.adapters.simion.lua_serialization import lua_value
        from msplatform.execution.run_paths import create_execution_alias, remove_execution_alias
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            root = Path(directory)
            producer = root / 'producer'
            producer.mkdir()
            args = self.arguments(producer)
            row = args['instances'][0]
            pa, surface = producer / 'background.pa', producer / 'background.pa-surf'
            pa.write_bytes(b'carrier'); surface.write_bytes(b'native surface')
            row.update(source_record=file_record(pa), surface_record=file_record(surface))
            if os.name == 'nt':
                powershell = shutil.which('pwsh')
                if not powershell:
                    self.skipTest('PowerShell required for a real Windows junction')
                context = SimpleNamespace(powershell_executable=Path(powershell), execution_root=root / 'exec')
                alias = Path(create_execution_alias(context, producer)['execution_alias'])
                cleanup.callback(remove_execution_alias, context, alias, producer)
            else:
                alias = root / 'alias'
                alias.symlink_to(producer, target_is_directory=True)
                cleanup.callback(alias.unlink)
            args['native_carrier_paths'] = {'background': alias / pa.name}
            with patch('msplatform.adapters.simion.tracing_workbench.lua_value', wraps=lua_value) as encode:
                self.plan(args)
            projected = encode.call_args.args[0]['instances']
            self.assertEqual(projected[0]['path'], str(alias / pa.name))
            self.assertEqual(projected[0]['fractional_surface'], str(alias / surface.name))
            self.assertEqual(projected[0]['source_record'], row['source_record'])
            self.assertEqual(projected[0]['surface_record'], row['surface_record'])
            self.assertEqual(projected[1]['path'], args['instances'][1]['source_record']['path'])
            self.assertNotIn('path', row)

            wrong = root / pa.name
            wrong.write_bytes(pa.read_bytes())
            with self.assertRaisesRegex(ValueError, 'canonical file'):
                self.plan(dict(args, native_carrier_paths={'background': wrong}))
            with self.assertRaisesRegex(ValueError, 'declared roles'):
                self.plan(dict(args, native_carrier_paths={'forged': alias / pa.name}))
            missing_record = copy.deepcopy(args)
            missing_record['instances'][0].pop('surface_record')
            with self.assertRaisesRegex(ValueError, 'has no canonical record'):
                self.plan(missing_record)
            cleanup.close()
            self.assertFalse(alias.exists())
            self.assertEqual(pa.read_bytes(), b'carrier')
            self.assertEqual(surface.read_bytes(), b'native surface')

    def test_one_mirrored_world_slot_uses_shared_builder_and_cold_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            args = self.arguments(Path(directory))
            world = args['instances'][0]
            world.update(role='world', x_mirror=True, active_box_mm=[[-40, 40], [0, 40], [0, 40]])
            args['instances'] = [world]
            args['cold_probes'] = [
                dict(scope='raw_domain', label='metal', point_mm=[-15, 9, 15],
                     expected_instance=1, expected_electrode=True),
                dict(scope='raw_domain', label='vacuum', point_mm=[-15, 15, 15],
                     expected_instance=1, expected_electrode=False),
            ]
            plan = self.plan(args)
            spec = plan.materializations[str(args['run_directory']/'inputs/tracing_iob.lua')]
            self.assertIn('1_instance_seed.iob', spec)
            self.assertIn('x_mirror=true', spec)
            self.assertEqual(len(plan.operations[0]['outputs']), 2)
            self.assertEqual(plan.operations[1]['success_marker'], 'ASSEMBLY_PULSE_TRACING_IOB_REOPEN=PASS')
            bad = copy.deepcopy(args)
            bad['instances'][0]['placement']['x_mm'] = 1
            with self.assertRaisesRegex(ValueError, 'symmetry plane'):
                self.plan(bad)
            args['cold_probes'].pop()
            with self.assertRaisesRegex(ValueError, 'metal and one vacuum'):
                self.plan(args)

    def test_rejects_bad_roles_overlap_grid_companions_identity_and_missing_probe(self):
        with tempfile.TemporaryDirectory() as directory:
            args=self.arguments(Path(directory))
            changes=[lambda a:a['instances'].reverse(),
                     lambda a:a['instances'][2].update(active_box_mm=[[8,25]]*3),
                     lambda a:a['instances'][0]['grid'].update(dx_mm=0),
                     lambda a:a['instances'][0].update(surface_record=dict(path=str(Path(directory)/'wrong.pa-surf'),exists=True,bytes=1,sha256='A'*64)),
                     lambda a:a['geometry_identity'].pop('sha256'),
                     lambda a:a['cold_probes'].pop()]
            for change in changes:
                broken=copy.deepcopy(args);change(broken)
                with self.assertRaises((ValueError,KeyError)):
                    self.plan(broken)

    def test_touching_windows_and_false_disjoint_claim_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            args=self.arguments(Path(directory))
            args['instances'][2]['placement'].update(x_mm=8,y_mm=8,z_mm=8)
            args['instances'][2]['active_box_mm']=[[9,15]]*3
            with self.assertRaisesRegex(ValueError,'overlapping'):
                self.plan(args)
            args=self.arguments(Path(directory))
            args['cold_probes'][3]['point_mm']=[5,5,5]
            with self.assertRaisesRegex(ValueError,'higher-priority'):
                self.plan(args)

    def test_anisotropic_grid_is_not_replaced_by_one_pitch(self):
        with tempfile.TemporaryDirectory() as directory:
            args=self.arguments(Path(directory))
            args['instances'][1]['grid']['dy_mm']=2.
            args['instances'][1]['active_box_mm'][1]=[3,17]
            plan=self.plan(args)
            spec=plan.materializations[str(args['run_directory']/'inputs/tracing_iob.lua')]
            self.assertIn('dy_mm=2',spec)

    def test_exact_outer_faces_cannot_be_used_as_static_selection_probes(self):
        with tempfile.TemporaryDirectory() as directory:
            for face in (0.,40.):
                with self.subTest(face=face):
                    args=self.arguments(Path(directory))
                    args['cold_probes'][0]['point_mm']=[face,15.,15.]
                    with self.assertRaisesRegex(ValueError,'strictly inside'):
                        self.plan(args)

    def test_native_role_keeps_existing_neutral_guards_and_reports_static_scope(self):
        from msplatform.adapters.simion.resources import native_resource_path
        text=native_resource_path('iob_core.lua').read_text()
        self.assertIn('background PA must contain only zero vacuum nodes',text)
        self.assertIn('PROGRAM_INSTANCE_ADJUST=False',text)
        self.assertIn('assembly pulse cold static selection differs',text)
        self.assertIn('nonrefinable collision carrier',text)


if __name__=='__main__':
    unittest.main()
