"""COMSOL/LiveLink deployment paths, without discovery or qualification."""
from pathlib import Path
from typing import Mapping


def comsol_tool_paths(tools: Mapping[str, Path], *, include_solver_binary: bool = False) -> dict[str, Path | None]:
    """Declare explicit required files for the selected COMSOL operation."""
    paths = {"comsol": tools.get("comsol")} if include_solver_binary else {}
    matlab_root = tools.get("matlab_root")
    paths.update(comsol_launcher=tools.get("comsol_launcher"),
                 matlab=None if matlab_root is None else Path(matlab_root) / "bin" / "matlab.exe")
    return paths
