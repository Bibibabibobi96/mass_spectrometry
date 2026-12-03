"""Resolve a governed multipole design profile from the canonical project registry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import repository_text_sha256
from msplatform.contracts.machine_contracts import ContractError, validate_schema
from msplatform.components.rf_multipole.design_request_files import (
    apply_typed_operating_mode,
    compile_governed_design_request_file,
    resolved_design_sha256,
    validate_design_request,
)
from msplatform.components.rf_multipole.family_contract import load_family_contract


def _inside(root: Path, relative: str) -> Path:
    path = (root / relative).resolve()
    if path.parent != root.resolve() and root.resolve() not in path.parents:
        raise ContractError(f"design profile path escapes canonical project: {relative}")
    if not path.is_file():
        raise ContractError(f"design profile file is missing: {path}")
    return path


def validate_design_profile_structures(
    descriptor: dict[str, Any], profiles: list[dict[str, Any]],
    *, family_contract_path: Path,
) -> None:
    """Keep pole counts in the project contract, separate from public discovery."""
    family = load_family_contract(family_contract_path)
    structures = family["structural_variants"]
    declared = {item["variant_id"] for item in descriptor["structural_variants"]}
    if set(structures) != declared:
        raise ContractError("multipole physical structures differ from declared structural variants")
    for identity in structures.values():
        if (type(identity.get("radial_order_n")) is not int
                or type(identity.get("electrode_count")) is not int
                or identity["radial_order_n"] not in family["supported_radial_orders"]
                or identity["electrode_count"] != 2 * identity["radial_order_n"]):
            raise ContractError("multipole structural identity has an invalid pole count")
    seen = set()
    for profile in profiles:
        variant = profile.get("structural_variant_id")
        if variant not in structures:
            raise ContractError("design profile has no declared structural variant")
        expected = {
            "project_id": descriptor["project_id"], "family_id": descriptor["family_id"],
            **structures[variant],
        }
        if profile["identity"] != expected:
            raise ContractError("design profile structural identity differs")
        seen.add(variant)
    if seen != declared:
        raise ContractError("structural variant has no design profile")


def rf_project_root(repo_root: Path) -> Path:
    """Return the RF provider in an explicit source or installed package root."""
    repo_root = Path(repo_root).resolve()
    source = repo_root / "src/msplatform/components/rf_multipole"
    if source.is_dir():
        return source
    installed = repo_root / "msplatform/components/rf_multipole"
    if installed.is_dir():
        return installed
    raise ContractError(f"RF provider resources are missing beneath: {repo_root}")


def resolve_design_profile(
    repo_root: Path,
    project_id: str,
    design_profile_id: str,
) -> dict[str, Any]:
    """Resolve and verify a profile without trusting a caller-supplied project root."""
    repo_root = Path(repo_root).resolve()
    project_root = rf_project_root(repo_root)
    registry_path = repo_root / "config" / "project_registry.json"
    registered = None
    if registry_path.is_file():
        registry = json.loads(registry_path.read_text(encoding="utf-8-sig"))
        matches = [item for item in registry["projects"] if item["project_id"] == project_id]
        if len(matches) != 1:
            raise ContractError(f"project registry does not contain one project_id={project_id!r}")
        registered = matches[0]
    descriptor_path = project_root / "config" / "project.json"
    descriptor = json.loads(descriptor_path.read_text(encoding="utf-8-sig"))
    validate_schema(descriptor, "project.schema.json")
    if descriptor["project_id"] != project_id or (
        registered is not None and registered["family_id"] != descriptor["family_id"]
    ):
        raise ContractError("canonical project descriptor differs from project registry")
    profiles_relative = descriptor["contracts"]["design_profiles"]
    if not profiles_relative:
        raise ContractError("project does not register governed design profiles")
    profiles_path = _inside(project_root, profiles_relative)
    profiles = json.loads(profiles_path.read_text(encoding="utf-8-sig"))
    validate_schema(profiles, project_root / "config/contracts/design_profiles.schema.json")
    if profiles["project_id"] != project_id or profiles["family_id"] != descriptor["family_id"]:
        raise ContractError("design profile registry identity differs")
    validate_design_profile_structures(
        descriptor, profiles["profiles"],
        family_contract_path=project_root / "family_contract.json",
    )
    selected = [item for item in profiles["profiles"] if item["design_profile_id"] == design_profile_id]
    if len(selected) != 1:
        raise ContractError(f"design profile is not unique: {design_profile_id!r}")
    profile = selected[0]
    paths = {
        "design_request": _inside(project_root, profile["design_request"]),
        "design_variables": _inside(project_root, profile["design_variables"]),
        "optimization_envelope": _inside(project_root, profile["optimization_envelope"]),
    }
    for label, path in paths.items():
        if repository_text_sha256(path) != profile["sha256"][label]:
            raise ContractError(f"design profile hash is stale: {label}")
    request = json.loads(paths["design_request"].read_text(encoding="utf-8-sig"))
    validate_design_request(request)
    validate_schema(json.loads(paths["design_variables"].read_text(encoding="utf-8-sig")), "design_variable_catalog.schema.json")
    validate_schema(json.loads(paths["optimization_envelope"].read_text(encoding="utf-8-sig")), "optimization_envelope.schema.json")
    options = profile["project_options"]
    resolved_design = None
    mode_id = profile.get("mode_id")
    if mode_id is not None:
        try:
            modes_relative = profiles["operating_mode_registry"]
            expected_modes_sha256 = profiles["operating_mode_registry_sha256"]
        except KeyError as error:
            raise ContractError(
                "typed design profile is missing its operating mode registry"
            ) from error
        modes_path = _inside(project_root, modes_relative)
        if repository_text_sha256(modes_path) != expected_modes_sha256:
            raise ContractError("operating mode registry hash is stale")
        modes = json.loads(modes_path.read_text(encoding="utf-8-sig"))
        request = apply_typed_operating_mode(request, modes, mode_id)
        paths["operating_mode_registry"] = modes_path
    if mode_id is not None:
        resolved_design = compile_governed_design_request_file(
            paths["design_request"],
            paths["design_variables"],
            paths["optimization_envelope"],
            expected_identity=profile["identity"],
            provenance_root=repo_root,
            operating_mode_registry_path=paths.get("operating_mode_registry"),
            mode_id=mode_id,
            repository_text_sources=True,
        )
    if request["identity"] != profile["identity"]:
        raise ContractError("design request identity differs from design profile")
    if request["geometry_mm"].get("enclosure", {"model": "bare"})["model"] != options["topology"]["enclosure_model"]:
        raise ContractError("design request enclosure model differs from design profile")
    if request["segmentation"]["strategy"] != options["topology"]["segmentation_strategy"]:
        raise ContractError("design request segmentation differs from design profile")
    if request["axial_drive"]["topology"] != options["topology"]["axial_drive_topology"]:
        raise ContractError("design request axial-drive topology differs from design profile")
    result = {
        "project_root": project_root,
        "descriptor_path": descriptor_path,
        "registry_path": registry_path,
        "profiles_path": profiles_path,
        "profile": profile,
        "paths": paths,
    }
    if resolved_design is not None:
        result["resolved_design"] = resolved_design
    return result



PROFILE_RESOURCES = {
    "official": {
        "request": "src/msplatform/components/rf_multipole/variants/quadrupole/config/requests/official.json",
        "design_variables": "src/msplatform/components/rf_multipole/variants/quadrupole/config/design_variables_nonsegmented.json",
        "optimization_envelope": "src/msplatform/components/rf_multipole/variants/quadrupole/config/optimization_envelope_official.json",
        "output": "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_official.json",
    },
    "interface": {
        "request": "src/msplatform/components/rf_multipole/variants/quadrupole/config/requests/official.json",
        "design_variables": "src/msplatform/components/rf_multipole/variants/quadrupole/config/design_variables_nonsegmented.json",
        "optimization_envelope": "src/msplatform/components/rf_multipole/variants/quadrupole/config/optimization_envelope_official.json",
        "output": "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_official.json",
    },
    "mass_filter": {
        "request": "src/msplatform/components/rf_multipole/variants/quadrupole/config/requests/mass_filter.json",
        "design_variables": "src/msplatform/components/rf_multipole/variants/quadrupole/config/design_variables_nonsegmented.json",
        "optimization_envelope": "src/msplatform/components/rf_multipole/variants/quadrupole/config/optimization_envelope_mass_filter.json",
        "output": "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_mass_filter.json",
    },
}
EXPECTED_IDENTITY = {
    "project_id": "rf_multipole_ion_optics",
    "family_id": "rf_multipole_ion_optics",
    "radial_order_n": 2,
    "electrode_count": 4,
}


def profile_paths(project_root: Path) -> dict[str, dict[str, Path]]:
    """Resolve the named research inputs beneath an explicit project root."""
    prefix = Path("src/msplatform/components/rf_multipole")
    return {
        name: {key: project_root / Path(value).relative_to(prefix) for key, value in resources.items()}
        for name, resources in PROFILE_RESOURCES.items()
    }


def resolve(
    profile: str, *, project_root: Path, repository_root: Path,
    profiles: dict[str, dict[str, Path]] | None = None,
) -> dict:
    """Compile one named full request through the canonical component compiler."""
    selected = (profiles or profile_paths(project_root))[profile]
    resolved = compile_governed_design_request_file(
        selected["request"],
        selected["design_variables"],
        selected["optimization_envelope"],
        expected_identity=EXPECTED_IDENTITY,
        provenance_root=repository_root,
    )
    resource_keys = {
        "design_request": "request",
        "design_variables": "design_variables",
        "optimization_envelope": "optimization_envelope",
    }
    for source in resolved["sources"]:
        source["path"] = PROFILE_RESOURCES[profile][resource_keys[source["label"]]]
    resolved["resolved_sha256"] = resolved_design_sha256(resolved)
    return resolved
