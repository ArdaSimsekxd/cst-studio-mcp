"""Boards: CST PCB Studio, and the import of a layout into a 3D project.

CST offers these functions only in its own Python library, so each call runs pcb_worker.py in CST's Python.
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import results
from .core import DESTRUCTIVE, READ, WRITE, AbsolutePath, Number, local_path, mcp, session, written
from .session import CSTError, cst_python, installations, invoke
from .vba import InvalidInput, text

# The names are those of CST. Without a name CST decides by the file.
FORMATS = {"": "", "odb++": "odbpp", "cadence": "cdsbrdmcm", "hyperlynx": "mgchyp", "zuken": "zcr5000", "ipc-2581": "ipc2581",
           "cst": "ldb", "cst pcb studio": "simlab"}
SUFFIXES = (".tgz", ".zip", ".brd", ".mcm", ".sip", ".hyp", ".pcf", ".sdf", ".ldb", ".dar", ".xml", ".cvg")

Board = Annotated[AbsolutePath, Field(description="The PCB Studio project, an absolute path to a .cst file")]
Layout = Annotated[AbsolutePath, Field(description="Board file: ODB++ (.tgz .zip), Cadence (.brd .mcm .sip), HyperLynx (.hyp), "
                                                   "Zuken (.pcf .sdf), IPC-2581 (.xml .cvg), CST (.ldb .dar)")]
Format = Annotated[Literal["", "odb++", "cadence", "hyperlynx", "zuken", "ipc-2581", "cst", "cst pcb studio"],
                   Field(description="Only needed if CST does not recognize the file")]
Amount = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class PinOf(BaseModel):
    model_config = ConfigDict(extra="forbid")
    component: Annotated[str, Field(description="Reference designator, e.g. 'U3'")]
    pin: str


class SupplyPort(PinOf):
    reference_pin: Annotated[str, Field(description="Default: CST looks for a ground pin")] = ""


def ask(task: str, **arguments: Any) -> Any:
    """Run one task in CST's Python and return its answer. Runs on the CST thread, so that one thing happens at a time."""
    version = session.version or next((year for year, info in installations().items() if info["installed"]), None)
    python, library = cst_python(version)
    if library is None:
        raise CSTError("The PCB tools need the Python library of CST Studio Suite, and it was not found. See cst_status.")
    with tempfile.TemporaryDirectory(prefix="cst-mcp-", ignore_cleanup_errors=True) as folder:
        request, answer, log = (Path(folder) / name for name in ("request.json", "answer.json", "log.txt"))
        request.write_text(json.dumps(dict(task=task, arguments=arguments)), encoding="utf-8")
        # Files and not pipes: a CST window that the worker opens can keep a pipe open and block this call.
        with log.open("wb") as output:
            process = session.worker = subprocess.Popen(
                [python, "-I", str(Path(__file__).with_name("pcb_worker.py")), str(library), str(request), str(answer)],
                stdin=subprocess.DEVNULL, stdout=output, stderr=output, creationflags=subprocess.CREATE_NO_WINDOW,
                env=os.environ | dict(PATH=f"{library.parent}{os.pathsep}{os.environ.get('PATH', '')}"))
            process.wait()
        stopped, session.worker = session.worker is not process, None
        if stopped and process.returncode:  # else it was just finished
            raise CSTError("cst_stop ended the wait. CST can still be working: look at its window. This step did not save the project.")
        if not answer.is_file():
            reason = (log.read_text(encoding="utf-8", errors="replace").strip().splitlines() or ["no reason given"])[-1]
            raise CSTError(f"CST's Python library failed: {reason}")
        reply = json.loads(answer.read_text(encoding="utf-8"))
    if "error" in reply:
        raise CSTError(f"CST's Python library reports {reply['error']}")
    return reply["ok"]


async def on_board(label: str, project: str, action: str, **arguments: Any) -> Any:
    file = local_path(project, ".cst", existing=True)
    return await session.run(label, lambda: ask("work", path=str(file), action=action, arguments=arguments))


def layout_file(layout: str, format: str) -> dict[str, str]:
    return dict(file=str(local_path(layout, *SUFFIXES, existing=True)), format=FORMATS[format])


@mcp.tool(annotations=WRITE)
async def cst_pcb_new(project: Board, layout: Layout, format: Format = "") -> dict[str, Any]:
    """Create a PCB Studio project from a board file, in a CST window of its own.

    The other cst_pcb tools take the path of this project and need no cst_open. They save it after each change,
    together with what the user changed in the CST window.
    """
    source = layout_file(layout, format)

    def create() -> dict[str, Any]:
        file = local_path(project, ".cst")
        found = ask("create", path=str(file), layout=source)
        written(file)
        return found
    return await session.run("create PCB project", create)


@mcp.tool(annotations=READ)
async def cst_pcb_info(project: Board, search: Annotated[str, Field(description="Part of a net or component name")] = "",
                       limit: Annotated[int, Field(ge=1, le=1000)] = 100) -> dict[str, Any]:
    """Show layers, nets, components with their pins and parts, the active solver and problems of the layer stackup."""
    return await on_board("read board", project, "info", search=search, limit=limit)


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_pcb_fix_stackup(project: Board) -> dict[str, Any]:
    """Let CST repair the layer stackup. Shows the problems that it could not repair."""
    return await on_board("repair layer stackup", project, "fix_stackup")


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_pcb_part(project: Board, name: Annotated[str, Field(description="New part name, e.g. 'C_100n'")],
                       kind: Literal["R", "L", "C"], ohms: Amount | None = None, henries: Amount | None = None, farads: Amount | None = None,
                       model: Annotated[str, Field(description="Instead of values: absolute path of a SPICE (.cir .lib .sp .spi) or Touchstone (.s1p .s2p) file")] = "") -> str:
    """Add a resistor, inductor or capacitor to the part library. Give a capacitor its series resistance and inductance too.

    Assign it to components with cst_pcb_assign.
    """
    text(name)
    if bool(model) == any(value is not None for value in (ohms, henries, farads)):
        raise InvalidInput("Give either values or a model file.")
    file = str(local_path(model, ".cir", ".lib", ".sp", ".spi", ".s1p", ".s2p", existing=True)) if model else ""
    await on_board("add part", project, "add_part", name=name, kind=kind, ohms=ohms or 0, henries=henries or 0, farads=farads or 0,
                   file=file)
    return f"Added part {name}"


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_pcb_assign(project: Board,
                         parts: Annotated[dict[str, str | None], Field(description="Component to part, e.g. {'C3': 'C_100n'}. null removes the part")] = {},
                         mounted: Annotated[dict[str, bool], Field(description="Component to whether it is on the board")] = {}) -> str:
    """Give components their parts, and choose which components are mounted."""
    if not parts and not mounted:
        raise InvalidInput("Give parts, mounted or both.")
    await on_board("assign parts", project, "assign", parts=parts, mounted=mounted)
    return f"Changed {len({*parts, *mounted})} components"


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_pcb_power_integrity(project: Board, ports: Annotated[list[SupplyPort], Field(min_length=1)],
                                  fmin: Annotated[Number, Field(gt=0, description="Hz")] = 1e5,
                                  fmax: Annotated[Number, Field(gt=0, description="Hz")] = 2e9,
                                  samples: Annotated[int, Field(ge=2, le=100000)] = 100,
                                  reference_layers: Annotated[list[str], Field(description="Ground layers, as cst_pcb_info names them")] = [],
                                  mesh_step_mm: Annotated[float | None, Field(gt=0, allow_inf_nan=False, description="Largest mesh step. Default: as CST has it")] = None,
                                  touchstone: bool = False) -> str:
    """Set up the power integrity solver: the impedance that the supply shows at the ports. Replaces earlier ports."""
    if fmin >= fmax:
        raise InvalidInput("fmin must be below fmax.")
    await on_board("set up power integrity", project, "power_integrity", ports=[port.model_dump() for port in ports], fmin=fmin,
                   fmax=fmax, samples=samples, reference_layers=reference_layers, mesh_step_mm=mesh_step_mm, touchstone=touchstone)
    return f"Set up {len(ports)} ports"


@mcp.tool(annotations=DESTRUCTIVE)
async def cst_pcb_solve(project: Board, solver: Literal["pi", "3dfefd"] = "pi") -> dict[str, Any]:
    """Run the power integrity (pi) or the 3D frequency domain (3dfefd) solver of PCB Studio. Returns at once: see cst_job.

    Uses a license and can take long: ask the user first. Only the user can stop the solver, in the CST window.
    """
    file = local_path(project, ".cst", existing=True)

    def solve() -> dict[str, Any]:
        ask("work", path=str(file), action="solve", arguments=dict(solver=solver))
        try:
            return ask("results", path=str(file), item="")
        except CSTError as error:  # the run itself was fine
            return dict(solved=True, items=[], note=f"The results could not be listed. {error}")
    return await session.start("PCB solver run", solve, can_stop=False)


@mcp.tool(annotations=READ)
async def cst_pcb_results(project: Board, item: Annotated[str, Field(description="Tree path. Empty lists all")] = "",
                          max_points: Annotated[int, Field(ge=2, le=10000)] = 200) -> dict[str, Any]:
    """List the results of a PCB Studio project, or read one curve, e.g. an impedance."""
    file = local_path(project, ".cst", existing=True)
    found = await session.run("read PCB results", lambda: ask("results", path=str(file), item=item))
    return results.thin(found, max_points) if "x" in found else found


@mcp.tool(annotations=WRITE)
async def cst_pcb_check_rules(project: Board, report: Annotated[str, Field(description="New .xls file for the details. Absolute path")] = "") -> dict[str, Any]:
    """Run the board check (EMC and signal integrity design rules) and count the violations. Uses the rules set in the project."""
    board = local_path(project, ".cst", existing=True)

    def check() -> dict[str, Any]:
        file = local_path(report, ".xls") if report else None
        found = ask("work", path=str(board), action="check_rules", arguments=dict(report=str(file or "")))
        return found | dict(report=written(file)) if file else found
    return await session.run("check board rules", check)


@mcp.tool(annotations=WRITE)
async def cst_import_pcb(layout: Layout, format: Format = "",
                         nets: Annotated[list[str], Field(description="Import only these nets and the reference nets. Default: all")] = [],
                         ports: Annotated[list[PinOf], Field(description="Pins that get a discrete port")] = [],
                         reference_nets: Annotated[list[str], Field(description="Ground nets of the ports, e.g. ['GND']")] = []) -> dict[str, Any]:
    """Import a board into the connected 3D project, as solids with materials. Save the project first.

    For a whole board use PCB Studio (cst_pcb_new). In 3D take a few nets, or the mesh becomes huge.
    """
    if ports and not reference_nets:
        raise InvalidInput("Ports need reference_nets, e.g. ['GND'].")
    source = layout_file(layout, format)

    def load() -> dict[str, Any]:
        path = invoke(session.project, "GetProjectPath", "Project")
        if session.source == "new":
            raise CSTError("Save the project with cst_save_as first.")
        return ask("into_3d", path=f"{path}.cst", layout=source, nets=nets, ports=[port.model_dump() for port in ports],
                   reference_nets=reference_nets)
    return await session.run("import board", load)
