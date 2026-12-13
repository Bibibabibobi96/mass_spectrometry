"""Published joint scalar admission; synthetic artifacts, no native or qualification."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from tests.contracts import test_ip_mr_model as model_fixture
from tests.contracts import test_carrier_rf_pulse_scalar_binding as scalar_fixture
from msplatform.applications.comsol_tracing import project_assembly_geometry
from msplatform.applications.ip_mr_scalar_sources import project_ip_mr_scalar_basis
from msplatform.adapters.simion.prepared_model import RF_IP_PHYSICS
from msplatform.applications.prepared_model_admission import compile_admitted_prepared_model
from msplatform.applications.ip_mr_scalar_sources import resolve_ip_mr_scalar_basis
from msplatform.results.artifacts import open_artifact



class IpMrScalarAdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model_fixture.IpMrModelTests.setUpClass()
        cls.assembly = model_fixture.IpMrModelTests.assembly
        compiled=model_fixture.IpMrModelTests.compiled
        cls.model=compile_admitted_prepared_model(compiled,compiled.components_resolved,drive=model_fixture.IpMrModelTests.drive,physics=RF_IP_PHYSICS)
        cls.snapshot=dict(composition_plan=cls.assembly.composition_plan,components_resolved=cls.assembly.components_resolved,components_source=cls.assembly.components_source)
        cls.projection=project_assembly_geometry(cls.snapshot,outer_box_mm={'min':[-10000]*3,'max':[10000]*3})
        cls.operator=dict(relative_permittivity=1., exterior={'kind':'potential','voltage_v':0.},
                          mesh={'global_automatic_level':9,'electrode_hmax_mm':5.}, study={'kind':'stationary'})
        cls.plan=project_ip_mr_scalar_basis(cls.model,assembly=cls.assembly,projection=cls.projection,operator=cls.operator)

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        # Reuse the existing real manifest publisher and report fixture without inheriting its test class.
        self.fixture=scalar_fixture.CarrierRfPulseScalarAdmissionTests(methodName='runTest')
        self.fixture.root=Path(self.temp.name);self.fixture.projection=self.projection;self.fixture.snapshot=self.snapshot
        self.geometry_ref=self.fixture.make_geometry()
        self.requests={'carrier':self.plan['carrier']}
        self.requests.update({'ip_'+str(row['schedule_index']):row['request'] for row in self.plan['ip_unit_volt']})
        self.samples={name:self.sample(name,request) for name,request in self.requests.items()}

    def sample(self, name, request, *, historical=False):
        # The inherited fixture constructs valid solved/sample manifests; all vectors have zero exterior.
        self.fixture.vectors={name:{(r['instance_id'],r['electrode_group_id']):r['voltage_v'] for r in request['group_voltages']}}
        # Its carrier convention is 7 V; an arbitrary non-carrier label selects zero exterior and one grid.
        label='basis_'+name
        self.fixture.vectors[label]=self.fixture.vectors.pop(name)
        legacy = self.fixture.make_sample(label)
        if historical:
            return legacy
        return self.fixture.typed_sample(name, legacy)

    def reissue(self, name, reference, *, grid, corrupt_grid_identity=False):
        import numpy as np
        from msplatform.io.cartesian_scalar_grid import write_cartesian_scalar_grid

        item = open_artifact(reference, expected_kind='scalar_field_samples')
        item.data_path('scalar_grid')
        data = {key: json.loads(item.data_path(key).read_bytes()) for key in item.data_records
                if key not in {'scalar_grid', 'field_solution_manifest'}}
        metadata = dict(item.metadata)
        data['grid'].update(grid)
        count = data['grid']['point_count']
        data['report'].update(data['grid'], fem_valid=count, invalid_count=0)
        target = self.fixture.root / (name + '.h5')
        hdf_grid = dict(data['grid'], origin_mm=[1., 0., 0.]) if corrupt_grid_identity else data['grid']
        metadata['mask_sha256'] = write_cartesian_scalar_grid(
            target, grid=hdf_grid, sample_role='raw', block_points=count,
            blocks=[(np.zeros(count, dtype='<f8'), np.ones(count, dtype='u1'))])
        data['scalar_grid'] = target.read_bytes()
        manifest = json.loads(item.manifest_location.read_bytes())
        return self.fixture.publish(name, 'scalar_field_samples', data, metadata,
            linked={'field_solution_manifest': item.data_records['field_solution_manifest'],
                    'field_solution_model': manifest['inputs']['field_solution_model']},
            product_version=item.product_schema_version)

    def resolve(self,samples=None):
        return resolve_ip_mr_scalar_basis(model=self.model,assembly=self.assembly,geometry_artifact=self.geometry_ref,
                                         operator=self.operator,samples=self.samples if samples is None else samples)

    def test_all_sixteen_public_products_and_no_mutation(self):
        before=copy.deepcopy(self.samples);result=self.resolve()
        self.assertEqual(len(result['bases']),16);self.assertEqual(self.samples,before)
        self.assertEqual(result['model_identity_sha256'],self.model.document['model_identity_sha256'])
        self.assertEqual(result['ip_groups'],[{k:r[k] for k in ('instance_id','electrode_group_id','schedule_index','coefficient')} for r in self.plan['ip_unit_volt']])
        self.assertIsNone(result['rf'])
        self.assertEqual(result['scope'],'identity_admission_only_not_coverage_or_qualification')

    def test_full_rf_ip_mr_seventeen_products(self):
        model_fixture.RfIpMrModelTests.setUpClass()
        assembly = model_fixture.RfIpMrModelTests.assembly
        compiled = model_fixture.RfIpMrModelTests.compiled
        model=compile_admitted_prepared_model(compiled,compiled.components_resolved,drive=model_fixture.RfIpMrModelTests.drive,physics=RF_IP_PHYSICS)
        self.fixture.snapshot=dict(composition_plan=assembly.composition_plan,components_resolved=assembly.components_resolved,components_source=assembly.components_source)
        self.fixture.projection=project_assembly_geometry(self.fixture.snapshot,outer_box_mm={'min':[-10000]*3,'max':[10000]*3})
        # Distinct owner directories in this same private fixture.
        self.fixture.root=Path(self.temp.name)/'full';self.fixture.root.mkdir()
        geometry=self.fixture.make_geometry()
        plan=project_ip_mr_scalar_basis(model,assembly=assembly,projection=self.fixture.projection,operator=self.operator)
        requests={'carrier':plan['carrier'],'rf_reference':plan['rf_reference']['request']}
        requests.update({'ip_'+str(row['schedule_index']):row['request'] for row in plan['ip_unit_volt']})
        samples={name:self.sample(name,request) for name,request in requests.items()}
        result=resolve_ip_mr_scalar_basis(model=model,assembly=assembly,geometry_artifact=geometry,operator=self.operator,samples=samples)
        self.assertEqual(len(result['bases']),17)
        self.assertEqual(result['rf'],{k:v for k,v in plan['rf_reference'].items() if k!='request'})
        self.assertEqual(result['ip_groups'],[{k:r[k] for k in ('instance_id','electrode_group_id','schedule_index','coefficient')} for r in plan['ip_unit_volt']])
        missing=dict(samples);del missing['rf_reference']
        with self.assertRaisesRegex(ValueError,'complete explicit'):
            resolve_ip_mr_scalar_basis(model=model,assembly=assembly,geometry_artifact=geometry,operator=self.operator,samples=missing)
    def test_typed_admission_uses_current_workpoints_before_native_paths_exist(self):
        from msplatform.adapters.simion.ip_mr_field_transport import project_ip_mr_bindings

        binding = self.resolve()
        self.assertEqual(binding["schema_version"], 2)
        self.assertEqual(binding["clock"], self.plan["clock"])
        recipe, records = project_ip_mr_bindings(self.model.document, binding, native_paths=False)
        self.assertEqual(recipe["model_identity_sha256"], self.model.document["model_identity_sha256"])
        self.assertEqual([item["coefficient"] for item in recipe["bases"]], [
            {"kind": "constant"},
            *[{"kind": "scientific_group_voltage", "instance_id": row["instance_id"],
               "electrode_group_id": row["electrode_group_id"]} for row in self.plan["ip_unit_volt"]],
        ])
        self.assertEqual(len([rec for rec in records if Path(rec["path"]).suffix == ".h5"]), 16)
        missing = copy.deepcopy(binding)
        del missing["bases"]["carrier"]["records"]["scalar_grid"]
        with self.assertRaisesRegex(ValueError, "records differ from the basis schema"):
            project_ip_mr_bindings(self.model.document, missing, native_paths=False)
        with self.assertRaisesRegex(ValueError, "requires the private native PA pair"):
            project_ip_mr_bindings(self.model.document, binding)
        legacy = self.sample("legacy_ip_1", self.requests["ip_1"], historical=True)
        with self.assertRaisesRegex(ValueError, "requires canonical HDF5 schema v2"):
            self.resolve(dict(self.samples, ip_1=legacy))
        path = open_artifact(self.samples["carrier"], expected_kind="scalar_field_samples").data_path("scalar_grid")
        raw = path.read_bytes()
        try:
            path.write_bytes(raw + b"bad")
            with self.assertRaises((ValueError, AssertionError)):
                self.resolve()
        finally:
            path.write_bytes(raw)

    def test_changed_operator_clock_and_hdf5_geometry_rejected(self):
        changed=copy.deepcopy(self.operator);changed['mesh']['electrode_hmax_mm']=4.
        with self.assertRaisesRegex(ValueError,'workpoint'):
            resolve_ip_mr_scalar_basis(model=self.model,assembly=self.assembly,geometry_artifact=self.geometry_ref,operator=changed,samples=self.samples)
        other=copy.deepcopy(self.model.document);other['drive']['clock']['authority_sha256']='0'*64
        from msplatform.adapters.simion.model_types import CompiledPreparedModel
        with self.assertRaises(ValueError):
            resolve_ip_mr_scalar_basis(model=CompiledPreparedModel(json.dumps(other)),assembly=self.assembly,geometry_artifact=self.geometry_ref,operator=self.operator,samples=self.samples)
        bad = self.reissue('bad-grid-identity', self.samples['carrier'],
                           grid={'dimensions': [3, 3, 3]}, corrupt_grid_identity=True)
        with self.assertRaisesRegex(ValueError, 'scalar grid format or geometry differs'):
            self.resolve(dict(self.samples, carrier=bad))

    def test_missing_swapped_and_tampered_products_rejected(self):
        missing=dict(self.samples);missing.pop('ip_1')
        with self.assertRaisesRegex(ValueError,'complete explicit'):self.resolve(missing)
        moved = self.reissue('different-grid', self.samples['ip_1'],
                             grid={'origin_mm': [1., 0., 0.], 'maximum_mm': [3., 2., 2.]})
        with self.assertRaisesRegex(ValueError,'grids differ'):
            self.resolve(dict(self.samples,ip_1=moved))
        swapped=dict(self.samples);swapped['ip_1'],swapped['ip_2']=swapped['ip_2'],swapped['ip_1']
        with self.assertRaisesRegex(ValueError,'workpoint'):self.resolve(swapped)
        path=Path(self.samples['carrier']['manifest']['path']);old=path.read_bytes()
        try:
            path.write_bytes(old+b' ')
            with self.assertRaises((AssertionError,ValueError)):self.resolve()
        finally:path.write_bytes(old)
