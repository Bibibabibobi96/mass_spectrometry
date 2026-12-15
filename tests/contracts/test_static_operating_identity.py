"""Static operating-workpoint identity and strict electrode coverage."""
import copy
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from msplatform.applications import rf_fields as field_app
from msplatform.adapters.simion import rf_fields as field_plan
from msplatform.adapters.simion.field_binding import read_native_surface_mode
from msplatform.applications import field_admission as field_reader


class StaticOperatingIdentityTests(unittest.TestCase):
    def setUp(self):
        self.geometry = {'role': 'simion_neutral_world_collision_geometry',
                         'electrode_mapping': [{'native_id': 3}, {'native_id': 1}]}
        self.rows = [{'kind': 'static', 'voltage_v': 5.0,
                      'native_targets': [{'domain': 'world', 'electrode_id': 3}]},
                     {'kind': 'static', 'voltage_v': -2.0,
                      'native_targets': [{'domain': 'world', 'electrode_id': 1}]}]
        self.model = object()

    def vector(self, rows):
        with patch.object(field_plan, 'model_geometry', return_value=SimpleNamespace(frontend_geometry=self.geometry)), \
                patch.object(field_plan, 'require_prepared_model', return_value={'native_drive_rows': rows}):
            return field_plan.static_world_voltage_vector(self.model)

    def test_exact_sorted_and_rejects_missing_duplicate_nonfinite(self):
        self.assertEqual(self.vector(self.rows), [{'electrode_id': 1, 'voltage_v': -2.0},
                                                 {'electrode_id': 3, 'voltage_v': 5.0}])
        for rows in (self.rows[:1], self.rows+[self.rows[0]],
                     [dict(self.rows[0], voltage_v=float('nan')), self.rows[1]],
                     [dict(self.rows[0], voltage_v=True), self.rows[1]],
                     [dict(self.rows[0], native_targets=[{'domain': 'other', 'electrode_id': 3}]), self.rows[1]]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.vector(rows)

    def test_voltage_change_changes_operating_identity(self):
        first_vector = self.vector(self.rows)
        changed = copy.deepcopy(self.rows)
        changed[0]['voltage_v'] = 6
        second_vector = self.vector(changed)
        with patch.object(field_plan, 'rf_spatial_identity', return_value={'identity_sha256': 'operator'}), \
                patch.object(field_plan, 'static_world_voltage_vector') as vector:
            vector.return_value = first_vector
            first = field_plan.static_world_operating_identity(self.model, {}, numerics={}, tool_identity={}, auditor_identity={})
            vector.return_value = second_vector
            second = field_plan.static_world_operating_identity(self.model, {}, numerics={}, tool_identity={}, auditor_identity={})
        self.assertNotEqual(first['identity_sha256'], second['identity_sha256'])


class StaticOperatingReuseTests(unittest.TestCase):
    def test_exact_operating_assets_and_changed_workpoint_refuse(self):
        import json
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipts = root/'receipts.json'
            receipts.write_text(json.dumps([{'operation_id': operation, 'observation': {
                'exit_confirmed': True, 'returncode': 0, 'process_id': 10,
                'process_started_at_utc_ticks': 20}}
                for operation in ('refine_world', 'audit_family', 'export_operating', 'audit_fields')]), encoding='utf-8')
            records = {key: {'path': str(root/name)} for key, name in
                       (('pa', 'world.pa'), ('surface', 'world.pa-surf'), ('witness', 'witness.csv'))}
            identity = dict(schema_version=1, role='simion_static_world_operating_identity',
                            spatial_operator={}, voltages=[] )
            identity['identity_sha256'] = field_reader.canonical_json_sha256(identity)
            cold_audit = root/'audit.json'
            cold_audit.write_text(json.dumps({'role': 'simion_static_operating_field_audit', 'status': 'success', 'checked_domains': ['world']}), encoding='utf-8')
            class Artifact:
                metadata = {'backend': 'simion', 'field_status': 'available',
                            'field_representation': field_reader.STATIC_WORLD_OPERATING_REPRESENTATION,
                            'spatial_identity': identity,
                            'native_assets': {'world': {'operating': 'pa', 'surface': 'surface',
                                                        'surface_witnesses': 'witness'}}}
                reference = {'manifest': {'path': str(root/'manifest.json')}}
                def data_path(self, key):
                    if key == 'field_native_receipts':
                        return receipts
                    if key == 'field_audit':
                        return cold_audit
                    raise AssertionError(key)

                def data_record(self, key):
                    return records[key]
            artifact = Artifact()
            geometry = {'role': 'simion_neutral_world_collision_geometry'}
            with patch.object(field_reader, 'open_artifact', return_value=artifact):
                _, producer, assets = field_reader.require_static_world_reuse({}, identity=identity, geometry=geometry)
                self.assertIs(producer, artifact)
                self.assertEqual(set(assets['world']), {'carrier_record', 'surface_record', 'witness_record'})
                with self.assertRaisesRegex(ValueError, 'identity'):
                    field_reader.require_static_world_reuse({}, identity=dict(identity, identity_sha256='different'), geometry=geometry)
                cold_audit.write_text(json.dumps({'role': 'simion_static_operating_field_audit',
                                                   'status': 'failed', 'checked_domains': ['world']}), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'cold audit'):
                    field_reader.require_static_world_reuse({}, identity=identity, geometry=geometry)
                cold_audit.write_text(json.dumps({'role': 'simion_static_operating_field_audit',
                                                   'status': 'success', 'checked_domains': ['world']}), encoding='utf-8')
                records['surface']['path'] = str(root/'other.pa-surf')
                with self.assertRaisesRegex(ValueError, 'surface path'):
                    field_reader.require_static_world_reuse({}, identity=identity, geometry=geometry)


class StaticOperatingGraphTests(unittest.TestCase):
    def test_fresh_and_reuse_graphs_are_distinct(self):
        geometry = {'role': 'simion_neutral_world_collision_geometry'}
        with patch.object(field_plan, 'model_geometry', return_value=SimpleNamespace(frontend_geometry=geometry)), \
                patch.object(field_plan, 'require_prepared_model', return_value={'physics': field_plan.RF_PHYSICS}), \
                patch.object(field_plan, 'static_world_voltage_vector', return_value=[{'electrode_id': 1, 'voltage_v': 5}]):
            fresh = field_plan.plan_rf_fields(object(), numerics={'refine_policy': 'vendor_default'})
            reused = field_plan.plan_rf_fields(object(), numerics={'refine_policy': 'vendor_default'},
                                          reuse_fields_reference={'manifest': 'existing'})
        self.assertEqual(fresh['expected_operation_ids'], ['materialize_geometry', 'refine_world', 'audit_family',
                                                          'export_operating', 'audit_fields'])
        self.assertEqual(fresh['operation_dependencies']['export_operating'], ['audit_family'])
        self.assertEqual(fresh['operation_dependencies']['audit_fields'], ['export_operating'])
        self.assertEqual(reused['expected_operation_ids'], ['audit_fields'])

    def test_real_published_artifact_detects_workpoint_and_tampering(self):
        import json
        import tempfile
        from pathlib import Path
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = dict(schema_version=1, role='simion_static_world_operating_identity',
                            spatial_operator={}, voltages=[{'electrode_id': 1, 'voltage_v': 5}])
            identity['identity_sha256'] = field_reader.canonical_json_sha256(identity)
            receipts = [{'operation_id': op, 'observation': {'exit_confirmed': True, 'returncode': 0,
                         'process_id': 10, 'process_started_at_utc_ticks': 20}}
                        for op in ('refine_world', 'audit_family', 'export_operating', 'audit_fields')]
            payloads = {'operating': ('world.pa', b'operating'), 'surface': ('world.pa-surf', b'surface'),
                        'witness': ('witness.csv', b'witness'),
                        'field_native_receipts': ('receipts.json', json.dumps(receipts).encode()),
                        'field_audit': ('audit.json', json.dumps({'role': 'simion_static_operating_field_audit',
                            'status': 'success', 'checked_domains': ['world']}).encode())}
            records = {}
            for key, (name, content) in payloads.items():
                path = root/name
                path.write_bytes(content)
                records[key] = file_record(path, 'required_evidence')
            metadata = {'backend': 'simion', 'field_status': 'available',
                        'field_representation': field_reader.STATIC_WORLD_OPERATING_REPRESENTATION,
                        'spatial_identity': identity,
                        'native_assets': {'world': {'operating': 'operating', 'surface': 'surface',
                                                    'surface_witnesses': 'witness'}}}
            manifest = dict(schema_version=2, role='simulation_run_manifest', run_id='inert-static',
                            project='software_fixture', mode='test', status='success', inputs={},
                            outputs=list(records.values()), products={'fields': dict(schema_version=1,
                                kind='field_bundle', status='complete', metadata=metadata, data=records)})
            publish_terminal_state(root, {'status': 'success'}, manifest)
            reference = {'manifest': file_record(root/'run_manifest.json'), 'product_id': 'fields'}
            geometry = {'role': 'simion_neutral_world_collision_geometry'}
            _, _, assets = field_reader.require_static_world_reuse(reference, identity=identity, geometry=geometry)
            self.assertEqual(assets['world']['carrier_record']['path'], str(root/'world.pa'))
            changed = dict(identity, voltages=[{'electrode_id': 1, 'voltage_v': 6}])
            changed['identity_sha256'] = field_reader.canonical_json_sha256(
                {key: value for key, value in changed.items() if key != 'identity_sha256'})
            with self.assertRaisesRegex(ValueError, 'workpoint'):
                field_reader.require_static_world_reuse(reference, identity=changed, geometry=geometry)
            (root/'world.pa-surf').write_bytes(b'tampered')
            with self.assertRaises(AssertionError):
                field_reader.require_static_world_reuse(reference, identity=identity, geometry=geometry)

    def test_failure_retains_partial_outputs_and_primary_error(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = root/'results'
            family = root/'simion/fields/world'
            result.mkdir(parents=True)
            family.mkdir(parents=True)
            (result/'world_operating.pa').write_bytes(b'partial')
            (family/'world.pa0').write_bytes(b'family')
            declared = []
            class Session:
                run_dir = root
                def declare_file(self, path, role):
                    declared.append((path, role))
            primary = RuntimeError('actual child failure')
            with patch.object(field_app, '_execute_static_world_fields_inner', side_effect=primary):
                with self.assertRaisesRegex(RuntimeError, 'actual child failure') as raised:
                    field_app._execute_static_world_fields(Session())
            self.assertIs(raised.exception, primary)
            self.assertEqual(set(primary.failure_output_paths), {str(result/'world_operating.pa'), str(family/'world.pa0')})
            self.assertEqual({role for _, role in declared}, {'solver_native_binary'})

    def test_export_guards_frozen_workpoint_not_fresh_mutable_family(self):
        import ast
        import inspect
        source = inspect.getsource(field_app._execute_static_world_fields_inner)
        tree = ast.parse(source)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
        exports = [call for call in calls if isinstance(call.func, ast.Name) and call.func.id == 'run'
                   and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == 'export_operating']
        self.assertEqual(len(exports), 1)
        self.assertEqual(ast.unparse(exports[0].args[3]), "[records['static_workpoint'], records['exporter']]")
        protection = [call for call in calls if isinstance(call.func, ast.Name)
                      and call.func.id == '_protect_field_source']
        self.assertTrue(protection)
        self.assertEqual(ast.unparse(protection[0].args[1]), 'source.artifact')
        protected_paths = next(keyword.value for keyword in protection[0].keywords
                               if keyword.arg == 'required_paths')
        protected_text = ast.unparse(protected_paths)
        for record_name in ("raw_record", "surface_records", "witness_record"):
            self.assertIn(record_name, protected_text)
        audits = [call for call in calls if isinstance(call.func, ast.Name) and call.func.id == 'run'
                  and call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == 'audit_family']
        self.assertEqual(len(audits), 1)
        self.assertIn('family', ast.unparse(audits[0].args[3]))


class StaticOperatingGuardRegressionTests(unittest.TestCase):
    def test_every_child_guards_its_frozen_inputs(self):
        import ast
        import inspect
        tree = ast.parse(inspect.getsource(field_app._execute_static_world_fields_inner))
        calls = {node.args[0].value: node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == 'run' and node.args
                 and isinstance(node.args[0], ast.Constant)}
        expected = {
            'refine_world': "[records['refiner'], records['world_refine_spec']]",
            'audit_family': "family + [file_record(family_wire, 'required_evidence'), records['world_surface_witnesses'], records['world_surface_state'], records['family_auditor'], records['family_audit_spec']]",
            'export_operating': "[records['static_workpoint'], records['exporter']]",
            'audit_fields': "[*asset.values(), file_record(operating_wire, 'required_evidence'), records['operating_auditor'], records['operating_audit_spec']]",
        }
        self.assertEqual(set(calls), set(expected))
        for operation, guards in expected.items():
            with self.subTest(operation=operation):
                self.assertEqual(ast.unparse(calls[operation].args[3]), guards)
        self.assertNotIn('family', ast.unparse(calls['export_operating'].args[3]))
        native_calls=[node for node in ast.walk(tree) if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='run_rf_field_lua']
        self.assertEqual(len(native_calls),1)
        self.assertEqual(ast.unparse(next(k.value for k in native_calls[0].keywords if k.arg=='immutable_input_records')), '[*guards, *validator_guards]')

    @unittest.skipUnless(__import__('os').name == 'nt', 'Windows identity guard required')
    def test_original_witness_mutation_before_copy_is_refused(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from msplatform.io.manifest_records import file_record
        from msplatform.adapters.simion import assembly_fields as field_execution
        from msplatform.adapters.simion import native_surface_state

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            witness = root / 'witness.csv'
            witness.write_bytes(b'original')
            original = file_record(witness, 'required_evidence')
            sample = root / 'small.txt'
            sample.write_bytes(b'fixture')
            raw = root/'source.pa#'; raw.write_bytes(b'raw')
            surface = root/'source.pa-surf'; surface.write_bytes(b'surface')
            asset = {'raw_record': file_record(raw), 'surface_records': [file_record(surface)],
                     'witness_record': original}
            source = SimpleNamespace(model=object(), native_assets={'world': asset},
                artifact=SimpleNamespace(reference={'manifest': file_record(sample)}),
                clock_authority_reference={'contract': file_record(sample), 'authority': file_record(sample)})
            class Session:
                run_dir = root / 'run'
                input_dir = run_dir / 'inputs'
                log_dir = run_dir / 'logs'
                context = SimpleNamespace(tools={'simion': sample})
                expected_operation_ids = ('materialize_geometry', 'refine_world', 'audit_family',
                                          'export_operating', 'audit_fields')
                operation_dependencies = {'refine_world': ['materialize_geometry'],
                    'audit_family': ['refine_world'], 'export_operating': ['audit_family'],
                    'audit_fields': ['export_operating']}
                def declare_file(self, path, role):
                    return Path(path)
                def canonical_path(self, path):
                    return Path(path)
                def add_input(self, name, record):
                    pass
                def run_process(self, *args, **kwargs):
                    raise AssertionError('native child must not start')
            graph = {'expected_operation_ids': list(Session.expected_operation_ids),
                     'operation_dependencies': Session.operation_dependencies}
            def mutate_before_witness_copy(*args, **kwargs):
                witness.write_bytes(b'mutated!')  # same length; exercises the recorded SHA
            with patch.object(field_app, '_require_materializer'), \
                 patch.object(field_app, 'plan_rf_fields', return_value=graph), \
                 patch.object(field_app, '_protect_field_source', new=lambda *_args, **_kwargs: None), \
                 patch.object(field_app, 'require_prepared_model', return_value={}), \
                 patch.object(field_app, 'model_geometry', return_value=SimpleNamespace(frontend_geometry=dict(role='simion_neutral_world_collision_geometry',dimensions=[3,3,3],pitch_mm=1))), \
                 patch.object(field_app, 'static_world_voltage_vector', return_value=[]), \
                 patch.object(field_app, 'native_resource_path', return_value=sample), \
                 patch.object(field_app, 'validate_model_clock', return_value='epoch.json'), \
                 patch.object(field_app, 'static_world_operating_identity', return_value={}), \
                 patch.object(field_execution, '_copy_records', side_effect=mutate_before_witness_copy):
                validator=file_record(Path(native_surface_state.__file__))
                with self.assertRaises(AssertionError):
                    field_app._execute_static_world_fields_inner(Session(), source=source, numerics={},
                        limits={'reserved_run_payload_bytes': 1}, materialize_geometry=object(),
                        materializer_record={}, allow_asynchronous_io=False, reuse_fields_reference=None,
                        surface_validator_record=dict(validator,sha256='0'*64))
                with self.assertRaisesRegex(ValueError, 'guarded file SHA-256 does not match the file record'):
                    field_app._execute_static_world_fields_inner(Session(), source=source, numerics={},
                        limits={'reserved_run_payload_bytes': 1}, materialize_geometry=object(),
                        materializer_record={}, allow_asynchronous_io=False, reuse_fields_reference=None,
                        surface_validator_record=validator)
            self.assertFalse((Session.run_dir / 'results/world_surface.parquet').exists())


class StaticSurfaceStateTests(unittest.TestCase):
    def test_empty_present_legacy_and_invalid_state(self):
        import json
        import tempfile
        from pathlib import Path
        from msplatform.io.manifest_records import file_record
        grid=dict(nx=3,ny=3,nz=3,dx_mm=1,dy_mm=1,dz_mm=1)
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);state=root/'state.json';surface=root/'world.pa-surf'
            empty=dict(schema_version=1,mode='empty',grid=[3,3,3],pitch=[1,1,1],scanned_nodes=27,offset_nodes=0)
            def write(value):
                state.write_text(json.dumps(value),encoding='utf8');return file_record(state)
            record=write(empty)
            self.assertEqual(read_native_surface_mode(record,None,grid),'empty')
            with self.assertRaisesRegex(ValueError,'surface state or fractional surface'):
                read_native_surface_mode(None,None,grid)
            for change in (dict(scanned_nodes=26),dict(offset_nodes=1),dict(grid=[3,3,4]),dict(pitch=[1,1,2])):
                with self.subTest(change=change),self.assertRaises(ValueError):
                    read_native_surface_mode(write(dict(empty,**change)),None,grid)
            record=write(empty);state.write_text('tampered',encoding='utf8')
            with self.assertRaises(ValueError):read_native_surface_mode(record,None,grid)
            surface.write_bytes(b'present');surface_record=file_record(surface)
            self.assertEqual(read_native_surface_mode(None,surface_record,grid),'present')
            present=dict(empty,mode='present',scanned_nodes=None,offset_nodes=None)
            self.assertEqual(read_native_surface_mode(write(present),surface_record,grid),'present')
            with self.assertRaises(ValueError):read_native_surface_mode(write(present),None,grid)
            with self.assertRaises(ValueError):read_native_surface_mode(write(empty),surface_record,grid)

    def test_real_published_empty_field_and_tampered_state_refuse(self):
        import json
        import tempfile
        from pathlib import Path
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            state=dict(schema_version=1,mode='empty',grid=[3,3,3],pitch=[1,1,1],scanned_nodes=27,offset_nodes=0)
            receipts=[dict(operation_id=op,observation=dict(exit_confirmed=True,returncode=0,process_id=10,process_started_at_utc_ticks=20)) for op in ('refine_world','audit_family','export_operating','audit_fields')]
            content={'operating':('world.pa',b'ordinary PA fixture'), 'surface_state':('state.json',json.dumps(state).encode()),
                     'surface_witnesses':('witness.csv',b'1,1,1,nil,nil,nil\n'), 'field_native_receipts':('receipts.json',json.dumps(receipts).encode()),
                     'field_audit':('audit.json',json.dumps(dict(role='simion_static_operating_field_audit',status='success',checked_domains=['world'])).encode())}
            records={}
            for name,(filename,value) in content.items():
                path=root/filename;path.write_bytes(value);records[name]=file_record(path,'required_evidence')
            identity=dict(schema_version=1,role='simion_static_world_operating_identity',spatial_operator={},voltages=[])
            identity['identity_sha256']=field_reader.canonical_json_sha256(identity)
            metadata=dict(backend='simion',field_status='available',field_representation=field_reader.STATIC_WORLD_OPERATING_REPRESENTATION,
                spatial_identity=identity,native_assets={'world':dict(operating='operating',surface_state='surface_state',surface_witnesses='surface_witnesses')})
            manifest=dict(schema_version=2,role='simulation_run_manifest',run_id='inert-empty',project='software_fixture',mode='test',status='success',inputs={},
                outputs=list(records.values()),products={'fields':dict(schema_version=1,kind='field_bundle',status='complete',metadata=metadata,data=records)})
            publish_terminal_state(root,{'status':'success'},manifest)
            reference=dict(manifest=file_record(root/'run_manifest.json'),product_id='fields')
            geometry=dict(role='simion_neutral_world_collision_geometry',dimensions=[3,3,3],pitch_mm=1,domain=dict(minimum_mm=[0,0,0]))
            _,_,assets=field_reader.require_static_world_reuse(reference,identity=identity,geometry=geometry)
            self.assertEqual(set(assets['world']),{'carrier_record','state_record','witness_record'})
            (root/'world.pa-surf').write_bytes(b'unexpected')
            with self.assertRaisesRegex(ValueError,'unexpectedly has a companion'):
                field_reader.require_static_world_reuse(reference,identity=identity,geometry=geometry)
            (root/'world.pa-surf').unlink()
            (root/'state.json').write_text('tampered',encoding='utf8')
            with self.assertRaises(AssertionError):field_reader.require_static_world_reuse(reference,identity=identity,geometry=geometry)
