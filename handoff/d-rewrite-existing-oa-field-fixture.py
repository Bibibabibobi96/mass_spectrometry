"""One-time storage normalization; all fixture values come from the input file."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile

OLD = "8ce7fa200371ca15a523534ceed7f7a4528365fbd8b7cad9cef0d8a13c614642"
NEW = "29027665b71c10f540cc2c159e006c78134fd36510ffa024535ee08bb602bc50"
PAYLOAD = "9f80d562d38c6e91aba6171e416d862ab528ebf077eda118fe59550273d74d37"


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def rewrite(path):
    original = path.read_bytes()
    if sha256(original).hexdigest() != OLD:
        raise ValueError("fixture does not match the reviewed Git blob")
    record = json.loads(original)
    if record["schema_version"] != 1 or record["payload_sha256"] != PAYLOAD:
        raise ValueError("fixture envelope does not match the reviewed historical witness")
    if sha256(canonical(record["payload"])).hexdigest() != PAYLOAD:
        raise ValueError("historical payload identity does not match")
    objects = record["payload"]["objects"]
    cohorts = {}
    for key, entry in objects.items():
        members = entry.get("components") if isinstance(entry, dict) else None
        if isinstance(members, dict) and "oatof" in members:
            cohorts.setdefault(canonical(members["oatof"]), []).append(key)
    matches = [sorted(keys) for keys in cohorts.values() if len(keys) == 11]
    if len(matches) != 1:
        raise ValueError("the reviewed cohort of identical fields cannot be isolated exactly")
    ids = matches[0]
    value = objects[ids[0]]["components"]["oatof"]
    for key in ids:
        del objects[key]["components"]["oatof"]
    record.update(schema_version=2, shared_oatof_member=dict(object_ids=ids, value=value))
    expanded = deepcopy(record["payload"])
    for key in ids:
        expanded["objects"][key]["components"]["oatof"] = value
    if sha256(canonical(expanded)).hexdigest() != PAYLOAD:
        raise ValueError("the fold would change the historical witness")
    output = (json.dumps(record, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()
    if sha256(output).hexdigest() != NEW:
        raise ValueError("candidate output does not match the independently verified bytes")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(output)
    try:
        Path(temporary.name).replace(path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


if __name__ == "__main__":
    rewrite(Path(sys.argv[1]))
