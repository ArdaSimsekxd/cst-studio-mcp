# cst-studio-mcp

An [MCP](https://modelcontextprotocol.io) server that lets AI assistants such as Claude build, simulate and
evaluate models in CST Studio Suite. It controls the CST installation on your own computer through COM.

> "Design a 2.4 GHz patch antenna on 1.6 mm FR4, show me the model, then tune the length until S1,1 is centred."

**Status: early version.** The automated tests run against a simulated CST. The CST calls were checked against
the CST 2024 VBA reference and open-source CST projects (the schematic calls only against older documentation, the
cable calls against the 2022 and 2026 references, the board calls against CST's Python library of 2026), but this
version has not yet been run against a real CST installation.
Run the [smoke test](#check-it-with-your-cst-version) first, and please report the result with your CST version.

This is an independent project. It is not affiliated with or endorsed by Dassault Systèmes.

## Requirements

- Windows
- CST Studio Suite with a valid license
- Python 3.11 or newer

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

This builds a small patch antenna in CST, then projects that try nearly all other tools, and prints `ok` or `FAIL` for
each step. Use an existing, empty folder. `--solve` also runs solvers, which uses a license. A `FAIL` after the antenna
can also mean that your license lacks that module. To test the board tools too, add `--board C:\path\to\board.brd`.

```powershell
.venv\Scripts\python scripts\smoke_test.py C:\work\smoke --solve
```

## Tools

| Area | Tools |
|---|---|
| Project | `cst_status` `cst_new` `cst_open` `cst_attach` `cst_save` `cst_save_as` `cst_release` |
| Parameters | `cst_parameters` `cst_set_parameter` `cst_delete_parameter` `cst_rebuild` |
| Setup | `cst_units` `cst_frequency_range` `cst_boundary` `cst_background` `cst_solver_settings` `cst_mesh` `cst_mesh_info` `cst_wcs` |
| Materials | `cst_materials` `cst_material` `cst_change_material` `cst_library_materials` `cst_load_material` `cst_dispersive_material` |
| Geometry | `cst_brick` `cst_cylinder` `cst_cone` `cst_sphere` `cst_torus` `cst_polygon` `cst_boolean` `cst_transform` `cst_solids` `cst_delete_solid` `cst_import_step` |
| Curves | `cst_curves` `cst_curve_points` `cst_curve_ellipse` `cst_curve_arc` `cst_curve_formula` `cst_delete_curve` |
| Solids from curves | `cst_extrude_curve` `cst_sweep_curve` `cst_loft` `cst_trace` `cst_revolve` |
| Edges and walls | `cst_round_edges` `cst_chamfer_edges` `cst_shell` `cst_thicken_sheet` |
| Ports and monitors | `cst_waveguide_port` `cst_discrete_port` `cst_delete_port` `cst_lumped_element` `cst_monitor` `cst_probe` |
| Waves | `cst_plane_wave` `cst_unit_cell` |
| Static fields | `cst_potential` `cst_magnet` `cst_coil` |
| Heat and mechanics | `cst_heat_source` `cst_temperature_source` `cst_thermal_surface` `cst_thermal_boundary` `cst_thermal_losses` `cst_mechanical_load` |
| Particles and wakefields | `cst_particle_source` `cst_particle_settings` `cst_particle_beam` `cst_wake_impedance` |
| Solver | `cst_solve` `cst_job` `cst_stop` `cst_sweep` `cst_optimize` |
| Results | `cst_result_tree` `cst_result_1d` `cst_s_parameters` `cst_farfield` `cst_farfield_cut` `cst_eigenmodes` `cst_screenshot` `cst_export_ascii` `cst_export_touchstone` |
| Field values | `cst_field_points` `cst_field_extremes` `cst_field_along_curve` `cst_face` `cst_field_on_face` |
| Schematic | `cst_circuit` `cst_circuit_block` `cst_circuit_set` `cst_circuit_delete` `cst_circuit_port` `cst_circuit_connect` `cst_circuit_task` `cst_circuit_solve` `cst_circuit_export` |
| Cable Studio | `cst_cables` `cst_cable_material` `cst_cable_wire` `cst_cable_coax` `cst_cable_nodes` `cst_cable_bundle` `cst_cable_from_curve` `cst_cable_ground` `cst_cable_delete` `cst_cable_import` |
| Cable calculation | `cst_cable_settings` `cst_cable_solve` `cst_cable_export` `cst_cable_impedance` |
| PCB Studio | `cst_pcb_new` `cst_pcb_info` `cst_pcb_fix_stackup` `cst_pcb_part` `cst_pcb_assign` `cst_pcb_power_integrity` `cst_pcb_solve` `cst_pcb_results` `cst_pcb_check_rules` |
| Board in 3D | `cst_import_pcb` |

There is also a prompt, `design_patch_antenna`, that guides a complete patch design.

Dimensions can be numbers or expressions with project parameters, such as `"-W/2"`. With expressions,
`cst_set_parameter`, `cst_sweep` and `cst_optimize` change the geometry.

### Cables

Start with `cst_new` and `kind="cable"`. Set nodes, define cable types and lay them along the nodes as a bundle.
`cst_cable_solve` builds the transmission line model. Its cable ends then appear in the schematic, where the
`cst_circuit` tools add loads and sources. `cst_cable_export` writes the model as a SPICE circuit.

### Boards

The `cst_pcb` tools work on a PCB Studio project, which has its own file and CST window. Pass its path to each of them.
They save the project after each change, including changes that you made in the CST window. `cst_import_pcb` puts a
layout into the open 3D project instead. All of them use the Python library that comes with CST.

## How long runs work

`cst_solve`, `cst_sweep`, `cst_optimize`, `cst_circuit_solve`, `cst_cable_solve` and `cst_pcb_solve` return at once, and
`cst_job` reports the state. While CST is solving, other commands are refused and not queued, so a client that times out
and tries again cannot start a second simulation.

CST accepts no other COM commands while it solves. So `cst_stop` uses the Python library that comes with newer CST
versions, from its installation folder. If that library is missing or does not work, `cst_stop` says so, and you can stop
the run in the CST window. It cannot stop `cst_cable_solve`. For the board tools it only ends the waiting: stop the solver
itself in the CST window.

## Safety

- Files are never overwritten, except by `cst_save`, which saves the open project, and by the `cst_pcb` tools, which save
  their project after each change.
- The server never closes your CST window. `cst_release` disconnects and leaves it open. The board tools close only a
  window that they have just opened themselves, if the project in it could not be made or opened.
- Names, expressions and paths are checked before they become CST macros.
- Tools that delete or combine parts of the model, save over the project file or start the solver are marked as
  destructive, so that clients can ask you first. Changing a parameter or a material assignment is not.
  Keep that confirmation on for the tools that start a solver (listed above), because they use your license.
- CST projects can contain macros. Open only files that you trust.

`cst_run_vba` runs any VBA code, for CST features without a tool of their own. VBA can also reach your files and
start programs, so this tool is off by default. To turn it on, set the environment variable `CST_MCP_ALLOW_VBA=1`
for the server.

## Limits

- One 3D or cable project at a time, with the schematic that belongs to it.
- `cst_attach` works only if CST has registered its window with Windows, and if CST and the MCP client run with the
  same rights. If it finds nothing, use `cst_open`.
- Far-field efficiencies are returned as CST reports them.
- The field value tools read any 2D or 3D field, such as the electric field, the temperature or the stress, in the units
  that CST uses. They do not read particle trajectories: write those to a file with `cst_export_ascii`.
- Draw curves and faces for field values before the solver run. A later change of the model can delete the results.
- The optimizer works on S-parameters. For other goals, compare values with `cst_sweep`.
- Wakefield: the length of the calculated wake has no documented command. Set it in CST, in the settings of the
  wakefield solver, if the default does not fit.
- Cables: there are no tools for connectors, junctions, cable groups and current monitors.
- Boards: there are tools for power integrity and the rule check. Set up signal integrity in CST. Board files can only
  be read, not drawn.

## Development

```powershell
pip install -e .[dev]
pytest
```

The tests do not need CST, but they need Windows.

## License

[MIT](LICENSE)
