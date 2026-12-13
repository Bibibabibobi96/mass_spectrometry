"""Authorize and publish the platform's explicit CSV export."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack
from pathlib import Path
import tempfile

from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object
from msplatform.results import export as csv_tables


def _owning_store(path: Path) -> Path | None:
    return next((directory for directory in path.parents
                 if (directory / ".msplatform-store").is_file()), None)


def _publication_directory(reference: Path) -> Path:
    directory = reference.parent
    fallback = directory.parent if directory.name == "results" else directory
    return next((directory for directory in reference.parents
                 if (directory / "run_manifest.json").is_file()), fallback)


def _export_destination(output: Path, publication: Path) -> Path:
    target = output.resolve()
    if (target.is_relative_to(publication)
            or _owning_store(target) is not None
            or any((parent / "run_manifest.json").is_file() for parent in target.parents)):
        raise ValueError("CSV export must be outside published directories and ArtifactStore roots")
    if output.is_symlink() or target.exists():
        raise FileExistsError(f"CSV export refuses to overwrite: {output}")
    return target


def _claim_publication(held: ExitStack, reference: Path, publication: Path, artifact_root: Path | None):
    store_root = _owning_store(reference)
    if artifact_root is None:
        if store_root is not None:
            raise ValueError("Select the owning --artifact-root to export from a Store run")
        return None
    requested_root = Path(artifact_root).resolve(strict=True)
    if requested_root != store_root or not (requested_root / "catalog.sqlite").is_file():
        raise ValueError("Result reference does not belong to the selected ArtifactStore")

    from msplatform.execution.native_source_guard import guard_store_manifests
    from msplatform.storage import ArtifactStore

    store = ArtifactStore(requested_root)
    manifest = publication / "run_manifest.json"
    if publication.relative_to(requested_root).parts[:1] == ("runs",):
        held.enter_context(guarded_input_records([file_record(manifest)]))
        run_id = load_json_object(manifest).get("run_id")
        if not isinstance(run_id, str) or store.inspect_run(run_id) != publication:
            raise ValueError("Published result run identity differs")
        return store, run_id
    held.enter_context(guard_store_manifests(store, (file_record(manifest),)))
    return None


def export_csv(kind: str, reference: Path | Mapping, output: Path, *,
               table: str | None = None, artifact_root: Path | None = None) -> dict:
    """Create one explicit CSV outside the source publication and return its file record.

    A caller may bind a reference's existing size and hash with a FileRecord.
    No target is visible until all batches and source identities validate.
    """
    if kind not in csv_tables.CSV_KINDS:
        raise ValueError(f"Unsupported CSV result kind: {kind}")
    if (table is not None) != (kind in csv_tables._NAMED_TABLES):
        requirement = "requires" if kind in csv_tables._NAMED_TABLES else "does not accept"
        raise ValueError(f"CSV result kind {kind} {requirement} --table")
    record = (dict(validate_file_record(reference, "CSV result reference")) if isinstance(reference, Mapping)
              else file_record(Path(reference).resolve(strict=True)))
    selected = Path(record["path"]).resolve(strict=True)
    record["path"] = str(selected)
    publication = _publication_directory(selected)
    output = Path(output)
    with ExitStack() as held:
        if kind == "mr-recorded-joint-diagnostics" and publication == selected.parent:
            from msplatform.results.mr_joint_output import guard_joint_publication

            publication = held.enter_context(guard_joint_publication(selected))
        target = _export_destination(output, publication)
        regular_run = _claim_publication(held, selected, publication, artifact_root)
        with (guarded_input_records((record,), output_paths=(target,)),
              csv_tables._open_export_batches(kind, record, table, publication,
                  store_run_id=regular_run[1] if regular_run is not None else None) as (schema, batches)):
            target.parent.mkdir(parents=True, exist_ok=True)
            if _export_destination(output, publication) != target:
                raise ValueError("CSV export destination changed")
            directory = held.enter_context(tempfile.TemporaryDirectory(prefix=".msplatform-csv-", dir=target.parent))
            temporary = Path(directory) / "export.csv"
            csv_tables._write_csv(temporary, schema, batches)
        if regular_run is not None:
            store, run_id = regular_run
            if store.inspect_run(run_id) != publication:
                raise ValueError("Published result run identity differs")
        result = file_record(temporary, "required_evidence", recorded_path=target)
        result.pop("retention_role")
        if _export_destination(output, publication) != target:
            raise ValueError("CSV export destination changed")
        publish_new_file(temporary, target)
        return result
