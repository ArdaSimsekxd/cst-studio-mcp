<p align="center">
  <img src="docs/images/cover.png" alt="cst-studio-mcp. Describe a model in plain words. Your AI assistant builds it in CST. Drawing of a patch antenna with its radiation pattern.">
</p>

<p align="center">
  <a href="https://github.com/ArdaSimsekxd/cst-studio-mcp/actions/workflows/test.yml"><img src="https://github.com/ArdaSimsekxd/cst-studio-mcp/actions/workflows/test.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/Python-3.11+-0E4A3B" alt="Python 3.11 or newer">
  <img src="https://img.shields.io/badge/Windows-only-0E4A3B" alt="Windows only">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-D08A4E" alt="MIT license"></a>
</p>

An [MCP](https://modelcontextprotocol.io) server that connects Claude and other AI assistants to CST Studio Suite.
Ask for a model, and the assistant builds it, simulates it and reads the results.

> "Design a 2.4 GHz patch antenna on 1.6 mm FR4, then tune the length until S1,1 is centred."

![You ask: "Tune the patch length for 2.4 GHz." The AI picks the tool and calls cst_optimize. CST does the work on your computer, with your own license.](docs/images/flow.png)

> [!IMPORTANT]
> This is an early version. Its tests pass against a simulated CST, but it has not been run on a real one yet.
> Start with the [check](#check-your-cst-version), and please report what you see.

## What it can do

<table>
<tr>
<td width="25%" align="center" valign="top"><img src="docs/images/antennas.svg" width="72" alt=""><br><b>Antennas</b><br>Ports, far fields, S&#8209;parameters</td>
<td width="25%" align="center" valign="top"><img src="docs/images/shapes.svg" width="72" alt=""><br><b>3D shapes</b><br>Solids, curves, horns, coils, STEP files</td>
<td width="25%" align="center" valign="top"><img src="docs/images/circuits.svg" width="72" alt=""><br><b>Circuits</b><br>Schematics with R, L, C and Touchstone export</td>
<td width="25%" align="center" valign="top"><img src="docs/images/cables.svg" width="72" alt=""><br><b>Cables</b><br>Wires, coax, bundles, SPICE export</td>
</tr>
<tr>
<td width="25%" align="center" valign="top"><img src="docs/images/boards.svg" width="72" alt=""><br><b>Circuit boards</b><br>Power integrity and design rules</td>
<td width="25%" align="center" valign="top"><img src="docs/images/heat.svg" width="72" alt=""><br><b>Heat and force</b><br>Temperature, losses, mechanical loads</td>
<td width="25%" align="center" valign="top"><img src="docs/images/particles.svg" width="72" alt=""><br><b>Particles</b><br>Beams, tracking, wakefields</td>
<td width="25%" align="center" valign="top"><img src="docs/images/results.svg" width="72" alt=""><br><b>Results</b><br>Curves, field values, pictures, sweeps</td>
</tr>
</table>

There are 124 tools. See the [full list](docs/tools.md).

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
A `FAIL` after the antenna can also mean that your license lacks that module.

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
The pictures are drawings, not CST output.
