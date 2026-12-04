"""Native inputs consume current nested contracts without reinterpreting author IDs."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.native_trace_contract import NATIVE_SCHEMA_VERSION
from msplatform.inputs.native_trace_author import resolve_native
from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input

EXAMPLES = Path(__file__).resolve().parents[2] / "src/msplatform/examples"
NATIVE = ("oa_split_tof_native_small_v1", "oa_split_tof_comsol_small_v1",
          "oa_split_tof_mass_scan_small_v1", "rf_split_oatof_native_small_v1")


class NativeAssemblyGenerationTests(unittest.TestCase):
    def test_four_trace_authors_and_geometric_input_consume_current_nested_contracts(self):
        self.assertEqual(NATIVE_SCHEMA_VERSION, 4)
        for name in NATIVE:
            path = EXAMPLES / (name + ".json")
            original = path.read_bytes()
            with self.subTest(name=name):
                author = read_trace_author(path)
                data = author.to_dict()
                self.assertEqual(author.source_bytes, original)
                self.assertEqual(data["schema_version"], 4)
                self.assertEqual(validate_trace_input(data), data)
                plan = data["assembly"]["composition_plan"]
                self.assertEqual(plan["schema_version"], 9)
                self.assertEqual(plan["role"], "assembly_composition_plan")
                self.assertEqual(plan["assembly_definition_id"], data["composition"]["assembly_definition_id"])
                self.assertTrue(all(c["schema_version"] == 5 and "component_id" in c
                                    for c in plan["components"].values()))
                self.assertEqual(path.read_bytes(), original)
        geometric = json.loads((EXAMPLES / "oa_two_three_geometric_v1.json").read_bytes())
        self.assertEqual(geometric["schema_version"], 1)
        from msplatform import assembly, components
        parts = {name: components.resolve_component(request)
                 for name, request in geometric["component_requests"].items()}
        self.assertEqual(assembly.assemble(geometric["composition"], parts).composition_plan["schema_version"], 9)

    def test_author_definition_is_distinct_from_physical_content_sha(self):
        path = EXAMPLES / (NATIVE[0] + ".json")
        raw = json.loads(path.read_bytes())
        first = resolve_native(raw, path)
        changed = copy.deepcopy(raw)
        changed["composition"]["assembly_definition_id"] += "_other_author"
        second = resolve_native(changed, path)
        self.assertEqual(first["assembly"]["assembly_id"], second["assembly"]["assembly_id"])
        self.assertNotEqual(first["assembly"]["assembly_id"], raw["composition"]["assembly_definition_id"])
        self.assertEqual(len(first["assembly"]["assembly_id"]), 64)
        for key in ("drive", "release", "physics", "numerics"):
            self.assertEqual(first[key], second[key])
        self.assertNotEqual(first["assembly"]["composition_plan"]["assembly_definition_id"],
                            second["assembly"]["composition_plan"]["assembly_definition_id"])

    def test_old_author_and_wrong_compiled_generations_are_not_new_inputs(self):
        path = EXAMPLES / (NATIVE[0] + ".json")
        raw = json.loads(path.read_bytes())
        old = copy.deepcopy(raw)
        old["composition"]["schema_version"] = 4
        old["composition"]["integration_id"] = old["composition"].pop("assembly_definition_id")
        for row in old["composition"]["instances"]:
            row["project_id"] = row.pop("component_id")
        with patch("msplatform.inputs.native_trace_author._resource_snapshots",
                   side_effect=AssertionError("old composition must not capture resources")) as resources:
            with self.assertRaises(ValueError):
                resolve_native(old, path)
            resources.assert_not_called()
        resolved = resolve_native(raw, path)
        wrong = copy.deepcopy(resolved)
        wrong["assembly"]["composition_plan"]["schema_version"] = 8
        with self.assertRaises(ValueError):
            validate_trace_input(wrong)
        stale = copy.deepcopy(resolved)
        stale["assembly"]["assembly_id"] = "0" * 64
        with self.assertRaises(ValueError):
            validate_trace_input(stale)
        wrong = copy.deepcopy(resolved)
        component = next(iter(wrong["assembly"]["composition_plan"]["components"].values()))
        component["schema_version"] = 4
        component["project_id"] = component.pop("component_id")
        with self.assertRaises(ValueError):
            validate_trace_input(wrong)

    def test_current_author_single_read_bytes_remain_the_actual_snapshot(self):
        raw = (EXAMPLES / (NATIVE[0] + ".json")).read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "trace.json"
            path.write_bytes(raw)
            original_read = Path.read_bytes
            reads = []
            def mutate_after_read(target):
                payload = original_read(target)
                if target == path:
                    reads.append(payload)
                    replacement = json.loads(payload)
                    replacement["label"] = "changed after the captured read"
                    path.write_text(json.dumps(replacement), encoding="utf-8")
                return payload
            with patch.object(Path, "read_bytes", mutate_after_read):
                author = read_trace_author(path)
            self.assertEqual(reads, [raw])
            self.assertEqual(hashlib.sha256(author.source_bytes).hexdigest(), hashlib.sha256(raw).hexdigest())
            self.assertEqual(author.to_dict()["label"], json.loads(raw)["label"])
            self.assertEqual(validate_trace_input(author.to_dict()), author.to_dict())
