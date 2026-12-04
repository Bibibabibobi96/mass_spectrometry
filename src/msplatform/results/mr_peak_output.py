"""Write recorded detector-peak tables and figures without recomputing metrics."""
import json
import math
from contextlib import contextmanager
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object
from pathlib import Path
from typing import Any



_SAMPLES = ("particle_id", "detector_instrument_time_us", "common_pulse_time_us", "tof_from_common_pulse_us", "handoff_instrument_time_us")
_SPECTRUM = ("tof_from_common_pulse_us", "probability_density_per_us", "peak_normalized_density")
_UNITS = {"samples": {name: "1" if name == "particle_id" else "us" for name in _SAMPLES},
          "spectrum": dict(zip(_SPECTRUM, ("us", "1/us", "1"), strict=True))}
_FILENAMES = {name: "detector_peak_"+name+".parquet" for name in ("samples", "spectrum")}


def _schema(table_name):
    names = _SAMPLES if table_name == "samples" else _SPECTRUM
    metadata = dict(schema_version=1, kind="mr_detector_peak_"+table_name, units=_UNITS[table_name])
    return pa.schema([pa.field(name, pa.int64() if name == "particle_id" else pa.float64(), nullable=False)
                      for name in names], metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode("utf-8")})


def _write_table(output, table_name, rows):
    table = pa.Table.from_pylist(rows, schema=_schema(table_name))
    path = output / _FILENAMES[table_name]
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(path.name)), schema_version=1,
                kind="mr_detector_peak_"+table_name, status="complete", rows=table.num_rows)


@contextmanager
def open_detector_peak_table(reference, table_name, *, batch_size=4096):
    """Guard the report, original sources and exact typed table before yielding batches."""
    if table_name not in _FILENAMES:
        raise ValueError("unknown detector peak table")
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("detector peak batch_size must be positive")
    report_record = validate_file_record(reference, "detector peak report")
    report_path = Path(report_record["path"]).resolve(strict=True)
    if report_path.name != "detector_peak.metadata.json":
        raise ValueError("detector peak requires its metadata report")
    with guarded_input_records([report_record]):
        report = load_json_object(report_path)
        if type(report.get("schema_version")) is not int or report["schema_version"] != 1 or report.get("role") != "mrtof_measured_detector_peak_figure":
            raise ValueError("invalid detector peak report")
        declared = report.get("tables")
        if not isinstance(declared, dict) or set(declared) != set(_FILENAMES):
            raise ValueError("detector peak table inventory differs")
        peak = report.get("peak_analysis")
        counts = report.get("counts")
        if (not isinstance(peak, dict) or not isinstance(counts, dict)
                or not isinstance(declared["samples"], dict)
                or any(type(counts.get(name)) is not int or counts[name] < 0
                       for name in ("detected", "mother_source", "downstream_released"))
                or not counts["detected"] <= counts["downstream_released"] <= counts["mother_source"]):
            raise ValueError("invalid detector peak cohort metadata")
        if (declared["spectrum"] is None) != (peak.get("status") != "evaluated"):
            raise ValueError("detector peak spectrum declaration differs from availability")
        table_records = []
        for name, value in declared.items():
            if value is None:
                continue
            if (not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1
                    or value.get("kind") != "mr_detector_peak_"+name or value.get("status") != "complete"
                    or value.get("path") != _FILENAMES[name] or type(value.get("rows")) is not int or value["rows"] < 0):
                raise ValueError("invalid detector peak table reference")
            table_record = validate_file_record(value, "detector peak table")
            table_path = report_path.parent / value["path"]
            if table_path.is_symlink() or table_path.resolve(strict=True) != table_path:
                raise ValueError("detector peak table escapes its publication")
            table_records.append(dict(table_record, path=str(table_path)))
        selected = declared[table_name]
        if selected is None:
            raise ValueError("detector peak spectrum is unavailable")
        path = report_path.parent / selected["path"]
        inputs = report.get("inputs", {})
        if not isinstance(inputs, dict):
            raise ValueError("invalid detector peak source references")
        producer = report.get("producer")
        if producer is not None:
            if not isinstance(producer, dict):
                raise ValueError("invalid detector peak producer provenance")
            validate_file_record({"exists": True, **producer}, "detector peak producer provenance")
        with guarded_input_records([*table_records, *inputs.values()]), pq.ParquetFile(path) as parquet:
            if not parquet.schema_arrow.equals(_schema(table_name), check_metadata=True) or parquet.metadata.num_rows != selected["rows"]:
                raise ValueError("detector peak schema, units or row count differs")
            pulse = report["peak_analysis"]["common_time_reference"]["resolved_pulse_start_us"]
            if isinstance(pulse, bool) or not isinstance(pulse, (int, float)) or not math.isfinite(pulse):
                raise ValueError("detector peak common pulse must be finite")
            expected_ids = peak.get("detected_particle_ids")
            if table_name == "samples" and (not isinstance(expected_ids, list)
                    or len(expected_ids) != selected["rows"] or counts["detected"] != selected["rows"]):
                raise ValueError("detector peak cohort differs from its report")
            seen, previous_particle = 0, 0
            previous_time, max_normalized, max_density = None, 0., 0.
            for batch in parquet.iter_batches(batch_size=batch_size):
                for row in batch.to_pylist():
                    if any(value is None or isinstance(value, float) and not math.isfinite(value) for value in row.values()):
                        raise ValueError("detector peak has null or nonfinite observations")
                    tof = row["tof_from_common_pulse_us"]
                    if table_name == "samples":
                        if tof <= 0:
                            raise ValueError("detector peak TOF must follow the common pulse")
                        particle = row["particle_id"]
                        if (seen == selected["rows"] or particle <= previous_particle or type(expected_ids[seen]) is not int
                                or particle != expected_ids[seen]):
                            raise ValueError("detector peak particle IDs differ")
                        previous_particle = particle
                        seen += 1
                        if (row["common_pulse_time_us"] != pulse
                                or tof != row["detector_instrument_time_us"] - pulse
                                or row["handoff_instrument_time_us"] > row["detector_instrument_time_us"]):
                            raise ValueError("detector peak recorded timing differs")
                    else:
                        density, normalized = row["probability_density_per_us"], row["peak_normalized_density"]
                        if (previous_time is not None and tof <= previous_time or density < 0 or not 0 <= normalized <= 1):
                            raise ValueError("detector time spectrum grid or density differs")
                        previous_time = tof
                        max_normalized = max(max_normalized, normalized)
                        max_density = max(max_density, density)
            if table_name == "samples" and seen != selected["rows"]:
                raise ValueError("detector peak cohort differs from its report")
            if table_name == "spectrum":
                if selected["rows"] == 0 or max_normalized != 1. or max_density <= 0:
                    raise ValueError("detector time spectrum must have a normalized peak")
                for batch in parquet.iter_batches(batch_size=batch_size):
                    for row in batch.to_pylist():
                        if row["peak_normalized_density"] != row["probability_density_per_us"] / max_density:
                            raise ValueError("detector time spectrum normalization differs")
            yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)


def _write(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")


def write_detector_peak(output: Path, peak: dict[str, Any], spectra: dict[str, Any] | None,
                        states: dict[int, dict[str, Any]], detectors: dict[int, dict[str, Any]], metadata: dict[str, Any]) -> None:
    """Export raw hits, KDE samples and a headless figure without recomputing metrics."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    pulse = peak["common_time_reference"]["resolved_pulse_start_us"]
    sample_rows = []
    for particle in sorted(detectors):
        arrival = float(detectors[particle]["t_us"])
        sample_rows.append(dict(zip(_SAMPLES, (particle, arrival, pulse, arrival-pulse,
                                               states[particle]["instrument_time_us"]), strict=True)))
    tables = {"samples": _write_table(output, "samples", sample_rows), "spectrum": None}
    figure = Figure(figsize=(8, 4.4), layout="constrained")
    FigureCanvasAgg(figure)
    axis = figure.subplots()
    if spectra is not None:
        spectrum_rows = [dict(zip(_SPECTRUM, values, strict=True)) for values in
                         zip(spectra["time_grid_us"], spectra["time_density"], spectra["time_density_normalized"], strict=True)]
        tables["spectrum"] = _write_table(output, "spectrum", spectrum_rows)
        axis.plot(spectra["time_grid_us"], spectra["time_density_normalized"], color="#0072B2", label="Common Gaussian KDE")
        axis.plot(spectra["tof_us"], [0]*len(spectra["tof_us"]), "|", color="black", markersize=8, label="All detected ions")
        left, right = float(spectra["time_half_left_us"]), float(spectra["time_half_right_us"])
        axis.plot([left, right], [.5, .5], "s--", color="#D55E00", label="Direct FWHM")
        axis.set_title(f"FWHM = {peak['fwhm_us']*1000:.4g} ns; time-equivalent R = {peak['time_equivalent_resolution']:.5g}")
        axis.legend(fontsize=8)
    else:
        axis.text(.5, .5, peak["status"].replace("_", " "), ha="center", transform=axis.transAxes)
        arrivals = [float(event["t_us"])-pulse for event in detectors.values()]
        axis.plot(arrivals, [0]*len(arrivals), "|", color="black", markersize=8)
    axis.set(xlabel="Detector TOF from common extraction pulse (us)", ylabel="Peak-normalized probability density")
    counts = metadata["counts"]
    figure.suptitle(f"Detected {counts['detected']}/{counts['mother_source']} mother ions ({counts['downstream_released']} handed off)")
    metadata = dict(metadata, schema_version=1, role="mrtof_measured_detector_peak_figure", peak_analysis=peak, tables=tables,
                    size_inches=[8, 4.4], dpi=180, formats=["png", "svg"],
                    filtering="All detector survivors; no tail removal or per-ion time recentering", uncertainty="Finite cohort descriptive KDE; no confidence interval")
    for extension in ("png", "svg"):
        figure.savefig(output / f"detector_peak.{extension}", format=extension, dpi=180, facecolor="white")
    _write(output / "detector_peak.metadata.json", metadata)
    figure.clear()
