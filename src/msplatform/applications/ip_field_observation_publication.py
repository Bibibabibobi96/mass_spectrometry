"""Publish the stopped IP field probe's two private wires under its prepared model."""

from argparse import ArgumentParser
import os
from pathlib import Path
import re

from msplatform.io.manifest_records import file_record
from msplatform.results.ip_field_diagnostics import publish_native_field_observations


def _exact_absolute_path(value: Path) -> Path:
    if not value.is_absolute() or value != value.resolve(strict=True):
        raise ValueError("IP field observations require an exact canonical path")
    return value


def publish_stopped_field_observations(run: Path, native_work: Path, *, store_root: Path,
                                       prepared_model_sha256: str) -> dict:
    """Consume only the known stopped stage child, not solver or predecessor files."""
    run, native_work, store_root = map(_exact_absolute_path, (run, native_work, store_root))
    if (not (store_root / ".msplatform-store").is_file() or native_work.parent != store_root / "work"
            or not run.is_relative_to(store_root)
            or native_work.is_relative_to(run) or run.is_relative_to(native_work)):
        raise ValueError("IP field observations require this stage's separate Store private work")
    scratch = _exact_absolute_path(native_work / "potential-audit")
    output = _exact_absolute_path(run / "results")
    model = file_record(_exact_absolute_path(run / "inputs/resolved_model.json"))
    if (re.fullmatch(r"[a-fA-F0-9]{64}", prepared_model_sha256) is None
            or model["sha256"].upper() != prepared_model_sha256.upper()):
        raise ValueError("IP field probe prepared model identity differs")
    field = file_record(_exact_absolute_path(scratch / "native_field_samples.csv"))
    audit = file_record(_exact_absolute_path(scratch / "native_potential_audit.csv"))
    return publish_native_field_observations(output, field_wire=field, audit_wire=audit, resolved_model=model)


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--native-work", type=Path, required=True)
    parser.add_argument("--prepared-model-sha256", required=True)
    args = parser.parse_args(argv)
    publish_stopped_field_observations(args.run, args.native_work,
                                       store_root=Path(os.environ["MASS_SPECTROMETRY_ARTIFACT_ROOT"]),
                                       prepared_model_sha256=args.prepared_model_sha256)
    print("IP_NATIVE_FIELD_OBSERVATIONS=SEALED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
