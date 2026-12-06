"""Capture the explicitly selected approved OA design author and its bound request."""
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import ContractError,load_json,sha256,validate_schema


OA_DESIGN_PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


def read_proposal_request(proposal_path: Path):
    """Read exact proposal/request bytes; never run design or native calculations."""
    proposal_path=proposal_path.resolve()
    proposal = load_json(proposal_path)
    validate_design_change(proposal)
    request_path = Path(proposal["request"]["path"])
    if not request_path.is_absolute():
        request_path = (proposal_path.parent / request_path).resolve()
    if sha256(request_path) != proposal["request"]["sha256"]:
        raise ValueError("design request hash differs from OA design change")
    request = load_json(request_path)
    return proposal,request_path,request


def validate_design_change(proposal):
    """The sole current author envelope admission, also used for material reuse."""
    if not isinstance(proposal,dict) or type(proposal.get("schema_version")) is not int or proposal["schema_version"]!=2:
        raise ContractError("OA design change requires integer schema_version 2")
    validate_schema(proposal, "oa_design_change.schema.json")
    if proposal["project_id"] != OA_DESIGN_PROJECT_ID:
        raise ValueError(
            "OA design change project_id must be "
            "single_reflection_oa_tof_mass_analyzer"
        )


def select_oa_design_sources(science_root: Path) -> dict[str,Path]:
    """Select fixed current science files under one explicit checkout or component data root.

    This is input selection only. It creates no execution identity, discovers no
    parent directory, and does not choose another numerical profile or history.
    """
    root=Path(science_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f'OA science root is not a directory: {root}')
    project=root if (root/'config/baseline.json').is_file() else root/'src/msplatform/components/single_reflection_oa_tof'
    config=project/'config'
    return dict(root=root,baseline=config/'baseline.json',
        catalog=config/'design_variables.json',envelope=config/'optimization_envelope.json',
        numerics=config/'solver_numerics.json',mode=config/'modes/current_design.json',
        analysis_contract=config/'analysis_contract.json')


@dataclass(frozen=True)
class OaTwoZoneComsolRequest:
    resolved_contract: Mapping[str, Any]
    analysis_contract: Mapping[str, Any]
    particle_source_record: Mapping[str, Any]
    particle_source_validation_record: Mapping[str, Any]
    particle_source_seed: int


@dataclass(frozen=True)
class OaTwoZoneSimionEvaluationRequest:
    """Existing exact materials; this operation builds its own protected runtime.

    File records preserve original byte authority, including the resolved
    contract's baseline hash. No prior run plan or mutable runtime is accepted.
    """

    resolved_contract: Mapping[str, Any]
    baseline: Mapping[str, Any]
    source_ion: Mapping[str, Any]
    source_validation: Mapping[str, Any]
    layout_reference: Mapping[str, Any]
    particle_seed: int
    pa_producer_handoffs: tuple[tuple[Path, Path], ...] = ()
    handoff_artifact_root: Path | None = None
