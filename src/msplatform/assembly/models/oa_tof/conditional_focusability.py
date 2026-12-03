"""Detector-blind source modelling and local focusability calculations.

The module is solver-independent.  It consumes frozen pre-pulse state arrays and
time-sensitivity arrays supplied by a caller; it never reads detector outcomes,
starts a solver, or chooses a Candidate geometry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import minimize
from scipy.stats import chi2








@dataclass(frozen=True)
class SourceConditionModel:
    """Polynomial conditional mean and residual covariance for one source state."""

    condition_names: tuple[str, ...]
    state_names: tuple[str, ...]
    degree: int
    condition_center: NDArray[np.float64]
    condition_scale: NDArray[np.float64]
    coefficients: NDArray[np.float64]
    covariance: NDArray[np.float64]
    covariance_factor: NDArray[np.float64]
    effective_sample_count: int
    tail_fraction: float
    residual_rms: NDArray[np.float64]
    pulse_eligible_fraction: float
    transverse_emittance_x_mm_m_per_s: float | None
    transverse_emittance_y_mm_m_per_s: float | None

    def predict_mean(self, condition: NDArray[np.float64]) -> NDArray[np.float64]:
        """Return conditional means for ``condition`` with shape ``(n, k)``."""

        values = _matrix(condition, "condition")
        if values.shape[1] != len(self.condition_names):
            raise ValueError("condition column count differs from the fitted model")
        features = _polynomial_features(
            (values - self.condition_center) / self.condition_scale, self.degree
        )
        return features @ self.coefficients


@dataclass(frozen=True)
class CovarianceBin:
    """Detector-blind local residual covariance in one condition bin."""

    lower_condition: float
    upper_condition: float
    sample_count: int
    covariance: NDArray[np.float64]


@dataclass(frozen=True)
class SourceConditionAssessment:
    """C1 diagnostics that may be computed without detector arrival data."""

    selected_model: SourceConditionModel
    covariance_bins: tuple[CovarianceBin, ...]
    residual_mode_variance: NDArray[np.float64]
    residual_mode_bootstrap_alignment: NDArray[np.float64]


@dataclass(frozen=True)
class FocusabilityProblem:
    """Scaled local J2 inputs at one source bin or a stacked collection of bins."""

    time_gradient: NDArray[np.float64]
    design_response: NDArray[np.float64]
    source_factor: NDArray[np.float64]
    constraint_jacobian: NDArray[np.float64]
    parameter_scale: NDArray[np.float64]
    lower_eta: NDArray[np.float64] | None = None
    upper_eta: NDArray[np.float64] | None = None
    trust_radius: float | None = None
    rank_relative_tolerance: float | None = None


@dataclass(frozen=True)
class PredictionResult:
    """Result of the source-whitened local constrained least-squares problem."""

    eta: NDArray[np.float64]
    null_space: NDArray[np.float64]
    singular_values: NDArray[np.float64]
    effective_rank: int
    condition_number: float
    initial_conditional_variance: float
    predicted_conditional_variance: float
    local_reference_minimum: float
    focusability_fraction: float
    active_constraints: tuple[str, ...]
    constraint_residual_norm: float
    rank_tolerance: float


def _matrix(values: NDArray[np.float64] | Sequence[Sequence[float]], label: str) -> NDArray[np.float64]:
    result = np.asarray(values, dtype=float)
    if result.ndim != 2 or result.shape[0] == 0 or result.shape[1] == 0:
        raise ValueError(f"{label} must be a non-empty two-dimensional array")
    if not np.isfinite(result).all():
        raise ValueError(f"{label} must be finite")
    return result


def _vector(values: NDArray[np.float64] | Sequence[float], label: str) -> NDArray[np.float64]:
    result = np.asarray(values, dtype=float)
    if result.ndim != 1 or result.size == 0 or not np.isfinite(result).all():
        raise ValueError(f"{label} must be a non-empty finite vector")
    return result





def _polynomial_features(values: NDArray[np.float64], degree: int) -> NDArray[np.float64]:
    if degree not in (1, 2):
        raise ValueError("only affine and restricted quadratic source models are supported")
    columns = [np.ones(values.shape[0]), *[values[:, index] for index in range(values.shape[1])]]
    if degree == 2:
        columns.extend(
            values[:, left] * values[:, right]
            for left in range(values.shape[1])
            for right in range(left, values.shape[1])
        )
    return np.column_stack(columns)


def fit_source_condition_model(
    condition: NDArray[np.float64] | Sequence[Sequence[float]],
    state: NDArray[np.float64] | Sequence[Sequence[float]],
    *,
    condition_names: Sequence[str],
    state_names: Sequence[str],
    degree: int,
    pulse_eligible_fraction: float = 1.0,
) -> SourceConditionModel:
    """Fit a detector-blind conditional source model with shrinkage covariance."""

    condition_values = _matrix(condition, "condition")
    state_values = _matrix(state, "state")
    if condition_values.shape[0] != state_values.shape[0]:
        raise ValueError("condition and state must have the same row count")
    if len(condition_names) != condition_values.shape[1] or len(state_names) != state_values.shape[1]:
        raise ValueError("state or condition names do not match array columns")
    if not math.isfinite(pulse_eligible_fraction) or not 0.0 < pulse_eligible_fraction <= 1.0:
        raise ValueError("pulse_eligible_fraction must lie in (0, 1]")
    if condition_values.shape[0] <= _polynomial_features(condition_values[:1], degree).shape[1]:
        raise ValueError("source cohort is too small for the requested conditional model")
    center = np.mean(condition_values, axis=0)
    scale = np.std(condition_values, axis=0, ddof=0)
    if np.any(scale <= np.finfo(float).eps):
        raise ValueError("condition coordinates must have non-zero scale")
    features = _polynomial_features((condition_values - center) / scale, degree)
    coefficients, _, rank, _ = np.linalg.lstsq(features, state_values, rcond=None)
    if rank < features.shape[1]:
        raise ValueError("conditional model design matrix is rank deficient")
    residual = state_values - features @ coefficients
    covariance = residual.T @ residual / residual.shape[0]
    trace_scale = float(np.trace(covariance) / covariance.shape[0])
    covariance = 0.95 * covariance + 0.05 * trace_scale * np.eye(covariance.shape[0])
    eigenvalues, eigenvectors = np.linalg.eigh(covariance)
    if np.any(eigenvalues <= 0.0):
        raise ValueError("regularized covariance is not positive definite")
    factor = eigenvectors @ np.diag(np.sqrt(eigenvalues))
    mahalanobis = np.sum(np.linalg.solve(factor, residual.T) ** 2, axis=0)
    # A sample quantile would force this fraction to about five percent by
    # construction.  Use the reference chi-square tail instead so that C1 can
    # distinguish a genuinely heavy residual tail from a near-Gaussian cloud.
    cutoff = float(chi2.ppf(0.975, df=residual.shape[1]))
    name_to_index = {name: index for index, name in enumerate(state_names)}

    def emittance(position: str, velocity: str) -> float | None:
        if position not in name_to_index or velocity not in name_to_index:
            return None
        plane = state_values[:, [name_to_index[position], name_to_index[velocity]]]
        determinant = float(np.linalg.det(np.cov(plane, rowvar=False, ddof=0)))
        return math.sqrt(max(0.0, determinant))

    return SourceConditionModel(
        tuple(condition_names), tuple(state_names), degree, center, scale,
        coefficients, covariance, factor, state_values.shape[0],
        float(np.mean(mahalanobis > cutoff)), np.sqrt(np.mean(residual * residual, axis=0)),
        pulse_eligible_fraction,
        emittance("x_mm", "vx_m_per_s"),
        emittance("y_mm", "vy_m_per_s"),
    )


def assess_source_condition(
    *,
    development_condition: NDArray[np.float64] | Sequence[Sequence[float]],
    development_state: NDArray[np.float64] | Sequence[Sequence[float]],
    validation_condition: NDArray[np.float64] | Sequence[Sequence[float]],
    validation_state: NDArray[np.float64] | Sequence[Sequence[float]],
    condition_names: Sequence[str],
    state_names: Sequence[str],
    pulse_eligible_fraction: float,
    covariance_bin_count: int = 4,
    bootstrap_replicates: int = 200,
    bootstrap_seed: int = 20260825,
) -> SourceConditionAssessment:
    """Select a blind source model and quantify C1 covariance/mode stability.

    The caller must provide only the development and validation cohorts.  This
    deliberate interface makes it impossible to use an optimization or locked
    cohort for model selection by accident.
    """

    if covariance_bin_count < 2:
        raise ValueError("covariance_bin_count must be at least two")
    if bootstrap_replicates < 1:
        raise ValueError("bootstrap_replicates must be positive")
    development_condition_values = _matrix(development_condition, "development_condition")
    development_state_values = _matrix(development_state, "development_state")
    validation_condition_values = _matrix(validation_condition, "validation_condition")
    validation_state_values = _matrix(validation_state, "validation_state")
    candidates = tuple(
        fit_source_condition_model(
            development_condition_values,
            development_state_values,
            condition_names=condition_names,
            state_names=state_names,
            degree=degree,
            pulse_eligible_fraction=pulse_eligible_fraction,
        )
        for degree in (1, 2)
    )
    selected = choose_detector_blind_model(
        validation_condition_values, validation_state_values, candidates
    )
    residual = development_state_values - selected.predict_mean(development_condition_values)
    ordering = np.argsort(development_condition_values[:, 0], kind="stable")
    groups = np.array_split(ordering, covariance_bin_count)
    if any(group.size < 2 for group in groups):
        raise ValueError("development cohort is too small for covariance bins")
    covariance_bins = tuple(
        CovarianceBin(
            float(np.min(development_condition_values[group, 0])),
            float(np.max(development_condition_values[group, 0])),
            int(group.size),
            np.cov(residual[group], rowvar=False, ddof=0),
        )
        for group in groups
    )
    eigenvalues, eigenvectors = np.linalg.eigh(selected.covariance)
    descending = np.argsort(eigenvalues)[::-1]
    mode_variance = eigenvalues[descending]
    reference_modes = eigenvectors[:, descending]
    generator = np.random.default_rng(bootstrap_seed)
    alignments = np.empty((bootstrap_replicates, residual.shape[1]), dtype=float)
    for index in range(bootstrap_replicates):
        sample = residual[generator.integers(0, residual.shape[0], residual.shape[0])]
        values, vectors = np.linalg.eigh(np.cov(sample, rowvar=False, ddof=0))
        modes = vectors[:, np.argsort(values)[::-1]]
        alignments[index] = np.abs(np.sum(reference_modes * modes, axis=0))
    return SourceConditionAssessment(
        selected, covariance_bins, mode_variance, np.quantile(alignments, 0.025, axis=0)
    )


def choose_detector_blind_model(
    validation_condition: NDArray[np.float64],
    validation_state: NDArray[np.float64],
    models: Sequence[SourceConditionModel],
) -> SourceConditionModel:
    """Choose the lowest validation MSE model; detector metrics are unavailable here."""

    if not models:
        raise ValueError("at least one source model is required")
    state_values = _matrix(validation_state, "validation_state")
    scores = []
    for model in models:
        if state_values.shape[1] != len(model.state_names):
            raise ValueError("validation state does not match a source model")
        predicted = model.predict_mean(validation_condition)
        scores.append(float(np.mean((state_values - predicted) ** 2)))
    return models[int(np.argmin(scores))]


def _rank_tolerance(
    singular_values: NDArray[np.float64], shape: tuple[int, int], relative: float | None
) -> float:
    """Return the frozen absolute SVD cutoff for one scaled matrix."""

    if relative is not None and (not math.isfinite(relative) or relative <= 0.0):
        raise ValueError("rank_relative_tolerance must be finite and positive")
    leading = float(singular_values[0]) if singular_values.size else 1.0
    factor = relative if relative is not None else max(shape) * np.finfo(float).eps
    return factor * leading


def _null_space(
    matrix: NDArray[np.float64], column_count: int, relative_tolerance: float | None
) -> NDArray[np.float64]:
    if matrix.size == 0:
        return np.eye(column_count)
    _, singular, vectors_t = np.linalg.svd(matrix, full_matrices=True)
    tolerance = _rank_tolerance(singular, matrix.shape, relative_tolerance)
    rank = int(np.sum(singular > tolerance))
    return vectors_t[rank:].T.copy()


def stack_focusability_problems(
    problems: Sequence[FocusabilityProblem],
) -> FocusabilityProblem:
    """Stack frozen condition bins into one source-weighted local problem.

    All bins must use the same scaled control coordinates and equality
    constraints.  Their state dimensions may differ, but each block retains its
    own covariance factor; this is the executable form of the theory's
    ``A_stack``/``b_stack`` construction.
    """

    if not problems:
        raise ValueError("at least one focusability bin is required")
    first = problems[0]
    scale = _vector(first.parameter_scale, "parameter_scale")
    constraints = np.asarray(first.constraint_jacobian, dtype=float)
    if constraints.ndim != 2 or constraints.shape[1] != scale.size:
        raise ValueError("first constraint Jacobian has an invalid shape")
    for problem in problems:
        if not np.allclose(_vector(problem.parameter_scale, "parameter_scale"), scale):
            raise ValueError("stacked bins must have identical parameter scales")
        if not np.allclose(np.asarray(problem.constraint_jacobian, dtype=float), constraints):
            raise ValueError("stacked bins must have identical constraint Jacobians")
        if problem.lower_eta is not None or problem.upper_eta is not None or problem.trust_radius is not None:
            raise ValueError("bounds belong to the stacked problem, not individual bins")
        if problem.rank_relative_tolerance != first.rank_relative_tolerance:
            raise ValueError("stacked bins must have one rank tolerance")
    total_dimension = sum(_vector(item.time_gradient, "time_gradient").size for item in problems)
    factor = np.zeros((total_dimension, total_dimension), dtype=float)
    cursor = 0
    for item in problems:
        item_factor = _matrix(item.source_factor, "source_factor")
        next_cursor = cursor + item_factor.shape[0]
        factor[cursor:next_cursor, cursor:next_cursor] = item_factor
        cursor = next_cursor
    return FocusabilityProblem(
        time_gradient=np.concatenate([_vector(item.time_gradient, "time_gradient") for item in problems]),
        design_response=np.vstack([_matrix(item.design_response, "design_response") for item in problems]),
        source_factor=factor,
        constraint_jacobian=constraints,
        parameter_scale=scale,
        rank_relative_tolerance=first.rank_relative_tolerance,
    )


def evaluate_focusability(problem: FocusabilityProblem) -> PredictionResult:
    """Solve the local source-whitened constrained QP and report its scope-limited floor."""

    gradient = _vector(problem.time_gradient, "time_gradient")
    response = _matrix(problem.design_response, "design_response")
    factor = _matrix(problem.source_factor, "source_factor")
    constraints = np.asarray(problem.constraint_jacobian, dtype=float)
    scale = _vector(problem.parameter_scale, "parameter_scale")
    if response.shape[0] != gradient.size or factor.shape != (gradient.size, gradient.size):
        raise ValueError("state dimensions of g, G, and L must agree")
    if response.shape[1] != scale.size or np.any(scale <= 0.0):
        raise ValueError("parameter scale must be positive and match G")
    if constraints.ndim != 2 or constraints.shape[1] != scale.size or not np.isfinite(constraints).all():
        raise ValueError("constraint Jacobian has an invalid shape")
    scaled_response = response * scale[np.newaxis, :]
    null_space = _null_space(
        constraints, scale.size, problem.rank_relative_tolerance
    )
    b = factor.T @ gradient
    a = factor.T @ scaled_response @ null_space
    singular = np.linalg.svd(a, compute_uv=False)
    tolerance = _rank_tolerance(
        singular, a.shape, problem.rank_relative_tolerance
    )
    rank = int(np.sum(singular > tolerance))
    condition_number = math.inf if rank == 0 else float(singular[0] / singular[rank - 1])
    eta_reference = (
        np.zeros(0, dtype=float)
        if null_space.shape[1] == 0
        else np.linalg.lstsq(a, -b, rcond=tolerance)[0]
    )
    reference_variance = float(np.dot(b + a @ eta_reference, b + a @ eta_reference))
    lower = problem.lower_eta if problem.lower_eta is not None else np.full(null_space.shape[1], -np.inf)
    upper = problem.upper_eta if problem.upper_eta is not None else np.full(null_space.shape[1], np.inf)
    lower_values, upper_values = np.asarray(lower, dtype=float), np.asarray(upper, dtype=float)
    if (
        lower_values.ndim != 1
        or upper_values.ndim != 1
        or not np.all(np.isfinite(lower_values) | np.isinf(lower_values))
        or not np.all(np.isfinite(upper_values) | np.isinf(upper_values))
    ):
        raise ValueError("eta bounds must be finite or infinite vectors")
    if lower_values.shape != eta_reference.shape or upper_values.shape != eta_reference.shape or np.any(lower_values > upper_values):
        raise ValueError("eta bounds do not match the feasible control dimension")
    radius = problem.trust_radius
    if radius is not None and (not math.isfinite(radius) or radius <= 0.0):
        raise ValueError("trust_radius must be finite and positive")
    objective = lambda eta: float(np.dot(b + a @ eta, b + a @ eta))
    constraints_qp = [] if radius is None else [{"type": "ineq", "fun": lambda eta: radius**2 - float(np.dot(eta, eta))}]
    if eta_reference.size == 0:
        eta = eta_reference
    else:
        solution = minimize(objective, np.clip(eta_reference, lower_values, upper_values), method="SLSQP", bounds=list(zip(lower_values, upper_values, strict=True)), constraints=constraints_qp, options={"ftol": 1e-12, "maxiter": 500})
        if not solution.success:
            raise ValueError(f"bounded focusability QP failed: {solution.message}")
        eta = np.asarray(solution.x, dtype=float)
    active = tuple(
        name for name, values in (("lower", np.isclose(eta, lower_values)), ("upper", np.isclose(eta, upper_values)))
        if bool(np.any(values))
    ) + (("trust_radius",) if radius is not None and math.isclose(float(np.linalg.norm(eta)), radius, rel_tol=1e-8, abs_tol=1e-10) else ())
    initial = float(np.dot(b, b))
    predicted = objective(eta)
    return PredictionResult(
        eta, null_space, singular, rank, condition_number, initial, predicted,
        reference_variance, 0.0 if initial == 0.0 else 1.0 - reference_variance / initial,
        active, float(np.linalg.norm(constraints @ (null_space @ eta))), tolerance,
    )
