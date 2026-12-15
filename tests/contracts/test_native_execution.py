"""Public native preparation contracts; no solver execution is claimed here."""
from tests.contracts.test_support.ip_mr_requests import current_fixture
from contextlib import redirect_stderr, redirect_stdout, ExitStack, contextmanager
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from msplatform.cli import main
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import preflight_native
from msplatform.applications.native_tracing import _native_reference
from msplatform.inputs.native_trace_request import NativeTraceRequest
from msplatform.compute.trace_input import calculate_trace_input
from msplatform.storage import ArtifactStore

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "src/msplatform/examples"



class NativeExecutionTests(unittest.TestCase):
    def test_scoped_mr_assembly_preserves_parent_boundary(self):
        from msplatform.inputs.native_trace_contract import _assembly as compile_identity
        from msplatform.applications.native_tracing import _assembly as assemble_trace
        source = current_fixture()
        inputs = {'component_requests': source['component_requests'], 'composition': source['composition'],
                  'local_scope': {'instance_ids': ['mrtof'], 'research_scope': 'local original-birth trace',
                                  'boundary_assumptions': 'explicit independent source and sampled field'}}
        frozen = compile_identity(inputs)
        actual = assemble_trace(inputs)
        self.assertEqual(frozen['composition_plan'], actual.composition_plan)
        self.assertEqual(actual.composition_plan['schema_version'], 9)
        self.assertNotIn('recipe', actual.composition_plan)
        self.assertNotIn('recipe_id', actual.composition_plan)
        self.assertEqual(actual.composition_plan['composition'], source['composition'])
        self.assertEqual(actual.composition_plan['scope']['instance_ids'], ['mrtof'])
        self.assertEqual(actual.composition_plan['scope']['boundary_connection_ids'], ['ip_to_mr'])
        self.assertEqual(actual.composition_plan['local_scope'], inputs['local_scope'])
        inputs.update(schema_version=4, field_source={'kind': 'simion_native'}, particle_tracer='simion',
            field_assembly_strategy='sampled_joint_field', gas_environment={'status': 'vacuum'},
            recording={'plane_observations': []}, resource_snapshots={})
        with patch('msplatform.applications.native_tracing.validate_native', return_value=inputs):
            with self.assertRaisesRegex(ValueError, 'sampled SIMION field'):
                preflight_native(inputs)

    def test_native_reservation_counts_only_new_owned_work_growth(self):
        from msplatform.applications.native_tracing import _growth_accountant
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            work = store.new_work()
            (work / "existing").write_bytes(b"old")
            free = [20]
            with patch("msplatform.storage.store.shutil.disk_usage") as disk:
                disk.side_effect = lambda _path: SimpleNamespace(free=free[0])
                with store.reserve(10) as first:
                    account = _growth_accountant(store, first, 10, work)
                    (work / "new").write_bytes(b"123456")
                    free[0] = 14
                    account(work)
                    with store._db() as db:
                        self.assertEqual(db.execute("SELECT remaining FROM reservations WHERE id=?", (first,)).fetchone()[0], 4)
                    account(work)  # Reusing the same bytes does not spend twice.
                    with store.reserve(5):
                        pass
                    with store._db() as db:
                        self.assertEqual(db.execute("SELECT remaining FROM reservations WHERE id=?", (first,)).fetchone()[0], 4)
                    (work / "new").write_bytes(b"1")
                    account(work)
                    (work / "new").write_bytes(b"123456")
                    account(work)
                    with store._db() as db:
                        self.assertEqual(db.execute("SELECT remaining FROM reservations WHERE id=?", (first,)).fetchone()[0], 4)
                with self.assertRaisesRegex(RuntimeError, "failure"):
                    with store.reserve(1):
                        raise RuntimeError("failure")
                with store._db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM reservations").fetchone()[0], 0)

    def test_large_executable_identity_has_an_explicit_evidence_role(self):
        from msplatform.applications.native_tracing import _executable_records
        from msplatform.io.file_identity import file_sha256
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "inert.exe"
            path.write_bytes(b"inert implementation bytes" * 400000)
            self.assertGreater(path.stat().st_size, 8 * 1024 * 1024)
            self.assertEqual(_executable_records({"simion": path}), {
                "simion": {"bytes": path.stat().st_size, "sha256": file_sha256(path)}})

    def test_reference_cache_second_call_verifies_kind_and_avoids_producer(self):
        artifact = SimpleNamespace(kind="geometry_artifact", reference={"manifest": {"path": "inert", "sha256": "A"*64}, "product_id": "geometry"})
        opened = []

        @contextmanager
        def guard(reference, *, expected_kind, expected_artifact_root, artifact_store, asset_ids, _family_guard):
            opened.append(expected_kind)
            self.assertEqual(expected_kind, "geometry_artifact")
            self.assertEqual(expected_artifact_root, Path(directory))
            self.assertIs(artifact_store, store)
            self.assertIsNone(asset_ids)
            self.assertTrue(callable(_family_guard))
            yield artifact

        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            calls = []
            with patch("msplatform.execution.native_source_guard.guard_native_source", guard):
                for expected_reuse in (False, True):
                    with ExitStack() as stack:
                        result, receipt = _native_reference(store, stack, "inert-test-key", lambda: artifact,
                            kind="geometry_artifact", raw_root=Path(directory), claims=[], calls=calls, account=lambda _work: None)
                        self.assertIs(result, artifact)
                        self.assertEqual(receipt["reused"], expected_reuse)
            self.assertEqual(len(calls), 1)
            self.assertEqual(opened, ["geometry_artifact", "geometry_artifact"])
            with patch("msplatform.execution.native_source_guard.guard_native_source", guard), ExitStack() as stack:
                def pinned(key, digest):
                    return _native_reference(store, stack, key, lambda: self.fail("unexpected native launch"),
                        kind="geometry_artifact", raw_root=Path(directory), claims=[], calls=calls,
                        account=lambda _work: None, required_manifest_sha256=digest)

                self.assertIs(pinned("inert-test-key", "A"*64)[0], artifact)
                with self.assertRaisesRegex(ValueError, "differs"):
                    pinned("inert-test-key", "B"*64)
                with self.assertRaisesRegex(ValueError, "rebuilding is disabled"):
                    pinned("missing", "A"*64)
                self.assertEqual(len(calls), 1)

    def test_missing_prepared_model_dependency_refuses_silent_rebuild(self):
        missing = {"old-model": False}
        geometry = SimpleNamespace(kind="geometry_artifact", reference={"manifest": {"path": "geometry"}, "product_id": "geometry"})
        old = SimpleNamespace(kind="prepared_model", reference={"manifest": {"path": "old-model"}, "product_id": "model"})
        new = SimpleNamespace(kind="prepared_model", reference={"manifest": {"path": "new-model"}, "product_id": "model"})
        artifacts = {"geometry": geometry, "old-model": old, "new-model": new}
        @contextmanager
        def guard(reference, **kwargs):
            name = reference["manifest"]["path"]
            if missing.get(name, False):
                raise ValueError("prepared geometry dependency missing")
            yield artifacts[name]
        with tempfile.TemporaryDirectory() as directory:
            store = ArtifactStore(Path(directory) / "store")
            calls = []
            with patch("msplatform.execution.native_source_guard.guard_native_source", guard):
                with ExitStack() as stack:
                    for key, kind, result in (("g", "geometry_artifact", geometry), ("m", "prepared_model", old)):
                        _native_reference(store, stack, key, lambda value=result: value, kind=kind,
                            raw_root=Path(directory), claims=[], calls=calls, account=lambda _: None)
                missing["old-model"] = True
                with ExitStack() as stack:
                    _, geometry_receipt = _native_reference(store, stack, "g", lambda: self.fail("geometry reused"),
                        kind="geometry_artifact", raw_root=Path(directory), claims=[], calls=calls, account=lambda _: None)
                    with self.assertRaisesRegex(ValueError, "prepared geometry dependency missing"):
                        _native_reference(store, stack, "m", lambda: self.fail("unexpected rebuild"),
                            kind="prepared_model", raw_root=Path(directory), claims=[], calls=calls, account=lambda _: None)
                self.assertTrue(geometry_receipt["reused"])
                self.assertEqual(calls, ["g", "m"])

    def test_discovery_author_compiles_pilot_without_selecting_a_time(self):
        from msplatform.applications.native_tracing import compile_simion_model
        with tempfile.TemporaryDirectory() as directory:
            inputs = json.loads((EXAMPLES / "oa_split_tof_native_small_v1.json").read_bytes())
            inputs["drive"]["pulse"] = {"mode": "discover", "width_us": 7.0, "candidate_times_us": [10.0, 20.0]}
            path = Path(directory) / "trace.json"
            path.write_text(json.dumps(inputs), encoding="utf-8")
            resolved = read_trace_author(path).to_dict()
            model = compile_simion_model(resolved)
            self.assertEqual(resolved["drive"]["pulse"]["mode"], "discover")
            self.assertEqual(model.document["drive"]["pulse"], {"mode": "timed", "time_us": 10.0, "width_us": 7.0})
            self.assertTrue(preflight_native(resolved)["implemented"])
            inputs["drive"]["pulse"]["candidate_times_us"] = [20.0, 10.0]
            path.write_text(json.dumps(inputs), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "candidate times"):
                read_trace_author(path)

    def test_author_field_intervention_reaches_public_planner(self):
        from msplatform.applications.native_tracing import _assembly, _flight_request
        from msplatform.inputs.native_trace_contract import _options
        from msplatform.particle_release.realization import realize_particle_release
        with tempfile.TemporaryDirectory() as directory:
            inputs = json.loads((EXAMPLES / "oa_split_tof_native_small_v1.json").read_bytes())
            author = Path(directory) / "trace.json"
            intervention = inputs["recording"]["field_intervention"] = {"id": "drift", "selector": "ideal:drift.ez"}
            author.write_text(json.dumps(inputs), encoding="utf-8")
            resolved = read_trace_author(author).to_dict()
            self.assertTrue(preflight_native(resolved)["implemented"])
            particles = realize_particle_release(resolved["resolved_release"])[0]
            _, observations = _flight_request(resolved, _assembly(resolved), particles)
            self.assertEqual(observations["field_intervention"], intervention)
            intervention["selector"] = "ideal:drift.ex"
            author.write_text(json.dumps(inputs), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Ez only"):
                read_trace_author(author)
            intervention["selector"] = "ideal:drift.ez"
            inputs["field_source"]["kind"] = "comsol_native"
            inputs["field_assembly_strategy"] = "sampled_joint_field"
            _options(inputs)

    def test_mass_scan_author_and_native_only_controls_reach_real_planner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            name = "oa_split_tof_native_small_v1"
            study = json.loads((EXAMPLES / (name + ".json")).read_bytes())
            first = copy.deepcopy(study["release"])
            first.pop("particle_ids")
            second = copy.deepcopy(first)
            second["species_id"] = "same_mass_charge_2"
            second["release_spec"]["particle_count"] = 1
            second["release_spec"]["species"]["charge_state"] = 2
            study["release"] = {"schema_version": 1, "role": "canonical_mass_scan_request", "species_requests": [first, second]}
            def write():
                author = root / (name + ".json")
                author.write_text(json.dumps(study), encoding="utf-8")
                return author
            self.assertTrue(preflight_native(read_trace_author(write()).to_dict())["implemented"])
            study["numerics"]["tracing"]["simion"]["rf_steps_per_period"] = 32
            with self.assertRaisesRegex(ValueError, "tracing numerics"):
                preflight_native(read_trace_author(write()).to_dict())

    def test_public_validate_compiles_both_real_split_examples_without_native_claim(self):
        for name in ("oa_split_tof", "rf_split_oatof"):
            output = io.StringIO()
            with self.subTest(name=name), redirect_stdout(output):
                self.assertEqual(main(["validate", str(EXAMPLES / (name + "_native_small_v1.json"))]), 0)
            result = json.loads(output.getvalue())
            self.assertTrue(result["capabilities"]["implemented"])
            self.assertIsNone(result["capabilities"]["host_available"])
            self.assertFalse(result["capabilities"]["native_verified"])
            self.assertIn("single_reflection_tof", result["resolved"]["assembly"]["name"])

    def test_public_validate_does_not_initialize_an_artifact_store(self):
        author = EXAMPLES / "oa_split_tof_native_small_v1.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            unopened = root / "missing" / "store"
            empty = root / "empty"
            empty.mkdir()
            partial = root / "partial"
            partial.mkdir()
            marker = partial / ".msplatform-store"
            marker.touch()
            for store_root, reason in ((unopened, "requires an existing ArtifactStore"),
                                       (empty, "requires an existing ArtifactStore"),
                                       (partial, "catalog is missing")):
                with self.subTest(store_root=store_root):
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as result:
                        main(["validate", str(author), "--artifact-root", str(store_root)])
                    self.assertEqual(result.exception.code, 2)
                    self.assertIn(reason, errors.getvalue())
            self.assertFalse(unopened.parent.exists())
            self.assertEqual(list(empty.iterdir()), [])
            self.assertEqual(list(partial.iterdir()), [marker])
            self.assertEqual(marker.read_bytes(), b"")

    def test_native_dispatch_reads_author_once_and_passes_same_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author = root / "oa_split_tof_native_small_v1.json"
            author.write_bytes((EXAMPLES / author.name).read_bytes())
            old = author.read_bytes()
            original_read = Path.read_bytes
            reads = []

            def mutate_after_read(path):
                data = original_read(path)
                if path == author:
                    reads.append(data)
                    author.write_bytes(data.replace(b"technical small N", b"later source version"))
                return data

            def execute(loaded, **kwargs):
                self.assertIs(type(loaded), NativeTraceRequest)
                self.assertEqual(loaded.source_bytes, old)
                self.assertEqual(loaded.to_dict()["label"], "OA TOF split technical small N")
                return {"run_id": "inert_dispatch_test"}

            with patch.object(Path, "read_bytes", mutate_after_read), patch(
                    "msplatform.applications.native_tracing.run_native_trace", side_effect=execute):
                self.assertEqual(calculate_trace_input(author, artifact_root=root / "store")["run_id"], "inert_dispatch_test")
            self.assertEqual(reads, [old])
            self.assertNotEqual(read_trace_author(author).source_bytes, old)

    def test_application_requires_neutral_native_request_contract(self):
        from msplatform.applications.native_tracing import run_native_trace

        author = read_trace_author(EXAMPLES / "oa_split_tof_native_small_v1.json")
        with tempfile.TemporaryDirectory() as directory:
            store = Path(directory) / "unopened"
            with self.assertRaisesRegex(TypeError, "NativeTraceRequest"):
                run_native_trace(author, context=None, artifact_root=store)
            self.assertFalse(store.exists())

    def test_field_policy_rejects_implicit_solve_before_creating_store(self):
        from msplatform.compute.api import calculate
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for backend, policy, reason in (("comsol", "reuse_only", "solved basis"),
                                            ("native", "fallback", "field policy")):
                author = read_trace_author(EXAMPLES / f"oa_split_tof_{backend}_small_v1.json")
                with self.subTest(backend=backend), self.assertRaisesRegex(ValueError, reason):
                    calculate(NativeTraceRequest(author.to_dict()), context=SimpleNamespace(workspace=root),
                              artifact_root=root / "store", field_policy=policy)
                self.assertFalse((root / "store").exists())

    def test_trace_stage_identity_binds_actual_admission_and_terminal_owners(self):
        from msplatform.applications.native_tracing import _native_owner_sources, _stage_implementation

        resolved = read_trace_author(EXAMPLES / "rf_split_oatof_native_small_v1.json").to_dict()
        resolved["gas_environment"]["status"] = "hs1"
        owners = _native_owner_sources(resolved, geometry_role="simion_rf_ip_geometry")
        self.assertIn("applications/simion_model_execution.py", owners["model"])
        self.assertIn("applications/simion_model_execution.py", owners["trace"])
        self.assertNotIn("applications/mr_geometry_admission.py", owners["geometry"])
        self.assertIn("assembly/connection.py", owners["geometry"])
        self.assertIn("applications/prepared_model_admission.py", owners["model"])
        self.assertIn("assembly/connection.py", owners["model"])
        for role in ("simion_ip_mr_complete_geometry", "simion_oa_mr_complete_geometry"):
            mr_owners = _native_owner_sources(resolved, geometry_role=role)
            self.assertIn("applications/mr_geometry_admission.py", mr_owners["geometry"])
            self.assertIn("assembly/models/oa_mr.py", mr_owners["geometry"])
            self.assertNotIn("applications/mr_geometry_admission.py", mr_owners["model"])
            self.assertIn("applications/prepared_model_admission.py", mr_owners["model"])
            self.assertIn("assembly/models/oa_mr.py", mr_owners["model"])
        trace_paths = {"applications/tracing_field_binding.py", "applications/ip_hs1_admission.py",
                       "applications/simion_tracing_execution.py", "results/terminal_facts.py",
                       "contracts/particle_events.py"}
        traced = dict(trace_application_sha256="trace-source", owner_sources=owners)
        self.assertEqual(_stage_implementation(traced, "trace")["trace_application_sha256"], "trace-source")
        self.assertTrue(trace_paths <= _stage_implementation(traced, "trace")["owner_sources"].keys())
        for stage in ("geometry", "model", "field"):
            scope = _stage_implementation(traced, stage)
            self.assertNotIn("trace_application_sha256", scope)
            self.assertFalse(trace_paths & scope["owner_sources"].keys())

        resolved["gas_environment"]["status"] = "vacuum"
        owners = _native_owner_sources(resolved, geometry_role="simion_split_oa_tof_geometry")
        self.assertIn("applications/simion_tracing_execution.py", owners["trace"])
        self.assertFalse({"applications/tracing_field_binding.py", "applications/ip_hs1_admission.py"}
                         & owners["trace"].keys())
        resolved["gas_environment"]["status"] = "sds"
        owners = _native_owner_sources(resolved)
        self.assertIn("applications/dual_cone_native.py", owners["trace"])
        self.assertNotIn("applications/simion_tracing_execution.py", owners["trace"])
        self.assertNotIn("applications/simion_model_execution.py", owners["model"])

    def test_unsupported_backend_combination_and_missing_context_fail_before_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author = root / "oa_split_tof_native_small_v1.json"
            source = (EXAMPLES / author.name).read_text(encoding="utf-8")
            author.write_text(source.replace("simion_native", "comsol_native"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "not yet implemented"):
                preflight_native(read_trace_author(author).to_dict())
            author.write_text(source, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ExecutionContext"):
                calculate_trace_input(author, artifact_root=root / "store")
            self.assertFalse((root / "store").exists())


if __name__ == "__main__":
    unittest.main()
