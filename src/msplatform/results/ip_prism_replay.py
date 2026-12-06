"""Read exact recorded replay sources and validate native assembly-only receipts."""
from pathlib import Path
import csv
import math
from msplatform.contracts.machine_contracts import load_json as read_json
from msplatform.io.manifest_records import file_record, record_path, verify_record

def read_source(path: Path, census_path: Path) -> tuple[list, list]:
    """Keep all transferred IDs and the original full mother census."""
    with path.open(encoding="utf-8-sig",newline="") as handle:
        source=list(csv.DictReader(handle))
    with census_path.open(encoding="utf-8-sig",newline="") as handle:
        census=list(csv.DictReader(handle))
    ids=[int(r["particle_id"]) for r in source]
    mother=[int(r["particle_id"]) for r in census]
    if not source or len(ids)!=len(set(ids)) or len(mother)!=len(set(mother)) or not set(ids)<=set(mother):
        raise ValueError("source/census IDs do not close")
    for row in source:
        for key in ("instrument_time_us","mass_amu","charge_state","position_x_mm","position_y_mm","position_z_mm","velocity_x_m_s","velocity_y_m_s","velocity_z_m_s"):
            if not math.isfinite(float(row[key])):
                raise ValueError("nonfinite source state")
        if float(row["position_z_mm"])!=0 or float(row["velocity_z_m_s"])>=0:
            raise ValueError("measured source must leave z0 along negative z")
    if set(ids)!={int(r["particle_id"]) for r in census if r["transfer_status"]=="transferred"}:
        raise ValueError("transferred census differs from source")
    return source,census


def _replay_payload_inventory(owner: Path, field: Path) -> list[dict]:
    """Locate exact manifest-bound PA/surface; snapshot checks their copied bytes."""
    manifest = read_json(owner/"run_manifest.json")
    records = [*manifest["inputs"].values(), *manifest["outputs"]]
    inventory = []
    for path in (field, Path(str(field)+"-surf")):
        matches = [r for r in records if record_path(r, base_dir=owner) == path.resolve()]
        if not matches:
            if path == field or path.exists():
                raise ValueError(f"replay payload is not manifest-bound: {path}")
            continue
        identity = {(r["bytes"], r["sha256"].upper()) for r in matches}
        if len(identity) != 1 or not path.is_file() or path.stat().st_size != matches[0]["bytes"]:
            raise ValueError(f"conflicting or missing replay payload: {path}")
        inventory.append(dict(name=path.name, bytes=matches[0]["bytes"], sha256=matches[0]["sha256"].upper()))
    return inventory


_PROBES = {
    "source_occupancy": ("particle_id", "electrode"),
    "axis_field": ("z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm", "electrode"),
}


def _schema(name):
    import pyarrow as pa
    return pa.schema([pa.field(column, pa.int64() if column == "particle_id" else
                              pa.bool_() if column == "electrode" else pa.float64(), nullable=False)
                      for column in _PROBES[name]],
                     metadata={b"msplatform.table": ("ip_prism_replay_" + name + "_v1").encode("ascii")})


def read_replay_probe(path, name):
    from msplatform.io.scientific_parquet import iter_rows
    return list(iter_rows(path, _schema(name)))


def _require_probes(folder, typed):
    occupancy, axis = typed["source_occupancy"], typed["axis_field"]
    ids = [row["particle_id"] for row in read_json(folder/"source_states.json")]
    if (not ids or len(set(ids)) != len(ids) or [row["particle_id"] for row in occupancy] != ids
            or any(row["electrode"] is not False for row in occupancy)):
        raise ValueError("assembled replay source occupancy does not close in ordered vacuum IDs")
    if (not axis or any(type(row["electrode"]) is not bool or any(
            type(row[key]) is not float or not math.isfinite(row[key])
            for key in _PROBES["axis_field"] if key != "electrode") for row in axis)
            or any(a["z_mm"] <= b["z_mm"] for a, b in zip(axis, axis[1:]))):
        raise ValueError("assembled replay axis field samples must be finite in negative-z order")


def publish_replay_probes(folder, scratch):
    """Project two stopped private native wires into canonical replay evidence."""
    from msplatform.io.scientific_parquet import publish_rows
    typed = {}
    for name, columns in _PROBES.items():
        path = scratch / (name + ".csv")
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("replay probe wire is not a private regular file")
        with path.open(newline="", encoding="utf-8-sig") as stream:
            reader = csv.reader(stream)
            if tuple(next(reader, ())) != columns:
                raise ValueError("native replay probe columns differ")
            typed[name] = []
            for raw in reader:
                if len(raw) != len(columns) or raw[-1] not in ("0", "1"):
                    raise ValueError("native replay probe row differs")
                if name == "source_occupancy":
                    if not raw[0].isascii() or not raw[0].isdigit():
                        raise ValueError("native replay occupancy needs integer particle IDs")
                    values = [int(raw[0])]
                else:
                    values = [float(value) for value in raw[:-1]]
                typed[name].append(dict(zip(columns, [*values, raw[-1] == "1"], strict=True)))
    _require_probes(folder, typed)
    for name in _PROBES:
        publish_rows(folder/(name + ".parquet"), _schema(name), typed[name])


def analyze_replay_package(run: Path) -> dict:
    """Report assembled private workbenches without claiming replay validation."""
    study = read_json(run/"inputs/replay_plan.json")
    for record in read_json(run/"inputs/replay_companion_identity.json")["records"]:
        verify_record("preserved replay companion", record)
    materialization = read_json(run/"results/private_field_materialization.json")
    for item in materialization["cases"]:
        for record in item["inventory"]:
            verify_record("private replay PA preserved", dict(record, path=str(Path(item["destination"])/record["name"])))
    cases = []
    for case in study["cases"]:
        folder = Path(case["directory"])
        for name in ("local.iob", "local.lua", "local.fly2", "source_states.json", "source_occupancy.parquet", "axis_field.parquet"):
            if not (folder/name).is_file():
                raise ValueError(f"assembled replay companion missing: {folder/name}")
        if (folder/"events.csv").exists() or (folder/"samples.csv").exists():
            raise ValueError("assembly-only delivery unexpectedly contains Fly output")
        records = {name: file_record(folder/(name + ".parquet"), "required_evidence") for name in _PROBES}
        _require_probes(folder, {name: read_replay_probe(Path(record["path"]), name)
                                 for name, record in records.items()})
        cases.append(dict(case, probe_records=records))
    return dict(schema_version=2, role="ip_prism_replay_assembly_summary", status="success", cases=cases,
                gui_executed=False, refine_executed=False, fly_executed=False, default_replay_verification="pending")
