"""Run one verified IP field derivative in the owning application's private work."""
from pathlib import Path

from msplatform.execution.inputs import (
    enumerate_python_sources, freeze_python_package, guard_frozen_python_package,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, freeze_file, guarded_input_records
from msplatform.io.strict_json import load_json_object


# CPython's ordinary importer; no dynamic source loader or ambient checkout.
_BOOTSTRAP = (
    "import sys;root,request=sys.argv[1:];sys.path.insert(0,root);"
    "from msplatform.applications.ip_field_derivative_worker import render_request;"
    "render_request(request)"
)


def render_request(request_name: str) -> None:
    from msplatform.applications.ip_diagnostics import export_current_field_diagnostics

    request_path = Path(request_name)
    work = request_path.parent.resolve(strict=True)
    if request_path != work / "request.json":
        raise ValueError("IP field derivative request is not its exact private work file")
    request = load_json_object(request_path)
    if set(request) != {"source", "records"}:
        raise ValueError("IP field derivative request shape differs")
    inventory = load_json_object(work / "inventory.json")
    if inventory["code_root"] != str(work / "code"):
        raise ValueError("IP field derivative inventory has the wrong private root")
    export_current_field_diagnostics(
        Path(request["source"]), output_directory=work / "rendered",
        analysis_code_inventory=inventory, **request["records"],
    )


def render_verified_derivative(source, *, output, work, launch, account, output_name_only=False,
                               field_identity=None, **authority):
    """Invoke through the caller's existing process and Store owners."""
    from importlib.resources import files

    source = Path(source).resolve(strict=True)
    output = Path(output)
    work = Path(work).resolve(strict=True)
    if any(work.iterdir()):
        raise ValueError("IP field derivative requires empty owned private work")
    if output.resolve() != output or any(
        path.is_relative_to(other) for path, other in ((work, output), (output, work))
    ):
        raise ValueError("IP derivative work and publication paths must be disjoint")
    if set(authority) - {"observation_receipt", "resolved_model", "owner_manifest", "observation_owner"}:
        raise ValueError("IP field derivative admission fields differ")
    # Rendering out of the authoritative run always requires the published owner.
    for name in ("observation_receipt", "resolved_model", "owner_manifest"):
        if not isinstance(authority.get(name), dict):
            raise ValueError("IP field derivative requires its original bound input records")
    if "observation_owner" in authority:
        authority["observation_owner"] = str(authority["observation_owner"])

    provider = Path(str(files("msplatform"))).resolve(strict=True)
    selected = enumerate_python_sources(provider.parent, package_roots=("msplatform",),
                                        resource_suffixes=(".json",), require_python_source=True)
    package = freeze_python_package(provider.parent, work / "code", relative_paths=selected)
    request = work / "request.json"
    inventory = work / "inventory.json"
    write_json_atomic(request, {"source": str(source), "records": authority}, allow_nan=False, replace=False)
    write_json_atomic(inventory, package, allow_nan=False, replace=False)
    inventory_record = file_record(inventory)
    control = [file_record(request), inventory_record,
               *(authority[name] for name in ("observation_receipt", "resolved_model", "owner_manifest"))]
    account()
    with guard_frozen_python_package(package) as (roots, code_records):
        if roots != (str(work / "code"),):
            raise ValueError("IP field derivative needs the flat frozen installed package")
        with guarded_input_records(control) as verify:
            launch(["-I", "-B", "-c", _BOOTSTRAP, roots[0], str(request)], [*control, *code_records])
            verify()
            account()
            expected = work / "code/msplatform/visualization/ip_field_diagnostics.py"
            renderer = next(record for record in code_records if Path(record["path"]) == expected)
            return _publish_derivative(work / "rendered", output, inventory_record, renderer,
                                       output_name_only=output_name_only, field_identity=field_identity)



def _publish_derivative(rendered: Path, output: Path, inventory: dict, renderer: dict, *,
                        output_name_only: bool, field_identity: dict | None) -> dict:
    """Admit all actual child outputs before making any one visible."""
    report_path = rendered / "field_diagnostics.json"
    if report_path.resolve(strict=True) != report_path:
        raise ValueError("IP derivative report aliases another file")
    report = load_json_object(report_path)
    if report.get("schema_version") != 2 or report.get("role") != "native_field_diagnostics":
        raise ValueError("IP derivative report identity differs")
    identity = report["producer"]["visualization"]
    source_path = Path(identity["actual_source_path"])
    expected = Path(renderer["path"])
    if (identity["actual_source_capture"] != "frozen_verified_import"
            or source_path != expected or renderer["sha256"].upper() != identity["actual_source_sha256"].upper()):
        raise ValueError("IP field derivative did not use its verified renderer")
    figures = {}
    for entry in report["outputs"]:
        path = Path(entry["path"])
        if (path.parent != rendered or path.resolve(strict=True) != path
                or path.suffix not in {".png", ".svg"} or not path.name.startswith("native-field__")
                or path.name in figures):
            raise ValueError("IP field derivative output is not its exact owned figure")
        record = file_record(path)
        if record["sha256"].upper() != entry["sha256"].upper():
            raise ValueError("IP field derivative output hash differs")
        figures[path.name] = (record, entry)
    if not figures or set(rendered.iterdir()) != {report_path, *(rendered / name for name in figures)}:
        raise ValueError("IP field derivative output inventory differs")
    targets = [output / name for name in (*figures, report_path.name)]
    if any(path.exists() or path.is_symlink() for path in targets):
        raise FileExistsError("IP field derivative will not overwrite a published output")
    with guarded_input_records([record for record, _ in figures.values()], output_paths=targets):
        output.mkdir(parents=True, exist_ok=True)
        for name, (record, entry) in figures.items():
            dest = output / name
            copied = freeze_file(Path(record["path"]), dest)
            if copied["sha256"].upper() != record["sha256"].upper():
                raise ValueError("IP field derivative changed while being published")
            entry["path"] = dest.name if output_name_only else str(dest)
        if field_identity is not None:
            report["native_field_identity"] = field_identity
        identity["verified_private_inventory_sha256"] = inventory["sha256"]
        write_json_atomic(output / report_path.name, report, allow_nan=False, replace=False)
    return report
