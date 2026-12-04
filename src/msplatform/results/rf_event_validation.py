"""Read explicit recorded RF event-contract values without scientific dispatch."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path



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
