"""Read exact recorded replay sources and validate native assembly-only receipts."""
from pathlib import Path
import csv
import math
from msplatform.contracts.machine_contracts import load_json as read_json
from msplatform.execution.recorded_file_removal import write_json_atomic as write_json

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
    from msplatform.io.manifest_records import record_path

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


def analyze_replay_package(run: Path) -> dict:
    """Report assembled private workbenches without claiming replay validation."""
    study = read_json(run/"inputs/replay_plan.json")
    from msplatform.execution.retention import verify_record
    for record in read_json(run/"inputs/replay_companion_identity.json")["records"]:
        verify_record("preserved replay companion", record)
    materialization = read_json(run/"results/private_field_materialization.json")
    for item in materialization["cases"]:
        for record in item["inventory"]:
            verify_record("private replay PA preserved", dict(record, path=str(Path(item["destination"])/record["name"])))
    for case in study["cases"]:
        folder = Path(case["directory"])
        for name in ("local.iob", "local.lua", "local.fly2", "source_states.json", "source_occupancy.csv", "axis_field.csv"):
            if not (folder/name).is_file():
                raise ValueError(f"assembled replay companion missing: {folder/name}")
        if (folder/"events.csv").exists() or (folder/"samples.csv").exists():
            raise ValueError("assembly-only delivery unexpectedly contains Fly output")
        with (folder/"source_occupancy.csv").open(encoding="utf-8-sig", newline="") as handle:
            occupancy = list(csv.DictReader(handle))
        expected = {s["particle_id"] for s in read_json(folder/"source_states.json")}
        if (len(occupancy) != len(expected) or {int(r["particle_id"]) for r in occupancy} != expected
                or any(r["electrode"] != "0" for r in occupancy)):
            raise ValueError("assembled replay source occupancy does not close in vacuum")
    result = dict(schema_version=1, role="ip_prism_replay_assembly_summary", status="success", cases=study["cases"],
                  gui_executed=False, refine_executed=False, fly_executed=False, default_replay_verification="pending")
    write_json(run/"summary.json", result)
    return result
