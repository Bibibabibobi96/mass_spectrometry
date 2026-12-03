"""Publish assessment of recorded RF evidence in the explicit ArtifactStore."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from msplatform.components.rf_multipole.integration_assessment import synthesize_integration
from msplatform.components.rf_multipole.transport_comparison import validate_transport_mode
from msplatform.io.manifest_records import file_record, record_path
from msplatform.io.strict_json import load_json_object
from msplatform.results.rf_cross_solver import validate_comparison_result


_FIELDS = ('component_regression', 'interface_comparison', 'field_convergence',
           'phase_diagnostics', 'internal_release', 'mode', 'integration_contract', 'functional_result')


def assess_integration(request, *, artifact_store, budget_bytes: int) -> dict:
    """Keep completion separate from the unchanged scientific gate conclusion."""
    from msplatform.execution.owner import publish_recorded_analysis
    from msplatform.inputs.rf_interface_assessment import RFInterfaceAssessmentRequest
    from msplatform.components.rf_multipole import integration_assessment as science, transport_comparison
    from msplatform.results import rf_cross_solver as comparison
    from msplatform.inputs import rf_interface_assessment as author

    if type(request) is not RFInterfaceAssessmentRequest:
        raise TypeError('expected RFInterfaceAssessmentRequest')
    inputs = {name: getattr(request, name) for name in _FIELDS if getattr(request, name) is not None}
    code = [file_record(Path(module.__file__).resolve(strict=True), 'required_evidence')
            for module in (sys.modules[__name__], science, transport_comparison, comparison, author)]
    def build(work):
        result = _assess_recorded_inputs(inputs)
        for name, document in result.items():
            (work/(name+'.json')).write_text(json.dumps(document, indent=2,
                ensure_ascii=False, allow_nan=False)+'\n', encoding='utf-8')
        return result

    result, run_id, published = publish_recorded_analysis(artifact_store, budget_bytes=budget_bytes,
        request=dict(schema_version=1, role='rf_interface_assessment_request', inputs=inputs, code=code,
                     solver_execution='none'), build=build)
    return dict(status='succeeded', scientific_status=result['oatof_integration_gate']['status'],
        store_run_id=run_id, store_run_path=str(published), documents=result,
        output_records={name: file_record(published/(name+'.json')) for name in result})


def _assess_recorded_inputs(inputs):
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
    validate_transport_mode(mode_document, "transport_interface_readiness")
    if (not isinstance(interface.get("inputs"), dict)
            or str(interface["inputs"].get("mode_contract_sha256", "")).upper()
            != inputs["mode"]["sha256"].upper()):
        raise ValueError("RF interface comparison differs from its explicit frozen target mode")
    result = synthesize_integration(documents["component_regression"], interface,
        documents["field_convergence"], documents["phase_diagnostics"], documents["internal_release"],
        mode_document["interface_acceptance_targets"],
        integration_contract=documents.get("integration_contract"),
        functional_result=documents.get("functional_result"),
        integration_contract_source=str(record_path(inputs["integration_contract"])) if "integration_contract" in inputs else None,
        functional_result_source=str(record_path(inputs["functional_result"])) if "functional_result" in inputs else None)
    return result
