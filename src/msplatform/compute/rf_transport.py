"""Compose explicit RF transport calculations through their current application."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from msplatform.inputs.rf_transport import (
        FiniteRFTransportRequest, RFInterfaceTransportRequest, RFMassFilterRequest,
    )


def calculate_finite_rf_transport(request: FiniteRFTransportRequest, **execution):
    from msplatform.applications.rf_transport import execute_finite_transport
    from msplatform.io.manifest_records import file_record
    return execute_finite_transport(request, caller_record=file_record(Path(__file__).resolve(), "required_evidence"), **execution)


def calculate_rf_interface_transport(request: RFInterfaceTransportRequest, **execution):
    from msplatform.applications.rf_transport import execute_interface_transport
    from msplatform.io.manifest_records import file_record
    return execute_interface_transport(request, caller_record=file_record(Path(__file__).resolve(), "required_evidence"), **execution)


def calculate_rf_mass_filter(request: RFMassFilterRequest, **execution):
    from msplatform.applications.rf_transport import execute_mass_filter
    from msplatform.io.manifest_records import file_record
    return execute_mass_filter(request, caller_record=file_record(Path(__file__).resolve(), "required_evidence"), **execution)
