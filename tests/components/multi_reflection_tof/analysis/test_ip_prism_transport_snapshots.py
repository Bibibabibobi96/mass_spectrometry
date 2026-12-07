"""Lifecycle coverage and interpolation support; no solver or GUI."""
from __future__ import annotations
from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS
from msplatform.applications.results_export import export_csv
from msplatform.results.ip_prism_records import (read_transport_snapshot_table,
    TRANSPORT_SNAPSHOT_FIELDS, transport_snapshot_table_schema)
from msplatform.io.manifest_records import file_record

import copy
import json
import subprocess
import sys
import os
import pyarrow as pa
import pyarrow.parquet as pq
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import matplotlib
matplotlib.use("Agg")
import numpy as np

from msplatform.analysis import ip_prism_transport_snapshots as d
from msplatform.analysis import ip_prism_transport_figures as figures
from msplatform.applications import ip_prism_transport_snapshots as application
from msplatform.analysis import ip_prism_distance_observations as local


def state(t: float, pid: int = 1) -> dict:
    return dict(particle_id=pid, t_us=t, x_mm=t, y_mm=2*t, z_mm=-10*t,
                vx_mm_us=1., vy_mm_us=2., vz_mm_us=-10., potential_v=0.)


def fixture() -> dict:
    births = {1: state(0.), 2: state(1., 2), 3: state(3., 3)}
    ends = {1: dict(state(2.), reason="solver_stop"),
            2: dict(state(4., 2), reason="reached_exit"),
            3: dict(state(6., 3), reason="reached_exit")}
    tracks = {pid: [state(t/2, pid) for t in range(int(b["t_us"]*2), int(ends[pid]["t_us"]*2)+1)]
              for pid, b in births.items()}
    return dict(case=dict(case_id="C", sample_interval_us=.4, maximum_step_us=.1),
                census={pid: dict(particle_id=pid) for pid in (1, 2, 3, 99)}, births=births,
                terminals=ends, tracks=tracks, planes={"p1_exit": {pid: e for pid, e in ends.items() if e["reason"] == "reached_exit"}})


class TransportSnapshotsTests(unittest.TestCase):
    def test_full_lifetime_automatic_exit_anchors_and_every_mother(self):
        case = fixture()
        original = copy.deepcopy(case)
        old = local.prepare_common_time_snapshots([case])
        result = d.prepare_transport_snapshots([case])
        self.assertEqual(result["times_us"], [0., 1.5, 3., 4., 4.5, 5., 6.])
        self.assertEqual(result["exit_anchor_times_us"], [4., 5.])
        self.assertEqual(len(result["rows"]), 7*4)
        self.assertEqual(old, local.prepare_common_time_snapshots([case]))
        self.assertEqual(case, original)
        for count in result["counts"]:
            self.assertEqual(sum(count[s] for s in d.STATUSES), 4)
            self.assertEqual(count["upstream_not_transferred"], 1)
        first, last = result["counts"][0], result["counts"][-1]
        self.assertEqual((first["active"], first["not_born"]), (1, 2))
        self.assertEqual((last["active"], last["lost"], last["reached_exit"]), (0, 1, 2))
        self.assertFalse(old)  # Later birth occurs after the first loss.
        self.assertGreater(result["times_us"][-1], 2.)

    def test_boundary_statuses_and_no_post_terminal_positions(self):
        case = fixture()
        rows = d.prepare_transport_snapshots([case])["rows"]
        at_birth = next(r for r in rows if r["particle_id"] == 3 and r["t_us"] == 3.)
        at_exit = next(r for r in rows if r["particle_id"] == 2 and r["t_us"] == 4.)
        lost = next(r for r in rows if r["particle_id"] == 1 and r["t_us"] == 3.)
        self.assertEqual(at_birth["status"], "active")
        self.assertEqual(at_birth["z_mm"], -30.)
        self.assertEqual(at_exit["status"], "reached_exit")
        self.assertEqual(lost["status"], "lost")
        for row in rows:
            if row["status"] != "active":
                self.assertTrue(all(row[k] is None for k in PROJECT_TIMED_STATE_FIELDS[1:]))

    def test_long_gap_is_unsupported_but_exact_saved_state_is_known(self):
        case = fixture()
        case["tracks"][3] = [state(3., 3), state(6., 3)]
        result = d.prepare_transport_snapshots([case])
        middle = next(r for r in result["rows"] if r["particle_id"] == 3 and r["t_us"] == 4.5)
        self.assertEqual(middle["status"], "numerical_unsupported")
        self.assertEqual(middle["support_reason"], "canonical_bracket_gap_exceeds_bound")
        self.assertIsNone(middle["z_mm"])
        exact = next(r for r in result["rows"] if r["particle_id"] == 3 and r["t_us"] == 3.)
        self.assertEqual(exact["status"], "active")
        count = next(r for r in result["counts"] if r["t_us"] == 4.5)
        self.assertEqual(count["numerical_unsupported"], 1)

    def test_halo_cannot_fill_missing_canonical_support(self):
        case = fixture()
        case["tracks"][3] = [state(3., 3), state(4., 3), state(7., 3)]
        row = next(r for r in d.prepare_transport_snapshots([case])["rows"]
                   if r["particle_id"] == 3 and r["t_us"] == 5.)
        self.assertEqual(row["status"], "numerical_unsupported")
        self.assertEqual(row["support_reason"], "no_canonical_bracket")

    def test_no_exit_and_shared_clock_across_cases(self):
        first, second = fixture(), fixture()
        second["case"]["case_id"] = "D"
        for case in (first, second):
            case["planes"]["p1_exit"] = {}
            for end in case["terminals"].values():
                end["reason"] = "solver_stop"
        result = d.prepare_transport_snapshots([first, second])
        self.assertEqual(result["times_us"], [0., 1.5, 3., 4.5, 6.])
        self.assertEqual(result["exit_anchor_times_us"], [])
        self.assertEqual({r["t_us"] for r in result["rows"] if r["case_id"] == "C"},
                         {r["t_us"] for r in result["rows"] if r["case_id"] == "D"})
        self.assertEqual(result["counts"][-1]["lost"], 3)

    def test_gap_serialization_and_missing_track_and_invalid_lifetime(self):
        case = fixture()
        case["tracks"].pop(3)
        unsupported = next(r for r in d.prepare_transport_snapshots([case])["rows"]
                           if r["particle_id"] == 3 and r["t_us"] == 3.)
        self.assertEqual(unsupported["status"], "numerical_unsupported")
        a, b = state(7500.), state(7500.500000000001)
        value, evidence = d._supported_state([a, b], 7500.25, .5)
        self.assertIsNotNone(value)
        self.assertGreater(evidence["serialization_bound_us"], 0)
        case["terminals"][3]["t_us"] = 2.
        with self.assertRaisesRegex(ValueError, "Terminal before birth"):
            d.prepare_transport_snapshots([case])

    def test_export_figures_empty_final_packet_and_csv_counts(self):
        case = fixture()
        paths = []
        def save(figure_map, **kwargs):
            path, figure = next(iter(figure_map.items()))
            figure.canvas.draw()
            paths.append(path.name)
            if "spatial" in path.name:
                self.assertEqual(len(figure.axes), 7)
                self.assertIn("No supported active ions", [t.get_text() for t in figure.axes[-1].texts])
            from matplotlib import pyplot as plt
            plt.close(figure)
        with tempfile.TemporaryDirectory() as folder, patch.object(application, "export_figures", side_effect=save):
            result = application.export_transport_snapshots(Path(folder), [case], 0.)
            self.assertEqual(result["figure_names"], paths)
            self.assertEqual(paths[-2:], ["transport_packet_zoom_xz", "transport_packet_zoom_yz"])
            metadata = Path(folder)/"metadata.json"
            metadata.write_text(json.dumps(dict(schema_version=2, role="actual_local_field_focus_diagnostics",
                case_counts=[dict(case_id="C", source_count=3, mother_count=4)],
                transport_snapshot_times_us=result["times_us"], full_transport_snapshots=result)))
            reference = file_record(metadata)
            self.assertEqual(read_transport_snapshot_table(reference,"transport_time_census").num_rows, 28)
            self.assertEqual(read_transport_snapshot_table(reference,"transport_time_counts").num_rows, 7)
            centers = read_transport_snapshot_table(reference,"display_zoom_centers").to_pylist()
            self.assertFalse(list(Path(folder).glob("*.csv")))
            self.assertEqual(len(centers), 7)
            self.assertEqual(centers[-1]["active_count"], 0)
            self.assertIsNone(centers[-1]["mean_z_mm"])
            self.assertIn("solely for display", result["display_zoom"])

    def test_zoom_uses_identical_active_ids_and_leaves_absolute_rows_unchanged(self):
        prepared = d.prepare_transport_snapshots([fixture()])
        original = copy.deepcopy(prepared)
        centers = d.prepare_display_zoom_centers(prepared)
        for center in centers:
            active = [r for r in prepared["rows"] if r["snapshot_index"] == center["snapshot_index"]
                      and r["status"] == "active"]
            self.assertEqual(center["active_ids"], [r["particle_id"] for r in active])
            self.assertEqual(center["active_count"], len(active))
            for axis in "xyz":
                if active:
                    self.assertAlmostEqual(center[f"mean_{axis}_mm"],
                                           sum(r[f"{axis}_mm"] for r in active)/len(active))
                else:
                    self.assertIsNone(center[f"mean_{axis}_mm"])
        self.assertEqual(prepared, original)

    def test_zoom_renderer_is_only_a_display_translation(self):
        case = fixture()
        prepared = d.prepare_transport_snapshots([case])
        centers = d.prepare_display_zoom_centers(prepared)
        from matplotlib import pyplot as plt
        for axis in ("x", "y"):
            absolute = figures.build_transport_positions_figure(prepared, [case], 0., axis)
            zoom = figures.build_transport_positions_figure(prepared, [case], 0., axis, centers)
            try:
                zoom.canvas.draw()
                for index, center in enumerate(centers):
                    before = np.asarray(absolute.axes[index].collections[0].get_offsets())
                    after = np.asarray(zoom.axes[index].collections[0].get_offsets())
                    self.assertEqual(before.shape, after.shape)
                    if len(before):
                        np.testing.assert_allclose(after, before-[center["mean_z_mm"], center[f"mean_{axis}_mm"]])
                        self.assertIn("mean z=", zoom.axes[index].get_title())
                        self.assertIn(f"active {len(before)}", zoom.axes[index].get_title())
                    else:
                        self.assertIn("No supported active ions", [t.get_text() for t in zoom.axes[index].texts])
                self.assertIn("display only", zoom._suptitle.get_text())
            finally:
                plt.close(absolute)
                plt.close(zoom)


if __name__ == "__main__":
    unittest.main()


class TransportSnapshotProductTests(unittest.TestCase):
    def make_product(self, root):
        case=fixture()
        case["tracks"][1]=[state(0.,1),state(2.,1)]
        case["tracks"][2]=[state(t,2) for t in (1.,1.4,1.8,2.2,2.6,3.,3.4,3.8,4.)]
        with patch.object(application,"export_figures",return_value=[]):
            product=application.export_transport_snapshots(root,[case],0.)
        metadata=root/"metadata.json"
        document=dict(schema_version=2,role="actual_local_field_focus_diagnostics",
            case_counts=[dict(case_id="C",mother_count=4,source_count=3)],
            transport_snapshot_times_us=product["times_us"],full_transport_snapshots=product)
        metadata.write_text(json.dumps(document))
        return metadata,document

    def test_old_runtime_absent_and_current_roles_are_independent(self):
        old="msplatform.workflows.mr_design.ip_prism_transport_snapshots"
        from tests.test_support.retirement import module_is_retired, retired_module_execution_is_refused

        self.assertTrue(module_is_retired(old))
        self.assertFalse(hasattr(application,"prepare_transport_snapshots"))
        self.assertFalse(hasattr(application,"build_transport_positions_figure"))
        with tempfile.TemporaryDirectory() as temp:
            self.assertTrue(retired_module_execution_is_refused(old, cwd=Path(temp)))
            self.assertEqual(list(Path(temp).iterdir()),[])

    def test_typed_support_nulls_ids_clocks_and_external_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);publication=root/"published";publication.mkdir()
            metadata,_=self.make_product(publication);reference=file_record(metadata)
            tables={name:read_transport_snapshot_table(reference,name) for name in TRANSPORT_SNAPSHOT_FIELDS}
            for name,table in tables.items():
                self.assertTrue(table.schema.equals(transport_snapshot_table_schema(name),check_metadata=True))
            rows=tables["transport_time_census"].to_pylist()
            self.assertEqual(len(rows),28)
            self.assertTrue(any(r["status"]=="numerical_unsupported" for r in rows))
            self.assertTrue(any(r["interpolation_fraction"] is not None for r in rows))
            for row in rows:
                if row["status"]!="active":self.assertTrue(all(row[n] is None for n in PROJECT_TIMED_STATE_FIELDS[1:]))
            before={p.name:p.read_bytes() for p in publication.iterdir()}
            destination=root/"census.csv";export_csv("ip-prism-transport-snapshots",reference,destination,table="transport_time_census")
            with self.assertRaisesRegex(ValueError,"outside published"):
                export_csv("ip-prism-transport-snapshots",reference,publication/"mirror.csv",table="transport_time_census")
            with self.assertRaises(FileExistsError):export_csv("ip-prism-transport-snapshots",reference,destination,table="transport_time_census")
            alias=root/"alias.csv";os.link(publication/"transport_time_census.parquet",alias)
            with self.assertRaises(FileExistsError):export_csv("ip-prism-transport-snapshots",reference,alias,table="transport_time_census")
            self.assertEqual(before,{p.name:p.read_bytes() for p in publication.iterdir()})
            self.assertFalse(list(publication.glob("*.csv")))

    def test_render_failure_propagates_without_mutating_sources_or_claiming_a_product(self):
        from matplotlib import pyplot as plt
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);case=fixture();original=copy.deepcopy(case);opened=set(plt.get_fignums())
            with patch.object(application,"export_figures",side_effect=OSError("controlled render failure")):
                with self.assertRaisesRegex(OSError,"controlled render failure"):
                    application.export_transport_snapshots(root,[case],0.)
            self.assertEqual(case,original)
            self.assertEqual(set(plt.get_fignums()),opened)
            self.assertFalse((root/"metadata.json").exists())
            self.assertFalse((root/"display_zoom_centers.parquet").exists())

    def test_offcheckout_cli_requires_an_explicit_table_and_exports_verified_payload(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);publication=root/"published";publication.mkdir()
            metadata,_=self.make_product(publication)
            argv=[sys.executable,"-I","-B","-X","utf8","-m","msplatform.cli","results","export-csv",
                  "--kind","ip-prism-transport-snapshots","--reference",str(metadata)]
            target=root/"cli.csv"
            positive=subprocess.run([*argv,"--table","transport_time_census","--output",str(target)],
                cwd=root,capture_output=True,text=True,timeout=30)
            self.assertEqual(positive.returncode,0,positive.stderr)
            direct=root/"direct.csv"
            export_csv("ip-prism-transport-snapshots",file_record(metadata),direct,table="transport_time_census")
            self.assertEqual(target.read_bytes(),direct.read_bytes())
            for table in (None,"incorrect_table"):
                output=root/("missing.csv"if table is None else"incorrect.csv")
                command=[*argv,"--output",str(output)]
                if table is not None:command += ["--table",table]
                failure=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=30)
                self.assertNotEqual(failure.returncode,0)
                self.assertIn("table",failure.stderr.lower())
                self.assertFalse(output.exists())

    def test_nested_v2_snapshots_cold_read_after_move_and_reject_spoofed_member(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            original = root / "original"
            original.mkdir()
            metadata, document = self.make_product(original)
            product = document["full_transport_snapshots"]
            self.assertEqual(product["schema_version"], 2)
            expected = {name: read_transport_snapshot_table(file_record(metadata), name)
                        for name in TRANSPORT_SNAPSHOT_FIELDS}
            self.assertEqual({name: record["path"] for name, record in product["tables"].items()},
                             {name: name + ".parquet" for name in TRANSPORT_SNAPSHOT_FIELDS})
            new_home = root / "moved"
            original.rename(new_home)
            self.assertFalse(original.exists())
            moved_metadata = new_home / metadata.name
            for name, table in expected.items():
                actual = read_transport_snapshot_table(file_record(moved_metadata), name)
                self.assertTrue(actual.equals(table, check_metadata=True))

            name = "transport_time_census"
            for spoof in ("./"+name+".parquet", "../"+name+".parquet", str(new_home/(name+".parquet"))):
                wrong = copy.deepcopy(document)
                wrong["full_transport_snapshots"]["tables"][name]["path"] = spoof
                moved_metadata.write_text(json.dumps(wrong))
                with self.subTest(spoof=spoof), self.assertRaisesRegex(ValueError, "transport snapshot member differs"):
                    read_transport_snapshot_table(file_record(moved_metadata), name)

            legacy = copy.deepcopy(document)
            marker = legacy["full_transport_snapshots"]
            marker["schema_version"] = 1
            for member in marker["tables"].values():
                member["path"] = str(new_home / member["path"])
            moved_metadata.write_text(json.dumps(legacy))
            self.assertTrue(read_transport_snapshot_table(file_record(moved_metadata), name).equals(expected[name]))
            newer = root / "moved_again"
            new_home.rename(newer)
            with self.assertRaisesRegex(ValueError, "transport snapshot member differs"):
                read_transport_snapshot_table(file_record(newer / metadata.name), name)

    def test_rejects_stale_types_foreign_clocks_states_and_display_ids(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);metadata,document=self.make_product(root)
            original={name:(root/record["path"]).read_bytes() for name,record in document["full_transport_snapshots"]["tables"].items()}
            faults=("legacy","missing","csv","format","rows","hash","type","null","foreign","clock","duplicate","inactive","counts","balanced","ids","mean")
            for fault in faults:
                current=copy.deepcopy(document)
                for name,payload in original.items():(root/current["full_transport_snapshots"]["tables"][name]["path"]).write_bytes(payload)
                name="transport_time_counts" if fault in {"counts","balanced"} else "display_zoom_centers" if fault in {"ids","mean"} else "transport_time_census"
                product=current["full_transport_snapshots"];record=product["tables"][name];path=root/record["path"]
                if fault=="legacy":current["schema_version"]=1
                elif fault=="missing":del product["tables"]["display_zoom_centers"]
                elif fault=="csv":record["path"]=str(root/"transport_time_census.csv")
                elif fault=="format":record["format"]="csv"
                elif fault=="rows":record["rows"]+=1
                elif fault=="hash":path.write_bytes(path.read_bytes()+b"tamper")
                else:
                    table=pq.read_table(path)
                    column={"type":"particle_id","null":"particle_id","foreign":"case_id","clock":"t_us",
                            "inactive":"x_mm","counts":"active","balanced":"active","ids":"active_ids","mean":"mean_z_mm"}.get(fault)
                    if fault=="duplicate":table=table.take(pa.array([0,0,*range(2,table.num_rows)]))
                    else:
                        index=table.schema.get_field_index(column);values=table[column].to_pylist();field=table.schema.field(index)
                        if fault=="type":field=pa.field(column,pa.float64());values=[float(v)for v in values]
                        elif fault=="null":field=pa.field(column,pa.int64(),nullable=True);values[0]=None
                        elif fault=="foreign":values[0]="foreign"
                        elif fault=="clock":values[0]=999.
                        elif fault=="inactive":values[-1]=99.
                        elif fault in {"counts","balanced"}:
                            values[0]+=1
                            if fault=="balanced":
                                other=table.schema.get_field_index("not_born")
                                rest=table["not_born"].to_pylist();rest[0]-=1
                                table=table.set_column(other,table.schema.field(other),pa.array(rest,type=pa.int64()))
                        elif fault=="ids":values[0]=[99]
                        elif fault=="mean":values[-1]=99.
                        table=table.set_column(index,field,pa.array(values,type=field.type))
                    pq.write_table(table,path);record.update(file_record(path, recorded_path=Path(record["path"])))
                metadata.write_text(json.dumps(current))
                with self.subTest(fault=fault),self.assertRaises((ValueError,AssertionError)):
                    read_transport_snapshot_table(file_record(metadata),name)
