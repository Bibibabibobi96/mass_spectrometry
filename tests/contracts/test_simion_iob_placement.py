"""One native IOB projection over validated proper rigid transforms."""
import copy
import importlib
from pathlib import Path
import unittest
from unittest.mock import patch
from msplatform.adapters.simion.iob_placement import rigid_iob_placement
from msplatform.contracts.rigid_transform import RigidTransform


class IobPlacementTests(unittest.TestCase):
    def test_noncommuting_rotation_and_local_pa_origin_are_applied_once(self):
        rotation=[[.8137976813493739,.09449287120628139,.5734147112880661],
                  [.34202014332566877,.7198463103929543,-.6040227735550536],
                  [-.4698463103929541,.6876717143411119,.5534907929724615]]
        transform=RigidTransform('pa','world',rotation,[11.,17.,23.]).to_contract()
        original=copy.deepcopy(transform);origin=[1.,2.,3.]
        native=rigid_iob_placement(transform,origin_mm=origin)
        for name,value in [('az_deg',30.),('el_deg',20.),('rt_deg',40.)]:
            self.assertAlmostEqual(native[name],value,places=11)
        expected=[sum(rotation[a][k]*origin[k] for k in range(3))+transform['translation_mm'][a] for a in range(3)]
        self.assertEqual([native[k] for k in ('x_mm','y_mm','z_mm')],expected)
        self.assertEqual([native[k] for k in ('scale','ox','oy','oz')],[1.,0.,0.,0.])
        self.assertEqual(transform,original)

    def test_nonproper_and_nonfinite_physical_transforms_are_refused(self):
        valid=RigidTransform.identity('world').to_contract()
        for change in ('reflection','scale','nan','translation'):
            bad=copy.deepcopy(valid)
            if change=='reflection':bad['rotation'][0][0]=-1
            elif change=='scale':bad['rotation'][1][1]=2
            elif change=='nan':bad['rotation'][0][0]=float('nan')
            else:bad['translation_mm'][0]=float('inf')
            with self.subTest(change=change),self.assertRaises(ValueError):rigid_iob_placement(bad)

    def test_old_native_plan_export_is_absent(self):
        native=importlib.import_module('msplatform.backends.simion.native_plans')
        self.assertFalse(hasattr(native,'rigid_iob_placement'))
        with self.assertRaises(ImportError):
            exec('from msplatform.backends.simion.native_plans import rigid_iob_placement',{})
        self.assertEqual(rigid_iob_placement.__module__,'msplatform.adapters.simion.iob_placement')

    def test_actual_scalar_recovery_identity_binds_the_placement_source(self):
        from tests.contracts.test_simion_tracing_execution import TracingExecutionPlanTests
        from msplatform.adapters.simion import iob_placement
        from msplatform.backends.simion.tracing_units import tracing_applicability
        fixture=TracingExecutionPlanTests();fixture.setUp()
        plan=fixture.plan();plan['scalar_field_basis']={'role':'split_off_on_scalar_binding'}
        before=tracing_applicability(plan)
        original=Path.read_bytes;source=Path(iob_placement.__file__).resolve()
        def changed(path):
            data=original(path)
            return data+b'\n# changed placement source\n' if path.resolve()==source else data
        with patch.object(Path,'read_bytes',changed):
            self.assertNotEqual(tracing_applicability(plan),before)

    def test_exact_technical_source_inventory_guards_and_rejects_mutated_copy(self):
        import os
        import tempfile
        from msplatform.adapters.simion import ip_mr_field_transport, iob_placement
        from msplatform.io.manifest_records import freeze_file
        from msplatform.io.manifest_records import file_record, verify_record
        from msplatform.io.file_identity import guarded_file_identity
        paths=ip_mr_field_transport.collision_preparation_source_paths()
        self.assertEqual(paths,{'ip_mr_field_transport':Path(ip_mr_field_transport.__file__).resolve(),
                                'iob_placement':Path(iob_placement.__file__).resolve()})
        with tempfile.TemporaryDirectory() as temporary:
            for name,source in paths.items():
                original=file_record(source,'required_evidence')
                target=Path(temporary)/(name+'.py')
                freeze_file(source,target)
                copied=file_record(target,'required_evidence')
                with guarded_file_identity(source,expected_bytes=original['bytes'],expected_sha256=original['sha256']), \
                     guarded_file_identity(target,expected_bytes=copied['bytes'],expected_sha256=copied['sha256']):
                    if os.name=='nt':
                        with self.assertRaises(PermissionError):
                            with source.open('r+b'):pass
                        with self.assertRaises(PermissionError):
                            with target.open('r+b'):pass
                target.write_bytes(target.read_bytes()+b'\n# changed frozen source\n')
                with self.assertRaises(AssertionError):verify_record('frozen technical source',copied)
                verify_record('original technical source',original)
