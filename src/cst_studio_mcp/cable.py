"""Cable harnesses: CST Cable Studio. Loads and sources go on the cable block in the schematic."""
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .core import DESTRUCTIVE, READ, WRITE, AbsolutePath, Name, Number, Point, Value, local_path, mcp, session, written
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, Macro, block, call, expression, identifier, join, text

KINDS = {"QuerySingleWires": "CSSingleWire", "QueryTwistedCables": "CSTwistedCable", "QueryRibbonCables": "CSRibbonCable",
         "QueryCoaxialCables": "CSCoaxialCable", "QueryCableGroups": "CSCableGroup"}
LISTS = {"nodes": "QueryNodes", "segments": "QuerySegments", "bundles": "QueryCableBundles", "signals": "QuerySignals",
         "materials": "QueryMaterials"}
DEFAULT_MATERIALS = {"Cu", "PE"}  # CST uses them without a definition
IMPORTS = {".kbl": "KBL", ".nas": "Nastran", ".slh": "SMLB", ".zlh": "SMLB"}

Unit = Literal["mm", "cm", "m", "um", "nm", "in", "ft", "mil"]
Conductor = Annotated[str, Field(description="Cu, or a name from cst_cable_material")]
Insulator = Annotated[str, Field(description="PE, or a name from cst_cable_material")]


class Lay(BaseModel):
    """One cable in the cross-section of a bundle."""
    model_config = ConfigDict(extra="forbid")
    cable: Annotated[str, Field(description="A cable type of the project, from cst_cable_wire or cst_cable_coax")]
    name: Annotated[str, Field(description="Name of this cable in the bundle. Default: the type and a number")] = ""
    x: Value = 0
    y: Value = 0
    rotation: Value = 0


def steps(command: str, *parts: tuple) -> Macro:
    return block("CableStudio", ("Reset",), *parts, ("Execute", command))


def ask(method: str, command: str, param: str, name: str = "") -> Any:
    """Ask Cable Studio something. Like all functions without async here, this runs on the CST thread."""
    studio = invoke(session.project, "CableStudio")
    invoke(studio, "Reset")
    if name:
        invoke(studio, "AddStringArgument", "name", name)
    invoke(studio, "AddStringArgument", "param", param)
    return (invoke_bool if method == "GetBool" else invoke)(studio, method, command)


def exists(query: str, name: str) -> bool:
    return ask("GetBool", query, "item_name_exists", name)


def names(query: str) -> list[str]:
    return list(ask("GetStringArray", query, "item_names") or []) if ask("GetLong", query, "number_of_items") else []


def need(query: str, what: str, *wanted: str) -> None:
    missing = [name for name in dict.fromkeys(wanted) if not exists(query, name)]
    if missing:
        raise CSTError(f"The project has no cable {what} {', '.join(missing)}. Use cst_cables to list them.")


def perform(*parts: tuple, command: str) -> None:
    """Start something that is no part of the model, such as a calculation."""
    studio = invoke(session.project, "CableStudio")
    for method, *values in [("Reset",), *parts, ("Execute", command)]:
        invoke(studio, method, *values)


async def define(caption: str, macro: Macro, materials: tuple[str, ...] = (), nodes: tuple[str, ...] = ()) -> str:
    def work() -> str:
        need("QueryMaterials", "material", *(name for name in materials if name not in DEFAULT_MATERIALS))
        need("QueryNodes", "node", *nodes)
        session.history(caption, macro)
        return f"Done: {caption}"
    return await session.run(caption, work)


def part(name: str) -> str:
    """$ separates the levels in Cable Studio's names."""
    if "$" in name:
        raise InvalidInput(f"{name!r} must not contain $.")
    return text(name)


@mcp.tool(annotations=READ)
async def cst_cables() -> dict[str, Any]:
    """List cable nodes with their positions, segments with their lengths, bundles, signals, cable types and cable materials."""
    def read() -> dict[str, Any]:
        found: dict[str, Any] = {what: names(query) for what, query in LISTS.items()}
        found["nodes"] = {name: list(ask("GetDoubleArray", "QueryNodeProperty", "location", name)) for name in found["nodes"]}
        found["segments"] = {name: ask("GetDouble", "QuerySegmentProperty", "length", name) for name in found["segments"]}
        return found | dict(cable_types={kind.removeprefix("CS"): names(query) for query, kind in KINDS.items()})
    return await session.run("list cables", read)


@mcp.tool(annotations=WRITE)
async def cst_cable_material(name: Name, conductivity: Annotated[float | None, Field(gt=0, allow_inf_nan=False, description="S/m, for a conductor")] = None,
                             epsilon: Annotated[float | None, Field(ge=1, allow_inf_nan=False, description="For an insulator")] = None,
                             tan_d: Annotated[float, Field(ge=0, allow_inf_nan=False, description="Loss angle of an insulator")] = 0) -> str:
    """Define a conductor or an insulator for cables. Cable Studio has its own materials, apart from cst_material."""
    if (conductivity is None) == (epsilon is None):
        raise InvalidInput("Give either conductivity or epsilon.")
    kind, values = (("conductor", {"Conductivity": conductivity}) if epsilon is None else
                    ("dielectric", {"Epsilon": epsilon, "Lossangle_el": tan_d}))
    return await define(f"define cable material: {identifier(name)}", steps(
        "MaterialDefine", ("OutputName", "CSMaterial", "Name", name), ("AddStringArgument", "Material", kind),
        *(("AddUnitArgument", key, value, "(none)") for key, value in values.items())))


@mcp.tool(annotations=WRITE)
async def cst_cable_wire(name: Name, conductor_diameter: Value = 1, insulation: Annotated[Value, Field(description="Thickness")] = 0.5,
                         kind: Literal["single", "twisted", "ribbon"] = "single",
                         wires: Annotated[int, Field(ge=2, le=200, description="Twisted and ribbon only")] = 2,
                         lay: Annotated[Value, Field(description="Twisted only: length of one turn")] = 10,
                         distance: Annotated[Value, Field(description="Ribbon only: between the wires")] = 1,
                         conductor: Conductor = "Cu", insulator: Insulator = "PE", unit: Unit = "mm") -> str:
    """Define a cable type: a round insulated wire, a twisted cable or a ribbon cable. Put it into a bundle with cst_cable_bundle."""
    command, type_, extra = {
        "single": ("SingleWireDefine", "CSSingleWire", []),
        "twisted": ("TwistedCableDefine", "CSTwistedCable", [
            ("AddStringArgument", "Lay_type", "Lay"), ("AddArgument", "Lay_value", expression(lay)), ("AddArgument", "Number", wires)]),
        "ribbon": ("RibbonCableDefine", "CSRibbonCable", [
            ("AddArgument", "Distance", expression(distance)), ("AddArgument", "Number", wires)])}[kind]
    return await define(f"define {kind} cable: {identifier(name)}", steps(
        command, ("AddStringArgument", "LocalUnits", unit), ("OutputName", type_, "Name", name),
        ("AddStringArgument", "conductor$shape", "Circle"), ("AddStringArgument", "conductor$material", text(conductor)),
        ("AddStringArgument", "conductor$circle_definedby", "Diameter"),
        ("AddArgument", "conductor$circle_diameter", expression(conductor_diameter)),
        ("AddStringArgument", "insulator$shape", "Wrap"), ("AddStringArgument", "insulator$material", text(insulator)),
        ("AddArgument", "insulator$wrap_thickness", expression(insulation)), *extra), materials=(conductor, insulator))


@mcp.tool(annotations=WRITE)
async def cst_cable_coax(name: Name, conductor_radius: Value = 0.47, insulation_radius: Value = 1.475,
                         screen: Annotated[Literal["solid", "braid", "simple"], Field(description=(
                             "simple: given by resistance and inductance. braid: a typical braid of CST"))] = "solid",
                         screen_thickness: Value = 0.25, jacket: Annotated[Value, Field(description="Thickness")] = 0.5,
                         resistance: Annotated[Value, Field(description="Simple screen only: ohm/m")] = 0.01,
                         inductance: Annotated[Value, Field(description="Simple screen only: H/m")] = 1e-9,
                         conductor: Conductor = "Cu", insulator: Insulator = "PE", unit: Unit = "mm") -> str:
    """Define a coaxial cable type. Put it into a bundle with cst_cable_bundle."""
    model = {"solid": "SolidModel", "braid": "BraidedModel", "simple": "SimplifiedModel"}[screen]
    return await define(f"define coaxial cable: {identifier(name)}", steps(
        "CoaxialCableDefine", ("AddStringArgument", "LocalUnits", unit), ("OutputName", "CSCoaxialCable", "Name", name),
        ("AddStringArgument", "conductor$material", text(conductor)), ("AddStringArgument", "conductor$circle_definedby", "Radius"),
        ("AddArgument", "conductor$circle_radius", expression(conductor_radius)),
        ("AddStringArgument", "Insulator inside$material", text(insulator)),
        ("AddStringArgument", "Insulator inside$circle_definedby", "Radius"),
        ("AddArgument", "Insulator inside$circle_radius", expression(insulation_radius)),
        ("AddStringArgument", "Screen$screen_model_type", model), ("AddStringArgument", "Screen$screen$material", conductor),
        ("AddArgument", "Screen$screen$wrap_thickness", expression(screen_thickness)),
        *([("AddArgument", "Screen$simple$inductance", expression(inductance)),
           ("AddArgument", "Screen$simple$resistance", expression(resistance))] if screen == "simple" else []),
        ("AddStringArgument", "Insulator outside$material", insulator),
        ("AddArgument", "Insulator outside$wrap_thickness", expression(jacket))), materials=(conductor, insulator))


@mcp.tool(annotations=WRITE)
async def cst_cable_nodes(nodes: Annotated[dict[str, Point], Field(min_length=1, max_length=500, description="Name to position, e.g. {'N1': [0, 0, 10], 'N2': [1000, 0, 10]}")]) -> str:
    """Set the points that cables run through. An existing node with the same name moves."""
    places = {identifier(name): tuple(map(expression, place)) for name, place in nodes.items()}

    # One step for all: if CST refuses a node, it takes none.
    return await define(f"define {len(places)} cable nodes from {next(iter(places))}", join(*(
        steps("NodeDefine", ("OutputName", "CSNode", "Name", name), *(("AddArgument", axis, value) for axis, value in zip("xyz", place)))
        for name, place in places.items())))


@mcp.tool(annotations=WRITE)
async def cst_cable_bundle(name: Name, nodes: Annotated[list[str], Field(min_length=2, max_length=500, description="The way of the bundle, in order")],
                           cables: Annotated[list[Lay], Field(min_length=1, max_length=200)],
                           random: Annotated[bool, Field(description="Let CST place the cables in the cross-section, and ignore x, y and rotation")] = True) -> str:
    """Lay cables along nodes. Creates the segments between the nodes that do not exist yet."""
    if len({part(node) for node in nodes}) != len(nodes):
        raise InvalidInput("A bundle cannot visit a node twice.")
    laid = [(identifier(lay.name or f"{lay.cable}_{i}"), lay) for i, lay in enumerate(cables, 1)]
    if len({own for own, _ in laid}) != len(laid) or name in {own for own, _ in laid}:
        raise InvalidInput("The cables of a bundle need different names, and none may have the name of the bundle.")
    identifier(name)

    def kind_of(cable: str) -> str:
        for query, kind in KINDS.items():
            if exists(query, cable):
                return kind
        raise CSTError(f"There is no cable type {cable!r}. Create it with cst_cable_wire or cst_cable_coax.")

    def work() -> str:
        need("QueryNodes", "node", *nodes)
        inside = []
        for i, (own, lay) in enumerate(laid):
            at, kind = f"{name}${own}", kind_of(part(lay.cable))
            inside += [("AddStringArgument", f"{name}$CableInstance", own), ("AddStringArgument", at, "RouteElement"),
                       *(("AddArgument", f"{at}${key}", 0 if random else expression(getattr(lay, key))) for key in ("x", "y", "rotation")),
                       ("AddStringArgument", f"{at}$CableType", kind), ("AddInputName", kind, f"{at}$CableTypeId", lay.cable),
                       ("AddStringArgument", f"{at}$Index", i)]
        bundle = steps("CableBundleDefine", ("OutputName", "CSBundle", "Name", name),
                       *(("AddInputName", "CSNode", "CSTrace$Trace_1", node) for node in nodes),
                       ("AddStringArgument", f"{name}$RandomBundle", str(random).lower()), *inside)
        segments = [steps("SegmentDefine", ("AddOutputName", "CSSegment", "Name", f"{a} - {b}"), ("AddInputName", "CSNode", "Node1", a),
                          ("AddInputName", "CSNode", "Node2", b), ("AddInputName", "CSMaterial", "Material", "DEFAULT_ENV_MAT"),
                          ("AddStringArgument", "IsUserDefined", "true"))
                    for a, b in zip(nodes, nodes[1:])
                    if not exists("QuerySegments", f"{a} - {b}") and not exists("QuerySegments", f"{b} - {a}")]
        session.history(f"define cable bundle: {name}", join(*segments, bundle))  # one step, so that a refused bundle leaves no segments
        return f"Created bundle {name} with {len(laid)} cables"
    return await session.run(f"create cable bundle {name}", work)


@mcp.tool(annotations=WRITE)
async def cst_cable_from_curve(name: Name, curve: Annotated[str, Field(description="'curve1:line', as cst_curves lists it")]) -> str:
    """Make nodes, segments and a bundle along a curve. It has no cables yet: add them with cst_cable_bundle and its nodes."""
    # CST spells this method so.
    return await define(f"define cable bundle from curve: {identifier(name)}", call("CableStudio.CreateCableBundelFromCurve", name, text(curve)))


@mcp.tool(annotations=WRITE)
async def cst_cable_ground(nodes: Annotated[dict[str, bool], Field(min_length=1, description="Node to whether it has a connection to the reference ground")]) -> str:
    """Connect cable nodes with the reference ground, or take the connection away."""
    return await define("set grounded cable nodes", steps("NodeSetGrounded", *(
        step for node, on in nodes.items() for step in (
            ("AddOutputName", "CSNode", "Name", part(node)), ("AddStringArgument", node, str(on).lower())))), nodes=tuple(nodes))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_cable_delete(kind: Literal["bundle", "segment", "node"], name: str) -> str:
    """Delete a cable bundle, a segment that no bundle uses, or a node that no segment uses."""
    query, type_, command = {"bundle": ("QueryCableBundles", "CSBundle", "CableBundleDelete"),
                             "segment": ("QuerySegments", "CSSegment", "SegmentDelete"),
                             "node": ("QueryNodes", "CSNode", "NodeDelete")}[kind]
    macro = steps(command, ("AddInputName", type_, "Name", text(name)))

    def work() -> str:
        need(query, kind, name)
        session.history(f"delete cable {kind}: {name}", macro)
        return f"Deleted {name}"
    return await session.run(f"delete cable {kind}", work)


@mcp.tool(annotations=WRITE)
async def cst_cable_import(path: AbsolutePath) -> str:
    """Import a harness: KBL (.kbl), NASTRAN bars (.nas, nodes and segments only) or SimLab CableMod (.slh .zlh)."""
    file = local_path(path, *IMPORTS, existing=True)
    return await define(f"import cables: {file.name}", steps(
        "CableImport", ("AddStringArgument", "Type", IMPORTS[file.suffix.lower()]), ("AddStringArgument", "FileName", file)))


# --- calculation ------------------------------------------------------------------------------


@mcp.tool(annotations=WRITE)
async def cst_cable_settings(search_distance: Annotated[Value, Field(description="How far from the cable CST looks for metal")] = 50,
                             min_sample_length: Value = 5, twisting_accuracy: Literal["normal", "medium", "high", "very high"] = "medium",
                             ohmic_losses: bool = True, dielectric_losses: bool = False,
                             modal_models: Annotated[bool, Field(description="Include propagation delay, for cables that are long compared with the wavelength")] = False) -> str:
    """Set up the transmission line model of the cables (2DTL). cst_cable_solve builds it."""
    return await define("define cable model settings", steps(
        "TLMNodeSettings", ("AddArgument", "SearchDistance", expression(search_distance)),
        ("AddArgument", "MinSampleLength", expression(min_sample_length)), ("AddStringArgument", "TwistingAccuracy", twisting_accuracy),
        ("AddStringArgument", "OhmicLosses", str(ohmic_losses).lower()), ("AddStringArgument", "AllowModalModels", str(modal_models).lower()),
        ("AddStringArgument", "DielectricLosses", str(dielectric_losses).lower())))


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_cable_solve() -> dict[str, Any]:
    """Build the transmission line model of the cables. Returns at once: see cst_job. Uses a license: ask the user first.

    Afterwards the schematic has a block with the cable ends: add loads and sources with the cst_circuit tools.
    cst_stop cannot end it, only the user in the CST window can.
    """
    def solve() -> dict[str, Any]:
        perform(("AddStringArgument", "RefreshSelection", "true"), ("AddStringArgument", "Asynchronous", "false"), command="Run2D_TL")
        return dict(next_step="Connect the cable block in the schematic. cst_circuit lists its pins.")
    session.require_project()
    return await session.start("cable model", solve, can_stop=False)


@mcp.tool(annotations=WRITE)
async def cst_cable_export(path: Annotated[AbsolutePath, Field(description="New .lib file")], name: Name = "CABLE") -> str:
    """Write the cable model as a SPICE circuit. Needs cst_cable_solve first."""
    identifier(name)

    def export() -> str:
        file = local_path(path, ".lib")
        perform(("AddStringArgument", "ExportFile", str(file)), ("AddStringArgument", "ExportModelName", name),
                ("AddStringArgument", "ExportSimulator", "Spice3"), command="TLExportSettings")
        perform(("AddStringArgument", "RefreshSelection", "false"), ("AddStringArgument", "Asynchronous", "false"), command="TLStartExport")
        return written(file)
    return await session.run("export cable model", export)


@mcp.tool(annotations=WRITE)
async def cst_cable_impedance(segment: Annotated[str, Field(description="e.g. 'N1 - N2', as cst_cables lists it")],
                              folder: Annotated[AbsolutePath, Field(description="New folder for the Touchstone and mode files. Its parent folder must exist")],
                              position: Annotated[float, Field(ge=0, le=100, description="Percent of the way along the segment")] = 50,
                              minimum: Annotated[Number, Field(gt=0, description="Hz")] = 1e6,
                              maximum: Annotated[Number, Field(gt=0, description="Hz")] = 1e9,
                              samples: Annotated[int, Field(ge=2, le=100000)] = 100) -> dict[str, Any]:
    """Calculate the characteristic impedances of the cables in one cross-section."""
    if minimum >= maximum:
        raise InvalidInput("minimum must be below maximum.")
    text(segment)

    def calculate() -> dict[str, Any]:
        need("QuerySegments", "segment", segment)
        place = local_path(folder, "")
        place.mkdir()
        perform(*(("AddStringArgument", key, value) for key, value in {
            "Name": segment, "Position": f"{position:.15g}", "LocalFrequency": "true", "MinimumFrequency": f"{minimum:.15g}",
            "MaximumFrequency": f"{maximum:.15g}", "Samples": str(samples), "OutputFolder": str(place),
            "CreateTouchstone": "true", "CreateEigenmode": "true"}.items()), command="CalculateImpedance")
        return dict(files=sorted(str(file) for file in place.iterdir()))
    return await session.run("calculate cable impedance", calculate)
