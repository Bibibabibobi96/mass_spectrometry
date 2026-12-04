"""Direct native tracing inputs and immutable author capture."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.native_trace_contract import _sequence
from msplatform.inputs.native_trace_request import NativeTraceRequest
from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input

EXAMPLE = Path(__file__).resolve().parents[2] / "src/msplatform/examples/rf_split_oatof_native_small_v1.json"


class NativeInputTests(unittest.TestCase):
    def write_input(self, root, value=None, *, label=None):
        value = json.loads(EXAMPLE.read_bytes()) if value is None else copy.deepcopy(value)
        if label is not None:
            value["label"] = label
        path = root / "trace.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_comsol_requires_explicit_solver_and_si_birth_validation_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            document = json.loads(EXAMPLE.read_bytes())
            document.update(particle_tracer="comsol", field_source={"kind": "comsol_native"},
                            field_assembly_strategy="joint_solve")
            document["numerics"]["tracing"] = {
                "end_policy": {"absolute_instrument_end_us": 100.0},
                "comsol": {"maximum_step_us": 0.01, "relative_tolerance": 1e-4, "absolute_tolerance": 1e-6},
                "birth_validation": {"position_atol_m": 1e-10, "velocity_atol_m_s": 1e-6},
            }
            self.assertEqual(read_trace_author(self.write_input(root, document)).to_dict()["particle_tracer"], "comsol")
            for key in ("comsol", "birth_validation"):
                broken = copy.deepcopy(document)
                del broken["numerics"]["tracing"][key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    read_trace_author(self.write_input(root, broken))
            document["numerics"]["tracing"]["comsol"]["relative_tolerance"] = 1.0
            with self.assertRaisesRegex(ValueError, "less than one"):
                read_trace_author(self.write_input(root, document))

    def test_snapshot_resolves_real_assembly_and_survives_source_mutation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = self.write_input(root)
            source = path.read_bytes()
            updated = json.loads(source)
            updated["recording"]["observation_times_us"][-1] += 5.0
            real_read = Path.read_bytes
            reads = []

            def mutate_after_read(target):
                value = real_read(target)
                if target == path:
                    reads.append(value)
                    path.write_text(json.dumps(updated), encoding="utf-8")
                return value

            with patch.object(Path, "read_bytes", mutate_after_read):
                loaded = read_trace_author(path)
            self.assertEqual(reads, [source])
            self.assertEqual(loaded.source_bytes, source)
            result = loaded.to_dict()
            self.assertEqual(result["recording"], json.loads(source)["recording"])
            self.assertEqual(result["composition"], json.loads(source)["composition"])
            self.assertEqual(result["composition"]["role"], "assembly_composition")
            self.assertNotIn("recipe_id", result["composition"])
            plan = result["assembly"]["composition_plan"]
            self.assertEqual(plan["schema_version"], 8)
            self.assertEqual(plan["composition"], result["composition"])
            self.assertNotIn("recipe", plan)
            self.assertNotIn("recipe_id", plan)
            self.assertEqual(result["resolved_release"], json.loads(source)["release"])
            self.assertEqual(result["assembly"]["name"], "rf_multipole__orthogonal_accelerator__single_reflection_tof")
            self.assertEqual(result["assembly"]["composition_plan"]["role"], "integration_composition_plan_do_not_edit")
            self.assertEqual(set(result["resource_snapshots"]), {"instrument_clock_authority_v1.json", "instrument_epoch_v1.json"})
            next_input = read_trace_author(path).to_dict()
            self.assertNotEqual(next_input["input_id"], result["input_id"])
            self.assertEqual(next_input["recording"], updated["recording"])
            path.unlink()
            self.assertEqual(validate_trace_input(result), result)
            mutations = (
                ("input", lambda value: value["recording"]["observation_times_us"].__setitem__(-1, 200)),
                ("resource", lambda value: value["resource_snapshots"]["instrument_epoch_v1.json"].__setitem__("bytes_base64", "e30=")),
                ("assembly", lambda value: value["assembly"].__setitem__("assembly_id", "wrong")),
            )
            for label, mutate in mutations:
                changed = copy.deepcopy(result)
                mutate(changed)
                with self.subTest(label=label), self.assertRaises(ValueError):
                    validate_trace_input(changed)

    def test_identity_excludes_label_and_source_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = read_trace_author(self.write_input(root)).to_dict()
            other = root / "other"
            other.mkdir()
            second = read_trace_author(self.write_input(other, label="another display")).to_dict()
            self.assertEqual(first["input_id"], second["input_id"])
            self.assertEqual(first["assembly"], second["assembly"])

    def test_invalid_source_and_unsupported_fields_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = json.loads(EXAMPLE.read_bytes())
            for key in ("drive", "physics", "release", "numerics", "component_requests", "composition", "model_input_sources"):
                source = copy.deepcopy(original)
                del source[key]
                with self.subTest(key=key), self.assertRaises(ValueError):
                    read_trace_author(self.write_input(root, source))
            for broken in ({**original, "transport_mode": "segmented"},
                           {**original, "particle_field_coupling": "self_consistent"}):
                with self.assertRaises(ValueError):
                    read_trace_author(self.write_input(root, broken))

    def test_missing_tracing_controls_and_observation_times_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good = json.loads(EXAMPLE.read_bytes())
            for branch, key in (("numerics", "tracing"), ("tracing", "end_policy"), ("tracing", "simion"),
                                ("simion", "maximum_step_us"), ("simion", "trajectory_quality")):
                broken = copy.deepcopy(good)
                numerics = broken["numerics"]
                target = {"numerics": numerics, "tracing": numerics["tracing"], "simion": numerics["tracing"]["simion"]}
                del target[branch][key]
                with self.subTest(missing=key), self.assertRaises(ValueError):
                    read_trace_author(self.write_input(root, broken))
            good["recording"]["observation_times_us"] = [2.0, 1.0]
            with self.assertRaisesRegex(ValueError, "strictly increasing"):
                read_trace_author(self.write_input(root, good))

    def test_retired_inputs_are_rejected_before_author_resources_are_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_author = root / "old.toml"
            old_author.write_text('schema_version=2\n[study]\npath="must-not-open.json"\n', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "direct schema 4 JSON"):
                read_trace_author(old_author)
            with self.assertRaisesRegex(ValueError, "schema 4"):
                NativeTraceRequest({"schema_version": 2, "study": {"document": {}, "snapshot": {}}})

    def test_retired_composition_is_rejected_before_author_resources_are_read(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = json.loads(EXAMPLE.read_bytes())
            for change in ({"schema_version": 1}, {"schema_version": 2}, {"role": "assembly_recipe"}, {"recipe_id": "retired"}):
                document = copy.deepcopy(original)
                document["composition"].update(change)
                with self.subTest(change=change), patch(
                        "msplatform.inputs.native_trace_author._resource_snapshots",
                        side_effect=AssertionError("invalid author must not read resources")) as resources:
                    with self.assertRaises(ValueError):
                        read_trace_author(self.write_input(root, document))
                    resources.assert_not_called()

    def test_containment_is_directed_and_does_not_create_a_mechanical_connection(self):
        instances = [{'instance_id': 'oa'}, {'instance_id': 'tof'}]
        relation = {'relation_id': 'inside', 'contained_instance_id': 'oa',
                    'container_instance_id': 'tof', 'domain_id': 'vacuum',
                    'coupling_mode': 'monolithic_joint_solve'}
        recipe = {'instances': instances, 'connections': [], 'containments': [relation]}
        self.assertEqual(_sequence(recipe, {'oa': None, 'tof': None}), ['oa', 'tof'])
        for changes in ({'containments': []}, {'instances': list(reversed(instances))},
                        {'containments': [relation, relation]}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                _sequence({**recipe, **changes}, {'oa': None, 'tof': None})


if __name__ == '__main__':
    unittest.main()
