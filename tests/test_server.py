import asyncio
import os
import json
import re
import shutil
import sys
import time
from pathlib import Path

import pytest
import pywintypes
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from cst_studio_mcp import results, server, session as session_module, vba
from fake_cst import App, Project, Tree

S11 = "1D Results\\S-Parameters\\S1,1"


@pytest.fixture
def cst(monkeypatch):
    """A connected fake CST. app.project shows what the server did."""
    app = App()
    versions = {"2025": dict(progid="CSTStudio.Application.2025", exe="x", installed=True),
                "2022": dict(progid="CSTStudio.Application.2022", exe="x", installed=True)}
    monkeypatch.setattr(session_module, "installations", lambda: versions)
    monkeypatch.setattr(server, "installations", lambda: versions)
    monkeypatch.setattr(session_module.win32com.client, "DispatchEx", lambda progid: app)
    server.session.__init__()  # the tools share this object, so it is reset and not replaced
    use("cst_new")
    return app


def reply(result):
    text = result.content[0].text if result.content else ""
    if result.is_error:
        raise RuntimeError(text)
    data = result.structured_content
    return data["result"] if data and set(data) == {"result"} else data


def use(tool, /, **arguments):
    async def go():
        async with Client(server.mcp) as client:
            return await client.call_tool(tool, arguments)
    return reply(asyncio.run(go()))


def finish_job():
    status = use("cst_job", wait_seconds=10)
    assert status["state"] != "running"
    return status


# --- macros and validation


@pytest.mark.parametrize("value, text", [(1.5, "1.5"), (-2, "-2"), (1e-05, "1e-05"), ("-W/2 ", "-W/2"), ("sqr(er)*2", "sqr(er)*2")])
def test_expression_accepts_numbers_and_formulas(value, text):
    assert vba.expression(value) == text


@pytest.mark.parametrize("value", ["", '1"', "1\n.Create", "a & b", "a: Shell", float("nan"), float("inf"), True])
def test_expression_rejects_everything_else(value):
    with pytest.raises(ValueError):
        vba.expression(value)


def test_parameters_are_found_but_not_functions_numbers_or_constants():
    assert vba.parameters_in("-W/2 + sqr(er)*1e-3 + pi*L2") == {"W", "er", "L2"}


@pytest.mark.parametrize("arguments", [
    dict(name='a"\nShell "calc', x=[0, 1], y=[0, 1], z=[0, 1]),
    dict(name="a", x=['0"\nShell "calc', 1], y=[0, 1], z=[0, 1]),
    dict(name="a", x=[0, 1], y=[0, 1], z=[0, 1], material='PEC"\nShell "calc'),
    dict(name="a", x=[0, 1], y=[0, 1], z=[0, 1], component='c"\nShell "calc'),
    dict(name="a", x=[1, 0], y=[0, 1], z=[0, 1]),
])
def test_unsafe_or_wrong_geometry_never_reaches_cst(cst, arguments):
    with pytest.raises(RuntimeError):
        use("cst_brick", **arguments)
    assert cst.project.steps == []


# --- model


def test_parametric_sheet(cst):
    with pytest.raises(RuntimeError, match="cst_set_parameter: W"):
        use("cst_brick", name="patch", x=["-W/2", "W/2"], y=[0, 1], z=[1.6, 1.6])
    use("cst_set_parameter", name="W", value=38)
    use("cst_brick", name="patch", x=["-W/2", "W/2"], y=[0, 1], z=[1.6, 1.6])
    caption, macro = cst.project.steps[-1]
    assert '.Xrange "-W/2", "W/2"' in macro and '.Zrange "1.6", "1.6"' in macro
    assert use("cst_solids") == [dict(solid="component1:patch", material="PEC")]
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_brick", name="patch", x=[0, 1], y=[0, 1], z=[0, 1])


def test_unknown_material_is_refused_before_cst_opens_a_dialog(cst):
    with pytest.raises(RuntimeError, match="cst_material: FR4"):
        use("cst_brick", name="sub", x=[0, 1], y=[0, 1], z=[0, 1], material="FR4")
    use("cst_material", name="FR4", epsilon=4.3, tan_d=0.02, tan_d_frequency=2.4)
    use("cst_brick", name="sub", x=[0, 1], y=[0, 1], z=[0, 1], material="FR4")
    assert use("cst_materials") == ["FR4"]


def test_monitors_over_a_frequency_range(cst):
    use("cst_monitor", field="farfield", frequency=2.4, stop=2.5, samples=4)
    caption, macro = cst.project.steps[-1]
    assert caption == "define monitors: farfield (f=2.4 to 2.5, 4)"
    assert re.findall(r'\.Name "(.*)"', macro) == [f"farfield (f={f})" for f in ("2.4", "2.43333", "2.46667", "2.5")]
    assert re.findall(r'\.Frequency "(.*)"', macro) == ["2.4", "2.43333", "2.46667", "2.5"]
    for wrong in (dict(frequency=2, stop=3), dict(frequency=2, samples=3), dict(frequency=3, stop=2, samples=3),
                  dict(frequency="f0", stop=3, samples=3)):
        with pytest.raises(RuntimeError, match="A range needs"):
            use("cst_monitor", field="efield", **wrong)
    with pytest.raises(RuntimeError, match="too close"):
        use("cst_monitor", field="efield", frequency=2, stop=2.00001, samples=50)


def test_excitation_and_adaptive_mesh_apply_to_both_solvers(cst):
    for number in (1, 2, 3):
        use("cst_discrete_port", number=number, start=[number, 0, 0], end=[number, 0, 1])
    use("cst_excitation", ports=[3, 1, 3], modes=[1, 2])
    macro = cst.project.steps[-1][1]
    assert re.findall(r'Solver.ExcitationPortMode "(\d)", "(\d)"', macro) == [("1", "1"), ("1", "2"), ("3", "1"), ("3", "2")]
    assert 'FDSolver.AddToExcitationList "1", "1;2"' in macro and 'FDSolver.Stimulation "List", "List"' in macro
    use("cst_excitation")
    assert 'Solver.StimulationPort "All"' in cst.project.steps[-1][1]
    with pytest.raises(RuntimeError, match="needs ports"):
        use("cst_excitation", modes=[2])
    with pytest.raises(RuntimeError, match="no port 9. Ports: 1, 2, 3"):
        use("cst_excitation", ports=[1, 9])
    use("cst_adaptive_mesh", max_passes=4)
    macro = cst.project.steps[-1][1]
    assert macro.count('.MaxPasses "4"') == 2 and '.SetType "HighFrequencyTet"' in macro
    with pytest.raises(RuntimeError, match="min_passes"):
        use("cst_adaptive_mesh", min_passes=5, max_passes=4)


def test_counting_mesh_cells_keeps_the_results(cst):
    assert use("cst_mesh_info") == dict(cells=12345)
    use("cst_solve")
    finish_job()
    assert use("cst_mesh_info") == dict(cells=12345) and cst.project.solved == 1


def test_parameters(cst):
    use("cst_set_parameter", name="W", value=38, description="patch width")
    use("cst_set_parameter", name="half", value="W/2")
    assert [(p["name"], p["expression"]) for p in use("cst_parameters")] == [("W", "38"), ("half", "W/2")]
    with pytest.raises(RuntimeError, match="missing_one"):
        use("cst_set_parameter", name="x", value="missing_one*2")
    use("cst_cylinder", name="via", radius="half", limits=[0, 1])
    with pytest.raises(RuntimeError, match="uses half"):
        use("cst_delete_parameter", name="half")


def test_all_setup_and_geometry_tools_write_complete_macros(cst):
    use("cst_units")
    use("cst_frequency_range", minimum=2, maximum=3)
    use("cst_boundary", zmin="electric")
    use("cst_background", z_space=[0, 10])
    use("cst_solver_settings", accuracy_db=-40)
    use("cst_solver_settings", solver="eigenmode", modes=5)
    use("cst_solver_settings", solver="thermal steady state")
    use("cst_mesh")
    use("cst_cylinder", name="a", radius=2, inner_radius=1, limits=[0, 5], axis="x", center=[9, 1, 2])
    use("cst_cone", name="b", bottom_radius=2, top_radius=1, limits=[0, 5])
    use("cst_sphere", name="c", radius=2)
    use("cst_torus", name="d", outer_radius=5, inner_radius=1)
    use("cst_polygon", name="e", points=[[0, 0], [1, 0], [0, 1]], height=0.035)
    use("cst_transform", solid="component1:a", operation="translate", vector=[1, 0, 0], copy=True, repetitions=3)
    use("cst_transform", solid="component1:a", operation="rotate", vector=[0, 0, 90])
    use("cst_boolean", operation="subtract", target="component1:a", tool="component1:b")
    use("cst_change_material", solid="component1:a", material="Vacuum")
    use("cst_waveguide_port", number=1, side="ymin", x=[-10, 10], y=[0, 0], z=[0, 9])
    use("cst_discrete_port", number=2, start=[0, 0, 0], end=[0, 0, 1.6])
    use("cst_lumped_element", name="load", start=[0, 0, 0], end=[0, 0, 1], r=50)
    use("cst_monitor", field="farfield", frequency=2.4)
    use("cst_monitor", field="efield", frequency=2.4)
    use("cst_monitor", field="hfield", frequency=2, stop=3, samples=5)
    use("cst_excitation")
    use("cst_excitation", ports=[2, 1], modes=[1, 2])
    use("cst_adaptive_mesh")
    use("cst_adaptive_mesh", enabled=False)
    use("cst_wcs", mode="local", origin=[0, 0, 5], normal=[1, 0, 0], u_axis=[0, 1, 0])
    use("cst_wcs", mode="global")
    use("cst_curve_points", name="line", points=[[0, 0], [5, 0], [5, 5]])
    use("cst_curve_points", name="wire", points=[[0, 0, 0], [5, 0, 1], [5, 5, 2]])
    use("cst_curve_points", name="spline", points=[[0, 0], [5, 1], [9, 0]], smooth=True)
    use("cst_curve_ellipse", name="circle", radius=1)
    use("cst_curve_ellipse", name="ellipse", radius=1, second_radius=2)
    use("cst_curve_arc", name="arc", center=[0, 0], start=[1, 0], angle=90)
    use("cst_curve_formula", name="helix", x="5*cos(t)", y="5*sin(t)", z="t", t=[0, "10*pi"])
    use("cst_extrude_curve", name="post", profile="curve1:circle", thickness=3)
    use("cst_extrude_curve", name="disk", profile="curve1:circle", thickness=0)
    use("cst_sweep_curve", name="spring", profile="curve1:circle", path="curve1:helix")
    use("cst_loft", name="horn", profiles=["curve1:circle", "curve1:ellipse"])
    use("cst_trace", name="meander", path="curve1:line", width=1, thickness=0.035)
    use("cst_revolve", name="lens", points=[[0, 0], [5, 0], [0, 2]], axis="y")
    use("cst_round_edges", solid="component1:post", points=[[1, 0, 0]], radius=0.2)
    use("cst_chamfer_edges", solid="component1:post", points=[[1, 0, 0]], depth=0.2, face_point=[0, 0, 0])
    use("cst_shell", solid="component1:post", thickness=0.1, open_faces=[[0, 0, 3]])
    use("cst_thicken_sheet", solid="component1:disk", thickness=0.1)
    use("cst_material", name="hot", epsilon=4, thermal_conductivity=0.3, heat_capacity=900, density=1800,
        youngs_modulus=20, poissons_ratio=0.2, thermal_expansion=14)
    use("cst_dispersive_material", name="water", model="debye", epsilon_infinity=5, coefficients=[78, 8.3e-12])
    use("cst_dispersive_material", name="gold", model="drude", coefficients=[1.4e16, 1e14])
    use("cst_dispersive_material", name="tissue", model="table", table=[[1, 50, 10], [2, 45, 9]])
    use("cst_plane_wave")
    use("cst_plane_wave", polarization="left circular", reference_frequency=10)
    use("cst_unit_cell", period_x=5, period_y=5, theta=30)
    use("cst_unit_cell", period_x=5, period_y=5, ground=True)
    use("cst_probe", field="efield", position=[0, 0, 5])
    face = dict(solid="component1:post", face=[0, 0, 0])
    use("cst_potential", name="plus", volts=100, **face)
    use("cst_magnet", name="magnet", remanence=1.2, **face)
    use("cst_coil", name="coil", profile="curve1:circle", path="curve1:line", current=2, turns=100)
    use("cst_heat_source", name="chip", watts=2, **face)
    use("cst_temperature_source", name="sink", temperature=300, **face)
    use("cst_thermal_surface", name="air", heat_transfer=8, emissivity=0.9, **face)
    use("cst_thermal_boundary", zmin="isothermal")
    use("cst_mechanical_load", name="clamp", kind="displacement", **face)
    use("cst_mechanical_load", name="pull", kind="traction", vector=[0, 0, 9], axes="z", **face)
    use("cst_particle_source", name="point", energy_ev=1000, current=0.01)
    use("cst_particle_source", name="disk", energy_ev=1000, current=0.01, radius=2)
    use("cst_particle_settings", magnetostatic=True, simulation_time=5)
    use("cst_set_parameter", name="a", value=100)
    use("cst_particle_beam", name="bunch", sigma="a", charge=1e-9, direction="-x", lines_per_sigma=10, beta=0.9)
    use("cst_cable_nodes", nodes=dict(N1=[0, 0, 10], N2=["a", 0, 10], N3=[200, 100, 10]))
    use("cst_cable_material", name="Tin", conductivity=8.7e6)
    use("cst_cable_material", name="PVC", epsilon=3.5, tan_d=0.02)
    use("cst_cable_wire", name="wire", conductor="Tin", insulator="PVC")
    use("cst_cable_wire", name="pair", kind="twisted", lay=20)
    use("cst_cable_wire", name="flat", kind="ribbon", wires=10)
    use("cst_cable_coax", name="RG", screen="simple")
    use("cst_cable_bundle", name="B1", nodes=["N1", "N2", "N3"], cables=[dict(cable="wire"), dict(cable="RG", name="antenna", x=2)])
    use("cst_cable_from_curve", name="B2", curve="curve1:line")
    use("cst_cable_ground", nodes=dict(N1=True, N3=False))
    use("cst_cable_settings", modal_models=True)
    use("cst_cable_delete", kind="bundle", name="B1")
    use("cst_delete_curve", curve="curve1")
    macros = dict(cst.project.steps)
    assert '.ConductorModel "Stranded"' in next(macro for caption, macro in macros.items() if caption.startswith("define coil"))
    assert '.Charge "-1.602177e-19"' in macros["define particle source: disk"]
    assert macros["define thermal boundaries"].count('Thermal "open"') == 5
    assert macros["define curve analyticalcurve: curve1:helix"].count("cos(t)") == 1
    assert '.Rvector "0", "0", "1"' in macros["define rotate: component1:lens"]
    assert macros["define rotate: component1:lens"].count(".LineTo") == 3
    assert macros["chamfer edges of: component1:post"].endswith('Solid.ChamferEdge "0.2", "45", "False", "3"')
    assert '.UseValue "False", "False", "True"' in macros["define traction: pull"]
    assert '.BeamDir "-1", "0", "0"' in macros["define particle beam: bunch"]
    bundle = macros["define cable bundle: B1"]
    assert bundle.count('"CSTrace$Trace_1"') == 3 and '.AddInputName "CSCoaxialCable", "B1$antenna$CableTypeId", "RG"' in bundle
    assert '.AddStringArgument "B1$wire_1$CableType", "CSSingleWire"' in bundle
    assert '.AddStringArgument "N3", "false"' in macros["set grounded cable nodes"]
    assert '.Zmin "electric"' in macros["define unit cell"] and '.Port "Zmin"' not in macros["define unit cell"]
    assert macros["define frequency range"] == 'Solver.FrequencyRange "2", "3"'
    assert macros["boolean subtract: component1:a, component1:b"] == 'Solid.Subtract "component1:a", "component1:b"'
    cylinder = macros["define cylinder: component1:a"]
    assert '.Xrange "0", "5"' in cylinder and '.Ycenter "1"' in cylinder and "Xcenter" not in cylinder
    assert macros["define extrude: component1:e"].count(".LineTo") == 3
    assert '.Name "farfield (f=2.4)"' in macros["define monitor: farfield (f=2.4)"]
    for _, macro in cst.project.steps:
        assert len(re.findall("^With ", macro, re.M)) == macro.count("End With")
        for line in macro.splitlines():
            assert re.fullmatch(r'(With \w+|End With|\s*[.\w]+( "[^"]*"(, "[^"]*")*)?)', line), line


# --- wakefield, cables and boards


def test_wake_impedance(cst):
    request = dict(name="Z", beam="bunch", minimum=0, maximum=2e9, rolloff=0.2)
    with pytest.raises(RuntimeError, match="Run the wakefield solver first"):
        use("cst_wake_impedance", **request)
    cst.project.solved = 1
    use("cst_wake_impedance", **request)
    assert ("FilterParameter", 1, 0.2) in cst.project.wake.calls and cst.project.wake.calls[-1] == ("Calculate", "ImpedanceSpectrum")


def lay_cable():
    use("cst_cable_nodes", nodes=dict(N1=[0, 0, 0], N2=[9, 0, 0]))
    use("cst_cable_wire", name="wire")
    return use("cst_cable_bundle", name="B", nodes=["N1", "N2"], cables=[dict(cable="wire")])


def test_cables_are_listed_and_segments_are_shared(cst):
    lay_cable()
    use("cst_cable_bundle", name="back", nodes=["N2", "N1"], cables=[dict(cable="wire")])
    found = use("cst_cables")
    assert found["segments"] == {"N1 - N2": 100.0} and found["bundles"] == ["B", "back"] and found["signals"] == []
    assert found["nodes"]["N1"] == [1, 2, 3] and found["cable_types"]["SingleWire"] == ["wire"]


@pytest.mark.parametrize("change, message", [
    (dict(nodes=["N1", "N9"]), "no cable node N9"), (dict(cables=[dict(cable="rope")]), "no cable type 'rope'"),
    (dict(nodes=["N1", "N2", "N1"]), "twice"), (dict(cables=[dict(cable="wire", x="gap")], random=False), "parameters first"),
    (dict(cables=[dict(cable="wire", name="C")]), "different names"), (dict(nodes=["N1", "N2$x"]), "must not contain")])
def test_refused_bundle_changes_nothing(cst, change, message):
    use("cst_cable_nodes", nodes=dict(N1=[0, 0, 0], N2=[9, 0, 0]))
    use("cst_cable_wire", name="wire")
    before = len(cst.project.steps)
    with pytest.raises(RuntimeError, match=message):
        use("cst_cable_bundle", **dict(name="C", nodes=["N1", "N2"], cables=[dict(cable="wire")]) | change)
    assert len(cst.project.steps) == before


def test_refused_node_changes_no_other_node(cst):
    with pytest.raises(RuntimeError, match="parameters first"):
        use("cst_cable_nodes", nodes=dict(N1=[0, 0, 0], N2=["gap", 0, 0]))
    assert cst.project.steps == []


def test_cable_materials_must_exist(cst):
    with pytest.raises(RuntimeError, match="no cable material Gold"):
        use("cst_cable_wire", name="wire", conductor="Gold")


def test_cable_model_impedance_and_export(cst, tmp_path):
    lay_cable()
    use("cst_cable_solve")
    assert finish_job()["state"] == "finished"
    assert cst.project.cables.done[-1] == ("Run2D_TL", {"RefreshSelection": "true", "Asynchronous": "false"})
    library = tmp_path / "cable.lib"
    assert use("cst_cable_export", path=str(library)) == str(library)
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_cable_export", path=str(library))
    request = dict(segment="N1 - N2", folder=str(tmp_path / "impedance"), maximum=2e9)
    assert use("cst_cable_impedance", **request)["files"] == [str(tmp_path / "impedance" / "modes.csv")]
    assert cst.project.cables.arguments["MaximumFrequency"] == "2000000000"
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_cable_impedance", **request)


def test_cable_import_knows_the_format(cst, tmp_path):
    (tmp_path / "car.kbl").write_text("<kbl/>")
    use("cst_cable_import", path=str(tmp_path / "car.kbl"))
    assert '.AddStringArgument "Type", "KBL"' in cst.project.steps[-1][1]


def test_cable_project(cst):
    use("cst_release")
    use("cst_new", kind="cable")
    assert cst.kind == "cable"


@pytest.fixture
def board(cst, monkeypatch, tmp_path):
    """A PCB Studio project, made by the real worker with a stand-in for CST's Python library."""
    shutil.copytree(Path(__file__).parent / "fake_library", tmp_path / "AMD64" / "python_cst_libraries")
    monkeypatch.setattr(session_module, "installations", lambda: {"2025": dict(exe=str(tmp_path / "CST.exe"), installed=True)})
    (tmp_path / "board.brd").write_text("layout")
    project = tmp_path / "board.v1.cst"
    found = use("cst_pcb_new", project=str(project), layout=str(tmp_path / "board.brd"))
    assert found["layers"] == ["TOP", "GND_1", "BOTTOM"] and found["components_found"] == 2
    assert {path.name for path in tmp_path.iterdir()} == {"AMD64", "board.brd", "board.v1.cst"}
    return project


def test_board_from_parts_to_impedance(board):
    path, saved = str(board), lambda: json.loads(board.read_text())
    assert use("cst_pcb_fix_stackup", project=path) == dict(problems_left=[])
    use("cst_pcb_part", project=path, name="C_100n", kind="C", farads=1e-7, ohms=0.01, henries=5e-10)
    use("cst_pcb_assign", project=path, parts=dict(C3="C_100n"), mounted=dict(U1=False))
    assert saved()["library"] == {"C_100n": ["C", 0.01, 5e-10, 1e-7]}
    found = use("cst_pcb_info", project=path, search="c3")["components"]
    assert found == [dict(name="C3", part="C_100n", mounted=True, pins={"1": "VCC", "2": "GND"}, pins_found=2)]
    use("cst_pcb_solve", project=path)
    assert "No ports are defined" in finish_job()["error"]
    use("cst_pcb_power_integrity", project=path, ports=[dict(component="U1", pin="1")], reference_layers=["GND_1"])
    assert saved()["pi"] == dict(ports=[dict(comp="U1", pin1="1", pin2=None)], fmax=[2e9, ""], layers=["GND_1"])
    use("cst_pcb_solve", project=path)
    [item] = finish_job()["result"]["items"]
    curve = use("cst_pcb_results", project=path, item=item, max_points=2)
    assert curve["x"] == [1, 3] and curve["yim"] == [1, 3] and curve["total_points"] == 3
    report = board.with_name("rules.xls")
    assert use("cst_pcb_check_rules", project=path, report=str(report)) == dict(violations=3, report=str(report))


@pytest.mark.parametrize("tool, arguments, message", [
    ("cst_pcb_assign", dict(parts=dict(C9="x")), "no components C9"), ("cst_pcb_assign", {}, "Give parts"),
    ("cst_pcb_power_integrity", dict(ports=[dict(component="U9", pin="1")]), "no component U9"),
    ("cst_pcb_power_integrity", dict(ports=[dict(component="U1", pin="1")], reference_layers=["L7"]), "no layers L7"),
    ("cst_pcb_part", dict(name="C", kind="C"), "either values or a model")])
def test_wrong_board_requests_change_nothing(board, tool, arguments, message):
    before = board.read_text()
    with pytest.raises(RuntimeError, match=message):
        use(tool, project=str(board), **arguments)
    assert board.read_text() == before


def test_stop_ends_the_wait_for_a_board(board):
    use("cst_pcb_power_integrity", project=str(board), ports=[dict(component="U1", pin="1")])
    use("cst_pcb_part", project=str(board), name="jumper", kind="R", ohms=0)
    use("cst_pcb_solve", project=str(board), solver="3dfefd")
    time.sleep(1)
    job = use("cst_stop")
    assert job["state"] == "failed" and "CST can still be working" in job["error"]
    assert use("cst_pcb_info", project=str(board))["active_solver"] == "pi"


def test_broken_board_leaves_no_window_and_no_file(board, tmp_path):
    (tmp_path / "broken.brd").write_text("broken")
    with pytest.raises(RuntimeError, match="bad board"):
        use("cst_pcb_new", project=str(tmp_path / "new.cst"), layout=str(tmp_path / "broken.brd"))
    assert (tmp_path / "AMD64" / "python_cst_libraries" / "closed.txt").exists() and not (tmp_path / "new.cst").exists()


def test_board_into_the_3d_project(board, cst, tmp_path):
    request = dict(layout=str(tmp_path / "board.brd"), nets=["VCC"], ports=[dict(component="U1", pin="1")], reference_nets=["GND"])
    with pytest.raises(RuntimeError, match="cst_save_as first"):
        use("cst_import_pcb", **request)
    model = tmp_path / "antenna.cst"
    use("cst_save_as", path=str(model))
    model.write_text('{"microwave": true}')
    cst.project.path = str(model)[:-4]
    (tmp_path / "AMD64" / "python_cst_libraries" / "open.txt").write_text(str(model))
    assert use("cst_import_pcb", **request)["ports"] == 1
    assert json.loads(model.read_text())["imported"] == dict(nets=["GND", "VCC"], ports=[dict(pin="1", reference_nets=["GND"])])
    with pytest.raises(RuntimeError, match="no nets 5V"):
        use("cst_import_pcb", **request | dict(nets=["5V"]))
    library = tmp_path / "AMD64" / "python_cst_libraries"
    with pytest.raises(RuntimeError, match="not a PCB Studio project"):
        use("cst_pcb_info", project=str(model))
    assert not (library / "closed.txt").exists()  # the window of the user
    (library / "open.txt").unlink()
    with pytest.raises(RuntimeError, match="not a PCB Studio project"):
        use("cst_pcb_info", project=str(model))
    assert (library / "closed.txt").exists()


def test_board_tools_without_the_library_say_so(cst, tmp_path):
    (tmp_path / "b.cst").touch()
    with pytest.raises(RuntimeError, match="need the Python library"):
        use("cst_pcb_info", project=str(tmp_path / "b.cst"))


def test_rejected_history_step_is_an_error(cst):
    cst.project.accept = False
    with pytest.raises(RuntimeError, match="CST rejected AddToHistory.*cst_save_as to get the reason"):
        use("cst_units")


def test_errors_contain_what_cst_wrote_to_its_message_window(cst, monkeypatch, tmp_path):
    log = tmp_path / "Result" / "output.txt"
    log.parent.mkdir()
    log.write_text("ERROR:\nold trouble\n")
    cst.project.path = str(tmp_path)

    def refuse(caption, macro):
        with log.open("a") as file:
            file.write(f"{'_' * 60}\nWith Coil\n>>> Error text: (&H8000ffff) Please define a <a href='1.htm'>port</a>.\n(.Create)\n")
        return False
    monkeypatch.setattr(cst.project, "AddToHistory", refuse, raising=False)
    with pytest.raises(RuntimeError) as error:
        use("cst_units")
    assert str(error.value).endswith("CST's messages: Error text: (&H8000ffff) Please define a port. (.Create)")
    log.write_text("new\n")  # CST began a new, shorter log
    assert server.session.messages() == "new"


def test_every_solver_is_really_selected(cst):
    for solver in [*server.SOLVERS, "time domain"]:
        use("cst_solver_settings", solver=solver)
        assert cst.project.solver == server.SOLVERS[solver]
    use("cst_solver_settings", solver="electrostatic")
    use("cst_unit_cell", period_x=10, period_y=10)
    assert cst.project.solver == "HF Frequency Domain"


def test_a_solver_that_cst_does_not_select_is_an_error(cst):
    cst.project.not_licensed = ["HF Eigenmode"]
    with pytest.raises(RuntimeError, match="'HF Time Domain' is active"):
        use("cst_solver_settings", solver="eigenmode")


def test_a_refused_problem_type_never_reaches_the_history(cst):
    """In the history it would make CST crash at the next change."""
    cst.project.not_licensed = ["Mechanics"]
    with pytest.raises(RuntimeError, match="edition or license may not include it.*This problem type is not supported"):
        use("cst_solver_settings", solver="mechanics")
    assert cst.project.steps == []


def test_settings_that_a_solver_needs(cst):
    use("cst_solver_settings", solver="thermal transient", duration=2000)
    assert cst.project.steps[-1][1].endswith('\nThermalTDSolver.SimulationDuration "2000"')
    use("cst_solver_settings", solver="low frequency", frequencies=[0.001, 0.002])
    assert cst.project.steps[-1][1].count(".AddFrequency") == 2 and '.ValueScaling "peak"' in cst.project.steps[-1][1]
    for wrong in (dict(duration=1), dict(solver="low frequency time domain", frequencies=[1])):
        with pytest.raises(RuntimeError, match="applies only"):
            use("cst_solver_settings", **wrong)
    use("cst_mesh", mesh="tetrahedral")
    assert '"CellsPerWavelengthPolicy", "cellsperwavelength"' in cst.project.steps[-1][1]


def test_export_losses(cst):
    with pytest.raises(RuntimeError, match="found no losses"):
        use("cst_export_losses")
    cst.project.solved = 1
    assert use("cst_export_losses") == "Calculated 2 loss distributions"


def test_a_cable_project_that_cst_refuses(cst, monkeypatch):
    use("cst_release")
    monkeypatch.setattr(cst, "NewCS", lambda: None, raising=False)
    with pytest.raises(RuntimeError, match="may not include cable projects"):
        use("cst_new", kind="cable")


def test_delete_needs_an_existing_solid(cst):
    with pytest.raises(RuntimeError, match="no solid"):
        use("cst_delete_solid", solid="component1:ghost")


# --- solver


def test_solver_runs_in_the_background_and_blocks_other_work(cst):
    cst.project.solve_seconds = 1
    began = time.time()
    assert use("cst_solve")["state"] == "running"
    assert time.time() - began < 0.9
    for tool in ("cst_solve", "cst_rebuild", "cst_parameters", "cst_release"):
        with pytest.raises(RuntimeError, match="still busy with: solver run"):
            use(tool)
    assert use("cst_status")["job"]["state"] == "running"
    assert finish_job()["result"] == dict(s_parameters=[S11])
    assert cst.project.solved == 1


def test_failed_solver_run_is_reported(cst):
    cst.project.solve_result = False
    use("cst_solve")
    job = finish_job()
    assert job["state"] == "failed" and "CST rejected RunSolver" in job["error"]


def test_stuck_call_becomes_a_job_instead_of_a_queue(cst, monkeypatch):
    monkeypatch.setattr(cst.project, "Rebuild", lambda: time.sleep(1), raising=False)

    async def go():
        with pytest.raises(session_module.CSTError, match="open dialog"):
            await server.session.run("rebuild", cst.project.Rebuild, timeout=0.1)
        with pytest.raises(session_module.CSTError, match="still busy with: rebuild"):
            await server.session.run("other", lambda: None)
    asyncio.run(go())
    assert finish_job()["state"] == "finished"


def test_cancelled_call_becomes_a_job(cst):
    async def go():
        task = asyncio.create_task(server.session.run("slow", time.sleep, 0.5))
        await asyncio.sleep(0.1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert server.session.busy
    asyncio.run(go())


def test_sweep_compares_values_and_restores_the_parameter(cst):
    use("cst_set_parameter", name="L", value="28")
    use("cst_sweep", parameters=dict(L=[25, 28]))
    result = finish_job()["result"]
    assert [round(row["minimum"]["x"], 3) for row in result["rows"]] == [2.8, 2.5]
    assert cst.project.parameters["L"] == "28"


def test_sweep_restores_the_parameter_when_a_run_fails(cst):
    use("cst_set_parameter", name="L", value="28")
    cst.project.solve_result = False
    use("cst_sweep", parameters=dict(L=[25]))
    assert "error" in finish_job()["result"]["rows"][0]
    assert cst.project.parameters["L"] == "28"


def test_sweep_solves_every_combination(cst):
    use("cst_set_parameter", name="L", value="28")
    use("cst_set_parameter", name="W", value="L+10")
    use("cst_sweep", parameters=dict(L=[25, 28], W=[36, 38.5]))
    result = finish_job()["result"]
    assert [row["values"] for row in result["rows"]] == [
        dict(L=25, W=36), dict(L=25, W=38.5), dict(L=28, W=36), dict(L=28, W=38.5)]
    assert [round(row["minimum"]["x"], 3) for row in result["rows"]] == [2.8, 2.8, 2.5, 2.5]
    assert cst.project.parameters == dict(L="28", W="L+10") == result["restored"]
    with pytest.raises(RuntimeError, match="121 combinations"):
        use("cst_sweep", parameters=dict(L=list(range(1, 12)), W=list(range(1, 12))))
    use("cst_sweep", parameters=dict(L=[25], ghost=[1]))
    assert "no parameter ghost" in finish_job()["error"] and cst.project.parameters["L"] == "28"


def test_stopping_a_sweep(cst, monkeypatch, tmp_path):
    """cst_stop talks to CST's Python library in another process: here a small stand-in for that library."""
    package = tmp_path / "AMD64" / "python_cst_libraries" / "cst"
    package.mkdir(parents=True)
    (package / "__init__.py").touch()
    flag = tmp_path / "aborted"
    (package / "interface.py").write_text(f"""
def running_design_environments(): return [1]
class Model:
    def abort_solver(self): open({str(flag)!r}, "w").close()
class Project: model3d = Model()
class DesignEnvironment:
    connect = classmethod(lambda cls, pid: cls())
    def list_open_projects(self): return ["C:/other.cst", "C:/Work/Antenna.cst"]
    def get_open_project(self, name): return Project() if "Antenna" in name else None
""")
    monkeypatch.setattr(session_module, "installations", lambda: {"2025": dict(exe=str(tmp_path / "CST DESIGN ENVIRONMENT.exe"))})

    def solve():
        deadline = time.time() + 20
        while not flag.exists() and time.time() < deadline:
            time.sleep(0.05)
        return False
    monkeypatch.setattr(cst.project, "RunSolver", solve, raising=False)
    use("cst_set_parameter", name="L", value="28")
    use("cst_sweep", parameters=dict(L=[25, 26, 27]))
    result = use("cst_stop")["result"]
    assert len(result["rows"]) == 1 and result["stopped"] is True
    assert cst.project.parameters["L"] == "28"


def test_stopping_without_the_library_says_what_to_do(cst):
    assert use("cst_stop") == dict(state="none")
    cst.project.solve_seconds = 0.5
    use("cst_solve")
    with pytest.raises(RuntimeError, match="Stop the run in the CST window"):
        use("cst_stop")
    assert finish_job()["state"] == "finished"


def test_stop_never_reaches_a_later_job(cst, monkeypatch):
    """The first job ends while cst_stop is still talking to CST: nothing may start until it is done."""
    def slow_library_search():
        time.sleep(0.6)
        return {}
    cst.project.solve_seconds = 0.2

    async def go():
        first = await server.session.start("first", lambda: time.sleep(0.2) or "A")
        assert first["state"] == "running"
        monkeypatch.setattr(session_module, "installations", slow_library_search)
        stopping = asyncio.create_task(server.session.stop())
        await asyncio.sleep(0.4)
        with pytest.raises(session_module.CSTError, match="cst_stop is still talking"):
            await server.session.start("second", lambda: "B")
        assert (await stopping)["result"] == "A"
        await server.session.start("second", lambda: "B")
        assert not server.session.stopping
    asyncio.run(go())
    assert finish_job()["result"] == "B"


def test_stuck_call_cannot_be_stopped(cst):
    async def go():
        with pytest.raises(session_module.CSTError):
            await server.session.run("slow", time.sleep, 0.5, timeout=0.1)
        with pytest.raises(session_module.CSTError, match="cannot be stopped from here"):
            await server.session.stop()
    asyncio.run(go())


def test_sweep_keeps_its_rows_when_cst_breaks(cst, monkeypatch):
    use("cst_set_parameter", name="L", value="28")
    solve, runs = cst.project.RunSolver, []

    def fragile():
        runs.append(1)
        if len(runs) > 1:
            monkeypatch.setattr(cst.project, "Rebuild", broken, raising=False)
            broken()
        return solve()

    def broken():
        raise pywintypes.com_error(-2147023174, "The RPC server is unavailable.", None, None)
    monkeypatch.setattr(cst.project, "RunSolver", fragile, raising=False)
    use("cst_sweep", parameters=dict(L=[25, 26, 27]))
    result = finish_job()["result"]
    assert "minimum" in result["rows"][0] and ["error" in row for row in result["rows"]] == [False, True, True]
    assert result["restored"] is None and "should be 28" in result["restore_error"]


def test_sweep_refuses_results_of_older_runs(cst, monkeypatch):
    use("cst_set_parameter", name="L", value="28")
    monkeypatch.setattr(Tree, "GetResultIDsFromTreeItem", lambda self, item: ("3D:RunID:1",))
    use("cst_sweep", parameters=dict(L=[25]))
    assert "no run" in finish_job()["result"]["rows"][0]["error"]


def test_optimizer(cst):
    use("cst_set_parameter", name="L", value=28)
    use("cst_optimize", variables=[dict(parameter="L", minimum=26, maximum=32)],
        goals=[dict(target=-15, frequency=[2.3, 2.5])], algorithm="cma-es")
    result = finish_job()["result"]
    assert (result["before"], result["after"]) == (dict(L=28), dict(L=29))
    calls = cst.project.optimizer.calls
    assert ("SetGoalTarget", -15) in calls and ("SetGoalRange", 2.3, 2.5) in calls and ("SetMaxEval", 30, "CMAES") in calls
    with pytest.raises(RuntimeError, match="below maximum"):
        use("cst_optimize", variables=[dict(parameter="L", minimum=5, maximum=1)], goals=[{}])
    with pytest.raises(RuntimeError, match="needs a frequency"):
        use("cst_optimize", variables=[dict(parameter="L", minimum=1, maximum=5)], goals=[dict(operator="move min")])
    use("cst_optimize", variables=[dict(parameter="ghost", minimum=0, maximum=1)], goals=[{}])
    assert "no parameter ghost" in finish_job()["error"]


def test_an_optimizer_that_does_nothing_is_an_error(cst, monkeypatch):
    use("cst_set_parameter", name="L", value=28)
    monkeypatch.setattr(cst.project.optimizer, "Start", lambda: 1, raising=False)
    use("cst_optimize", variables=[dict(parameter="L", minimum=26, maximum=32)], goals=[{}])
    assert "did not run" in finish_job()["error"]


# --- schematic


def test_schematic(cst, tmp_path):
    use("cst_circuit_block", name="C1", type="CircuitBasic\\Capacitor", x=50000, y=50000, rotation=90)
    use("cst_circuit_set", block="C1", properties=dict(Capacitance=1.5))
    use("cst_circuit_port", number=1, x=49000, y=50000)
    use("cst_circuit_connect", start="port:1", end="C1:1")
    use("cst_circuit_task", name="SP", minimum=2, maximum=3)
    assert use("cst_circuit") == dict(
        blocks=[dict(name="C1", type="CircuitBasic\\Capacitor", pins=["1", "2"], properties=dict(Capacitance="1.5"))],
        ports=["1"], tasks=["SP"])
    assert cst.schematic.links == [(1, ("C1", "1"))] and cst.schematic.ports["1"]["impedance"] == 50
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_circuit_block", name="C1", type="Ground", x=1, y=1)
    with pytest.raises(RuntimeError, match="no Block 'R9'"):
        use("cst_circuit_connect", start="port:1", end="R9:1")
    with pytest.raises(RuntimeError, match="not a pin"):
        use("cst_circuit_connect", start="C1", end="port:1")
    use("cst_circuit_solve")
    assert finish_job()["state"] == "finished"
    exported = use("cst_circuit_export", task="SP", path=str(tmp_path / "matched.s1p"))
    assert exported["path"].endswith("matched.s1p") and exported["total_lines"] == 2
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_circuit_export", task="SP", path=str(tmp_path / "matched.s2p"))
    use("cst_circuit_delete", block="C1")
    assert use("cst_circuit")["blocks"] == []


def test_schematic_of_another_project_is_not_touched(cst):
    use("cst_circuit_block", name="R1", type="CircuitBasic\\Resistor", x=1, y=1)
    cst.active = Project()
    cst.active.path = "C:\\work\\other"
    with pytest.raises(RuntimeError, match="Another project is active"):
        use("cst_circuit_delete", block="R1")
    assert "R1" in cst.schematic.blocks


def test_touchstone_guard_takes_brackets_literally(cst, tmp_path):
    (tmp_path / "run[1].s1p").write_text("precious")
    use("cst_circuit_task", name="SP", minimum=2, maximum=3)
    use("cst_circuit_solve")
    finish_job()
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_circuit_export", task="SP", path=str(tmp_path / "run[1].s2p"))
    assert (tmp_path / "run[1].s1p").read_text() == "precious"


# --- more geometry, materials and sources


def test_material_file_with_other_vba_is_refused(cst, tmp_path):
    folder = tmp_path / "Library" / "Materials"
    folder.mkdir(parents=True)
    cst.project.install_path = str(tmp_path)
    for i, line in enumerate(['Shell "calc"', '.Epsilon "4" : Shell "calc"', '.Epsilon Shell("calc")']):
        (folder / f"bad{i}.mtd").write_text(f"[Definition]\n{line}\n")
        with pytest.raises(RuntimeError, match="does not run"):
            use("cst_load_material", name=f"bad{i}")


def test_refused_shapes_leave_nothing_behind(cst):
    with pytest.raises(RuntimeError, match="cst_material: ghost"):
        use("cst_brick", name="a", x=[0, 1], y=[0, 1], z=[0, 1], material="ghost")
    with pytest.raises(RuntimeError, match="cst_set_parameter: r"):
        use("cst_curve_ellipse", name="a", radius="r")
    assert cst.project.steps == []


def test_library_material_is_loaded_with_its_definition(cst, tmp_path):
    folder = tmp_path / "Library" / "Materials"
    folder.mkdir(parents=True)
    (folder / "FR-4 (lossy).mtd").write_text('[Description]\nx\n[Definition]\n.FrqType "all"\n.Epsilon "4.3"\n[Other]\n.Mu "9"\n')
    cst.project.install_path = str(tmp_path)
    assert use("cst_library_materials", search="fr-4") == dict(materials=["FR-4 (lossy)"], total=1)
    use("cst_load_material", name="FR-4 (lossy)")
    assert cst.project.steps[-1][1] == 'With Material\n.Reset\n.Name "FR-4 (lossy)"\n.FrqType "all"\n.Epsilon "4.3"\n.Create\nEnd With'
    use("cst_brick", name="board", x=[0, 1], y=[0, 1], z=[0, 1], material="FR-4 (lossy)")
    for name, message in (("FR-4 (lossy)", "already exists"), ("..\\secret", "no material")):
        with pytest.raises(RuntimeError, match=message):
            use("cst_load_material", name=name)


def test_curve_formula_still_needs_the_other_parameters(cst):
    with pytest.raises(RuntimeError, match="cst_set_parameter: r$"):
        use("cst_curve_formula", name="helix", x="r*cos(t)", y=0, z=0, t=[0, 1])


def test_components_and_curves_are_created_once(cst):
    for name in "ab":
        use("cst_brick", name=name, x=[0, 1], y=[0, 1], z=[0, 1])
        use("cst_curve_ellipse", name=name, radius=1)
    captions = [caption for caption, _ in cst.project.steps]
    assert captions.count("new component: component1") == captions.count("new curve: curve1") == 1
    assert use("cst_curves") == ["curve1"]


@pytest.mark.parametrize("tool, arguments, message", [
    ("cst_curve_points", dict(name="a", points=[[0, 0], [1, 1, 1]]), "same number"),
    ("cst_dispersive_material", dict(name="a", model="debye", coefficients=[1]), "relaxation time"),
    ("cst_dispersive_material", dict(name="a", model="table"), "two rows"),
    ("cst_plane_wave", dict(polarization="left circular"), "reference_frequency"),
    ("cst_solver_settings", dict(solver="eigenmode", accuracy_db=-30), "time domain"),
    ("cst_material", dict(name="a", youngs_modulus=1), "together"),
    ("cst_mechanical_load", dict(name="a", solid="a:b", face=[0, 0, 0], kind="traction", axes=""), "axes"),
    ("cst_potential", dict(name="a", solid="a:b", face=[0, 0, 0]), "no solid"),
    ("cst_farfield_cut", dict(item="Farfields\\a", step=7), "divisor"),
    ("cst_farfield_cut", dict(item="Farfields\\a", fixed="theta", angle=0), "single directions"),
    ("cst_face", dict(name="a"), "either solid and point"),
    ("cst_face", dict(name="a", solid="a:b"), "either solid and point"),
    ("cst_face", dict(name="a", solid="a:b", point=[0, 0, 0], profile="c:d"), "either solid and point"),
    ("cst_face", dict(name="a", solid="a:b", point=[0, 0, 0]), "no solid"),
    ("cst_plane_wave", dict(direction=[0, 0, -1], electric_field=[0, 0, 1]), "parallel"),
    ("cst_circuit_block", dict(name="a", type="Touchstone", x=1, y=1), "needs file"),
    ("cst_circuit_block", dict(name="a", type="Ground", x=1, y=1, properties=dict(R="1;2")), "R|expression|1;2"),
    ("cst_circuit_block", dict(name="a", type="Ground", x=1, y=1, properties=dict(R="ghost")), "cst_set_parameter: ghost"),
    ("cst_circuit_task", dict(name="a", minimum=3, maximum=2), "min, max"),
    ("cst_potential", dict(name="a", solid="a:b", face=[0, 0, "inf"]), "finite"),
])
def test_wrong_requests_are_refused(cst, tool, arguments, message):
    with pytest.raises(RuntimeError, match=message):
        use(tool, **arguments)
    assert cst.project.steps == []


def test_point_beside_the_face_is_refused(cst):
    use("cst_brick", name="a", x=[0, 1], y=[0, 1], z=[0, 1])
    with pytest.raises(RuntimeError, match="no face"):
        use("cst_potential", name="plus", solid="component1:a", face=[0, 0, 9])


def test_thermal_losses_need_the_other_project(cst, tmp_path):
    with pytest.raises(RuntimeError, match="no file"):
        use("cst_thermal_losses", path=str(tmp_path / "em.cst"), frequency=2.4)
    (tmp_path / "em.cst").touch()
    use("cst_thermal_losses", path=str(tmp_path / "em.cst"), frequency=2.4)
    assert '.FrequencyParameter "2.4"' in cst.project.steps[-1][1]


# --- results


def test_farfield_cut_goes_around_the_whole_plane(cst):
    cut = use("cst_farfield_cut", item="Farfields\\farfield (f=2.4) [1]", angle=90, step=30)
    assert cut["angles"][::3] == [0, 90, 180, 270, 360]
    assert cut["db"][::3] == [6.5, -2.5, -11.5, -2.5, 6.5]  # theta 0, 90, 180, then 90 and 0 on the other side
    assert cut["beam_width"] == 80
    assert use("cst_farfield", item="Farfields\\a", quantity="rcs")["total_rcs"] == 0.01
    assert use("cst_eigenmodes")[1] == dict(mode=2, frequency_hz=2e9, q=1000)


def test_s_parameters_give_resonance_and_bandwidth(cst):
    with pytest.raises(RuntimeError, match="no result"):
        use("cst_s_parameters")
    cst.project.solved = 1
    found = use("cst_s_parameters", max_points=11)
    assert found["minimum"] == dict(x=2.5, db=pytest.approx(-20))
    assert found["bands_below_threshold"][0]["width"] == pytest.approx(0.0432, abs=1e-3)
    assert len(found["x"]) == len(found["db"]) == 11 and found["total_points"] == 1001
    assert (found["x"][0], found["x"][-1]) == (2, 3)


def test_bands_at_the_edges():
    assert results.bands([1, 2, 3], [-20, 0, -20], -10) == [dict(start=1, stop=1.5, width=0.5), dict(start=2.5, stop=3, width=0.5)]
    assert results.bands([1, 2], [0, 0], -10) == []
    assert results.bands([1, 2], [-20, -20], -10) == [dict(start=1, stop=2, width=1)]


def test_result_tree_curve_farfield_and_screenshot(cst):
    cst.project.solved = 1
    assert use("cst_result_tree")["items"] == ["1D Results\\S-Parameters", S11]
    assert set(use("cst_result_1d", item=S11, max_points=5)) >= {"x", "yre", "yim"}
    assert use("cst_farfield", item="Farfields\\farfield (f=2.4) [1]")["maximum_db"] == 6.5
    with pytest.raises(RuntimeError, match="no tree item"):
        use("cst_farfield", item="nothing")

    async def shoot():
        async with Client(server.mcp) as client:
            return await client.call_tool("cst_screenshot", {})
    assert asyncio.run(shoot()).content[0].type == "image"


HEAT = "2D/3D Results\\Temperature"


def test_field_at_points(cst):
    found = use("cst_field_points", item=HEAT, points=[[0, 0, 1], [0, 0, 9]])
    assert found["values"][0] == dict(point=[0, 0, 1], real=[301, 0, 0], imaginary=[0, 0, 0], magnitude=301)
    assert found["values"][1]["error"] == "no value here"
    with pytest.raises(RuntimeError, match="outside the calculated space"):
        use("cst_field_points", item=HEAT, points=[[0, 0, 9]])


def test_field_extremes(cst):
    assert use("cst_field_extremes", item=HEAT) == dict(
        item=HEAT, maximum=dict(value=350, position=[1, 2, 3]), minimum=dict(value=293, position=[0, 0, 0]))


def test_missing_answers_are_not_read_as_zero(cst, monkeypatch):
    monkeypatch.setattr(cst.project, "GetFieldPlotMaximumPos", lambda *found: 350.0, raising=False)
    monkeypatch.setattr(cst.project, "GetFieldVector", lambda *found: True, raising=False)
    for tool, arguments in (("cst_field_extremes", {}), ("cst_field_points", dict(points=[[0, 0, 0]]))):
        with pytest.raises(RuntimeError, match="did not return the values"):
            use(tool, item=HEAT, **arguments)


def test_field_along_curve(cst):
    with pytest.raises(RuntimeError, match="no curve 'curve1'"):
        use("cst_field_along_curve", item=HEAT, curve="curve1")
    use("cst_curve_points", name="line", points=[[0, 0], [2, 0]])
    found = use("cst_field_along_curve", item=HEAT, curve="curve1", component="tangential", part="real", max_points=2)
    assert (found["x"], found["y"], found["total_points"]) == ([0, 2], [50, 70], 3)
    assert found["integral"] == dict(real=12, imaginary=-3)
    assert use("cst_field_along_curve", item=HEAT, curve="curve1")["integral"] == dict(real=12, imaginary=0)


def test_field_on_face(cst):
    use("cst_brick", name="box", x=[0, 1], y=[0, 1], z=[0, 1])
    use("cst_face", name="wall", solid="component1:box", point=[0, 0, 0])
    macro = cst.project.steps[-1][1]
    assert macro.startswith('Pick.ClearAllPicks\nPick.PickFaceFromPoint "component1:box", "0", "0", "0"\nWith Face')
    with pytest.raises(RuntimeError, match="no face"):
        use("cst_face", name="wall", solid="component1:box", point=[0, 0, 9])
    with pytest.raises(RuntimeError, match="no curve 'curve1'"):
        use("cst_face", name="area", profile="curve1:circle")
    use("cst_curve_ellipse", name="circle", radius=1)
    use("cst_face", name="area", profile="curve1:circle")
    assert '.Type "CoverCurve"' in cst.project.steps[-1][1]
    found = use("cst_field_on_face", item=HEAT, face="wall")
    assert found["integral"] == dict(real=50, imaginary=0) and found["area"] == 4
    assert found["maximum"] == dict(value=9, position=[1, 2, 3])
    assert found["minimum"] == dict(value=1, position=[4, 5, 6])
    assert use("cst_field_on_face", item=HEAT, face="wall", on_surface=True)["integral"]["real"] == 100
    with pytest.raises(RuntimeError, match="CST rejected CalculateIntegral"):
        use("cst_field_on_face", item=HEAT, face="ghost")


# --- files and connection


def test_files_are_never_overwritten(cst, tmp_path):
    use("cst_save_as", path=str(tmp_path / "a.cst"))
    use("cst_export_touchstone", path=str(tmp_path / "a.s1p"))
    use("cst_export_ascii", item=S11, path=str(tmp_path / "a.txt"))
    for tool, name, extra in (("cst_save_as", "a.cst", {}), ("cst_export_touchstone", "a.s1p", {}),
                              ("cst_export_ascii", "a.txt", dict(item=S11))):
        with pytest.raises(RuntimeError, match="already exists"):
            use(tool, path=str(tmp_path / name), **extra)
    assert use("cst_save") == "Saved"


@pytest.mark.parametrize("path", ["a.cst", r"\\server\share\a.cst", r"C:\a.txt", r"C:\no\such\folder\a.cst", r"C:\a.cst:stream.cst"])
def test_bad_paths(cst, path):
    with pytest.raises(RuntimeError):
        use("cst_save_as", path=path)


def test_new_project_is_not_saved_without_a_name(cst):
    with pytest.raises(RuntimeError, match="cst_save_as"):
        use("cst_save")


def test_attach_finds_an_older_running_version(cst, monkeypatch):
    def running(progid):
        if progid.endswith("2022"):
            return cst
        raise pywintypes.com_error(-2147221021, "Operation unavailable", None, None)
    monkeypatch.setattr(session_module.win32com.client, "GetActiveObject", running)
    use("cst_release")
    cst.quiet.clear()
    assert use("cst_attach")["version"] == "2022"
    assert cst.quiet == []  # a window that belongs to the user keeps its dialogs


def test_open_takes_the_project_it_asked_for(cst, tmp_path):
    file = tmp_path / "antenna.v1.cst"
    file.write_text("project")
    use("cst_release")
    cst.active = cst.project  # another session activates its own project meanwhile
    assert use("cst_open", path=str(file))["source"] == str(file)
    assert server.session.project is cst.opened[str(file)]
    use("cst_release")
    use("cst_open", path=str(file))  # open already, so CST only activates it
    assert server.session.project is cst.opened[str(file)]


def test_open_refuses_the_project_of_another_session(cst, tmp_path, monkeypatch):
    file = tmp_path / "antenna.cst"
    file.write_text("project")
    use("cst_release")
    monkeypatch.setattr(cst, "OpenFile", lambda path: None)
    with pytest.raises(RuntimeError, match="another project is active"):
        use("cst_open", path=str(file))
    assert use("cst_status")["connected"] is False


def test_closed_cst_is_reported(cst, monkeypatch):
    def gone():
        raise pywintypes.com_error(-2147023174, "The RPC server is unavailable.", None, None)
    monkeypatch.setattr(cst.project, "GetNumberOfParameters", gone, raising=False)
    assert use("cst_status")["responding"] is False
    with pytest.raises(RuntimeError, match="RPC server is unavailable"):
        use("cst_parameters")


def test_status_answers_even_when_cst_does_not(cst, monkeypatch):
    monkeypatch.setattr(server, "STATUS_TIMEOUT", 0.1)
    monkeypatch.setattr(cst.project, "GetNumberOfParameters", lambda: time.sleep(0.5), raising=False)
    status = use("cst_status")
    assert status["responding"] is False and status["job"]["job"] == "status check"


def test_text_instead_of_a_project_is_an_error(cst, monkeypatch):
    use("cst_release")
    monkeypatch.setattr(cst, "OpenFile", lambda path: None)
    monkeypatch.setattr(cst, "Active3D", lambda: "strange text", raising=False)
    with pytest.raises(session_module.CSTError, match="no active 3D project"):
        server.session.connect("open", "", "x")


def test_nothing_works_without_a_project(cst):
    use("cst_release")
    for tool in ("cst_parameters", "cst_solve", "cst_units"):
        with pytest.raises(RuntimeError, match="No project is connected"):
            use(tool)


# --- the server itself


def test_real_process_serves_the_tools_and_hides_free_vba():
    async def names(env):
        parameters = StdioServerParameters(command=sys.executable, args=["-m", "cst_studio_mcp"], env=env)
        async with Client(parameters) as client:
            return {tool.name for tool in (await client.list_tools()).tools}
    base = os.environ | dict(PYTHONPATH=str(server.Path(server.__file__).parents[1]))
    base.pop("CST_MCP_ALLOW_VBA", None)
    default = asyncio.run(names(base))
    assert "cst_solve" in default and "cst_run_vba" not in default
    assert asyncio.run(names(base | dict(CST_MCP_ALLOW_VBA="1"))) - default == {"cst_run_vba"}


# --- regressions


def test_touchstone_with_the_wrong_port_count_does_not_overwrite(cst, tmp_path):
    (tmp_path / "a.s1p").write_text("precious")
    with pytest.raises(RuntimeError, match="already exists"):
        use("cst_export_touchstone", path=str(tmp_path / "a.s2p"))
    assert (tmp_path / "a.s1p").read_text() == "precious"
    assert use("cst_export_touchstone", path=str(tmp_path / "b.s2p")).endswith("b.s1p")  # what CST really wrote


def test_two_exports_at_once_do_not_overwrite_each_other(cst, tmp_path):
    async def go():
        path = str(tmp_path / "a.txt")
        return await asyncio.gather(*(server.cst_export_ascii(S11, path) for _ in range(2)), return_exceptions=True)
    assert sorted(type(r).__name__ for r in asyncio.run(go())) == ["InvalidInput", "str"]


def test_waiting_for_a_job_returns_that_job(cst):
    async def go():
        await server.session.start("first", lambda: time.sleep(0.3) or "A")
        waiting = asyncio.create_task(server.cst_job(5))
        await asyncio.sleep(0.05)
        first = server.session.job
        first.future.add_done_callback(lambda _: setattr(server.session, "job", None))
        return await waiting
    assert asyncio.run(go())["result"] == "A"


def test_release_forgets_the_old_job(cst):
    use("cst_solve")
    finish_job()
    use("cst_release")
    assert use("cst_job") == dict(state="none")


def test_elapsed_time_counts_from_the_start_of_a_stuck_call(cst):
    async def go():
        with pytest.raises(session_module.CSTError):
            await server.session.run("slow", time.sleep, 0.6, timeout=0.3)
        return server.session.job_status()["elapsed_seconds"]
    assert asyncio.run(go()) >= 0.3
