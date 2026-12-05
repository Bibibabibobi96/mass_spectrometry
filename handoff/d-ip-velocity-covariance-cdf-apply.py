"""Re-encode the second tracked IP test covariance matrix without shipping its values."""
import hashlib
import json
import math
from pathlib import Path
import subprocess

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
base = root / "tests/components/ion_processor"
fixture = base / "fixtures/ip_exporters_old_witness.json"
loader = base / "test_support/exporters_witness.py"


def require(path, digest):
    text = path.read_text(encoding="utf-8")
    if hashlib.sha256(text.encode()).hexdigest() != digest:
        raise SystemExit(f"unexpected preimage: {path}")
    return text


original = require(fixture, "24e487b3bd012873c1a4c31976209df86efcb8359963e6cddb22acd4dd3d04ee")
source = require(loader, "a2077abfa5f69e908621c2be8a40b2e8694ebfdc4edeeea4762ac31b5e2c4c4d")
witness = json.loads(original)
covariance = witness["force_budget"]["scientific_metadata"]["covariance"]
matrix = covariance["matrix_m2_s2"]
size = 54
assert len(matrix) == size and all(len(row) == size for row in matrix)
assert all(type(x) is float and math.isfinite(x) and (x != 0.0 or math.copysign(1.0, x) == 1.0)
           for row in matrix for x in row)
sparse = {"size": size, "nonzero_entries": [
    [i, j, x] for i, row in enumerate(matrix) for j, x in enumerate(row) if x != 0.0
]}
assert len(sparse["nonzero_entries"]) == 49
covariance["matrix_m2_s2"] = sparse

start = source.index("def decode_ip_exporters_witness")
prelude_end = source.index('    size = sparse["size"]', start)
main = source.index("    canonical =", prelude_end)
restore_body = source[prelude_end:main]
restore_body = restore_body.replace("size != 258", "size != expected_size", 1)
restore_body = restore_body.replace('    covariance["matrix_m2_s2"] = matrix', "    return matrix", 1)
source = (
    source[:start] + "def _decode_covariance(sparse: dict, expected_size: int) -> list[list[float]]:\n"
    + restore_body + '''
def decode_ip_exporters_witness(raw: bytes) -> dict:
    """Restore both frozen matrices from zero-based (row, column, value) entries."""
    witness = json.loads(raw)
    metadata = witness["force_budget"]["scientific_metadata"]
    for field, size in (("spatial_covariance", 258), ("covariance", 54)):
        record = metadata[field]
        record["matrix_m2_s2"] = _decode_covariance(record["matrix_m2_s2"], size)

''' + source[main:]
)

candidate = (json.dumps(witness, indent=2, allow_nan=False) + "\n").encode()
old_namespace, new_namespace = {}, {}
exec(loader.read_text(encoding="utf-8"), old_namespace)
exec(source, new_namespace)
c = lambda obj: json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
assert c(old_namespace["decode_ip_exporters_witness"](original.encode())) == c(new_namespace["decode_ip_exporters_witness"](candidate))
assert hashlib.sha256(c(new_namespace["decode_ip_exporters_witness"](candidate))).hexdigest() == "c3359ae32d2900d3b120178e00bae0bb164054708cadd393e37eeb4d6ec268ca"
fixture.write_bytes(candidate)
loader.write_bytes(source.encode())
