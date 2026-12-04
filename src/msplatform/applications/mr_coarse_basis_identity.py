"""Private coarse-donor identity worker for the current MR response-bank stage.

The existing parent Store owns source selection and protection. This worker reads
only frozen contracts and the existing PA metadata/reopen-evidence validator;
it neither hashes PA payloads nor creates a Store or native execution lifecycle.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from msplatform.adapters.simion.mr_response_bank import derive_coarse_basis_identity
from msplatform.adapters.simion.pa_family_records import validate_store_pa_family_cache
from msplatform.io.file_identity import file_sha256
from msplatform.contracts.mr_corridor_freeze import RECIPE_NAME
from msplatform.results.mr_corridor_inputs import read_frozen_corridor_inputs
from msplatform.applications.mr_response_bank_worker import require_identity_output_disjoint
from msplatform.execution.recorded_file_removal import write_json_atomic


def require_output_disjoint(output: Path, recipe_path: Path, manifest_path: Path,
                            builder_path: Path, simion_executable: Path) -> None:
    """Keep the frozen package and immutable generation free from new outputs."""
    require_identity_output_disjoint(output,recipe_path.parent,simion_executable)
    target = output.resolve()
    if target.is_relative_to(recipe_path.parent.resolve()) or target.is_relative_to(manifest_path.parent.resolve()):
        raise ValueError('coarse donor identity output enters an immutable input directory')
    for path in (manifest_path,builder_path):
        if target == path.resolve() or (output.exists() and path.exists() and os.path.samefile(output,path)):
            raise ValueError('coarse donor identity output aliases an input')


def prepare_identity(recipe_path: Path, coarse_manifest_path: Path, builder_path: Path,
                     simion_executable: Path, simion_release: str) -> tuple[dict[str,Any],tuple[str,...]]:
    """Read the exact frozen recipe and current Store PA metadata, without PA I/O."""
    if recipe_path.name != RECIPE_NAME:
        raise ValueError('coarse donor identity requires the exact frozen response recipe')
    _,_,recipe,_ = read_frozen_corridor_inputs(recipe_path.parent)
    if type(recipe.get('schema_version')) is not int or recipe['schema_version'] != 2:
        raise ValueError('coarse donor identity requires the current schema 2 response recipe')
    initial = json.loads(coarse_manifest_path.read_text(encoding='utf-8-sig'))
    if (coarse_manifest_path.name != 'cache_manifest.json' or type(initial.get('schema_version')) is not int
            or initial['schema_version'] != 3):
        raise ValueError('coarse donor identity requires a current Store generation')
    manifest = validate_store_pa_family_cache(coarse_manifest_path.parent,identity=initial['identity'],
        expected_filenames=initial['filenames'],verify_payload=False)
    generation = recipe['coarse_raw_generation_identity']
    member = recipe['coarse_raw_member']
    records = manifest['files']
    if (manifest['cache_key'] != str(generation['cache_key']).upper()
            or manifest['generation_sha256'] != str(generation['generation_sha256']).upper()
            or manifest['filenames'] != [recipe['coarse_raw_member']['name']]
            or len(records) != 1 or set(member) != {'name','bytes','sha256'}
            or records[0]['name'] != member['name'] or records[0]['bytes'] != member['bytes']
            or str(records[0]['sha256']).upper() != str(member['sha256']).upper()):
        raise ValueError('coarse donor recipe generation differs from its Store manifest')
    return derive_coarse_basis_identity(recipe,manifest,builder_sha256=file_sha256(builder_path),
        simion_executable_sha256=file_sha256(simion_executable),simion_release=simion_release)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--coarse-manifest", type=Path, required=True)
    parser.add_argument("--builder", type=Path, required=True)
    parser.add_argument("--simion-executable", type=Path, required=True)
    parser.add_argument("--simion-release", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    require_output_disjoint(args.output,args.recipe,args.coarse_manifest,args.builder,args.simion_executable)
    identity, names = prepare_identity(
        args.recipe, args.coarse_manifest, args.builder,
        args.simion_executable, args.simion_release,
    )
    require_output_disjoint(args.output,args.recipe,args.coarse_manifest,args.builder,args.simion_executable)
    write_json_atomic(args.output,json.loads(json.dumps(identity,sort_keys=True)),allow_nan=False)
    print(json.dumps({"identity": str(args.output.resolve()), "filenames": list(names)}, sort_keys=True))
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
