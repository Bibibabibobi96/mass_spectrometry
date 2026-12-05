"""Validate a current resolved RF design before entering a native stage."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

from msplatform.components.rf_multipole.compile_design_request import (
    resolved_design_sha256, validate_resolved_design_contract,
)


def _verified_design(path: Path) -> tuple[dict[str, Any], str]:
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    embedded = document.get("resolved_sha256")
    if not isinstance(embedded, str) or re.fullmatch(r"[0-9A-Fa-f]{64}", embedded) is None:
        raise ValueError("resolved_sha256 must contain exactly 64 hexadecimal characters")
    recomputed = resolved_design_sha256(document)
    if embedded.upper() != recomputed:
        raise ValueError("resolved_sha256 differs from the recomputed logical design hash")
    return document, recomputed


def verify(path: Path) -> str:
    """Verify only the historical artifact byte-independent digest."""
    return _verified_design(path)[1]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("resolved_design", type=Path)
    args = parser.parse_args()
    document, digest = _verified_design(args.resolved_design)
    validate_resolved_design_contract(document)
    print(f"RESOLVED_DESIGN_IDENTITY=PASS SHA256={digest}")


if __name__ == "__main__":
    main()
