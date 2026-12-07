"""Scientific slot planning for a split scalar world; no native execution."""
from functools import partial
from msplatform.contracts.native_process_receipt import validate_writer_completion
import copy
import unittest

from msplatform.adapters.simion.split_scalar_workbench import project_split_scalar_world, WORLD_SLOTS
from tests.contracts.test_split_scalar_binding import SplitScalarBindingFixture


class SplitScalarWorldTests(SplitScalarBindingFixture, unittest.TestCase):
    def _owner_field_fixture(self):
        """Build tiny sealed test-only producers; no bytes are native solver evidence."""
        import json
        from msplatform.adapters.simion.field_bank import field_bank
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record
        base = self.helper.root
        original = base / 'ground-original'
        derived = base / 'ground-derived'
        original.mkdir(); derived.mkdir()
        records = {}
        def put(name, data):
            path = original / name
            path.write_bytes(data)
            return file_record(path)
        def encoded(value): return json.dumps(value, allow_nan=False).encode('utf-8')
        records['compiled_model'] = put('model.json', encoded(self.model.document))
        design = {'domains': [{'domain_id': 'parent'}], 'working_points': []}
        records['field_design'] = put('field-design.json', encoded(design))
        records['field_bank'] = put('field-bank.json', encoded(field_bank(design, ['parent'])))
        records['parent'] = put('parent.pa', b'test-only')
        for role in ('flight_tube', 'detector'):
            for suffix in ('pa#', 'pa0', 'pa1', 'pa-surf'):
                records[role+'_'+suffix] = put(role+'.'+suffix, b'test-only '+suffix.encode())
        records['reflectron'] = put('reflectron.pa', b'test-only')
        builders = {}
        for name in ('build_flight_tube_variant.lua', 'build_detector_variant.lua', 'gem2pa_geometry.lua'):
            data = native_resource_path(name).read_bytes()
            record = put(name, data)
            records['resource_'+name] = record
            builders[name] = record['sha256']
        native_assets = {role: {'carrier': role+'_pa0', 'family': [role+'_'+suffix for suffix in ('pa#','pa0','pa1','pa-surf')]}
                         for role in ('flight_tube', 'detector')}
        native_assets['reflectron'] = {'carrier': 'reflectron', 'family': []}
        metadata = {'backend':'simion', 'field_status':'available', 'source_status':'not_requested',
            'model_identity_sha256': self.model.document['model_identity_sha256'], 'clock':self.model.document['drive']['clock'],
            'downstream_identity': {'builder_identities': builders}, 'native_assets':native_assets,
            'frontend_members': {'parent': {'carrier_off': {'data_key':'parent'}}}}
        def publish(root, meta, data, inputs, outputs, mode='test_only'):
            manifest = {'schema_version':2,'role':'simulation_run_manifest','run_id':root.name,
                'project':'instrument_assembly','mode':mode,'status':'success','inputs':inputs,'outputs':outputs,
                'products':{'fields':{'schema_version':1,'kind':'field_bundle','status':'complete','metadata':meta,'data':data}}}
            publish_terminal_state(root, {'status':'success'}, manifest)
            return {'manifest': file_record(root/'run_manifest.json'), 'product_id':'fields'}
        origin = publish(original, metadata, records, {}, list(records.values()))
        ground = copy.deepcopy(metadata)
        ground.update(ground_representation='analytic_zero_on_native_geometry',ground_source_reference=origin,
                      ground_boundary_condition='ground_dirichlet_zero_outer_homogeneous_neumann',
                      ground_refine_calls=0,ground_fly_calls=0)
        data = dict(records)
        for role in ('flight_tube','detector'):
            for suffix in ('pa','pa-surf'):
                path=derived/(role+'.'+suffix);path.write_bytes(b'test-only grounded carrier')
                data[role+'_analytic_'+suffix]=file_record(path)
            ground['native_assets'][role]={'carrier':role+'_analytic_pa','family':[role+'_analytic_pa-surf']}
        request_dir=derived/'inputs';request_dir.mkdir(exist_ok=True)
        (request_dir/'execution_request.json').write_text(json.dumps({'payload': {'action':'prepare_grounded_runtime_fields','fields':origin}}),encoding='utf8')
        for role in ('flight_tube','detector'):
            for operation in ('build','verify'):
                key='analytic_ground_'+operation+'_'+role+'_log'
                path=derived/(key+'.txt');path.write_text('ANALYTIC_ZERO_GROUND_'+operation.upper()+'=PASS',encoding='utf8')
                data[key]=file_record(path)
        owned=[data[key] for key in data if '_analytic_' in key or key.startswith('analytic_ground_')]
        borrowed={key:record for key,record in records.items() if key not in {
            role+'_'+suffix for role in ('flight_tube','detector') for suffix in ('pa#','pa0','pa1','pa-surf')}}
        data={**borrowed,**{key:data[key] for key in data if '_analytic_' in key or key.startswith('analytic_ground_')}}
        source=publish(derived,ground,data,{**borrowed, 'ground_source_manifest':origin['manifest'],
            'execution_request':file_record(request_dir/'execution_request.json')},owned,mode='fields_only')
        return source, origin

    def test_admission_authenticates_ground_origin_and_rejects_old_family_or_tamper(self):
        from unittest.mock import patch
        from msplatform.applications.split_scalar_fields import _admit_world
        source, origin = self._owner_field_fixture()
        selection = {'geometry_artifact': self.geometry, 'samples': self.samples}
        binding = self.resolve()
        with patch('msplatform.applications.split_scalar_fields.resolve_split_scalar_basis', return_value=binding):
            opened, _, _, carriers = _admit_world(source, selection)
            self.assertEqual(opened.metadata['ground_source_reference'], origin)
            self.assertTrue(carriers['flight_tube']['path'].endswith('flight_tube.pa'))
            with self.assertRaisesRegex(ValueError, 'derived analytic ground'):
                _admit_world(origin, selection)
            manifest = __import__('pathlib').Path(origin['manifest']['path'])
            saved = manifest.read_bytes()
            manifest.write_bytes(saved + b' ')
            with self.assertRaises((AssertionError, ValueError, OSError)):
                _admit_world(source, selection)
            manifest.write_bytes(saved)
            manifest.unlink()
            with self.assertRaises((AssertionError, ValueError, OSError)):
                _admit_world(source, selection)

    def test_real_model_world_projection_and_rejections(self):
        binding = self.resolve()
        carriers = {role: {"path": str(self.helper.root / (role + ".pa")), "bytes": 10, "sha256": "0" * 64}
                    for role in ("flight_tube", "reflectron", "accelerator", "detector")}
        def project(value):
            return project_split_scalar_world(self.model, value, carriers=carriers,
                                              background_path=self.helper.root / "background.pa")
        result = project(binding)
        from msplatform.adapters.simion.native_plans import plan_split_scalar_world_build
        from msplatform.adapters.simion.resources import structural_seed_path, STRUCTURAL_SEEDS
        from msplatform.execution.resources import resource_path
        run = self.helper.root / "world"
        planned = project_split_scalar_world(self.model, binding, carriers=carriers,
                                              background_path=run / "simion/world/background.pa")
        size, digest = STRUCTURAL_SEEDS[5]
        stage = plan_split_scalar_world_build(planned, run_directory=run,
            seed_record={"path": str(structural_seed_path(5)), "bytes": size, "sha256": digest},
            native_path_resource=resource_path("native_run_path.lua"))
        canonical = self.helper.root / "canonical-world"
        canonical_stage = plan_split_scalar_world_build(planned, run_directory=run,
            seed_record={"path": str(structural_seed_path(5)), "bytes": size, "sha256": digest},
            native_path_resource=resource_path("native_run_path.lua"), canonical_run_directory=canonical)
        canonical_spec = canonical_stage.materializations[str(run / "inputs/world_iob.lua")]
        self.assertIn("preserve_canonical_output=true", canonical_spec)
        self.assertIn("preserve_canonical_instances=true", canonical_spec)
        self.assertIn(str(canonical / "simion/world/world.iob").replace("\\", "\\\\"), canonical_spec)
        self.assertEqual([row["operation_id"] for row in stage.operations],
                         ["background_build", "background_verify", "collision_iob_build", "collision_iob_verify"])
        self.assertTrue(all(row["stage"] == "prepare" for row in stage.operations))
        self.assertIn("split_scalar_world_iob_build", stage.materializations[str(run / "inputs/world_iob.lua")])
        from msplatform.adapters.simion.native_plans import plan_split_scalar_world_tracing
        source_row = {"position_x_mm": "0", "position_y_mm": "0", "position_z_mm": "0",
                      "velocity_x_m_s": "0", "velocity_y_m_s": "0", "velocity_z_m_s": "1",
                      "mass_amu": "100", "charge_state": "1"}
        tracing = plan_split_scalar_world_tracing(planned,
            world_iob_record={"path": str(run / "simion/world/world.iob"), "bytes": 1, "sha256": "0" * 64},
            program="return {}", native_source_rows=[source_row], run_directory=run / "flight",
            native_path_resource=resource_path("native_run_path.lua"))
        self.assertEqual([row["operation_id"] for row in tracing.operations], ["build_tracing_iob", "verify_tracing_iob"])
        self.assertEqual(len(tracing.input_copies), 1)
        canonical_tracing = plan_split_scalar_world_tracing(planned,
            world_iob_record={"path": str(run / "simion/world/world.iob"), "bytes": 1, "sha256": "0" * 64},
            program="return {}", native_source_rows=[source_row], run_directory=run / "flight",
            native_path_resource=resource_path("native_run_path.lua"), canonical_run_directory=canonical)
        tracing_spec = canonical_tracing.materializations[str(run / "flight/inputs/tracing_world_iob.lua")]
        self.assertIn("preserve_canonical_output=true", tracing_spec)
        self.assertIn("preserve_canonical_instances=true", tracing_spec)
        self.assertEqual(canonical_tracing.input_copies[0]["source_record"]["sha256"], digest)
        self.assertEqual(tracing.input_copies[0]["source_record"]["bytes"], size)
        self.assertIn("split_scalar_world_tracing_iob", tracing.materializations[str(run / "flight/inputs/tracing_world_iob.lua")])
        invalid_slots = copy.deepcopy(planned)
        invalid_slots["slots"][0]["priority_number"] = 2
        with self.assertRaisesRegex(ValueError, "priority"):
            plan_split_scalar_world_tracing(invalid_slots,
                world_iob_record={"path": str(run / "simion/world/world.iob"), "bytes": 1, "sha256": "0" * 64},
                program="return {}", native_source_rows=[source_row], run_directory=run / "flight",
                native_path_resource=resource_path("native_run_path.lua"))
        self.assertEqual(result["role_slots"], WORLD_SLOTS)
        self.assertEqual([row["role"] for row in result["slots"]], list(WORLD_SLOTS))
        self.assertEqual([row["priority_number"] for row in result["slots"]], [1,2,3,4,5])
        self.assertEqual(result["grid"], self.grid)
        for change in (lambda b:b["bases"]["on"]["grid"]["dimensions"].__setitem__(0, 4),
                       lambda b:b["bases"]["off"]["grid"].__setitem__("frame_id", "other"),
                       lambda b:b.__setitem__("model_identity_sha256", "0" * 64)):
            invalid = copy.deepcopy(binding)
            change(invalid)
            with self.assertRaises(ValueError):
                project(invalid)
        wrong = copy.deepcopy(carriers)
        wrong.pop("detector")
        with self.assertRaises(ValueError):
            project_split_scalar_world(self.model, binding, carriers=wrong, background_path=self.helper.root / "background.pa")

    def test_public_action_reaches_managed_owner_with_all_source_references(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import patch
        import sys
        from msplatform.applications.split_scalar_fields import prepare_split_scalar_world
        binding = self.resolve()
        def reference(name):
            return {"manifest": {"path": str(self.helper.root / (name + ".json")), "bytes": 1, "sha256": "0" * 64},
                    "product_id": name}
        field, geometry = reference("field"), reference("geometry")
        binding["geometry_reference"] = geometry
        for name in ("off", "on"):
            binding["bases"][name]["reference"] = reference(name)
            binding["bases"][name]["field_solution_reference"] = reference(name + "_solution")
        carriers = {role: {"path": str(self.helper.root / (role + ".pa")), "bytes": 10, "sha256": "0" * 64}
                    for role in ("flight_tube", "reflectron", "accelerator", "detector")}
        origin = reference("origin")
        source = SimpleNamespace(reference=field, data_records={}, metadata={"ground_representation": "analytic_zero_on_native_geometry",
                                                            "ground_source_reference": origin})
        stage = {"limits": {"transient_run_directory_bytes": 1}, "artifact_retention": {}}
        context = SimpleNamespace(tools={"simion": __import__("pathlib").Path(sys.executable)},
                                  workspace=self.helper.root, execution_root=self.helper.root / "exec")
        selection = {"geometry_artifact": geometry, "samples": {"off": reference("off"), "on": reference("on")}}
        from msplatform.storage import ArtifactStore
        store = ArtifactStore(self.helper.root / "store")
        with patch("msplatform.execution.stage_policy.read_stage_policy", return_value=(stage, {})),\
             patch("msplatform.execution.native_source_guard.guard_native_source", side_effect=lambda *a, **k: nullcontext(source)),\
             patch("msplatform.applications.split_scalar_fields._admit_world", return_value=(source,self.model,binding,carriers)),\
             patch("msplatform.execution.owner.run_managed_stage", side_effect=RuntimeError("INERT_WORLD_OWNER")) as owner:
            with self.assertRaisesRegex(RuntimeError, "INERT_WORLD_OWNER"):
                prepare_split_scalar_world(field, scalar_field_basis=selection, context=context, artifact_store=store)
        call = owner.call_args.kwargs
        self.assertEqual(call["expected_operation_ids"], ("background_build", "background_verify", "collision_iob_build", "collision_iob_verify"))
        self.assertEqual(len(call["source_references"]), 7)
        self.assertIn(origin["manifest"], [row["manifest_record"] for row in call["source_references"]])
        from msplatform.applications.split_scalar_fields import _world_implementation_records
        for record in _world_implementation_records().values():
            self.assertIn(record, call["commitment_inputs"])

    def test_captured_basis_original_owners_protected_until_success_or_failure(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import patch
        import sys
        from pathlib import Path
        import json
        from msplatform.applications.split_scalar_fields import prepare_split_scalar_world
        from msplatform.applications.simion_model_execution import _protected_source
        from msplatform.io.manifest_records import file_record
        binding = self.resolve()
        def ref(name):
            return {'manifest':{'path':str(self.helper.root/(name+'.json')),'bytes':1,'sha256':'0'*64}, 'product_id':name}
        field, origin, geometry = ref('field'), ref('origin'), ref('geometry')
        binding['geometry_reference']=geometry
        for name in ('off','on'):
            binding['bases'][name]['reference']=ref(name)
            binding['bases'][name]['field_solution_reference']=ref(name+'_solution')
        carriers={role:{'path':str(self.helper.root/(role+'.pa')),'bytes':10,'sha256':'0'*64}
                  for role in ('flight_tube','reflectron','accelerator','detector')}
        source=SimpleNamespace(reference=field,metadata={'ground_representation':'analytic_zero_on_native_geometry',
                                                         'ground_source_reference':origin})
        roots=[];records=[]
        for name in ('original_failed','original_prepared'):
            root=self.helper.root/name;root.mkdir();path=root/'run_manifest.json'
            member=root/'member.dat';member.write_text('protected',encoding='utf8')
            document=dict(schema_version=2,role='simulation_run_manifest',run_id=name,project='instrument_assembly',
                mode='fields_only',status='success',inputs={},outputs=[file_record(member,'required_evidence')])
            config=root/'run_config.json';config.write_text(json.dumps({'schema_version':1,'run_id':name,
                'project':'instrument_assembly','mode':'fields_only','inputs':{}}),encoding='utf8')
            document['run_config']=file_record(config,'required_evidence')
            path.write_text(json.dumps(document),encoding='utf8')
            (root/'.run_terminal_publication.lock').touch()
            roots.append(root);records.append(file_record(path,'required_evidence'))
        context=SimpleNamespace(tools={'simion':Path(sys.executable)},workspace=self.helper.root,
                                execution_root=self.helper.root/'exec')
        selection={'geometry_artifact':geometry,'samples':{'off':ref('off'),'on':ref('on')}}
        from msplatform.storage import ArtifactStore
        store=ArtifactStore(self.helper.root/'store')
        stage={'limits':{'transient_run_directory_bytes':1024},'artifact_retention':{}}
        session=SimpleNamespace(artifact_root=self.helper.root)
        should_fail=[True]
        def run_owner(*args,**kwargs):
            authorities=[value['manifest_record'] for value in kwargs['source_references']]
            for record,root in zip(records,roots,strict=True):
                self.assertIn(record,authorities)
                _protected_source(session,record,required_paths=[root/'member.dat'])
                with self.assertRaises(PermissionError):Path(record['path']).write_text('mutate')
            if should_fail[0]: raise RuntimeError('inert owner failure')
            from msplatform.execution.native_artifact_controls import current_native_artifact_scope
            work = current_native_artifact_scope()['work_directory']
            (Path(work) / 'result.json').write_text('{}', encoding='utf8')
            return {'manifest':{'path':'inert'}}
        with patch('msplatform.execution.stage_policy.read_stage_policy',return_value=(stage,{})),\
             patch('msplatform.execution.native_source_guard.guard_native_source',side_effect=lambda *a,**k:nullcontext(source)),\
             patch('msplatform.applications.split_scalar_fields._admit_world',return_value=(source,self.model,binding,carriers)),\
             patch('msplatform.results.scalar_sample_lineage.basis_original_owner_refs',return_value=records),\
             patch('msplatform.execution.owner.run_managed_stage',side_effect=run_owner),\
             patch('msplatform.results.artifacts.open_artifact',return_value='inert published'):
            with self.assertRaisesRegex(RuntimeError,'inert owner failure'):
                prepare_split_scalar_world(field,scalar_field_basis=selection,context=context,artifact_store=store)
            for record in records:
                with Path(record['path']).open('ab'): pass
            should_fail[0]=False
            self.assertEqual(prepare_split_scalar_world(field,scalar_field_basis=selection,context=context,artifact_store=store),
                             'inert published')
        for record in records:
            with Path(record['path']).open('ab'): pass
        with self.assertRaisesRegex(ValueError,'managed native Store scope'):
            _protected_source(session,records[0],required_paths=[roots[0]/'member.dat'])

    def test_normal_solution_declared_prepared_owner_and_forgery_rejection(self):
        from types import SimpleNamespace
        from msplatform.results.scalar_sample_lineage import basis_original_owner_refs
        from msplatform.results import comsol_field_source as source_decoder
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.io.manifest_records import file_record
        root=self.helper.root;prepared_root=root/'prepared-owner';prepared_root.mkdir()
        prepared_doc={'role':'simulation_run_manifest','status':'success','products':{'model':{
            'kind':'prepared_model','status':'complete','metadata':{'backend':'comsol'}}},'inputs':{},'outputs':[]}
        publish_terminal_state(prepared_root,{'status':'success'},prepared_doc)
        prepared=file_record(prepared_root/'run_manifest.json','required_evidence')
        meta={'scope':'single_stationary_workpoint'}
        def make_source(bound=True):
            solution_root=root/('single-solution' if bound else 'unbound-solution');solution_root.mkdir()
            manifest={'role':'simulation_run_manifest','status':'success','inputs':{'prepared':prepared} if bound else {},
                'outputs':[],'products':{'solution':{'kind':'field_solution','status':'complete',
                'metadata':meta,'data':{'prepared_manifest':prepared}}}}
            publish_terminal_state(solution_root,{'status':'success'},manifest)
            path=solution_root/'run_manifest.json'
            return SimpleNamespace(metadata=meta,data_records={'prepared_manifest':prepared},manifest_location=path,
                reference={'manifest':file_record(path,'required_evidence'),'product_id':'solution'})
        source=make_source()
        self.assertEqual(basis_original_owner_refs(source, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion)),[prepared])
        bad=copy.deepcopy(source.data_records);bad['prepared_manifest']['sha256']='0'*64
        altered=SimpleNamespace(metadata=meta,data_records=bad,manifest_location=source.manifest_location,reference=source.reference)
        with self.assertRaisesRegex(ValueError,'binding differs'):basis_original_owner_refs(altered, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))
        prepared_bytes=(prepared_root/'run_manifest.json').read_bytes()
        (prepared_root/'run_manifest.json').write_text('{}',encoding='utf8')
        with self.assertRaises(AssertionError):basis_original_owner_refs(source, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))
        (prepared_root/'run_manifest.json').write_bytes(prepared_bytes)
        with self.assertRaisesRegex(ValueError,'binding differs'):basis_original_owner_refs(make_source(bound=False), resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))
        self.assertEqual(basis_original_owner_refs(SimpleNamespace(metadata=meta,data_records={}), resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion)),[])

    def test_captured_owner_chain_reads_real_records_and_refuses_tamper(self):
        import json
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.results.scalar_sample_lineage import basis_original_owner_refs
        from msplatform.results import comsol_field_source as source_decoder
        from msplatform.io.manifest_records import file_record
        import os
        manifest = os.environ.get('MASS_SPECTROMETRY_RECOVERED_BASIS_MANIFEST')
        required = os.environ.get('MASS_SPECTROMETRY_REQUIRE_RECOVERED_BASIS') == '1'
        if not manifest:
            if required:
                self.fail('required recovered basis manifest is not configured')
            self.skipTest('NOT_EXECUTED: recovered basis manifest is not configured')
        path = Path(manifest)
        self.assertTrue(path.is_file(), 'configured recovered basis manifest is missing')
        doc=json.loads(path.read_text(encoding='utf8'));product=doc['products']['background']
        source=SimpleNamespace(metadata=product['metadata'],data_records=product['data'],manifest_location=path,
            reference={'manifest':file_record(path,'required_evidence'),'product_id':'background'})
        owners=basis_original_owner_refs(source, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))
        self.assertEqual([Path(value['path']).parent.name for value in owners],
            ['20261127_015508__sim__comsol__pulse-basis-fd136b758ffa',
             '20261127_012811__build__comsol__assembly-model-1339a08c0e14'])
        with patch('msplatform.results.comsol_field_source.resolve_model_source_manifests',return_value=(source.reference['manifest'],None)):
            with self.assertRaisesRegex(ValueError,'failed original owner'):basis_original_owner_refs(source, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))
        other=SimpleNamespace(metadata={'scope':'single_stationary_workpoint'},data_records={})
        self.assertEqual(basis_original_owner_refs(other, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion)),[])
        bad=copy.deepcopy(product['data']);bad['prepared_manifest']['sha256']='0'*64
        altered=SimpleNamespace(metadata=source.metadata,data_records=bad,manifest_location=path,reference=source.reference)
        with self.assertRaises((AssertionError,ValueError)):basis_original_owner_refs(altered, resolve_source_manifests=partial(source_decoder.resolve_model_source_manifests, writer_validator=validate_writer_completion))

    def test_worker_publishes_borrowed_lineage_with_inert_owner(self):
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import sys
        from msplatform.applications.split_scalar_fields import execute_split_scalar_world
        from msplatform.io.manifest_records import file_record
        from msplatform.results.artifacts import OpenedArtifact
        base = self.helper.root
        binding = self.resolve()
        manifest = base / "inert-manifest.json"
        manifest.write_text("inert", encoding="utf-8")
        reference = {"manifest": file_record(manifest), "product_id": "field"}
        binding["geometry_reference"] = reference
        for name in ("off", "on"):
            binding["bases"][name]["reference"] = reference
            binding["bases"][name]["field_solution_reference"] = reference
        data = base / "inert-data.json"
        data.write_text("inert", encoding="utf-8")
        record = file_record(data)
        source = OpenedArtifact(kind="field_bundle", product_id="field", producer={},
            reference=reference, manifest_location=manifest,
            metadata={"backend": "simion", "ground_source_reference": reference},
            records={"compiled_model": record}, paths={"compiled_model": data})
        carriers = {}
        for role in ("flight_tube", "reflectron", "accelerator", "detector"):
            path = base / (role + ".pa")
            path.write_bytes(b"inert")
            carriers[role] = file_record(path)
        root = base / "run"
        root.mkdir()
        class InertSession:
            recorded_inputs = {}
            run_dir = root
            artifact_run_dir = root
            input_dir = root / "inputs"
            log_dir = root / "logs"
            context = SimpleNamespace(tools={"simion": Path(sys.executable)})
            expected_operation_ids = ("background_build", "background_verify", "collision_iob_build", "collision_iob_verify")
            @staticmethod
            def canonical_path(path): return Path(path).resolve()
            @staticmethod
            def declare_file(path, role): pass
            def add_input(self, name, record): self.recorded_inputs[name] = record
            @staticmethod
            def add_inputs(rows): list(rows)
            def run_process(self, operation, **kwargs):
                from msplatform.io.manifest_records import verify_record
                for name, row in self.recorded_inputs.items():
                    if name.startswith('world_implementation_'):
                        self.assert_immutable(row, kwargs['immutable_input_records'])
                        verify_record(name, row)
                index = self.expected_operation_ids.index(operation) + 1
                self.log_dir.mkdir(parents=True, exist_ok=True)
                marker = {"background_build": "NUMERICAL_CARRIER_REOPEN=PASS",
                          "background_verify": "NUMERICAL_CARRIER_COLD_REOPEN=PASS",
                          "collision_iob_build": "SINGLE_REFLECTION_GEOMETRY_IOB=PASS",
                          "collision_iob_verify": "SPLIT_SCALAR_WORLD_PRIORITY=PASS"}[operation]
                (self.log_dir / f"operation_{index:04d}.stdout.log").write_text(marker, encoding="utf-8")
                if operation == "background_build":
                    (root / "simion/world/background.pa").write_bytes(b"inert")
                if operation == "collision_iob_build":
                    (root / "simion/world/world.iob").write_bytes(b"inert")
                    (root / "simion/world/world.fly2").write_bytes(b"inert")
            @staticmethod
            def assert_immutable(record, records):
                if record not in records:
                    raise AssertionError('implementation source is not protected during native operation')
        with patch("msplatform.applications.split_scalar_fields._admit_world", return_value=(source,self.model,binding,carriers)),\
             patch("msplatform.results.artifacts.open_artifact", return_value=source),\
             patch("msplatform.applications.simion_model_execution._protected_source"):
            session = InertSession()
            result = execute_split_scalar_world(session, fields_reference=reference, scalar_field_basis={}, limits={})
        from msplatform.applications.split_scalar_fields import _world_implementation_records
        for name, original in _world_implementation_records().items():
            self.assertEqual(session.recorded_inputs['world_implementation_source_' + name], original)
            copied = session.recorded_inputs['world_implementation_' + name]
            self.assertTrue(Path(copied['path']).is_relative_to(root))
            self.assertEqual((copied['bytes'], copied['sha256']), (original['bytes'], original['sha256']))
        product = result["manifest_extra_fields"]["products"]["fields"]
        self.assertEqual(product["metadata"]["collision_source_reference"], reference)
        self.assertEqual(product["metadata"]["world_slots"]["detector"], 5)
        self.assertEqual(product["metadata"]["field_source"], "comsol_off_on_scalar_samples")
        self.assertEqual(product["metadata"]["refine_calls"], 0)
        self.assertEqual(product["metadata"]["fly_calls"], 0)

    def test_lua_core_rejects_swapped_world_priority_before_native_open(self):
        import os
        from pathlib import Path
        import shutil
        import subprocess
        if "SIMION_LUA_EXE" in os.environ:
            lua = os.environ["SIMION_LUA_EXE"]
            self.assertTrue(lua, "Explicit SIMION_LUA_EXE is empty")
            self.assertTrue(Path(lua).is_file(), f"Explicit SIMION_LUA_EXE is unavailable: {lua}")
            lua = str(Path(lua).resolve())
        else:
            lua = shutil.which("lua") or shutil.which("lua5.1")
            if lua is None:
                self.skipTest("standalone Lua unavailable")
        root = self.helper.root
        control = root / "empty.fly2"
        control.write_text("particles{coordinates=0,}", encoding="ascii")
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.adapters.simion.lua_serialization import lua_value
        roles = ["flight_tube", "background", "reflectron", "accelerator", "detector"]
        spec = {"schema_version": 1, "role": "split_scalar_world_iob_build",
                "instances": [{"role": role, "instance_index": i, "priority_number": i}
                              for i,role in enumerate(roles,1)],
                "output_iob": str(root / "out.iob"), "seed_iob": str(root / "seed.iob"),
                "empty_particle_control": str(control)}
        harness = root / "reject-world.lua"
        harness.write_text("local spec=" + lua_value(spec) + "\n" +
            "assert(loadfile(" + lua_value(str(native_resource_path("iob_core.lua"))) + "))()(spec,'build_geometry',function(s) return s end)\n", encoding="utf-8")
        result = subprocess.run([lua, str(harness)], cwd=root, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("IOB role/order differs", result.stderr)
