"""Check the precision of Wehnelt axisymmetric geometry without vendor tools."""
from importlib.resources import files
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.geometry_profiles import (
    resolve_declared_filament,
    resolve_electrode_profiles,
)


class WehneltCadProfileTests(TestCase):
    def setUp(self):
        package = 'msplatform.components.transverse_helical_filament_wehnelt_electron_gun'
        self.design = json.loads((files(package) / 'config/baseline.json').read_text())

    def test_only_declared_helix_values_are_resolved(self):
        spec = resolve_declared_filament(self.design)
        self.assertEqual(spec['axis'], [1, 0, 0])
        self.assertEqual(spec['start_axis_center_mm'], [-.5, 0., .9])
        self.assertEqual(spec['handedness'], 'right_handed')
        self.assertNotIn('start_radial_direction', spec)
        self.assertNotIn('end_caps', spec)

    @skipUnless(importlib.util.find_spec('cadquery'), 'requires CAD kernel')
    def test_actual_reopened_parts_have_true_rim_chamfers(self):
        import cadquery as cq
        from msplatform.adapters.cadquery.geometry import _shape

        profiles = resolve_electrode_profiles(self.design)
        checks = {
            'wehnelt': ([-.5, 2.], 4., [(3.95, -.48, False), (3.95, -.42, True),
                                     (1.05, 1.52, False), (1.05, 1.58, True),
                                     (1.25, .5, False), (1.75, .5, True)]),
            'anode': ([14., 15.], 8., [(7.95, 14.02, False), (7.95, 14.08, True),
                                      (1.55, 14.02, False), (1.55, 14.08, True)]),
        }
        with TemporaryDirectory() as directory:
            for key, (axial, radius, probes) in checks.items():
                shape = _shape(cq, profiles[key])
                step = Path(directory) / f'{key}.step'
                shape.exportStep(str(step))
                shape = cq.importers.importStep(str(step)).val()
                self.assertEqual(len(shape.Solids()), 1)
                self.assertEqual(sum(face.geomType() == 'CONE' for face in shape.Faces()), 4)
                self.assertAlmostEqual(shape.BoundingBox().xmax, radius, places=6)
                self.assertAlmostEqual(shape.BoundingBox().zmin, axial[0], places=6)
                self.assertAlmostEqual(shape.BoundingBox().zmax, axial[1], places=6)
                for r, z, is_inside in probes:
                    self.assertEqual(shape.isInside((r, 0, z)), is_inside, (key, r, z))

    @skipUnless(importlib.util.find_spec('cadquery'), 'requires CAD kernel')
    def test_complete_public_component_cold_reopens_with_circular_axial_caps(self):
        import math
        import cadquery as cq
        from cadquery.occ_impl.importers.assembly import importStep
        from tests.contracts.test_support.cad_projection import export_assembly_step, inspect_assembly_step
        from msplatform.components.catalog import resolve_component
        from msplatform.compute.cad import CadExportRequest, plan_step_export

        project = self.design['project_id']
        component = resolve_component(dict(provider_id=project, design=self.design))
        settings = dict(write_pcurves=True, precision_mode=0)
        request = CadExportRequest(component, 'step', dict(representation='physical_solids', **settings))
        plan = plan_step_export(request.assembly, format=request.format, options=request.options)
        with TemporaryDirectory() as directory:
            step = Path(directory)/'one.step'
            projected = export_assembly_step(plan['snapshot'], destination=step,
                                             representation='physical_solids', options=settings)
            cold = cq.Assembly()
            importStep(cold, str(step))
            self.assertEqual(len(list(Path(directory).glob('*.step'))), 1)
            report = dict(schema_version=1, role='owned_assembly_step_export', projection=projected)
            self.assertEqual(inspect_assembly_step(step, assembly=plan['snapshot'],
                                                 export_report=report)['status'], 'consistent')
        self.assertEqual({child.name.rsplit('.',1)[-1] for child in cold.children},
                         {'anode','cathode_filament','wehnelt'})
        child, = [child for child in cold.children if child.name.endswith('.cathode_filament')]
        coil = child.obj.moved(child.loc)
        caps = sorted((face for face in coil.Faces() if face.geomType()=='PLANE'), key=lambda face:face.Center().x)
        self.assertEqual(len(coil.Solids()), 1)
        self.assertEqual(len(caps), 2)
        for cap,x in zip(caps,[-.5,.5],strict=True):
            self.assertAlmostEqual(cap.Area(), math.pi*.05**2, places=7)
            self.assertAlmostEqual(abs(cap.normalAt().y), 1., places=7)
            self.assertAlmostEqual(cap.Center().x, x, places=7)
            self.assertAlmostEqual(cap.Center().z, 1.2, places=7)
        with self.assertRaisesRegex(ValueError, 'orthonormal'):
            from msplatform.components.cad_geometry import _validate_shape
            shape = component.resolved_design['shapes']['cathode']
            shape['start_radial_direction'] = [1,0,0]
            _validate_shape(shape)

    @skipUnless(importlib.util.find_spec('cadquery'), 'requires CAD kernel')
    def test_wehnelt_assembly_moves_filament_geometry_exactly_once(self):
        import cadquery as cq
        from cadquery.occ_impl.importers.assembly import importStep
        from tests.contracts.test_support.cad_projection import export_assembly_step
        from msplatform.assembly.factory import assemble
        from msplatform.components.catalog import resolve_component
        from msplatform.compute.cad import plan_step_export
        from msplatform.contracts.rigid_transform import RigidTransform

        project = self.design['project_id']
        component = resolve_component(dict(provider_id=project, design=self.design))
        world='whole_instrument'
        transform = RigidTransform(component.assembly_interface['local_frame_id'], world,
                                   ((0,-1,0),(1,0,0),(0,0,1)), (3.,4.,5.))
        composition = dict(schema_version=5, role='assembly_composition', assembly_definition_id='wehnelt_cad_geometry',
            assembly_frame_id=world, position_tolerance_mm=1e-8,
            angular_tolerance_rad=1e-8, instances=[dict(instance_id='gun', component_id=project,
                                                       transform=transform.to_contract())], connections=[], containments=[])
        settings = dict(write_pcurves=True,precision_mode=0)
        assembly = assemble(composition,{'gun':component})
        planned = plan_step_export(assembly,format='step',options=dict(representation='physical_solids',**settings))
        with TemporaryDirectory() as root:
            step=Path(root)/'assembly.step'
            export_assembly_step(planned['snapshot'],destination=step,representation='physical_solids',
                                 options=settings)
            cold=cq.Assembly()
            importStep(cold,str(step))
        group,=cold.children
        self.assertEqual(group.name,'component.gun')
        filament,=[child for child in group.children if child.name.endswith('.cathode_filament')]
        shape=filament.obj.moved(group.loc * filament.loc)
        caps=sorted((face.Center().toTuple() for face in shape.Faces() if face.geomType()=='PLANE'), key=lambda a:a[1])
        for actual,expected in zip(caps,[(3.,3.5,6.2),(3.,4.5,6.2)],strict=True):
            for axis,target in zip(actual,expected,strict=True):
                self.assertAlmostEqual(axis,target,places=7)
