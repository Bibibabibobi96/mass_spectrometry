"""Admission of SDS recording semantics, without a native solver."""
from copy import deepcopy
import unittest

from msplatform.inputs.native_trace_contract import CONSTANTS, _options


class SdsOptionsTests(unittest.TestCase):
    def test_sds_preserves_original_complete_mother_refusal_without_changing_generic_release(self):
        import tempfile
        from pathlib import Path
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.particle_release.release import validate_release_spec
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture
        with tempfile.TemporaryDirectory() as directory:
            author = write_dual_cone_author_fixture(Path(directory))
            raw = __import__('json').loads(author.read_text())
            source = raw['release']['release_spec']
            source['mother_particle_count'] = source['particle_count'] + 1
            validate_release_spec(source)  # Prefix batches remain legal in generic releases.
            author.write_text(__import__('json').dumps(raw), encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'complete declared mother'):
                read_trace_author(author)

    def test_transport_has_no_fresh_fallback_and_freezes_current_source_basename(self):
        import importlib
        import inspect
        from pathlib import Path
        from msplatform.adapters.simion import dual_cone_transport_operations as operations
        from msplatform.applications import dual_cone_native as preparation
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.backends.simion.dual_cone_transport_execution')
        self.assertFalse(hasattr(operations, 'plan_transport_operations'))
        self.assertFalse(hasattr(operations, 'NATIVE_OPERATION_IDS'))
        self.assertFalse(hasattr(operations, '_prepare_execution_inputs'))
        for name in ('selected_plan', 'model_projection'):
            self.assertIs(inspect.signature(preparation._prepare_execution_inputs).parameters[name].default, inspect.Parameter.empty)
        self.assertIn('frozen / Path(__file__).name', Path(preparation.__file__).read_text(encoding='utf8'))
        with self.assertRaises(TypeError):
            preparation._prepare_execution_inputs(None, request={})
        with self.assertRaises(ValueError):
            preparation._prepare_execution_inputs(None, request={}, selected_plan={}, model_projection=None, admitted_gas=None, gas_field=None, gas_metadata=None)
        with self.assertRaisesRegex(ValueError, 'explicit SavedFly plan'):
            preparation._prepare_execution_inputs(None, request={}, selected_plan=None, model_projection=None, admitted_gas=None, gas_field=None, gas_metadata=None)

    def test_current_stage_application_has_one_way_sources_and_no_target_bypass(self):
        import ast
        import importlib
        import tempfile
        from pathlib import Path
        from msplatform.applications import dual_cone_native, native_tracing
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.io.file_identity import file_sha256
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture
        for name in ('build_geometry', 'prepare_model', 'solve_fields', '_trace_from_saved_fields'):
            self.assertEqual(getattr(dual_cone_native, name).__module__, dual_cone_native.__name__)
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.workflows.dual_cone_stages')
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.backends.simion.dual_cone_stages')
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.backends.simion.dual_cone_stage_execution')
        for node in ast.walk(ast.parse(Path(dual_cone_native.__file__).read_text(encoding='utf8'))):
            modules = ([node.module] if isinstance(node, ast.ImportFrom) else
                       [name.name for name in node.names] if isinstance(node, ast.Import) else [])
            for module in modules:
                self.assertFalse(module and module.startswith(('msplatform.compute', 'msplatform.workflows')), module)
        with tempfile.TemporaryDirectory() as directory:
            inputs = read_trace_author(write_dual_cone_author_fixture(Path(directory))).to_dict()
            sources = native_tracing._native_owner_sources(inputs)
            for stage in ('geometry', 'model', 'field', 'trace'):
                self.assertEqual(sources[stage]['applications/dual_cone_native.py'], file_sha256(dual_cone_native.__file__))
                self.assertNotIn('results/dual_cone_sds_source.py', sources[stage])
            # A changed admission owner must invalidate every stage source identity.
            from unittest.mock import patch
            original_hash = native_tracing.file_sha256
            def changed_owner(path):
                return 'A' * 64 if Path(path).resolve() == Path(dual_cone_native.__file__).resolve() else original_hash(path)
            with patch.object(native_tracing, 'file_sha256', side_effect=changed_owner):
                changed = native_tracing._native_owner_sources(inputs)
            for stage in ('geometry', 'model', 'field', 'trace'):
                self.assertNotEqual(sources[stage], changed[stage])


    def test_stage_bridge_binds_actual_application_and_native_action_without_running(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import dual_cone_native
        from msplatform.adapters.simion.dual_cone_stage_operations import execute_geometry
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tool = root / 'simion.exe'; tool.write_bytes(b'INERT_NOT_EXECUTABLE')
            policy = root / 'stage.json'; policy.write_text('{}')
            store = object()
            stage = dict(runtime={}, limits=dict(transient_run_directory_bytes=1024), artifact_retention={})
            with patch('msplatform.execution.stage_policy.read_stage_policy',
                       return_value=(stage, file_record(policy, 'required_evidence'))),                  patch('msplatform.execution.owner.current_managed_native_store', return_value={'store': store}),                  patch('msplatform.execution.owner.run_managed_stage', return_value={'manifest': {}}) as owner,                  patch.object(dual_cone_native, 'open_artifact', return_value='read-current-product'):
                self.assertEqual(dual_cone_native._run(SimpleNamespace(tools={'simion': tool}),
                    'dual_cone_geometry', ['build_geometry'], execute_geometry, {}, [], 'geometry_artifact'),
                    'read-current-product')
            call = owner.call_args.kwargs
            self.assertIs(call['artifact_store'], store)
            application = file_record(Path(dual_cone_native.__file__).resolve(), 'required_evidence')
            implementation = file_record(Path(execute_geometry.__code__.co_filename).resolve(), 'required_evidence')
            self.assertEqual(call['action_record'], application)
            self.assertIn(application, call['commitment_inputs'])
            self.assertIn(implementation, call['commitment_inputs'])

    def test_direct_stage_protects_admission_owner_through_native_action(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.applications import dual_cone_native
        from msplatform.adapters.simion.dual_cone_stage_operations import execute_geometry
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tool = root / 'simion.exe'; tool.write_bytes(b'INERT_NOT_EXECUTABLE')
            source = root / 'application.py'; source.write_bytes(b'IMMUTABLE_APPLICATION_SOURCE')
            policy = root / 'stage.json'; policy.write_text('{}')
            stage = dict(runtime={}, limits=dict(transient_run_directory_bytes=1024), artifact_retention={})
            store = object()
            original = source.read_bytes()
            def native_action(*args, **kwargs):
                self.assertEqual(kwargs['commitment_inputs'][1], file_record(source, 'required_evidence'))
                with self.assertRaises(PermissionError):
                    source.write_bytes(b'CHANGED_DURING_NATIVE_ACTION')
                self.assertEqual(source.read_bytes(), original)
                raise RuntimeError('controlled native action failure')
            with patch.object(dual_cone_native, '__file__', str(source)), \
                    patch('msplatform.execution.stage_policy.read_stage_policy', return_value=(stage, file_record(policy, 'required_evidence'))), \
                    patch('msplatform.execution.owner.current_managed_native_store', return_value={'store': store}), \
                    patch('msplatform.execution.owner.run_managed_stage', side_effect=native_action):
                with self.assertRaisesRegex(RuntimeError, 'controlled native action failure'):
                    dual_cone_native._run(SimpleNamespace(tools={'simion': tool}), 'dual_cone_geometry',
                        ['build_geometry'], execute_geometry, {}, [], 'geometry_artifact')
            self.assertEqual(source.read_bytes(), original)
            source.write_bytes(b'GUARD_RELEASED_AFTER_FAILURE')

    def test_sds_helpers_have_single_scientific_owners(self):
        from msplatform.adapters.simion import dual_cone_transport_operations as dual_cone_transport
        from msplatform.assembly.dual_cone_source_placement import source_placement
        from msplatform.applications.dual_cone_native import admit_sds_gas_field
        self.assertFalse(hasattr(dual_cone_transport, 'source_placement'))
        self.assertFalse(hasattr(dual_cone_transport, 'admit_sds_gas_field'))
        self.assertEqual(source_placement.__module__, 'msplatform.assembly.dual_cone_source_placement')
        self.assertEqual(admit_sds_gas_field.__module__, 'msplatform.applications.dual_cone_native')
        import importlib
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('msplatform.results.dual_cone_sds_source')

    def test_sds_admission_preserves_product_bytes_and_rejects_mismatch_and_tamper(self):
        import json
        import tempfile
        from pathlib import Path
        from msplatform.applications.dual_cone_native import admit_sds_gas_field
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_cfd_gas_field
        from msplatform.contracts.gas_species import NITROGEN
        from msplatform.results.gas_field import read_gas_field
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_support.dual_cone_current_gas import current_gas_fixture
        config = Path(__file__).resolve().parents[2] / 'src/msplatform/components/dual_cone_tandem_quadrupole/config'
        interface = json.loads((config / 'gas_field_interface.json').read_text(encoding='utf8'))
        with tempfile.TemporaryDirectory() as directory:
            fixture = current_gas_fixture(ArtifactStore(Path(directory) / 'store'), cover_transport_domain=True)
            product = read_gas_field(fixture['reference'])
            artifact = product.artifact
            original = {name: artifact.data_path(name).read_bytes() for name in artifact.data_records}
            geometry = product.data.documents['geometry']
            opened, field, metadata, environment = admit_sds_gas_field(fixture['reference'],
                environment_bytes=original['environment'], resolved=geometry, interface=interface)
            expected_field, expected_metadata = prepare_cfd_gas_field(product.data, interface=interface,
                producer_reference=artifact.reference, source_records=artifact.data_records)
            self.assertEqual(field, expected_field)
            self.assertEqual(metadata, expected_metadata)
            self.assertEqual(environment.fields, (field.spec,))
            self.assertEqual(field.spec.composition[0].mass_amu, NITROGEN['mass_amu'])
            self.assertEqual(opened.artifact.reference, artifact.reference)
            with self.assertRaisesRegex(ValueError, 'environment differs'):
                admit_sds_gas_field(fixture['reference'], environment_bytes=original['environment'] + b' ',
                    resolved=geometry, interface=interface)
            with self.assertRaisesRegex(ValueError, 'geometry differs'):
                admit_sds_gas_field(fixture['reference'], environment_bytes=original['environment'],
                    resolved=dict(geometry, extra_geometry='not selected'), interface=interface)
            self.assertEqual(original, {name: artifact.data_path(name).read_bytes() for name in artifact.data_records})
            artifact.data_path('science_author').write_bytes(original['science_author'] + b' ')
            with self.assertRaisesRegex(AssertionError, 'science_author byte count changed'):
                admit_sds_gas_field(fixture['reference'], environment_bytes=original['environment'],
                    resolved=geometry, interface=interface)

    def test_callback_samples_are_explicit_and_not_exact_observation_times(self):
        options = {"schema_version": 4, "label": "sds", "constants_version": CONSTANTS["version"],
                   "gas_environment": {"status": "sds", "path": "sds.json", "sha256": "A" * 64},
                   "field_source": {"kind": "simion_native"}, "particle_tracer": "simion",
                   "field_assembly_strategy": "native_domain_composition",
                   "particle_field_coupling": "external_given_field",
                   "recording": {"mode": "actual_callback_samples", "sample_interval_us": 0.5,
                                 "end_time_us": 10.}}
        _options(options)
        exact = deepcopy(options)
        exact["recording"] = {"mode": "observation_times", "observation_times_us": [0, 1]}
        with self.assertRaisesRegex(ValueError, "actual callback"):
            _options(exact)
        vacuum = deepcopy(options)
        vacuum["gas_environment"] = {"status": "vacuum"}
        with self.assertRaisesRegex(ValueError, "SIMION SDS"):
            _options(vacuum)
        invalid = deepcopy(options)
        invalid["recording"]["sample_interval_us"] = 0.
        with self.assertRaisesRegex(ValueError, "sample_interval_us"):
            _options(invalid)


    def test_materializes_only_verified_frozen_inputs(self):
        import tempfile
        from pathlib import Path
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import _materialize_sds_inputs
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            recipe = read_trace_author(write_dual_cone_author_fixture(root / "author")).to_dict()
            result = _materialize_sds_inputs(recipe, root / "frozen")
            self.assertEqual(set(result["identities"]), {path.name for path in result["sds_dir"].iterdir()})
            self.assertTrue(result["source_path"].is_file())
            self.assertTrue(result["numerics_path"].is_file())
            self.assertTrue(result["environment_bytes"])
            recipe["resource_snapshots"]["sds"]["sds_environment.json"]["sha256"] = "0" * 64
            with self.assertRaises(ValueError):
                _materialize_sds_inputs(recipe, root / "tampered")
            self.assertFalse((root / "tampered").exists())


    def test_sds_planning_requires_explicit_source_frame_registration(self):
        import tempfile
        from pathlib import Path
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import _assembly
        from msplatform.applications.native_tracing import compile_sds_inputs
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            recipe = read_trace_author(write_dual_cone_author_fixture(Path(temporary))).to_dict()
            instrument = _assembly(recipe)
            recipe["model_input_sources"].pop("source_to_device", None)
            with self.assertRaisesRegex(ValueError, "source.*transform"):
                compile_sds_inputs(recipe, instrument)
            # Synthetic frame identity demonstrates contract routing only; it is not measured registration.
            recipe["model_input_sources"]["source_to_device"] = {
                "schema_version": 1, "role": "rigid_transform", "from_frame_id": "multipole_cartesian_z_axis_v1",
                "to_frame_id": "dual_cone_interface_local", "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "translation_mm": [0, 0, 0]}
            result = compile_sds_inputs(recipe, instrument)
            self.assertEqual(result["source_frame_id"], "dual_cone_interface_local")


    def test_sds_stage_orchestration_uses_guarded_gas_and_all_four_existing_owners(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import _assembly, _materialize_sds_inputs, _run_sds_stages
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            recipe = read_trace_author(write_dual_cone_author_fixture(root / "author")).to_dict()
            recipe["model_input_sources"]["source_to_device"] = {
                "schema_version": 1, "role": "rigid_transform", "from_frame_id": "multipole_cartesian_z_axis_v1",
                "to_frame_id": "dual_cone_interface_local", "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "translation_mm": [0, 0, 0]}
            inputs = _materialize_sds_inputs(recipe, root / "frozen")
            gas = SimpleNamespace(reference={"manifest": {"sha256": "A" * 64}, "product_id": "gas_field"})
            context = SimpleNamespace(workspace=root)
            values = [object(), object(), object(), object()]
            calls = []
            def reference(store, stack, key, produce, **kwargs):
                calls.append(kwargs["kind"])
                return produce(), {"asset_id": None, "task_key": key}
            with patch("msplatform.applications.native_tracing._native_reference", side_effect=reference), \
                    patch("msplatform.applications.dual_cone_native.admit_sds_gas_field",
                          return_value=(None, None, None, SimpleNamespace(to_dict=lambda: {"typed": True}))), \
                    patch("msplatform.applications.dual_cone_native.build_geometry", return_value=values[0]), \
                    patch("msplatform.applications.dual_cone_native.prepare_model", return_value=values[1]), \
                    patch("msplatform.applications.dual_cone_native.solve_fields", return_value=values[2]), \
                    patch("msplatform.applications.dual_cone_native._trace_from_saved_fields", return_value=values[3]) as track:
                result, receipts = _run_sds_stages(recipe, _assembly(recipe), inputs, gas, store=None, stack=None,
                    context=context, claims=[], calls=[], account=lambda _: None, invoke=lambda action: action(),
                    implementation={"scope": "inert fixture"}, clock_authority_reference={})
                changed = deepcopy(recipe)
                changed["recording"]["sample_interval_us"] *= 2
                _, changed_receipts = _run_sds_stages(changed, _assembly(changed), inputs, gas, store=None, stack=None,
                    context=context, claims=[], calls=[], account=lambda _: None, invoke=lambda action: action(),
                    implementation={"scope": "inert fixture"}, clock_authority_reference={})
            self.assertIs(result, values[3])
            self.assertEqual(calls, ["geometry_artifact", "prepared_model", "field_bundle", "trajectory_result"] * 2)
            for name in ("geometry", "model", "fields"):
                self.assertEqual(receipts[name]["task_key"], changed_receipts[name]["task_key"])
            self.assertNotEqual(receipts["trace"]["task_key"], changed_receipts["trace"]["task_key"])
            self.assertEqual(set(receipts), {"geometry", "model", "fields", "trace"})
            self.assertEqual(track.call_args.kwargs["expected_gas_environment"], {"typed": True})
            self.assertEqual(track.call_args.kwargs["gas_field_reference"], gas.reference)


    def test_sds_publishes_and_cold_reads_through_actual_store_with_inert_trajectory(self):
        from contextlib import contextmanager
        import sys
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        import numpy as np
        from msplatform.physics import CONSTANTS as PHYSICAL
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.results.model import TraceResult
        from msplatform.results.detector_observation import detector_observation
        from msplatform.results.particle_data import write_particle_data
        from msplatform.storage import ArtifactStore
        from msplatform.applications.native_tracing import _execute_sds
        from msplatform.particle_release.realization import realize_particle_release, particle_document
        from msplatform.applications.tracing import inspect_results
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            author = write_dual_cone_author_fixture(root / "author")
            recipe = read_trace_author(author).to_dict()
            recipe["model_input_sources"]["source_to_device"] = {
                "schema_version": 1, "role": "rigid_transform", "from_frame_id": "multipole_cartesian_z_axis_v1",
                "to_frame_id": "dual_cone_interface_local", "rotation": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "translation_mm": [0, 0, 0]}
            packet = particle_document(realize_particle_release(recipe["resolved_release"])[0])
            initial, terminal = [], []
            for row in packet["rows"]:
                position = [row["position_" + axis + "_mm"] / 1000 for axis in "xyz"]
                velocity = [row["velocity_" + axis + "_m_s"] for axis in "xyz"]
                initial.append(dict(particle_id=row["particle_id"], species_id=row["species_id"], position_m=position,
                    velocity_m_s=velocity, time_s=0., mass_kg=row["mass_amu"] * PHYSICAL["atomic_mass_constant_kg"],
                    charge_state=row["charge_state"], charge_c=row["charge_state"] * PHYSICAL["elementary_charge_c"],
                    weight=1., parent_particle_id=None, lineage_status="primary_birth"))
                terminal.append(dict(particle_id=row["particle_id"], species_id=row["species_id"], position_m=position,
                    velocity_m_s=velocity, time_s=0., physical_outcome="unknown", stop_reason="time_limit", component_id=None,
                    electrode_id=None, surface_id=None, attribution_method="unavailable", attribution_status="unavailable",
                    started=True, backend_version="inert", native_termination_code=None, native_entity_id=None, detail=None))
            arrays = dict(particle_id=np.empty(0, dtype="int64"), time_s=np.empty(0),
                          position_m=np.empty((0, 3)), velocity_m_s=np.empty((0, 3)))
            data = TraceResult(initial, terminal, [], arrays, "succeeded",
                               dict(status="complete", detector_observation=detector_observation("not_requested", [row["particle_id"] for row in initial], reason="not requested")))
            trajectory_dir = root / "trajectory"
            trajectory_dir.mkdir()
            write_particle_data(trajectory_dir, data, metadata={"schema_version": 2, "initial_state_basis": "native_birth_verified",
                "frame_id": "dual_cone_interface_local", "clock": {"basis": "experiment_relative", "unit": "s", **packet["clock"]},
                "species": recipe["species"]})
            trajectory = SimpleNamespace(data_path=lambda key: trajectory_dir / "execution.json")
            gas = SimpleNamespace(reference={"manifest": {"path": str(root / "gas"), "sha256": "A" * 64}, "product_id": "gas_field"})
            @contextmanager
            def guarded(*args, **kwargs):
                yield gas
            workspace = root / "workspace"
            workspace.mkdir()
            context = SimpleNamespace(workspace=workspace, tools={"simion": Path(sys.executable)})
            store = ArtifactStore(root / "store")
            run_id, work = store.begin_run()
            (work / "author.json").write_bytes(author.read_bytes())
            with patch("msplatform.execution.native_source_guard.guard_native_source", guarded), \
                    patch("msplatform.applications.native_tracing._native_owner_evidence", return_value={"kind": "inert"}), \
                    patch("msplatform.applications.native_tracing._run_sds_stages", return_value=(trajectory, {})):
                with store.run_writer(run_id), store.reserve(100_000_000) as reservation:
                    store.mark_running(run_id)
                    _execute_sds(store, recipe, context, run_id, work, reservation, None, 100_000_000)
            self.assertEqual(inspect_results(run_id, artifact_root=store.root)["run_state"]["execution_status"], "succeeded")


    def test_sds_compilation_preflight_does_not_claim_unread_cfd(self):
        import tempfile
        from pathlib import Path
        from msplatform.inputs.tracing_author import read_trace_author
        from msplatform.applications.native_tracing import _assembly, _preflight_sds
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            recipe = read_trace_author(write_dual_cone_author_fixture(Path(temporary))).to_dict()
            report = _preflight_sds(recipe, _assembly(recipe), context=None, artifact_store=None)
            self.assertEqual(report["gas_source_admission"], "not_checked_without_context")
            self.assertFalse(report["native_verified"])
            self.assertIsNone(report["host_available"])


    def test_sds_identity_ignores_only_request_location(self):
        import tempfile
        from pathlib import Path
        from msplatform.inputs.tracing_author import read_trace_author
        from tests.contracts.test_support.dual_cone_native_author import write_dual_cone_author_fixture

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            author = write_dual_cone_author_fixture(root)
            original = read_trace_author(author).to_dict()
            (root / "renamed.json").write_bytes((root / "sds_request.json").read_bytes())
            other = root / "other.json"
            import json
            raw=json.loads(author.read_bytes());raw['gas_environment']['path']='renamed.json'
            other.write_text(json.dumps(raw),encoding='utf-8')
            self.assertEqual(read_trace_author(other).to_dict()['input_id'], original['input_id'])


if __name__ == "__main__":
    unittest.main()
