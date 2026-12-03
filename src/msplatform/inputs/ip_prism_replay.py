"""Explicit selection of recorded IP/prism fields for assembly-only replay."""
from dataclasses import dataclass
from pathlib import Path
from msplatform.io.strict_json import load_json_object

ROLE = "ip_prism_replay_assembly"

def validate_replay_contract(contract: dict) -> None:
    """Require explicit source selection and execution-only GUI policy."""
    if (not isinstance(contract, dict) or set(contract) != {"schema_version", "role", "cases", "frontend", "committed_new_bytes", "scope"}
            or type(contract["schema_version"]) is not int or contract["schema_version"] != 1 or contract["role"] != "ip_prism_replay_assembly"):
        raise ValueError("unsupported local replay package contract")
    if (contract["frontend"] != dict(schema_version=2, role="ip_prism_trajectory_display", trajectory_image_control=0)
            or type(contract["frontend"]["schema_version"]) is not int
            or type(contract["frontend"]["trajectory_image_control"]) is not int):
        raise ValueError("GUI replay requires explicit View/Retain control 0")
    cases = contract["cases"]
    if (not isinstance(cases, list) or not cases or any(not isinstance(c, dict) or set(c) != {"source_run", "case_id"} for c in cases)
            or any(not isinstance(c[k], str) or not c[k] for c in cases for k in ("source_run", "case_id"))
            or any(not Path(c["source_run"]).is_absolute() for c in cases)
            or len({c["case_id"] for c in cases}) != len(cases)):
        raise ValueError("explicit unique replay case IDs required; duplicate IDs collide in delivery")
    if (isinstance(contract["committed_new_bytes"], bool) or not isinstance(contract["committed_new_bytes"], int)
            or contract["committed_new_bytes"] <= 0
            or not isinstance(contract["scope"], str) or not contract["scope"]):
        raise ValueError("positive capacity commitment and delivery scope required")



@dataclass(frozen=True)
class PrismReplayAssemblyRequest:
    contract_path: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "contract_path", Path(self.contract_path).resolve(strict=True))
        validate_replay_contract(load_json_object(self.contract_path))

    def validate_artifact_root(self, artifact_root: Path) -> Path:
        root = Path(artifact_root).resolve()
        author = load_json_object(self.contract_path)
        owners = [Path(row["source_run"]).resolve(strict=True) for row in author["cases"]]
        if self.contract_path.is_relative_to(root) or any(root.is_relative_to(owner) for owner in owners):
            raise ValueError("replay Store cannot lie inside a producer or contain the author")
        return root
