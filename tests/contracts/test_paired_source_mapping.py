"""Current paired observations reach the real library and CLI without CSV mirrors."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record
from msplatform.results.paired_source_mapping import read_paired_source_mapping, write_paired_source_mapping
from msplatform.applications.oa_cross_solver_reanalysis import compare_particle_trajectories
from msplatform.inputs.oa_export_comparison import OaTrajectoryComparisonRequest
from msplatform.results.oa_export_comparison import TRAJECTORY_KIND, read_report_comparison_table
from msplatform.storage import ArtifactStore


IDS = [9007199254740993, 17, 9223372036854775807]


def observed_rows():
    return pd.DataFrame({"particle_id": IDS, "initial_x_mm": [0., .125, .25],
        "initial_y_mm": [0., 0., 0.], "initial_z_mm": [0., -1., 1.],
        "initial_energy_eV": [5., 5., 5.], "COMSOL_tof_us": [5., 5.01, 5.02],
        "SIMION_tof_us": [5., 5.01, 5.02], "SIMION_minus_COMSOL_tof_ns": [0., 0., 0.]})


class PairedSourceMappingTests(unittest.TestCase):
    def test_retired_trajectory_entry_cannot_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = subprocess.run([sys.executable, "-I", "-m",
                "msplatform.workflows.oa_tof_design.compare_particle_trajectories"],
                cwd=root, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("No module named", result.stderr)
            self.assertEqual(list(root.iterdir()), [])

    def test_exact_int64_projection_labels_identity_and_no_fallback(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            frame = observed_rows()
            reference = write_paired_source_mapping(root, frame, left_label="COMSOL", right_label="SIMION",
                provenance={"sample_relationship": "paired_fixed_particles"})
            table = read_paired_source_mapping(root, reference, expected_labels=("COMSOL", "SIMION"))
            self.assertEqual(table["particle_id"].type, pa.int64())
            self.assertEqual(table["particle_id"].to_pylist(), IDS)
            for name in frame.columns[1:]:
                np.testing.assert_array_equal(table[name].to_numpy(), frame[name].to_numpy())
            self.assertEqual(read_paired_source_mapping(root, reference, columns=["particle_id"]).column_names,
                             ["particle_id"])
            metadata = json.loads(table.schema.metadata[b"msplatform"])
            self.assertEqual(metadata["units"]["SIMION_minus_COMSOL_tof_ns"], "ns")
            self.assertEqual(metadata["time_reference"]["clock_qualification"], "unspecified")
            self.assertFalse((root / "source_mapping_particles.csv").exists())
            for changed in (dict(reference, schema_version=0), dict(reference, schema_version=True),
                            dict(reference, rows=True), dict(reference, path="source_mapping_particles.csv")):
                with self.assertRaises(ValueError):
                    read_paired_source_mapping(root, changed)
            with self.assertRaisesRegex(ValueError, "labels differ"):
                read_paired_source_mapping(root, reference, expected_labels=("SIMION", "COMSOL"))
            with (root / reference["path"]).open("ab") as stream:
                stream.write(b"tampered")
            with self.assertRaises((ValueError, AssertionError)):
                read_paired_source_mapping(root, reference)

            metadata["population_basis"] = "complete_mother"
            path = root / reference["path"]
            pq.write_table(table.replace_schema_metadata({b"msplatform": json.dumps(metadata).encode()}), path)
            rebound = dict(reference, **file_record(path, recorded_path=Path(path.name)))
            with self.assertRaisesRegex(ValueError, "schema or semantics"):
                read_paired_source_mapping(root, rebound)

    def test_float_or_duplicate_ids_and_independent_samples_are_not_paired(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for frame, provenance in ((observed_rows().astype({"particle_id": float}),
                                      {"sample_relationship": "paired_fixed_particles"}),
                                     (observed_rows().assign(particle_id=[17, 17, 91]),
                                      {"sample_relationship": "paired_fixed_particles"}),
                                     (observed_rows(), {"sample_relationship": "independent_runs"})):
                with self.assertRaises(ValueError):
                    write_paired_source_mapping(root, frame, left_label="COMSOL", right_label="SIMION",
                                                provenance=provenance)
            self.assertFalse(list(root.iterdir()))

    def test_paired_mapping_library_and_cli_publish_validation_from_same_product(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            pairing = root / "pairing"
            pairing.mkdir()
            reference = write_paired_source_mapping(pairing, observed_rows(), left_label="COMSOL", right_label="SIMION",
                provenance={"sample_relationship": "paired_fixed_particles"})
            report_path = pairing / "comparison_metrics.json"
            report_path.write_text(json.dumps({"source_mapping_product": reference}), encoding="utf-8")
            before = {path: path.read_bytes() for path in (report_path, pairing / reference["path"])}
            self.assertEqual(read_paired_source_mapping(pairing, reference)["particle_id"].to_pylist(), IDS)
            self.assertFalse((pairing / "source_mapping_particles.csv").exists())
            store = ArtifactStore(root / "comparison-store")
            trajectory, log, contract = root / "trajectory.csv", root / "trace.log", root / "geometry.json"
            trajectory.write_text("particle_id,time_us,x_mm,y_mm,z_mm\n" + "".join(
                f"{IDS[0]},{t},0,0,{z}\n" for t, z in ((0, 0), (1, 10), (2, 100), (3, 200), (4, 100), (5, 0))), encoding="utf-8")
            log.write_text("\n".join(f"TRACE: {IDS[0]},{t},0,0,{z},0,0,1,3,fly"
                for t, z in ((1, 10), (2, 100), (3, 200), (4, 100))) +
                f"\nTRACE: detector_crossing ion={IDS[0]} t=5 x=0 y=0 z=0 r=0 zmax=200\n", encoding="utf-8")
            contract.write_text(json.dumps({"geometry_mm": {"accelerator_grid2_z": 10., "L_flight": 100., "detector_z": 0.}}), encoding="utf-8")
            request = OaTrajectoryComparisonRequest(*(file_record(path) for path in
                (trajectory, log, contract, report_path)), (IDS[0],))
            library = compare_particle_trajectories(request, artifact_store=store,
                budget_bytes=16777216)
            library_report=Path(library['reports']['selected_trajectories'])
            library_metrics=json.loads(library_report.read_text())
            self.assertEqual(library_metrics["arrivals_product"], reference)
            completed = subprocess.run([sys.executable, "-I", "-m",
                "msplatform.cli", "oa-trajectory-compare", "--comsol", str(trajectory), "--simion", str(log),
                "--arrivals", str(report_path), "--particle-ids", str(IDS[0]),
                "--contract", str(contract), "--artifact-root", str(store.root), "--reserve-bytes", "16777216"], cwd=root,
                capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            cli_publication=json.loads(completed.stdout)
            cli_report=Path(cli_publication['reports']['selected_trajectories'])
            cli_metrics=json.loads(cli_report.read_text())
            self.assertEqual(cli_metrics, library_metrics)
            cli_table=read_report_comparison_table(cli_report,expected_kind=TRAJECTORY_KIND)
            self.assertEqual(set(cli_table['particle_id'].to_pylist()),{IDS[0]})
            self.assertFalse((cli_report.parent/'trajectory_comparison_samples.csv').exists())
            self.assertEqual((cli_report.parent/"representative_trajectory_comparison.png").read_bytes(),
                             (library_report.parent/"representative_trajectory_comparison.png").read_bytes())
            for source in (report_path, pairing / reference["path"]):
                alias = root / (source.name + ".alias.csv")
                alias.hardlink_to(source)
                rejected = subprocess.run([sys.executable, "-I", "-m", "msplatform.cli", "results", "export-csv",
                    "--kind", "oa-trajectory-samples", "--reference", str(cli_report), "--artifact-root", str(store.root),
                    "--output", str(alias)], cwd=root, capture_output=True, text=True, timeout=60)
                self.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
                self.assertEqual(source.read_bytes(), before[source])
            self.assertEqual(before, {path: path.read_bytes() for path in before})
