"""Presence checks for an operation’s explicit runtime-file requirements."""
from pathlib import Path
from typing import Mapping


def missing_executable_files(paths: Mapping[str, Path | None]) -> tuple[str, ...]:
    """Check only the caller's selected executable roles; do not discover tools.

    Call at the native execution boundary, not on configuration load or
    scientific compilation. Identity, version and license are separate checks.
    """
    return tuple(role for role, path in paths.items() if path is None or not Path(path).is_file())
