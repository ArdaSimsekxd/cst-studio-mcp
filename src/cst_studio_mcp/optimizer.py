"""CST's own optimizer."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field

from .core import DESTRUCTIVE, Number, mcp, session
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, identifier, text

ALGORITHMS = {"trust region": "Trust_Region", "nelder mead": "Nelder_Mead_Simplex", "cma-es": "CMAES"}


class Variable(BaseModel):
    parameter: str
    minimum: Number
    maximum: Number


class Goal(BaseModel):
    """What an S-parameter must do in a frequency range."""
    result: str = Field("1D Results\\S-Parameters\\S1,1", description="Tree item of a complex curve")
    operator: Literal["<", ">", "=", "min", "max", "move min", "move max"] = Field(
        "<", description="'move min' moves the lowest point of the curve to the frequency in target")
    target: Number | None = Field(None, description="In dB, default -10. For 'move min' and 'move max': a frequency, no default")
    frequency: Annotated[list[Number], Field(min_length=2, max_length=2)] | None = Field(
        None, description="[from, to]. Default: the whole range")
    weight: Number = Field(1, gt=0)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_optimize(variables: Annotated[list[Variable], Field(min_length=1, max_length=20)],
                       goals: Annotated[list[Goal], Field(min_length=1, max_length=20)],
                       algorithm: Literal["trust region", "nelder mead", "cma-es"] = "trust region",
                       max_evaluations: Annotated[int, Field(ge=2, le=1000)] = 30) -> dict[str, Any]:
    """Let CST's optimizer change parameters until S-parameter goals are met. Returns at once: follow it with cst_job.

    Runs up to max_evaluations simulations, changes the parameters, and replaces the goals and settings that the
    project's optimizer had: ask the user first. 'trust region' needs the fewest runs from a good start, about 10 for
    one parameter. 'cma-es' searches widely but needs many. To compare known values use cst_sweep.
    """
    for variable in variables:
        identifier(variable.parameter)
        if not variable.minimum < variable.maximum:
            raise InvalidInput(f"{variable.parameter}: minimum must be below maximum.")
    for goal in goals:
        text(goal.result)
        if goal.frequency and not goal.frequency[0] < goal.frequency[1]:
            raise InvalidInput("frequency must be [from, to].")
        if goal.target is None and goal.operator.startswith("move"):
            raise InvalidInput(f"'{goal.operator}' needs a frequency as target.")
    names = [variable.parameter for variable in variables]
    if len(set(names)) < len(names):
        raise InvalidInput("Every parameter can be varied only once.")
    kind = ALGORITHMS[algorithm]

    def values() -> dict[str, float]:
        numbers = {invoke(session.project, "GetParameterName", i): invoke(session.project, "GetParameterNValue", i)
                   for i in range(invoke(session.project, "GetNumberOfParameters"))}
        return {name: numbers[name] for name in names}

    def optimize() -> dict[str, Any]:
        for name in names:
            if not invoke_bool(session.project, "DoesParameterExist", name):
                raise CSTError(f"There is no parameter {name}.")
        before = values()
        optimizer = invoke(session.project, "Optimizer")
        for method, *arguments in (("SetOptimizerType", kind), ("SetUseMaxEval", True, kind),
                                   ("SetMaxEval", max_evaluations, kind), ("StartActiveSolver", True),
                                   ("SetAlwaysStartFromCurrent", True), ("InitParameterList",), ("ResetParameterList",),
                                   ("DeleteAllGoals",)):
            invoke(optimizer, method, *arguments)
        for variable in variables:
            invoke(optimizer, "SelectParameter", variable.parameter, True)
            invoke(optimizer, "SetParameterMin", variable.minimum)
            invoke(optimizer, "SetParameterMax", variable.maximum)
        for goal in goals:
            invoke(optimizer, "SelectGoal", invoke(optimizer, "AddGoal", "1DC Primary Result"), True)
            invoke(optimizer, "SetGoal1DCResultName", goal.result)
            invoke(optimizer, "SetGoalScalarType", "magdb20")
            invoke(optimizer, "SetGoalOperator", goal.operator)
            if goal.operator not in ("min", "max"):
                invoke(optimizer, "SetGoalTarget", -10 if goal.target is None else goal.target)
            invoke(optimizer, "SetGoalWeight", goal.weight)
            invoke(optimizer, "SetGoalRangeType", "range" if goal.frequency else "total")
            if goal.frequency:
                invoke(optimizer, "SetGoalRange", *goal.frequency)
        invoke(optimizer, "Start")
        after, messages = values(), session.messages()
        if after == before and not messages:  # a real run always leaves messages
            raise CSTError("The parameters are unchanged and CST wrote no message, so the optimizer did not run. "
                           "Check that cst_solve works in this project, or compare values with cst_sweep.")
        return dict(algorithm=algorithm, before=before, after=after, messages=messages[-500:])
    session.require_project()
    return await session.start(f"optimization of {', '.join(names)}", optimize)
