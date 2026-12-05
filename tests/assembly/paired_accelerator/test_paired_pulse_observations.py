"""Typed pulse observation codec and actual comparison; no native solver."""
import math
import json
from pathlib import Path
import tempfile
import unittest
import pyarrow as pa
from msplatform.adapters.simion.paired_pulse import (
    _group_replay_particle_events, _iter_replay_event_fields, _saved_default_replay_differences,
)
from msplatform.io.paired_pulse_observation_table import (
    COLUMNS, open_observation_batches, read_observations, write_observations,
)
from tests.assembly.paired_accelerator import test_paired_accelerator_pulse_comparison as comparison_tests
from msplatform.analysis.paired_accelerator_pulse import COMSOL_COLUMNS
from msplatform.applications.paired_accelerator_pulse import compare_paired_accelerator_pulse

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
        from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire

        fixture=comparison_tests.PairedPulseComparisonTests()
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);plan,plan_document,comsol,simion=fixture.fixture(root)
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
            wire=root/"comsol_native_wire.csv"
            target=root/FILENAME
            fixture.write_csv(wire,COMSOL_COLUMNS,comsol)
            write_from_wire(wire,target,plan_document,base_dir=root)
            wire.unlink()
            inputs=(target,source,plan)
            before=tuple(path.read_bytes() for path in inputs)
            result=compare_paired_accelerator_pulse(plan,target,receipt,root/"out")
            self.assertEqual(result["availability"]["simion"]["nonfinite_state"],1)
            self.assertEqual(before,tuple(path.read_bytes() for path in inputs))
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


class SavedDefaultReplayPairingTests(unittest.TestCase):
    def test_original_cohort_and_repeated_event_order_are_preserved(self):
        rows=[dict(particle_id=41,event='cross',x=1),dict(particle_id=7,event='birth',x=2),
              dict(particle_id=41,event='cross',x=3)]
        grouped=_group_replay_particle_events(iter(rows),[41,7])
        self.assertEqual(list(grouped),[41,7])
        self.assertEqual(grouped[41],[rows[0],rows[2]])
        self.assertIs(grouped[41][0],rows[0])

    def test_existing_csv_id_adapter_does_not_rewrite_records(self):
        row=dict(particle_id='41',event='birth')
        self.assertEqual(_group_replay_particle_events([row],[41],key=lambda r:int(r['particle_id'])),{41:[row]})
        self.assertEqual(row['particle_id'],'41')

    def test_unknown_id_is_not_silently_filtered(self):
        with self.assertRaises(KeyError):
            _group_replay_particle_events([dict(particle_id=7)],[41])

    def test_empty_events_have_no_invented_rows_or_acceptance(self):
        groups=_group_replay_particle_events([],[41,7])
        self.assertEqual(groups,{41:[],7:[]})
        self.assertEqual(list(_iter_replay_event_fields(groups,groups,particle_ids=[41,7],fields=['event'])),[])

    def test_count_difference_precedes_original_event_and_explicit_field_order(self):
        a={41:[dict(event='birth',x=1),dict(event='stop',x=2)],7:[dict(event='birth',x=3)]}
        b={41:[dict(event='birth',x=4)],7:[dict(event='stop',x=5)]}
        self.assertEqual(list(_iter_replay_event_fields(a,b,particle_ids=[41,7],fields=['x','event'])),[
            (41,-1,'event_count',2,1),(41,0,'x',1,4),(41,0,'event','birth','birth'),
            (7,0,'x',3,5),(7,0,'event','birth','stop')])

    def test_missing_declared_field_is_not_synthesized(self):
        with self.assertRaises(KeyError):
            list(_iter_replay_event_fields({41:[{}]},{41:[{}]},particle_ids=[41],fields=['event']))

    def test_replay_differences_keep_original_values_unknown_and_count_keys(self):
        baseline=dict.fromkeys(COLUMNS, 0.)
        baseline.update(particle_id=41, native_particle_index=1, event="terminal", x_mm=123.456,
                        requested_time_us=None, solver_raw_status="raw stop", terminal_reason="unknown")
        rounded=dict(baseline, native_particle_index=2, x_mm=baseline["x_mm"]+32*math.ulp(baseline["x_mm"]))
        self.assertEqual(_saved_default_replay_differences([baseline],[rounded],[41]),[])
        drift=dict(rounded, x_mm=baseline["x_mm"]+33*math.ulp(baseline["x_mm"]),
                   solver_raw_status="changed raw stop", terminal_reason="observation_window_complete")
        self.assertEqual(_saved_default_replay_differences([baseline,baseline],[drift],[41]),[
            dict(particle_id=41,field="event_count"),
            dict(particle_id=41,event_index=0,field="x_mm",before=baseline["x_mm"],after=drift["x_mm"]),
            dict(particle_id=41,event_index=0,field="solver_raw_status",before="raw stop",after="changed raw stop"),
            dict(particle_id=41,event_index=0,field="terminal_reason",before="unknown",after="observation_window_complete"),
        ])
