"""Publish the common typed diagnostic products for an owned GUI Fly."""
from pathlib import Path
import json

from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record, freeze_file
from msplatform.results.ip_diagnostics import TABLES as DIAGNOSTIC_TABLES, open_ip_diagnostic_table
from msplatform.results.ip_post_extraction import TABLES as PACKET_TABLES, open_ip_post_extraction_table


_SECTION = ("structure_sections", "timed_clouds_sections", "extraction_clouds_sections")
_FIGURES = ("stage_phase_space", "cooling_stage_energy", "population_evolution")
_PACKET = "post_extraction_packet"


def publish_gui_population_diagnostics(scratch: Path, run: Path, authorized_preparation_inputs):
    """Retain the complete common population report, with no private-wire path aliases.

    Each prepared input record must have been selected by the prepared Store
    manifest, not by the renderer. The caller has already published the two
    canonical GUI particle products and authenticated this result suite.
    """
    staging = scratch / "results"
    final = run / "results"
    source_pairs = {}
    outputs = []

    def authorize(private, public, *, recorded_path=None):
        left = file_record(private)
        right = file_record(public)
        if (left["bytes"], left["sha256"].upper()) != (right["bytes"], right["sha256"].upper()):
            raise ValueError(f"GUI diagnostic authority bytes differ: {private.name}")
        source_pairs[private] = (left, recorded_path or public.name)

    def transfer(name):
        private, public = staging / name, final / name
        freeze_file(private, public, retention_role="required_evidence")
        authorize(private, public)
        outputs.append(public)

    def rebind(record):
        path = Path(record["path"])
        if not path.is_absolute():
            path = staging / path
        if path not in source_pairs:
            raise ValueError(f"GUI diagnostic did not consume an admitted typed or prepared input: {path.name}")
        file, path = source_pairs[path]
        if (str(record.get("sha256", "")).upper() != file["sha256"].upper()
                or ("bytes" in record and record["bytes"] != file["bytes"])):
            raise ValueError("GUI diagnostic input digest no longer matches its admitted file")
        return {**record, "path": str(path)}

    def read(name):
        return json.loads((staging / name).read_bytes())

    def bind_logical_run(document):
        if document.get("source_run") != str(scratch):
            raise ValueError("GUI diagnostic records a different original analysis run")
        document["source_run"] = ".."  # relative to the owning results directory

    def contains_private(value):
        if isinstance(value, dict):
            return any(contains_private(part) for part in value.values())
        if isinstance(value, list):
            return any(contains_private(part) for part in value)
        return isinstance(value, str) and scratch.as_posix().casefold() in value.replace("\\\\", "/").casefold()

    def write_json(name, document):
        # Defense in depth only: authority comes from the explicit fields above;
        # never string-rewrite an unknown path in nested data or notes.
        if contains_private(document):
            raise ValueError("unexpected private work path in GUI diagnostic result")
        output = final / name
        write_json_atomic(output, document, allow_nan=False, replace=False)
        outputs.append(output)
        return output

    for name in ("resolved_model.json", "diagnostics.json", "source_context.json"):
        private = scratch / "inputs" / name
        if name == "source_context.json" and not private.is_file():
            continue
        record = authorized_preparation_inputs[name]
        authorized = Path(record["path"])
        if (file_record(private)["sha256"].upper() != record["sha256"].upper()
                or file_record(authorized)["sha256"].upper() != record["sha256"].upper()):
            raise ValueError("GUI analysis did not consume the exact frozen prepared input")
        target = run / "inputs" / name
        freeze_file(authorized, target, retention_role="required_evidence")
        authorize(private, target, recorded_path=f"../inputs/{name}")
        outputs.append(target)
    for name in ("particle_state.parquet", "sampled_trajectory.parquet"):
        authorize(staging / name, final / name)

    def check(open_table, metadata, table):
        # The existing context drains bounded batches and verifies completeness.
        with open_table(file_record(metadata), table, batch_size=65536):
            pass

    for name in ("diagnostics_summary.json", "cooling_distributions.json"):
        document = read(name)
        if contains_private(document):
            raise ValueError("GUI population summary has private-path dependencies")
        transfer(name)
    for name in DIAGNOSTIC_TABLES:
        check(open_ip_diagnostic_table, staging / "diagnostics_summary.json", name)
        transfer(f"diagnostic_{name}.parquet")
        check(open_ip_diagnostic_table, final / "diagnostics_summary.json", name)

    for name in PACKET_TABLES:
        check(open_ip_post_extraction_table, staging / "post_extraction_statistics.json", name)
        transfer(f"post_extraction_{name}.parquet")
    stats_name = "post_extraction_statistics.json"
    stats = read(stats_name)
    bind_logical_run(stats)
    stats_target = write_json(stats_name, stats)
    for name in PACKET_TABLES:
        check(open_ip_post_extraction_table, stats_target, name)

    for role in (*_SECTION, *_FIGURES, _PACKET):
        for suffix in ("png", "svg"):
            transfer(f"{role}.{suffix}")
        filename = f"{role}.metadata.json"
        doc = read(filename)
        bind_logical_run(doc)
        expected = "read_only_section_diagnostic" if role in _SECTION else (
            "post_extraction_recorded_state_diagnostics" if role == _PACKET else "ion_processor_diagnostic_figure")
        if doc.get("role") != expected:
            raise ValueError("GUI renderer role differs")
        key = "sources" if role in _SECTION else "source_records"
        doc[key] = [rebind(row) for row in doc[key]]
        if role in _FIGURES:
            if doc.get("schema_version") != 2:
                raise ValueError("current GUI population figure requires bound cohort and efficiency metadata")
            cohort = doc["displayed_cohort"]
            state = rebind(cohort["particle_state"])
            summary = rebind(doc["efficiency_summary"])
            if (cohort["event"] != "source" or cohort["order"] != "ascending_particle_id"
                    or state["path"] != "particle_state.parquet" or state not in doc[key]
                    or summary["path"] != "diagnostics_summary.json"):
                raise ValueError("GUI population figure binds a different cohort or efficiency authority")
            doc["displayed_cohort"] = {**cohort, "particle_state": state}
            doc["efficiency_summary"] = summary
        if role in _SECTION:
            doc["recorded_state_table"] = rebind(doc["recorded_state_table"])
        if role == _PACKET:
            original = file_record(staging / stats_name, recorded_path=stats_name)
            if doc["statistics"] != original:
                raise ValueError("GUI packet report binds a different statistics file")
            doc["statistics"] = file_record(stats_target, recorded_path=stats_name)
        if {Path(row["path"]).name for row in doc["outputs"]} != {f"{role}.png", f"{role}.svg"}:
            raise ValueError("GUI figure delivery does not contain its declared image formats")
        doc["outputs"] = [rebind(row) for row in doc["outputs"]]
        write_json(filename, doc)
    return outputs
