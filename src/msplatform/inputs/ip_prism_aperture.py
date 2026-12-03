"""Explicit recorded aperture comparison author selection; no native execution."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from msplatform.io.strict_json import load_json_object


ROLE = "ip_prism_recorded_aperture_comparison"


def _identifier(value: object) -> bool:
    return isinstance(value, str) and bool(value) and all(c.isascii() and (c.isalnum() or c in "_-") for c in value)


def validate_aperture_contract(contract: dict) -> None:
    """Fail closed on unknown author fields and ambiguous case selections."""
    required = {"schema_version", "role", "comparisons", "committed_new_bytes", "claim"}
    if (
        not isinstance(contract, dict)
        or set(contract) != required
        or type(contract["schema_version"]) is not int
        or contract["schema_version"] != 1
        or contract["role"] != ROLE
    ):
        raise ValueError("unsupported recorded aperture comparison contract")
    if (
        type(contract["committed_new_bytes"]) is not int
        or contract["committed_new_bytes"] <= 0
        or not isinstance(contract["claim"], str)
        or not contract["claim"]
    ):
        raise ValueError("positive capacity commitment and explicit claim required")
    rows = contract["comparisons"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("nonempty comparisons required")
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != {
            "comparison_id",
            "baseline_case",
            "physical_case",
            "virtual_thin_plane",
            "downstream_plane_name",
        }:
            raise ValueError("complete aperture comparison fields required")
        name = row["comparison_id"]
        if not _identifier(name) or name in seen:
            raise ValueError("distinct path-safe comparison IDs required")
        seen.add(name)
        if row["virtual_thin_plane"] not in {"front", "center", "back"} or not _identifier(
            row["downstream_plane_name"]
        ):
            raise ValueError("explicit thin plane and downstream observation required")
        for key in ("baseline_case", "physical_case"):
            case = row[key]
            if (
                not isinstance(case, dict)
                or set(case) != {"producer_run", "case_id"}
                or not isinstance(case["producer_run"], str)
                or not case["producer_run"]
                or not _identifier(case["case_id"])
            ):
                raise ValueError("explicit producer and case identity required")


@dataclass(frozen=True)
class RecordedPrismApertureRequest:
    contract_path: Path

    def __post_init__(self) -> None:
        object.__setattr__(self, "contract_path", Path(self.contract_path).resolve(strict=True))
        validate_aperture_contract(load_json_object(self.contract_path))

    def validate_artifact_root(self, artifact_root: Path) -> Path:
        root = Path(artifact_root).resolve()
        contract = load_json_object(self.contract_path)
        validate_aperture_contract(contract)
        owners = [
            Path(row[side]["producer_run"]).resolve(strict=True)
            for row in contract["comparisons"]
            for side in ("baseline_case", "physical_case")
        ]
        if any(root.is_relative_to(owner) for owner in owners) or self.contract_path.is_relative_to(root):
            raise ValueError("recorded aperture Store must be outside original sources and author")
        return root
