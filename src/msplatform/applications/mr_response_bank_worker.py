"""Private argv transport for the existing MR detached-response build stage.

Reads only its explicit frozen inputs and invokes the technical receipt/identity
operations. The caller retains the sole Store and native execution lifecycle.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from msplatform.adapters.simion import mr_response_bank as _bank
from msplatform.results import mr_corridor_inputs as _inputs
from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.io.file_identity import file_sha256


def prepare_response_bank_identity(frozen_input_directory: Path, *, simion_executable: Path,
                                   simion_release: str) -> dict[str, Any]:
    """Admit the exact small frozen receipt, without reopening any PA payload."""
    if not simion_executable.is_file() or not simion_release.strip():
        raise ModelContractError('response bank requires SIMION executable and release')
    native_identity,plan,recipe,hashes = _inputs.read_frozen_corridor_inputs(frozen_input_directory)
    source_hashes = {
        'frozen_input_reader_sha256':file_sha256(Path(_inputs.__file__).resolve()).upper(),
        'response_bank_worker_sha256':file_sha256(Path(__file__).resolve()).upper(),
        # Persisted field name; its bytes come from the current application owner.
        'legacy_private_worker_sha256':file_sha256(
            Path(__file__).resolve().with_name('resources') / 'run_native_corridor_qualification.ps1'
        ).upper(),
    }
    return _bank.derive_response_bank_identity(native_identity,plan,recipe,
        frozen_package_sha256=hashes,simion_executable=simion_executable,
        simion_release=simion_release,admission_source_sha256=source_hashes)


def require_identity_output_disjoint(output: Path, frozen_directory: Path, simion_executable: Path) -> None:
    """Refuse exact, resolved and hard-link aliases of every identity input."""
    target = output.resolve()
    sources = [*(frozen_directory/name for name in FROZEN_NAMES), simion_executable]
    for source in sources:
        original = source.resolve()
        if (os.path.normcase(str(target)) == os.path.normcase(str(original))
                or (output.exists() and source.exists() and os.path.samefile(output,source))):
            raise ModelContractError('response bank identity output aliases an input')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen-input-directory", type=Path)
    parser.add_argument("--simion-executable", type=Path)
    parser.add_argument("--simion-release")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write-receipt-directory", type=Path)
    parser.add_argument("--verify-staging-directory", type=Path)
    arguments = parser.parse_args()
    if arguments.write_receipt_directory is not None:
        if any(value is not None for value in (arguments.frozen_input_directory, arguments.simion_executable, arguments.simion_release, arguments.output, arguments.verify_staging_directory)):
            parser.error("--write-receipt-directory cannot be combined with identity arguments")
        print(json.dumps(_bank.write_response_bank_receipt(arguments.write_receipt_directory), ensure_ascii=False, sort_keys=True))
        return 0
    if arguments.verify_staging_directory is not None:
        if any(value is not None for value in (arguments.frozen_input_directory, arguments.simion_executable, arguments.simion_release, arguments.output)):
            parser.error("--verify-staging-directory cannot be combined with identity arguments")
        print(json.dumps(_bank.verify_response_bank_staging(arguments.verify_staging_directory), ensure_ascii=False, sort_keys=True))
        return 0
    if arguments.frozen_input_directory is None or arguments.simion_executable is None or arguments.simion_release is None:
        parser.error("identity requires --frozen-input-directory, --simion-executable and --simion-release")
    if arguments.output is not None:
        require_identity_output_disjoint(arguments.output,arguments.frozen_input_directory,arguments.simion_executable)
    identity = prepare_response_bank_identity(
        arguments.frozen_input_directory,
        simion_executable=arguments.simion_executable,
        simion_release=arguments.simion_release,
    )
    text = json.dumps(identity, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if arguments.output is None:
        print(text, end="")
    else:
        from msplatform.execution.recorded_file_removal import write_json_atomic
        require_identity_output_disjoint(arguments.output,arguments.frozen_input_directory,arguments.simion_executable)
        write_json_atomic(arguments.output,json.loads(text),allow_nan=False)
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
