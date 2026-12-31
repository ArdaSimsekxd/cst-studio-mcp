# cst-studio-mcp

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants such as Claude build, simulate and
evaluate models in CST Studio Suite. It controls the CST installation on your own computer through COM.

> "Design a 2.4 GHz patch antenna on 1.6 mm FR4, show me the model, then tune the length until S1,1 is centred."

**Status: early version.** The automated tests run against a simulated CST. The CST calls were checked against
open-source CST projects, but this version has not yet been run against a real CST installation.
Run the [smoke test](#check-it-with-your-cst-version) first, and please report the result with your CST version.

This is an independent project. It is not affiliated with or endorsed by Dassault Systèmes.

## Requirements

- Windows
- CST Studio Suite with a valid license
- Python 3.10 or newer

## Install

```powershell
git clone https://github.com/ArdaSimsekxd/cst-studio-mcp.git
cd cst-studio-mcp
python -m venv .venv
.venv\Scripts\pip install .
```

For Claude Code:

```powershell
claude mcp add cst-studio -- C:\path\to\cst-studio-mcp\.venv\Scripts\cst-studio-mcp.exe
```

For Claude Desktop and other clients, add this to the MCP configuration:

```json
{
  "mcpServers": {
    "cst-studio": {
      "command": "C:\\path\\to\\cst-studio-mcp\\.venv\\Scripts\\cst-studio-mcp.exe"
    }
  }
}
```

## Check it with your CST version

This builds a small patch antenna in CST, calling most of the tools, and prints `ok` or `FAIL` for each step.
Use an existing, empty folder. `--solve` also runs the solver, which uses a license.

```powershell
.venv\Scripts\python scripts\smoke_test.py C:\work\smoke --solve
```

## Tools

| Area | Tools |
|---|---|
| Project | `cst_status` `cst_new` `cst_open` `cst_attach` `cst_save` `cst_save_as` `cst_release` |
| Parameters | `cst_parameters` `cst_set_parameter` `cst_delete_parameter` `cst_rebuild` |
| Setup | `cst_units` `cst_frequency_range` `cst_boundary` `cst_background` `cst_solver_settings` `cst_mesh` `cst_mesh_info` |
| Materials | `cst_materials` `cst_material` `cst_change_material` |
| Geometry | `cst_brick` `cst_cylinder` `cst_cone` `cst_sphere` `cst_torus` `cst_polygon` `cst_boolean` `cst_transform` `cst_solids` `cst_delete_solid` `cst_import_step` |
| Ports and monitors | `cst_waveguide_port` `cst_discrete_port` `cst_delete_port` `cst_lumped_element` `cst_monitor` |
| Solver | `cst_solve` `cst_job` `cst_sweep` |
| Results | `cst_result_tree` `cst_result_1d` `cst_s_parameters` `cst_farfield` `cst_screenshot` `cst_export_ascii` `cst_export_touchstone` |

There is also a prompt, `design_patch_antenna`, that guides a complete patch design.

Dimensions can be numbers or expressions with project parameters, such as `"-W/2"`. With expressions,
`cst_set_parameter` and `cst_sweep` change the geometry.

## How long runs work

`cst_solve` and `cst_sweep` return at once, and `cst_job` reports the state. While CST is solving, other commands
are refused and not queued, so a client that times out and tries again cannot start a second simulation.
To stop a run, use the CST window: CST accepts no other COM commands while it solves.

## Safety

- Files are never overwritten, except by `cst_save`, which saves the open project.
- The server never closes CST. `cst_release` disconnects and leaves the window open.
- Names, expressions and paths are checked before they become CST macros.
- Tools that delete or combine parts of the model, save over the project file or start the solver are marked as
  destructive, so that clients can ask you first. Changing a parameter or a material assignment is not.
  Keep that confirmation on for `cst_solve` and `cst_sweep`, which use your license.
- CST projects can contain macros. Open only files that you trust.

`cst_run_vba` runs any VBA code, for CST features without a tool of their own. VBA can also reach your files and
start programs, so this tool is off by default. To turn it on, set the environment variable `CST_MCP_ALLOW_VBA=1`
for the server.

## Limits

- Only 3D (Microwave Studio) projects, one project at a time.
- `cst_attach` works only if CST has registered its window with Windows, and if CST and the MCP client run with the
  same rights. If it finds nothing, use `cst_open`.
- Far-field efficiencies are returned as CST reports them.
- There are no tools for CST's own optimizer, for Design Studio schematics or for thermal and particle solvers.

## Development

```powershell
pip install -e .[dev]
pytest
```

The tests do not need CST, but they need Windows.

## License

[MIT](LICENSE)
