"""Submit independent domain calculations through their existing owners."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .reference_trace import ReferenceTraceRequest, run_reference_trace

if TYPE_CHECKING:
    from .oa_acceptance import TransportAcceptanceRequest
    from .oa_design import OaDesignProduct, OaDesignRequest
    from .oa_simion_inputs import SimionInputsRequest


def calculate(request: OaDesignRequest | ReferenceTraceRequest | TransportAcceptanceRequest | SimionInputsRequest,
              **execution_options: Any) -> OaDesignProduct | dict:
    """Run a domain request without a research container or study directory."""
    if isinstance(request, ReferenceTraceRequest):
        return run_reference_trace(request, **execution_options)
    from .oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
    if isinstance(request, SimionInputsRequest):
        return prepare_simion_inputs(request, **execution_options)
    if execution_options:
        raise TypeError("independent OA calculations take no execution options")
    from .oa_design import OaDesignRequest, compile_oa_design
    if isinstance(request, OaDesignRequest):
        return compile_oa_design(request)
    from .oa_acceptance import TransportAcceptanceRequest, assess_transport_files
    if isinstance(request, TransportAcceptanceRequest):
        return assess_transport_files(request)
    raise TypeError(f"unsupported calculation request: {type(request).__name__}")
