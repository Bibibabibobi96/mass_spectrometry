"""Wire names and exact identity rules for a frozen MR corridor package."""
from __future__ import annotations

from msplatform.contracts.machine_contracts import ModelContractError

IDENTITY_NAME = "native_corridor_identity.json"
PLAN_NAME = "native_corridor_plan.json"
RECIPE_NAME = "native_corridor_response_recipe.json"
MANIFEST_NAME = "native_corridor_freeze_manifest.json"
FROZEN_NAMES = (IDENTITY_NAME, PLAN_NAME, RECIPE_NAME, MANIFEST_NAME)
# Keep the originally published order of the producer's files receipt.
PUBLICATION_NAMES = (PLAN_NAME, IDENTITY_NAME, RECIPE_NAME, MANIFEST_NAME)


def validate_sha256(value: object, *, label: str) -> str:
    """Return the canonical uppercase digest or reject the declared identity."""
    text = str(value).upper()
    if len(text) != 64 or any(character not in "0123456789ABCDEF" for character in text):
        raise ModelContractError(f"{label} must be one SHA-256")
    return text
