"""Submit independent domain calculations through their existing owners."""
from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from .reference_trace import (
    ReferenceFieldReference, ReferenceFieldRequest, ReferenceTraceRequest,
    prepare_reference_field, run_reference_trace,
)

if TYPE_CHECKING:
    from msplatform.workflows.native_tracing import NativeTraceRequest
    from .oa_acceptance import TransportAcceptanceRequest
    from .oa_design import OaDesignProduct, OaDesignRequest
    from .oa_simion_inputs import SimionInputsRequest


def calculate(request: OaDesignRequest | ReferenceTraceRequest | ReferenceFieldRequest
                       | TransportAcceptanceRequest | SimionInputsRequest | NativeTraceRequest,
              **execution_options: Any) -> OaDesignProduct | ReferenceFieldReference | dict:
    """Run a domain request without a research container or study directory."""
    if isinstance(request, ReferenceTraceRequest):
        return run_reference_trace(request, **execution_options)
    if isinstance(request, ReferenceFieldRequest):
        return prepare_reference_field(request, **execution_options)
    from .oa_simion_inputs import SimionInputsRequest, prepare_simion_inputs
    if isinstance(request, SimionInputsRequest):
        return prepare_simion_inputs(request, **execution_options)
    from msplatform.workflows.native_tracing import NativeTraceRequest, run_native_trace
    if isinstance(request, NativeTraceRequest):
        return run_native_trace(request, **execution_options)
    if execution_options:
        raise TypeError("independent OA calculations take no execution options")
    from .oa_design import OaDesignRequest, compile_oa_design
    if isinstance(request, OaDesignRequest):
        return compile_oa_design(request)
    from .oa_acceptance import TransportAcceptanceRequest, assess_transport_files
    if isinstance(request, TransportAcceptanceRequest):
        return assess_transport_files(request)
    raise TypeError(f"unsupported calculation request: {type(request).__name__}")


def calculate_many(requests: Iterable[ReferenceTraceRequest], **execution_options: Any) -> list[dict]:
    """Submit an already validated reference expansion through the same calculation."""
    frozen = tuple(requests)
    if not frozen or any(not isinstance(request, ReferenceTraceRequest) for request in frozen):
        raise ValueError("expected a nonempty expansion of resolved reference requests")
    return [calculate(request, **execution_options) for request in frozen]
