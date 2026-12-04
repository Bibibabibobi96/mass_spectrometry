"""Scientific paired sample types distinguish private wire from the canonical product."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from msplatform.analysis.paired_static_samples import validate_common_points, validate_native_wire_samples
from msplatform.io.paired_field_samples import (
    POINTS,
    read_paired_field_points,
    read_paired_field_samples,
    read_paired_native_wire,
    write_paired_field_points,
    write_paired_field_samples,
)


class PairedFieldSampleCodecTests(unittest.TestCase):
    def test_solvers_retain_exact_fields_types_and_world_coordinates(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            points = root / "points.csv"
            wire = root / "private-samples.csv"
            # The identifier is deliberately beyond binary64 integer precision.
            text = "point_id,x_mm,y_mm,z_mm"
            values = "9007199254740993,0.12345678901234566,0,5"
            points.write_text(text + "\n" + values + "\n", encoding="utf-8")
            wire.write_text(text + ",Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n"
                            + values + ",-1,2,3.111111111111111\n", encoding="utf-8")
            native = validate_native_wire_samples(points, wire)
            self.assertEqual(native["point_id"].iloc[0], 9007199254740993)
            point_table = root / "points.parquet"
            write_paired_field_points(point_table, native[list(POINTS)], coordinate_frame="world")
            decoded_points = read_paired_field_points(point_table, coordinate_frame="world")
            for sampler in ("simion", "comsol"):
                table = root / (sampler + ".parquet")
                write_paired_field_samples(table, native, sampler=sampler, coordinate_frame="world")
                decoded = read_paired_field_samples(table, sampler=sampler, coordinate_frame="world")
                pd.testing.assert_frame_equal(native, decoded, check_exact=True)
                validate_common_points(decoded_points, decoded)
                wrong_sampler = "comsol" if sampler == "simion" else "simion"
                with self.assertRaisesRegex(ValueError, "sampler/frame differs"):
                    read_paired_field_samples(table, sampler=wrong_sampler)
                with self.assertRaisesRegex(ValueError, "sampler/frame differs"):
                    read_paired_field_samples(table, sampler=sampler, coordinate_frame="wrong")
                with self.assertRaises(FileExistsError):
                    write_paired_field_samples(table, native, sampler=sampler, coordinate_frame="world")

    def test_malformed_native_ids_and_coordinate_mismatch_do_not_publish(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            points = root / "points.csv"
            points.write_text("point_id,x_mm,y_mm,z_mm\n1,0,0,0\n", encoding="utf-8")
            samples = root / "samples.csv"
            samples.write_text("point_id,x_mm,y_mm,z_mm,Ex_V_per_m,Ey_V_per_m,Ez_V_per_m\n"
                               "1,0,0,0.125,1,2,3\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_native_wire_samples(points, samples)
            points.write_text("point_id,x_mm,y_mm,z_mm\n9223372036854775808,0,0,0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "fit int64"):
                read_paired_native_wire(points, samples=False)
            self.assertFalse(list(root.glob("*.parquet")))


    def test_current_cache_rejects_mutated_typed_samples_and_does_not_try_csv(self):
        import json
        from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
        from msplatform.io.file_identity import file_sha256
        from msplatform.results.paired_static_cache import valid_cache_evidence

        with TemporaryDirectory() as directory:
            root = Path(directory)
            files = {"pa_sha256": "paired_static_on.pa", "points_sha256": "verification_points.parquet",
                     "samples_sha256": "verification_samples.parquet", "task_sha256": "verification_task.lua",
                     "facts_sha256": "verification_facts.txt"}
            frame = pd.DataFrame({"point_id": [1], "x_mm": [1.], "y_mm": [2.], "z_mm": [3.],
                                  "Ex_V_per_m": [4.], "Ey_V_per_m": [5.], "Ez_V_per_m": [6.]})
            write_paired_field_points(root / files["points_sha256"], frame[list(POINTS)], coordinate_frame="world")
            samples = root / files["samples_sha256"]
            write_paired_field_samples(samples, frame, sampler="simion", coordinate_frame="world")
            for key in ("pa_sha256", "task_sha256"):
                (root / files[key]).write_bytes(b"INERT")
            facts = root / files["facts_sha256"]
            facts.write_text("schema_version=2\nrole=paired_accelerator_field_sample_facts\nfield_sampler=simion\n"
                             "api=pa:field_vc\nnative_field_unit=V/gu\nexport_field_unit=V/m\n"
                             "field_sign=negative_potential_gradient\npoint_count=1\n", encoding="utf-8")
            proof = dict(schema_version=2, role="paired_static_pa_sample_verification", coordinate_frame="world",
                         point_count=1, sampler_sha256="a" * 64,
                         **{key: file_sha256(root / path) for key, path in files.items()})
            (root / "verification.json").write_text(json.dumps(proof), encoding="utf-8")
            self.assertTrue(valid_cache_evidence(root, validate_native_facts=validate_native_facts, allow_legacy=False))
            frame.to_csv(root / "verification_samples.csv", index=False)
            samples.write_bytes(samples.read_bytes() + b"tamper")
            self.assertFalse(valid_cache_evidence(root, validate_native_facts=validate_native_facts, allow_legacy=True))


if __name__ == "__main__":
    unittest.main()
