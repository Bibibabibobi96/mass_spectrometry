"""The MR design order, independent of geometry generation, storage and solvers.

Each operation publishes its complete input for the next operation as a stopped
Store run. This coordinator deals in sealed run references, not intermediate
files, solver commands, numerical defaults or legacy workflow state.
"""
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Step(str, Enum):
    OA_FOCUS = "oa_focus"
    MIRROR = "mirror"
    DRIFT_PERIOD = "drift_period"
    FIRST_PRISM = "first_prism"
    SECOND_PRISM = "second_prism"
    STRIPE_FOCUS = "stripe_focus"
    DETECTOR_FOCUS = "detector_focus"


@dataclass(frozen=True)
class Design:
    assembly: str  # Sealed resolved geometry, including the OA and detector poses.
    inputs: str  # Sealed physical and numerical inputs for this operating point.


@dataclass(frozen=True)
class Workpoint:
    run: str
    design: Design
    step: Step
    previous_run: str | None


class Calculations(Protocol):
    def focus_oa(self, design: Design) -> str: ...
    def solve_mirror(self, design: Design, start: Workpoint) -> str: ...
    def select_drift_period(self, design: Design, start: Workpoint) -> str: ...
    def tune_first_prism(self, design: Design, start: Workpoint) -> str: ...
    def tune_second_prism(self, design: Design, start: Workpoint) -> str: ...
    def focus_stripes(self, design: Design, start: Workpoint) -> str: ...
    def focus_detector(self, design: Design, start: Workpoint) -> str: ...


def solve_operating_point(
    design: Design,
    calculations: Calculations,
    hold_workpoint: Callable[[str], AbstractContextManager[Workpoint]],
    *,
    resume: str | None = None,
) -> Workpoint:
    """Run from the resolved design or from one sealed workpoint of that design.

    The holder is the existing Store boundary: it must verify stopped successful
    publication, identities, immutable contents and the scientific output role.
    A failed calculation never returns a workpoint and cannot advance the chain.
    """
    steps = (
        (Step.OA_FOCUS, lambda chosen, _: calculations.focus_oa(chosen)),
        (Step.MIRROR, calculations.solve_mirror),
        (Step.DRIFT_PERIOD, calculations.select_drift_period),
        (Step.FIRST_PRISM, calculations.tune_first_prism),
        (Step.SECOND_PRISM, calculations.tune_second_prism),
        (Step.STRIPE_FOCUS, calculations.focus_stripes),
        (Step.DETECTOR_FOCUS, calculations.focus_detector),
    )
    with ExitStack() as held:
        prior = held.enter_context(hold_workpoint(resume)) if resume is not None else None
        if prior is not None:
            if prior.run != resume or prior.design != design:
                raise ValueError("saved MR workpoint belongs to a different design or run")
            if not isinstance(prior.step, Step):
                raise ValueError("saved MR workpoint has an unknown calculation step")
            position = next(i for i, (step, _) in enumerate(steps) if step is prior.step) + 1
        else:
            position = 0

        for step, run in steps[position:]:
            run_id = run(design, prior)
            previous_run = prior.run if prior else None
            if not run_id or run_id == previous_run:
                raise ValueError(f"{step.value} did not publish a new workpoint")
            point = held.enter_context(hold_workpoint(run_id))
            if point != Workpoint(run_id, design, step, previous_run):
                raise ValueError(f"{step.value} did not publish the workpoint required by the next step")
            prior = point

        assert prior is not None  # The fresh sequence is nonempty.
        return prior
