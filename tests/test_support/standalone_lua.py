"""Locate standalone Lua for software witnesses, never through installed SIMION."""
import os
from pathlib import Path
import shutil


def _is_standalone(path: Path) -> bool:
    return (
        path.is_file()
        and path.name.casefold() not in {"simion", "simion.exe"}
        and not any(part.casefold().startswith(("simion-", "simion_")) or part.casefold() == "simion"
                    for part in path.parts[:-1])
    )


def standalone_lua() -> Path | None:
    """Use the configured standalone interpreter, or an ordinary PATH interpreter."""
    if "SIMION_LUA_EXE" in os.environ:
        configured = os.environ["SIMION_LUA_EXE"]
        path = Path(configured).resolve()
        if not configured or not _is_standalone(path):
            raise ValueError("SIMION_LUA_EXE must identify an existing standalone Lua interpreter")
        return path
    for name in ("lua5.1", "lua"):
        executable = shutil.which(name)
        if executable:
            path = Path(executable).resolve()
            if _is_standalone(path):
                return path
    return None
