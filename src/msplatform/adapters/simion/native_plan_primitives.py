"""Pure SIMION operation wire and explicit owner-projected native paths."""
from __future__ import annotations
from pathlib import Path


def operation(name: str, stage: str, arguments: list[str], outputs: list[str], marker: str) -> dict:
    return dict(operation_id=name, role="SIMION", stage=stage,
        arguments=["--nogui", "--noprompt", *arguments], outputs=outputs, success_marker=marker)


def absolute_path(path: Path) -> Path:
    path = Path(path)
    if not path.is_absolute():
        raise ValueError("native plan destinations must be explicit absolute paths")
    return path


def native_ascii_path(path: Path) -> Path:
    """Consume the existing owner's projection; never invent another alias."""
    path=absolute_path(path)
    if not str(path).isascii():
        raise ValueError("Lua path transport requires the public owner's ASCII native projection")
    return path
