"""Copy production source closures into isolated test workspaces."""

from pathlib import Path
import shutil
import tomllib

from msplatform.execution.inputs import enumerate_python_sources


def copy_scientific_core(source_root: Path, destination_root: Path) -> None:
    for relative in enumerate_python_sources(source_root, package_roots=["src/msplatform"],
                                             provider_root="src/msplatform", resource_suffixes=(".schema.json",)):
        destination = destination_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_root / relative, destination)
    declaration = source_root / "pyproject.toml"
    shutil.copyfile(declaration, destination_root / "pyproject.toml")
    config = tomllib.loads(declaration.read_text(encoding="utf-8"))
    for package_name, patterns in config["tool"]["setuptools"]["package-data"].items():
        package = source_root / "src" / Path(*package_name.split("."))
        for pattern in patterns:
            for source in package.glob(pattern):
                if not source.is_file():
                    continue
                destination = destination_root / source.relative_to(source_root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, destination)


def copy_workspace_path_support(source_root: Path, destination_root: Path) -> None:
    for relative in (
        "src/msplatform/__init__.py",
        "src/msplatform/contracts/__init__.py",
        "src/msplatform/contracts/machine_contracts.py",
        "src/msplatform/io/__init__.py",
        "src/msplatform/io/file_identity.py",
        "src/msplatform/execution/__init__.py",
        "src/msplatform/execution/context.py",
        "src/msplatform/execution/recovery.py",
        "src/msplatform/execution/run_paths.py",
        "src/msplatform/execution/process_transport.py",
        "src/msplatform/execution/resources/__init__.py",
        "src/msplatform/execution/resources/workspace_paths.ps1",
        "src/msplatform/execution/resources/workspace_paths.py",
    ):
        destination = destination_root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_root / relative, destination)
