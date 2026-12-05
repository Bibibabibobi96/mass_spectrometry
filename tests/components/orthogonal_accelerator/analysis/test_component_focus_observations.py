"""Focus observation table preserves actual rows without promoting native wire."""
from __future__ import annotations

import csv
import json
import os
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import pyarrow.parquet as pq

from msplatform.applications import oa_focus_results as app
from msplatform.adapters.simion.oa_focus_events import read_observation_wire
from msplatform.io.file_identity import file_sha256
from tests.components.orthogonal_accelerator.analysis import test_component_focus_analysis as shared


class FocusObservationProductTests(unittest.TestCase):
    def setUp(self):
        self.fixture = shared.ComponentFocusAnalysisTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.wire = self.fixture.write_events()
        self.target = self.fixture.root / "focus_observations.parquet"
        self.profile = shared._geometry_profile()

    @contextmanager
    def _identity(self, path):
        # Linux exercises real native wire bytes, format and science, not Windows file exclusion.
        yield SimpleNamespace(bytes_count=path.stat().st_size, sha256=file_sha256(path))

    def test_published_observations_preserve_native_order_nulls_and_analysis(self):
        baseline = app.analyze(self.wire, self.fixture.receipt, self.fixture.campaign,
                               geometry_profile=self.profile)
        guard = (nullcontext() if os.name == "nt" else
                 patch.object(app, "guarded_file_identity", self._identity))
        with guard:
            actual = app.analyze(self.wire, self.fixture.receipt, self.fixture.campaign,
                                 geometry_profile=self.profile, observations_path=self.target)
        product = actual.pop("observation_product")
        self.assertEqual(actual, baseline)
        self.assertEqual(product["sha256"], file_sha256(self.target))
        self.assertEqual(product["path"], self.target.name)
        table = pq.ParquetFile(self.target).read()
        metadata = json.loads(table.schema.metadata[b"msplatform"])
        self.assertEqual(metadata["native_wire"], {"bytes": self.wire.stat().st_size,
                                                   "sha256": file_sha256(self.wire).lower()})
        self.assertEqual((metadata["velocity_unit"], metadata["time_unit"]), ("mm/us", "us"))
        self.assertEqual(str(table.schema.field("particle_id").type), "int64")
        with self.wire.open(newline="") as stream:
            reference = list(csv.DictReader(stream))
        self.assertEqual(product["rows"], len(reference))
        for row, expected in zip(table.to_pylist(), reference, strict=True):
            self.assertEqual((row.pop("event_kind"), row.pop("particle_id")),
                             (expected["kind"], int(expected["ion"])))
            self.assertEqual(row, {k: (float(expected[k]) if expected[k] else None) for k in row})
        self.assertFalse(any(self.fixture.root.glob("*.partial")))

    def test_wire_digest_or_duplicate_event_prevents_output(self):
        source_record = dict(path=str(self.wire.resolve()), bytes=self.wire.stat().st_size,
                             sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "differs from bound file record"):
            read_observation_wire(self.wire, expected_record=source_record)
        text = self.wire.read_text(encoding="utf-8")
        self.wire.write_text(text + text.splitlines()[1] + "\n", encoding="utf-8")
        guard = (nullcontext() if os.name == "nt" else
                 patch.object(app, "guarded_file_identity", self._identity))
        with guard, self.assertRaisesRegex(ValueError, "duplicate component-focus"):
            app.analyze(self.wire, self.fixture.receipt, self.fixture.campaign,
                        geometry_profile=self.profile, observations_path=self.target)
        self.assertFalse(self.target.exists())
