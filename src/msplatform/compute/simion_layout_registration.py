"""Register an explicitly selected provider GUI layout or prepare its nonphysical OA seeds."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from msplatform.contracts.simion_layout import OA_LAYOUT_KIND, RF_LAYOUT_KIND


@dataclass(frozen=True)
class SimionLayoutRegistrationRequest:
    """The actual GUI source pair and its provider scratch authority."""

    source_iob_path: Path
    source_con_path: Path
    source_artifact_project_root: Path
    confirm_gui_created_and_reopened: bool
    layout_kind: Literal["rf_multipole_single_pa", "oa_tof_four_slot"]

    def __post_init__(self):
        for name in ('source_iob_path', 'source_con_path', 'source_artifact_project_root'):
            if not isinstance(getattr(self, name), Path):
                raise TypeError('layout registration requires explicit Path: ' + name)
        if self.layout_kind not in {RF_LAYOUT_KIND, OA_LAYOUT_KIND}:
            raise ValueError('unknown SIMION layout kind')
        if self.confirm_gui_created_and_reopened is not True:
            raise ValueError('explicit GUI creation and reopen confirmation is required')


def register_simion_layout(request: SimionLayoutRegistrationRequest, *, context, artifact_store,
                           run_id: str, committed_new_bytes: int) -> dict:
    """Submit registration to the existing shared execution and Store owner."""
    from msplatform.applications.simion_layout_registration import register_layout
    if not isinstance(request, SimionLayoutRegistrationRequest):
        raise TypeError('expected SimionLayoutRegistrationRequest')
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('layout registration requires a positive Store budget')
    return register_layout(request, context=context, artifact_store=artifact_store,
                           run_id=run_id, committed_new_bytes=committed_new_bytes)


@dataclass(frozen=True)
class SimionLayoutPlaceholderRequest:
    """Build only nonphysical OA GUI seeds; this is not GUI registration."""

    layout_kind: Literal['oa_tof_four_slot']

    def __post_init__(self):
        if self.layout_kind != OA_LAYOUT_KIND:
            raise ValueError('placeholder preparation supports the explicit OA four-slot seed')


def prepare_simion_layout_placeholders(request: SimionLayoutPlaceholderRequest, *, context, artifact_store,
                                      run_id: str, committed_new_bytes: int) -> dict:
    """Prepare the existing four small native GUI seed files using the common owner."""
    from msplatform.applications.simion_layout_registration import prepare_placeholders
    if not isinstance(request, SimionLayoutPlaceholderRequest):
        raise TypeError('expected SimionLayoutPlaceholderRequest')
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError('layout placeholder preparation requires a positive Store budget')
    return prepare_placeholders(request,context=context,artifact_store=artifact_store,
                                run_id=run_id,committed_new_bytes=committed_new_bytes)
