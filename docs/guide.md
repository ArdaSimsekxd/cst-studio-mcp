# Guide

Details that the [README](../README.md) leaves out. All tools are listed in [tools.md](tools.md).

## What has been checked

The automated tests run against a simulated CST. The CST calls were checked against the CST 2024 VBA reference and
open-source CST projects, with these exceptions:

- Schematic calls: only against older documentation.
- Cable calls: against the 2022 and 2026 references.
- Board calls: against CST's Python library of 2026.

These parts were also run in a real CST, the CST Studio Suite 2026 Learning Edition: geometry, a patch antenna with its
results and exports, a waveguide, a lumped element, a plane wave, a circuit, the choice of ports,
adaptive mesh, the sweep and the optimizer, electrostatic,
magnetostatic, low frequency and stationary current fields, and steady state and transient heat with imported losses.

Not run in a real CST: cables, boards, mechanics, particle and wakefield solvers, eigenmodes, unit cells, STEP files and
`cst_stop`.

## Learning Edition

The free Learning Edition works with this server, within its own limits:

- Solvers: time domain, frequency domain, low frequency (frequency domain), static and thermal. CST does not run the others.
- At most 100,000 hexahedral or 20,000 tetrahedral mesh cells. Check with `cst_mesh_info` before solving.
- No cable projects, no periodic or unit cell boundaries, and no CAD files.
- No Python library, so `cst_stop` and the board tools do not work. Stop a run in the CST window.

## When CST refuses something

CST writes its reason to its message window and, once the project is saved, to a file. The tools add that reason to their
error. So save the project early with `cst_save_as`.

## Ports, monitors and mesh

- `cst_excitation` chooses the ports that the solver excites. Fewer ports save time, but only their S-parameters exist.
- `cst_monitor` takes `stop` and `samples` for several frequencies at once.
- `cst_adaptive_mesh` refines the mesh until the S-parameters no longer change. Each pass has more cells: in the
  Learning Edition, start with a coarse mesh and few passes, or a later pass fails at the cell limit, and CST then gives
  no reason. `cst_mesh_info` shows the cells of the refined mesh.

## Other solvers

CST groups its solvers in problem types. `cst_solver_settings` selects both. Choose the solver before the mesh, because
another problem type can change the mesh. Some solvers need one more setting before the first run:

- Transient heat: `duration`.
- Low frequency: `frequencies`.

To heat a model with the losses of an antenna or another electromagnetic project:

1. In that project, set `efield` and `hfield` monitors, solve, and call `cst_export_losses` and `cst_save`.
2. In the thermal project, with the same geometry, call `cst_thermal_losses` with the path of the first one.

## Parameters

Dimensions can be numbers or expressions with project parameters, such as `"-W/2"`. With expressions,
`cst_set_parameter`, `cst_sweep` and `cst_optimize` change the geometry.

`cst_sweep` solves every combination of the values that you give, for example `{"L": [28, 29], "W": [36, 38]}` is four
simulations. 100 is the limit.

## Cables

Start with `cst_new` and `kind="cable"`. This needs a CST edition with Cable Studio. Set nodes, define cable types and lay them along the nodes as a bundle.
`cst_cable_solve` builds the transmission line model. Its cable ends then appear in the schematic, where the
`cst_circuit` tools add loads and sources. `cst_cable_export` writes the model as a SPICE circuit.

## Boards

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
- The optimizer works on S-parameters. For other goals, compare values with `cst_sweep`. If it ends without a change, read
  `messages` in its result: `max_evaluations` may be too low, or the start may already be the best point.
- Wakefield: the length of the calculated wake has no documented command. Set it in CST, in the settings of the
  wakefield solver, if the default does not fit.
- Cables: there are no tools for connectors, junctions, cable groups and current monitors.
- Boards: there are tools for power integrity and the rule check. Set up signal integrity in CST. Board files can only
  be read, not drawn.
