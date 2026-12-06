"""Project the existing original-birth OA focus flight technical arguments."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping


def flight_arguments(*, script: Path, transport: Path, arguments: Mapping[str, Any]) -> list[str]:
    argv = ['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(transport)]
    for name, value in arguments.items():
        if value is None or value is False:
            continue
        argv.append('-'+name)
        if value is True:
            continue
        values = value if isinstance(value, (list, tuple)) else (value,)
        argv.extend(str(item) for item in values)
    return argv
