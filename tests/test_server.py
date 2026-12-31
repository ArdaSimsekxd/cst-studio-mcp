import asyncio
import os
import re
import sys
import time

import pytest
import pywintypes
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from cst_studio_mcp import results, server, session as session_module, vba
from fake_cst import App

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
    monkeypatch.setattr(server, "session", session_module.Session())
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
    macros = dict(cst.project.steps)
    assert macros["define frequency range"] == 'Solver.FrequencyRange "2", "3"'
    assert macros["boolean subtract: component1:a, component1:b"] == 'Solid.Subtract "component1:a", "component1:b"'
    cylinder = macros["define cylinder: component1:a"]
    assert '.Xrange "0", "5"' in cylinder and '.Ycenter "1"' in cylinder and "Xcenter" not in cylinder
    assert macros["define extrude: component1:e"].count(".LineTo") == 3
    assert '.Name "farfield (f=2.4)"' in macros["define monitor: farfield (f=2.4)"]
    for macro in macros.values():
        assert not macro.startswith("With") or macro.endswith("End With")
        for line in macro.splitlines():
            assert re.fullmatch(r'(With \w+|End With|\s*[.\w]+( "[^"]*"(, "[^"]*")*)?)', line), line


def test_rejected_history_step_is_an_error(cst):
    cst.project.accept = False
    with pytest.raises(RuntimeError, match="CST rejected AddToHistory"):
        use("cst_units")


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
    use("cst_sweep", parameter="L", values=[25, 28])
    result = finish_job()["result"]
    assert [round(row["minimum"]["x"], 3) for row in result["rows"]] == [2.8, 2.5]
    assert cst.project.parameters["L"] == "28"


def test_sweep_restores_the_parameter_when_a_run_fails(cst):
    use("cst_set_parameter", name="L", value="28")
    cst.project.solve_result = False
    use("cst_sweep", parameter="L", values=[25])
    assert "error" in finish_job()["result"]["rows"][0]
    assert cst.project.parameters["L"] == "28"


# --- results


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
