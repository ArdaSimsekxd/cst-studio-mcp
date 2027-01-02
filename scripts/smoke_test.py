"""Checks the server against your CST version: a 2.4 GHz patch antenna, then projects that use the other tools.

    python scripts/smoke_test.py C:\\work\\smoke           builds and saves them, takes pictures
    python scripts/smoke_test.py C:\\work\\smoke --solve   also solves, stops and optimizes the antenna (uses a license)
    python scripts/smoke_test.py C:\\work\\smoke --board C:\\work\\board.brd   also tests the PCB tools with that board

The second project makes no physical sense. A FAIL there can also mean that your license or edition lacks a module.

The folder must exist and must not contain files of an earlier run. CST stays open afterwards.
"""
import argparse
import asyncio
import base64
from pathlib import Path

from mcp import Client

from cst_studio_mcp import server

FIELD = "2D/3D Results\\E-Field\\e-field (f=2.4) [1]"
MODEL = [
    ("cst_new", {}),
    ("cst_units", {}),
    *(("cst_set_parameter", dict(name=name, value=value)) for name, value in
      dict(W=38, L=29.5, h=1.6, board=60, feed=7).items()),
    ("cst_material", dict(name="FR4_test", epsilon=4.3, tan_d=0.02, tan_d_frequency=2.4)),
    ("cst_brick", dict(name="ground", x=["-board/2", "board/2"], y=["-board/2", "board/2"], z=[0, 0])),
    ("cst_brick", dict(name="substrate", x=["-board/2", "board/2"], y=["-board/2", "board/2"], z=[0, "h"], material="FR4_test")),
    ("cst_brick", dict(name="patch", x=["-W/2", "W/2"], y=["-L/2", "L/2"], z=["h", "h"])),
    ("cst_frequency_range", dict(minimum=2, maximum=3)),
    ("cst_background", {}),
    ("cst_boundary", {}),
    ("cst_solver_settings", dict(accuracy_db=-30)),
    ("cst_mesh", dict(cells_per_wavelength=10)),
    ("cst_discrete_port", dict(number=1, start=[0, "-feed", 0], end=[0, "-feed", "h"])),
    ("cst_monitor", dict(field="farfield", frequency=2.4)),
    ("cst_monitor", dict(field="efield", frequency=2.4)),
    ("cst_monitor", dict(field="hfield", frequency=2.3, stop=2.5, samples=3)),
    ("cst_excitation", dict(ports=[1])),
    ("cst_adaptive_mesh", dict(max_passes=3)),
    ("cst_adaptive_mesh", dict(enabled=False)),
    ("cst_curve_points", dict(name="line", points=[[0, 0, 0.1], [0, 0, 1.5]], curve="gap")),
    ("cst_face", dict(name="wall", solid="component1:substrate", point=[25, 25, 1.6])),
    ("cst_parameters", {}),
    ("cst_materials", {}),
    ("cst_solids", {}),
    ("cst_set_parameter", dict(name="L", value=29)),
    ("cst_mesh_info", {}),
]


POST = dict(solid="component1:post", face=[0, 0, 0])
OTHERS = [
    ("cst_release", {}),
    ("cst_new", {}),
    ("cst_units", {}),
    ("cst_frequency_range", dict(minimum=2, maximum=3)),
    # curves and solids made from them
    ("cst_curve_ellipse", dict(name="circle", radius=2, curve="post")),
    ("cst_extrude_curve", dict(name="post", profile="post:circle", thickness=10)),
    ("cst_curve_formula", dict(name="path", x="20+8*cos(t)", y="8*sin(t)", z="2*t", t=[0, "4*pi"], curve="helix")),
    ("cst_curve_ellipse", dict(name="wire", radius=1, curve="wire")),
    ("cst_sweep_curve", dict(name="spring", profile="wire:wire", path="helix:path")),
    ("cst_curve_ellipse", dict(name="low", radius=3, center=[-20, 0], curve="low")),
    ("cst_wcs", dict(mode="local", origin=[-20, 0, 10])),
    ("cst_curve_points", dict(name="high", points=[[-5, -5], [5, -5], [5, 5], [-5, 5], [-5, -5]], curve="high")),
    ("cst_wcs", dict(mode="global")),
    ("cst_loft", dict(name="transition", profiles=["low:low", "high:high"])),
    ("cst_curve_points", dict(name="line", points=[[0, -30], [20, -30], [20, -40]], curve="line")),
    ("cst_trace", dict(name="trace", path="line:line", width=1, thickness=0.1)),
    ("cst_curve_arc", dict(name="arc", center=[0, 60], start=[5, 60], angle=90, curve="arc")),
    ("cst_curve_ellipse", dict(name="disk", radius=3, second_radius=2, center=[-20, 45], curve="disk")),
    ("cst_extrude_curve", dict(name="disk", profile="disk:disk", thickness=0)),
    ("cst_thicken_sheet", dict(solid="component1:disk", thickness=0.5)),
    ("cst_revolve", dict(name="lens", points=[[0, 0], [5, 0], [0, 3]], origin=[45, 0, 0])),
    ("cst_curves", {}),
    # edges
    ("cst_brick", dict(name="box", x=[-5, 5], y=[40, 50], z=[0, 10])),
    ("cst_round_edges", dict(solid="component1:box", points=[[5, 50, 5]], radius=1)),
    ("cst_chamfer_edges", dict(solid="component1:box", points=[[-5, 50, 5]], depth=1, face_point=[-5, 45, 5])),
    ("cst_shell", dict(solid="component1:box", thickness=1, open_faces=[[0, 45, 10]])),
    # materials
    ("cst_library_materials", dict(search="fr-4")),
    ("cst_load_material", dict(name="FR-4 (lossy)")),
    ("cst_material", dict(name="warm", epsilon=4, thermal_conductivity=0.3, heat_capacity=900, density=1800,
                          youngs_modulus=20, poissons_ratio=0.2, thermal_expansion=14)),
    ("cst_dispersive_material", dict(name="debye", model="debye", epsilon_infinity=5, coefficients=[78, 8.3e-12])),
    ("cst_dispersive_material", dict(name="table", model="table", table=[[2, 50, 10], [2.5, 48, 10.5], [3, 46, 11]])),
    # schematic
    ("cst_circuit_block", dict(name="R1", type="CircuitBasic\\Resistor", x=50000, y=52000)),
    ("cst_circuit_port", dict(number=1, x=49000, y=52000)),
    ("cst_circuit_connect", dict(start="port:1", end="R1:1")),
    ("cst_circuit_task", dict(name="SP", minimum=2, maximum=3)),
    ("cst_circuit", {}),
    # sources for the other solvers
    ("cst_potential", dict(name="plus", volts=100, **POST)),
    ("cst_curve_points", dict(name="core", points=[[60, 0], [80, 0], [80, 20], [60, 20], [60, 0]], curve="core")),
    ("cst_wcs", dict(mode="local", origin=[70, 0, 0], normal=[1, 0, 0], u_axis=[0, 1, 0])),
    ("cst_curve_ellipse", dict(name="turn", radius=1, curve="turn")),
    ("cst_wcs", dict(mode="global")),
    ("cst_coil", dict(name="coil", profile="turn:turn", path="core:core", current=1, turns=10)),
    ("cst_magnet", dict(name="magnet", remanence=1.2, solid="component1:lens", face=[46, 0, 0])),
    ("cst_heat_source", dict(name="chip", watts=1, **POST)),
    ("cst_temperature_source", dict(name="sink", temperature=300, solid="component1:lens", face=[46, 0, 0])),
    ("cst_thermal_surface", dict(name="air", heat_transfer=8, emissivity=0.9, **POST)),
    ("cst_thermal_boundary", {}),
    ("cst_mechanical_load", dict(name="clamp", kind="displacement", **POST)),
    ("cst_particle_source", dict(name="beam", energy_ev=1000, current=0.01, position=[0, 0, 30], radius=2)),
    ("cst_particle_settings", {}),
    # waves
    ("cst_plane_wave", {}),
    ("cst_probe", dict(field="efield", position=[0, 0, 40])),
    ("cst_unit_cell", dict(period_x=150, period_y=150, theta=30)),
    *(("cst_solver_settings", dict(solver=solver)) for solver in
      ("eigenmode", "electrostatic", "magnetostatic", "low frequency", "thermal steady state", "mechanics",
       "particle tracking", "time domain")),
]

CABLES = [
    ("cst_release", {}),
    ("cst_new", dict(kind="cable")),
    ("cst_units", {}),
    ("cst_frequency_range", dict(minimum=0, maximum=0.1)),
    ("cst_brick", dict(name="ground", x=[0, 600], y=[-100, 300], z=[-1, 0])),
    ("cst_cable_material", dict(name="PVC", epsilon=3.5, tan_d=0.02)),
    ("cst_cable_wire", dict(name="wire", insulator="PVC")),
    ("cst_cable_wire", dict(name="pair", kind="twisted", lay=20)),
    ("cst_cable_wire", dict(name="flat", kind="ribbon", wires=4)),
    ("cst_cable_coax", dict(name="coax")),
    ("cst_cable_nodes", dict(nodes=dict(N1=[0, 0, 10], N2=[300, 0, 10], N3=[600, 200, 10]))),
    ("cst_cable_bundle", dict(name="harness", nodes=["N1", "N2", "N3"], cables=[dict(cable="wire"), dict(cable="pair"), dict(cable="coax")])),
    ("cst_cable_ground", dict(nodes=dict(N1=True))),
    ("cst_cable_settings", {}),
    ("cst_cables", {}),
]
WAKEFIELD = [
    ("cst_release", {}),
    ("cst_new", dict(kind="particle")),
    ("cst_units", {}),
    ("cst_frequency_range", dict(minimum=0, maximum=10)),
    ("cst_background", {}),
    ("cst_boundary", {}),
    ("cst_cylinder", dict(name="pipe", radius=20, inner_radius=10, limits=[-50, 50])),
    ("cst_particle_beam", dict(name="bunch", sigma=10)),
    ("cst_solver_settings", dict(solver="wakefield")),
]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument("--solve", action="store_true")
    parser.add_argument("--board", type=lambda p: Path(p).resolve(strict=True), help="a board file, to test the PCB tools")
    options = parser.parse_args()
    if any(options.folder.glob("smoke*")):
        raise SystemExit(f"{options.folder} has files of an earlier run. Use an empty folder.")
    failed = []
    picture = options.folder / "smoke.png"

    async with Client(server.mcp) as client:
        async def step(tool: str, arguments: dict) -> dict | None:
            result = await client.call_tool(tool, arguments)
            if result.content and result.content[0].type == "image":
                picture.write_bytes(base64.b64decode(result.content[0].data))
                answer = f"saved as {picture.name}"
            else:
                answer = result.content[0].text if result.content else ""
            bad = result.is_error or tool != "cst_stop" and (result.structured_content or {}).get("state") == "failed"
            print("FAIL" if bad else "ok  ", tool, " ".join(answer.split())[:300], flush=True)
            if bad:
                failed.append(tool)
            return result.structured_content

        async def finish() -> None:
            while (await step("cst_job", dict(wait_seconds=30)) or {}).get("state") == "running":
                pass

        async def build(steps: list[tuple[str, dict]], name: str) -> bool:
            for tool, arguments in steps:
                before = len(failed)
                await step(tool, arguments)
                if tool == "cst_new":
                    if len(failed) > before:
                        print("skip the other steps for", name, flush=True)
                        return False
                    await step("cst_save_as", dict(path=str(options.folder / name)))  # CST logs its reasons only for saved projects
            await step("cst_save", {})
            return True

        if not await build(MODEL, "smoke.cst"):
            raise SystemExit("CST did not start, so nothing else was tried.")
        await step("cst_screenshot", {})
        if options.solve:
            await step("cst_solve", {})
            await finish()
            await step("cst_result_tree", {})
            await step("cst_s_parameters", dict(max_points=5))
            await step("cst_farfield", dict(item="Farfields\\farfield (f=2.4) [1]"))
            await step("cst_farfield_cut", dict(item="Farfields\\farfield (f=2.4) [1]", step=30))
            await step("cst_field_points", dict(item=FIELD, points=[[0, 14, 0.8], [0, 0, 0.8]]))
            await step("cst_field_extremes", dict(item=FIELD))
            await step("cst_field_along_curve", dict(item=FIELD, curve="gap", component="tangential", max_points=5))
            await step("cst_field_on_face", dict(item=FIELD, face="wall", on_surface=True))
            await step("cst_export_touchstone", dict(path=str(options.folder / "smoke.s1p")))
            await step("cst_export_ascii", dict(item="1D Results\\S-Parameters\\S1,1", path=str(options.folder / "smoke.txt")))
            await step("cst_optimize", dict(variables=[dict(parameter="L", minimum=27, maximum=31)],
                                            goals=[dict(frequency=[2.35, 2.45])], max_evaluations=10))
            await finish()
            await step("cst_set_parameter", dict(name="L", value=28))
            await step("cst_solve", {})
            if (await step("cst_stop", {}) or {}).get("state") in (None, "running"):
                await finish()
            await step("cst_save", {})
        picture = options.folder / "smoke_tools.png"
        await build(OTHERS, "smoke_tools.cst")
        await step("cst_screenshot", {})
        if await build(CABLES, "smoke_cables.cst") and options.solve:
            await step("cst_cable_impedance", dict(segment="N1 - N2", folder=str(options.folder / "smoke_impedance"), samples=10))
            await step("cst_cable_solve", {})
            await finish()
            await step("cst_cable_export", dict(path=str(options.folder / "smoke_cables.lib")))
            await step("cst_circuit", {})
        if await build(WAKEFIELD, "smoke_wakefield.cst") and options.solve:
            await step("cst_solve", {})
            await finish()
            await step("cst_wake_impedance", dict(name="Z", beam="bunch", minimum=0, maximum=1e10))
            await step("cst_result_tree", {})
        if options.board:
            project = str(options.folder / "smoke_board.cst")
            await step("cst_pcb_new", dict(project=project, layout=str(options.board)))
            await step("cst_pcb_info", dict(project=project, limit=3))
            await step("cst_pcb_part", dict(project=project, name="C_smoke", kind="C", farads=1e-7, ohms=0.01, henries=5e-10))
            await step("cst_pcb_check_rules", dict(project=project))
        await step("cst_release", {})
    raise SystemExit(f"Failed: {', '.join(failed)}" if failed else 0)


asyncio.run(main())
