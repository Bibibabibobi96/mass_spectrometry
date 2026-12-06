"""Actual overlap and local MR workpoint proofs requiring the CAD-step extra."""
import copy
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import tomllib
import unittest

from msplatform.assembly.factory import assemble
from msplatform.components.catalog import resolve_component
from tests.contracts.test_simion_assembly_local_geometry import LocalGeometryFixture, member
from tests.contracts.test_support.ip_mr_requests import current_fixture

ROOT = Path(__file__).resolve().parents[2]


def setUpModule():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    expected = dict(pin.split("==", 1) for pin in project["optional-dependencies"]["cad-step"])
    try:
        actual = {name: version(name) for name in expected}
    except PackageNotFoundError as error:
        raise RuntimeError(
            "CAD geometry verification requires requirements-cad-step-lock.txt"
        ) from error
    if actual != expected:
        raise RuntimeError("CAD geometry dependency versions differ from the cad-step pins")


class MrLocalAssemblyCadTests(unittest.TestCase):
    def test_real_geometry_and_explicit_software_workpoint_compile(self):
        # Pure geometry/model only; the zero workpoint is a software test input,
        # not an instrument field, refinement, native run or precision claim.
        from msplatform.applications.capability_planning import compile_admitted_simion_geometry as compile_geometry
        from msplatform.adapters.simion.prepared_model import RF_PHYSICS, require_prepared_model
        from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
        author = current_fixture()
        providers = {key: resolve_component(value) for key, value in author['component_requests'].items()}
        assembly = assemble(author['composition'], providers, local_scope=dict(instance_ids=['mrtof'],
            research_scope='software witness discovery', boundary_assumptions='explicit sampled field'))
        fixture = json.loads((ROOT / 'tests/contracts/test_support/mr_local_witnesses.json').read_text(encoding='utf-8'))
        origin, pitch = fixture['domain']['minimum_mm'], fixture['pitch_mm']
        witnesses = [dict(instance_id='mrtof', electrode_group_id=name,
            gu=[round((point[i] - origin[i]) / pitch) for i in range(3)])
            for name, point in fixture['points_mm'].items()]
        numerics = dict(representation='neutral_world_collision', domain=fixture['domain'], pitch_mm=pitch,
            boundary=fixture['boundary'], metal_witnesses=witnesses, void_witnesses=[[0, 0, 0]])
        geometry = compile_geometry(assembly, numerics=numerics)
        self.assertEqual(geometry.frontend_geometry['role'], 'simion_neutral_world_collision_geometry')
        self.assertEqual(len(geometry.frontend_geometry['members']), 24)
        self.assertEqual(len(geometry.frontend_geometry['metal_witnesses']), 22)
        groups = {'mrtof': {name: dict(kind='static', voltage_v=0.) for name in fixture['points_mm']}}
        clock = json.loads((ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.json').read_text(encoding='utf-8'))['release']['clock']
        clock['phase_reference_instrument_time_us'] = 0.
        model = compile_admitted_prepared_model(geometry, assembly.components_resolved,
                                       drive=dict(groups=groups, clock=clock), physics=RF_PHYSICS)
        document = require_prepared_model(model)
        self.assertEqual(document['field_status'], 'not_solved')
        self.assertEqual(document['source_status'], 'not_requested')
        self.assertEqual(len(document['native_drive_rows']), 22)

class LocalGeometryCadTests(LocalGeometryFixture, unittest.TestCase):
    def test_only_proven_true_ground_overlap_is_admitted_for_local_solids(self):
        self.members.append(member('second', 'crossing2', copy.deepcopy(self.members[1]['shape'])))
        voltages = self.options['group_static_voltages'] + [
            dict(instance_id='second', electrode_group_id='crossing2', voltage_v=0)]
        result = self.render(group_static_voltages=voltages)
        self.assertEqual(result['same_static_voltage_overlaps'][0]['voltage_v'], 0)
        for row in voltages:
            row['voltage_v'] = 1
        with self.assertRaisesRegex(ValueError, 'overlap'):
            self.render(group_static_voltages=voltages)
