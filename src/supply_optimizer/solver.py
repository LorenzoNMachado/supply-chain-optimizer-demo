"""HiGHS termination and qualified objective bounds."""

from dataclasses import dataclass
from fractions import Fraction
from math import isclose, isfinite
from numbers import Real
import re
from sys import float_info

import scipy

from .numerics import MAX_OBJECTIVE, InvalidInput, outward
from .validation import OBJECTIVE_ATOL, OBJECTIVE_RTOL


def backend_version():
    try:
        from scipy.optimize._highspy import _core

        return f"{_core.HIGHS_VERSION_MAJOR}.{_core.HIGHS_VERSION_MINOR}.{_core.HIGHS_VERSION_PATCH}"
    except (ImportError, AttributeError):
        return None


@dataclass(frozen=True)
class SolverConfig:
    time_limit: float
    mip_rel_gap: float

    def __post_init__(self):
        for name, value in vars(self).items():
            converted = finite_float(value)
            if converted is None or converted < 0:
                raise InvalidInput(f"{name} must be a finite, nonnegative number")
            object.__setattr__(self, name, converted)


@dataclass(frozen=True)
class SolverDiagnostics:
    status: str
    raw_status: int | None
    termination_reason: str
    solver_message: str
    primal_objective: float | None
    dual_bound: float | None
    absolute_gap: float | None
    relative_gap: float | None
    reported_relative_gap: float | None
    execution_seconds: float | None
    node_count: int | None
    config: SolverConfig
    solver_version: str | None
    scipy_version: str
    native_status: int | None = None
    reported_primal_objective: float | None = None
    reported_dual_bound: float | None = None
    dual_unavailable_reason: str | None = None
    primal_unavailable_reason: str | None = None
    max_solver_sanitization: float | None = None
    max_witness_adjustment: float | None = None


class NoFeasiblePlan(RuntimeError):
    def __init__(self, diagnostics: SolverDiagnostics, detail=""):
        super().__init__(f"{diagnostics.status}: {diagnostics.solver_message}" + (f" ({detail})" if detail else ""))
        self.diagnostics = diagnostics
        self.detail = detail


def finite_float(value):
    try:
        return float(value) if not isinstance(value, bool) and isinstance(value, Real) and isfinite(value) else None
    except OverflowError:
        return None


def termination(result):
    """Use the native status embedded by SciPy when wrapper codes are ambiguous."""
    raw = result.status
    message = str(result.message).lower().strip()
    match = re.search(r"\bhighs status (\d+): ([^)]*)", message)
    native = int(match[1]) if match else None
    wrapper_text = message[:match.start()].rstrip(" .(") if match else ""
    text = match[2].strip() if match else message
    primal_text = None
    if text.startswith("model_status is "):
        text, _, trailing = text.removeprefix("model_status is ").partition(";")
        text = text.strip()
        primal_text = trailing.strip().removeprefix("primal_status is ")
    if native == 2 or "model error" in text or "load error" in text:
        return "model_construction_error", native
    if raw in (2, 3) and getattr(result, "x", None) is not None:
        return "solver_status_conflict", native

    known = {
        7: (0, "optimal", "optimality_criterion_met"),
        8: (2, "infeasible", "infeasibility_proven"),
        10: (3, "unbounded", "unbounded"),
        13: (1, "time limit", "time_limit"),
        14: (1, "iteration limit", "iteration_limit"),
    }
    wrapper_status = {
        "optimization terminated successfully": 7, "the problem is infeasible": 8,
        "the problem is unbounded": 10, "time limit reached": 13, "iteration limit reached": 14,
    }.get(wrapper_text)
    if wrapper_status is not None and wrapper_status != native:
        return "solver_status_conflict", native
    if native == 8 and primal_text == "feasible":
        return "solver_status_conflict", native
    if native in known:
        status, phrase, reason = known[native]
        if raw == status and (text == phrase or text == f"{phrase} reached"):
            return reason, native
        return "solver_status_conflict", native
    if native == 9:
        return "unbounded_or_infeasible", native
    if native is not None:
        return "solver_error", native
    if raw == 0 and text.rstrip(".") in {"optimal", "optimization terminated successfully"}:
        return "optimality_criterion_met", None
    if raw == 2 and text.rstrip(".") in {"infeasible", "the problem is infeasible"}:
        return "infeasibility_proven", None
    if raw == 3 and text.rstrip(".") in {"unbounded", "the problem is unbounded"}:
        return "unbounded", None
    if raw == 1:
        for phrase in ("time_limit", "iteration_limit", "node_limit"):
            indicator = phrase.replace("_", " ")
            if text.rstrip(".") in {indicator, f"{indicator} reached"}:
                return phrase, None
        return "limit_reached", None
    return "solver_error" if raw == 4 else "solver_status_conflict", None


def failed_diagnostics(config, status, message):
    """Record failures that occur outside a call returning SciPy diagnostics."""
    return SolverDiagnostics(
        status=status, raw_status=None, termination_reason=status, solver_message=message,
        primal_objective=None, dual_bound=None, absolute_gap=None, relative_gap=None, reported_relative_gap=None,
        execution_seconds=None, node_count=None, config=config, solver_version=backend_version(),
        scipy_version=scipy.__version__, dual_unavailable_reason=status, primal_unavailable_reason=status,
    )


def diagnose(result, config, execution_seconds, primal, *, checked_objective=None, variable_count=0,
             cost_rounding=Fraction(), sanitization=None, witness_adjustment=None, rejection=None):
    reason, native = termination(result)
    reported_primal = finite_float(getattr(result, "fun", None))
    reported_dual = finite_float(getattr(result, "mip_dual_bound", None))
    # Nonnegative objective terms avoid cancellation. This budget covers binary64
    # summation and multiplication order, not the MIP gap or physical feasibility.
    roundoff = (variable_count + 8) * float_info.epsilon * max(
        abs(reported_primal or 0), abs(reported_dual or 0), abs(checked_objective or 0),
    )
    dual = None
    issue = None
    if reason not in {"optimality_criterion_met", "time_limit", "iteration_limit", "node_limit", "limit_reached"}:
        issue = f"termination does not support a dual bound: {reason}"
    elif reported_dual is None or abs(reported_dual) > MAX_OBJECTIVE:
        issue = "solver dual bound is missing, nonfinite or outside the objective envelope"
    elif primal is not None and (reported_primal is None or
                                 abs(reported_primal - checked_objective) > roundoff):
        issue = "solver primal is missing, nonfinite or inconsistent with the reconstructed cost"
    elif ((reported_primal is not None and reported_dual > reported_primal + roundoff) or
          (primal is not None and reported_dual > primal + roundoff)):
        issue = "solver dual bound exceeds a primal objective beyond the roundoff budget"
    else:
        # Keep a solver-only bound if no incumbent was found. A candidate/solver
        # reconciliation, when present, requires a numerical roundoff allowance.
        margin = Fraction(roundoff) if primal is not None else Fraction()
        dual = outward(max(Fraction(), Fraction(reported_dual) - cost_rounding - margin), upper=False)

    absolute_gap = relative_gap = None
    if primal is not None and dual is not None:
        absolute_gap = primal - dual
        relative_gap = absolute_gap / primal if primal else 0.0
    if primal is None:
        status = {
            "infeasibility_proven": "infeasible",
            "unbounded": "unbounded",
            "model_construction_error": "model_construction_error",
        }.get(reason, "no_feasible_solution_found")
    elif reason != "optimality_criterion_met" or dual is None:
        status = "feasible_not_proven"
    elif (abs(reported_primal - reported_dual) <= roundoff
          and isclose(primal, dual, abs_tol=OBJECTIVE_ATOL, rel_tol=OBJECTIVE_RTOL)):
        status = "optimal"
    elif relative_gap <= config.mip_rel_gap + (roundoff / primal if primal else 0):
        status = "optimal_within_tolerance"
    else:
        status = "feasible_not_proven"

    nodes = finite_float(getattr(result, "mip_node_count", None))
    return SolverDiagnostics(
        status, int(result.status), reason, str(result.message), primal, dual, absolute_gap, relative_gap,
        finite_float(getattr(result, "mip_gap", None)), execution_seconds,
        int(nodes) if nodes is not None and nodes >= 0 and nodes.is_integer() else None,
        config, backend_version(), scipy.__version__, native, reported_primal, reported_dual,
        issue, (rejection or "no verified feasible candidate") if primal is None else None,
        sanitization, witness_adjustment,
    )


def objective_difference(fixed: SolverDiagnostics, flexible: SolverDiagnostics):
    """Subtract qualified minimization bounds with directed rounding."""
    def endpoints(result):
        primal = finite_float(result.primal_objective) if result.primal_unavailable_reason is None else None
        dual = finite_float(result.dual_bound) if result.dual_unavailable_reason is None else None
        if primal is not None and not 0 <= primal <= MAX_OBJECTIVE:
            primal = None
        if dual is not None and not 0 <= dual <= MAX_OBJECTIVE:
            dual = None
        if primal is not None and dual is not None and dual > primal:
            dual = None
        return primal, dual

    fixed_primal, fixed_dual = endpoints(fixed)
    flexible_primal, flexible_dual = endpoints(flexible)
    lower = upper = None
    if fixed_dual is not None and flexible_primal is not None:
        lower = outward(Fraction(fixed_dual) - Fraction(flexible_primal), upper=False)
    if fixed_primal is not None and flexible_dual is not None:
        upper = outward(Fraction(fixed_primal) - Fraction(flexible_dual), upper=True)
    return lower, upper
