"""Frozen historical selection remains read-only; retired export cannot execute."""
from importlib.util import find_spec
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from msplatform.results.single_reflection_source import select_timed_pre_pulse_states

REPO = Path(__file__).resolve().parents[3]

class HistoricalPrePulseReaderTests(unittest.TestCase):
    def test_actual_explicit_timed_collection_consumes_all_recorded_states_without_decision(self):
        path=REPO.parent/'artifacts/projects/instrument_assembly/runs/20261025_110745__sim__simion__single-reflection-flight/results/single_reflection/baseline/collection.json'
        if not path.is_file():self.skipTest('optional frozen 110745 collection is not installed')
        collection=json.loads(path.read_text(encoding='utf-8-sig'))
        result=select_timed_pre_pulse_states(collection)
        actual=[row for row in collection['canonical_events'] if row['event']=='pre_pulse_state']
        self.assertEqual(len(result['selected_rows']),100)
        self.assertEqual(len(result['mother_particle_ids']),100)
        self.assertEqual(result['selected_rows'],actual)
        self.assertEqual(result['clock_epoch_id'],collection['clock_epoch_id'])
        self.assertEqual(result['selection_basis'],'all_recorded_timed_pre_pulse_states')

    @staticmethod
    def _collection_document(rows: list[dict[str, object]], pulse_time_us: float = 45.5) -> dict[str, object]:
        return {
            "schema_version": 1,
            "role": "single_reflection_complete_mother_collection",
            "phase": "full_instrument",
            "native_complete": True,
            "clock_epoch_id": "instrument-test-epoch",
            "flight": {"pulse": {"mode": "timed", "time_us": pulse_time_us}},
            "canonical_events": rows,
        }

    def test_shared_selector_preserves_decision_order_births_and_state_time(self) -> None:
        collection = self._collection_document([
            dict(particle_id=7, event="source_release", instrument_time_us=42., x_mm=-69., y_mm=.1, z_mm=-65.5,
                 vx_mm_per_us=4.392, vy_mm_per_us=0., vz_mm_per_us=0., kinetic_energy_eV=9.99616396028),
            dict(particle_id=8, event="source_release", instrument_time_us=42.25, x_mm=-69., y_mm=.2, z_mm=-65.4,
                 vx_mm_per_us=4.392, vy_mm_per_us=0., vz_mm_per_us=0., kinetic_energy_eV=9.99616396028),
            dict(particle_id=7, event="pre_pulse_state", instrument_time_us=45.5, x_mm=-69., y_mm=.1, z_mm=-65.5,
                 vx_mm_per_us=4.392, vy_mm_per_us=0., vz_mm_per_us=0., kinetic_energy_eV=9.99616396028),
            dict(particle_id=8, event="pre_pulse_state", instrument_time_us=45.5, x_mm=-69., y_mm=.2, z_mm=-65.4,
                 vx_mm_per_us=4.392, vy_mm_per_us=0., vz_mm_per_us=0., kinetic_energy_eV=9.99616396028),
        ])
        decision = {
            "schema_version": 2,
            "role": "single_reflection_actual_occupancy_pulse_decision",
            "status": "success",
            "selection_uses_future_terminal_outcome": False,
            "actual_pulse_time_us": 45.5,
            "selection": {
                "status": "selected",
                "selected_time_us": 45.5,
                "execution_cohort_count": 2,
                "selected": {"eligible_ids": [8, 7]},
            },
        }
        result = select_timed_pre_pulse_states(collection, decision)
        self.assertEqual(result["selected_particle_ids"], [8, 7])
        self.assertEqual(
            [row["particle_id"] for row in result["selected_rows"]], [8, 7]
        )
        self.assertEqual(result["mother_particle_ids"], [7, 8])
        self.assertEqual(result["original_birth_times_us"], {7: 42.0, 8: 42.25})
        self.assertEqual(result["pulse_time_us"], 45.5)
        recorded=select_timed_pre_pulse_states(collection)
        self.assertEqual(recorded['selected_particle_ids'],[7,8])
        self.assertEqual(recorded['original_birth_times_us'],result['original_birth_times_us'])
        self.assertEqual(recorded['selection_basis'],'all_recorded_timed_pre_pulse_states')
        with_terminal=json.loads(json.dumps(collection))
        with_terminal['canonical_events'].append({**collection['canonical_events'][2], 'event':'lost'})
        self.assertEqual(select_timed_pre_pulse_states(with_terminal)['selected_rows'],recorded['selected_rows'])
        for bad in ('missing_states','duplicate_state','missing_birth','different_time','fake_decision'):
            with self.subTest(no_decision=bad):
                invalid=json.loads(json.dumps(collection))
                if bad=='missing_states':
                    invalid['canonical_events']=[row for row in invalid['canonical_events'] if row['event']!='pre_pulse_state']
                elif bad=='duplicate_state':
                    invalid['canonical_events'].append(invalid['canonical_events'][2].copy())
                elif bad=='missing_birth':
                    invalid['canonical_events'].pop(0)
                elif bad=='different_time':
                    invalid['canonical_events'][2]['instrument_time_us']+=1
                with self.assertRaises(ValueError):
                    select_timed_pre_pulse_states(invalid,{} if bad=='fake_decision' else None)
        for name, change in {
            "old_schema": lambda document: document.update(schema_version=1),
            "wrong_execution_count": lambda document: document["selection"].update(execution_cohort_count=100),
            "missing_execution_count": lambda document: document["selection"].pop("execution_cohort_count"),
        }.items():
            with self.subTest(name=name):
                invalid = json.loads(json.dumps(decision))
                change(invalid)
                with self.assertRaises(ValueError):
                    select_timed_pre_pulse_states(collection, invalid)

    def test_retired_writer_and_module_command_cannot_start(self):
        module = "msplatform.adapters.comsol.prepulse_replay"
        self.assertIsNone(find_spec(module))
        with TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-m", module, "--help"], cwd=directory,
                capture_output=True, text=True, timeout=30,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"No module named {module}", result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])
