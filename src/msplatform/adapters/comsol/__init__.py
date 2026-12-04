"""COMSOL technology operations; compilation and publication start no native process."""
from typing import Any

__all__ = ["build_ei_model", "build_wehnelt_model"]


def __getattr__(name: str) -> Any:
    """Load operations on demand without pre-importing the ``-m`` target."""
    if name == "build_ei_model":
        from .ei_model import build_ei_model
        return build_ei_model
    if name == "build_wehnelt_model":
        from .wehnelt_model import build_wehnelt_model
        return build_wehnelt_model
    raise AttributeError(name)
