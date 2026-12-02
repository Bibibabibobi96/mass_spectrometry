"""Assess explicit current RF evidence without new solver or Store execution."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path

from msplatform.components.rf_multipole.integration_assessment import synthesize_integration
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record
from msplatform.io.strict_json import load_json_object
from msplatform.results.rf_cross_solver import validate_comparison_result


def assess_integration(component_regression: dict, interface_comparison: dict,
                       field_convergence: dict, phase_diagnostics: dict,
                       internal_release: dict, mode: dict, *, output_directory: Path,
                       integration_contract: dict | None = None,
                       functional_result: dict | None = None) -> dict:
    """Keep distinct experiments distinct and bind targets to the actual interface mode."""
    inputs = {name: validate_file_record(value, name) for name, value in (
        ("component_regression", component_regression), ("interface_comparison", interface_comparison),
        ("field_convergence", field_convergence), ("phase_diagnostics", phase_diagnostics),
        ("internal_release", internal_release), ("mode", mode),
        ("integration_contract", integration_contract), ("functional_result", functional_result))
        if value is not None or name not in {"integration_contract", "functional_result"}}
    for record in inputs.values():
        if not Path(record["path"]).is_absolute():
            raise ValueError("RF integration assessment requires explicit absolute FileRecords")
    output = Path(output_directory).resolve()
    paths = {name: output/(name+".json") for name in (
        "edge_localization", "interface_error_budget", "oatof_integration_gate")}
    for destination in paths.values():
        for record in inputs.values():
            source = record_path(record)
            if (destination == source or destination.exists() and source.exists()
                    and destination.samefile(source)):
                raise ValueError("RF integration output aliases a declared input")
    with ExitStack() as held:
        for record in inputs.values():
            held.enter_context(guarded_file_identity(record_path(record),
                expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        documents = {name: load_json_object(record_path(record)) for name, record in inputs.items()}
        for name, role, scientific_mode in (
            ("component_regression", "rf_quadrupole_no_collision_cross_solver_result", "transport_no_collision"),
            ("interface_comparison", "rf_quadrupole_interface_readiness_cross_solver_result", "transport_interface_readiness")):
            document = documents[name]
            if type(document.get("schema_version")) is not int or document["schema_version"] != 3:
                raise ValueError("Current RF integration requires schema3 comparison results; historical results are read-only")
            validate_comparison_result(document, role, scientific_mode)
        interface = documents["interface_comparison"]
        mode_document = documents["mode"]
        if mode_document.get("mode") != "transport_interface_readiness":
            raise ValueError("RF integration target mode identity differs")
        if (not isinstance(interface.get("inputs"), dict)
                or str(interface["inputs"].get("mode_contract_sha256", "")).upper()
                != inputs["mode"]["sha256"].upper()):
            raise ValueError("RF interface comparison differs from its explicit frozen target mode")
        result = synthesize_integration(documents["component_regression"], interface,
            documents["field_convergence"], documents["phase_diagnostics"], documents["internal_release"],
            mode_document["candidate_acceptance_targets"],
            integration_contract=documents.get("integration_contract"),
            functional_result=documents.get("functional_result"),
            integration_contract_source=str(record_path(inputs["integration_contract"])) if integration_contract is not None else None,
            functional_result_source=str(record_path(inputs["functional_result"])) if functional_result is not None else None)
        output.mkdir(parents=True, exist_ok=True)
        for name, document in result.items():
            paths[name].write_text(json.dumps(document, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
        return dict(documents=result, output_records={name: file_record(path) for name, path in paths.items()})
