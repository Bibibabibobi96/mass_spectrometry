"""The ordinary Component STEP route retains the real EI apertures."""
from importlib.resources import files
import importlib.util
import json
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from tests.contracts.test_support.cad_projection import export_assembly_step
from msplatform.components.catalog import resolve_component
from msplatform.compute.cad import plan_step_export


class EIPublicStepGeometryTests(TestCase):
    @skipUnless(importlib.util.find_spec('cadquery'), 'requires real STEP export')
    def test_physical_cathode_anode_with_local_apertures(self):
        import cadquery as cq
        from cadquery.occ_impl.importers.assembly import importStep

        project = 'apertured_tube_electron_impact_ion_source'
        design = json.loads((files('msplatform.components.'+project) / 'config/baseline.json').read_text())
        target = resolve_component(dict(provider_id=project, design=design))
        settings = dict(write_pcurves=True, precision_mode=0)
        plan = plan_step_export(target, format='step', options=dict(representation='physical_solids', **settings))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'one.step'
            export_assembly_step(plan['snapshot'], destination=path, representation='physical_solids',
                                 options=settings)
            assembly = cq.Assembly()
            importStep(assembly, str(path))
        children = assembly.children
        self.assertEqual(len(children), 2)
        for electrode, bounds in [('cathode',(-1.,0.)), ('anode',(100.,101.))]:
            child, = [child for child in children if child.name.endswith('.'+electrode)]
            shape = child.obj.moved(child.loc)
            self.assertAlmostEqual(shape.Volume(), pi*(5**2-2**2), places=6)
            self.assertEqual(len(shape.Solids()), 1)
            self.assertAlmostEqual(shape.BoundingBox().zmin, bounds[0], places=6)
            self.assertAlmostEqual(shape.BoundingBox().zmax, bounds[1], places=6)
            centre_z = sum(bounds)/2
            self.assertFalse(shape.isInside((0., 0., centre_z)))
            self.assertTrue(shape.isInside((3., 0., centre_z)))
