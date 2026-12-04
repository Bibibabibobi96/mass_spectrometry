import unittest
import subprocess
import sys
import importlib
import json
import tempfile
from pathlib import Path

from msplatform.execution.partitioning import batch_plan_from_dispatch, plan_single_wave_batches
from msplatform.adapters.simion.particle_batch_io import merge_rebased_particle_csvs, merge_simion_summaries


class ParticleBatchingTests(unittest.TestCase):
    def test_batch_csv_cli_does_not_load_host_policy_and_retired_module_is_absent(self) -> None:
        for retired in ('common.simion.particle_batching', 'msplatform.backends.simion.particle_batching'):
            with self.assertRaises(ModuleNotFoundError):
                importlib.import_module(retired)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root/'source.csv'
            source.write_text('event,status\npass,kept\npass,lost\n',encoding='utf-8')
            output = root/'count.json'
            code = """import sys,pathlib,runpy
source_root=pathlib.Path(sys.argv.pop(1)).resolve()
sys.path.insert(0,str(source_root))
import importlib.util
assert pathlib.Path(importlib.util.find_spec('msplatform.adapters.simion.particle_batch_io').origin).resolve().is_relative_to(source_root)
def no_host_policy(event,args):
    if event=='open' and args and isinstance(args[0],(str,bytes)):
        if pathlib.Path(__import__('os').fsdecode(args[0])).name=='host_resource_policy.json':raise AssertionError('CSV operation loaded host policy')
sys.addaudithook(no_host_policy)
sys.argv=['particle_batching',*sys.argv[1:]]
runpy.run_module('msplatform.adapters.simion.particle_batch_io',run_name='__main__')
"""
            completed = subprocess.run([sys.executable,'-I','-c',code,
                str(Path(__file__).resolve().parents[2]/'src'),'--count-csv',str(source),
                '--status','kept','--output',str(output)],cwd=root,capture_output=True,
                text=True,encoding='utf-8',timeout=30)
            self.assertEqual(completed.returncode,0,completed.stdout+completed.stderr)
            self.assertEqual(json.loads(output.read_text(encoding='utf-8')),{'rows':1})

    def test_split_plan_and_native_file_clis_execute_outside_repository(self) -> None:
        source_root = Path(__file__).resolve().parents[2] / "src"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bootstrap = "import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module(sys.argv.pop(1),run_name='__main__')"
            def invoke(module, *arguments):
                return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                    str(source_root), module, *map(str, arguments)], cwd=root,
                    timeout=30, capture_output=True, text=True, check=False)
            plan_owner = "msplatform.execution.partitioning"
            wire_owner = "msplatform.adapters.simion.particle_batch_io"
            planned = invoke(plan_owner, "--particle-count", "4", "--batch-count", "2", "--output", "plan.json")
            self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
            plan = json.loads((root / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual(plan, plan_single_wave_batches(4, 2))
            dispatch = dict(role="simion_repository_dispatch_plan", particle_count=4,
                waves=[dict(coverage="complete_population", batches=plan["batches"])])
            (root / "dispatch.json").write_text(json.dumps(dispatch), encoding="utf-8")
            projected = invoke(plan_owner, "--from-dispatch-plan", "dispatch.json", "--output", "projected.json")
            self.assertEqual(projected.returncode, 0, projected.stdout + projected.stderr)
            self.assertEqual(json.loads((root / "projected.json").read_text(encoding="utf-8")),
                             batch_plan_from_dispatch(dispatch))
            (root / "a.csv").write_bytes(b"event,particle_id,status\r\nsource,1,kept\r\nterminal,2,lost\r\n")
            (root / "b.csv").write_bytes(b"event,particle_id,status\r\nsource,1,kept\r\nterminal,2,kept\r\n")
            before = {name: (root / name).read_bytes() for name in ("a.csv", "b.csv")}
            merged = invoke(wire_owner, "--merge-rebase-csv", "--batch-csv", "a.csv", "0",
                "--batch-csv", "b.csv", "2", "--output", "merged.csv")
            self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
            self.assertEqual((root / "merged.csv").read_bytes(),
                b"event,particle_id,status\r\nsource,1,kept\r\nterminal,2,lost\r\nsource,3,kept\r\nterminal,4,kept\r\n")
            counted = invoke(wire_owner, "--count-csv", "merged.csv", "--event", "terminal",
                "--status", "lost", "--output", "count.json")
            self.assertEqual(counted.returncode, 0, counted.stdout + counted.stderr)
            self.assertEqual(json.loads((root / "count.json").read_text(encoding="utf-8")), {"rows": 1})
            for i in (1, 2):
                (root / f"summary{i}.json").write_text(json.dumps(dict(solver="SIMION", mode="finite",
                    operating_point="same", parent_resolved_design_sha256="A", particles=2,
                    census_plane_crossings=1, hits=i-1)), encoding="utf-8")
            summary_args = ["--merge-summaries", "--batch-plan", "plan.json", "--batch-summary", "summary1.json",
                            "--batch-summary", "summary2.json", "--output", "summary.json"]
            combined = invoke(wire_owner, *summary_args)
            self.assertEqual(combined.returncode, 0, combined.stdout + combined.stderr)
            summary = json.loads((root / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual((summary["particles"], summary["hits"], summary["transmission"]), (4, 1, .5))
            invalid = invoke(plan_owner, "--particle-count", "2", "--batch-count", "3", "--output", "invalid.json")
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("batch count must be between", invalid.stderr)
            self.assertFalse((root / "invalid.json").exists())
            document = json.loads((root / "summary2.json").read_text(encoding="utf-8"))
            document["particles"] = 1
            (root / "summary2.json").write_text(json.dumps(document), encoding="utf-8")
            summary_args[-1] = "partial.json"
            invalid = invoke(wire_owner, *summary_args)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn("do not cover the planned particle population", invalid.stderr)
            self.assertFalse((root / "partial.json").exists())
            retired = invoke("msplatform.backends.simion.particle_batching", "--particle-count", "4",
                "--batch-count", "2", "--output", "retired.json")
            self.assertNotEqual(retired.returncode, 0)
            self.assertIn("No module named", retired.stderr)
            self.assertEqual({name: (root / name).read_bytes() for name in before}, before)

    def test_balanced_complete_plan(self) -> None:
        plan = plan_single_wave_batches(5000, 5)
        self.assertEqual(plan["dispatch"], "single_wave_parallel")
        self.assertEqual(plan["batches"][0], {
            "index": 1, "count": 1000, "particle_id_min": 1,
            "particle_id_max": 1000, "simion_particle_id_offset": 0,
        })
        self.assertEqual(plan["batches"][-1]["particle_id_max"], 5000)

    def test_remainder_stays_in_one_wave(self) -> None:
        plan = plan_single_wave_batches(1000, 3)
        self.assertEqual([item["count"] for item in plan["batches"]], [334, 333, 333])
        self.assertEqual([item["particle_id_min"] for item in plan["batches"]], [1, 335, 668])

    def test_rejects_invalid_plan(self) -> None:
        for particle_count, batch_count in ((0, 1), (1000, 0), (2, 3)):
            with self.assertRaises(ValueError):
                plan_single_wave_batches(particle_count, batch_count)

    def test_projects_unequal_initial_observation_partition_without_rebalancing(self) -> None:
        batches = [
            {"index": 1, "count": 500, "particle_id_min": 1,
             "particle_id_max": 500, "simion_particle_id_offset": 0},
            {"index": 2, "count": 1500, "particle_id_min": 501,
             "particle_id_max": 2000, "simion_particle_id_offset": 500},
            {"index": 3, "count": 1500, "particle_id_min": 2001,
             "particle_id_max": 3500, "simion_particle_id_offset": 2000},
            {"index": 4, "count": 1500, "particle_id_min": 3501,
             "particle_id_max": 5000, "simion_particle_id_offset": 3500},
        ]
        plan = batch_plan_from_dispatch({
            "role": "simion_repository_dispatch_plan", "particle_count": 5000,
            "waves": [{"coverage": "complete_population", "batches": batches}],
        })
        self.assertEqual([item["count"] for item in plan["batches"]], [500, 1500, 1500, 1500])

    def test_merge_selects_id_by_name_and_preserves_original_column_and_row_order(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second, output = root / "a.csv", root / "b.csv", root / "out.csv"
            first.write_text("event,particle_id,time_us\nsource,1,0\nterminal,1,2\n", encoding="utf-8")
            second.write_text("event,particle_id,time_us\nsource,1,3\nterminal,1,5\n", encoding="utf-8")
            merge_rebased_particle_csvs([(first, 0), (second, 7)], output)
            self.assertEqual(output.read_text(encoding="utf-8").splitlines(), [
                "event,particle_id,time_us", "source,1,0", "terminal,1,2",
                "source,8,3", "terminal,8,5",
            ])

    def test_merge_rejects_missing_or_ambiguous_particle_id_column(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for header in ("event,id", "particle_id,event,particle_id"):
                with self.subTest(header=header):
                    source = root / "source.csv"
                    source.write_text(header + "\n", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "exactly one particle_id"):
                        merge_rebased_particle_csvs([(source, 0)], root / "output.csv")

    def test_python_merges_rebased_data_and_summaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second, output = root / "first.csv", root / "second.csv", root / "out.csv"
            first.write_text("particle_id,event\n1,source\n2,source\n", encoding="utf-8")
            second.write_text("particle_id,event\n1,source\n2,source\n", encoding="utf-8")
            merge_rebased_particle_csvs([(first, 0), (second, 2)], output)
            self.assertEqual(output.read_text(encoding="utf-8").splitlines()[-1], "4,source")
            plan = plan_single_wave_batches(4, 2)
            summaries = []
            for index in (1, 2):
                path = root / f"summary{index}.json"
                path.write_text(json.dumps({"solver":"SIMION","mode":"m","operating_point":"p","parent_resolved_design_sha256":"A","particles":2,"census_plane_crossings":2,"hits":2,"transmission":1.0}), encoding="utf-8")
                summaries.append(path)
            merged = root / "summary.json"
            merge_simion_summaries(summaries, plan, merged)
            self.assertEqual(json.loads(merged.read_text(encoding="utf-8"))["particles"], 4)
