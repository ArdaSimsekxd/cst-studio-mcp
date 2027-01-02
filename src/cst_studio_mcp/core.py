"""What all tools share: the server, the CST session, argument types and helpers."""
from pathlib import Path
from typing import Annotated, Literal

import pywintypes
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__
from .session import CSTError, Session, explain, invoke, invoke_bool
from .vba import InvalidInput, Macro, block, call, identifier, join, text

Value = Annotated[float | str, Field(description="Number in project units, or an expression with parameters, e.g. '-W/2'")]
Range = Annotated[list[Value], Field(min_length=2, max_length=2, description="[min, max]. Equal limits make a sheet.")]
Point = Annotated[list[Value], Field(min_length=3, max_length=3, description="[x, y, z]")]
Axis = Literal["x", "y", "z"]
Face = Literal["electric", "magnetic", "open", "expanded open", "periodic", "conducting wall", "unit cell"]
Symmetry = Literal["none", "electric", "magnetic"]
Name = Annotated[str, Field(description="New name: letters, digits and _")]
Solid = Annotated[str, Field(description="Full solid name, 'component:solid'")]
Number = Annotated[float, Field(allow_inf_nan=False)]
Position = Annotated[list[Number], Field(min_length=3, max_length=3, description="[x, y, z] as numbers in project units, in global coordinates")]
AbsolutePath = Annotated[str, Field(description="Absolute path on a local drive, e.g. C:\\work\\patch.cst")]

READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)

mcp = MCPServer("CST Studio", version=__version__, instructions="""\
Controls CST Studio Suite on this computer. Usual order: cst_new, cst_units, cst_set_parameter,
cst_material, geometry, cst_frequency_range, cst_boundary, a port, cst_monitor, cst_save_as,
cst_solve, cst_job until it is finished, cst_s_parameters, cst_farfield.
Create parameters first and use their names in the geometry: only then do cst_set_parameter and
cst_sweep change the model. Look at the model with cst_screenshot before solving. A solver run can take
hours and uses a license, so ask the user first. Geometry changes make existing results invalid.
For thermal, mechanical, static and particle problems choose the solver with cst_solver_settings first.
For cable harnesses start with cst_new kind=cable. The cst_pcb tools work on PCB Studio projects by their path.""")

session = Session()

PROBLEMS = {"HF": "High Frequency", "LF": "Low Frequency", "Thermal": "Thermal", "Mechanics": "Mechanics",
            "PT Tracking": "Tracking Solver", "PT PIC": "PIC Solver", "PT Wakefields": "Wakefield Solver"}


async def build(caption: str, macro: Macro) -> str:
    await session.run(caption, session.history, caption, macro)
    return f"Done: {caption}"


def problem_type(solver: str) -> str:
    return PROBLEMS.get(solver) or PROBLEMS[solver.split()[0]]


def solver_type(solver: str) -> Macro:
    """CST ignores a solver that does not belong to the active problem type, so that one comes first."""
    return join(call("ChangeProblemType", problem_type(solver)), call("ChangeSolverType", solver))


async def build_with_solver(caption: str, macro: Macro, solver: str) -> str:
    """Run a macro that contains solver_type(solver), and check that CST really selected it."""
    missing = "This CST edition or license may not include it."

    def work() -> None:
        session.require(macro)
        try:  # CST 2026 crashes at the next change of the problem type if it refuses one inside the history
            invoke(session.project, "ChangeProblemType", problem_type(solver))
        except (CSTError, pywintypes.com_error) as error:
            raise CSTError(f"CST refused the solver {solver!r}. {missing} {explain(error)}") from error
        session.history(caption, macro)
        active = invoke(session.project, "GetSolverType")
        if active != solver:
            raise CSTError(f"CST did not select the solver {solver!r}: {active!r} is active. {missing}")
    await session.run(caption, work)
    return f"Done: {caption}"


def local_path(path: str, *suffixes: str, existing: bool = False) -> Path:
    p = Path(path)
    if not p.is_absolute() or len(p.drive) != 2 or ":" in path[2:] or p.suffix.lower() not in suffixes:
        raise InvalidInput(f"Use an absolute path on a local drive that ends in {' or '.join(suffixes)}.")
    p = p.resolve()
    if len(p.drive) != 2 or not p.parent.is_dir():
        raise InvalidInput("The folder must exist on a local drive.")
    if existing and not p.is_file():
        raise InvalidInput(f"There is no file {p}.")
    if not existing and p.exists():
        raise InvalidInput(f"{p} already exists. Choose a new name.")
    return p


def written(path: Path) -> str:
    if not path.is_file():
        raise CSTError(f"CST reported no error but did not write {path}.")
    return str(path)


async def shape(kind: str, name: str, component: str, material: str, *steps: tuple) -> str:
    identifier(name)
    identifier(component)
    macro = block(kind, ("Reset",), ("Name", name), ("Component", component), ("Material", text(material)),
                  *steps, ("Create",))
    solid = f"{component}:{name}"

    def create() -> str:
        if invoke_bool(invoke(session.project, "Solid"), "DoesExist", solid):
            raise CSTError(f"{solid} already exists. Delete it first or use another name.")
        session.require(macro)  # before the component, so that a refused shape leaves nothing behind
        if not invoke_bool(invoke(session.project, "Component"), "DoesExist", component):
            session.history(f"new component: {component}", call("Component.New", component))
        session.history(f"define {kind.lower()}: {solid}", macro)
        return f"Created {solid}"
    return await session.run(f"create {solid}", create)


async def edit_solids(caption: str, macro: Macro, *solids: str) -> str:
    def edit() -> str:
        for solid in solids:
            session.require_solid(solid)
        session.history(caption, macro)
        return f"Done: {caption}"
    return await session.run(caption, edit)


def face_id(solid: str, point: list[float]) -> int:
    """The number CST gives to the face of a solid at a point. Runs on the CST thread."""
    session.require_solid(solid)
    found = invoke(invoke(session.project, "Pick"), "GetFaceIdFromPoint", solid, *point)
    if not isinstance(found, int) or found < 1:
        raise CSTError(f"{solid} has no face at {point}. Give a point on the face, not on its edge.")
    return found


async def on_face(caption: str, solid: str, point: list[float], obj: str, *steps: tuple, add: str = "AddFace") -> str:
    """Create a source, load or surface property on the face of a solid."""
    text(solid)

    def create() -> str:
        full = block(obj, ("Reset",), *steps, (add, solid, face_id(solid, point)), ("Create",))
        session.history(caption, full)
        return f"Done: {caption}"
    return await session.run(caption, create)
