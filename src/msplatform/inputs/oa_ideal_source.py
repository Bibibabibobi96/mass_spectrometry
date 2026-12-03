"""Author inputs for one explicitly selected ideal OA source calculation."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class OaIdealSourceRequest:
    config_path: Path
    input_root: Path
    seed: int
    receipt_root: Path | None = None
