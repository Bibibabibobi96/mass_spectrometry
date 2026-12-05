# Two exact lint-only removals after applied CSV export split

Apply only in the dirty independent 07141 candidate after carrier 29d7822f. Raw diff starts first diff --git; 1331B SHA256 0de24446814a6b33197d38bd830978e4cc6efa9d8aae9a7be517de2f02679711. Deletes two now-unused imports, no different behavior. Exact post-split document preimages in full index, current locked Ruff 0.15.22 F401/F821 passes for the two files. No tests dropped, no blanket lint suppression.

diff --git a/src/msplatform/results/export.py b/src/msplatform/results/export.py
index 4478328eb72da219f192663f53d8f6e49d48708b..c4e2ed3ebdcbba97e72326b753dd3d6a59ea90fd 100644
--- a/src/msplatform/results/export.py
+++ b/src/msplatform/results/export.py
@@ -1,7 +1,6 @@
 """Decode selected scientific tables and stream rows to an owned CSV path."""
 from __future__ import annotations
 
-from collections.abc import Mapping
 from contextlib import contextmanager
 import csv
 import math
diff --git a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
index a60511bc57d2f40e7adc7d909fa59f753c426ed5..b03456245344a57606eaac378c87e85bd39d9e04 100644
--- a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
+++ b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
@@ -12,7 +12,7 @@ import unittest
 from unittest.mock import patch
 
 from msplatform.analysis.paired_accelerator_pulse import (
-    COMSOL_COLUMNS, FIELDS, SOURCE_COLUMNS, compare_pulse_rows,
+    COMSOL_COLUMNS, FIELDS, compare_pulse_rows,
 )
 from msplatform.applications.paired_accelerator_pulse import compare_paired_accelerator_pulse
 from msplatform.io.paired_pulse_observation_table import COLUMNS
