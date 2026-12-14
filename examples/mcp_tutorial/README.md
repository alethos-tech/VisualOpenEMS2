# MCP tutorial: 2.45 GHz patch antenna

This folder contains a complete project created through the VisualopenEMS MCP
server:

- `patch_2g45/patch_2g45.fcsim.json` - project definition
- `patch_2g45/runs/job-20261211-235144-387198/` - short 300-step example run
  (report, CSX, S-parameters, CSV export, preview images)
- `run_tutorial.py` - reproducible stdio MCP client (headless)
- `run_gui_tutorial.py` - watchable GUI-driven client using the live bridge
- `run_tutorial.bat` / `run_gui_tutorial.bat` - double-click launchers for
  both scripts (no arguments runs the fast path with `--reset`)

Fast rebuild without a solver:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset
```

Full 300-step demo run:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset --run
```

Watch it in the running GUI (start VisualopenEMS first, then enable
**Settings → MCP (AI control)** and the live bridge; both are off by default
and the red **MCP ACTIVE** badge must be visible):

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_gui_tutorial.py --reset
```

The GUI tutorial deliberately runs only 300 timesteps. It therefore sets the
project's pre-run check to *Warn in log and continue*, so the quick run logs
the short-run warnings in the GUI instead of waiting on the interactive
pre-run dialog.

Documentation:

- [German](../../docs/MCP_TUTORIAL_DE.md)
- [English](../../docs/MCP_TUTORIAL_EN.md)
- [MCP prototype German](../../docs/MCP_PROTOTYPE_DE.md)
- [MCP prototype English](../../docs/MCP_PROTOTYPE_EN.md)

The bundled run is a first-pass design, not a tuned antenna. It demonstrates
the MCP workflow and diagnosis: S11 reaches -7.21 dB at 2.15 GHz, does not
reach -10 dB, and the run is not converged after 300 timesteps.
