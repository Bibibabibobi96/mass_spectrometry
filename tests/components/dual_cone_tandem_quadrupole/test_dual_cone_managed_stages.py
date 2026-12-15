"""Actual managed independent stages with explicitly inert observed native outputs."""

import json
import os
import re
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import patch

from msplatform.adapters.simion.prepared_model import RF_PHYSICS
from msplatform.io.manifest_records import file_record
from tests.contracts.test_support.dual_cone_transport import request, ROOT
from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import CLOCK


class TechnicalStageOperationTests(unittest.TestCase):
    def test_fractional_surface_rows_keep_exact_values_nulls_and_producer_hash(self):
        import math
        from types import SimpleNamespace
        from msplatform.adapters.simion.surface_wire import close_surface_capture, write_private_surface_wire
        from msplatform.io.simion_surface_samples import read_surface_samples

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            capture = root / "capture.csv"
            table = root / "surface.parquet"
            payload = b"1,0,9,nil,-0,0.25000000000000006\n1,0,9,0,1.25,nil\n"
            capture.write_bytes(payload)
            close_surface_capture(capture, table)
            self.assertEqual(capture.read_bytes(), payload)
            rows = read_surface_samples(table)
            self.assertEqual(rows, [(1, 0, 9, None, -0.0, 0.25000000000000006),
                                    (1, 0, 9, 0.0, 1.25, None)])
            self.assertEqual(math.copysign(1, rows[0][4]), -1)
            authority = file_record(table, "required_evidence")
            session = SimpleNamespace(native_work_directory=lambda: root)
            wire = write_private_surface_wire(session, authority)
            self.assertEqual(wire.read_bytes(), payload)
            self.assertEqual(file_record(table, "required_evidence"), authority)
            with self.assertRaises(FileExistsError):
                write_private_surface_wire(session, authority)
            wire.unlink()
            capture.write_bytes(payload)
            with self.assertRaises(FileExistsError):
                close_surface_capture(capture, table)
            self.assertEqual(file_record(table, "required_evidence"), authority)
            self.assertEqual(capture.read_bytes(), payload)
            self.assertFalse(list(root.glob("*.partial")))
            table.write_bytes(b"tampered")
            with self.assertRaises((ValueError, AssertionError)):
                write_private_surface_wire(session, authority)
            self.assertFalse(wire.exists())
            for index, value in enumerate((b"", b"0,0,0,nan,nil,0\n", b"-1,0,0,0,nil,0\n")):
                capture.write_bytes(value)
                invalid = root / f"invalid-{index}.parquet"
                with self.assertRaises(ValueError):
                    close_surface_capture(capture, invalid)
                self.assertEqual(capture.read_bytes(), value)
                self.assertFalse(invalid.exists())

    def test_field_audit_uses_private_wire_but_publishes_only_typed_witness(self):
        from types import SimpleNamespace
        from msplatform.adapters.simion import dual_cone_stage_operations as operations
        from msplatform.adapters.simion.dual_cone_geometry import ELECTRODE_IDS
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.io.simion_surface_samples import write_surface_samples
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import model

        with tempfile.TemporaryDirectory() as directory:
            scratch = Path(directory)
            private = scratch / "store" / "work" / "private"
            private.mkdir(parents=True)
            root = scratch / "run"
            root.mkdir()
            tool = root / "inert-simion.exe"
            tool.write_bytes(b"INERT_TOOL")
            raw = root / "local.pa#"
            raw.write_bytes(b"INERT_RAW")
            surface = raw.with_suffix(".pa-surf")
            surface.write_bytes(b"INERT_SURFACE")
            table = root / "surface.parquet"
            write_surface_samples(table, [(2, 0, 0, None, 0.25, 0.0)])
            records = {name: file_record(path, "required_evidence") for name, path in (
                ("raw_geometry", raw), ("fractional_surface", surface), ("surface_witnesses", table))}
            session = SimpleNamespace(
                input_dir=root / "inputs", result_dir=root / "results", artifact_run_dir=root,
                context=SimpleNamespace(tools={"simion": tool}), operations=[],
                canonical_path=lambda p: p, declare_file=lambda p, role: p, add_input=lambda *args: None,
                native_work_directory=lambda: private,
            )
            spec_values = {}
            def spec(_session, _name, value):
                spec_values.update(value)
                return root / "inert-request.lua"
            def receipt(name):
                session.operations.append(dict(operation_id=name, observation=dict(
                    exit_confirmed=True, returncode=0, process_id=123, process_started_at_utc_ticks=456)))
            def refine(*_args, **_kwargs):
                paths = [raw.with_suffix(f".pa{eid}") for eid in (0, *ELECTRODE_IDS)]
                for path in paths:
                    path.write_bytes(b"INERT_RESPONSE")
                receipt("refine_fields")
                return paths
            def audit(_session, operation, *, immutable_input_records, **_kwargs):
                witness = Path(spec_values["assets"][0]["surface_witnesses"])
                self.assertEqual(witness.read_bytes(), b"2,0,0,nil,0.25,0\n")
                bound = {path["path"] for path in immutable_input_records}
                self.assertTrue({str(table), str(witness)} <= bound)
                Path(spec_values["output"]).write_text('{"status":"success","checked_domains":["dual_cone"]}')
                receipt(operation)
            sources = {name: native_resource_path(name) for name in
                       ("refine_rf_field_family.lua", "audit_rf_field_family.lua")}
            with patch.object(operations, "_write_spec", side_effect=spec), \
                    patch.object(operations, "refine_transport_fields", side_effect=refine), \
                    patch.object(operations, "_native_operation", side_effect=audit):
                result = operations.execute_fields(session, raw_records=records, model=model(),
                    numerics=request()["numerics"], sources=sources, clocks={}, limits={}, allow_asynchronous_io=False)
            witness = result["manifest_extra_fields"]["products"]["stage"]["data"]["surface_witnesses"]
            self.assertEqual(witness, records["surface_witnesses"])
            self.assertFalse(list(root.rglob("*.csv")))
            self.assertEqual([path.name for path in private.iterdir()], ["surface_native.csv"])

    def test_geometry_write_only_allows_the_exact_private_witness_outside_run(self):
        from types import SimpleNamespace
        from msplatform.adapters.simion import dual_cone_transport_operations as operations

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            run = root / "assets" / "stage"
            private = root / "work" / "owned"
            session = SimpleNamespace(artifact_run_dir=run, canonical_path=lambda path: path.resolve(),
                native_work_directory=lambda: private, declare_file=lambda path, role: path)
            specification = dict(output=str(run / "geo.pa#"), fractional_surface=str(run / "geo.pa-surf"),
                                 surface_witnesses=str(private / "dual_cone_surface_capture.csv"))
            for override in (dict(output=str(private / "geo.pa#")),
                             dict(surface_witnesses=str(run / "surface.csv")),
                             dict(surface_witnesses=str(private / "different.csv"))):
                with self.subTest(override=override), patch.object(operations, "_native_operation") as native:
                    with self.assertRaises(ValueError):
                        operations.build_transport_geometry(session, builder=root / "builder.lua",
                            specification={**specification, **override}, limits={})
                    native.assert_not_called()

    def test_native_source_admission_refuses_unknown_resource_without_native_dispatch(self):
        from types import SimpleNamespace
        from msplatform.applications.dual_cone_native import _prepare_native_sources
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            inputs = {}
            session = SimpleNamespace(input_dir=root / "inputs", canonical_path=lambda p: p,
                declare_file=lambda p, role: p, add_input=lambda name, record: inputs.update({name: record}))
            with self.assertRaises((ValueError, FileNotFoundError)):
                _prepare_native_sources(session, ("not_a_registered_native_resource.lua",))
            self.assertEqual(inputs, {})
            self.assertEqual(list(root.rglob("*.lua")), [])

    def test_seed_clock_preparation_preserves_sources_and_rejects_bad_hash_and_duplicates(self):
        from types import SimpleNamespace
        from msplatform.applications.dual_cone_native import _prepare_structural_seed, _prepare_clock
        from msplatform.adapters.simion.resources import structural_seed_path
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import clocks, model
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            authority = root / "authority"; authority.mkdir()
            rows = clocks(authority)
            reference = dict(contract=rows["clock_authority"], authority=rows["instrument_epoch"], data_root=str(authority))
            original = {p: p.read_bytes() for p in authority.iterdir()}
            inputs = {}
            session = SimpleNamespace(input_dir=root / "inputs", canonical_path=lambda p: p,
                declare_file=lambda p, role: p, add_input=lambda name, record: inputs.update({name: record}))
            session.input_dir.mkdir()
            seed, record = _prepare_structural_seed(session, root / "simion", "structural_seed")
            self.assertEqual(seed.read_bytes(), structural_seed_path(1).read_bytes())
            self.assertEqual(inputs["structural_seed"], record)
            with self.assertRaises(FileExistsError):
                _prepare_structural_seed(session, root / "simion", "structural_seed")
            prepared = _prepare_clock(session, model(), reference)
            self.assertEqual(prepared["clock_authority"].read_bytes(), original[Path(reference["contract"]["path"])])
            with self.assertRaises(FileExistsError):
                _prepare_clock(session, model(), reference)
            import copy
            bad = copy.deepcopy(reference); bad["contract"]["sha256"] = "0" * 64
            session.input_dir = root / "bad"; session.input_dir.mkdir()
            with self.assertRaisesRegex(AssertionError, "SHA-256 changed"):
                _prepare_clock(session, model(), bad)
            self.assertEqual(list(session.input_dir.rglob("*.json")), [])
            self.assertEqual({p: p.read_bytes() for p in authority.iterdir()}, original)

    def test_inert_geometry_model_actions_keep_file_and_stopped_receipt_closure(self):
        """Real file/projection actions; vendor and payload boundaries are explicit inert fixtures."""
        import shutil
        from types import SimpleNamespace
        from msplatform.applications.dual_cone_native import _prepare_native_sources, _prepare_structural_seed, _prepare_clock
        from msplatform.adapters.simion.model_execution import MODEL_RESOURCES
        from msplatform.applications import dual_cone_native as application
        from msplatform.adapters.simion import dual_cone_stage_operations as operations
        from msplatform.adapters.simion import dual_cone_model_projection as projection
        from msplatform.adapters.simion.resources import native_resource_path
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import clocks, model
        class Session:
            def __init__(self, path, ids):
                self.run_dir = path; path.mkdir()
                self.input_dir = path / 'inputs'; self.input_dir.mkdir()
                self.result_dir = path / 'results'; self.result_dir.mkdir()
                self.expected_operation_ids = ids
                self.operations = []; self.inputs = {}; self.declared = set()
            def declare_file(self, path, role):
                self.declared.add(Path(path)); return Path(path)
            def add_input(self, name, record): self.inputs[name] = record
            def native_work_directory(self):
                private = self.run_dir.parent / "store" / "work" / self.run_dir.name
                private.mkdir(parents=True, exist_ok=True)
                return private
            def canonical_path(self, path): return Path(path)
        tasks = {}
        write_spec = operations._write_spec
        def capture_spec(session, name, value):
            path = write_spec(session, name, value)
            tasks[str(path)] = value
            return path
        def closed(session, name):
            session.operations.append(dict(operation_id=name, observation=dict(exit_confirmed=True,
                returncode=0, process_id=123, process_started_at_utc_ticks=456)))
        def inert_geometry(session, *, specification, **_kwargs):
            for key in ('output', 'fractional_surface', 'surface_witnesses'):
                path = Path(specification[key]); path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'0,0,0,0.25000000000000006,nil,-0\n' if key == 'surface_witnesses' else b'INERT_NOT_NATIVE')
            closed(session, 'build_geometry')
        def inert_native(session, name, *, arguments, **_kwargs):
            task = tasks[arguments[4]]
            native_witness = Path(task['instances'][0]['surface_witnesses'])
            self.assertEqual(native_witness.read_bytes(), b'0,0,0,0.25000000000000006,nil,-0\n')
            for value in (task['output_iob'], *task['bootstrap_paths']):
                path = Path(value); path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(b'INERT_NOT_NATIVE')
            Path(task['output_iob']).with_suffix('.fly2').write_text('particles{coordinates=0,}')
            if 'model' in task: Path(task['model']['report']).write_text('INERT_NOT_NATIVE')
            closed(session, name)
        def inert_payload(copies, *, session, operation_id, **_kwargs):
            rows = []
            for item in copies:
                shutil.copyfile(item['source_record']['path'], item['destination'])
                rows.append(file_record(Path(item['destination']), item['source_record'].get('retention_role', 'required_evidence')))
            closed(session, operation_id)
            return rows
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); values = request()
            plan = projection.plan_geometry_stage(resolved=values['resolved'], numerics=values['numerics'])
            geometry_session = Session(root / 'geometry', plan['expected_operation_ids'])
            with patch.object(operations, 'build_transport_geometry', side_effect=inert_geometry),                  patch.object(operations, '_native_operation', side_effect=inert_native), \
                 patch.object(operations, '_write_spec', side_effect=capture_spec):
                geometry_result = operations.execute_geometry(geometry_session, plan=plan, prepare_seed=_prepare_structural_seed, sources=_prepare_native_sources(geometry_session, ("build_frontend_geometry.lua", "gem2pa_geometry.lua", "build_geometry_iob.lua", "iob_core.lua")), limits={}, allow_asynchronous_io=False)
            product = geometry_result['manifest_extra_fields']['products']['stage']
            self.assertEqual(product['kind'], 'geometry_artifact')
            self.assertEqual(geometry_result['output_paths'], geometry_result['required_output_paths'])
            for row in product['data'].values(): self.assertTrue(Path(row['path']).is_file())
            self.assertEqual(Path(product['data']['raw_geometry']['path']).suffix, '.pa#')
            self.assertEqual(Path(product['data']['surface_witnesses']['path']).suffix, '.parquet')
            self.assertFalse(list(geometry_session.run_dir.rglob('*.csv')))
            self.assertEqual(json.loads(Path(product['data']['native_stage_receipts']['path']).read_text()), geometry_session.operations)
            for name in ('build_frontend_geometry.lua', 'gem2pa_geometry.lua', 'build_geometry_iob.lua', 'iob_core.lua'):
                self.assertEqual(Path(geometry_session.inputs['native_' + name]['path']).read_bytes(), native_resource_path(name).read_bytes())
            source = SimpleNamespace(data_records=product['data'], data_path=lambda name: Path(product['data'][name]['path']))
            clock_root = root / 'clock'; clock_root.mkdir(); clock_records = clocks(clock_root)
            clock = dict(contract=clock_records['clock_authority'], authority=clock_records['instrument_epoch'], data_root=str(clock_root))
            model_session = Session(root / 'model', ['materialize_geometry', 'build_model', 'verify_model'])
            with patch.object(application, '_protect_product') as protected,                  patch('msplatform.execution.payload_inputs.materialize_payloads', side_effect=inert_payload),                  patch.object(operations, '_native_operation', side_effect=inert_native), \
                 patch.object(operations, '_write_spec', side_effect=capture_spec):
                result = operations.execute_model(model_session, raw_records=application._copy_raw(model_session, source, limits={}), model=model(), clocks=_prepare_clock(model_session, model(), clock), prepare_seed=_prepare_structural_seed, sources=_prepare_native_sources(model_session, MODEL_RESOURCES),
                    limits={}, allow_asynchronous_io=False)
            self.assertFalse(list(model_session.run_dir.rglob('*.csv')))
            protected.assert_called_once()
            model_product = result['manifest_extra_fields']['products']['stage']
            self.assertEqual(model_product['kind'], 'prepared_model')
            self.assertEqual(result['output_paths'], result['required_output_paths'])
            for row in model_product['data'].values(): self.assertTrue(Path(row['path']).is_file())
            for name in ('raw_geometry', 'fractional_surface', 'surface_witnesses'):
                self.assertEqual(Path(model_product['data'][name]['path']).read_bytes(), Path(product['data'][name]['path']).read_bytes())
            self.assertEqual(json.loads(Path(model_product['data']['compiled_model']['path']).read_text()), model())
            self.assertEqual(json.loads(Path(model_product['data']['native_stage_receipts']['path']).read_text()), model_session.operations)
            model_session.operations[-1]['observation']['exit_confirmed'] = False
            with self.assertRaisesRegex(ValueError, 'writer identity/exit'):
                operations._closed_rows(model_session, model_session.expected_operation_ids)


def _dual_cone_csv_wire_formats():
    """Drive the inert writer using the installed Lua's exact header and formatting."""
    from msplatform.adapters.simion.resources import native_resource_path
    source = native_resource_path("dual_cone_gas_assisted_transport.lua").read_text(encoding="utf-8")
    def wire(stream):
        header, = re.findall(rf"{stream}:write\('([^']+)'\)", source)
        pattern, = re.findall(rf"{stream}:write\(string\.format\('([^']+)'", source)
        return header.replace(r"\n", "\n"), pattern.replace(r"\n", "\n")
    return wire("trajectory_stream"), wire("final_stream")


def _fixture_species(source_spec):
    from msplatform.contracts.particle_physics import CONSTANTS
    from msplatform.contracts.species import validate_species

    species = source_spec["species"]
    charge = species["charge_state"]
    return validate_species(dict(species_id="ion", species_kind=species["species_kind"],
        charge_state=charge, mass_kg=species["mass_amu"] * CONSTANTS["atomic_mass_constant_kg"],
        charge_c=charge * CONSTANTS["elementary_charge_c"]))


class ManagedIndependentStagesTests(unittest.TestCase):
    def test_fly_fixture_uses_resolved_species_accepted_by_the_particle_writer(self):
        from msplatform.results.particle_data import _data_version

        registry = [_fixture_species(request()["source_spec"])]
        self.assertEqual(registry[0]["mass_data_version"], "author_supplied")
        self.assertEqual(_data_version(dict(schema_version=2, initial_state_basis="native_birth_verified",
                                            species=registry)), 2)

    def test_inert_fly_samples_have_no_extra_native_columns(self):
        import csv
        import io
        from msplatform.analysis.terminal_plane import analyze_terminal_plane
        samples, final = _dual_cone_csv_wire_formats()
        values = (7, 10.0, 25.5, 25.5, 121.75, 0.0, 0.0, 1.0)
        sample_text = samples[0] + samples[1] % values
        final_text = final[0] + final[1] % (*values, 1)
        for text, count in ((sample_text, 8), (final_text, 9)):
            with self.subTest(count=count):
                result, = csv.DictReader(io.StringIO(text))
                self.assertEqual(len(result), count)
                self.assertNotIn(None, result)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "particle_final_state.csv"
            path.write_text(final_text, encoding="utf-8")
            _, transmitted = analyze_terminal_plane(path, source_count=1, pass_code=1,
                source_particle_ids=[7], axis_center_x_mm=25.5, axis_center_y_mm=25.5)
            self.assertEqual([row["ion_number"] for row in transmitted], ["7"])

    def test_geometry_model_and_fields_are_actual_sourcefree_managed_publications(self):
        self._exercise_independent_stages()

    def test_proper_placement_reuses_local_basis_and_preserves_source_frame_binding(self):
        self._exercise_independent_stages(placed=True)


    @patch("msplatform.execution.executable_identity.windows_binary_version", new=lambda _: "inert")
    @patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""})
    def _exercise_independent_stages(self, *, placed=False):
        from tests.contracts.test_execution_runtime import NormalOwnerTests
        from msplatform.applications.dual_cone_native import build_geometry, prepare_model, solve_fields, _trace_from_saved_fields, admit_sds_gas_field
        from msplatform.execution.capacity_ledger import initialize_capacity_ledger
        from msplatform.execution.capacity_protection import load_capacity_protection_leases

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            helper = NormalOwnerTests()
            context = helper._context(root)
            capacity = root / "capacity.json"
            capacity.write_text(json.dumps(helper._policy()))
            simion = root / "simion.exe"
            simion.write_bytes(b"INERT_NOT_EXECUTABLE")
            stages = root / "stages.json"
            stage = dict(
                limits=dict(
                    wall_clock_seconds=120,
                    transient_run_directory_bytes=128 * 1024**2,
                    process_tree_working_set_bytes=1024**3,
                    minimum_system_available_memory_bytes=1,
                    compact_final_retained_bytes=128 * 1024**2,
                    automatic_retry_count=0,
                ),
                artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="inert stage closure"),
            )
            stages.write_text(
                json.dumps(
                    dict(
                        schema_version=1,
                        role="execution_stage_policy",
                        stages={
                            "dual_cone_geometry": stage,
                            "dual_cone_model": stage,
                            "dual_cone_fields": stage,
                            "dual_cone_saved_fly": stage,
                        },
                    )
                )
            )
            context = replace(
                context, capacity_policy_path=capacity, stage_policy_path=stages, tools={"simion": simion}
            )
            artifacts = context.workspace / "artifacts"
            artifacts.mkdir(parents=True)
            initialize_capacity_ledger(artifacts, objects=[])
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root / "store")


            calls = []

            def observed(_context, **kwargs):
                args = kwargs["arguments"]
                run = kwargs["working_directory"]
                solver = run / "simion"
                solver.mkdir(exist_ok=True)
                stdout = "INERT_SOFTWARE_NOT_SIMION\n"
                if "-RequestPath" in args:
                    selected = json.loads(Path(args[args.index("-RequestPath") + 1]).read_text(encoding="utf-8-sig"))
                    outputs = []
                    releases = {}
                    for row in selected["copies"]:
                        original = row["source_record"]
                        target = Path(row["destination"])
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(Path(original["path"]).read_bytes())
                        actual = file_record(target, original["retention_role"])
                        outputs.append(actual)
                        for record in (original, actual):
                            releases[record["path"]] = dict(record, write_delete_guarded=False)
                    Path(selected["receipt_path"]).write_text(
                        json.dumps(
                            dict(
                                schema_version=1,
                                role="payload_materialization",
                                status="success",
                                primary=None,
                                secondary_errors=[],
                                outputs=outputs,
                                source_and_destination_releases=list(releases.values()),
                            )
                        )
                    )
                elif "build_frontend_geometry.lua" in " ".join(args):
                    (solver / "dual_cone_tandem.pa#").write_bytes(b"INERT_RAW_NOT_PA")
                    (solver / "dual_cone_tandem.pa-surf").write_bytes(b"INERT_SURFACE")
                    spec = Path(args[args.index(next(arg for arg in args if "build_frontend_geometry.lua" in str(arg)))+1])
                    wire_path, = re.findall(r'surface_witnesses=("(?:[^"\\]|\\.)*")', spec.read_text())
                    wire = Path(json.loads(wire_path))
                    self.assertTrue(wire.is_relative_to(store.root / "work"))
                    wire.write_text("0,0,0,0.25,nil,nil\n")
                    stdout += "BUILD_GEOMETRY=PASS\n"
                elif "refine_rf_field_family.lua" in " ".join(args):
                    for eid in (0, 1, 2, 3, 11, 12, 21, 22):
                        (solver / ("dual_cone_tandem.pa" + str(eid))).write_bytes(b"INERT_RESPONSE")
                    stdout += "INDEPENDENT_RF_REFINE=PASS\n"
                elif "audit_rf_field_family.lua" in " ".join(args):
                    (run / "results/field_audit.json").write_text(
                        '{"status":"success","checked_domains":["dual_cone"]}'
                    )
                    stdout += "INDEPENDENT_RF_FIELDS_READBACK=PASS\n"
                elif "build_tracing_iob.lua" in " ".join(args):
                    tracing = run / "transport/solver/simion"
                    if "verify" not in args:
                        (tracing / "transport.iob").write_bytes(b"INERT_SAVED_FIELD_IOB")
                    stdout += "DUAL_CONE_TRACING_IOB=PASS\nDUAL_CONE_TRACING_IOB_REOPEN=PASS\n"
                elif "fly" in args:
                    from tests.contracts.test_terminal_evidence import row, wire

                    solver = run / "transport/solver/simion"
                    config = (solver / "run_config.lua").read_text()
                    final_path, = re.findall(r"final_state_csv=\[\[([^\]]+)\]\]", config)
                    samples_path, = re.findall(r"trajectory_csv=\[\[([^\]]+)\]\]", config)
                    final_path, samples_path = Path(final_path), Path(samples_path)
                    self.assertTrue(final_path.is_relative_to(store.root / "work"))
                    self.assertEqual(samples_path.parent, final_path.parent)
                    source = (solver / "gas_source_states.lua").read_text()
                    sample_format, final_format = _dual_cone_csv_wire_formats()
                    finals, samples, wire_rows = [], [], []
                    axes = ("x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us")
                    for ion, (pid, fields) in enumerate(re.findall(r"^  \[(\d+)\]=\{([^}]*)\},$", source, re.M), 1):
                        native = {k: float(v) for k, v in (pair.split("=") for pair in fields.split(","))}
                        birth = native["t"]
                        initial = {axis: native[key] for axis, key in zip(axes, ("x", "y", "z", "vx", "vy", "vz"), strict=True)}
                        terminal = dict(zip(axes, (25.5, 25.5, 121.75, 0., 0., 1.), strict=True))
                        common = dict(particle_id=int(pid), ion=ion, native_run=kwargs["run_id"] + ":dual-cone",
                                      raw_birth_us=birth, source_origin_us=birth, raw_step_us=None)
                        for event, time, coords in (("initialize", birth, initial), ("terminate", birth + 10., terminal)):
                            wire_rows.append(wire(row(event, 1 if event == "initialize" else 2, **common, **coords,
                                raw_tof_us=time, pipeline_clock_us=time, instrument_time_us=time)))
                            values = (int(pid), time, *coords.values())
                            samples.append(sample_format[1] % values)
                            if event == "terminate":
                                finals.append(final_format[1] % (*values, 1))
                    self.assertEqual(len(finals), 100)
                    final_path.write_text(final_format[0] + "".join(finals), encoding="utf-8")
                    samples_path.write_text(sample_format[0] + "".join(samples), encoding="utf-8")
                    stdout += "\n".join(wire_rows) + "\nstatus,Fly completed. 100 splats, 0.1 seconds\n"
                    actual = {Path(row["path"]) for row in kwargs["immutable_input_records"]}
                    self.assertTrue(original_family_paths.issubset(actual))
                    self.assertFalse(any(path.is_relative_to(run) for path in original_family_paths))
                else:
                    build = "verify_geometry" not in args and "verify_model" not in args
                    model = "build_model_iob.lua" in " ".join(args)
                    if build:
                        (solver / "model.iob").write_bytes(b"INERT_ZERO_SOURCE_IOB")
                        (solver / "model.fly2").write_text("particles{coordinates=0,}\n")
                    if model:
                        if not build:
                            (run / "results/model_readback.txt").write_text("INERT_SEVEN_GROUP_READBACK_NOT_NATIVE")
                        stdout += "DUAL_CONE_MODEL_BUILD=PASS\nDUAL_CONE_MODEL_READBACK=PASS\n"
                    else:
                        stdout += "DUAL_CONE_GEOMETRY_IOB=PASS\nDUAL_CONE_GEOMETRY_IOB_REOPEN=PASS\n"
                calls.append(list(args))
                for key in ("stdout_path", "stderr_path", "usage_path"):
                    kwargs[key].write_text(stdout if key == "stdout_path" else "{}")
                return dict(
                    observation=dict(exit_code=0, root_process_id=os.getpid(), root_process_started_at_utc_ticks=12345),
                    host_release=dict(
                        inherited=False, token="inert", error=None, result=dict(status="released", token="inert")
                    ),
                )

            values = request()
            from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_placement import pose, registration
            placement = pose(values).to_contract() if placed else None
            source_registration = registration(values).to_contract()
            numerics = {key: value for key, value in values["numerics"].items() if key != "trajectory"}
            clockroot = root / "clock"
            clockroot.mkdir()
            clockrows = {}
            for key, name in [
                ("contract", "instrument_clock_authority_v1.json"),
                ("authority", "instrument_epoch_v1.json"),
            ]:
                path = clockroot / name
                path.write_bytes((ROOT / "src/msplatform/examples" / name).read_bytes())
                clockrows[key] = file_record(path, "required_evidence")
            clockrows["data_root"] = str(clockroot)
            with patch("msplatform.execution.run_session.run_observed_process", side_effect=observed):
                geometry = build_geometry(resolved=values["resolved"], numerics=numerics, context=context, placement=placement, artifact_store=store)
                self.assertEqual(geometry.metadata["sampled_particles"], 0)
                self.assertEqual(
                    geometry.data_path("zero_particle_format_control").read_text(), "particles{coordinates=0,}\n"
                )
                model = prepare_model(
                    geometry,
                    electric_field=values["science"]["electric_field"],
                    clock=CLOCK,
                    physics=RF_PHYSICS,
                    clock_authority_reference=clockrows,
                    context=context,
                    artifact_store=store,
                )
                self.assertEqual(model.metadata["field_status"], "not_solved")
                import copy
                inconsistent=copy.deepcopy(numerics)
                inconsistent['pa']['cell_mm_xyz']['x']*=2
                with patch('msplatform.execution.owner.run_managed_stage',
                           side_effect=RuntimeError('INERT_OWNER_WOULD_HAVE_LAUNCHED')) as invalid_owner:
                    with self.assertRaisesRegex(ValueError,'field numerics cannot redefine'):
                        solve_fields(model,numerics=inconsistent,context=context,artifact_store=store)
                    invalid_owner.assert_not_called()
                fields = solve_fields(model, numerics=numerics, context=context, artifact_store=store)
            self.assertEqual(len(calls), 9)
            self.assertFalse(any("fly" in args for args in calls))
            self.assertEqual(sum("refine_rf_field_family.lua" in " ".join(args) for args in calls), 1)
            self.assertEqual(fields.metadata["field_status"], "available")
            self.assertEqual(fields.metadata["source_status"], "not_requested")
            self.assertEqual(load_capacity_protection_leases(artifacts)["audit"], [])
            import copy

            changed_drive = copy.deepcopy(values["science"]["electric_field"])
            changed_drive["stage_1"]["rf_amplitude_v_zero_to_peak_per_group"] = 123
            tracing_placement = copy.deepcopy(placement)
            if placed:
                tracing_placement["translation_mm"][0] += 10
            with patch("msplatform.execution.run_session.run_observed_process", side_effect=observed):
                changed_model = prepare_model(
                    geometry,
                    electric_field=changed_drive,
                    placement=tracing_placement,
                    clock=CLOCK,
                    physics=RF_PHYSICS,
                    clock_authority_reference=clockrows,
                    context=context,
                    artifact_store=store,
                )
                reused = solve_fields(changed_model, numerics=numerics, context=context, reuse_fields_reference=fields, artifact_store=store)
            self.assertEqual(len(calls), 13)
            self.assertEqual(reused.metadata["refine_calls"], 0)
            self.assertIs(reused.metadata["fields_reused"], True)
            self.assertEqual(reused.metadata["family_producer_reference"], fields.reference)
            selected = json.loads(reused.data_path("compiled_model").read_text())
            self.assertEqual(selected["electric_field"]["stage_1"]["rf_amplitude_v_zero_to_peak_per_group"], 123)
            gas_reference = self._gas_source(context)
            sds = root / "sds"
            sds.mkdir()
            for name in ("collision_sds.lua", "mbmr.dat", "textfilelib.lua", "arraylib.lua", "m_defs.dat"):
                (sds / name).write_text("INERT_SDS_NOT_VENDOR")
            from msplatform.adapters.simion.dual_cone_geometry import device_placement
            from msplatform.results.gas_field import read_gas_field
            interface = ROOT / "src/msplatform/components/dual_cone_tandem_quadrupole/config/gas_field_interface.json"
            environment = read_gas_field(gas_reference).artifact.data_path("environment").read_bytes()
            _, _, _, conditions = admit_sds_gas_field(gas_reference, environment_bytes=environment,
                resolved=values["resolved"], interface=json.loads(interface.read_text()))
            output_contract = dict(
                canonical_result=dict(species=_fixture_species(values["source_spec"]),
                    frame_id=device_placement(values["resolved"], numerics, tracing_placement).to_frame_id,
                    clock={"basis": "experiment_relative", "unit": "s",
                           **{key: CLOCK[key] for key in ("clock_epoch_id", "authority_sha256")}}),
                expected_gas_environment=conditions.to_dict(), frozen_environment_bytes=environment,
                expected_sds_records={path.name: file_record(path, "required_evidence") for path in sds.iterdir()},
            )
            original_family_paths = {
                fields.data_path(name)
                for name in [
                    "family_raw",
                    "family_surface",
                    "family_carrier",
                    "surface_witnesses",
                    *["response_" + str(eid) for eid in (1, 2, 3, 11, 12, 21, 22)],
                ]
            }
            original_records = {path: file_record(path, "required_evidence") for path in original_family_paths}
            with patch("msplatform.execution.run_session.run_observed_process", side_effect=observed):
                trajectory = _trace_from_saved_fields(
                    reused,
                    gas_field_reference=gas_reference,
                    source_spec_path=ROOT
                    / "src/msplatform/components/dual_cone_tandem_quadrupole/config/cylindrical_particle_source.json",
                    numerics_path=ROOT
                    / "src/msplatform/components/dual_cone_tandem_quadrupole/config/simion_solver_numerics.json",
                    interface_path=ROOT
                    / "src/msplatform/components/dual_cone_tandem_quadrupole/config/gas_field_interface.json",
                    collision_science=values["science"]["gas"],
                    collision_sds_dir=sds,
                    source_to_device=source_registration,
                    **output_contract,
                    context=context,
                    artifact_store=store,
                )
            self.assertEqual(len(calls), 16)
            self.assertEqual(sum("refine_rf_field_family.lua" in " ".join(args) for args in calls), 1)
            self.assertEqual(trajectory.metadata["refine_calls"], 0)
            self.assertEqual(trajectory.metadata["execution_count"], 100)
            self.assertIn("particle_data_terminal_states_parquet", trajectory.data_records)
            self.assertNotIn("final_state", trajectory.data_records)
            from msplatform.results.particle_data import read_particle_data
            typed = read_particle_data(trajectory.data_path("particle_data_execution_json").parent)
            self.assertEqual([row["particle_id"] for row in typed["initial_states"]], list(range(1, 101)))
            self.assertEqual([row["particle_id"] for row in typed["terminal_states"]], list(range(1, 101)))
            self.assertEqual(typed["metadata"]["species"], [output_contract["canonical_result"]["species"]])
            self.assertFalse(list((trajectory.manifest_location.parent / "transport").rglob("*.csv")))
            if placed:
                self.assertEqual(geometry.metadata["placement"], placement)
                self.assertEqual(trajectory.metadata["frame_id"], tracing_placement["to_frame_id"])
                self.assertEqual(json.loads(trajectory.data_path("placement").read_text()), tracing_placement)
                self.assertEqual(json.loads(trajectory.data_path("source_to_device").read_text()), source_registration)
                from msplatform.cli import main
                image = root / "saved-field-trajectory.png"
                self.assertEqual(main(["dual-cone-trajectory-projection", "--source-manifest",
                    str(trajectory.manifest_location), "--artifact-root", str(store.root), "--output", str(image)]), 0)
                self.assertTrue(image.is_file())
            for name in (
                "family_raw",
                "family_surface",
                "family_carrier",
                "surface_witnesses",
                *["response_" + str(eid) for eid in (1, 2, 3, 11, 12, 21, 22)],
            ):
                self.assertEqual(reused.data_path(name), fields.data_path(name))
            self.assertIs(trajectory.metadata["saved_field_reuse"], True)
            self.assertEqual(load_capacity_protection_leases(artifacts)["audit"], [])
            for path, original in original_records.items():
                self.assertEqual(file_record(path, "required_evidence"), original)
            changed_source = copy.deepcopy(values["source_spec"])
            changed_source["sampling"]["seed"] += 1
            changed_numerics = copy.deepcopy(values["numerics"])
            changed_numerics["trajectory"]["sample_interval_us"] = 2
            source_path = root / "changed_source.json"
            source_path.write_text(json.dumps(changed_source))
            numerics_path = root / "changed_numerics.json"
            numerics_path.write_text(json.dumps(changed_numerics))
            with patch("msplatform.execution.run_session.run_observed_process", side_effect=observed):
                changed_trajectory = _trace_from_saved_fields(
                    reused,
                    gas_field_reference=gas_reference,
                    source_spec_path=source_path,
                    numerics_path=numerics_path,
                    interface_path=ROOT
                    / "src/msplatform/components/dual_cone_tandem_quadrupole/config/gas_field_interface.json",
                    collision_science=values["science"]["gas"],
                    collision_sds_dir=sds,
                    source_to_device=source_registration,
                    **output_contract,
                    context=context,
                    artifact_store=store,
                )
            self.assertEqual(len(calls), 19)
            self.assertEqual(sum("refine_rf_field_family.lua" in " ".join(args) for args in calls), 1)
            self.assertEqual(changed_trajectory.metadata["execution_count"], 100)
            self.assertEqual(changed_trajectory.metadata["mother_count"], 100)
            self.assertNotEqual(
                trajectory.data_path("source_release_receipt").read_bytes(), changed_trajectory.data_path("source_release_receipt").read_bytes()
            )
            configuration = changed_trajectory.manifest_location.parent / "transport/solver/simion/run_config.lua"
            self.assertIn("trajectory_sample_interval_us=2", configuration.read_text())
            self.assertEqual(load_capacity_protection_leases(artifacts)["audit"], [])
            for path, original in original_records.items():
                self.assertEqual(file_record(path, "required_evidence"), original)


    def _gas_source(self, context):
        from tests.test_support.historical_capacity_witness import record_historical_object
        from tests.contracts.test_support.dual_cone_transport import write_published_gas_fixture

        source = context.workspace / "artifacts/components/dual_cone_tandem_quadrupole/runs/inert-gas"
        fixture = write_published_gas_fixture(
            source, cover_transport_domain=True, artifact_root=context.workspace / "artifacts"
        )
        record_historical_object(
            context.workspace / "artifacts",
            path=source,
            object_class="light_evidence",
            bytes_count=sum(p.stat().st_size for p in source.iterdir()),
            status="ready",
            owner="inert-gas",
        )
        return fixture["reference"]

    def test_public_saved_fly_rejects_missing_unknown_and_tampered_sources_before_owner(self):
        from msplatform.applications.dual_cone_native import _trace_from_saved_fields
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import fields_fixture

        for scenario in ("missing", "unknown_writer", "tampered"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                from msplatform.storage import ArtifactStore
                store = ArtifactStore(root / "store")
                reference, _ = fields_fixture(
                    root, unknown=scenario == "unknown_writer", missing="response_22" if scenario == "missing" else None
                )
                if scenario == "tampered":
                    (root / "dual_cone.pa22").write_text("CHANGED_ORIGINAL_PUBLISHED_FIELD")
                with patch("msplatform.execution.owner.run_managed_stage") as owner:
                    expected_error = AssertionError if scenario == "tampered" else ValueError
                    with self.assertRaises(expected_error):
                        _trace_from_saved_fields(
                            reference,
                            gas_field_reference=None,
                            canonical_result={}, expected_gas_environment={},
                            expected_sds_records={}, frozen_environment_bytes=b"",
                            source_spec_path=root / "absent-source.json",
                            numerics_path=root / "absent-numerics.json",
                            collision_science={},
                            interface_path=root / "absent-interface.json",
                            collision_sds_dir=root / "absent-sds",
                            context=None,
                            artifact_store=store,
                        )
                    owner.assert_not_called()

    def test_saved_model_program_consumes_selected_seven_group_drive(self):
        import math, subprocess
        from msplatform.adapters.simion.resources import native_resource_path
        from msplatform.adapters.simion.dual_cone_input_files import _render_run_config
        from msplatform.adapters.simion.dual_cone_model_projection import render_model_stage_configuration
        from tests.components.dual_cone_tandem_quadrupole.test_dual_cone_stages import model
        from tests.contracts.test_support.dual_cone_transport import LUA, native_request

        if not LUA.is_file():
            self.skipTest("plain Lua unavailable; no native fallback")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            values = native_request()
            selected = model(amplitude=123)
            (root / "model_drive_configuration.lua").write_text(render_model_stage_configuration(selected))
            for name in ("model_drive.lua", "rf_drive.lua", "pulse_timing_hook.lua", "voltage_waveforms.lua"):
                (root / name).write_bytes(native_resource_path(name).read_bytes())
            (root / "simion_rf_drive.lua").write_bytes(native_resource_path("rf_drive.lua").read_bytes())
            config = root / "run_config.lua"
            config.write_text(
                _render_run_config(
                    mode="c0_gem_smoke",
                    science=values["science"],
                    numerics=values["numerics"],
                    resolved=values["resolved"],
                    solver=root,
                    model_projection=selected,
                )
            )
            time = 3.125
            expected = {}
            for row in selected["native_drive_rows"]:
                if row["kind"] == "static":
                    voltage = row["voltage_v"]
                else:
                    phase = 2 * math.pi * row["frequency_hz"] * time / 1e6 + row["phase_rad"]
                    wave = math.sin(phase) if row["waveform"] == "sine" else math.cos(phase)
                    voltage = row["common_mode_v"] + row["dc_v"] + row["polarity"] * row["rf_amplitude_v"] * wave
                expected[row["native_targets"][0]["electrode_id"]] = voltage
            checks = "\n".join(
                f"assert(math.abs(adj_elect[{eid}]-({value:.17g}))<1e-10,'selectedmodelgroup{eid} differs')"
                for eid, value in expected.items()
            )
            script = root / "wire.lua"
            script.write_text(
                "simion={workbench_program=function()segment={}end}\n"
                + "os.getenv=function()return "
                + json.dumps(str(config))
                + " end\n"
                + "local stream=assert(io.open("
                + json.dumps(str(native_resource_path("dual_cone_gas_assisted_transport.lua")))
                + ",'rb'));local code=stream:read('*a');stream:close()\n"
                + "assert(loadstring(code:gsub('adjustable%s+','')))()\nadj_elect={};ion_time_of_flight="
                + str(time)
                + "\nsegment.fast_adjust()\n"
                + checks
                + "\nprint('SELECTED_SEVEN_GROUP_MODEL=PASS')\n"
            )
            result = subprocess.run([str(LUA), str(script)], cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("SELECTED_SEVEN_GROUP_MODEL=PASS", result.stdout)
