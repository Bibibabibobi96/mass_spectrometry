"""Typed pulse observation codec and actual comparison; no native solver."""
import math
import json
from pathlib import Path
import tempfile
import unittest
import pyarrow as pa
from msplatform.io.paired_pulse_observation_table import (
    COLUMNS, open_observation_batches, read_observations, write_observations,
)
from tests.assembly.paired_accelerator import test_paired_accelerator_pulse_comparison as comparison_tests
from msplatform.analysis.paired_accelerator_pulse import compare_paired_accelerator_pulse, COMSOL_COLUMNS

class PairedPulseObservationTests(unittest.TestCase):
    def test_report_reader_does_not_offer_a_second_table_codec(self):
        from msplatform.results import paired_pulse_observations as reports

        for name in ("COLUMNS", "FORMAT", "observation_schema", "write_observations",
                     "read_observations", "open_observation_batches"):
            with self.subTest(name=name):
                self.assertFalse(hasattr(reports, name))
        self.assertTrue(callable(reports.read_historical_csv))
        self.assertTrue(callable(reports.open_observation_report_batches))

    def test_typed_records_feed_actual_comparison_and_reject_tamper(self):
        fixture=comparison_tests.PairedPulseComparisonTests()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,_,comsol,simion=fixture.fixture(root)
            simion[-1]["requested_time_us"]=""
            for row in simion:
                if row["event"]=="observation" and row["particle_id"]==9 and row["requested_time_us"]==52:row["x_mm"]="NaN"
            source=root/"simion.parquet";record=write_observations(source,[{key:str(row[key]) for key in COLUMNS} for row in simion])
            with open_observation_batches(record,batch_size=3) as (schema,batches):
                batches=list(batches);self.assertGreater(len(batches),1)
                self.assertEqual(pa.Table.from_batches(batches,schema=schema).num_rows,len(simion))
            rows=read_observations(record)
            self.assertTrue(any(math.isnan(row["x_mm"]) for row in rows))
            self.assertTrue(any(row["event"]=="terminal" and row["requested_time_us"] is None for row in rows))
            receipt=root/"baseline.json";receipt.write_text(json.dumps(dict(schema_version=2,role="paired_accelerator_pulse_simion_collection",phase="baseline",native_complete=True,samples=record)))
            fixture.write_csv(root/"comsol.csv",COMSOL_COLUMNS,comsol)
            before=(root/"comsol.csv").read_bytes(),source.read_bytes(),plan.read_bytes()
            result=compare_paired_accelerator_pulse(plan,root/"comsol.csv",receipt,root/"out")
            self.assertEqual(result["availability"]["simion"]["nonfinite_state"],1)
            self.assertEqual(before,((root/"comsol.csv").read_bytes(),source.read_bytes(),plan.read_bytes()))
            source.write_bytes(source.read_bytes()+b"tampered")
            with self.assertRaises((ValueError,AssertionError,OSError)):
                read_observations(record)

    def test_native_log_collection_and_replay_uses_typed_current_source(self):
        from tests.assembly.paired_accelerator import test_paired_accelerator_pulse_runtime as runtime
        from msplatform.adapters.simion.paired_pulse import collect_simion_batches
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=runtime.fixture(root)
            work=runtime.materialize_batches(root,plan,runtime.plan_single_wave_batches(2,2),code_root=runtime.ROOT,field_pa=pa,seed_iob=seed)
            for case in work["batches"]:
                runtime.PairedPulseRuntimeTests.native_protocol_log(Path(case["stdout"]),case["expected_particle_ids"])
                case["default_replay_stdout"]=str(root/f"logs/replay.{case['index']}.log")
                runtime.PairedPulseRuntimeTests.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"])
            receipt=root/"workbench.json";receipt.write_text(json.dumps(work))
            logs={Path(case["stdout"]):Path(case["stdout"]).read_bytes() for case in work["batches"]}
            baseline=collect_simion_batches(plan,receipt,root)
            self.assertEqual(baseline["schema_version"],2)
            self.assertTrue(baseline["samples"]["path"].endswith(".parquet"))
            self.assertFalse((root/"results/simion_pulse_baseline.csv").exists())
            self.assertEqual(logs,{path:path.read_bytes() for path in logs})
            replay=collect_simion_batches(plan,receipt,root,phase="default_replay")
            self.assertTrue(replay["passed"])
            self.assertEqual(replay["schema_version"],2)
            self.assertTrue(replay["replay_samples"]["path"].endswith(".parquet"))
            from msplatform.io.manifest_records import file_record
            from msplatform.results.paired_pulse_observations import open_observation_report_batches
            for report in (root/"results/simion_pulse_baseline.json",root/"results/simion_pulse_replay_comparison.json"):
                with open_observation_report_batches(file_record(report),batch_size=3) as (_,batches):
                    self.assertGreater(sum(batch.num_rows for batch in batches),0)
            self.assertEqual(logs,{path:path.read_bytes() for path in logs})

    def test_changed_replay_fails_and_keeps_native_logs(self):
        from tests.assembly.paired_accelerator import test_paired_accelerator_pulse_runtime as runtime
        from msplatform.adapters.simion.paired_pulse import collect_simion_batches
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,pa,seed=runtime.fixture(root)
            work=runtime.materialize_batches(root,plan,runtime.plan_single_wave_batches(2,2),code_root=runtime.ROOT,field_pa=pa,seed_iob=seed)
            for case in work["batches"]:
                runtime.PairedPulseRuntimeTests.native_protocol_log(Path(case["stdout"]),case["expected_particle_ids"])
                case["default_replay_stdout"]=str(root/f"logs/replay.{case['index']}.log")
                runtime.PairedPulseRuntimeTests.native_protocol_log(Path(case["default_replay_stdout"]),case["expected_particle_ids"],changed=True)
            receipt=root/"workbench.json";receipt.write_text(json.dumps(work))
            baseline=collect_simion_batches(plan,receipt,root);original=Path(baseline["samples"]["path"]).read_bytes()
            with self.assertRaisesRegex(ValueError,"replay differs"):
                collect_simion_batches(plan,receipt,root,phase="default_replay")
            self.assertEqual(original,Path(baseline["samples"]["path"]).read_bytes())
            self.assertFalse(json.loads((root/"results/simion_pulse_replay_comparison.json").read_text())["passed"])
            self.assertTrue(all(Path(case["stdout"]).exists() and Path(case["default_replay_stdout"]).exists() for case in work["batches"]))

    def test_invalid_requested_time_and_terminal_reason_rejected_without_output(self):
        fixture=comparison_tests.PairedPulseComparisonTests()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);_,_,_,rows=fixture.fixture(root)
            for index,change in ((0,{"event":"observation","requested_time_us":""}),(-1,{"terminal_reason":"invented"})):
                bad=[{key:str(row[key]) for key in COLUMNS} for row in rows];bad[index].update(change)
                with self.assertRaises(ValueError):write_observations(root/"bad.parquet",bad)
                self.assertFalse((root/"bad.parquet").exists())
