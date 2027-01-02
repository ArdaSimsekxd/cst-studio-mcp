<p align="center">
  <img src="docs/images/cover.jpg" alt="cst-studio-mcp. Describe a model in plain words. Your AI assistant builds it in CST. A patch antenna with its radiation pattern.">
</p>

<p align="center">
  <a href="https://github.com/ArdaSimsekxd/cst-studio-mcp/actions/workflows/test.yml"><img src="https://github.com/ArdaSimsekxd/cst-studio-mcp/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/Python-3.11+-2B4A73" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/Windows-only-2B4A73" alt="Windows only">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-2B4A73" alt="MIT license"></a>
</p>

An [MCP server](https://modelcontextprotocol.io) for CST Studio Suite. It lets Claude and other AI assistants design
antennas, run RF and electromagnetic simulations, and read the results.

> "Design a 2.4 GHz patch antenna on 1.6 mm FR4, then tune the length until S1,1 is centred."

![You ask for a 2.4 GHz patch antenna. The AI builds the model with the CST tools. CST compares patch lengths from 28 to 32 mm and finds that 30 mm fits 2.4 GHz.](docs/images/flow.jpg)

<sub>The pictures on this page show what such models and results look like. They were made with Python, not with CST.</sub>

> [!IMPORTANT]
> This is an early version. Antennas, circuits, static fields and heat were tried in the CST Studio Suite 2026
> Learning Edition. Cables, boards, mechanics and particle solvers were not: that edition
> [does not include them](docs/guide.md#learning-edition).
> Start with the [check](#check-your-cst-version), and please report what you see.

## What it can do

<table>
<tr>
<td width="50%" valign="top"><img src="docs/images/antennas.jpg" alt="Surface current on a patch antenna at 2.4 GHz"><br><b>Antennas</b><br>Ports, far fields, surface currents</td>
<td width="50%" valign="top"><img src="docs/images/shapes.jpg" alt="Electric field of a wave that leaves a horn antenna"><br><b>3D shapes and waves</b><br>Solids, curves, horns, coils, STEP files</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/images/circuits.jpg" alt="Schematic of a band-pass filter with its S-parameters"><br><b>Circuits</b><br>Schematics and S-parameters, Touchstone export</td>
<td width="50%" valign="top"><img src="docs/images/cables.jpg" alt="Cut-open cable harness with twisted pairs, coaxial cables and a braided shield"><br><b>Cables</b><br>Wires, coax, twisted pairs, SPICE export</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/images/boards.jpg" alt="Voltage drop on the supply plane of a circuit board"><br><b>Circuit boards</b><br>Power integrity and design rules</td>
<td width="50%" valign="top"><img src="docs/images/heat.jpg" alt="Temperature in a heat sink on a hot chip"><br><b>Heat and force</b><br>Temperature, losses, mechanical loads</td>
</tr>
<tr>
<td width="50%" valign="top"><img src="docs/images/particles.jpg" alt="Electrons that gain energy in a cavity"><br><b>Particles</b><br>Beams, tracking, wakefields</td>
<td width="50%" valign="top"><img src="docs/images/results.jpg" alt="Polar plot of a far field in two planes"><br><b>Results</b><br>Curves, field values, pictures, sweeps</td>
</tr>
</table>

There are 127 tools. See the [full list](docs/tools.md).

## Install

You need Windows, Python 3.11 or newer, and CST Studio Suite with a license.

```powershell
git clone https://github.com/ArdaSimsekxd/cst-studio-mcp.git
cd cst-studio-mcp
python -m venv .venv
.venv\Scripts\pip install .
```

Then connect it to Claude Code:

```powershell
claude mcp add cst-studio -- C:\path\to\cst-studio-mcp\.venv\Scripts\cst-studio-mcp.exe
```

<details>
<summary>Claude Desktop and other clients</summary>

Add this to the MCP configuration:

```json
{
  "mcpServers": {
    "cst-studio": {
      "command": "C:\\path\\to\\cst-studio-mcp\\.venv\\Scripts\\cst-studio-mcp.exe"
    }
  }
}
```

</details>

## Check your CST version

This builds a small antenna in CST, tries nearly all other tools, and prints `ok` or `FAIL` for each step.
Use an existing, empty folder.

```powershell
.venv\Scripts\python scripts\smoke_test.py C:\work\smoke --solve
```

`--solve` also runs solvers, which uses your license. Add `--board C:\path\to\board.brd` to test the board tools.
A `FAIL` after the antenna can also mean that your license or edition lacks that module.

## Good to know

- Existing files stay as they are. Only `cst_save` and the board tools replace one: the project that they work on.
- Solver runs use your license. Keep your client's confirmation on for them.
- CST projects can contain macros. Open only files that you trust.

The [guide](docs/guide.md) covers cables, boards, long runs, safety and limits.

## Development

```powershell
pip install -e .[dev]
pytest
```

The tests need Windows, but not CST.

## License

[MIT](LICENSE). This is an independent project, not affiliated with or endorsed by Dassault Systèmes.
