"""Read one strict current MR physical author and its actual byte identity."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any
from msplatform.components.multi_reflection_tof.physical_model import validate_physical_model


@dataclass(frozen=True)
class MrPhysicalModelInput:
    document: dict[str, Any]
    source_record: dict[str, Any]


def read_current_physical_model(path: Path) -> MrPhysicalModelInput:
    """Read once; consumers retain the existing file guard for the source lifetime."""
    source = Path(path).resolve(strict=True)
    payload = source.read_bytes()
    document = validate_physical_model(json.loads(payload.decode("utf-8")))
    return MrPhysicalModelInput(document=document, source_record={
        "path": str(source), "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest().upper(),
    })
