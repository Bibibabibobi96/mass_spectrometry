"""Direct native input closure and existing run failure lifecycle; no solver."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.compute.api import calculate
from msplatform.inputs.tracing_author import read_trace_author, bind_native_trace_author
from msplatform.storage import ArtifactStore
from msplatform.io.file_identity import file_sha256
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.inputs.native_trace_request import NativeTraceRequest
from msplatform.applications import native_tracing
from msplatform.applications.native_tracing import _native_adapter_sources

ROOT = Path(__file__).resolve().parents[2]


class NativeComputeRequestTests(unittest.TestCase):
    def _owner_recipe(self, *, sds=False, comsol=False, scalar=False):
        return {"gas_environment": {"status": "sds" if sds else "vacuum"},
                "field_source": {"kind": "comsol_native" if comsol else "simion_native"},
                "particle_tracer": "simion" if not comsol or scalar else "comsol",
                "resolved_release": {}, "model_input_sources": {}, "physics": {}, "numerics": {}}

    def _copy_owner_sources(self, package):
        for relative in ("inputs/native_trace_request.py", "inputs/native_trace_contract.py",
                         "inputs/native_trace_assets.py", "assembly/identity.py", "execution/resources/native_run_path.lua",
                         "assembly/factory.py", "assembly/resolve_assembly.py",
                         "execution/native_worker_evidence.py", "particle_release/realization.py", "applications/comsol_tracing.py",
                         "applications/tracing_recovery.py", "applications/tracing_field_binding.py",
                         "applications/simion_model_execution.py", "applications/simion_tracing_execution.py",
                         "applications/simion_tracing_plan.py",
                         "results/simion_tracing_units.py", "results/terminal_facts.py", "contracts/particle_events.py",
                         "results/comsol_field_source.py",
                         "applications/scalar_world_tracing.py", "inputs/dual_cone_tracing.py",
                         "applications/dual_cone_native.py", "assembly/dual_cone_source_placement.py",
                         "components/round_rod_geometry.py",
                         "io/simion_surface_samples.py", "io/scientific_parquet.py",
                         "applications/assembly_fields.py", "applications/rf_fields.py",
                         "applications/ip_mr_scalar_sources.py", "applications/oa_focus_results.py",
                         "applications/field_admission.py", "applications/simion_operations.py",
                         "applications/capability_planning.py", "applications/prepared_model_admission.py",
                         "applications/scalar_tracing_admission.py", "applications/scalar_samples.py",
                         "applications/split_scalar_fields.py", "results/scalar_sample_lineage.py",
                         "io/cartesian_scalar_grid.py"):
            target = package / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((ROOT / "src/msplatform" / relative).read_bytes())

    def test_selected_owner_mutation_invalidates_field_without_unrelated_or_trace_churn(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "msplatform"
            self._copy_owner_sources(package)
            recipe = self._owner_recipe()
            with patch.object(native_tracing, "__file__", str(package / "applications/native_tracing.py")):
                def implementation():
                    return {"adapter_sources_sha256": "unchanged technical bytes",
                            "owner_sources": native_tracing._native_owner_sources(
                                recipe, geometry_role="simion_independent_rf_geometry")}

                def keys():
                    identity = implementation()
                    return {stage: canonical_json_sha256(native_tracing._stage_implementation(identity, stage))
                            for stage in ("geometry", "model", "field", "trace")}

                before = keys()
                identity = package / "assembly/identity.py"
                source = identity.read_bytes()
                identity.write_bytes(source + b"\n# selected assembly identity mutation\n")
                moved_identity = keys()
                self.assertTrue(all(before[stage] != moved_identity[stage] for stage in before))
                identity.write_bytes(source)
                selected = package / "applications/rf_fields.py"
                selected.write_bytes(selected.read_bytes() + b"\n# selected field owner mutation\n")
                changed = keys()
                self.assertNotEqual(before["field"], changed["field"])
                self.assertEqual(before["geometry"], changed["geometry"])
                self.assertEqual(before["model"], changed["model"])
                # The actual trajectory key carries the changed upstream field key.
                trace = dict(field_key=before["field"], particles={}, propagation={}, observations={}, numerics={},
                             inputs={"gas_environment": {}, "gas_data": {}, "resource_snapshots": {}},
                             implementation=implementation())
                self.assertNotEqual(native_tracing._trace_cache_key(**trace), native_tracing._trace_cache_key(
                    **dict(trace, field_key=changed["field"])))
                unrelated = package / "applications/oa_focus_results.py"
                unrelated.write_bytes(unrelated.read_bytes() + b"\n# unrelated OA focus analysis\n")
                self.assertEqual(changed, keys())
                trace_source = package / "execution/native_worker_evidence.py"
                trace_source.write_bytes(trace_source.read_bytes() + b"\n# trace publication mutation\n")
                after_trace = keys()
                self.assertNotEqual(changed["trace"], after_trace["trace"])
                for stage in ("geometry", "model", "field"):
                    self.assertEqual(changed[stage], after_trace[stage])
                operations = package / "applications/simion_operations.py"
                operations.write_bytes(operations.read_bytes() + b"\n# selected managed operation mutation\n")
                after_operation = keys()
                for stage in after_trace:
                    self.assertNotEqual(after_trace[stage], after_operation[stage])
                terminal_schema = package / "contracts/particle_events.py"
                schema_bytes = terminal_schema.read_bytes()
                terminal_schema.write_bytes(schema_bytes + b"\n# changed terminal snapshot contract\n")
                schema_changed = keys()
                self.assertNotEqual(after_operation["trace"], schema_changed["trace"])
                for stage in ("geometry", "model", "field"):
                    self.assertEqual(after_operation[stage], schema_changed[stage])
                terminal_schema.unlink()
                with self.assertRaises(FileNotFoundError):
                    implementation()
                terminal_schema.write_bytes(schema_bytes)
                selected.unlink()
                with self.assertRaises(FileNotFoundError):
                    implementation()

    def test_geometry_admission_mutation_changes_only_its_selected_direct_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "msplatform"
            self._copy_owner_sources(package)
            with patch.object(native_tracing, "__file__", str(package / "applications/native_tracing.py")):
                direct = self._owner_recipe()
                pulse = dict(direct, numerics={"geometry": {"representation": "assembly_background"}})
                sds, scalar = self._owner_recipe(sds=True), self._owner_recipe(comsol=True, scalar=True)
                def project(recipe):
                    owner_sources = native_tracing._native_owner_sources(recipe)
                    return {stage: canonical_json_sha256(native_tracing._stage_implementation(
                        {"owner_sources": owner_sources}, stage)) for stage in owner_sources}

                before = [project(recipe) for recipe in (direct, pulse, sds, scalar)]
                planner = package / "applications/capability_planning.py"
                planner.write_bytes(planner.read_bytes() + b"\n# changed geometry admission\n")
                after = [project(recipe) for recipe in (direct, pulse, sds, scalar)]
                self.assertEqual(before[1:], after[1:])
                self.assertNotEqual(before[0]["geometry"], after[0]["geometry"])
                self.assertEqual({key: value for key, value in before[0].items() if key != "geometry"},
                                 {key: value for key, value in after[0].items() if key != "geometry"})

                admission = package / "assembly/factory.py"
                admission.write_bytes(admission.read_bytes() + b"\n# changed admitted projection\n")
                moved = [project(recipe) for recipe in (direct, pulse, sds, scalar)]
                self.assertEqual(after[0], moved[0])
                self.assertEqual(after[2], moved[2])
                self.assertEqual({name for name in after[1] if after[1][name] != moved[1][name]}, {"geometry"})
                self.assertTrue(all(after[3][name] != moved[3][name] for name in after[3]))

    def test_sds_source_and_native_path_mutations_are_bound_without_rf_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "msplatform"
            self._copy_owner_sources(package)
            with patch.object(native_tracing, "__file__", str(package / "applications/native_tracing.py")):
                recipe = self._owner_recipe(sds=True)
                before = native_tracing._native_owner_sources(recipe)
                unrelated = package / "applications/rf_fields.py"
                unrelated.write_bytes(unrelated.read_bytes() + b"\n# unrelated RF owner\n")
                self.assertEqual(before, native_tracing._native_owner_sources(recipe))
                source = package / "inputs/dual_cone_tracing.py"
                source.write_bytes(source.read_bytes() + b"\n# SDS projection mutation\n")
                changed = native_tracing._native_owner_sources(recipe)
                for stage in before:
                    self.assertNotEqual(before[stage], changed[stage])
                codec_name = "io/simion_surface_samples.py"
                codec = package / codec_name
                self.assertEqual({manifest[codec_name] for manifest in changed.values()}, {file_sha256(codec)})
                codec.write_bytes(codec.read_bytes() + b"\n# shared fractional surface codec mutation\n")
                after_codec = native_tracing._native_owner_sources(recipe)
                for stage in changed:
                    self.assertEqual(
                        {name for name, digest in changed[stage].items() if after_codec[stage][name] != digest},
                        {codec_name},
                    )
                resource = package / "execution/resources/native_run_path.lua"
                resource.write_bytes(resource.read_bytes() + b"\n-- native path transport mutation\n")
                after_resource = native_tracing._native_owner_sources(recipe)
                for stage in after_codec:
                    self.assertNotEqual(after_codec[stage], after_resource[stage])
                codec.unlink()
                with self.assertRaises(FileNotFoundError):
                    native_tracing._native_owner_sources(recipe)

    def test_comsol_and_scalar_bridge_sources_preserve_separate_owner_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "msplatform"
            self._copy_owner_sources(package)
            with patch.object(native_tracing, "__file__", str(package / "applications/native_tracing.py")):
                for scalar in (False, True):
                    recipe = self._owner_recipe(comsol=True, scalar=scalar)
                    before = native_tracing._native_owner_sources(recipe)
                    bridge = package / ("applications/scalar_world_tracing.py" if scalar else "applications/comsol_tracing.py")
                    bridge.write_bytes(bridge.read_bytes() + b"\n# selected bridge mutation\n")
                    after = native_tracing._native_owner_sources(recipe)
                    self.assertNotEqual(before, after)
                    owners = {name: {"owner_sources": after} for name in ("comsol", "simion")}
                    projected = native_tracing._stage_implementation(owners, "field")
                    self.assertEqual(set(projected), {"comsol", "simion"})
                    self.assertEqual(projected["simion"]["owner_sources"], after["field"])

    def test_hdf5_codec_is_bound_only_to_scalar_field_and_trace(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "msplatform"
            self._copy_owner_sources(package)
            with patch.object(native_tracing, "__file__", str(package / "applications/native_tracing.py")):
                recipes = [self._owner_recipe(comsol=True, scalar=True), self._owner_recipe(comsol=True),
                           self._owner_recipe(), self._owner_recipe(sds=True)]
                original = [native_tracing._native_owner_sources(recipe) for recipe in recipes]
                codec = package / "io/cartesian_scalar_grid.py"
                codec.write_bytes(codec.read_bytes() + b"\n# selected scalar grid codec mutation\n")
                altered = [native_tracing._native_owner_sources(recipe) for recipe in recipes]
                self.assertEqual({key for key, value in original[0].items() if value != altered[0][key]},
                                 {"field", "trace"})
                self.assertEqual(original[1:], altered[1:])
                codec.unlink()
                with self.assertRaises(FileNotFoundError):
                    native_tracing._native_owner_sources(recipes[0])
                self.assertEqual([native_tracing._native_owner_sources(recipe) for recipe in recipes[1:]], original[1:])

    def test_native_identity_binds_current_adapter_sources_only(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / 'msplatform'
            obsolete = package / 'backends/simion'
            resources = package / 'adapters/simion/resources'
            obsolete.mkdir(parents=True)
            resources.mkdir(parents=True)
            (obsolete / '__init__.py').write_text('# archived source', encoding='utf-8')
            native = resources / 'native_drive.lua'
            native.write_text('return 1', encoding='utf-8')
            with patch('msplatform.applications.native_tracing.__file__', str(package / 'applications/native_tracing.py')):
                with self.assertRaisesRegex(ValueError, 'vendor must be explicit'):
                    _native_adapter_sources("applications")
                original = _native_adapter_sources("simion")
                native.write_text('return 2', encoding='utf-8')
                changed_native = _native_adapter_sources("simion")
                self.assertNotEqual(original, changed_native)
                verifier = resources / "verify_regional_fast_adjust_family.lua"
                verifier.write_text("return true", encoding="utf-8")
                self.assertEqual(changed_native, _native_adapter_sources("simion"))
                verifier.unlink()
                (obsolete / '__init__.py').write_text('# changed archived source', encoding='utf-8')
                self.assertEqual(changed_native, _native_adapter_sources("simion"))
                native.unlink()
                resources.rmdir()
                resources.parent.rmdir()
                with self.assertRaisesRegex(FileNotFoundError, 'adapter source directory is missing'):
                    _native_adapter_sources("simion")

    def test_direct_frozen_inputs_and_author_adapter_use_same_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author_path = root / 'oa_split_tof_native_small_v1.json'
            author_path.write_bytes((ROOT / 'src/msplatform/examples' / author_path.name).read_bytes())
            author = read_trace_author(author_path)
            captured = author.source_bytes
            document = author.to_dict()
            direct = NativeTraceRequest(document)
            adapted = bind_native_trace_author(author)
            self.assertEqual(direct.to_dict(), adapted.to_dict())
            document['recording']['observation_times_us'][-1] += 5.0
            author_path.unlink()
            calls = []
            budget = 1_000_000

            def execute(store, recipe, context, run_id, work, reservation, *_args, **_kwargs):
                calls.append((recipe, run_id))
                self.assertEqual(recipe, direct.to_dict())
                if len(calls) == 1:
                    self.assertFalse((work / 'author.json').exists())
                    self.assertIsNone(native_tracing._author_sha256(work))
                else:
                    self.assertEqual((work / 'author.json').read_bytes(), captured)
                    self.assertEqual(native_tracing._author_sha256(work), file_sha256(work / 'author.json'))
                self.assertTrue(recipe['resource_snapshots'])
                self.assertEqual(store.run_status(run_id)['execution_status'], 'running')
                files = {'resolved.json', 'preflight.json', 'tracing_execution.json'}
                if len(calls) == 2:
                    files.add('author.json')
                self.assertEqual({path.name for path in work.iterdir()}, files)
                used = sum(path.stat().st_size for path in work.iterdir())
                with store._db() as db:
                    self.assertEqual(db.execute("SELECT remaining FROM reservations WHERE id=?", (reservation,)).fetchone(),
                                     (budget - used,))
                raise RuntimeError('inert downstream failure')

            context = SimpleNamespace(workspace=root / 'native-owner')
            with patch('msplatform.applications.native_tracing.preflight_native', return_value={'host_available': True}), \
                    patch('msplatform.applications.native_tracing._execute', side_effect=execute):
                for request in (direct, adapted):
                    with self.assertRaisesRegex(RuntimeError, 'inert downstream failure'):
                        calculate(request, context=context, artifact_root=root / 'store', reserve_bytes=budget,
                                  tracing_execution={'unit_size': 1})
                blocked = root / 'blocked'
                with patch('msplatform.storage.store.shutil.disk_usage', return_value=SimpleNamespace(free=0)), \
                        self.assertRaisesRegex(OSError, 'insufficient physical capacity'):
                    calculate(direct, context=context, artifact_root=blocked, reserve_bytes=budget)
                with self.assertRaisesRegex(ValueError, 'Store growth exceeds reserved budget'):
                    calculate(adapted, context=context, artifact_root=root / 'over-budget', reserve_bytes=1)
            self.assertEqual(len(calls), 2)
            for path, state in ((blocked, 'queued'), (root / 'over-budget', 'failed')):
                scoped = ArtifactStore(path)
                row, = scoped.list_runs()
                status = scoped.run_status(row['run_id'])
                self.assertEqual(status['execution_status'], state)
                self.assertTrue(status['reason'])
                self.assertEqual(status['publication_status'], 'unpublished')
                work_files = list((path / status['work_path']).iterdir())
                self.assertEqual(bool(work_files), state == 'failed')
                with scoped._db() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM reservations").fetchone(), (0,))
                    self.assertEqual(db.execute("SELECT count(*) FROM run_writers").fetchone(), (0,))
            store = ArtifactStore(root / 'store')
            self.assertTrue(all(store.run_status(run_id)['execution_status'] == 'failed' for _, run_id in calls))

    def test_snapshot_tampering_and_untyped_calls_fail_before_execution(self):
        author = read_trace_author(ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.json')
        document = author.to_dict()
        snapshot = next(iter(document['resource_snapshots'].values()))
        snapshot['sha256'] = '0' * 64
        with self.assertRaises(ValueError):
            NativeTraceRequest(document)
        self.assertFalse(hasattr(native_tracing, 'NativeTraceRequest'))
        with self.assertRaisesRegex(TypeError, 'unsupported calculation request: TraceAuthorSnapshot'):
            calculate(author, context=None, artifact_root='unused')
        request = bind_native_trace_author(author)
        exposed = request.to_dict()
        exposed['resource_snapshots'] = {}
        self.assertNotEqual(exposed, request.to_dict())
        self.assertEqual(request.to_dict(), copy.deepcopy(author.to_dict()))
