"""Private Windows direct-file copy primitive; no cache or solver policy."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol


class _CopyResult(Protocol):
    returncode: int
    stdout: str
    stderr: str


def running_on_windows() -> bool:
    return os.name == "nt"


def copy_unbuffered(source: Path, copy_directory: Path) -> _CopyResult:
    """Copy one explicitly named file using the established fixed Windows command."""
    import subprocess

    return subprocess.run(
        [
            "robocopy",
            str(source.parent),
            str(copy_directory),
            source.name,
            "/J",
            "/COPY:DAT",
            "/R:0",
            "/W:0",
            "/NFL",
            "/NDL",
            "/NJH",
            "/NJS",
            "/NP",
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=source.parent,
        timeout=6 * 60 * 60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
