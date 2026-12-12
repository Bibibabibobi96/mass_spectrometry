"""Hold ordinary Store publications and freeze OA–TOF numerical calculation inputs."""
from __future__ import annotations

from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path
import re

from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object
from msplatform.results.oa_ideal_evaluations import read_ideal_evaluation_products


@contextmanager
def hold_ideal_run(store, run_id: str, *, role: str, report_name: str, author_name: str, require_evaluations: bool = True):
    """Admit one specific published computation and hold its authored input and rows."""
    if not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
        raise ValueError("OA evidence requires an explicit Store run identity")
    root = store.inspect_run(run_id)
    manifest_path = root / "run_manifest.json"
    manifest_record = file_record(manifest_path, "required_evidence")
    with guarded_input_records((manifest_record,)):
        manifest = load_json_object(manifest_path)
        if manifest["execution_status"] != "succeeded":
            raise ValueError("OA evidence requires a successfully published calculation")
        report_path = root / "results" / report_name
        author_path = root / "inputs" / author_name
        records = {root / name: dict(record, path=str(root / name)) for name, record in manifest["files"].items()}
        if any(not path.resolve(strict=True).is_relative_to(root) for path in records):
            raise ValueError("An OA basis member escapes its Store publication")
        with guarded_input_records(records.values()) as verify:
            report = load_json_object(report_path)
            if report.get("role") != role or type(report.get("schema_version")) is not int or report["schema_version"] != 1:
                raise ValueError("OA evidence report has a different product role or version")
            author = load_json_object(author_path)
            inventory_path = root / "inputs/source_inventory.json"
            inventory = load_json_object(inventory_path)
            provenance = {}
            for name, reference in inventory.items():
                reference_path = root / "inputs/source" / name
                sealed = records.get(reference_path)
                if (sealed is None or reference.get("path") != reference_path.relative_to(root).as_posix()
                        or reference.get("bytes") != sealed["bytes"]
                        or str(reference.get("sha256", "")).lower() != sealed["sha256"].lower()):
                    raise ValueError("OA evidence has an uncommitted source identity")
                provenance[name] = sealed["sha256"].lower()
            upstream_path = root / "inputs/upstream_references.json"
            upstream = load_json_object(upstream_path) if upstream_path in records else {}
            author_sha = records[author_path]["sha256"].lower()
            if report["input"]["sha256"].lower() != author_sha:
                raise ValueError("OA evidence report differs from its committed input")
            tables = None
            if require_evaluations:
                references = report["products"]
                if any(product["input_sha256"].lower() != author_sha for product in references.values()):
                    raise ValueError("OA evaluations differ from their committed input")
                tables = read_ideal_evaluation_products(report_path.parent, references)
            verify()
            yield report, author, tables, {
                "run_id": run_id, "manifest": manifest_record, "report": records[report_path],
                "input": records[author_path], "implementation_sha256": provenance, "upstream_references": upstream,
            }
            if store.inspect_run(run_id) != root:
                raise ValueError("OA evidence Store identity changed during use")


def ideal_source_records(modules, resource_names) -> dict:
    source_paths = resolve_python_module_sources(modules)
    package = Path(str(files("msplatform"))).resolve()
    sources = {"msplatform/" + path.relative_to(package).as_posix(): path for path in source_paths.values()}
    sources.update({"msplatform/" + name: package / name for name in resource_names})
    return {name: file_record(path, "required_evidence") for name, path in sources.items()}


@contextmanager
def publish_ideal_run(store, *, source_records, author_record, author_name: str,
                      references: dict, budget: int, decision_record=None, run_id=None):
    """Publish through the ordinary Store writer and keep failed calculation evidence."""
    if type(budget) is not int or budget <= 0:
        raise ValueError("OA calculation budget_bytes must be a positive integer")
    held_records = [author_record, *source_records.values()]
    if decision_record is not None:
        held_records.append(decision_record)
    with guarded_input_records(held_records) as verify:
        run_id, work = store.begin_run(run_id=run_id, scope="orthogonal-accelerator-single-reflection-tof", operation="ideal-tracing")
        with store.run_writer(run_id):
            try:
                with store.reserve(budget):
                    store.mark_running(run_id)
                    author_path = work / "inputs" / author_name
                    author_path.parent.mkdir()
                    freeze_file(Path(author_record["path"]), author_path, retention_role="required_evidence")
                    if decision_record is not None:
                        freeze_file(Path(decision_record["path"]), author_path.with_name("operator_decision.json"),
                                    retention_role="required_evidence")
                    inventory = {}
                    for relative, record in source_records.items():
                        target = work / "inputs/source" / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        frozen = freeze_file(Path(record["path"]), target, retention_role="required_evidence")
                        inventory[relative] = dict(frozen, path=target.relative_to(work).as_posix())
                    write_json_atomic(work / "inputs/source_inventory.json", inventory, allow_nan=False)
                    write_json_atomic(work / "inputs/upstream_references.json", references, allow_nan=False)
                    output = work / "results"
                    output.mkdir()
                    yield run_id, output
                    verify()
                    store.publish_run(work, run_id=run_id)
            except BaseException as error:
                status = store.run_status(run_id)["execution_status"]
                if status == "queued":
                    store.set_queued_reason(run_id, str(error))
                elif status == "running":
                    store.finish_run(run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed",
                                     reason=str(error))
                raise
