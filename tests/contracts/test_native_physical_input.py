"""One physical byte source with independently authored native numerical choices."""

import base64
import copy
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.native_trace_contract import NATIVE_PHYSICAL_FIELDS, _snapshot
from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input
from msplatform.particle_release import sample_release
from msplatform.particle_release.cylinder import CANONICAL_COLUMNS

EXAMPLES = Path(__file__).resolve().parents[2] / "src/msplatform/examples"


def record(path, relative):
    payload = path.read_bytes()
    return dict(path=relative, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest().upper())


def fixture(root):
    original = json.loads((EXAMPLES / "oa_split_tof_comsol_small_v1.json").read_bytes())
    physical = {key: copy.deepcopy(original[key]) for key in NATIVE_PHYSICAL_FIELDS}
    physical.update(schema_version=4, role="native_trace_physical_input")
    directory = root / "physical"
    directory.mkdir()
    source = directory / "source.json"
    source.write_text(json.dumps(physical))
    technical = {
        key: copy.deepcopy(original[key])
        for key in ("schema_version", "label", "field_source", "particle_tracer", "field_assembly_strategy", "numerics")
    }
    technical["physical_input"] = record(source, "physical/source.json")
    author = root / "comsol.json"
    author.write_text(json.dumps(technical))
    simion = copy.deepcopy(technical)
    simion.update(
        label="same physical source, SIMION choice",
        field_source=dict(kind="simion_native"),
        particle_tracer="simion",
        field_assembly_strategy="native_domain_composition",
    )
    simion["numerics"] = json.loads((EXAMPLES / "rf_split_oatof_native_small_v1.json").read_bytes())["numerics"]
    second = root / "simion.json"
    second.write_text(json.dumps(simion))
    return physical, source, technical, author, simion, second


class NativePhysicalInputTests(unittest.TestCase):
    def test_two_choices_share_one_captured_physical_source_and_validate_without_files(self):
        with tempfile.TemporaryDirectory() as temporary:
            physical, source, technical, author, _, second = fixture(Path(temporary))
            raw = source.read_bytes()
            real_read = Path.read_bytes
            reads = []

            def read_once(path):
                value = real_read(path)
                if path == source:
                    reads.append(value)
                    source.write_text(json.dumps({**physical, "recording": {"mode": "invalid after capture"}}))
                return value

            with patch.object(Path, "read_bytes", read_once):
                first = read_trace_author(author).to_dict()
            self.assertEqual(reads, [raw])
            self.assertEqual(base64.b64decode(first["resource_snapshots"]["physical_input.json"]["bytes_base64"]), raw)
            source.write_bytes(raw)
            other = read_trace_author(second).to_dict()
            for field in NATIVE_PHYSICAL_FIELDS:
                self.assertEqual(first[field], other[field])
            self.assertEqual(first["resolved_release"], other["resolved_release"])
            self.assertEqual(first["assembly"], other["assembly"])
            self.assertEqual(first["physical_input"], other["physical_input"])
            self.assertEqual(
                first["resource_snapshots"]["physical_input.json"], other["resource_snapshots"]["physical_input.json"]
            )
            self.assertNotEqual(first["input_id"], other["input_id"])
            self.assertNotEqual(first["particle_tracer"], other["particle_tracer"])
            source.unlink()
            author.unlink()
            second.unlink()
            self.assertEqual(validate_trace_input(first), first)
            self.assertEqual(validate_trace_input(other), other)
            changed = copy.deepcopy(first)
            changed["recording"]["observation_times_us"][-1] += 1
            with self.assertRaisesRegex(ValueError, "sole physical input"):
                validate_trace_input(changed)
            changed = copy.deepcopy(first)
            changed["resource_snapshots"]["physical_input.json"] = _snapshot(
                json.dumps({**physical, "release": {}}).encode()
            )
            with self.assertRaisesRegex(ValueError, "byte identity"):
                validate_trace_input(changed)
            changed = copy.deepcopy(first)
            del changed["resource_snapshots"]["physical_input.json"]
            with self.assertRaises(ValueError):
                validate_trace_input(changed)

    def test_bad_identity_or_any_physical_override_fails_before_resource_capture(self):
        with tempfile.TemporaryDirectory() as temporary:
            physical, source, technical, author, _, _ = fixture(Path(temporary))
            for change in (
                {"release": physical["release"]},
                {"physics": physical["physics"]},
                {"local_scope": {}},
                {"physical_input": {**technical["physical_input"], "sha256": "0" * 64}},
                {"physical_input": {**technical["physical_input"], "bytes": 1}},
                {"schema_version": 3},
            ):
                author.write_text(json.dumps({**technical, **change}))
                with (
                    self.subTest(change=list(change)),
                    patch("msplatform.inputs.native_trace_author._resource_snapshots") as capture,
                ):
                    with self.assertRaises(ValueError):
                        read_trace_author(author)
                    capture.assert_not_called()
            for change in (
                {"numerics": technical["numerics"]},
                {"field_source": technical["field_source"]},
                {"schema_version": 3},
                {"role": "unknown"},
            ):
                source.write_text(json.dumps({**physical, **change}))
                technical["physical_input"] = record(source, "physical/source.json")
                author.write_text(json.dumps(technical))
                with self.subTest(physical_change=list(change)), self.assertRaises(ValueError):
                    read_trace_author(author)

    def test_physical_recorded_birth_uses_physical_file_base_and_never_technical_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            physical, source, _, _, technical, author = fixture(root)
            release = physical["release"]
            rows = sample_release(release).to_dict()["realization"]["generator_rows"]
            birth = source.parent / "birth.csv"
            with birth.open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=CANONICAL_COLUMNS, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
            physical["release"] = dict(
                schema_version=1,
                role="canonical_recorded_birth_request",
                source_record=record(birth, "birth.csv"),
                clock=release["clock"],
                instrument_origin_us=release["instrument_origin_us"],
                species_id=release["species_id"],
                species=release["release_spec"]["species"],
                source_component_id=release["source_component_id"],
                frame_id=release["release_spec"]["frame_id"],
                relative_weights=release["relative_weights"],
                particle_ids=[row["particle_id"] for row in rows],
            )
            source.write_text(json.dumps(physical))
            technical["physical_input"] = record(source, "physical/source.json")
            author.write_text(json.dumps(technical))
            expected = birth.read_bytes()
            (root / "birth.csv").write_text("wrong technical-base bytes")
            resolved = read_trace_author(author).to_dict()
            self.assertEqual(
                base64.b64decode(resolved["resource_snapshots"]["recorded_birth.csv"]["bytes_base64"]), expected
            )
            birth.unlink()
            (root / "birth.csv").write_bytes(expected)
            with self.assertRaises(FileNotFoundError):
                read_trace_author(author)

    def test_physical_path_cannot_be_absolute_drive_relative_or_parent_escape(self):
        with tempfile.TemporaryDirectory() as temporary:
            _, source, technical, author, _, _ = fixture(Path(temporary))
            paths=[str(source.resolve()), "../physical/source.json"]
            if Path("C:source.json").drive:
                paths += ["C:source.json", r"\physical\source.json"]
            for path in paths:
                broken = copy.deepcopy(technical)
                broken["physical_input"]["path"] = path
                author.write_text(json.dumps(broken))
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "relative path"):
                    read_trace_author(author)

    def test_field_reference_is_relative_to_technical_author_not_physical_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, source, technical, author, _, _ = fixture(root)
            # This file exists only at the physical base: it must never be
            # discovered there for a technical solver's field reference.
            (source.parent / "field.json").write_text("{}")
            technical["field_source"]["reference"] = dict(path="field.json", sha256="0" * 64, product_id="background")
            author.write_text(json.dumps(technical))
            with self.assertRaises(FileNotFoundError):
                read_trace_author(author)
