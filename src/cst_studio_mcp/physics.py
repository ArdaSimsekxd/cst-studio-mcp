"""Sources and loads for the static, thermal, mechanical and particle solvers."""
from typing import Annotated, Literal

from pydantic import Field

from .core import WRITE, AbsolutePath, Name, Number, Point, Position, Solid, Value, build, local_path, mcp, on_face, session
from .curves import CurveItem
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, block, call, expression, identifier, join, text

FacePoint = Annotated[Position, Field(description="A point [x, y, z] on the face, in global coordinates")]
Kelvin = Annotated[Value, Field(description="Kelvin")]
Wall = Literal["isothermal", "adiabatic", "open"]
PARTICLES = {"electron": (-1.602177e-19, 9.10939e-31), "proton": (1.602177e-19, 1.672622e-27)}  # coulomb, kilogram


# --- static fields ----------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_potential(name: Name, solid: Solid, face: FacePoint, volts: Value = 0,
                        floating: bool = False) -> str:
    """Set the electric potential of a metal (PEC) solid, for the electrostatic, current and particle solvers."""
    return await on_face(f"define potential: {identifier(name)}", solid, face, "Potential", ("Name", name),
                         ("Value", expression(volts)), ("Type", "Floating" if floating else "Fixed"))


@mcp.tool(annotations=WRITE)
async def cst_magnet(name: Name, solid: Solid, face: FacePoint, remanence: Annotated[Value, Field(description="Tesla")],
                     direction: Point = [0, 0, 1]) -> str:
    """Make a solid a permanent magnet with constant magnetization, for the magnetostatic solver."""
    return await on_face(f"define magnet: {identifier(name)}", solid, face, "Magnet", ("Name", name),
                         ("SetMagnetType", "Constant"), ("Remanence", expression(remanence)),
                         ("MagDir", *map(expression, direction)), ("InverseDir", False), ("Transformable", True),
                         add="Face")


@mcp.tool(annotations=WRITE)
async def cst_coil(name: Name, profile: CurveItem, path: CurveItem, current: Annotated[Value, Field(description="Ampere. For the low frequency solver the peak value")],
                   turns: Annotated[int, Field(ge=1)] = 1, inverted: bool = False) -> str:
    """Define a stranded coil that carries a current, for the magnetostatic and low frequency solvers.

    profile is the closed cross-section, path the closed way around the core. Both are curves.
    """
    return await build(f"define coil: {identifier(name)}", block(
        "Coil", ("Reset",), ("Name", name), ("Type", "Coil"), ("OperationMode", "Current"),
        ("ConductorModel", "Stranded"), ("ToolType", "CurveCurve"), ("ProfileName", text(profile)),
        ("PathName", text(path)), ("Value", expression(current)), ("Phase", 0), ("NTurns", turns),
        ("CurrentDirection", "Inverted" if inverted else "Regular"), ("ProjectProfileToPathAdvanced", True),
        ("Create",)))


# --- heat -------------------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_heat_source(name: Name, solid: Solid, face: FacePoint, watts: Value, volume: bool = False) -> str:
    """Let a solid produce heat. volume=true spreads it over the solid, else the solid must be a perfect heat
    conductor (PEC, or a material of thermal type PTC)."""
    return await on_face(f"define heat source: {identifier(name)}", solid, face, "HeatSource", ("Name", name),
                         ("Value", expression(watts)), ("ValueType", "Integral"), ("Type", "Volume" if volume else "PTC"),
                         add="Face")


@mcp.tool(annotations=WRITE)
async def cst_temperature_source(name: Name, solid: Solid, face: FacePoint, temperature: Kelvin,
                                 kind: Literal["Fixed", "Floating", "Initial"] = "Fixed") -> str:
    """Hold a solid at a temperature, e.g. a heat sink."""
    return await on_face(f"define temperature: {identifier(name)}", solid, face, "TemperatureSource", ("Name", name),
                         ("Value", expression(temperature)), ("Type", kind))


@mcp.tool(annotations=WRITE)
async def cst_thermal_surface(name: Name, solid: Solid, face: FacePoint, emissivity: Value = 0,
                              heat_transfer: Annotated[Value, Field(description="Convection in W/(m^2 K). Still air: about 5 to 10")] = 0) -> str:
    """Let a face lose heat to the surroundings by radiation and convection."""
    return await on_face(f"define thermal surface: {identifier(name)}", solid, face, "ThermalSurfaceProperty",
                         ("Name", name), ("UseEmissivityValue", True), ("Emissivity", expression(emissivity)),
                         ("ConvectiveHeatTransferCoefficient", expression(heat_transfer), "W/m^2/K"),
                         ("ReferenceTemperatureType", "Ambient"))


@mcp.tool(annotations=WRITE)
async def cst_thermal_boundary(xmin: Wall = "open", xmax: Wall = "open", ymin: Wall = "open",
                               ymax: Wall = "open", zmin: Wall = "open", zmax: Wall = "open",
                               ambient: Kelvin = 293.15) -> str:
    """Set the boundaries and the surrounding temperature for the thermal solvers."""
    return await build("define thermal boundaries", join(
        block("Boundary", ("XminThermal", xmin), ("XmaxThermal", xmax), ("YminThermal", ymin), ("YmaxThermal", ymax),
              ("ZminThermal", zmin), ("ZmaxThermal", zmax)),
        call("ThermalSolver.AmbientTemperature", expression(ambient)),
        call("ThermalTDSolver.AmbientTemperature", expression(ambient))))


@mcp.tool(annotations=WRITE)
async def cst_export_losses() -> str:
    """Calculate the losses of the solved electromagnetic project that is open, for cst_thermal_losses in another project.

    Needs efield and hfield monitors. Ideal metal counts as copper. Save the project afterwards with cst_save.
    """
    def export() -> int:
        losses = invoke(session.project, "ThermalSourceParameter")
        invoke(losses, "ResetGlobalSurfaceLossSettings")
        invoke(losses, "SurfaceLossDefaultConductivity", 5.8e7)
        invoke(losses, "CreateAllThermalDistributions")
        count = invoke(losses, "GetNumberOfCreatedThermalDistributions")
        if not count:
            raise CSTError("CST found no losses. Add efield and hfield monitors, and solve the project first.")
        return count
    return f"Calculated {await session.run('export losses', export)} loss distributions"


@mcp.tool(annotations=WRITE)
async def cst_thermal_losses(path: AbsolutePath, frequency: float,
                             setup: Annotated[str, Field(description="Name of the run in that project")] = "Time Domain: S-Parameter [1,1]",
                             factor: Annotated[Value, Field(description="Multiplies the losses. CST's fields belong to 0.5 W average input power")] = 1) -> str:
    """Heat the model with the losses of a solved electromagnetic project.

    That project needs the same geometry and field monitors at the frequency. Call cst_export_losses in it first.
    """
    file = local_path(path, ".cst", existing=True)
    return await build("define thermal losses", block(
        "ThermalSourceParameter", ("ResetLossFieldSettings",), ("LossDistDefActive", True),
        ("ExternalProjectPath", file), ("ExternalProjectUseCopy", False), ("ExternalProjectUseRelativePath", False),
        ("SourceSetup", text(setup)), ("FrequencyParameter", expression(frequency)), ("UseElVolumeLosses", True),
        ("UseMagVolumeLosses", True), ("UseSurfaceLosses", True), ("Factor", expression(factor)), ("AddSource",)))


# --- mechanics --------------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_mechanical_load(name: Name, solid: Solid, face: FacePoint, kind: Literal["displacement", "traction"],
                              vector: Point = [0, 0, 0],
                              axes: Annotated[str, Field(pattern="^x?y?z?$", min_length=1, description="Axes that are set, e.g. 'xyz' or 'z'. The others stay free")] = "xyz") -> str:
    """Fix or move a face (displacement), or pull on it with a force per area (traction), for the mechanics solver.

    A displacement of [0, 0, 0] clamps the face. Every model needs at least one displacement.
    """
    return await on_face(f"define {kind}: {identifier(name)}", solid, face, kind.capitalize(), ("Name", name),
                         ("Value", *map(expression, vector)), ("UseValue", *(axis in axes for axis in "xyz")))


# --- particles --------------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_particle_source(name: Name, energy_ev: Value, current: Annotated[Value, Field(description="Ampere")],
                              particle: Literal["electron", "proton"] = "electron", position: Point = [0, 0, 0],
                              direction: Point = [0, 0, 1],
                              radius: Annotated[Value, Field(description="0 for a single point")] = 0,
                              circles: Annotated[int, Field(ge=1, le=100, description="Circles of emission points")] = 5) -> str:
    """Emit a constant current of particles from a point or a disk, for the tracking and particle in cell solvers."""
    where = ([("SourceType", "SinglePoint"), ("UsePick", False), ("StartPoint", *map(expression, position)),
              ("StartNormal", *map(expression, direction))] if radius == 0 else
             [("SourceType", "Circle"), ("UsePickCircle", False), ("CircleCenterPoint", *map(expression, position)),
              ("CircleNormal", *map(expression, direction)), ("CircleRadius", expression(radius)),
              ("CircleRadiusInner", 0), ("CircleRadiusLines", circles), ("RadialFunction", "Constant")])
    energy, ampere = expression(energy_ev), expression(current)
    charge, mass = PARTICLES[particle]
    return await build(f"define particle source: {identifier(name)}", block(
        "ParticleSource", ("Reset",), ("Name", name), ("ParticleType", particle.capitalize()),
        ("Charge", charge), ("Mass", mass), *where,
        ("PECSurface", False), ("TrkEmissionModel", "Fixed"),
        ("TrkKinetic", "Energy", "Uniform", energy, 0, 0, 300, 100), ("TrkFixed", ampere, False),
        ("PICEmissionModel", "DC"), ("PICCurrentDC", ampere), ("PICEnergyDC", energy, "Energy"), ("Create",)))


@mcp.tool(annotations=WRITE)
async def cst_particle_settings(electrostatic: bool = True, magnetostatic: bool = False, gun_iteration: bool = False,
                                simulation_time: Annotated[Value | None, Field(description="Particle in cell only, in the project's time unit")] = None) -> str:
    """Choose the static fields that move the particles.

    gun_iteration repeats the tracking until the field of the particles themselves is included.
    """
    fields = [("E-Static", electrostatic), ("M-Static", magnetostatic)]
    if gun_iteration and not electrostatic:
        raise InvalidInput("gun_iteration needs the electrostatic field.")
    pic = [("ConsiderEStaticField", electrostatic), ("ConsiderMStaticField", magnetostatic)]
    if simulation_time is not None:
        pic.append(("SimulationTime", expression(simulation_time)))
    return await build("define particle solver", join(
        block("TrackingSolver", ("Reset",), ("SetGunIteration", gun_iteration), ("AddTrackingSource", "All sources", ""),
              *(("AddStaticsField", field, 1, True) for field, used in fields if used)),
        block("PICSolver", *pic)))


@mcp.tool(annotations=WRITE)
async def cst_particle_beam(name: Name, sigma: Annotated[Value, Field(description="Bunch length: standard deviation of the Gaussian, in project units")],
                            charge: Annotated[Value, Field(description="Coulomb, e.g. 1e-9")] = 1e-9,
                            point: Annotated[Point, Field(description="[x, y, z] on the beam axis")] = [0, 0, 0],
                            direction: Literal["x", "y", "z", "-x", "-y", "-z"] = "z",
                            beta: Annotated[float, Field(gt=0, le=1, description="Velocity relative to light")] = 1,
                            wake_shift: Annotated[Point, Field(description="Moves the axis of the wake potential away from the beam")] = [0, 0, 0],
                            indirect: Annotated[bool, Field(description="The more accurate integration, where CST can use it")] = True,
                            lines_per_sigma: Annotated[float | None, Field(gt=0, allow_inf_nan=False, description="Finer mesh along the beam")] = None) -> str:
    """Send a charged bunch through the model, for the wakefield solver. Choose that with cst_solver_settings.

    The wake potentials appear under 1D Results. cst_wake_impedance turns them into an impedance.
    """
    if isinstance(sigma, (int, float)) and sigma <= 0:
        raise InvalidInput("sigma must be positive.")
    sign = -1 if direction.startswith("-") else 1
    return await build(f"define particle beam: {identifier(name)}", block(
        "ParticleBeam", ("Reset",), ("Name", name), ("IsBunchGaussian", True), ("Length", expression(sigma)), ("Beta", beta),
        ("Charge", expression(charge)), ("ConsiderForMeshRefinement", True),
        *([("LinesPerSigma", True, lines_per_sigma)] if lines_per_sigma is not None else []),
        ("BeamPoint", False, *map(expression, point)), ("BeamDir", *(sign * (axis == direction[-1]) for axis in "xyz")),
        ("IndirectWakeIntegration", indirect), ("WakeIntegrationShift", *map(expression, wake_shift)), ("Create",)))


@mcp.tool(annotations=WRITE)
async def cst_wake_impedance(name: Name, beam: Annotated[str, Field(description="Name of the particle beam")],
                             minimum: Annotated[Number, Field(ge=0, description="Hz")], maximum: Annotated[Number, Field(gt=0, description="Hz")],
                             samples: Annotated[int, Field(ge=2, le=100000)] = 1000,
                             rolloff: Annotated[float | None, Field(ge=0, le=1, description="Smooths the spectrum with a cos2 filter. Default: no filter")] = None) -> str:
    """Calculate the wake impedance from a finished wakefield run. Find the result with cst_result_tree."""
    if minimum >= maximum:
        raise InvalidInput("minimum must be below maximum.")
    identifier(name)
    text(beam)

    def calculate() -> str:
        if not invoke_bool(session.tree, "DoesTreeItemExist", "1D Results"):
            raise CSTError("There are no results yet. Run the wakefield solver first.")
        processor = invoke(session.project, "WakefieldPostprocessor")
        for method, *values in [
                ("Reset",), ("ResultName", name), ("ParticleBeam", beam), ("UseFFT", False), ("Fmin", minimum),
                ("Fmax", maximum), ("FrequencySteps", samples), ("Filter", "None" if rolloff is None else "Cos2"),
                *([("FilterParameter", 1, rolloff)] if rolloff is not None else []), ("Calculate", "ImpedanceSpectrum")]:
            invoke(processor, method, *values)
        return f"Calculated {name}"
    return await session.run("calculate wake impedance", calculate)
