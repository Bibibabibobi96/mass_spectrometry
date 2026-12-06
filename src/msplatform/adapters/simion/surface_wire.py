"""Private Lua CSV interchange for exact fractional-surface observations."""

from pathlib import Path

from msplatform.io.simion_surface_samples import read_surface_samples, write_surface_samples
from msplatform.io.manifest_records import verify_record


def close_surface_capture(wire_path, canonical_path):
    """Only call after the actual native writer has closed successfully."""
    wire_path = Path(wire_path)
    canonical_path = Path(canonical_path)
    rows = []
    for line in wire_path.read_text(encoding="ascii").splitlines():
        samples = line.split(",")
        if len(samples) != 6 or any(not item.isascii() or not item.isdecimal() for item in samples[:3]):
            raise ValueError("invalid private SIMION fractional-surface row")
        rows.append(tuple(int(item) for item in samples[:3]) +
                    tuple(None if item == "nil" else float(item) for item in samples[3:]))
    write_surface_samples(canonical_path, rows)
    if read_surface_samples(canonical_path) != rows:
        raise ValueError("fractional-surface publication differs from its closed native wire")


def write_private_surface_wire(session, record, *, name="surface_native.csv"):
    """Produce the existing Lua wire from its verified Parquet product; never publish the wire."""
    verify_record("selected fractional-surface samples", record)
    rows = read_surface_samples(record["path"])
    verify_record("selected fractional-surface samples after decoding", record)
    if Path(name).name != name or not name.endswith(".csv"):
        raise ValueError("private SIMION surface wire requires a CSV filename")
    path = session.native_work_directory() / name
    with path.open("x", encoding="ascii", newline="\n") as stream:
        for x, y, z, *offsets in rows:
            native = ",".join("nil" if item is None else format(item, ".17g") for item in offsets)
            stream.write(f"{x},{y},{z},{native}\n")
    return path
