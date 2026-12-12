"""Small isolated source/policy fixture for real RF owner admission tests."""
from __future__ import annotations

import json
import shutil
import subprocess
import sysconfig
from pathlib import Path

from tests.contracts.test_support.source_copy import copy_scientific_core


def capacity_fixture_source(repository: Path, destination: Path) -> Path:
    """Copy existing code/config once, with test-only bounded disk watermarks.

    The real SQLite ledger, capacity admission and original failure propagation
    remain active. No source solver payload or production policy is modified.
    """
    if destination.exists():
        return destination
    relative = "src/msplatform/components/rf_multipole"
    shutil.copytree(repository / relative, destination / relative,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.mph", "*.pa0", "*.pa#"))
    copy_scientific_core(repository, destination)
    owner = repository / relative / "config/project.json"
    for record in json.loads(owner.read_text(encoding="utf-8"))["retired_project_descriptors"]:
        target = destination / record["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repository / record["path"], target)
    policy = destination / "src/msplatform/execution/resources/artifact_capacity_policy.json"
    document = json.loads(policy.read_text(encoding="utf-8"))
    document.update(target_gib=.125, minimum_free_gib=0)
    policy.write_text(json.dumps(document), encoding="utf-8")
    return destination


def install_rf_fixture_package(source: Path, venv: Path) -> None:
    """Install the copied fixture package and expose only parent dependency paths."""
    site_packages = venv / "Lib/site-packages"
    package = site_packages / "msplatform"
    shutil.copytree(source / "src/msplatform", package)
    # A nested venv inherits the base interpreter, not the parent's installed dependencies.
    # Plain paths do not execute the parent's .pth files.
    dependency_paths = dict.fromkeys(sysconfig.get_path(role) for role in ("purelib", "platlib"))
    (site_packages / "fixture-dependencies.pth").write_text(
        "".join(path + "\n" for path in dependency_paths), encoding="locale")
    origin = subprocess.run([venv / "Scripts/python.exe", "-I", "-B", "-c",
        "from importlib.resources import files; print(files('msplatform'))"],
        cwd=venv.parent, check=True, capture_output=True, text=True, timeout=30)
    if Path(origin.stdout.strip()).resolve() != package.resolve():
        raise AssertionError("RF fixture did not load its own copied package")
