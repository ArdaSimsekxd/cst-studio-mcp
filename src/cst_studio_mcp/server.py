"""MCP tools for CST Studio Suite."""
import asyncio
import itertools
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

import pywintypes
from mcp.server.mcpserver import Image
from mcp.types import ToolAnnotations
from pydantic import Field

from . import results
from .core import (DESTRUCTIVE, READ, WRITE, AbsolutePath, Axis, Face, Name, Point, Range, Solid, Symmetry, Value,
                   build, build_with_solver, edit_solids, local_path, mcp, session, shape, solver_type, written)
from .session import CSTError, explain, installations, invoke, invoke_bool
from .vba import InvalidInput, Macro, block, call, expression, identifier, join, span, text

SOLVERS = {"time domain": "HF Time Domain", "frequency domain": "HF Frequency Domain",
           "eigenmode": "HF Eigenmode", "integral equation": "HF IntegralEq",
           "multilayer": "HF Multilayer", "asymptotic": "HF Asymptotic",
           "electrostatic": "LF EStatic", "magnetostatic": "LF MStatic", "stationary current": "LF Stationary Current",
           "low frequency": "LF Frequency Domain", "low frequency time domain": "LF Time Domain (MQS)",
           "particle tracking": "PT Tracking", "particle in cell": "PT PIC", "wakefield": "PT Wakefields",
           "thermal steady state": "Thermal Steady State", "thermal transient": "Thermal Transient",
           "mechanics": "Mechanics"}

DURATIONS = {"thermal transient": "ThermalTDSolver", "low frequency time domain": "MQSTDSolver"}

PROJECTS = {"microwave": "NewMWS", "particle": "NewPS", "cable": "NewCS"}

STATUS_TIMEOUT = 5


# --- project ----------------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def cst_status() -> dict[str, Any]:
    """Show installed CST versions, the connected project and the running job. Never starts CST."""
    status = dict(installed=installations(), **session.describe(), job=session.job_status())
    if status["connected"] and not session.busy:
        try:
            status["responding"] = await session.run("status check", session.alive, timeout=STATUS_TIMEOUT)
        except CSTError:  # still waiting for an answer: the job now shows it
            status |= dict(responding=False, job=session.job_status())
    return status


@mcp.tool(annotations=WRITE)
async def cst_new(version: Annotated[str, Field(description="Year, e.g. 2025. Default: newest")] = "",
                  kind: Literal["microwave", "particle", "cable"] = "microwave") -> dict[str, Any]:
    """Start CST and create an empty 3D project. Take cable for the cst_cable tools."""
    return await session.run("start CST with a new project", session.connect, "new", version, None, PROJECTS[kind])


@mcp.tool(annotations=WRITE)
async def cst_open(path: AbsolutePath, version: str = "") -> dict[str, Any]:
    """Open a .cst project. Projects can contain macros: open only files that the user trusts."""
    file = local_path(path, ".cst", existing=True)
    return await session.run("open project", session.connect, "open", version, str(file))


@mcp.tool(annotations=WRITE)
async def cst_attach(version: str = "") -> dict[str, Any]:
    """Connect to the active 3D project of a CST window that is already open."""
    return await session.run("attach to CST", session.connect, "attach", version)


@mcp.tool(annotations=WRITE)
async def cst_release() -> dict[str, Any]:
    """Disconnect from the project. Does not save, and leaves CST open for the user."""
    return await session.run("release", session.release)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_save() -> str:
    """Save the project to its current file, replacing the previous version."""
    if session.source == "new":  # CST would open a dialog and block
        raise CSTError("This project has no file yet. Use cst_save_as.")
    await session.run("save", lambda: invoke(session.project, "Save"))
    return "Saved"


@mcp.tool(annotations=WRITE)
async def cst_save_as(path: AbsolutePath, include_results: bool = True) -> str:
    """Save the project to a new .cst file. Never overwrites."""
    def save() -> str:
        file = local_path(path, ".cst")  # checked here, where no other call can create it meanwhile
        invoke(session.project, "SaveAs", str(file), include_results)
        session.source = written(file)
        return session.source
    return await session.run("save as", save)


# --- parameters -------------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def cst_parameters() -> list[dict[str, Any]]:
    """List the project parameters with their expressions and values."""
    def read() -> list[dict[str, Any]]:
        p = session.project
        return [dict(name=invoke(p, "GetParameterName", i), expression=invoke(p, "GetParameterSValue", i),
                     value=invoke(p, "GetParameterNValue", i))
                for i in range(invoke(p, "GetNumberOfParameters"))]
    return await session.run("read parameters", read)


@mcp.tool(annotations=WRITE)
async def cst_set_parameter(name: Name, value: Value, description: str = "", rebuild: bool = True) -> str:
    """Create or change a parameter. The value can use other parameters, e.g. 'W/2'.

    To change several parameters, pass rebuild=false for all but the last one.
    """
    identifier(name)
    formula = expression(value)
    note = text(description) if description else ""

    def store() -> str:
        p = session.project
        session.require_parameters(formula)
        invoke(p, "StoreParameter", name, str(formula))
        if note:
            invoke(p, "SetParameterDescription", name, note)
        if rebuild:
            invoke(p, "Rebuild")
        return f"{name} = {formula}"
    return await session.run(f"set parameter {name}", store)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_delete_parameter(name: Name) -> str:
    """Delete a parameter. Refuses if the model uses it."""
    identifier(name)

    def delete() -> str:
        p = session.project
        if not invoke_bool(p, "DoesParameterExist", name):
            raise CSTError(f"There is no parameter {name}.")
        if invoke_bool(p, "DoesProjectDependOnParameter", name):
            raise CSTError(f"The model uses {name}, so it was not deleted.")
        invoke(p, "DeleteParameter", name)
        return f"Deleted {name}"
    return await session.run(f"delete parameter {name}", delete)


@mcp.tool(annotations=WRITE)
async def cst_rebuild() -> str:
    """Rebuild the model from its history."""
    await session.run("rebuild", lambda: invoke(session.project, "Rebuild"))
    return "Rebuilt"


# --- simulation setup -------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_units(geometry: Literal["mm", "cm", "m", "um", "nm", "mil", "in", "ft"] = "mm",
                    frequency: Literal["Hz", "kHz", "MHz", "GHz", "THz", "PHz"] = "GHz",
                    time: Literal["fs", "ps", "ns", "us", "ms", "s"] = "ns") -> str:
    """Set the project units. Do this before the geometry."""
    return await build("define units", block("Units", ("Geometry", geometry), ("Frequency", frequency), ("Time", time)))


@mcp.tool(annotations=WRITE)
async def cst_frequency_range(minimum: Value, maximum: Value) -> str:
    """Set the simulated frequency range in the project's frequency unit."""
    return await build("define frequency range", call("Solver.FrequencyRange", *span(minimum, maximum, "Frequency")))


@mcp.tool(annotations=WRITE)
async def cst_boundary(xmin: Face = "expanded open", xmax: Face = "expanded open",
                       ymin: Face = "expanded open", ymax: Face = "expanded open",
                       zmin: Face = "expanded open", zmax: Face = "expanded open",
                       x_symmetry: Symmetry = "none", y_symmetry: Symmetry = "none",
                       z_symmetry: Symmetry = "none") -> str:
    """Set the boundary conditions. 'expanded open' (open, add space) suits antennas."""
    return await build("define boundaries", block(
        "Boundary", ("Xmin", xmin), ("Xmax", xmax), ("Ymin", ymin), ("Ymax", ymax), ("Zmin", zmin), ("Zmax", zmax),
        ("Xsymmetry", x_symmetry), ("Ysymmetry", y_symmetry), ("Zsymmetry", z_symmetry),
        ("ApplyInAllDirections", False)))


@mcp.tool(annotations=WRITE)
async def cst_background(epsilon: Value = 1.0, mu: Value = 1.0, x_space: Range = [0, 0],
                         y_space: Range = [0, 0], z_space: Range = [0, 0]) -> str:
    """Set the material around the model and the extra space, [lower, upper] per axis."""
    return await build("define background", block(
        "Background", ("Type", "Normal"), ("Epsilon", expression(epsilon)), ("Mu", expression(mu)),
        *((f"{axis}{side}Space", expression(value))
          for axis, pair in zip("XYZ", (x_space, y_space, z_space)) for side, value in zip(("min", "max"), pair)),
        ("ApplyInAllDirections", False)))


@mcp.tool(annotations=WRITE)
async def cst_solver_settings(solver: Literal["time domain", "frequency domain", "eigenmode", "integral equation",
                                              "multilayer", "asymptotic", "electrostatic", "magnetostatic",
                                              "stationary current", "low frequency", "low frequency time domain",
                                              "particle tracking", "particle in cell", "wakefield",
                                              "thermal steady state", "thermal transient", "mechanics"] = "time domain",
                              accuracy_db: Annotated[int | None, Field(ge=-120, le=-10, description="Time domain only: steady state limit, e.g. -40")] = None,
                              modes: Annotated[int | None, Field(ge=1, le=1000, description="Eigenmode only: number of modes")] = None,
                              duration: Annotated[Value | None, Field(description="Thermal transient and low frequency time domain: simulated time in the project's time unit. Needed before the first run")] = None,
                              frequencies: Annotated[list[Value] | None, Field(min_length=1, max_length=100, description="Low frequency only: the frequencies to calculate, in the project's frequency unit. Needed before the first run")] = None) -> str:
    """Choose the solver that cst_solve runs, and its main setting."""
    if accuracy_db is not None and solver != "time domain":
        raise InvalidInput("accuracy_db applies only to the time domain solver.")
    if modes is not None and solver != "eigenmode":
        raise InvalidInput("modes applies only to the eigenmode solver.")
    if duration is not None and solver not in DURATIONS:
        raise InvalidInput(f"duration applies only to these solvers: {', '.join(DURATIONS)}.")
    if frequencies is not None and solver != "low frequency":
        raise InvalidInput("frequencies applies only to the low frequency solver.")
    macro = solver_type(SOLVERS[solver])
    if accuracy_db is not None:
        macro = join(macro, call("Solver.SteadyStateLimit", accuracy_db))
    if modes is not None:
        macro = join(macro, call("EigenmodeSolver.SetNumberOfModes", modes))
    if duration is not None:
        macro = join(macro, call(f"{DURATIONS[solver]}.SimulationDuration", expression(duration)))
    if frequencies is not None:
        macro = join(macro, block("LFSolver", ("ValueScaling", "peak"), ("ResetFrequencySettings",),
                                  *(("AddFrequency", expression(frequency)) for frequency in frequencies)))
    return await build_with_solver("define solver", macro, SOLVERS[solver])


@mcp.tool(annotations=WRITE)
async def cst_mesh(mesh: Literal["hexahedral", "tetrahedral"] = "hexahedral",
                   cells_per_wavelength: Annotated[int, Field(ge=4, le=100)] = 15) -> str:
    """Set the mesh type and density. Hexahedral is for the time domain solver, tetrahedral for the frequency domain."""
    kind, legacy = ("Hex", "PBA") if mesh == "hexahedral" else ("Tet", "Tetrahedral")
    return await build("define mesh", join(
        call("Mesh.MeshType", legacy),
        block("MeshSettings", ("SetMeshType", kind),
              # without this CST takes its own density for tetrahedra
              *([("Set", "CellsPerWavelengthPolicy", "cellsperwavelength")] if kind == "Tet" else []),
              ("Set", "StepsPerWaveNear", cells_per_wavelength),
              ("Set", "StepsPerWaveFar", cells_per_wavelength))))


@mcp.tool(annotations=WRITE)
async def cst_mesh_info() -> dict[str, Any]:
    """Generate the mesh and count its cells, to judge the run time before solving.

    After a run with cst_adaptive_mesh it gives the cells of the refined mesh.
    """
    def count() -> dict[str, Any]:
        mesh = invoke(session.project, "Mesh")
        cells = invoke(mesh, "GetNumberOfMeshCells")
        if not cells:  # CST gives 0 when the mesh is missing or outdated. Update also deletes the results
            invoke(mesh, "Update")
            cells = invoke(mesh, "GetNumberOfMeshCells")
        return dict(cells=cells)
    return await session.run("generate mesh", count)


# --- materials --------------------------------------------------------------------------------


@mcp.tool(annotations=READ)
async def cst_materials() -> list[str]:
    """List the materials in the project. 'PEC' and 'Vacuum' always work."""
    def read() -> list[str]:
        library = invoke(session.project, "Material")
        return [invoke(library, "GetNameOfMaterialFromIndex", i)
                for i in range(invoke(library, "GetNumberOfMaterials"))]
    return await session.run("list materials", read)


@mcp.tool(annotations=WRITE)
async def cst_material(name: str, epsilon: Value = 1.0, mu: Value = 1.0, tan_d: Value = 0.0,
                       tan_d_frequency: Value | None = None, sigma: Value | None = None,
                       lossy_metal: bool = False,
                       thermal_conductivity: Annotated[Value | None, Field(description="W/(K m)")] = None,
                       heat_capacity: Annotated[Value | None, Field(description="J/(K kg)")] = None,
                       density: Annotated[Value | None, Field(description="kg/m^3")] = None,
                       youngs_modulus: Annotated[Value | None, Field(description="GPa")] = None,
                       poissons_ratio: Value | None = None,
                       thermal_expansion: Annotated[Value | None, Field(description="1e-6/K")] = None) -> str:
    """Create a material. Dielectric: epsilon and tan_d (with the frequency it was measured at).

    Metal: lossy_metal=true and sigma in S/m, e.g. 5.8e7 for copper. Refuses if the name exists.
    The thermal solvers need thermal_conductivity, the transient one also heat_capacity and density.
    The mechanics solver needs youngs_modulus and poissons_ratio.
    """
    text(name)
    if lossy_metal and sigma is None:
        raise InvalidInput("A lossy metal needs sigma, the conductivity in S/m.")
    if sigma is not None and tan_d != 0:
        raise InvalidInput("Give either tan_d or sigma, not both.")
    if tan_d != 0 and tan_d_frequency is None:
        raise InvalidInput("Give tan_d_frequency with tan_d.")
    steps = [("Reset",), ("Name", name), ("Folder", ""), ("FrqType", "all"),
             ("Type", "Lossy Metal" if lossy_metal else "Normal"), ("Mu", expression(mu))]
    if not lossy_metal:
        steps.append(("Epsilon", expression(epsilon)))
    if sigma is not None:
        steps.append(("Sigma", expression(sigma)))
    if tan_d != 0:
        steps += [("TanD", expression(tan_d)), ("TanDFreq", expression(tan_d_frequency)),
                  ("TanDGiven", True), ("TanDModel", "ConstTanD")]
    if thermal_conductivity is not None:
        steps += [("ThermalType", "Normal"), ("ThermalConductivity", expression(thermal_conductivity))]
    if heat_capacity is not None:
        steps.append(("SpecificHeat", expression(heat_capacity), "J/K/kg"))
    if density is not None:
        steps.append(("Rho", expression(density)))
    if (youngs_modulus is None) != (poissons_ratio is None):
        raise InvalidInput("Give youngs_modulus and poissons_ratio together.")
    if youngs_modulus is not None:
        steps += [("MechanicsType", "Isotropic"), ("YoungsModulus", expression(youngs_modulus)),
                  ("PoissonsRatio", expression(poissons_ratio))]
    if thermal_expansion is not None:
        steps.append(("ThermalExpansionRate", expression(thermal_expansion)))
    macro = block("Material", *steps, ("Create",))

    def create() -> str:
        if invoke_bool(invoke(session.project, "Material"), "Exists", name):
            raise CSTError(f"Material {name!r} already exists.")
        session.history(f"define material: {name}", macro)
        return f"Created material {name}"
    return await session.run(f"define material: {name}", create)


# --- geometry ---------------------------------------------------------------------------------


def axial(axis: Axis, center: list[Value], limits: list[Value]) -> list[tuple]:
    """Center and range steps for shapes along an axis."""
    return [("Axis", axis), (f"{axis.upper()}range", *span(*limits, axis)),
            *((f"{a.upper()}center", expression(c)) for a, c in zip("xyz", center) if a != axis), ("Segments", 0)]


@mcp.tool(annotations=WRITE)
async def cst_brick(name: Name, x: Range, y: Range, z: Range, material: str = "PEC", component: Name = "component1") -> str:
    """Create a brick, or a flat sheet when one range has equal limits."""
    return await shape("Brick", name, component, material,
                       *((f"{axis}range", *span(*pair, axis)) for axis, pair in zip("XYZ", (x, y, z))))


@mcp.tool(annotations=WRITE)
async def cst_cylinder(name: Name, radius: Value, limits: Range, axis: Axis = "z", center: Point = [0, 0, 0],
                       inner_radius: Value = 0, material: str = "PEC", component: Name = "component1") -> str:
    """Create a cylinder or tube. limits is its [min, max] along the axis, where center is ignored."""
    return await shape("Cylinder", name, component, material, ("OuterRadius", expression(radius)),
                       ("InnerRadius", expression(inner_radius)), *axial(axis, center, limits))


@mcp.tool(annotations=WRITE)
async def cst_cone(name: Name, bottom_radius: Value, top_radius: Value, limits: Range, axis: Axis = "z",
                   center: Point = [0, 0, 0], material: str = "PEC", component: Name = "component1") -> str:
    """Create a cone. limits is its [bottom, top] along the axis, where center is ignored."""
    return await shape("Cone", name, component, material, ("BottomRadius", expression(bottom_radius)),
                       ("TopRadius", expression(top_radius)), *axial(axis, center, limits))


@mcp.tool(annotations=WRITE)
async def cst_sphere(name: Name, radius: Value, center: Point = [0, 0, 0], material: str = "PEC",
                     component: Name = "component1") -> str:
    """Create a sphere."""
    return await shape("Sphere", name, component, material, ("Axis", "z"), ("CenterRadius", expression(radius)),
                       ("TopRadius", 0), ("BottomRadius", 0), ("Center", *map(expression, center)), ("Segments", 0))


@mcp.tool(annotations=WRITE)
async def cst_torus(name: Name, outer_radius: Value, inner_radius: Value, axis: Axis = "z",
                    center: Point = [0, 0, 0], material: str = "PEC", component: Name = "component1") -> str:
    """Create a torus. The radii are those of CST's torus dialog."""
    return await shape("Torus", name, component, material, ("Axis", axis), ("OuterRadius", expression(outer_radius)),
                       ("InnerRadius", expression(inner_radius)),
                       *((f"{a}center", expression(c)) for a, c in zip("XYZ", center)), ("Segments", 0))


@mcp.tool(annotations=WRITE)
async def cst_polygon(name: Name, points: Annotated[list[Annotated[list[Value], Field(min_length=2, max_length=2)]], Field(min_length=3, max_length=500)],
                      height: Value, plane: Literal["xy", "yz", "zx"] = "xy", origin: Point = [0, 0, 0],
                      material: str = "PEC", component: Name = "component1") -> str:
    """Extrude a closed polygon, e.g. a bow-tie or a tapered feed.

    points are [u, v] corners in the plane, relative to origin. height goes along the third axis:
    +z for xy, +x for yz, +y for zx.
    """
    u, v = dict(xy=((1, 0, 0), (0, 1, 0)), yz=((0, 1, 0), (0, 0, 1)), zx=((0, 0, 1), (1, 0, 0)))[plane]
    first, *rest = ([expression(c) for c in point] for point in points)
    return await shape("Extrude", name, component, material, ("Mode", "Pointlist"), ("Height", expression(height)),
                       ("Twist", 0), ("Taper", 0), ("Origin", *map(expression, origin)), ("Uvector", *u), ("Vvector", *v),
                       ("Point", *first), *(("LineTo", *point) for point in [*rest, first]))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_boolean(operation: Literal["add", "subtract", "intersect", "insert"], target: Solid, tool: Solid) -> str:
    """Combine two solids. The result keeps the target's name. The tool solid is consumed, except by insert."""
    if text(target) == text(tool):
        raise InvalidInput("target and tool must be different solids.")
    return await edit_solids(f"boolean {operation}: {target}, {tool}",
                             call(f"Solid.{operation.capitalize()}", target, tool), target, tool)


@mcp.tool(annotations=WRITE)
async def cst_transform(solid: Solid, operation: Literal["translate", "rotate", "scale", "mirror"], vector: Point,
                        center: Point = [0, 0, 0], copy: bool = False,
                        repetitions: Annotated[int, Field(ge=1, le=1000)] = 1) -> str:
    """Move, rotate, scale or mirror a solid. With copy=true and repetitions it makes arrays.

    vector is the shift for translate, the angles about x, y, z in degrees for rotate, the factors
    for scale, and the normal of the mirror plane for mirror. center is not used by translate.
    """
    method = dict(translate="Vector", rotate="Angle", scale="ScaleFactor", mirror="PlaneNormal")[operation]
    steps = [("Reset",), ("Name", text(solid)), (method, *map(expression, vector))]
    if operation != "translate":
        steps += [("Origin", "Free"), ("Center", *map(expression, center))]
    steps += [("MultipleObjects", copy), ("GroupObjects", False), ("Repetitions", repetitions),
              ("MultipleSelection", False), ("Transform", "Shape", operation.capitalize())]
    return await edit_solids(f"transform: {operation} {solid}", block("Transform", *steps), solid)


@mcp.tool(annotations=READ)
async def cst_solids() -> list[dict[str, str]]:
    """List the solids with their materials."""
    def read() -> list[dict[str, str]]:
        solids = invoke(session.project, "Solid")
        names = [invoke(solids, "GetNameOfShapeFromIndex", i) for i in range(invoke(solids, "GetNumberOfShapes"))]
        return [dict(solid=name, material=invoke(solids, "GetMaterialNameForShape", name)) for name in names]
    return await session.run("list solids", read)


@mcp.tool(annotations=WRITE)
async def cst_change_material(solid: Solid, material: str) -> str:
    """Assign another existing material to a solid."""
    macro = call("Solid.ChangeMaterial", text(solid), text(material))
    macro.materials = frozenset([material])
    return await edit_solids(f"change material: {solid} to {material}", macro, solid)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_delete_solid(solid: Solid) -> str:
    """Delete a solid."""
    return await edit_solids(f"delete shape: {solid}", call("Solid.Delete", text(solid)), solid)


@mcp.tool(annotations=WRITE)
async def cst_import_step(path: AbsolutePath) -> str:
    """Import solids from a STEP file, scaled to the project unit."""
    file = local_path(path, ".step", ".stp", existing=True)
    return await build(f"import step: {file.name}", block(
        "STEP", ("Reset",), ("FileName", file), ("Version", "11.0"), ("ScaleToUnit", True), ("Read",)))


# --- ports, lumped elements, monitors ---------------------------------------------------------

PortNumber = Annotated[int, Field(ge=1, le=10000)]


@mcp.tool(annotations=WRITE)
async def cst_waveguide_port(number: PortNumber, side: Literal["xmin", "xmax", "ymin", "ymax", "zmin", "zmax"],
                             x: Range, y: Range, z: Range, modes: Annotated[int, Field(ge=1, le=100)] = 1,
                             reference_plane: Value = 0) -> str:
    """Create a waveguide port, e.g. for a microstrip feed or a horn.

    The port is a rectangle, so the range along its normal has equal limits. side is the side of the
    model that the port is on. For a microstrip line, make it about 6 to 10 line widths wide and
    6 substrate heights high, down to the ground plane.
    """
    return await build(f"define port: {number}", block(
        "Port", ("Reset",), ("PortNumber", number), ("NumberOfModes", modes), ("AdjustPolarization", False),
        ("ReferencePlaneDistance", expression(reference_plane)), ("Coordinates", "Free"), ("Orientation", side),
        ("PortOnBound", False), ("ClipPickedPortToBound", False),
        *((f"{axis}range", *span(*pair, axis)) for axis, pair in zip("XYZ", (x, y, z))),
        *((f"{axis}rangeAdd", 0, 0) for axis in "XYZ"), ("SingleEnded", False), ("Create",)))


@mcp.tool(annotations=WRITE)
async def cst_discrete_port(number: PortNumber, start: Point, end: Point, impedance: Value = 50) -> str:
    """Create a discrete S-parameter port between two points, e.g. from ground to patch."""
    return await build(f"define discrete port: {number}", block(
        "DiscretePort", ("Reset",), ("PortNumber", number), ("Type", "SParameter"), ("Impedance", expression(impedance)),
        ("SetP1", False, *map(expression, start)), ("SetP2", False, *map(expression, end)),
        ("InvertDirection", False), ("LocalCoordinates", False), ("Monitor", True), ("Radius", 0), ("Create",)))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_delete_port(number: PortNumber) -> str:
    """Delete a port."""
    return await build(f"delete port: {number}", call("Port.Delete", number))


@mcp.tool(annotations=WRITE)
async def cst_lumped_element(name: Name, start: Point, end: Point, r: Value = 0, l: Value = 0, c: Value = 0,
                             circuit: Literal["serial", "parallel"] = "serial") -> str:
    """Create a lumped RLC element between two points. Values are in ohm, henry and farad."""
    return await build(f"define lumped element: {name}", block(
        "LumpedElement", ("Reset",), ("SetName", identifier(name)), ("SetType", "RLC" + circuit.capitalize()),
        ("SetR", expression(r)), ("SetL", expression(l)), ("SetC", expression(c)),
        ("SetP1", False, *map(expression, start)), ("SetP2", False, *map(expression, end)),
        ("SetInvert", False), ("SetMonitor", True), ("SetRadius", 0), ("Create",)))


@mcp.tool(annotations=WRITE)
async def cst_monitor(field: Literal["farfield", "efield", "hfield", "current", "powerflow"], frequency: Value,
                      stop: Annotated[float | None, Field(description="Last frequency of a range that starts at frequency")] = None,
                      samples: Annotated[int | None, Field(ge=2, le=100, description="Monitors in the range, evenly spaced")] = None) -> str:
    """Record a field at one frequency, or at several with stop and samples, during the next solver run.

    Needed for cst_farfield. Each field monitor in a range takes disk space: use only as many as needed.
    """
    label = dict(farfield="farfield", efield="e-field", hfield="h-field",
                 current="surface current", powerflow="power")[field]
    volume = [] if field == "farfield" else [("Dimension", "Volume")]
    frequencies, caption = [frequency], ""
    if stop is not None or samples is not None:
        if stop is None or samples is None or isinstance(frequency, str) or stop <= frequency:
            raise InvalidInput("A range needs frequency and stop as numbers, stop above frequency, and samples.")
        # six digits, like the names that CST gives
        frequencies = [float(f"{frequency + i * (stop - frequency) / (samples - 1):g}") for i in range(samples)]
        if len(set(frequencies)) < samples:
            raise InvalidInput("The frequencies are too close together. Use fewer samples.")
        caption = f"define monitors: {label} (f={frequency:g} to {stop:g}, {samples})"

    def monitor(value: float | str) -> tuple[str, Macro]:
        formula = expression(value)
        name = f"{label} (f={float(formula):g})" if isinstance(value, (int, float)) else f"{label} (f={formula})"
        return name, block("Monitor", ("Reset",), ("Name", name), *volume, ("Domain", "Frequency"),
                           ("FieldType", field.capitalize()), ("Frequency", formula), ("Create",))
    names, macros = zip(*map(monitor, frequencies))
    return await build(caption or f"define monitor: {names[0]}", join(*macros))


# --- solver -----------------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_excitation(ports: Annotated[list[PortNumber], Field(max_length=100, description="Default: all ports")] = [],
                         modes: Annotated[list[Annotated[int, Field(ge=1, le=100)]], Field(
                             min_length=1, max_length=100, description="Modes of each of these ports. Needs ports")] = [1]) -> str:
    """Choose the ports that the time and frequency domain solvers excite, one after the other.

    Fewer ports save time, but S-parameters exist only for the excited ones: with ports=[1] there are S1,1 and S2,1,
    but not S1,2 and S2,2. Without ports, all ports and modes are excited. Replaces a plane wave as the source.
    """
    if not ports:
        if modes != [1]:
            raise InvalidInput("modes needs ports.")
        return await build("define excitation: all ports", join(
            call("Solver.StimulationPort", "All"), call("Solver.StimulationMode", "All"),
            call("FDSolver.Stimulation", "All", "All")))
    ports, modes = sorted(set(ports)), sorted(set(modes))

    def check() -> None:  # the frequency domain solver excites all ports without a word if one does not exist
        port = invoke(session.project, "Port")
        found = [int(invoke(port, "GetNextPortNumber")) for _ in range(int(invoke(port, "StartPortNumberIteration")))]
        if missing := [number for number in ports if number not in found]:
            raise CSTError(f"There is no port {missing[0]}. Ports: {', '.join(map(str, sorted(found))) or 'none'}.")
    await session.run("read ports", check)
    return await build(f"define excitation: ports {', '.join(map(str, ports))}", join(
        call("Solver.StimulationPort", "Selected"), call("Solver.ResetExcitationModes"),
        *(call("Solver.ExcitationPortMode", port, mode, 1, 0, "default", True) for port in ports for mode in modes),
        call("FDSolver.ResetExcitationList"),
        *(call("FDSolver.AddToExcitationList", port, ";".join(map(str, modes))) for port in ports),
        call("FDSolver.Stimulation", "List", "List")))


@mcp.tool(annotations=WRITE)
async def cst_adaptive_mesh(enabled: bool = True,
                            max_delta_s: Annotated[float, Field(gt=0, lt=1, description="Done when no S-parameter changes more than this between two passes")] = 0.02,
                            min_passes: Annotated[int, Field(ge=1, le=20)] = 2,
                            max_passes: Annotated[int, Field(ge=1, le=20)] = 6) -> str:
    """Let the time and frequency domain solvers refine the mesh until the S-parameters no longer change.

    One cst_solve then solves up to max_passes times, each time with more mesh cells, so it takes much longer.
    Start with a coarse cst_mesh. The steps are in the results under '1D Results\\Adaptive Meshing'.
    """
    if min_passes > max_passes:
        raise InvalidInput("min_passes must not be above max_passes.")
    switches = call("Solver.MeshAdaption", enabled), call("FDSolver.MeshAdaptionTet", enabled)
    if not enabled:
        return await build("define mesh adaption: off", join(*switches))
    limits = ("MinPasses", min_passes), ("MaxPasses", max_passes), ("MaxDeltaS", max_delta_s)
    return await build("define mesh adaption: on", join(*switches, *(
        block("MeshAdaption3D", ("SetType", kind), *limits) for kind in ("Time", "HighFrequencyTet"))))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_solve() -> dict[str, Any]:
    """Start the selected solver and return at once. Follow it with cst_job.

    Uses a license, can take hours and replaces existing results: ask the user first.
    """
    def solve() -> dict[str, Any]:
        invoke(session.project, "RunSolver")
        found = "1D Results\\S-Parameters"
        exists = invoke_bool(session.tree, "DoesTreeItemExist", found)
        return dict(s_parameters=results.children(session, found) if exists else [])
    session.require_project()
    return await session.start("solver run", solve)


@mcp.tool(annotations=READ)
async def cst_job(wait_seconds: Annotated[int, Field(ge=0, le=50)] = 0) -> dict[str, Any]:
    """Show the solver run, the sweep or a call that has not finished. Can wait for its end.

    cst_stop ends a run early.
    """
    job = session.job  # another one may have replaced it when the wait ends
    if session.busy and wait_seconds:
        await asyncio.wait([asyncio.wrap_future(job.future)], timeout=wait_seconds)
    return session.job_status(job)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_stop() -> dict[str, Any]:
    """Stop the solver run, sweep or optimization. The run loses what it has not finished.

    Of the cst_pcb tools it only ends the waiting: the user has to stop the solver in the CST window.

    Uses CST's own Python library, because CST accepts no other COM commands while it solves.
    """
    return await session.stop()


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_sweep(parameters: Annotated[dict[Name, Annotated[list[float], Field(min_length=1, max_length=100)]], Field(
                        min_length=1, max_length=10, description="Values per parameter, e.g. {'L': [28, 29], 'W': [36, 38]}")],
                    result: str = "1D Results\\S-Parameters\\S1,1", threshold_db: float = -10) -> dict[str, Any]:
    """Solve once per combination of parameter values and compare an S-parameter. Returns at once: follow it with cst_job.

    Afterwards the parameters have their old values again. Two parameters with 3 and 4 values are 12 simulations, and
    100 is the limit: ask the user first.
    """
    for parameter in parameters:
        identifier(parameter)
    text(result)
    formulas = [[expression(value) for value in values] for values in parameters.values()]
    count = math.prod(map(len, formulas))
    if count > 100:
        raise InvalidInput(f"These are {count} combinations. Use at most 100.")

    def sweep() -> dict[str, Any]:
        p = session.project
        for parameter in parameters:
            if not invoke_bool(p, "DoesParameterExist", parameter):
                raise CSTError(f"There is no parameter {parameter}.")
        original = {parameter: invoke(p, "RestoreParameterExpression", parameter) for parameter in parameters}

        def store(values: dict[str, str]) -> None:
            for parameter, value in values.items():
                invoke(p, "StoreParameter", parameter, value)
            invoke(p, "Rebuild")
        rows = []
        try:
            for number, combination in enumerate(itertools.product(*formulas), 1):
                if session.stopping:
                    break
                values = dict(zip(parameters, map(str, combination)))
                session.progress = f"{number} of {count}: " + ", ".join(f"{name} = {value}" for name, value in values.items())
                row: dict[str, Any] = dict(values={name: float(value) for name, value in values.items()})
                session.mark()
                try:
                    store(values)
                    invoke(p, "RunSolver")
                    found = results.s_parameter(session, result, threshold_db, results.CURRENT_RUN)
                    row |= dict(minimum=found["minimum"], bands_below_threshold=found["bands_below_threshold"])
                except (CSTError, pywintypes.com_error) as error:  # this combination failed, the next may work
                    row["error"] = session.explained(error)
                rows.append(row)
        finally:
            found = dict(result=result, threshold_db=threshold_db, rows=rows, stopped=session.stopping, restored=original)
            try:
                store(original)
            except (CSTError, pywintypes.com_error) as error:  # the rows may be the result of hours
                old = ", ".join(f"{name} should be {value}" for name, value in original.items())
                found |= dict(restored=None, restore_error=f"{old} again. {explain(error)}")
        return found
    session.require_project()
    return await session.start(f"sweep of {', '.join(parameters)}", sweep)


# --- results ----------------------------------------------------------------------------------

Quantity = Literal["directivity", "gain", "realized gain", "rcs"]
Points = Annotated[int, Field(ge=2, le=5000, description="Longer curves are thinned to this many points")]


@mcp.tool(annotations=READ)
async def cst_result_tree(path: str = "1D Results", depth: Annotated[int, Field(ge=1, le=5)] = 2) -> dict[str, Any]:
    """List items of the navigation tree, e.g. under '1D Results' or 'Farfields'."""
    return await session.run("read result tree", results.tree, session, text(path), depth)


@mcp.tool(annotations=READ)
async def cst_result_1d(item: str, run: Annotated[str, Field(description="Run ID. Default: the current result")] = "",
                        max_points: Points = 201) -> dict[str, Any]:
    """Read any curve as numbers, e.g. '1D Results\\Balance\\Balance [1]'. Complex curves have yre and yim."""
    return results.thin(await session.run("read curve", results.curve, session, text(item), run), max_points)


@mcp.tool(annotations=READ)
async def cst_s_parameters(item: str = "1D Results\\S-Parameters\\S1,1", threshold_db: float = -10,
                           max_points: Points = 101) -> dict[str, Any]:
    """Read an S-parameter in dB, with its minimum and the bands below the threshold (bandwidth)."""
    found = await session.run("read S-parameter", results.s_parameter, session, text(item), threshold_db)
    return results.thin({k: v for k, v in found.items() if k not in ("yre", "yim", "y_label")}, max_points)


@mcp.tool(annotations=READ)
async def cst_farfield(item: Annotated[str, Field(description="e.g. 'Farfields\\farfield (f=2.4) [1]'")],
                       quantity: Quantity = "directivity") -> dict[str, Any]:
    """Read the maximum of a far field and its efficiencies. Needs a far field monitor before the solver run.

    quantity 'rcs' is the radar cross section after a run with cst_plane_wave: the maximum in dB, total_rcs in the unit of the plot.
    """
    def read() -> dict[str, Any]:
        session.select(item)
        plot = invoke(session.project, "FarfieldPlot")
        invoke(plot, "Plottype", "3d")
        invoke(plot, "SetPlotMode", quantity)
        invoke(plot, "SetScaleLinear", False)
        invoke(plot, "Plot")
        found = dict(item=item, quantity=quantity, maximum_db=invoke(plot, "Getmax"))
        if quantity == "rcs":
            return found | dict(total_rcs=invoke(plot, "GetTotalRCS"))
        return found | dict(radiation_efficiency=invoke(plot, "GetRadiationEfficiency"),
                            total_efficiency=invoke(plot, "GetTotalEfficiency"))
    text(item)
    return await session.run("read far field", read)


@mcp.tool(annotations=READ)
async def cst_farfield_cut(item: str, fixed: Literal["phi", "theta"] = "phi",
                           angle: Annotated[float, Field(ge=0, le=360, description="Value of the fixed angle in degrees")] = 0,
                           quantity: Quantity = "directivity",
                           step: Annotated[float, Field(ge=0.5, le=30, description="Degrees, a divisor of 180")] = 5,
                           width_db: Annotated[float, Field(gt=0, le=40, description="Drop that defines the beam width")] = 3) -> dict[str, Any]:
    """Read a far field pattern in one plane: main lobe, beam width, side lobes and the curve in dB.

    With fixed phi, the angles 180 to 360 are the other half of the plane: theta = 360 - angle at phi + 180.
    """
    text(item)
    if fixed == "theta" and angle > 180:
        raise InvalidInput("theta goes from 0 to 180 degrees.")
    if fixed == "theta" and angle in (0, 180):
        raise InvalidInput("theta 0 and 180 are single directions, not planes. Use fixed='phi'.")
    if abs(180 / step - round(180 / step)) > 1e-9:
        raise InvalidInput("step must be a divisor of 180.")
    angles = [i * step for i in range(round(360 / step) + 1)]
    points = ([(a, angle) if a <= 180 else (360 - a, (angle + 180) % 360) for a in angles] if fixed == "phi"
              else [(angle, a) for a in angles])

    def read() -> dict[str, Any]:
        session.select(item)
        plot = invoke(session.project, "FarfieldPlot")
        for method, *values in (("Reset",), ("Plottype", "polar"), ("Vary", "angle1" if fixed == "phi" else "angle2"),
                                (fixed.capitalize(), angle), ("Step", step), ("SetPlotMode", quantity),
                                ("SetScaleLinear", False), ("SetMainLobeThreshold", width_db), ("Plot",)):
            invoke(plot, method, *values)
        found = dict(item=item, quantity=quantity, fixed=f"{fixed} = {angle:g}",
                     **{key: invoke(plot, method) for key, method in dict(
                         main_lobe_direction="GetMainLobeDirection", beam_width="GetAngularWidthXdB",
                         side_lobe_suppression_db="GetSideLobeSuppression", side_lobe_level_db="GetSideLobeLevel").items()})
        for theta, phi in points:
            invoke(plot, "AddListEvaluationPoint", theta, phi, 0, "spherical", "frequency", 0)
        invoke(plot, "CalculateList", "")
        values = list(invoke(plot, "GetList", "Spherical abs"))
        if len(values) != len(angles):
            raise CSTError(f"CST returned {len(values)} far field values for {len(angles)} directions.")
        return found | dict(angles=angles, db=values)
    return await session.run("read far field cut", read)


@mcp.tool(annotations=READ)
async def cst_eigenmodes() -> list[dict[str, float]]:
    """Read the frequency in Hz and the Q factor of every mode the eigenmode solver found."""
    def read() -> list[dict[str, float]]:
        solver = invoke(session.project, "EigenmodeSolver")
        return [dict(mode=n, frequency_hz=invoke(solver, "GetModeFrequencyInHz", n), q=invoke(solver, "GetModeQFactor", n))
                for n in range(1, invoke(solver, "GetNumberOfModesCalculated") + 1)]
    return await session.run("read eigenmodes", read)


@mcp.tool(annotations=READ, structured_output=False)
async def cst_screenshot(item: Annotated[str, Field(description="Tree item to show, e.g. a field or a curve. Default: the model")] = "Components",
                         view: Literal["Perspective", "Front", "Back", "Left", "Right", "Top", "Bottom", "current"] = "Perspective",
                         width: Annotated[int, Field(ge=200, le=2000)] = 1000,
                         height: Annotated[int, Field(ge=200, le=2000)] = 750) -> Image:
    """Take a picture of the model or of a result plot."""
    def shoot() -> bytes:
        session.select(item)
        plot = invoke(session.project, "Plot")
        if view != "current":
            invoke(plot, "RestoreView", view)
            invoke(plot, "ZoomToStructure")
            invoke(plot, "Update")
        with tempfile.TemporaryDirectory(prefix="cst-mcp-") as folder:
            file = Path(folder, "view.png")
            try:
                invoke(plot, "ExportImage", str(file), width, height)
            except (pywintypes.com_error, AttributeError):  # the name in older versions
                invoke(plot, "StoreImage", str(file), width, height)
            return Path(written(file)).read_bytes()
    text(item)
    return Image(data=await session.run("screenshot", shoot), format="png")


@mcp.tool(annotations=WRITE)
async def cst_export_ascii(item: str, path: AbsolutePath) -> str:
    """Write the current view of a result, e.g. a field or far field, to a new .txt file."""
    def export() -> str:
        file = local_path(path, ".txt")
        session.select(item)
        writer = invoke(session.project, "ASCIIExport")
        invoke(writer, "Reset")
        invoke(writer, "FileName", str(file))
        invoke(writer, "Execute")
        return written(file)
    text(item)
    return await session.run("export ASCII", export)


@mcp.tool(annotations=WRITE)
async def cst_export_touchstone(path: Annotated[str, Field(description="New file, e.g. C:\\work\\patch.s1p for one port")],
                                impedance: Annotated[float | None, Field(gt=0, description="Renormalize to this impedance in ohm")] = None,
                                samples: Annotated[int, Field(ge=2, le=100001)] = 1001) -> str:
    """Write all S-parameters to a new Touchstone file."""
    suffix = Path(path).suffix.lower()
    if not re.fullmatch(r"\.s\d+p", suffix):
        raise InvalidInput("The file must end in .s1p, .s2p and so on, to match the number of ports.")

    def existing(file: Path) -> list[Path]:
        # CST chooses the extension from the number of ports, so every one of them counts.
        return [f for f in file.parent.iterdir() if f.stem.lower() == file.stem.lower()
                and re.fullmatch(r"\.s\d+p", f.suffix.lower())]

    def export() -> str:
        file = local_path(path, suffix)
        if found := existing(file):
            raise InvalidInput(f"{found[0]} already exists. Choose a new name.")
        writer = invoke(session.project, "TOUCHSTONE")
        invoke(writer, "Reset")
        invoke(writer, "FileName", str(file.with_suffix("")))  # CST adds the extension
        if impedance is not None:
            invoke(writer, "Impedance", impedance)
        invoke(writer, "Renormalize", impedance is not None)
        invoke(writer, "FrequencyRange", "Full")
        invoke(writer, "SetNSamples", samples)
        invoke(writer, "Write")
        return written(next(iter(existing(file)), file))
    return await session.run("export Touchstone", export)


# --- free macros: off unless the user turns them on --------------------------------------------


async def cst_run_vba(caption: str, code: Annotated[str, Field(min_length=1, max_length=100_000)]) -> str:
    """Add any VBA code to the model history and run it. For features that have no tool of their own.

    VBA can also reach files and programs on this computer: show the code to the user first.
    """
    return await build(text(caption), Macro(code))


if os.environ.get("CST_MCP_ALLOW_VBA") == "1":
    mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=True))(cst_run_vba)


from . import cable, circuit, curves, fields, optimizer, pcb, physics, waves  # noqa: E402,F401  importing them registers their tools


@mcp.prompt()
def design_patch_antenna(frequency_ghz: str, epsilon_r: str, height_mm: str) -> str:
    """Design, simulate and tune a rectangular microstrip patch antenna."""
    return f"""Design a rectangular microstrip patch antenna for {frequency_ghz} GHz on a substrate with
relative permittivity {epsilon_r} and a thickness of {height_mm} mm.

1. Calculate W, effective permittivity, the length extension and L with the transmission line model. Show the numbers.
2. Create a project with mm and GHz. Store every dimension as a parameter and build ground, substrate, patch and feed from them.
3. Set the frequency range around the target, expanded open boundaries, a 50 ohm port and a far field monitor.
4. Show me a screenshot and the mesh size. Ask before you start the solver.
5. Report the S1,1 minimum, the -10 dB bandwidth, the realized gain and the efficiency.
6. If the resonance is off target, correct L, solve again and compare."""


def main() -> None:
    mcp.run(transport="stdio")
