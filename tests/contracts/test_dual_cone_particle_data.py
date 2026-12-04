"""Actual dual-cone callback evidence mapped to canonical SI, without Fly."""
import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications.dual_cone_native import adapt_dual_cone_results
from msplatform.adapters.simion.dual_cone_particle_data import decode_dual_cone_particle_rows
from msplatform.contracts.particle_physics import CONSTANTS
from msplatform.contracts.species import validate_species
from msplatform.results.particle_data import read_particle_data, write_particle_data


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
        from msplatform.adapters.simion.dual_cone_geometry import device_placement
        from msplatform.contracts.rigid_transform import RigidTransform
        from msplatform.applications.dual_cone_native import _collect_transport_result
        from msplatform.particle_release.source_rows import transform_source_rows

        config = Path(__file__).resolve().parents[2] / "src/msplatform/components/dual_cone_tandem_quadrupole/config"
        load = lambda name: json.loads((config / name).read_text(encoding="utf-8"))
        values = dict(resolved=load("resolved_geometry.json"), numerics=load("simion_solver_numerics.json"),
                      source_spec=load("cylindrical_particle_source.json"))
        species = validate_species(dict(species_id="ion", species_kind="ion", mass_kg=500 * CONSTANTS["atomic_mass_constant_kg"],
                                        charge_state=1, charge_c=CONSTANTS["elementary_charge_c"]))
        row = dict(particle_id=7, birth_time_s=0., x_mm=0., y_mm=0., z_mm=-1., vx_m_s=0., vy_m_s=0.,
                   vz_m_s=1., mass_amu=500., charge_state=1)
        world = device_placement(values["resolved"], values["numerics"])
        registration = RigidTransform(values["source_spec"]["frame_id"], world.from_frame_id,
            ((1,0,0),(0,1,0),(0,0,1)), (0,0,0)).to_contract()
        projected = transform_source_rows([row], world)[0]
        coords = {axis + "_mm": float(projected["position_" + axis + "_mm"]) for axis in "xyz"}
        coords.update({"v" + axis + "_mm_per_us": float(projected["velocity_" + axis + "_m_s"]) / 1000 for axis in "xyz"})
        facts = dict(status="recorded_v1", particle_evidence=[dict(particle_id=7, raw=dict(status="recorded_v1", records=[
            dict(event="initialize", raw_tof_us=0., **coords), dict(event="terminate", raw_tof_us=2., **coords)]))])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prepared = root / "prepared"
            (prepared / "input").mkdir(parents=True)
            (prepared / "results").mkdir()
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
            session = Session()
            from msplatform.io.manifest_records import file_record
            source_records = {"preparation_receipt": {},
                              "prepared_cylindrical_particle_source_receipt": file_record(receipt_path, "required_evidence")}
            for name, value in (("placement", world.to_contract()), ("source_to_device", registration)):
                path = prepared / "input" / (name + ".json")
                path.write_text(json.dumps(value), encoding="utf-8")
                source_records["prepared_" + name] = file_record(path, "required_evidence")
            audit = root / "audit"
            audit.write_text("inert", encoding="utf-8")
            def inert_track(*args, **kwargs):
                final = dict(ion_number=7, time_us=2., splat=2, **coords)
                for path, rows in ((kwargs["final_state"], [final]),
                                   (prepared / "results/trajectory_samples.csv", [dict(ion_number=7, time_us=1., **coords)])):
                    with path.open("w", newline="", encoding="utf-8") as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                        writer.writeheader()
                        writer.writerows(rows)
                return {"terminal_evidence": facts}, []
            with patch("msplatform.applications.dual_cone_native.analyze_transport_flight", inert_track), \
                    patch("msplatform.applications.sds_preparation.read_sds_source_states", return_value=([row], source_receipt)), \
                    patch("msplatform.execution.executable_identity.windows_binary_version", return_value="inert"):
                result = _collect_transport_result(session, prepared=prepared, records=source_records,
                    plan={"source_count": 1, "placement": world.to_contract(), "source_to_device": registration,
                          "source_world": RigidTransform.from_contract(registration).then(world).to_contract()}, values=values, iob=root / "x.iob", native_guards=[], solver=root,
                    audit=audit, limits={}, canonical_result=dict(species=species,
                        frame_id=world.to_frame_id, clock={"clock_epoch_id": "inert"}))
            product = result["manifest_extra_fields"]["products"]["trajectory"]
            self.assertEqual(product["schema_version"], 2)
            self.assertEqual(product["metadata"]["particle_tracer"], "simion")
            self.assertNotIn("backend", product["metadata"])
            self.assertIn("particle_data_execution_json", result["manifest_extra_fields"]["products"]["trajectory"]["data"])
            self.assertEqual(read_particle_data(session.result_dir / "particle_data")["initial_states"][0]["particle_id"], 7)

    def test_callback_si_coldread_and_missing_or_forged_rejection(self):
        species = validate_species(dict(species_id="ion", species_kind="ion", mass_kg=500 * CONSTANTS["atomic_mass_constant_kg"],
                       charge_state=1, charge_c=CONSTANTS["elementary_charge_c"]))
        coords = dict(x_mm=1., y_mm=2., z_mm=3., vx_mm_per_us=.1, vy_mm_per_us=.2, vz_mm_per_us=.3)
        source = [dict(particle_id=7, birth_time_s=0., mass_amu=500., charge_state=1, **coords)]
        final = [dict(ion_number=7, time_us=2., splat=2, **coords)]
        samples = [dict(ion_number=7, time_us=1., **coords)]
        evidence = dict(status="recorded_v1", particle_evidence=[dict(particle_id=7, raw=dict(
            status="recorded_v1", records=[dict(event="initialize", raw_tof_us=0., **coords),
                                         dict(event="terminate", raw_tof_us=2., **coords)]))])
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
        lost = copy.deepcopy(final)
        lost[0]["splat"] = 3
        with self.assertRaisesRegex(ValueError, "support was lost"):
            adapt_dual_cone_results(source, lost, samples, evidence, species=species, backend_version="inert")
        outside = copy.deepcopy(samples)
        outside[0]["time_us"] = 3.
        with self.assertRaisesRegex(ValueError, "lifetime"):
            adapt_dual_cone_results(source, final, outside, evidence, species=species, backend_version="inert")


if __name__ == "__main__":
    unittest.main()
