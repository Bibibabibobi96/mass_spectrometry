"""Format and private wire contract for the SIMION projected-node mask."""
from pathlib import Path
import tempfile
import unittest

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.simion_projected_nodes import (
    COLUMNS,
    SCHEMA,
    publish_projected_nodes_wire,
    read_projected_nodes,
    write_projected_nodes_wire,
)


_HEADER = b"x_gu,y_gu,z_gu,sheet_native_id,actual_native_id,is_extra_projected_node\n"
_PAYLOAD = _HEADER + b"5,3,0,2,2,true\n0,2,4,1,3,false\n"
_ROWS = [
    dict(zip(COLUMNS, (5, 3, 0, 2, 2, True), strict=True)),
    dict(zip(COLUMNS, (0, 2, 4, 1, 3, False), strict=True)),
]


class SimionProjectedNodesIoTests(unittest.TestCase):
    def test_native_wire_to_formal_parquet_round_trip_is_exact_and_ordered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wire, typed, recovered = (root / name for name in ("native.csv", "mask.parquet", "recovered.csv"))
            wire.write_bytes(_PAYLOAD)
            publish_projected_nodes_wire(wire, typed)
            self.assertTrue(pq.read_schema(typed).equals(SCHEMA, check_metadata=True))
            self.assertEqual(list(read_projected_nodes(typed)), _ROWS)
            write_projected_nodes_wire(recovered, read_projected_nodes(typed))
            self.assertEqual(recovered.read_bytes(), _PAYLOAD)
            for write_again in (lambda: publish_projected_nodes_wire(wire, typed),
                                lambda: write_projected_nodes_wire(recovered, _ROWS)):
                with self.assertRaises(FileExistsError):
                    write_again()
            self.assertEqual(set(root.iterdir()), {wire, typed, recovered})

    def test_malformed_native_wires_never_publish_or_leave_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wire, typed = root / "native.csv", root / "mask.parquet"
            for bad in (
                b"wrong\n", _HEADER, _HEADER + b"1,2,3,0,1,true\n", _HEADER + b"1,2,3,1,1,True\n",
                _HEADER + b"1,2,NaN,1,1,false\n", _HEADER + b"1,2,,1,1,false\n",
                _HEADER + b"1,2,3,9223372036854775808,1,true\n",
                _PAYLOAD + b"5,3,0,9,9,false\n",
                _PAYLOAD.replace(b"\n", b"\r\n"), _HEADER + b"1,2,3,1,1,true\r\n",
            ):
                with self.subTest(bad=bad):
                    wire.write_bytes(bad)
                    with self.assertRaises(ValueError):
                        publish_projected_nodes_wire(wire, typed)
                    self.assertEqual(list(root.iterdir()), [wire])

    def test_current_reader_rejects_csv_and_wrong_schema_or_duplicate_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            legacy, other, duplicate = (root / name for name in ("legacy.csv", "other.parquet", "duplicate.parquet"))
            legacy.write_bytes(_PAYLOAD)
            pq.write_table(pa.Table.from_pylist(_ROWS, schema=SCHEMA.remove_metadata()), other)
            pq.write_table(pa.Table.from_pylist([*_ROWS, _ROWS[0]], schema=SCHEMA), duplicate)
            for path, error in ((legacy, pa.ArrowInvalid), (other, ValueError), (duplicate, ValueError)):
                with self.subTest(path=path):
                    with self.assertRaises(error):
                        list(read_projected_nodes(path))

    def test_private_export_refuses_wrong_types_without_creating_wire(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wire = root / "recovered.csv"
            for bad in (dict(_ROWS[0], x_gu=True), dict(_ROWS[0], x_gu=-1),
                        dict(_ROWS[0], actual_native_id=float("inf")), dict(_ROWS[0], is_extra_projected_node=1)):
                with self.subTest(bad=bad):
                    with self.assertRaises(ValueError):
                        write_projected_nodes_wire(wire, [_ROWS[1], bad])
                    self.assertEqual(list(root.iterdir()), [])
