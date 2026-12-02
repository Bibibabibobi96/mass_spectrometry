"""Cold RF event-contract/table validation through the canonical component protocol.

Source format decoding belongs to its actual codec. This reader accepts those
original expectations, interprets the selected recorded contract and reads the
same event table; it neither runs a solver nor changes recorded evidence.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from msplatform.components.rf_multipole.event_table import validate_rf_event_table


@dataclass(frozen=True)
class RFEventContract:
    columns: list[str]|None
    enums: dict[str,list[str]]|None
    rod_exit_mm: float|None
    handoff_mm: float|None


def read_rf_event_contract(contract_path: Path|None, rod_exit_mm: float|None,
        handoff_mm: float|None) -> RFEventContract:
    """Resolve the same explicit contract before source decoding, as deployed."""
    columns=None
    enums=None
    if contract_path is not None:
        contract=json.loads(contract_path.read_text(encoding='utf-8-sig'))
        columns=contract['particle_state_columns']
        enums=contract['enums']
        rod_exit_mm=float(contract['planes']['rod_exit']['z_mm'])
        handoff_mm=float(contract['planes']['handoff']['z_mm'])
    return RFEventContract(columns,enums,rod_exit_mm,handoff_mm)


def validate_rf_event_report(state_path: Path, sources: dict[int,dict[str,float]],
        frequency_hz: float, phase_rad: float, *, solver: str,
        contract: RFEventContract) -> dict:
    """Read and validate the event table with the one canonical RF definition."""
    report=validate_rf_event_table(state_path,sources,frequency_hz,phase_rad,
        contract.rod_exit_mm,contract.handoff_mm,contract.columns,contract.enums)
    report['solver']=solver
    return report
