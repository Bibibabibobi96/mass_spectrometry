"""Current split OA prepared-model BVP: no solver execution."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from msplatform.applications.native_tracing import compile_simion_model
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.paired_static_preparation import prepare
from msplatform.adapters.comsol.paired_static_model import paired_comsol_inputs


def current_prepared_fixture(path, reference):
    """Use actual independent split author and return its current BVP request/model file."""
    root=Path(__file__).resolve().parents[2]
    inputs=read_trace_author(root/'src/msplatform/examples/oa_split_tof_native_small_v1.json').to_dict()
    model=compile_simion_model(inputs).document
    frontend=model['geometry']['frontend_geometry']; oa=frontend['oa_instance_id']
    geo=model['components_resolved'][oa]['geometry']; half=geo['shield_outer_width_mm']/2
    box=dict(x_min=round(geo['axis_x_mm']-half-10,1),x_max=round(geo['axis_x_mm']+half+10,1),
             y_min=round(-half-10,1),y_max=round(half+10,1),
             z_min=round(geo['shield_back_z_mm']-10,1),z_max=round(geo['grid2_z_mm']+10,1))
    model_path=path/'model.json'; model_path.write_text(json.dumps(model),encoding='utf8')
    request=dict(schema_version=3,role='oatof_paired_accelerator_static_field_request',prepared_model=reference,
        accelerator_variant='three_zone_square',numerical_domain=dict(pa_bounds_mm=box,
            cell_mm_xyz=dict(x=.1,y=.1,z=.1),boundary_policy='native_zero_neumann',comsol_outer_boundary='zero_charge',
            comsol_mesh=dict(global_automatic_level=6,electrode_boundary_maximum_element_size_mm=.5,electrode_boundary_growth_rate=1.4)),
        clearance_policy=dict(metal_clearance_mm=.2,sheet_clearance_mm=.2),
        sample_points=[dict(point_id=11,x_mm=geo['axis_x_mm'],y_mm=0.,z_mm=(geo['grid1_z_mm']+geo['ring_z_mm'][0])/2),
                       dict(point_id=12,x_mm=geo['axis_x_mm'],y_mm=0.,z_mm=(geo['ring_z_mm'][0]+geo['ring_z_mm'][1])/2)])
    return request,model_path

class PairedCurrentPreparedModelTests(unittest.TestCase):
    def test_same_model_geometry_and_on_voltage_with_tamper_refusal(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            ref={'manifest': {'path':'frozen-manifest','bytes':1,'sha256':'0'*64}, 'product_id':'model'}
            request,model_path=current_prepared_fixture(path,ref)
            model=json.loads(model_path.read_text(encoding='utf8'))
            frontend=model['geometry']['frontend_geometry']; oa=frontend['oa_instance_id']
            request_path=path/'request.json';request_path.write_text(json.dumps(request),encoding='utf8')
            plan=prepare(request_path,path/'out',prepared_model_path=model_path,prepared_model_reference=ref)
            self.assertEqual(plan['composition_plan']['scope']['instance_ids'],[oa])
            self.assertEqual(plan['static_on_electrode_voltages_v'],model['electrical_projection']['accelerator_on'])
            self.assertEqual(plan['native_geometry_compilation']['electrode_bindings'][oa],frontend['electrode_bindings'][oa])
            self.assertEqual(paired_comsol_inputs(plan)['role_voltages']['accelerator_repeller'],2140.)
            for plan_version, assembly_version in ((2, 9), (3, 8), (3, 10)):
                mixed = copy.deepcopy(plan)
                mixed['schema_version'] = plan_version
                mixed['composition_plan']['schema_version'] = assembly_version
                with self.subTest(plan=plan_version, assembly=assembly_version):
                    with self.assertRaisesRegex(ValueError, 'unsupported paired field plan and Assembly version'):
                        paired_comsol_inputs(mixed)
            self.assertEqual(plan['numerical_domain']['comsol_outer_boundary'],'zero_charge')
            tampered=copy.deepcopy(model);tampered['drive']['groups'][oa]['repeller']['on_voltage_v']+=1
            model_path.write_text(json.dumps(tampered),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'identity differs'):
                prepare(request_path,path/'tampered',prepared_model_path=model_path,prepared_model_reference=ref)
            self.assertFalse((path/'tampered').exists())
            from msplatform.io.file_identity import canonical_json_sha256
            tampered.pop('model_identity_sha256')
            tampered['model_identity_sha256']=canonical_json_sha256(tampered).lower()
            model_path.write_text(json.dumps(tampered),encoding='utf8')
            with self.assertRaises(ValueError):
                prepare(request_path,path/'rehashed',prepared_model_path=model_path,prepared_model_reference=ref)
            self.assertFalse((path/'rehashed').exists())
