"""Independent IP GUI preparation and stopped-replay finalization requests."""
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class IonProcessorGuiPrepareRequest:
    """Prepare private native fields from a terminal frozen baseline; do not Fly."""

    baseline_run: Path
    repeat_fly_count: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.baseline_run, Path):
            raise TypeError("baseline_run must be a Path")
        if type(self.repeat_fly_count) is not int or self.repeat_fly_count not in (1, 2):
            raise ValueError("repeat_fly_count must be one or two")


@dataclass(frozen=True)
class IonProcessorGuiFinalizeRequest:
    """Compare a stopped writable replay without inferring manual GUI review."""

    replay_run: Path
    manual_gui_confirmed: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.replay_run, Path):
            raise TypeError("replay_run must be a Path")
        if type(self.manual_gui_confirmed) is not bool:
            raise TypeError("manual_gui_confirmed must be an explicit boolean")
