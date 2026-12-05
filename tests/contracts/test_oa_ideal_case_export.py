"""Exercise the public CSV outlet over the canonical paired OA case report."""
from contextlib import redirect_stdout
import csv
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from msplatform.cli import main
from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results.oa_ideal_source import write_ideal_table
from msplatform.storage import ArtifactStore


class IdealCaseExportTests(TestCase):
    def write_case(self, directory, particle_ids=(1, 2)):
        report = directory / "residual_scan__0001.json"
        table = directory / "residual_scan__0001__particles.parquet"
        write_ideal_table(table, "paired-residual",
            ((particle, 0.125, -0.02, "detector_arrival", 71.23456789012345, "unreachable", None)
             for particle in particle_ids))
        indexed = file_record(table, recorded_path=Path(table.name))
        indexed.update(rows=len(particle_ids), format="paired-residual")
        report.write_text(json.dumps({
            "case": {"stage": "residual_scan", "case_id": report.stem},
            "arms": {
                arm: {"mother_particle_count": len(particle_ids),
                      "classification_counts": {classification: len(particle_ids)},
                      "detector_arrival_count": len(particle_ids) if reached else 0,
                      "full_cohort_reachable": reached,
                      "axial_model_reachability_fraction": float(reached)}
                for arm, classification, reached in (
                    ("three_zone_uncorrelated_setting", "detector_arrival", True),
                    ("three_zone_matched", "unreachable", False),
                )
            },
            "particles": indexed,
        }), encoding="utf-8")
        return report

    def test_public_cli_and_api_verify_and_export_the_same_store_table(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / "store")
            run, work = store.begin_run()
            with store.run_writer(run):
                store.mark_running(run)
                results = work / "results"
                results.mkdir()
                original = self.write_case(results)
                _, published = store.publish_run(work, run_id=run)
            report = published / "results" / original.name
            before = {path: path.read_bytes() for path in published.rglob("*") if path.is_file()}
            with patch("msplatform.results.export._BATCH_SIZE", 1), redirect_stdout(StringIO()):
                api_result = export_csv("oa-ideal-case-particles", file_record(report),
                    root / "api.csv", artifact_root=store.root)
                self.assertEqual(main(["results", "export-csv", "--kind", "oa-ideal-case-particles",
                                      "--reference", str(report), "--output", str(root / "cli.csv"),
                                      "--artifact-root", str(store.root)]), 0)
            output = Path(api_result["path"])
            self.assertEqual(output.read_bytes(), (root / "cli.csv").read_bytes())
            with output.open(encoding="utf-8", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([row["particle_id"] for row in rows], ["1", "2"])
            self.assertEqual(float(rows[0]["three_zone_uncorrelated_setting__tof_us"]), 71.23456789012345)
            self.assertEqual(rows[1]["three_zone_matched__tof_us"], "")
            with self.assertRaises(FileExistsError):
                export_csv("oa-ideal-case-particles", report, output, artifact_root=store.root)
            with self.assertRaisesRegex(ValueError, "outside"):
                export_csv("oa-ideal-case-particles", report, report.with_suffix(".csv"), artifact_root=store.root)
            with self.assertRaisesRegex(ValueError, "owning"):
                export_csv("oa-ideal-case-particles", report, root / "missing-owner.csv")
            self.assertEqual(before, {path: path.read_bytes() for path in published.rglob("*") if path.is_file()})

    def test_invalid_cohort_leaves_no_csv(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            publication = root / "publication"
            publication.mkdir()
            report = self.write_case(publication, particle_ids=(1, 3))
            target = root / "refused.csv"
            with self.assertRaisesRegex(ValueError, "mother IDs"):
                export_csv("oa-ideal-case-particles", report, target)
            self.assertFalse(target.exists())
