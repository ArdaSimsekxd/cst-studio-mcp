"""The Design Studio schematic that belongs to the project: blocks, ports, links and circuit simulation."""
from pathlib import Path
from typing import Annotated, Any

import pythoncom
import win32com.client
from pydantic import Field

from .core import DESTRUCTIVE, READ, WRITE, AbsolutePath, Name, Number, Value, local_path, mcp, session
from .session import CSTError, invoke, invoke_bool
from .vba import InvalidInput, expression, identifier, span, text

TOUCHSTONE = tuple(f".s{n}p" for n in range(1, 100))
Place = Annotated[int, Field(gt=0, lt=100_000, description="The middle of the sheet is 50000. Blocks need about 500 between them")]
Pin = Annotated[str, Field(description="'R1:2' is pin 2 of block R1. 'port:1' is external port 1")]
Properties = Annotated[dict[str, Value], Field(description="Names and numbers or expressions of properties as CST calls them. cst_circuit lists them")]


def change(obj: Any, *steps: tuple) -> None:
    for method, *arguments in steps:
        invoke(obj, method, *arguments)


def checked(properties: dict[str, float | str]) -> dict[str, str]:
    return {text(name): str(expression(value)) for name, value in properties.items()}


def touchstone_files(file: Path) -> list[Path]:
    """Files that CST could write for this name. It chooses the suffix itself, from the number of ports."""
    return [f for f in file.parent.iterdir()
            if f.stem.lower() == file.stem.lower() and f.suffix.lower() in TOUCHSTONE]


def existing(kind: str, name: Any, label: str = "Name") -> Any:
    """A schematic object of a kind, with the item of that name selected."""
    found = invoke(session.schematic, kind)
    change(found, ("Reset",), (label, name))
    if not invoke_bool(found, "DoesExist"):
        raise CSTError(f"The schematic has no {kind} {name!r}. Use cst_circuit to list them.")
    return found


def pin(value: str) -> tuple[str, str]:
    block, _, port = text(value).rpartition(":")
    if not block or not port:
        raise InvalidInput(f"{value!r} is not a pin. Use 'block:pin' or 'port:number'.")
    if block == "port" and not port.isdigit():
        raise InvalidInput("An external port needs a number, e.g. 'port:1'.")
    return block, port


@mcp.tool(annotations=READ)
async def cst_circuit() -> dict[str, Any]:
    """List the blocks of the schematic with their pins and properties, the external ports and the simulation tasks.

    The 3D model itself is a block too, so it can be connected to matching networks and other parts.
    """
    def describe(name: str) -> dict[str, Any]:
        block = existing("Block", name)
        pins = [invoke(block, "GetPortName", i) for i in range(invoke(block, "GetNumberOfPorts"))]
        properties: dict[str, str] = {}
        invoke(block, "StartPropertyIteration")
        while True:
            found = [win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_BSTR, "") for _ in range(3)]
            invoke_bool(block, "GetNextProperty", *found)
            if not found[0].value or found[0].value in properties:
                break
            properties[found[0].value] = found[2].value
        return dict(name=name, type=invoke(block, "GetTypeName"), pins=pins, properties=properties)

    def names(kind: str, start: str, following: str) -> list[str]:
        items = invoke(session.schematic, kind)
        return [invoke(items, following) for _ in range(invoke(items, start))]

    def read() -> dict[str, Any]:
        return dict(blocks=[describe(name) for name in names("Block", "StartBlockNameIteration", "GetNextBlockName")],
                    ports=names("ExternalPort", "StartPortNameIteration", "GetNextPortName"),
                    tasks=names("SimulationTask", "StartTaskNameIteration", "GetNextTaskName"))
    return await session.run("read schematic", read)


@mcp.tool(annotations=WRITE)
async def cst_circuit_block(name: Name, type: Annotated[str, Field(description=(
        "CST's name: 'CircuitBasic\\Resistor', 'CircuitBasic\\Capacitor', 'CircuitBasic\\Inductor', 'Ground', "
        "'Touchstone', 'ElectricalTransmissionLine', 'MicrostripLine', 'IdealPhaseShifter', ..."))],
        x: Place, y: Place, properties: Properties = {}, file: str = "", rotation: int = 0) -> str:
    """Add a part to the schematic.

    Create it without properties, read their names with cst_circuit, then set them with cst_circuit_set.
    A 'Touchstone' block needs file, e.g. measured data of an amplifier.
    """
    identifier(name)
    text(type)
    if name == "port":
        raise InvalidInput("'port' is reserved for external ports.")
    values = checked(properties)
    source = Path(file)
    if file:
        source = local_path(file, *TOUCHSTONE, existing=True)
    elif type.lower() == "touchstone":
        raise InvalidInput("A Touchstone block needs file.")

    def create() -> str:
        session.require_parameters(*values.values())
        block = invoke(session.schematic, "Block")
        change(block, ("Reset",), ("Name", name))
        if invoke_bool(block, "DoesExist"):
            raise CSTError(f"Block {name} already exists.")
        change(block, ("Reset",), ("Type", type), ("Name", name), ("Position", x, y),
               *([("Rotate", rotation)] if rotation else []), *([("SetFile", str(source))] if file else []),
               *(("SetDoubleProperty", *item) for item in values.items()), ("Create",))
        return f"Created block {name}"
    return await session.run(f"create block {name}", create)


@mcp.tool(annotations=WRITE)
async def cst_circuit_set(block: str, properties: Properties) -> str:
    """Change numeric properties of a block. They can use project parameters, so that a sweep changes them."""
    text(block)
    values = checked(properties)

    def edit() -> str:
        session.require_parameters(*values.values())
        change(existing("Block", block), *(("SetDoubleProperty", *item) for item in values.items()))
        return f"Changed {block}: {', '.join(values)}"
    return await session.run(f"change block {block}", edit)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_circuit_delete(block: str) -> str:
    """Delete a block from the schematic."""
    def delete() -> str:
        change(existing("Block", block), ("Delete",))
        return f"Deleted {block}"
    return await session.run(f"delete block {text(block)}", delete)


@mcp.tool(annotations=WRITE)
async def cst_circuit_port(number: Annotated[int, Field(ge=1, le=1000)], x: Place, y: Place,
                           impedance: Annotated[Number, Field(gt=0)] = 50) -> str:
    """Add an external port to the schematic. S-parameters are calculated between these ports."""
    def create() -> str:
        port = invoke(session.schematic, "ExternalPort")
        change(port, ("Reset",), ("Number", number))
        if invoke_bool(port, "DoesExist"):
            raise CSTError(f"External port {number} already exists.")
        change(port, ("Position", x, y), ("Create",), ("SetImpedanceType", 1), ("SetImpedance", impedance))
        return f"Created external port {number}"
    return await session.run(f"create external port {number}", create)


@mcp.tool(annotations=WRITE)
async def cst_circuit_connect(start: Pin, end: Pin) -> str:
    """Connect two pins of the schematic."""
    ends = pin(start), pin(end)

    def connect() -> str:
        link = invoke(session.schematic, "Link")
        invoke(link, "Reset")
        for side, (block, port) in zip(("Source", "Target"), ends):
            if block == "port":
                existing("ExternalPort", int(port), "Number")
                invoke(link, f"Set{side}PortFromExternalPort", int(port), False)
            else:
                existing("Block", block)
                invoke(link, f"Set{side}PortFromBlockPort", block, port, False)
        invoke(link, "Create")
        return f"Connected {start} to {end}"
    return await session.run(f"connect {start} to {end}", connect)


@mcp.tool(annotations=WRITE)
async def cst_circuit_task(name: Name, minimum: Value, maximum: Value,
                           samples: Annotated[int, Field(ge=2, le=100_000)] = 1001) -> str:
    """Add an S-parameter simulation of the schematic, in the project's frequency unit."""
    identifier(name)
    low, high = map(str, span(minimum, maximum, "frequency"))
    if low == high:
        raise InvalidInput("frequency range must be [min, max].")

    def create() -> str:
        session.require_parameters(low, high)
        task = invoke(session.schematic, "SimulationTask")
        change(task, ("Reset",), ("Name", name))
        if invoke_bool(task, "DoesExist"):
            raise CSTError(f"Task {name} already exists.")
        change(task, ("Reset",), ("Type", "S-Parameters"), ("Name", name),
               ("SetProperty", "maximum frequency range", "False"), ("SetProperty", "fmin", low),
               ("SetProperty", "fmax", high), ("Create",), ("SetSweepData", low, high, samples))
        return f"Created task {name}"
    return await session.run(f"create task {name}", create)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_circuit_solve() -> dict[str, Any]:
    """Run all simulation tasks of the schematic. Returns at once: follow it with cst_job.

    Also solves the 3D model if its results are missing or old, which can take hours: ask the user first.
    """
    def solve() -> dict[str, Any]:
        invoke(session.schematic, "UpdateResults")
        return dict(next_step="Read the S-parameters with cst_circuit_export.")
    session.require_project()
    return await session.start("circuit simulation", solve)


@mcp.tool(annotations=WRITE)
async def cst_circuit_export(task: Name, path: Annotated[AbsolutePath, Field(description="New file, e.g. C:\\work\\matched.s1p for one port")],
                             impedance: Annotated[Number, Field(gt=0)] = 50, max_lines: Annotated[int, Field(ge=1, le=2000)] = 200) -> dict[str, Any]:
    """Write the S-parameters of a circuit task to a new Touchstone file, and return its first lines."""
    identifier(task)

    def export() -> dict[str, Any]:
        file = local_path(path, *TOUCHSTONE)
        if taken := touchstone_files(file):
            raise InvalidInput(f"{taken[0]} already exists. Choose a new name.")
        invoke(session.schematic, "TouchstoneExport", f"Tasks\\{task}\\S-Parameters", str(file.with_suffix("")),
               str(expression(impedance)))
        done = touchstone_files(file)
        if not done:
            raise CSTError(f"CST reported no error but did not write {file}.")
        lines = done[0].read_text(encoding="ascii", errors="replace").splitlines()
        return dict(path=str(done[0]), lines=lines[:max_lines], total_lines=len(lines))
    return await session.run("export circuit results", export)
