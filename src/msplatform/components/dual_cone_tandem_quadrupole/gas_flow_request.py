"""Resolve explicit dual-cone gas science and its original frozen identities."""
from __future__ import annotations

import base64
import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any

from msplatform.components.dual_cone_tandem_quadrupole.geometry import validate_baseline, resolve_geometry, serialized
from msplatform.components.dual_cone_tandem_quadrupole.gas_field_validation import _load_json, SCIENCE_ROLE, NUMERICS_ROLE
from msplatform.components.dual_cone_tandem_quadrupole.gas_environment import project_dual_cone_flow_science, resolve_dual_cone_conditions
from msplatform.contracts.particle_physics import REFERENCE_DATASET_SHA256
from msplatform.io.manifest_records import file_record, verify_record

PROJECT = "dual_cone_tandem_quadrupole"


def resolve_gas_flow_request(
    baseline_path: Path, geometry_path: Path, science_path: Path, numerics_path: Path, environment_path: Path
) -> dict[str, Any]:
    """Bind explicit contracts; preserve the original exact geometry freshness check."""
    data_root = files("msplatform").joinpath("physics/data")
    paths = dict(baseline=baseline_path, geometry=geometry_path, science=science_path, numerics=numerics_path,
                 environment=environment_path, species_data=Path(str(data_root.joinpath("nitrogen.json"))),
                 constants_data=Path(str(data_root.joinpath("reference.json"))),
                 transport_data=Path(str(data_root.joinpath("nitrogen_transport_300k.json"))))
    if any(not Path(path).is_absolute() for path in paths.values()):
        raise ValueError("Gas-flow inputs require explicit absolute paths")
    snapshots = {name: Path(paths[name]).read_bytes() for name in ("baseline", "environment")}
    records = {name: file_record(Path(path), "required_evidence") for name, path in paths.items() if name not in snapshots}
    for name, data in snapshots.items():
        records[name] = dict(path=str(Path(paths[name]).resolve()), exists=True, bytes=len(data),
            sha256=hashlib.sha256(data).hexdigest().upper(), retention_role="required_evidence")
    baseline = validate_baseline(json.loads(snapshots["baseline"].decode("utf-8-sig")))
    expected = serialized(resolve_geometry(baseline))
    if Path(geometry_path).read_text(encoding="utf-8-sig") != expected:
        raise ValueError("Gas-flow resolved geometry is stale")
    science = _load_json(Path(science_path), SCIENCE_ROLE)
    if science["schema_version"] != 2:
        raise ValueError("current gas-flow execution requires model-only science schema 2")
    environment = json.loads(snapshots["environment"].decode("utf-8-sig"))
    geometry = json.loads(Path(geometry_path).read_text(encoding="utf-8-sig"))
    conditions = resolve_dual_cone_conditions(environment, geometry)
    if records["species_data"]["sha256"].lower() != conditions["species_data"]["dataset_sha256"]:
        raise ValueError("nitrogen dataset differs from the resolved environment")
    if records["constants_data"]["sha256"].upper() != REFERENCE_DATASET_SHA256:
        raise ValueError("reference constants dataset differs from the imported authority")
    if records["transport_data"]["sha256"].lower() != conditions["transport_data"]["dataset_sha256"]:
        raise ValueError("nitrogen transport dataset differs from the imported authority")
    projected_science = project_dual_cone_flow_science(science, conditions)
    numerics = _load_json(Path(numerics_path), NUMERICS_ROLE)
    if science["model_id"] != numerics["model_id"] or science["physics"]["comsol_interface"] != "HighMachNumberFlow":
        raise ValueError("Gas-flow model or HighMachNumberFlow interface differs")
    names = numerics["artifact_names"]
    if (
        set(names) != {"model", "field_csv", "field_metadata"}
        or any(
            not isinstance(name, str) or Path(name).name != name or name in {"", ".", ".."} for name in names.values()
        )
        or len(set(names.values())) != 3
    ):
        raise ValueError("Gas-flow artifact names must be distinct filenames")
    for name, record in records.items():
        if name not in snapshots:
            verify_record("gas-flow " + name, record)
    return dict(
        project_id=PROJECT,
        model_id=science["model_id"],
        claim_scope=science["claim_scope"],
        inputs=records,
        artifact_names=names,
        projected_science=projected_science,
        author_snapshots={name: base64.b64encode(data).decode("ascii") for name, data in snapshots.items()},
    )
