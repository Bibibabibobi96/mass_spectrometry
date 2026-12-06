"""Actual dual-cone callback evidence mapped to canonical SI, without Fly."""
import copy
import json
import math
import re
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.dual_cone_native import adapt_dual_cone_results
from msplatform.adapters.simion.dual_cone_particle_data import decode_dual_cone_particle_rows
from msplatform.contracts.particle_physics import CONSTANTS
from msplatform.contracts.species import validate_species
from msplatform.results.particle_data import read_particle_data, write_particle_data


def _terminal_callback(event, absolute_us, birth_us, coords):
    return dict(event=event, raw_birth_us=birth_us, source_origin_us=birth_us,
                raw_tof_us=absolute_us, pipeline_clock_us=absolute_us,
                instrument_time_us=absolute_us, **coords)


class DualConeParticleDataTests(unittest.TestCase):
    def test_wire_codec_has_one_current_owner_and_old_backend_is_absent(self):
        import importlib.util
        self.assertEqual(decode_dual_cone_particle_rows.__module__, 'msplatform.adapters.simion.dual_cone_particle_data')
        self.assertEqual(adapt_dual_cone_results.__module__, 'msplatform.applications.dual_cone_native')
        from msplatform.adapters.simion import dual_cone_particle_data
        self.assertFalse(hasattr(dual_cone_particle_data, 'adapt_dual_cone_results'))
        try:
            retired = importlib.util.find_spec('msplatform.backends.simion.dual_cone_particle_data')
        except ModuleNotFoundError:
            retired = None
        self.assertIsNone(retired)

    def test_inert_owner_writes_canonical_publication_from_actual_callback_rows(self):
        self._check_cold_publication(0.)

    def test_fractional_native_time_wire_round_trips_exactly_and_refuses_early_sample(self):
        self._check_cold_publication(1.23456789012345)
        self._check_cold_publication(1.23456789012345, early_sample=True)

    def test_tampered_callback_stdout_prevents_compact_and_typed_publication(self):
        self._check_cold_publication(0., tampered_stdout=True)

    def _check_cold_publication(self, birth_us, *, early_sample=False, tampered_stdout=False):
        from msplatform.adapters.simion.dual_cone_geometry import device_placement
        from msplatform.contracts.rigid_transform import RigidTransform
        from msplatform.applications.dual_cone_native import _collect_transport_result
        from msplatform.particle_release.source_rows import transform_source_rows
        from msplatform.results.terminal_facts import UNITS, reconcile_terminal_evidence
        from tests.contracts.test_terminal_evidence import row as callback, wire

        config = Path(__file__).resolve().parents[2] / "src/msplatform/components/dual_cone_tandem_quadrupole/config"
        load = lambda name: json.loads((config / name).read_text(encoding="utf-8"))
        values = dict(resolved=load("resolved_geometry.json"), numerics=load("simion_solver_numerics.json"),
                      source_spec=load("cylindrical_particle_source.json"))
        species = validate_species(dict(species_id="ion", species_kind="ion", mass_kg=500 * CONSTANTS["atomic_mass_constant_kg"],
                                        charge_state=1, charge_c=CONSTANTS["elementary_charge_c"]))
        terminal_us = birth_us + .0000000001
        sample_us = math.nextafter(birth_us, -math.inf) if early_sample else birth_us
        row = dict(particle_id=7, birth_time_s=birth_us / 1e6, x_mm=0., y_mm=0., z_mm=-1., vx_m_s=0., vy_m_s=0.,
                   vz_m_s=1., mass_amu=500., charge_state=1)
        world = device_placement(values["resolved"], values["numerics"])
        registration = RigidTransform(values["source_spec"]["frame_id"], world.from_frame_id,
            ((1,0,0),(0,1,0),(0,0,1)), (0,0,0)).to_contract()
        projected = transform_source_rows([row], world)[0]
        coords = {axis + "_mm": float(projected["position_" + axis + "_mm"]) for axis in "xyz"}
        coords.update({"v" + axis + "_mm_per_us": float(projected["velocity_" + axis + "_m_s"]) / 1000 for axis in "xyz"})
        native_run = "inert:dual-cone"
        callbacks = [callback(seq=index, native_run=native_run, raw_step_us=None,
                              **_terminal_callback(event, time, birth_us, coords))
                     for index, (event, time) in enumerate(
                         (("initialize", birth_us), ("terminate", terminal_us)), 1)]
        # Use the actual format strings selected by the two Lua callback writers.
        writer_resource = config.parents[2] / "adapters/simion/resources/dual_cone_gas_assisted_transport.lua"
        writer_source = writer_resource.read_text(encoding="utf-8")
        def wire_line(stream_name, timestamp, *suffix):
            match = re.search(rf"{stream_name}:write\(string\.format\('([^']+)'", writer_source)
            self.assertIsNotNone(match)
            return match[1].replace(r"\n", "\n") % (7, timestamp, *coords.values(), *suffix)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "20261104_120000__build__python__sds-test"
            prepared = root / "prepared"
            (prepared / "input").mkdir(parents=True)
            private = root / "store" / "work" / "private"
            private.mkdir(parents=True)
            source_receipt = dict(role="sds_source_release_receipt", particle_count=1)
            receipt_path = prepared / "input/cylindrical_particle_source_receipt.json"
            receipt_path.write_text(json.dumps(source_receipt), encoding="utf-8")
            class Session:
                result_dir = root / "result"
                context = type("Context", (), {"tools": {"simion": root / "inert-simion.exe"}})()
                def declare_file(self, path, role):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    return path
                def canonical_path(self, path):
                    return Path(path)
                def native_work_directory(self):
                    return private
            session = Session()
            from msplatform.io.manifest_records import file_record, verify_record
            from msplatform.adapters.simion.terminal_recording import collect_terminal_evidence
            stdout = root / "logs/operation_0001.stdout.log"
            stdout.parent.mkdir()
            stdout.write_text("\n".join(map(wire, callbacks)) + "\n", encoding="utf-8")
            source_stdout = file_record(stdout, "required_evidence")
            native = collect_terminal_evidence([stdout], [{
                "native_run": native_run, "expected_particle_ids": [7]}], require_v1=True)
            facts = dict(schema_version=1, status="recorded_v1", units=dict(UNITS), classification_changed=False,
                         native_run=native_run, source_stdout=source_stdout, expected_particle_ids=[7],
                         particle_evidence=[dict(particle_id=7, raw=native[7],
                                                 reconciliation=reconcile_terminal_evidence(native[7]["records"][-1]))])
            source_records = {"preparation_receipt": {},
                              "prepared_cylindrical_particle_source_receipt": file_record(receipt_path, "required_evidence")}
            for name, value in (("placement", world.to_contract()), ("source_to_device", registration)):
                path = prepared / "input" / (name + ".json")
                path.write_text(json.dumps(value), encoding="utf-8")
                source_records["prepared_" + name] = file_record(path, "required_evidence")
            audit = root / "audit"
            audit.write_text("inert", encoding="utf-8")
            def inert_track(*args, **kwargs):
                columns = "ion_number,time_us," + ",".join(coords)
                kwargs["final_state"].write_text(columns + ",splat\n" +
                    wire_line("final_stream", terminal_us, 2), encoding="utf-8")
                (private / "trajectory_samples.csv").write_text(columns + "\n" +
                    wire_line("trajectory_stream", sample_us) +
                    wire_line("trajectory_stream", terminal_us), encoding="utf-8")
                if tampered_stdout:
                    source_bytes = stdout.read_bytes()
                    marker = b'"particle_id": 7'
                    self.assertIn(marker, source_bytes)
                    stdout.write_bytes(source_bytes.replace(marker, b'"particle_id": 8', 1))
                    self.assertEqual(stdout.stat().st_size, len(source_bytes))
                return {"terminal_code_counts": {"2": 1}, "terminal_evidence": facts}, []
            with patch("msplatform.applications.dual_cone_native.analyze_transport_flight", inert_track), \
                    patch("msplatform.applications.sds_preparation.read_sds_source_states", return_value=([row], source_receipt)), \
                    patch("msplatform.execution.executable_identity.windows_binary_version", return_value="inert"):
                def collect():
                    return _collect_transport_result(session, prepared=prepared, records=source_records,
                        plan={"source_count": 1, "placement": world.to_contract(), "source_to_device": registration,
                              "source_world": RigidTransform.from_contract(registration).then(world).to_contract()}, values=values, iob=root / "x.iob", native_guards=[], solver=root,
                        audit=audit, limits={}, canonical_result=dict(species=species,
                            frame_id=world.to_frame_id, clock={"clock_epoch_id": "inert"}))
                if tampered_stdout:
                    with self.assertRaisesRegex(AssertionError, "terminal callback stdout"):
                        collect()
                    self.assertFalse((session.result_dir / "terminal_plane_metrics.json").exists())
                    self.assertFalse((session.result_dir / "particle_data/initial_states.parquet").exists())
                    return
                if early_sample:
                    with self.assertRaisesRegex(ValueError, "outside the native particle lifetime"):
                        collect()
                    self.assertFalse((session.result_dir / "particle_data/initial_states.parquet").exists())
                    return
                result = collect()
            product = result["manifest_extra_fields"]["products"]["trajectory"]
            self.assertEqual(product["schema_version"], 2)
            self.assertEqual(product["metadata"]["particle_tracer"], "simion")
            metrics_path = Path(product["data"]["metrics"]["path"])
            report = json.loads(metrics_path.read_text(encoding="utf-8"))
            self.assertEqual(report["terminal_code_counts"], {"2": 1})
            evidence = report["terminal_evidence"]
            self.assertEqual((evidence["schema_version"], evidence["status"], evidence["native_run"]),
                             (2, "recorded_v1", native_run))
            self.assertEqual(evidence["source_stdout"], source_stdout)
            self.assertIn(stdout, result["required_output_paths"])
            self.assertNotIn(stdout, result["output_paths"])
            verify_record("cold original callback log", evidence["source_stdout"])
            self.assertEqual(evidence["units"], facts["units"])
            self.assertFalse(evidence["classification_changed"])
            expected = {key: value for key, value in facts["particle_evidence"][0]["reconciliation"].items() if key != "facts"}
            self.assertEqual(evidence["particle_evidence"], [{"particle_id": 7, "reconciliation": expected}])
            self.assertEqual(collect_terminal_evidence([stdout], [{
                "native_run": evidence["native_run"], "expected_particle_ids": evidence["expected_particle_ids"]}],
                require_v1=True), native)
            self.assertNotIn("backend", product["metadata"])
            if not birth_us:
                from msplatform.execution.retention import retention_api
                from msplatform.execution.stage_publication import publish_stage_terminal
                request_path, config, completion, capacity = (root/name for name in
                    ("request.json", "run_config.json", "completion.json", "capacity.json"))
                request_path.write_text(json.dumps(dict(schema_version=2, role="managed_stage_request",
                    stage={"software": []}, action={"owner_kind": "managed_action"})), encoding="utf-8")
                config.write_text(json.dumps(dict(schema_version=2, run_id=root.name,
                    project="dual_cone_tandem_quadrupole", mode="trace", inputs={"execution_request": str(request_path)},
                    artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="inert callback"))),
                    encoding="utf-8")
                for name, value in (("summary.json", {"status": "checkpoint"}),
                                    ("run_manifest.json", {"status": "checkpoint"}),
                                    ("retention_actions.json", {"removed": []}), ("capacity.json", {})):
                    (root/name).write_text(json.dumps(value), encoding="utf-8")
                completion.write_text(json.dumps(dict(result, schema_version=2, role="managed_stage_completion",
                    run_config=file_record(config), runtime={}, summary=dict(result["summary"], status="success", run_id=root.name),
                    output_paths=list(map(str, result["output_paths"])),
                    required_output_paths=list(map(str, result["required_output_paths"])))), encoding="utf-8")
                manifest = publish_stage_terminal(completion, capacity, None, retention_api=retention_api,
                                                  additional_output_paths=[stdout])
                self.assertEqual([row for row in manifest["outputs"] if Path(row["path"]) == stdout],
                                 [source_stdout])
            self.assertIn("particle_data_execution_json", result["manifest_extra_fields"]["products"]["trajectory"]["data"])
            self.assertTrue((private / "particle_final_state.csv").is_file())
            self.assertTrue((private / "trajectory_samples.csv").is_file())
            self.assertFalse(list(prepared.rglob("*.csv")))
            cold = read_particle_data(session.result_dir / "particle_data")
            self.assertEqual(cold["initial_states"][0]["particle_id"], 7)
            self.assertEqual(cold["initial_states"][0]["time_s"], birth_us * 1e-6)
            self.assertEqual(cold["terminal_states"][0]["time_s"], terminal_us * 1e-6)
            self.assertEqual(cold["trajectories"]["particle_id"].tolist(), [7, 7])
            self.assertEqual(cold["trajectories"]["time_s"].tolist(), [birth_us * 1e-6, terminal_us * 1e-6])

    def test_saved_field_stage_cannot_publish_legacy_csv_without_typed_contract(self):
        from msplatform.adapters.simion.dual_cone_stage_operations import execute_saved_fly
        from msplatform.applications import dual_cone_native

        self.assertFalse(hasattr(dual_cone_native, "trace_from_saved_fields"))
        with tempfile.TemporaryDirectory() as directory:
            epoch = Path(directory) / "epoch.json"
            epoch.write_text('{"instrument_time_us": 0}')
            with self.assertRaisesRegex(ValueError, "canonical result requires explicit species, frame and clock"):
                execute_saved_fly(None, fields=None, producer=None, plan={}, request={}, model=None,
                    admitted_gas=None, gas_field=None, gas_metadata=None, prepare_inputs=None,
                    prepare_seed=None, clocks={"instrument_epoch": epoch}, family_records=(),
                    collect_result=None, limits={}, allow_asynchronous_io=False)

    def test_callback_si_coldread_and_missing_or_forged_rejection(self):
        species = validate_species(dict(species_id="ion", species_kind="ion", mass_kg=500 * CONSTANTS["atomic_mass_constant_kg"],
                       charge_state=1, charge_c=CONSTANTS["elementary_charge_c"]))
        coords = dict(x_mm=1., y_mm=2., z_mm=3., vx_mm_per_us=.1, vy_mm_per_us=.2, vz_mm_per_us=.3)
        source = [dict(particle_id=7, birth_time_s=0., mass_amu=500., charge_state=1, **coords)]
        final = [dict(ion_number=7, time_us=2., splat=2, **coords)]
        samples = [dict(ion_number=7, time_us=1., **coords)]
        evidence = dict(status="recorded_v1", particle_evidence=[dict(particle_id=7, raw=dict(
            status="recorded_v1", records=[_terminal_callback("initialize", 0., 0., coords),
                                         _terminal_callback("terminate", 2., 0., coords)]))])
        result = adapt_dual_cone_results(source, final, samples, evidence, species=species, backend_version="inert")
        self.assertEqual(result.initial_states[0]["position_m"], [.001, .002, .003])
        self.assertEqual(result.initial_states[0]["velocity_m_s"], [100., 200., 300.])
        self.assertEqual(result.terminal_states[0]["stop_reason"], "time_limit")
        with tempfile.TemporaryDirectory() as directory:
            metadata = dict(schema_version=2, initial_state_basis="native_birth_verified", frame_id="workbench",
                            clock={"clock_epoch_id": "test"}, species=[species])
            write_particle_data(Path(directory), result, metadata=metadata)
            self.assertEqual(read_particle_data(Path(directory))["initial_states"][0]["particle_id"], 7)
        # Different native row orders retain original IDs and supplied sample order.
        many_source = [dict(source[0], particle_id=42), source[0]]
        many_final = [final[0], dict(final[0], ion_number=42)]
        many_samples = [dict(samples[0], ion_number=42, time_us=1.5), samples[0]]
        many_evidence = copy.deepcopy(evidence)
        many_evidence["particle_evidence"].append(dict(copy.deepcopy(evidence["particle_evidence"][0]), particle_id=42))
        shuffled = adapt_dual_cone_results(many_source, many_final, many_samples, many_evidence,
            species=species, backend_version="inert")
        self.assertEqual([row["particle_id"] for row in shuffled.initial_states], [42, 7])
        self.assertEqual([row["particle_id"] for row in shuffled.terminal_states], [42, 7])
        self.assertEqual(shuffled.trajectories["particle_id"].tolist(), [42, 7])
        self.assertEqual(shuffled.data_integrity["mother_count"], 2)
        with self.assertRaisesRegex(ValueError, "complete"):
            adapt_dual_cone_results(many_source, many_final[:1], many_samples, many_evidence,
                species=species, backend_version="inert")
        bad = copy.deepcopy(evidence)
        bad["particle_evidence"][0]["raw"]["records"][0]["x_mm"] = 9.
        with self.assertRaisesRegex(ValueError, "initialize"):
            adapt_dual_cone_results(source, final, samples, bad, species=species, backend_version="inert")
        with self.assertRaises(ValueError):
            adapt_dual_cone_results(source, final, samples, {"status": "recorded_v1", "particle_evidence": []},
                                    species=species, backend_version="inert")
        rounded_terminal = [dict(final[0], time_us=math.nextafter(2., -math.inf))]
        with self.assertRaisesRegex(ValueError, "terminate time differs"):
            adapt_dual_cone_results(source, rounded_terminal, samples, evidence,
                                    species=species, backend_version="inert")
        lost = copy.deepcopy(final)
        lost[0]["splat"] = 3
        with self.assertRaisesRegex(ValueError, "support was lost"):
            adapt_dual_cone_results(source, lost, samples, evidence, species=species, backend_version="inert")
        outside = copy.deepcopy(samples)
        outside[0]["time_us"] = 3.
        with self.assertRaisesRegex(ValueError, "lifetime"):
            adapt_dual_cone_results(source, final, outside, evidence, species=species, backend_version="inert")


    def test_explicit_native_clock_preserves_absolute_birth_and_elapsed_time(self):
        species = validate_species(dict(species_id="ion", species_kind="ion",
            mass_kg=500 * CONSTANTS["atomic_mass_constant_kg"], charge_state=1,
            charge_c=CONSTANTS["elementary_charge_c"]))
        xyz = dict(x_mm=1., y_mm=2., z_mm=3., vx_mm_per_us=.1, vy_mm_per_us=.2, vz_mm_per_us=.3)
        for t0 in (0., 2., 7.):
            with self.subTest(birth_us=t0):
                rows = [dict(particle_id=7, birth_time_s=t0 * 1e-6, mass_amu=500., charge_state=1, **xyz)]
                finals = [dict(ion_number=7, time_us=t0 + 5, splat=2, **xyz)]
                samples = [dict(ion_number=7, time_us=t0 + n, **xyz) for n in (0, 3, 5)]
                log = dict(status="recorded_v1", particle_evidence=[dict(particle_id=7,
                    raw=dict(status="recorded_v1", records=[
                        _terminal_callback("initialize", t0, t0, xyz),
                        _terminal_callback("terminate", t0 + 5, t0, xyz)]))])
                result = adapt_dual_cone_results(rows, finals, samples, log, species=species, backend_version="inert")
                self.assertEqual(result.initial_states[0]["time_s"], t0 * 1e-6)
                self.assertEqual(result.terminal_states[0]["time_s"], (t0 + 5) * 1e-6)
                self.assertAlmostEqual(result.terminal_states[0]["time_s"] - result.initial_states[0]["time_s"], 5e-6)
                self.assertEqual(result.trajectories["time_s"].tolist(), [(t0 + n)*1e-6 for n in (0, 3, 5)])
                self.assertEqual(result.initial_states[0]["particle_id"], 7)
                self.assertEqual(result.terminal_states[0]["detail"], "dual_cone_program_terminal_code=2")
                for name, value in (("raw_birth_us", t0 + 1), ("source_origin_us", t0 + 1),
                                    ("instrument_time_us", t0 + 6), ("pipeline_clock_us", None)):
                    changed = copy.deepcopy(log)
                    changed["particle_evidence"][0]["raw"]["records"][-1][name] = value
                    with self.assertRaisesRegex(ValueError, "callback clock"):
                        adapt_dual_cone_results(rows, finals, samples, changed, species=species, backend_version="inert")
                early = copy.deepcopy(log)
                early["particle_evidence"][0]["raw"]["records"][-1] = _terminal_callback("terminate", t0 - 1, t0, xyz)
                with self.assertRaisesRegex(ValueError, "cannot end before"):
                    adapt_dual_cone_results(rows, [dict(finals[0], time_us=t0 - 1)], samples, early,
                                            species=species, backend_version="inert")
                with self.assertRaisesRegex(ValueError, "outside the native particle lifetime"):
                    adapt_dual_cone_results(rows, finals, [dict(samples[0], time_us=t0 - 1)], log,
                                            species=species, backend_version="inert")


if __name__ == "__main__":
    unittest.main()
