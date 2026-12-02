"""Direct native SolidWorks delivery of a published saved OA model."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SavedOaModelCadRequest:
    saved_model: Any


def run_saved_model_cad(request: SavedOaModelCadRequest, *, context, artifact_store=None):
    from msplatform.applications.oa_saved_model_cad import export_saved_oa_model
    return export_saved_oa_model(request.saved_model,context=context,artifact_store=artifact_store)
