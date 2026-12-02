"""Particle table import and normalization for single-reflection results."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from numbers import Real
import re
import json
from pathlib import Path
from typing import Any, Mapping
import numpy as np
import pandas as pd

PARTICLE_ID_ALIASES = ("particleid", "ion", "ionnumber", "ionno", "particlenumber")
DETECTED_EXPORT_KIND = "detected_export_observations"
DETECTED_EXPORT_NAME = "detected_observations.parquet"
_DETECTED_POPULATION = "selected_detected_rows_not_complete_mother"
_DETECTED_TIME = {"kind": "caller_supplied_tof", "unit": "us", "clock_qualification": "unspecified"}


def _detected_export_units(columns):
    return {name: "us" if name == "tof_us" else "mm" if name.endswith("_mm")
            else "eV" if name.endswith("_eV") else "1" for name in columns}


def _detected_export_schema(columns):
    import pyarrow as pa
    optional = {"detector_x_mm", "detector_y_mm", "detector_z_mm", "logged_radius_mm", "pa_instance",
                "initial_x_mm", "initial_y_mm", "initial_z_mm", "initial_energy_eV", "event"}
    if not {"particle_id", "tof_us", "hit"} <= set(columns) or set(columns) - optional - {"particle_id", "tof_us", "hit"}:
        raise ValueError("unsupported detected-observation export columns")
    def field(name):
        dtype = {"particle_id": pa.int64(), "hit": pa.bool_(), "event": pa.string()}.get(name, pa.float64())
        return pa.field(name, dtype, nullable=name in optional)
    return pa.schema([field(name) for name in columns])


def _validate_detected_source(source, columns):
    """Validate the single recorded normalization authority without rereading raw history."""
    from msplatform.io.manifest_records import validate_file_record
    if not isinstance(source, Mapping):
        raise ValueError("detected-observation source must be a mapping")
    validate_file_record(dict(source, exists=True), "detected-observation source")
    if "exists" in source and source["exists"] is not True:
        raise ValueError("detected-observation source identity contradicts its recorded presence")
    if "source_provenance" in source:
        parent = source["source_provenance"]
        if not isinstance(parent, Mapping) or not isinstance(parent.get("source_format"), str) or not parent["source_format"]:
            raise ValueError("detected-observation original source provenance is malformed")
        validate_file_record(dict(parent, exists=True), "original detected-observation source")
    for name in ("source_rows", "detected_rows", "missed_rows"):
        if type(source.get(name)) is not int or source[name] < 0:
            raise ValueError("detected-observation source counts must be nonnegative integers")
    if (source["source_rows"] < 1 or source["source_rows"] != source["detected_rows"] + source["missed_rows"]
            or isinstance(source.get("hit_fraction"), bool) or not isinstance(source.get("hit_fraction"), Real)
            or not np.isfinite(source["hit_fraction"])
            or source["hit_fraction"] != source["detected_rows"] / source["source_rows"]):
        raise ValueError("detected-observation source counts/fraction contradict")
    flags = ("hit_column_present", "hit_assumed_from_detector_export", "particle_id_generated",
             "event_column_present", "pa_instance_column_present", "detector_z_column_present")
    if any(type(source.get(name)) is not bool for name in flags):
        raise ValueError("detected-observation provenance flags must be booleans")
    if ("source_rows_basis" in source and source["source_rows_basis"] != "original_source_record"
            or "stored_observation_rows" in source and (
                type(source["stored_observation_rows"]) is not int or source["stored_observation_rows"] != source["detected_rows"])):
        raise ValueError("detected-observation source row basis contradicts its selection")
    overrides = source.get("column_overrides")
    if not isinstance(overrides, Mapping) or any(not isinstance(key, str) or not isinstance(value, str)
                                                 for key, value in overrides.items()):
        raise ValueError("detected-observation source overrides must be a text mapping")
    raw_columns = source.get("source_columns")
    if (not isinstance(source.get("source_format"), str) or not source["source_format"]
            or not isinstance(raw_columns, list) or not raw_columns
            or any(not isinstance(name, str) or not name for name in raw_columns)
            or len(set(raw_columns)) != len(raw_columns)):
        raise ValueError("detected-observation source columns/format are malformed")
    normalization = source.get("normalization")
    if (not isinstance(normalization, Mapping) or type(normalization.get("schema_version")) is not int
            or normalization["schema_version"] != 1
            or set(normalization) != {"schema_version", "selection", "selected_columns", "declared_event", "detector_coordinates"}
            or normalization["selection"] != "hit_true_in_source_row_order"):
        raise ValueError("unsupported detected-observation normalization")
    selected = normalization["selected_columns"]
    required = {"particle_id", "tof_us", "hit", "event", "detector_x_mm", "detector_y_mm"}
    if (not isinstance(selected, Mapping) or not required <= selected.keys()
            or set(selected) != required | set(columns)
            or any(value is not None and (not isinstance(value, str) or value not in raw_columns)
                   for value in selected.values()) or selected["tof_us"] is None):
        raise ValueError("detected-observation selected columns are malformed")
    declared = normalization["declared_event"]
    if declared is not None and not isinstance(declared, str):
        raise ValueError("detected-observation declared event must be text or null")
    event_provenance = ("source_column" if selected["event"] is not None else
                        "operator_declared_from_data_recording_event_selection" if declared and declared.strip() else "absent")
    if (source["particle_id_generated"] != (selected["particle_id"] is None)
            or source["hit_column_present"] != (selected["hit"] is not None)
            or source["hit_assumed_from_detector_export"] == source["hit_column_present"]
            or source["event_column_present"] != (selected["event"] is not None)
            or source.get("event_provenance") != event_provenance
            or ("event" in columns) != (event_provenance != "absent")
            or source["pa_instance_column_present"] != ("pa_instance" in columns)
            or source["detector_z_column_present"] != ("detector_z_mm" in columns)):
        raise ValueError("detected-observation source provenance contradicts its columns")
    detector = normalization["detector_coordinates"]
    if (not isinstance(detector, Mapping) or set(detector) != {"unit", "basis", "operation", "applied_center_mm"}
            or detector["basis"] != "detector_local" or detector["unit"] != "mm"
            or detector["operation"] not in {"already_local", "subtract_center", "not_recorded"}):
        raise ValueError("unsupported detector normalization")
    center = detector["applied_center_mm"]
    if detector["operation"] == "subtract_center":
        if (not isinstance(center, Mapping) or set(center) != {"x", "y"}
                or any(isinstance(value, bool) or not isinstance(value, Real) or not np.isfinite(value)
                       for value in center.values())):
            raise ValueError("detector centering requires exactly two finite real offsets")
    elif center is not None:
        raise ValueError("a non-subtracting detector normalization must declare a null center")
    has_coordinates = {"detector_x_mm", "detector_y_mm"} <= set(columns)
    if (has_coordinates != (detector["operation"] != "not_recorded")
            or bool(set(columns) & {"detector_x_mm", "detector_y_mm"}) != has_coordinates
            or has_coordinates and (selected["detector_x_mm"] is None or selected["detector_y_mm"] is None)):
        raise ValueError("detector normalization contradicts recorded coordinates")


def export_detected_observations(directory: Path, frame: pd.DataFrame, *, source_input: Mapping[str, Any]) -> dict[str, Any]:
    """Explicitly export the selected view with source lineage; never a default mirror.

    This is not a full mother/terminal product. Import-generated IDs and absent
    optional observations keep their original provenance/null semantics.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq
    from msplatform.io.manifest_records import file_record
    schema = _detected_export_schema(frame.columns)
    _validate_detected_source(source_input, frame.columns)
    if frame["particle_id"].dtype.kind not in "iu":
        raise ValueError("detected-observation export requires exact integer IDs")
    validated_particle_ids(frame["particle_id"], "Detected export")
    if (len(frame) != source_input["detected_rows"] or not frame["hit"].eq(True).all()
            or not np.isfinite(frame["tof_us"]).all() or (frame["tof_us"] <= 0).any()):
        raise ValueError("detected-observation export differs from its selected source facts")
    metadata = {"schema_version": 1, "kind": DETECTED_EXPORT_KIND, "source_input": dict(source_input),
                "units": _detected_export_units(frame.columns), "stored_rows": len(frame),
                "population_basis": _DETECTED_POPULATION, "time_reference": _DETECTED_TIME}
    schema = schema.with_metadata({b"msplatform": json.dumps(metadata, allow_nan=False, sort_keys=True).encode()})
    path = directory / DETECTED_EXPORT_NAME
    pq.write_table(pa.Table.from_pandas(frame, schema=schema, preserve_index=False, safe=True), path)
    return dict(file_record(path, recorded_path=Path(DETECTED_EXPORT_NAME)), schema_version=1,
                kind=DETECTED_EXPORT_KIND, status="complete", rows=len(frame))


def _read_detected_observation_export(path: Path) -> tuple[pd.DataFrame, dict[str, Any]]:
    import pyarrow.parquet as pq
    schema = pq.read_schema(path)
    header = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
    if (not isinstance(header, Mapping) or type(header.get("schema_version")) is not int
            or header["schema_version"] != 1 or header.get("kind") != DETECTED_EXPORT_KIND
            or header.get("population_basis") != _DETECTED_POPULATION or header.get("time_reference") != _DETECTED_TIME
            or type(header.get("stored_rows")) is not int or header["stored_rows"] < 0
            or not schema.equals(_detected_export_schema(schema.names), check_metadata=False)
            or header.get("units") != _detected_export_units(schema.names)):
        raise ValueError("unsupported typed detected-observation export")
    source = header.get("source_input")
    _validate_detected_source(source, schema.names)
    frame = pq.read_table(path).to_pandas()
    validated_particle_ids(frame["particle_id"], "Detected export")
    if (len(frame) != header["stored_rows"] or len(frame) != source["detected_rows"]
            or not frame["hit"].eq(True).all() or not np.isfinite(frame["tof_us"]).all()
            or (frame["tof_us"] <= 0).any()):
        raise ValueError("detected-observation export does not close its selected rows")
    identity = {name: source[name] for name in ("path", "bytes", "sha256")}
    identity["source_format"] = source["source_format"]
    metadata = {name: value for name, value in source.items() if name not in {"path", "bytes", "sha256"}}
    metadata.update(source_format="detected observation Parquet", stored_observation_rows=len(frame),
                    source_rows_basis="original_source_record", source_provenance=source.get("source_provenance", identity))
    return frame, metadata


def read_detected_observation_export(directory: Path, reference: Mapping[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Verify the explicit optional export reference before identity-preserving read."""
    from msplatform.io.manifest_records import verify_record, validate_file_record
    if (not isinstance(reference, Mapping) or type(reference.get("schema_version")) is not int
            or reference["schema_version"] != 1 or type(reference.get("rows")) is not int or reference["rows"] < 0 or reference.get("kind") != DETECTED_EXPORT_KIND
            or reference.get("status") != "complete" or reference.get("path") != DETECTED_EXPORT_NAME):
        raise ValueError("invalid detected-observation export reference")
    validate_file_record(reference, "detected-observation export")
    path = directory / DETECTED_EXPORT_NAME
    verify_record("detected-observation export", dict(reference, path=str(path)))
    frame, metadata = _read_detected_observation_export(path)
    if len(frame) != reference.get("rows"):
        raise ValueError("detected-observation export row count differs")
    return frame, metadata


def _normalized_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def find_column(
    frame: pd.DataFrame, aliases: tuple[str, ...], required: bool = False
) -> str | None:
    """Select the first matching normalized column alias, or require a match."""
    normalized = {_normalized_name(column): str(column) for column in frame.columns}
    for alias in aliases:
        if alias in normalized:
            return normalized[alias]
    if required:
        raise ValueError(
            f"Required column not found; aliases={aliases}; columns={list(frame.columns)}"
        )
    return None


def _parse_hit(values: pd.Series) -> pd.Series:
    if pd.api.types.is_bool_dtype(values):
        return values.fillna(False)
    normalized = values.astype(str).str.strip().str.lower()
    truthy = {"1", "true", "yes", "y", "hit", "splat"}
    falsy = {"0", "false", "no", "n", "miss", "nan", "none", ""}
    unknown = ~normalized.isin(truthy | falsy)
    if bool(unknown.any()):
        bad = sorted(normalized[unknown].unique().tolist())
        raise ValueError(f"Unrecognized hit values: {bad}")
    return normalized.isin(truthy)


def validated_particle_ids(values: pd.Series, label: str = "Input") -> pd.Series:
    """Parse original integer encodings exactly, before any hit/event filtering."""
    ids = []
    for value in values:
        try:
            number = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"{label} particle IDs must be positive finite integers") from exc
        if (isinstance(value, (bool, np.bool_)) or not number.is_finite()
                or number <= 0 or number > np.iinfo(np.int64).max
                or number != number.to_integral_value()):
            raise ValueError(f"{label} particle IDs must be positive finite integers")
        ids.append(int(number))
    result = pd.Series(ids, index=values.index, dtype="int64")
    if result.duplicated().any():
        duplicates = result[result.duplicated()].tolist()
        raise ValueError(f"Duplicate particle_id values in {label}: {duplicates[:10]}")
    return result


def read_source_table(
    path: Path, particle_id_column: str | None = None,
) -> tuple[pd.DataFrame, str]:
    """Read CSV, Excel or detector TRACE while preserving particle ID encodings."""
    if path.suffix.lower() in {".xlsx", ".xlsm"}:
        header = pd.read_excel(path, engine="openpyxl", nrows=0)
        selected_id = particle_id_column or find_column(header, PARTICLE_ID_ALIASES)
        # Text IDs stay text; numeric Excel cells retain the values actually stored.
        dtype = {selected_id: object} if selected_id is not None else None
        return pd.read_excel(path, engine="openpyxl", dtype=dtype), "Excel human import"
    if path.suffix.lower() == ".csv":
        header = pd.read_csv(path, nrows=0)
        selected_id = particle_id_column or find_column(header, PARTICLE_ID_ALIASES)
        # Preserve only the ID column lexically; scientific numeric columns keep
        # their established pandas parsing and floating-point reduction inputs.
        dtype = {selected_id: "string"} if selected_id is not None else None
        return pd.read_csv(path, dtype=dtype), "CSV machine source"
    if path.suffix.lower() in {".log", ".txt"}:
        pattern = re.compile(
            r"^TRACE:\s*detector_crossing\s+ion=(\d+)\s+"
            r"t=([-+0-9.eE]+)\s+x=([-+0-9.eE]+)\s+"
            r"y=([-+0-9.eE]+)\s+z=([-+0-9.eE]+)\s+"
            r"r=([-+0-9.eE]+)\s+zmax=([-+0-9.eE]+)"
        )
        records: list[dict[str, float | int | str]] = []
        with path.open("r", encoding="utf-8", errors="replace") as stream:
            for line in stream:
                match = pattern.match(line.strip())
                if match is None:
                    continue
                records.append(
                    {
                        "Ion": int(match.group(1)),
                        "TofUs": float(match.group(2)),
                        "DetectorXmm": float(match.group(3)),
                        "DetectorYmm": float(match.group(4)),
                        "DetectorZmm": float(match.group(5)),
                        "RadiusMm": float(match.group(6)),
                        "ZMaxMm": float(match.group(7)),
                        "Event": "detector_crossing",
                    }
                )
        if not records:
            raise ValueError(f"No SIMION detector_crossing TRACE records found: {path}")
        return pd.DataFrame.from_records(records), "SIMION detector_crossing TRACE"
    raise ValueError(f"Unsupported input extension: {path.suffix}")


def normalize_particle_table(
    source: pd.DataFrame,
    source_format: str,
    detector_center_x_mm: float,
    detector_center_y_mm: float,
    column_overrides: dict[str, str] | None = None,
    declared_event: str | None = None,
    *, minimum_detected: int = 3,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Normalize one already-read source, keeping exact IDs aligned to its rows."""
    if type(minimum_detected) is not int or minimum_detected < 0:
        raise ValueError("minimum_detected must be a nonnegative integer")
    if source.empty:
        raise ValueError("Input table is empty")

    overrides = column_overrides or {}

    def source_column(
        canonical: str, aliases: tuple[str, ...], required: bool = False
    ) -> str | None:
        if canonical in overrides:
            selected = overrides[canonical]
            if selected not in source.columns:
                raise ValueError(
                    f"Configured {canonical} column {selected!r} is absent; "
                    f"columns={list(source.columns)}"
                )
            return selected
        return find_column(source, aliases, required)

    ion_column = source_column(
        "particle_id",
        PARTICLE_ID_ALIASES,
    )
    tof_column = source_column(
        "tof_us", ("tofus", "timeofflightus", "tof", "timeofflight"), True
    )
    hit_column = source_column("hit", ("hit", "detected", "arrived"))

    particle_id_generated = ion_column is None
    particle_id = (
        np.arange(1, len(source) + 1, dtype=np.int64)
        if particle_id_generated
        else validated_particle_ids(source[ion_column])
    )
    normalized = pd.DataFrame(
        {
            "particle_id": particle_id,
            "tof_us": pd.to_numeric(source[tof_column], errors="coerce"),
        }
    )
    if hit_column is not None:
        normalized["hit"] = _parse_hit(source[hit_column])
    else:
        normalized["hit"] = True

    local_x = source_column(
        "detector_local_x_mm",
        ("detectorlocalxmm", "localxmm", "impactlocalxmm"),
    )
    local_y = source_column(
        "detector_local_y_mm",
        ("detectorlocalymm", "localymm", "impactlocalymm"),
    )
    global_x = source_column("detector_x_mm", ("detectorxmm", "xmm", "x"))
    global_y = source_column("detector_y_mm", ("detectorymm", "ymm", "y"))
    if local_x is not None and local_y is not None:
        normalized["detector_x_mm"] = pd.to_numeric(source[local_x], errors="coerce")
        normalized["detector_y_mm"] = pd.to_numeric(source[local_y], errors="coerce")
    elif global_x is not None and global_y is not None:
        normalized["detector_x_mm"] = (
            pd.to_numeric(source[global_x], errors="coerce") - detector_center_x_mm
        )
        normalized["detector_y_mm"] = (
            pd.to_numeric(source[global_y], errors="coerce") - detector_center_y_mm
        )

    selected_columns = {"particle_id": ion_column, "tof_us": tof_column, "hit": hit_column,
                        "detector_x_mm": local_x if local_x is not None and local_y is not None else global_x,
                        "detector_y_mm": local_y if local_x is not None and local_y is not None else global_y}
    optional_columns = {
        "detector_z_mm": ("detectorzmm", "zmm", "z"),
        "logged_radius_mm": ("radiusmm", "rmm", "r"),
        "pa_instance": ("painstance", "painstanceno", "instance", "instanceid"),
        "initial_x_mm": ("x0mm", "initialxmm"),
        "initial_y_mm": ("y0mm", "initialymm"),
        "initial_z_mm": ("z0mm", "initialzmm"),
        "initial_energy_eV": ("energyev", "initialenergyev"),
    }
    for canonical, aliases in optional_columns.items():
        selected_column = source_column(canonical, aliases)
        if selected_column is not None:
            selected_columns[canonical] = selected_column
            normalized[canonical] = pd.to_numeric(
                source[selected_column], errors="coerce"
            )
    event_column = source_column("event", ("event", "eventname", "eventtype"))
    if event_column is not None:
        normalized["event"] = (
            source[event_column].astype("string").fillna("").str.strip().astype(str)
        )
        event_provenance = "source_column"
    elif declared_event is not None and declared_event.strip():
        normalized["event"] = declared_event.strip()
        event_provenance = "operator_declared_from_data_recording_event_selection"
    else:
        event_provenance = "absent"
    if declared_event is not None and event_column is not None:
        declared = declared_event.strip().lower()
        recorded = normalized["event"].astype(str).str.strip().str.lower()
        if bool((recorded != declared).any()):
            raise ValueError("Declared event conflicts with values in the event column")

    detected = normalized.loc[normalized["hit"]].copy()
    if len(detected) < minimum_detected:
        count = "three" if minimum_detected == 3 else str(minimum_detected)
        raise ValueError(f"Fewer than {count} detected particles")
    if bool(detected["tof_us"].isna().any()) or bool(
        (~np.isfinite(detected["tof_us"])).any()
    ):
        raise ValueError("Detected particles contain missing or non-finite tof_us")
    if bool((detected["tof_us"] <= 0).any()):
        raise ValueError("Detected particles contain non-positive tof_us")
    for coordinate in ("detector_x_mm", "detector_y_mm"):
        if coordinate in detected and bool(detected[coordinate].isna().any()):
            raise ValueError(f"{coordinate} contains missing values")
    for numeric in ("detector_z_mm", "logged_radius_mm", "pa_instance"):
        if numeric in detected and bool(
            detected[numeric].isna().any() | (~np.isfinite(detected[numeric])).any()
        ):
            raise ValueError(f"{numeric} contains missing or non-finite values")

    selected_columns["event"] = event_column
    detector_operation = ("already_local" if local_x is not None and local_y is not None
                          else "subtract_center" if global_x is not None and global_y is not None
                          else "not_recorded")
    metadata = {
        "normalization": {"schema_version": 1, "selection": "hit_true_in_source_row_order",
            "selected_columns": selected_columns, "declared_event": declared_event,
            "detector_coordinates": {"unit": "mm", "basis": "detector_local",
                "operation": detector_operation,
                "applied_center_mm": {"x": float(detector_center_x_mm), "y": float(detector_center_y_mm)}
                    if detector_operation == "subtract_center" else None}},
        "source_format": source_format,
        "source_rows": int(len(source)),
        "detected_rows": int(len(detected)),
        "missed_rows": int(len(source) - len(detected)),
        "hit_fraction": float(len(detected) / len(source)),
        "hit_column_present": hit_column is not None,
        "hit_assumed_from_detector_export": hit_column is None,
        "particle_id_generated": particle_id_generated,
        "event_column_present": event_column is not None,
        "event_provenance": event_provenance,
        "pa_instance_column_present": "pa_instance" in normalized,
        "detector_z_column_present": "detector_z_mm" in normalized,
        "column_overrides": overrides,
        "source_columns": [str(column) for column in source.columns],
    }
    return detected.reset_index(drop=True), metadata


def read_particle_table(
    path: Path, detector_center_x_mm: float, detector_center_y_mm: float,
    column_overrides: dict[str, str] | None = None, declared_event: str | None = None,
    *, minimum_detected: int = 3,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Read raw exports or an explicit typed detected-observation export.

    Detector centres apply only to raw inputs. A typed export already records
    its local frame and is read identically without a second centering step.
    """
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() == ".parquet":
        if type(minimum_detected) is not int or minimum_detected < 0:
            raise ValueError("minimum_detected must be a nonnegative integer")
        if column_overrides or declared_event is not None:
            raise ValueError("typed detected observations already bind their columns and event provenance")
        frame, metadata = _read_detected_observation_export(path)
        if len(frame) < minimum_detected:
            count = "three" if minimum_detected == 3 else str(minimum_detected)
            raise ValueError(f"Fewer than {count} detected particles")
        return frame, metadata
    source, source_format = read_source_table(path, (column_overrides or {}).get("particle_id"))
    if source.empty:
        raise ValueError(f"Input table is empty: {path}")
    return normalize_particle_table(
        source, source_format, detector_center_x_mm, detector_center_y_mm,
        column_overrides, declared_event, minimum_detected=minimum_detected,
    )
