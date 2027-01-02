"""CST's material library, dispersive materials, plane waves, unit cells and probes."""
import re
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from .core import READ, WRITE, Point, Value, build, build_with_solver, mcp, session, solver_type
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, Macro, block, call, expression, join, text

# One method call with plain arguments. Anything else in a material file could be any VBA code.
CALL = re.compile(r'''\.\w+(\s+("[^"]*"|[-+.\w]+)(\s*,\s*("[^"]*"|[-+.\w]+))*)?''')

MODELS = {"debye": ("Debye1st", ("static epsilon", "relaxation time in s")),
          "drude": ("Drude", ("plasma frequency in rad/s", "collision frequency in 1/s")),
          "lorentz": ("Lorentz", ("static epsilon", "resonance frequency in rad/s", "damping frequency in 1/s"))}


# --- materials --------------------------------------------------------------------------------


def library() -> dict[str, Path]:
    folder = Path(invoke(session.project, "GetInstallPath"), "Library", "Materials")
    found = {file.stem: file for file in folder.glob("*.mtd")}
    if not found:
        raise CSTError(f"There are no material files in {folder}.")
    return found


def new_material(name: str, macro: Macro) -> str:
    if invoke_bool(invoke(session.project, "Material"), "Exists", name):
        raise CSTError(f"Material {name!r} already exists.")
    session.history(f"define material: {name}", macro)
    return f"Created material {name}"


def definition(file: Path) -> str:
    """The VBA body of a material file: the lines of its [Definition] section."""
    data = file.read_bytes()
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252", "replace")
    lines, inside = [], False
    for line in map(str.strip, content.splitlines()):
        if line.startswith("["):
            inside = line == "[Definition]"
        elif inside and line and not line.startswith("'"):
            if not CALL.fullmatch(line):
                raise CSTError(f"{file} has a line that this server does not run: {line[:100]}")
            lines.append(line)
    if not lines:
        raise CSTError(f"{file} has no material definition.")
    if not any(line.lower() == ".create" for line in lines):
        lines.append(".Create")
    return "\n".join(lines)


@mcp.tool(annotations=READ)
async def cst_library_materials(search: str = "") -> dict[str, Any]:
    """Find materials in CST's own library, e.g. 'rogers' or 'copper'."""
    def find() -> dict[str, Any]:
        names = sorted(name for name in library() if search.lower() in name.lower())
        return dict(materials=names[:200], total=len(names))
    return await session.run("read material library", find)


@mcp.tool(annotations=WRITE)
async def cst_load_material(name: Annotated[str, Field(description="Exact name from cst_library_materials")]) -> str:
    """Load a material from CST's own library into the project."""
    def load() -> str:
        file = library().get(name)
        if file is None:
            raise CSTError(f"CST's library has no material {name!r}. Use cst_library_materials to find it.")
        return new_material(name, Macro(f'With Material\n.Reset\n.Name "{text(name)}"\n{definition(file)}\nEnd With'))
    return await session.run(f"load material: {name}", load)


@mcp.tool(annotations=WRITE)
async def cst_dispersive_material(name: str, model: Literal["debye", "drude", "lorentz", "table"],
                                  epsilon_infinity: Value = 1,
                                  coefficients: Annotated[list[Value], Field(max_length=3)] = [],
                                  table: Annotated[list[Annotated[list[float], Field(min_length=3, max_length=3)]], Field(max_length=2000, description="[frequency, epsilon', epsilon''] rows")] = [],
                                  max_order: Annotated[int, Field(ge=1, le=50, description="Table only: highest order of the fit")] = 10) -> str:
    """Create a material whose permittivity changes with frequency.

    debye: coefficients = [static epsilon, relaxation time in s].
    drude: [plasma frequency in rad/s, collision frequency in 1/s].
    lorentz: [static epsilon, resonance frequency in rad/s, damping frequency in 1/s].
    table: measured rows, with the frequency in the project unit. CST fits a model to them.
    """
    text(name)
    steps: list[tuple] = [("Reset",), ("Name", name), ("Folder", ""), ("FrqType", "all"), ("Type", "Normal"), ("Mu", 1)]
    if model == "table":
        if len(table) < 2 or coefficients:
            raise InvalidInput("The table model needs at least two rows and no coefficients.")
        steps += [("DispersiveFittingFormatEps", "Real_Imag"),
                  *(("AddDispersionFittingValueEps", *map(expression, row), 1) for row in table),
                  ("DispersiveFittingSchemeEps", "Nth Order"), ("MaximalOrderNthModelFitEps", max_order),
                  ("UseGeneralDispersionEps", True)]
    else:
        kind, meaning = MODELS[model]
        if len(coefficients) != len(meaning) or table:
            raise InvalidInput(f"The {model} model needs these coefficients and no table: {', '.join(meaning)}.")
        steps += [("DispModelEps", kind), ("EpsInfinity", expression(epsilon_infinity)),
                  *((f"DispCoeff{i}Eps", expression(value)) for i, value in enumerate(coefficients, 1))]
    macro = block("Material", *steps, ("Create",))
    return await session.run(f"define material: {name}", new_material, name, macro)


# --- excitation and monitors ------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_plane_wave(direction: Point = [0, 0, -1], electric_field: Annotated[Point, Field(description="Vector in V/m, not parallel to direction")] = [1, 0, 0],
                         polarization: Literal["linear", "left circular", "right circular"] = "linear",
                         reference_frequency: Annotated[Value | None, Field(description="Circular only")] = None) -> str:
    """Excite the model with a plane wave instead of ports, for scattering and radar cross section.

    Sets the time and frequency domain solvers to use it. Needs open boundaries. Add a far field monitor for RCS.
    """
    circular = polarization != "linear"
    if circular and reference_frequency is None:
        raise InvalidInput("Circular polarization needs reference_frequency.")
    if all(isinstance(value, (int, float)) for value in [*direction, *electric_field]):
        (a, b, c), (x, y, z) = direction, electric_field
        if not any((b * z - c * y, c * x - a * z, a * y - b * x)):
            raise InvalidInput("direction and electric_field must not be zero or parallel.")
    steps = [("Reset",), ("Normal", *map(expression, direction)), ("EVector", *map(expression, electric_field)),
             ("Polarization", "Circular" if circular else "Linear")]
    if circular:
        steps += [("ReferenceFrequency", expression(reference_frequency)),
                  ("CircularDirection", polarization.split()[0].capitalize())]
    return await build("define plane wave", join(
        block("PlaneWave", *steps, ("SetUserDecouplingPlane", False), ("Store",)),
        call("Solver.StimulationPort", "Plane Wave"), call("FDSolver.Stimulation", "Plane Wave", 1)))


@mcp.tool(annotations=WRITE)
async def cst_unit_cell(period_x: Value, period_y: Value, theta: Value = 0, phi: Value = 0, grid_angle: Value = 90,
                        modes: Annotated[int, Field(ge=2, le=200, description="Floquet modes per port. The first two are the plane waves TE and TM")] = 2,
                        ground: Annotated[bool, Field(description="Metal wall at zmin, for reflectarrays")] = False) -> str:
    """Repeat the model endlessly in x and y, for metasurfaces, frequency selective surfaces and arrays.

    Sets unit cell boundaries, the scan angle in degrees, Floquet ports at zmax and zmin, and the frequency domain solver.
    """
    sides = ("Zmax",) if ground else ("Zmax", "Zmin")
    boundary = block(
        "Boundary", *((side, "unit cell") for side in ("Xmin", "Xmax", "Ymin", "Ymax")),
        ("Zmin", "electric" if ground else "expanded open"), ("Zmax", "expanded open"),
        ("Xsymmetry", "none"), ("Ysymmetry", "none"), ("Zsymmetry", "none"),
        ("UnitCellFitToBoundingBox", False), ("UnitCellDs1", expression(period_x)),
        ("UnitCellDs2", expression(period_y)), ("UnitCellAngle", expression(grid_angle)),
        ("PeriodicUseConstantAngles", True), ("SetPeriodicBoundaryAngles", expression(theta), expression(phi)),
        ("SetPeriodicBoundaryAnglesDirection", "inward"))
    ports = block("FloquetPort", ("Reset",), *(step for side in sides for step in (
        ("Port", side), ("SetNumberOfModesConsidered", modes))))
    return await build_with_solver("define unit cell", join(
        boundary, ports, solver_type("HF Frequency Domain"), call("FDSolver.ResetExcitationList"),
        *(call("FDSolver.AddToExcitationList", side, "TE(0,0);TM(0,0)") for side in sides),
        call("FDSolver.Stimulation", "List", "List")), "HF Frequency Domain")


@mcp.tool(annotations=WRITE)
async def cst_probe(field: Literal["efield", "hfield"], position: Point,
                    orientation: Literal["x", "y", "z", "all"] = "all") -> str:
    """Record the field over time and frequency at one point during the next solver run."""
    return await build(f"define probe: {field}", block(
        "Probe", ("Reset",), ("AutoLabel", 1), ("Field", field), ("Orientation", orientation),
        *((f"{axis}pos", expression(value)) for axis, value in zip("XYZ", position)), ("Create",)))
