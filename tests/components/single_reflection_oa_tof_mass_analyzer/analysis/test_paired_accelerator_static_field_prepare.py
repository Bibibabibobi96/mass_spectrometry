"""Pure contract tests for the OA-only paired static-field preparation."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.components.single_reflection_oa_tof.accelerator_geometry import resolve_accelerator_geometry
from msplatform.adapters.simion.accelerator_projection import project_side_opening
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.components.single_reflection_oa_tof.assembly_interface import resolve_assembly_interface
from msplatform.applications.paired_static_preparation import prepare


def three_zone_fixture() -> dict:
    """Read exact inert pre-migration physical input; never invoke old authoring."""
    return json.loads((Path(__file__).with_name("test_support") /
                       "paired_static_bvp_witness.json").read_text(encoding="utf-8"))["oatof_resolved"]


def reframe_parent(plan, *, rotation=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)), translation=(0.,0.,0.)):
    composition = copy.deepcopy(plan["composition"])
    parent = RigidTransform(composition["assembly_frame_id"], "laboratory", rotation, translation)
    composition["assembly_frame_id"] = parent.to_frame_id
    for instance in composition["instances"]:
        instance["transform"] = RigidTransform.from_contract(instance["transform"]).then(parent).to_contract()
    return compile_assembly_layout(composition, plan["components"], local_scope=plan.get("local_scope"))


def _record(path: Path) -> dict[str, object]:
    data = path.read_bytes()
    return {"path": str(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest().upper()}


class PairedAcceleratorStaticFieldPrepareTests(unittest.TestCase):
    def _request(self, root: Path) -> dict:
        oatof = three_zone_fixture()
        projection = resolve_accelerator_geometry(oatof, variant_id="three_zone_square").local_region
        outer_half = projection["shield_outer_width_mm"] / 2.0
        clearance = 0.2
        box = {
            "x_min": projection["axis_x_mm"] - outer_half - clearance - 10.0,
            "x_max": projection["axis_x_mm"] + outer_half + clearance + 10.0,
            "y_min": -outer_half - clearance - 10.0,
            "y_max": outer_half + clearance + 10.0,
            "z_min": projection["shield_back_z_mm"] - clearance - 10.0,
            "z_max": projection["grid2_z_mm"] + clearance + 10.0,
        }
        # A 0.1 mm grid preserves the explicitly declared box without rounding.
        box = {key: round(value, 1) for key, value in box.items()}
        provider = resolve_accelerator_geometry(oatof, variant_id="three_zone_square")
        opening = dict(center_mm=[projection["negative_x_face_mm"], 0., projection["repeller_front_z_mm"]+2.],
                       width_mm=1., height_mm=4.)
        cells = dict(x=.2,y=.2,z=.2)
        origin = {axis:box[f"{axis}_min"] for axis in "xyz"}
        project_side_opening(provider.local_region,side_opening=opening,cell_mm_xyz=cells,pa_origin_mm=origin)
        interface = resolve_assembly_interface(oatof,projection=provider,geometry_profile_id=None,schema_version=3)
        # The independent inert peer retains the parent layout; no particle
        # transport is authored. Only oaTOF is selected for this field comparison.
        peer = copy.deepcopy(interface)
        peer["project_id"] = "test_upstream"
        pose = RigidTransform("oatof_global","oatof_global",((-1.,0.,0.),(0.,-1.,0.),(0.,0.,1.)),
                              (2*opening["center_mm"][0],0.,0.)).to_contract()
        composition = dict(schema_version=3,role="assembly_composition",integration_id="instrument_assembly",
            assembly_frame_id="oatof_global",position_tolerance_mm=1e-8,angular_tolerance_rad=1e-8,
            instances=[dict(instance_id="peer",project_id="test_upstream",transform=pose),
                       dict(instance_id="oatof",project_id="single_reflection_oa_tof_mass_analyzer",transform=RigidTransform.identity("oatof_global").to_contract())],
            connections=[])
        frontend = dict(composition_plan=compile_assembly_layout(composition,dict(peer=peer,oatof=interface)),
            accelerator_projection=provider.local_region,numerical_domains=dict(parent=dict(cell_mm_xyz=cells,instance_origin_mm=origin)),
            electrode_bindings=dict(oatof=dict(common_ground=1,accelerator_repeller=2,accelerator_intermediate_grid_1=3,
                accelerator_intermediate_grid_2=4,accelerator_exit_grid=5,
                **{f"accelerator_ring_{index:04d}": index + 5 for index in range(1, 21)})))
        paths = {
            "parent_manifest": root / "parent_manifest.json",
            "frontend_geometry": root / "frontend_geometry.json",
            "oatof_resolved": root / "oatof_resolved.json",
        }
        paths["frontend_geometry"].write_text(json.dumps(frontend) + "\n", encoding="utf-8", newline="\n")
        paths["oatof_resolved"].write_text(json.dumps(oatof) + "\n", encoding="utf-8", newline="\n")
        paths["parent_manifest"].write_text(json.dumps(dict(role="simulation_run_manifest",status="success",
            inputs={key:_record(paths[key]) for key in ("frontend_geometry","oatof_resolved")},outputs=[]))+"\n",encoding="utf-8")
        first_gap = (projection["grid1_z_mm"] + projection["ring_z_mm"][0]) / 2.0
        second_gap = (projection["ring_z_mm"][0] + projection["ring_z_mm"][1]) / 2.0
        return {
            "schema_version": 2,
            "role": "oatof_paired_accelerator_static_field_request",
            "source_records": {name: _record(path) for name, path in paths.items()},
            "accelerator_variant": "three_zone_square",
            "numerical_domain": {
                "pa_bounds_mm": box,
                "cell_mm_xyz": {"x": 0.1, "y": 0.1, "z": 0.1},
                "boundary_policy": "native_zero_neumann",
                "comsol_outer_boundary": "zero_charge",
                "comsol_mesh": {"global_automatic_level": 6,
                    "electrode_boundary_maximum_element_size_mm": 0.5, "electrode_boundary_growth_rate": 1.4},
            },
            "clearance_policy": {"metal_clearance_mm": clearance, "sheet_clearance_mm": clearance},
            "sample_points": [
                {"point_id": 11, "x_mm": projection["axis_x_mm"], "y_mm": 0.0, "z_mm": first_gap},
                {"point_id": 12, "x_mm": projection["axis_x_mm"], "y_mm": 0.0, "z_mm": second_gap},
            ],
        }

    def _write_request(self, root: Path, request: dict) -> Path:
        path = root / "request.json"
        path.write_text(json.dumps(request) + "\n", encoding="utf-8", newline="\n")
        return path

    def _rewrite_frontend(self, request, change):
        path=Path(request["source_records"]["frontend_geometry"]["path"])
        frontend=json.loads(path.read_text())
        change(frontend)
        path.write_text(json.dumps(frontend)+"\n",encoding="utf-8")
        request["source_records"]["frontend_geometry"]=_record(path)
        manifest_path=Path(request["source_records"]["parent_manifest"]["path"])
        manifest=json.loads(manifest_path.read_text())
        manifest["inputs"]["frontend_geometry"]=_record(path)
        manifest_path.write_text(json.dumps(manifest)+"\n",encoding="utf-8")
        request["source_records"]["parent_manifest"]=_record(manifest_path)

    def _current(self, root):
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        reference={"manifest":{"path":"fixture-manifest","bytes":1,"sha256":"0"*64},"product_id":"model"}
        request,model_path=current_prepared_fixture(root,reference)
        return request,model_path,reference

    def _prepare_current(self, root, request, model_path, reference, name="output"):
        return prepare(self._write_request(root,request),root/name,prepared_model_path=model_path,prepared_model_reference=reference)

    def test_compiles_only_oa_physical_geometry_and_same_comsol_voltage_table(self):
        from msplatform.adapters.comsol.paired_static_model import paired_comsol_inputs
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            original=model_path.read_bytes();model=json.loads(original)
            with patch("subprocess.Popen",side_effect=AssertionError("no native solver")), \
                    patch("msplatform.adapters.simion.rf_geometry.render_physical_gem",side_effect=AssertionError("OA-only")):
                plan=self._prepare_current(root,request,model_path,reference)
            oa=model['geometry']['frontend_geometry']['oa_instance_id'];native=plan['native_geometry_compilation']
            geometry=json.loads(Path(native['geometry_record']['path']).read_text())
            gem=Path(native['gem_record']['path']).read_text()
            self.assertIn('pa_define(',gem);self.assertNotIn('cylinder(',gem)
            self.assertEqual(geometry['composition_plan']['scope']['instance_ids'],[oa])
            self.assertNotIn('downstream_pa_instances',geometry)
            self.assertEqual(native['grid']['bounds_mm'],request['numerical_domain']['pa_bounds_mm'])
            self.assertEqual(geometry['accelerator_projection'],plan['accelerator_geometry'])
            self.assertEqual(native['electrode_bindings'],geometry['electrode_bindings'])
            self.assertEqual(plan['static_on_electrode_voltages_v'],model['electrical_projection']['accelerator_on'])
            self.assertEqual(len(plan['static_on_electrode_voltages_v']),25)
            self.assertEqual(plan['sample_points']['count'],2)
            self.assertEqual(plan['numerical_domain']['boundary_policy'],'native_zero_neumann')
            self.assertEqual(plan['numerical_domain']['comsol_outer_boundary'],'zero_charge')
            self.assertEqual(paired_comsol_inputs(plan)['role_voltages']['accelerator_repeller'],2140.)
            self.assertEqual(model_path.read_bytes(),original)
            points=(root/'output/paired_accelerator_field_points.csv').read_text(encoding='utf8')
            self.assertTrue(points.startswith('point_id,x_mm,y_mm,z_mm\n11,'))

    def test_explicit_boundary_mesh_and_grid_contract_rejects_invalid_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            meshes=[];valid=request['numerical_domain']['comsol_mesh']
            for name,values in (('global_automatic_level',(True,0,10,6.0)),
                ('electrode_boundary_maximum_element_size_mm',(True,0.,-1.,float('inf'))),
                ('electrode_boundary_growth_rate',(True,0.,.99,-1.,float('nan')))):
                meshes.extend({**valid,name:value} for value in values)
            meshes.extend({key:value for key,value in valid.items() if key!=missing} for missing in valid)
            meshes.append({**valid,'undeclared':1})
            for index,mesh in enumerate(meshes):
                changed=copy.deepcopy(request);changed['numerical_domain']['comsol_mesh']=mesh
                with self.subTest(mesh=mesh),self.assertRaises(ValueError):
                    self._prepare_current(root,changed,model_path,reference,'invalid'+str(index))
                self.assertFalse((root/('invalid'+str(index))).exists())
            for key,value in (('boundary_policy','grounded'),('comsol_outer_boundary','dirichlet')):
                changed=copy.deepcopy(request);changed['numerical_domain'][key]=value
                with self.subTest(boundary=key),self.assertRaises(ValueError):
                    self._prepare_current(root,changed,model_path,reference,'bad_boundary')
            for version in (1,2,True):
                changed=copy.deepcopy(request);changed['schema_version']=version
                with self.subTest(schema=version),self.assertRaises(ValueError):
                    self._prepare_current(root,changed,model_path,reference,'old_request')

    def test_grid_change_preserves_actual_opening_and_local_geometry(self):
        from msplatform.adapters.comsol.paired_static_model import paired_comsol_inputs
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            first=self._prepare_current(root,request,model_path,reference,'fine')
            changed=copy.deepcopy(request);changed['numerical_domain']['cell_mm_xyz']={axis:.2 for axis in 'xyz'}
            second=self._prepare_current(root,changed,model_path,reference,'coarse')
            a=first['accelerator_geometry']['accelerator_port_aperture_discretization']
            b=second['accelerator_geometry']['accelerator_port_aperture_discretization']
            self.assertEqual((a['mechanical_width_mm'],a['mechanical_height_mm']),(3.,2.8))
            self.assertEqual((b['mechanical_width_mm'],b['mechanical_height_mm']),(3.,2.8))
            self.assertEqual(a['cell_mm_xyz'],request['numerical_domain']['cell_mm_xyz'])
            self.assertEqual(b['cell_mm_xyz'],changed['numerical_domain']['cell_mm_xyz'])
            self.assertEqual(paired_comsol_inputs(first),paired_comsol_inputs(second))
            self.assertEqual(first['static_on_electrode_voltages_v'],second['static_on_electrode_voltages_v'])

    def test_ideal_sheets_metal_and_clipped_box_are_not_vacuum_samples(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            model=json.loads(model_path.read_text());geometry=model['components_resolved']['oa']['geometry']
            for name,z in [('grid1',geometry['grid1_z_mm']),('intermediate2',geometry['intermediate2_z_mm']),
                           ('exit',geometry['grid2_z_mm']),('repeller',geometry['repeller_front_z_mm']-.5*geometry['repeller_thickness_mm']),
                           ('backshield',geometry['shield_back_z_mm']+.5*geometry['shield_wall_mm'])]:
                changed=copy.deepcopy(request);changed['sample_points'][0]['z_mm']=z
                with self.subTest(surface=name),self.assertRaises(ValueError):
                    self._prepare_current(root,changed,model_path,reference,'bad_'+name)
                self.assertFalse((root/('bad_'+name)).exists())
            changed=copy.deepcopy(request);changed['numerical_domain']['pa_bounds_mm']['x_min']+=100.
            with self.assertRaisesRegex(ValueError,'clips the OA provider'):
                self._prepare_current(root,changed,model_path,reference,'clipped')

    def test_historical_plan_and_modified_or_rehashed_model_are_rejected(self):
        from msplatform.io.file_identity import canonical_json_sha256
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            original=json.loads(model_path.read_text())
            for mode in ('old_plan','identity','projection','drive'):
                changed=copy.deepcopy(original)
                if mode=='old_plan':
                    plan=changed['geometry']['frontend_geometry']['composition_plan'];plan['schema_version']=6
                    plan['recipe']=plan.pop('composition')
                elif mode=='identity':changed['drive']['groups']['oa']['repeller']['on_voltage_v']+=1.
                elif mode=='projection':changed['geometry']['frontend_geometry']['accelerator_projection']['axis_x_mm']+=1.
                else:changed['drive']['groups']['oa']['repeller']['on_voltage_v']+=1.
                if mode!='identity':
                    changed.pop('model_identity_sha256');changed['model_identity_sha256']=canonical_json_sha256(changed).lower()
                model_path.write_text(json.dumps(changed),encoding='utf8')
                with self.subTest(mode=mode),self.assertRaises((ValueError,KeyError)):
                    self._prepare_current(root,request,model_path,reference,'bad_'+mode)
                self.assertFalse((root/('bad_'+mode)).exists())
            model_path.write_text(json.dumps(original),encoding='utf8')
            wrong=copy.deepcopy(reference);wrong['manifest']['sha256']='F'*64
            with self.assertRaisesRegex(ValueError,'reference differs'):
                self._prepare_current(root,request,model_path,wrong,'wrong_reference')

    def test_parent_rigid_pose_preserves_oa_local_bvp_and_current_source(self):
        from msplatform import assembly, components, examples
        from msplatform.assembly.models.oa_tof.split_geometry import admit_split_geometry_facts
        from msplatform.adapters.simion.geometry_compiler import compile_geometry
        from msplatform.adapters.simion.prepared_model import compile_prepared_model
        case=examples.load_example_document('oa_split_tof_native_small_v1')
        parts={name:components.resolve_component(value) for name,value in case['component_requests'].items()}
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);request,model_path,reference=self._current(root)
            original=json.loads(model_path.read_text(encoding='utf8')); observed=[]
            changes=[(((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)),(0.,0.,0.)),
                     (((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)),(0.,64.,0.)),
                     (((0.,-1.,0.),(1.,0.,0.),(0.,0.,1.)),(0.,0.,0.)),
                     (((0.,-1.,0.),(1.,0.,0.),(0.,0.,1.)),(35.,64.,-12.))]
            for index,(rotation,translation) in enumerate(changes):
                composition=copy.deepcopy(case['composition'])
                parent=RigidTransform(composition['assembly_frame_id'],'laboratory',rotation,translation)
                composition['assembly_frame_id']='laboratory'
                for row in composition['instances']:
                    row['transform']=RigidTransform.from_contract(row['transform']).then(parent).to_contract()
                instrument=assembly.assemble(composition,parts);facts=admit_split_geometry_facts(instrument)
                geometry=compile_geometry(facts,numerics=case['numerics']['geometry'])
                model=compile_prepared_model(geometry,instrument.components_resolved,drive=original['drive'],
                    physics=original['physics'],split_facts=facts)
                model_path.write_text(json.dumps(model.document),encoding='utf8')
                plan=self._prepare_current(root,request,model_path,reference,'pose_'+str(index))
                output=json.loads(Path(plan['native_geometry_compilation']['geometry_record']['path']).read_text())
                self.assertEqual(plan['composition_plan']['assembly_frame_id'],'laboratory')
                self.assertEqual(plan['coordinate_frame'],model.document['geometry']['frontend_geometry']['native_frame_id'])
                self.assertEqual(output['native_frame_id'],plan['coordinate_frame'])
                observed.append((plan['accelerator_geometry'],plan['static_on_electrode_voltages_v'],
                    Path(plan['sample_points']['path']).read_bytes(),
                    Path(plan['native_geometry_compilation']['gem_record']['path']).read_bytes(),plan['coordinate_frame']))
            self.assertTrue(all(value==observed[0] for value in observed))

    def test_frozen_legacy_gem_is_read_only_and_sha_bound(self):
        witness=json.loads((Path(__file__).with_name('test_support')/'paired_static_bvp_witness.json').read_text(encoding='utf8'))
        self.assertEqual(hashlib.sha256(witness['gem_utf8'].encode('utf8')).hexdigest(),witness['gem_sha256'])


if __name__ == "__main__":
    unittest.main()
