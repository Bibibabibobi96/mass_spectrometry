# Retire two obsolete CSV output paths without changing current readers

Base d8e0f883aaa05115d5161292e0132ef3b07a0af1. Source-only Git patch begins with the first diff and ends at EOF including LF; raw SHA-256 `e52425bfeaa3ba015dfc1bd777d9a5988a7f0645f3ae495980dc38b4e3014ce9`. Verify exact preimages/no overlapping InstalledCore hunks; do not merge this artifact branch.

The legacy terminal-plane module had an executable parallel CSV writer with no repository command consumer; it now declines standalone execution, while the actual pure analyzer and dual-cone application binding are unchanged. The RF response CSV writer was used only by the installed test fixture; that fixture now verifies the same three points through the existing canonical SIMION Parquet writer and reader, and checks no CSV output. Legacy read, frozen history, and native vendor exchange are untouched. Production -42 lines and tests +10, no new files, no new serialization. Four terminal tests passed; built/installed ordinary wheel out of tree, public typed RF row roundtrip equal and retired writer rejected. Does not close RF paired source CSV input, full InstalledCore, second-wheel or native validation. No Repository execution.

diff --git a/src/msplatform/analysis/mass_response.py b/src/msplatform/analysis/mass_response.py
index d9021af..e6c0281 100644
--- a/src/msplatform/analysis/mass_response.py
+++ b/src/msplatform/analysis/mass_response.py
@@ -156,14 +156,6 @@ def evaluate_functional_contrast(
     }
 
 
-def write_response(path: Path, response: list[dict[str, Any]]) -> None:
-    """Write the complete grouped response as CSV."""
-    with path.open("w", newline="", encoding="utf-8") as stream:
-        writer = csv.DictWriter(stream, fieldnames=list(response[0]))
-        writer.writeheader()
-        writer.writerows(response)
-
-
 def export_response_figure(
     path: Path,
     response: list[dict[str, Any]],
diff --git a/src/msplatform/analysis/terminal_plane.py b/src/msplatform/analysis/terminal_plane.py
index e80faca..17992a5 100644
--- a/src/msplatform/analysis/terminal_plane.py
+++ b/src/msplatform/analysis/terminal_plane.py
@@ -2,9 +2,7 @@
 
 from __future__ import annotations
 
-import argparse
 import csv
-import json
 import math
 from collections import Counter
 from pathlib import Path
@@ -94,36 +92,5 @@ def analyze_terminal_plane(
     }, transmitted)
 
 
-def main() -> int:
-    parser = argparse.ArgumentParser(description=__doc__)
-    parser.add_argument("--final-state", required=True, type=Path)
-    parser.add_argument("--source-count", required=True, type=int)
-    parser.add_argument("--pass-code", required=True, type=int)
-    parser.add_argument("--axis-center-x-mm", required=True, type=float)
-    parser.add_argument("--axis-center-y-mm", required=True, type=float)
-    parser.add_argument("--output", required=True, type=Path)
-    parser.add_argument("--transmitted-output", required=True, type=Path)
-    args = parser.parse_args()
-    metrics, transmitted = analyze_terminal_plane(
-        args.final_state,
-        source_count=args.source_count,
-        pass_code=args.pass_code,
-        axis_center_x_mm=args.axis_center_x_mm,
-        axis_center_y_mm=args.axis_center_y_mm,
-    )
-    args.output.parent.mkdir(parents=True, exist_ok=True)
-    args.output.write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
-    args.transmitted_output.parent.mkdir(parents=True, exist_ok=True)
-    with args.transmitted_output.open("w", encoding="utf-8", newline="") as stream:
-        writer = csv.DictWriter(stream, fieldnames=sorted(REQUIRED_COLUMNS), lineterminator="\n")
-        writer.writeheader()
-        writer.writerows(transmitted)
-    print(
-        "SIMION_TERMINAL_PLANE_ANALYSIS=PASS "
-        f"TRANSMISSION={metrics['transmission_fraction']:.9g}"
-    )
-    return 0
-
-
 if __name__ == "__main__":
-    raise SystemExit(main())
+    raise SystemExit("The standalone terminal-plane CSV exporter has retired.")
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
index c9108de..6e8a5bb 100644
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -4380,8 +4380,12 @@ assert [row['transmission_fraction'] for row in scan_response]==[0.,1.,0.]
 scan_analysis=response_analysis.prepare_response_analysis(scan_response)
 assert scan_analysis['status']=='computed' and scan_analysis['observed_half_maximum_band_Th']==[100.,100.]
 assert scan_analysis['interpolated_main_peak_fwhm_Th']==4. and scan_analysis['resolution_claim_allowed'] is False
-response_analysis.write_response(mass_scan_root/'response.csv',scan_response)
-assert len(list(csv.DictReader((mass_scan_root/'response.csv').open(encoding='utf-8'))))==3
+from msplatform.results import rf_mass_filter_response as response_product
+assert pathlib.Path(response_product.__file__).resolve().is_relative_to(pathlib.Path(sysconfig.get_path('purelib')).resolve())
+response_table=mass_scan_root/response_product.FILENAMES['SIMION']
+response_ref=response_product.write_response_samples(response_table,scan_response,solver='SIMION')
+assert response_ref['row_count']==3 and response_product.read_response_samples(response_table,solver='SIMION')==scan_response
+assert not hasattr(response_analysis,'write_response') and not (mass_scan_root/'response.csv').exists()
 try:response_analysis.aggregate_response({1:100.},{2:'transmitted'})
 except ValueError as error:assert 'IDs differ' in str(error)
 else:raise AssertionError('mass response accepted mismatched particle identities')
diff --git a/tests/simion/test_analyze_terminal_plane.py b/tests/simion/test_analyze_terminal_plane.py
index 0aa59b8..f58174e 100644
--- a/tests/simion/test_analyze_terminal_plane.py
+++ b/tests/simion/test_analyze_terminal_plane.py
@@ -1,5 +1,6 @@
 from __future__ import annotations
 
+import runpy
 import tempfile
 import unittest
 from pathlib import Path
@@ -42,6 +43,10 @@ class TerminalPlaneAnalysisTests(unittest.TestCase):
         self.assertEqual(metrics["transmission_fraction"], 0.0)
         self.assertIsNone(metrics["transmitted_spatial_distribution"])
 
+    def test_retired_csv_entry_refuses_execution(self) -> None:
+        with self.assertRaisesRegex(SystemExit, "standalone terminal-plane CSV exporter has retired"):
+            runpy.run_path(analyze_terminal_plane.__code__.co_filename, run_name="__main__")
+
     def test_incomplete_census_fails_closed(self) -> None:
         with tempfile.TemporaryDirectory() as directory:
             path = Path(directory) / "final.csv"
