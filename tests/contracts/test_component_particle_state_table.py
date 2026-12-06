"""Round-trip fixed current cross-component states, not fabricated solver evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.io.component_particle_state_table import read_component_particle_states, write_component_particle_states


class ComponentParticleStateTableTests(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / "test_support/historical_snapshot_source.json"
        self.rows = json.loads(fixture.read_text(encoding="utf-8"))["states"]
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_exact_order_identity_nullable_values_and_empty_cohort(self):
        expected = [dict(row) for row in reversed(self.rows)]
        expected[0]["position_x_mm"] = -0.0
        path = self.root / "states.parquet"
        write_component_particle_states(path, expected)
        states = read_component_particle_states(path)
        self.assertEqual(states, expected)
        self.assertEqual(states[0]["position_x_mm"].hex(), "-0x0.0p+0")
        empty = self.root / "empty.parquet"
        write_component_particle_states(empty, [])
        self.assertEqual(read_component_particle_states(empty), [])

    def test_duplicate_bad_lineage_and_wrong_physical_schema_fail(self):
        target = self.root / "bad.parquet"
        with self.assertRaisesRegex(ValueError, "duplicate particle_id"):
            write_component_particle_states(target, [self.rows[0], self.rows[0]])
        with self.assertRaises(ValueError):
            write_component_particle_states(target, [dict(self.rows[0], parent_particle_id=1234)])
        self.assertFalse(target.exists())
        import pyarrow as pa
        import pyarrow.parquet as pq
        pq.write_table(pa.Table.from_pylist(self.rows), target)
        with self.assertRaisesRegex(ValueError, "schema differs"):
            read_component_particle_states(target)
