"""Admit the current MR corridor HDF5 fields through sealed parent/window ownership."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from msplatform.adapters.comsol.static_field_source import read_scalar_export
from msplatform.applications.static_field_binding import _load_scalar_refinement_windows, _read, _record, load_binding
from msplatform.io.cartesian_scalar_grid import CARTESIAN_SCALAR_GRID_FORMAT, write_cartesian_scalar_grid
from msplatform.io.manifest_records import file_record


class MrCorridorTypedScalarSourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.geometry = {"frame_id": "synthetic_mr_assembly"}
        self.authority = {"assembly": {"accelerator_iob_origin_mm": [0., 0., 0.],
            "accelerator_resolved_electrodes": {"local_to_pa_translation_mm": [0., 0., 0.], "grid_supports": []}}}

    def fixture(self, name, *, negative_v=-3.5):
        owner = self.root / name
        inputs = owner / "inputs"
        inputs.mkdir(parents=True)
        grid = dict(self.geometry, origin_mm=[0., 0., 0.], pitch_mm=[1., 1., 1.], dimensions=[5, 5, 5])
        valid = np.ones(125, dtype="u1")
        valid[2] = 0
        voltage = np.arange(125, dtype="<f8")
        voltage[0], voltage[2] = negative_v, 0.
        typed = inputs / "field_samples.h5"
        digest = write_cartesian_scalar_grid(typed, grid=grid, sample_role="filled",
                                            blocks=[(voltage, valid)], block_points=125)
        documents = {
            "frozen_input.json": self.authority, "resolved_geometry.json": self.geometry,
            "result.json": dict(grid, status="success", field_units="V", points=125,
                                fem_valid=120, strict_conductor_filled=4, remaining_invalid=1),
        }
        for file, value in documents.items():
            (inputs / file).write_text(json.dumps(value), encoding="utf-8")
        selected = file_record(typed, "required_evidence")
        manifest = owner / "run_manifest.json"
        payload = dict(status="success", outputs=[selected, *(file_record(inputs / p) for p in documents)],
            products={"samples": dict(schema_version=2, kind="scalar_field_samples", status="complete",
                data={"scalar_grid": selected},
                metadata=dict(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT, scalar_grid_role="filled", mask_sha256=digest))})
        manifest.write_text(json.dumps(payload), encoding="utf-8")
        return manifest, typed, payload

    def admit(self, manifest, sources=None):
        return read_scalar_export(manifest, sources, record=_record, read=_read,
                                  scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT)

    def test_exact_parent_and_local_share_authority_without_native_pa_aliases(self):
        manifest, typed, _ = self.fixture("parent")
        local, local_grid, _ = self.fixture("window", negative_v=-7.25)
        source = self.admit(manifest)
        self.assertEqual(source["sources"]["scalar_grid"], str(typed))
        self.assertNotIn("scalar_pa", source["sources"])
        self.assertNotIn("valid_pa", source["records"])
        binding = dict(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT,
                       refinement_windows=[dict(name="window", export_manifest=str(local),
                                                active_box_mm=[[1., 2.]] * 3)])
        _load_scalar_refinement_windows(binding, source["authority"], source["geometry"])
        resolved, = binding["refinement_windows"]
        self.assertEqual(resolved["sources"]["scalar_grid"], str(local_grid))
        self.assertEqual(resolved["scalar_grid_role"], "filled")
        self.assertEqual(resolved["mask_sha256"], source["mask_sha256"])

    def test_wrong_semantic_mask_or_product_record_refused(self):
        manifest, typed, sealed = self.fixture("parent")
        wrong = copy.deepcopy(sealed)
        wrong["products"]["samples"]["metadata"]["mask_sha256"] = "0" * 64
        manifest.write_text(json.dumps(wrong), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "recorded mask identity differs"):
            self.admit(manifest)
        wrong = copy.deepcopy(sealed)
        wrong["products"]["samples"]["data"]["scalar_grid"] = dict(
            wrong["products"]["samples"]["data"]["scalar_grid"], sha256="0" * 64)
        self.assertNotEqual(wrong["outputs"][0]["sha256"], "0" * 64)
        manifest.write_text(json.dumps(wrong), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "sealed product record"):
            self.admit(manifest)
        with self.assertRaisesRegex(ValueError, "requires its own declared grid"):
            self.admit(manifest, {"scalar_grid": str(typed)})

    def test_missing_grid_does_not_open_old_pair_and_wrong_schema_rejects(self):
        manifest, typed, _ = self.fixture("parent")
        typed.unlink()
        for filename in ("field_v.pa", "field_valid.pa"):
            typed.with_name(filename).write_bytes(b"not an authorized field")
        with self.assertRaises(FileNotFoundError):
            self.admit(manifest)
        descriptor = self.root / "wrong.json"
        descriptor.write_text(json.dumps(dict(schema_version=1, role="mrtof_static_comsol_field_binding",
            export_manifest=str(manifest), scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT)), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires a version-two ordinary binding"):
            load_binding(descriptor)
