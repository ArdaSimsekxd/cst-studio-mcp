"""Builds a 2.4 GHz patch antenna in a real CST, to check the server against your CST version.

    python scripts/smoke_test.py C:\\work\\smoke           builds the model, saves it, takes a picture
    python scripts/smoke_test.py C:\\work\\smoke --solve   also runs the solver (uses a license)

The folder must exist and must not contain files of an earlier run. CST stays open afterwards.
"""
import argparse
import asyncio
import base64
from pathlib import Path

from mcp import Client

from cst_studio_mcp import server

MODEL = [
    ("cst_new", {}),
    ("cst_units", {}),
    *(("cst_set_parameter", dict(name=name, value=value)) for name, value in
      dict(W=38, L=29.5, h=1.6, sub=60, feed=7).items()),
    ("cst_material", dict(name="FR4_test", epsilon=4.3, tan_d=0.02, tan_d_frequency=2.4)),
    ("cst_brick", dict(name="ground", x=["-sub/2", "sub/2"], y=["-sub/2", "sub/2"], z=[0, 0])),
    ("cst_brick", dict(name="substrate", x=["-sub/2", "sub/2"], y=["-sub/2", "sub/2"], z=[0, "h"], material="FR4_test")),
    ("cst_brick", dict(name="patch", x=["-W/2", "W/2"], y=["-L/2", "L/2"], z=["h", "h"])),
    ("cst_frequency_range", dict(minimum=2, maximum=3)),
    ("cst_background", {}),
    ("cst_boundary", {}),
    ("cst_solver_settings", dict(accuracy_db=-30)),
    ("cst_mesh", dict(cells_per_wavelength=10)),
    ("cst_discrete_port", dict(number=1, start=[0, "-feed", 0], end=[0, "-feed", "h"])),
    ("cst_monitor", dict(field="farfield", frequency=2.4)),
    ("cst_parameters", {}),
    ("cst_materials", {}),
    ("cst_solids", {}),
    ("cst_set_parameter", dict(name="L", value=29)),
    ("cst_mesh_info", {}),
]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=lambda p: Path(p).resolve(strict=True))
    parser.add_argument("--solve", action="store_true")
    options = parser.parse_args()
    if any(options.folder.glob("smoke.*")):
        raise SystemExit(f"{options.folder} has files of an earlier run. Use an empty folder.")
    failed = []

    async with Client(server.mcp) as client:
        async def step(tool: str, arguments: dict) -> dict | None:
            result = await client.call_tool(tool, arguments)
            if result.content and result.content[0].type == "image":
                (options.folder / "smoke.png").write_bytes(base64.b64decode(result.content[0].data))
                answer = "saved as smoke.png"
            else:
                answer = result.content[0].text if result.content else ""
            bad = result.is_error or (result.structured_content or {}).get("state") == "failed"
            print("FAIL" if bad else "ok  ", tool, " ".join(answer.split())[:300], flush=True)
            if bad:
                failed.append(tool)
            return result.structured_content

        for tool, arguments in MODEL:
            await step(tool, arguments)
            if tool == "cst_new" and failed:
                raise SystemExit("CST did not start, so nothing else was tried.")
        await step("cst_save_as", dict(path=str(options.folder / "smoke.cst")))
        await step("cst_screenshot", {})
        if options.solve:
            await step("cst_solve", {})
            while (await step("cst_job", dict(wait_seconds=30)) or {}).get("state") == "running":
                pass
            await step("cst_result_tree", {})
            await step("cst_s_parameters", dict(max_points=5))
            await step("cst_farfield", dict(item="Farfields\\farfield (f=2.4) [1]"))
            await step("cst_export_touchstone", dict(path=str(options.folder / "smoke.s1p")))
            await step("cst_export_ascii", dict(item="1D Results\\S-Parameters\\S1,1", path=str(options.folder / "smoke.txt")))
            await step("cst_save", {})
        await step("cst_release", {})
    raise SystemExit(f"Failed: {', '.join(failed)}" if failed else 0)


asyncio.run(main())
