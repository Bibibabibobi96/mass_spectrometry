"""RF event-table protocol, distinct from neutral transfer-state snapshots.

Preserves the deployed source/terminal, single-event, phase and plane checks.
Source formats are loaded only by CLI, never by a core column-order consumer.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from msplatform.components.rf_multipole.event_table import (
    canonical_rf_source_expectations_from_rows, read_canonical_rf_source_expectations,
    validate_rf_event_rows, validate_rf_event_table,
)
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, read_states
from msplatform.results.rf_event_validation import RFEventContract, read_rf_event_contract

def validate_rf_event_report(state_path: Path, sources: dict[int,dict[str,float]],
        frequency_hz: float, phase_rad: float, *, solver: str,
        contract: RFEventContract, state_format: str = 'native_csv') -> dict:
    """Validate declared observations without format guessing or a retry in CSV."""
    checks=(sources,frequency_hz,phase_rad,contract.rod_exit_mm,contract.handoff_mm,contract.columns,contract.enums)
    if state_format == TRANSPORT_TABLE_FORMAT:
        report=validate_rf_event_rows(list(read_states(state_path)),*checks)
    elif state_format == 'native_csv':
        report=validate_rf_event_table(state_path,*checks)
    else:
        raise ValueError(f'unknown RF state format: {state_format}')
    report['solver']=solver
    return report


def _require_distinct_output(output: Path|None, inputs: tuple[Path|None,...]) -> None:
    """A validation report cannot replace its recorded source, table or contract."""
    if output is None:
        return
    target=output.resolve()
    for source in inputs:
        if source is not None and (target==source.resolve()
                or target.exists() and source.exists() and target.samefile(source)):
            raise ValueError(f'RF validation output aliases a recorded input: {source}')


def _bound_source_expectations(path: Path, mass_amu: float | None, metadata_path: Path):
    from msplatform.particle_release.rf_transport_source import read_bound_rf_transport_source

    metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    if (not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int
            or metadata["schema_version"] != 1
            or metadata.get("role") != "multipole_canonical_particle_source_metadata"
            or type(metadata.get("particle_count")) is not int):
        raise ValueError("RF source metadata does not bind the selected table")
    try:
        rows = read_bound_rf_transport_source(path, metadata)
    except ValueError as exc:
        raise ValueError(f"RF source metadata does not bind the selected table: {exc}") from exc
    sources = canonical_rf_source_expectations_from_rows(rows, mass_amu)
    if len(sources) != metadata["particle_count"]:
        raise ValueError("RF source metadata differs from the decoded source table")
    return sources


def main(argv=None) -> int:
    from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states

    parser = argparse.ArgumentParser(description=__doc__, epilog="ION11 columns include mass_amu and signed integer charge_state; energy is kinetic eV, not energy per charge. This reader preserves the deployed source protocol and adds no charge-policy validation.")
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--state-format", choices=("native_csv", TRANSPORT_TABLE_FORMAT), default="native_csv")
    parser.add_argument("--particles", required=True, type=Path)
    parser.add_argument("--source-format", choices=("ion11", "canonical"), required=True, help="11-column SIMION ION CSV or canonical RF source CSV")
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--source-metadata", type=Path)
    parser.add_argument("--axial-offset-mm", type=float, default=0.0)
    parser.add_argument("--mass-amu", type=float)
    parser.add_argument("--frequency-hz", type=float, required=True, help="RF frequency in Hz")
    parser.add_argument("--phase-rad", type=float, default=0.0, help="RF phase offset in radians")
    parser.add_argument("--rod-exit-mm", type=float)
    parser.add_argument("--handoff-mm", type=float)
    parser.add_argument("--solver", required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    _require_distinct_output(args.output,(args.state,args.particles,args.contract,args.source_metadata))
    if args.source_metadata is not None and args.source_format != "canonical":
        parser.error("--source-metadata requires --source-format canonical")
    contract=read_rf_event_contract(args.contract,args.rod_exit_mm,args.handoff_mm)
    if args.source_format == "ion11":
        sources = read_ion11_source_states(args.particles, args.axial_offset_mm)
    elif args.source_metadata is not None:
        sources = _bound_source_expectations(args.particles, args.mass_amu, args.source_metadata)
    else:
        sources = read_canonical_rf_source_expectations(args.particles, args.mass_amu)
    report=validate_rf_event_report(args.state,sources,args.frequency_hz,args.phase_rad,
        solver=args.solver,contract=contract,state_format=args.state_format)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
