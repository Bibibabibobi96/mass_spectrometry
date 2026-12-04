"""Resolve an explicitly selected SIMION 2020 Windows executable."""

from pathlib import Path

from msplatform.io.executable_files import missing_executable_files


def available_simion_2020_executable(executable: Path | None) -> Path | None:
    """Check the expected executable name and file, without searching the host."""
    if executable is None or executable.name.lower() != 'simion.exe':
        return None
    if missing_executable_files({'simion': executable}):
        return None
    return executable
