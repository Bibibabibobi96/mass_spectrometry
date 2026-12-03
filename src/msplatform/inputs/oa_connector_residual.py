"""Named recorded connector-source comparisons, never old stage requests."""

from dataclasses import dataclass
from collections.abc import Mapping
from pathlib import Path
import math
from msplatform.io.manifest_records import validate_file_record
from msplatform.components.single_reflection_oa_tof.source_cohorts import assign_detector_blind_cohorts

KINDS = frozenset({"integration_fixed_pulse", "pulse_disabled_time_series"})


@dataclass(frozen=True)
class ConnectorResidualArm:
    manifest: Mapping
    gap_mm: float
    mother_count: int
    screened_count: int
    checkpoint_kind: str
    sample_index: int | None = None

    def __post_init__(self):
        value = validate_file_record(self.manifest, "recorded connector manifest")
        if not Path(value["path"]).is_absolute() or Path(value["path"]).name != "run_manifest.json":
            raise ValueError("connector arm needs one explicit absolute run manifest")
        object.__setattr__(self, "manifest", value)
        if type(self.gap_mm) not in (int, float) or not math.isfinite(self.gap_mm) or self.gap_mm < 0:
            raise ValueError("connector gap must be finite and nonnegative")
        if (
            type(self.mother_count) is not int
            or type(self.screened_count) is not int
            or not 1 <= self.screened_count <= self.mother_count
        ):
            raise ValueError("complete mother and screened counts are required")
        if self.checkpoint_kind not in KINDS:
            raise ValueError("unsupported recorded checkpoint kind")
        if self.checkpoint_kind == "pulse_disabled_time_series":
            if type(self.sample_index) is not int or self.sample_index < 1:
                raise ValueError("time series requires an explicit positive sample")
        elif self.sample_index is not None:
            raise ValueError("fixed-pulse source cannot select a time-series sample")


def _policy(request):
    if not isinstance(request.cohort_salt, str) or not request.cohort_salt:
        raise ValueError("explicit detector-blind cohort salt required")
    if (
        type(request.bootstrap_replicates) is not int
        or request.bootstrap_replicates < 1
        or type(request.bootstrap_seed) is not int
    ):
        raise ValueError("explicit positive bootstrap policy required")
    assign_detector_blind_cohorts((1,), salt=request.cohort_salt, role_upper_bounds=request.role_upper_bounds)


@dataclass(frozen=True)
class OaConnectorResidualPairRequest:
    first: ConnectorResidualArm
    second: ConnectorResidualArm
    cohort_salt: str
    bootstrap_replicates: int = 1000
    bootstrap_seed: int = 20260825
    role_upper_bounds: tuple | None = None

    def __post_init__(self):
        if type(self.first) is not ConnectorResidualArm or type(self.second) is not ConnectorResidualArm:
            raise TypeError("pair requires two explicit recorded source arms")
        _policy(self)


@dataclass(frozen=True)
class OaConnectorResidualTripletRequest:
    arms: tuple[ConnectorResidualArm, ConnectorResidualArm, ConnectorResidualArm]
    required_checkpoint_kind: str
    cohort_salt: str
    bootstrap_replicates: int = 1000
    bootstrap_seed: int = 20260825
    role_upper_bounds: tuple | None = None

    def __post_init__(self):
        if (
            not isinstance(self.arms, tuple)
            or len(self.arms) != 3
            or any(type(arm) is not ConnectorResidualArm for arm in self.arms)
        ):
            raise ValueError("triplet requires exactly three explicit arms")
        if self.required_checkpoint_kind not in KINDS:
            raise ValueError("explicit triplet checkpoint kind required")
        _policy(self)


def parse_connector_residual_request(document, *, base_dir=None):
    """Read only current named source comparisons; never normalize stage input."""
    if (
        not isinstance(document, dict)
        or type(document.get("schema_version")) is not int
        or document["schema_version"] != 1
    ):
        raise ValueError("current connector residual author requires schema1")
    role = document.get("role")
    if role not in ("oa_connector_residual_pair_request", "oa_connector_residual_triplet_request"):
        raise ValueError("unsupported connector residual author role; archived stage requests are read-only")
    triplet = role == "oa_connector_residual_triplet_request"
    required = {"schema_version", "role", "arms", "cohort_salt", "bootstrap_replicates", "bootstrap_seed"} | (
        {"required_checkpoint_kind"} if triplet else set()
    )
    if set(document) not in (required, required | {"role_upper_bounds"}):
        raise ValueError("connector residual author fields differ")
    arms = document["arms"]
    if not isinstance(arms, list) or len(arms) != (3 if triplet else 2):
        raise ValueError("connector residual arm count differs")
    resolved = []
    for arm in arms:
        fields = {"manifest", "gap_mm", "mother_count", "screened_count", "checkpoint_kind"}
        if not isinstance(arm, dict) or set(arm) not in (fields, fields | {"sample_index"}):
            raise ValueError("connector arm fields differ")
        value = dict(arm)
        record = validate_file_record(arm["manifest"], "connector source manifest")
        path = Path(record["path"])
        if not path.is_absolute():
            if base_dir is None or path.anchor or ".." in path.parts:
                raise ValueError("explicit author base and scoped relative manifest required")
            path = (Path(base_dir) / path).resolve()
        value["manifest"] = dict(record, path=str(path))
        resolved.append(ConnectorResidualArm(**value))
    bounds = document.get("role_upper_bounds")
    if bounds is not None:
        if not isinstance(bounds, list) or any(
            not isinstance(item, list) or len(item) != 2 or type(item[1]) not in (int, float) for item in bounds
        ):
            raise ValueError("explicit role bounds must be numeric role/value pairs")
        bounds = tuple((role, float(upper)) for role, upper in bounds)
    policy = dict(
        cohort_salt=document["cohort_salt"],
        bootstrap_replicates=document["bootstrap_replicates"],
        bootstrap_seed=document["bootstrap_seed"],
        role_upper_bounds=bounds,
    )
    if triplet:
        return OaConnectorResidualTripletRequest(tuple(resolved), document["required_checkpoint_kind"], **policy)
    return OaConnectorResidualPairRequest(*resolved, **policy)
