"""Request a native zero-width-grid audit of an explicit current OA/TOF source."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Mapping
import copy


@dataclass(frozen=True)
class NativeIdealGridCheckRequest:
    """The published two-zone source supplies geometry, family and particle identity."""
    evaluation_reference: Mapping[str, Any]

    def __post_init__(self):
        if not isinstance(self.evaluation_reference, Mapping) or set(self.evaluation_reference) != {'manifest', 'product_id'}:
            raise ValueError('ideal-grid check requires an explicit current evaluation reference')
        object.__setattr__(self, 'evaluation_reference', copy.deepcopy(dict(self.evaluation_reference)))


def check_native_ideal_grid(request: NativeIdealGridCheckRequest, *, context, artifact_store,
                            run_id: str, committed_new_bytes: int) -> dict:
    if type(request) is not NativeIdealGridCheckRequest:
        raise TypeError('expected NativeIdealGridCheckRequest')
    from msplatform.applications.oa_ideal_grid import check_native_ideal_grid as check
    return check(request, context=context, artifact_store=artifact_store, run_id=run_id,
                 committed_new_bytes=committed_new_bytes)
