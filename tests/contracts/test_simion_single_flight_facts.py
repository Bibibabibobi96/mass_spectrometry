"""Use the native stdout decoder and actual canonical census, not a second solver."""
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.simion.tracing_collection import read_native_events, read_native_evidence
from msplatform.io.manifest_records import verify_record
from msplatform.io.simion_single_flight_facts import FORMAT, ROLE, read_single_flight_facts, write_single_flight_facts
from msplatform.results.flight_census import canonical_census


PIDS = [9007199254740993, 7]
STATE = "x_mm=-0 y_mm=1e-300 z_mm=0 vx_mm_per_us=-0 vy_mm_per_us=0 vz_mm_per_us=0"


class SimionSingleFlightFactsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def stdout_collection(self, *, timed):
        log = self.root / "actual-wire.log"
        lines = []
        for ion, pid in enumerate(PIDS, 1):
            lines.extend((
                f"TRACE: source_release ion={ion} particle_id={pid} instrument_time_us=1 {STATE}",
                f"TRACE: accelerator_axis_forward ion={ion} particle_id={pid} instrument_time_us=2 {STATE} "
                "step_start_instrument_time_us=1.5 step_end_instrument_time_us=2.5 step_start_x_mm=-1 step_end_x_mm=1",
                f"TRACE: native_shared_time ion={ion} particle_id={pid} instance=4 "
                f"instrument_time_us=2.0000000000000004 {STATE} candidate_time_us=2 kinetic_energy_eV=0",
                f"TRACE: handoff_terminal_raw ion={ion} instance=4 instrument_time_us=4 {STATE}",
                f"TRACE: detector_crossing ion={ion} t=3 x=-0 y=1e-300 z=0",
            ))
            if timed:
                lines.append(f"TRACE: handoff_pulse_on ion={ion} instrument_time_us=2.5 {STATE}")
        log.write_text("\n".join(lines)+"\nstatus,Fly completed. 2 splats\n", encoding="utf-8")
        evidence = read_native_events([log], 100., PIDS)
        terms, _, pulse, shared = read_native_evidence(log, dict.fromkeys(PIDS, {}),
            {"pulse":{"mode":"timed" if timed else "held_off"}, "observation_times_us":[2.]})
        census = canonical_census(evidence, PIDS, pulse_time_us=2.5 if timed else None)
        return dict(canonical_events=evidence["rows"], native_terminals=[terms[pid] for pid in PIDS],
            native_shared_states=shared, native_pulse_states=pulse, census=census)

    def test_exact_parquet_preserves_domain_shapes_and_observation_clocks(self):
        for timed in (False, True):
            with self.subTest(timed=timed):
                expected = self.stdout_collection(timed=timed)
                path = self.root / f"{timed}.parquet"
                compact, record = write_single_flight_facts(path, expected, PIDS)
                verify_record(ROLE, record)
                self.assertEqual(compact[ROLE], dict(format=FORMAT,bytes=record["bytes"],sha256=record["sha256"]))
                self.assertEqual(compact["census"], expected["census"])
                self.assertEqual(set(compact), {ROLE,"census"})
                decoded = read_single_flight_facts(path, PIDS)
                for role, rows in decoded.items():
                    self.assertEqual(rows, expected[role])
                    for actual, original in zip(rows, expected[role], strict=True):
                        for key, value in original.items():
                            if type(value) is float:
                                self.assertEqual(actual[key].hex(), value.hex(), key)
                crossing = next(r for r in decoded["canonical_events"] if r["event"]=="detector_crossing")
                checkpoint = next(r for r in decoded["canonical_events"] if r["event"]=="accelerator_axis_forward")
                self.assertEqual(crossing["instrument_time_us"],4.)
                self.assertNotIn("solver_local_elapsed_us", crossing)
                self.assertEqual(crossing["vx_mm_per_us"],"")
                self.assertNotIn("step_start_x_mm", crossing)
                self.assertEqual(checkpoint["step_start_x_mm"],-1.)
                self.assertEqual(crossing["pulse_effective_elapsed_us"], 1.5 if timed else "")
                self.assertEqual([r["particle_id"] for r in decoded["native_terminals"]],PIDS)
                self.assertEqual(len(decoded["native_pulse_states"]), 2 if timed else 0)
                self.assertTrue(all(r["candidate_time_us"] != r["instrument_time_us"]
                                    for r in decoded["native_shared_states"]))
                self.assertEqual([r["terminal_event"] for r in compact["census"]["terminal_taxonomy"]["particle_outcomes"]],
                                 ["detector_crossing"]*2)

    def test_shape_and_order_refuse_absence_wrong_fields_and_partial_brackets(self):
        expected = self.stdout_collection(timed=False)
        path = self.root / "malformed.parquet"
        with self.assertRaisesRegex(ValueError,"four explicit"):
            write_single_flight_facts(path,{k:v for k,v in expected.items() if k != "native_pulse_states"},PIDS)
        with self.assertRaisesRegex(ValueError,"terminal order"):
            write_single_flight_facts(path,dict(expected,native_terminals=expected["native_terminals"][::-1]),PIDS)
        with self.assertRaisesRegex(ValueError,"duplicate"):
            write_single_flight_facts(path,dict(expected, native_shared_states=expected["native_shared_states"]*2),PIDS)
        event = next(r for r in expected["canonical_events"] if r["event"]=="accelerator_axis_forward")
        del event["step_end_x_mm"]
        with self.assertRaisesRegex(ValueError,"fields differ"):
            write_single_flight_facts(path,expected,PIDS)
        self.assertFalse(path.exists())
