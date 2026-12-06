"""Test-only checks for retiring a module and its former package tree."""

from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys


def module_is_retired(name: str) -> bool:
    """Check absence without executing the target module.

    A missing former parent also proves absence, but the top-level package
    must still be installed. Do not mask unrelated dependency import errors.
    """
    try:
        return find_spec(name) is None
    except ModuleNotFoundError as error:
        missing = error.name
        if missing and "." in missing and (missing == name or name.startswith(missing + ".")):
            return True
        raise
def retired_module_execution_is_refused(name: str, *, cwd: Path) -> bool:
    """Probe the selected package, not an unrelated environment selected by -I."""
    package = name.partition(".")[0]
    spec = find_spec(package)
    if spec is None or spec.origin is None:
        raise ValueError(f"Package must be selected before testing retirement: {package}")
    root = Path(spec.origin).resolve().parent.parent
    bootstrap = (
        "import runpy,sys;sys.path.insert(0,sys.argv[1]);"
        "name=sys.argv[2];sys.argv=[name];runpy.run_module(name,run_name='__main__',alter_sys=True)"
    )
    result = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(root), name],
                            cwd=cwd, capture_output=True, timeout=20, check=False)
    parts = name.split(".")
    allowed = {f"No module named {name}".encode(), f"No module named {name!r}".encode()}
    for depth in range(2, len(parts) + 1):
        parent = ".".join(parts[:depth])
        allowed.add(f"Error while finding module specification for {name!r} (ModuleNotFoundError: No module named {parent!r})".encode())
    lines = result.stderr.rstrip().splitlines()
    return result.returncode != 0 and bool(lines) and any(
        lines[-1].endswith(b": " + message) for message in allowed
    )
