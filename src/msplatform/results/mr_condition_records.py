"""Typed, source-bound records consumed by the MR condition calculation."""
from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MrProviderReuse:
    K: float
    manifest: Mapping
    runtime_receipt: Mapping
    release_slow_energy_per_charge_v: float
    required_source_y_offset_mm: float
    runtime_checkpoint: Mapping | None = None


@dataclass(frozen=True)
class MrConditionReuse:
    stripe_run_manifest: Mapping
    continuation_run_manifest: Mapping
    evaluation_run_manifest: Mapping | None = None


@dataclass(frozen=True)
class MrGridReuse:
    providers: tuple[MrProviderReuse, ...] = ()
    conditions: Mapping[tuple[float,float], MrConditionReuse] = field(default_factory=dict)


@dataclass(frozen=True)
class MrConditionTerminal:
    run_id: str
    manifest: Mapping
    status: str
    workflow_outcome: str | None
    provider: MrProviderReuse | None
    comparison_packet: Mapping | None = None
    qualified_workpoint_run_path: str | None = None


@dataclass(frozen=True)
class MrConditionResume:
    initial_workpoint_manifest: Mapping
    parent_checkpoint: Mapping
    successful_child_manifest: Mapping
    stripe_run_manifest: Mapping
    continuation_run_manifest: Mapping
