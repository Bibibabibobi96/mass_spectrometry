"""Read exact IP native-family metadata without consuming PA payload bytes."""
from pathlib import Path
import re
from msplatform.io.manifest_records import record_path


def read_native_field_family(parent: Path, manifest: dict) -> list[dict]:
    """Preserve the fixed native ABI inventory and original owner record checks."""
    family = [parent/"simion"/("processor.pa"+suffix) for suffix in ["#", *map(str, range(16)), "-surf"]]
    records = []
    for path in family:
        matches = [record for record in manifest["outputs"] if record_path(record, base_dir=parent) == path.resolve()]
        if len(matches) != 1:
            raise ValueError("native field manifest does not uniquely bind its family")
        record = matches[0]
        digest = record.get("sha256")
        if (record.get("exists") is not True or not isinstance(record.get("bytes"), int)
                or isinstance(record["bytes"], bool) or record["bytes"] < 0
                or not isinstance(digest, str) or re.fullmatch(r"[A-Fa-f0-9]{64}", digest) is None
                or not path.is_file() or path.stat().st_size != record["bytes"]):
            raise ValueError("native field member metadata differs from its owner")
        records.append(dict(path=str(path.resolve()), bytes=record["bytes"], sha256=digest.upper()))
    return records
