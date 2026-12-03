"""Serialize an explicitly resolved RF design for the native preparation protocol."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from msplatform.inputs.rf_design import resolve_design_profile


def write_design_profile_resolution(repo_root: Path, project_id: str,
                                    design_profile_id: str, output: Path) -> dict[str, Any]:
    result = resolve_design_profile(repo_root, project_id, design_profile_id)
    serializable = {
        **result,
        "project_root": str(result["project_root"]),
        "descriptor_path": str(result["descriptor_path"]),
        "registry_path": str(result["registry_path"]),
        "profiles_path": str(result["profiles_path"]),
        "paths": {key: str(value) for key, value in result["paths"].items()},
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(serializable, indent=2) + "\n", encoding="utf-8")
    return serializable


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--project-id", required=True)
    parser.add_argument("--design-profile-id", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    write_design_profile_resolution(args.repo_root, args.project_id, args.design_profile_id, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
