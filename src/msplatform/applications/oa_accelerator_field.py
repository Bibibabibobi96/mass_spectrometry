"""Read explicit sampled fields and publish the transverse reference diagnostics."""
from __future__ import annotations
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from msplatform.analysis.oa_accelerator_field import METRICS, analyze
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.results.oa_transverse_field import CURVE_FILENAME, REPORT_FILENAME, write_transverse_curve


def analyze_transverse_field(input_path: Path, baseline_path: Path, *, output_dir: Path) -> dict:
    """Use the baseline's source width; this is a closed-shield reference only."""
    input_path, baseline_path, output_dir = Path(input_path), Path(baseline_path), Path(output_dir)
    outputs = [output_dir / name for name in (
        CURVE_FILENAME, REPORT_FILENAME,
        "transverse_field_uniformity.png")]
    records = [file_record(path, 'required_evidence') for path in (input_path, baseline_path)]
    with guarded_input_records(records, output_paths=outputs) as verify_inputs:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8-sig"))
        verify_inputs()
        formal_half_width = float(baseline["particle_source"]["size_y_mm"]) / 2.0
        samples = pd.read_csv(input_path)
        verify_inputs()
        envelope, report = analyze(samples, formal_half_width)
        output_dir.mkdir(parents=True, exist_ok=True)
        verify_inputs()
        report.update(schema_version=2, curve_product=write_transverse_curve(output_dir, envelope),
                      inputs={"samples": records[0], "baseline": records[1]})
        figure, axes = plt.subplots(3, 1, figsize=(7.2, 8.5), sharex=True)
        for axis, metric in zip(axes, METRICS):
            axis.semilogy(envelope["abs_y_mm"], np.maximum(envelope[metric], 1e-16), "o-")
            axis.axhline(max(report["thresholds"][metric], 1e-16), color="tab:red", linestyle="--")
            axis.axvline(formal_half_width, color="tab:gray", linestyle=":")
            axis.set_ylabel(metric.replace("_relative_rms", ""))
            axis.grid(True, alpha=0.25)
        axes[-1].set_xlabel("Absolute transverse offset |y| [mm]")
        figure.suptitle("oaTOF accelerator transverse field uniformity reference")
        figure.tight_layout()
        try:
            figure.savefig(outputs[2], dpi=220)
        finally:
            plt.close(figure)
        verify_inputs()
        write_json_atomic(outputs[1], report)
        return report
