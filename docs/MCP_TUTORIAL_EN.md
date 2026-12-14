# MCP example project: 2.45 GHz patch antenna

**Goal:** a complete example project created, checked, simulated and evaluated
exclusively through the VisualopenEMS MCP server.

**Project:** `examples/mcp_tutorial/patch_2g45/`  
**Template:** `patch` (probe-fed patch antenna)  
**Substrate:** FR4, `eps_r=4.4`, `h=1.6 mm`  
**Frequency range:** 2.15 to 2.75 GHz, target 2.45 GHz  
**Tools:** 17 MCP tools, stdio, `.venv-mcp`

> The bundled project contains a short 300-timestep run. It is deliberately a
> **first pass**, not a tuned antenna design: S11 only reaches −7.21 dB and the
> run does not converge. That makes the MCP diagnosis easy to follow. A
> production design needs a different patch length, feed position and timestep
> budget.

---

## 1. Prerequisites

- VisualopenEMS 0.23.1 or newer (the headless tutorial also runs on 0.23.0)
- `.venv-mcp` with `requirements-mcp.txt`, openEMS/CSXCAD and easyMesh
- An allowed project folder, here `examples/mcp_tutorial`

Start the server:

```text
tools\visualopenems_mcp.bat --allow-root C:\...\VisualOpenEMS\examples\mcp_tutorial
```

Or directly:

```text
.venv-mcp\Scripts\python.exe -m app.mcp ^
  --allow-root C:\...\VisualOpenEMS\examples\mcp_tutorial
```

Clients can also start the server themselves. The tutorial scripts do that
over stdio and set `PYTHONPATH` to the repository.

---

## 2. Create the project

Inspect the patch template first:

```json
{"tool": "voems_template_list"}
```

The `patch` template exposes:

| Parameter | Unit | Example |
|---|---|---|
| `f0` | GHz | 2.45 |
| `bandwidth` | GHz | 0.6 |
| `eps_r` | – | 4.4 |
| `thickness` | mm | 1.6 |
| `patch_width` | mm | 38.0 |
| `patch_length` | mm | 29.0 |
| `feed_pos` | mm | -7.0 |
| `feed_r` | Ohm | 50 |

Create it over MCP:

```json
{
  "tool": "voems_project_create",
  "arguments": {
    "project_dir": "examples/mcp_tutorial/patch_2g45",
    "name": "patch_2g45",
    "template": "patch",
    "parameters": {
      "f0": 2.45,
      "bandwidth": 0.6,
      "eps_r": 4.4,
      "thickness": 1.6,
      "patch_width": 38.0,
      "patch_length": 29.0,
      "feed_pos": -7.0
    }
  }
}
```

Result of the real run:

```text
project_id:  e4f44986499a4dfcbaa9f356a9d892c8
revision:    sha256:0d6411dbc1b071c0
preflight:   ok
primitives:  3 (ground, substrate, patch)
ports:       1 (in1, lumped, 50 ohm, z direction)
mesh:        2.15–2.75 GHz, high preset
```

The project file is:

```text
examples/mcp_tutorial/patch_2g45/patch_2g45.fcsim.json
```

Read the state:

```json
{
  "tool": "voems_project_get",
  "arguments": {
    "sections": ["meta", "ports", "mesh", "sim", "primitives"]
  }
}
```

The important parts are port `in1` and the primitives `ground`, `substrate`
and `patch`.

---

## 3. Preview a change, then apply it

For a fast demo run, relax the stop criterion. Preview first:

```json
{
  "tool": "voems_project_patch",
  "arguments": {
    "operations": [
      {"op": "set_sim", "fields": {"end_criteria": 0.01}}
    ],
    "dry_run": true,
    "title": "Faster tutorial stop criterion"
  }
}
```

The real diff:

```text
Proposal: Faster tutorial stop criterion

1. set_sim
   end_criteria: 0.01
```

Apply with the preview revision:

```json
{
  "tool": "voems_project_patch",
  "arguments": {
    "operations": [
      {"op": "set_sim", "fields": {"end_criteria": 0.01}}
    ],
    "base_revision": "sha256:0d6411dbc1b071c0",
    "dry_run": false,
    "title": "Faster tutorial stop criterion"
  }
}
```

New revision: `sha256:8afdede8ec7b7514`.

The pattern matters: **preview with `dry_run=true`**, inspect diff and
preflight, then apply with `base_revision` and `dry_run=false`. This detects
concurrent edits.

---

## 4. Build and check the mesh

```json
{
  "tool": "voems_mesh_validate",
  "arguments": {
    "level": "build",
    "include_suggestions": true
  }
}
```

Result of the real run:

```text
cells_total:        128296
axes:               79 x 58 x 28 cells
critical cells:     4 suggestions
smallest cell:      0.25 mm (z)
```

`level="structural"` runs only the preflight without easyMesh.

---

## 5. Fast setup build without a solver

To check only CSX and mesh:

```json
{
  "tool": "voems_simulation_run",
  "arguments": {
    "confirm": true,
    "mode": "setup_only",
    "commit": true,
    "label": "tutorial setup"
  }
}
```

It returns synchronously, starts no openEMS solver and writes `csx.xml`,
`setup.json` and `setup_report.txt` into `runs/<run_id>/`.

The bundled project contains the short solver run below instead, so the result
tools can be demonstrated as well.

---

## 6. Short solver run

```json
{
  "tool": "voems_simulation_run",
  "arguments": {
    "confirm": true,
    "path": "examples/mcp_tutorial/patch_2g45/patch_2g45.fcsim.json",
    "max_timesteps": 300,
    "label": "MCP tutorial quick run"
  }
}
```

The run is asynchronous:

```text
job_id: job-20261211-235144-387198
state:  running
```

Poll the status:

```json
{
  "tool": "voems_job_status",
  "arguments": {
    "job_id": "job-20261211-235144-387198",
    "wait_s": 60,
    "include_log": false
  }
}
```

The real 300-step run took about 5 minutes and ended with:

```text
state:        done
exit_code:    0
verdict:      warning
headline:     not converged (max timesteps); 2 warning(s)
```

The run was committed as an immutable folder:

```text
examples/mcp_tutorial/patch_2g45/runs/job-20261211-235144-387198/
```

---

## 7. Summarise the results

```json
{
  "tool": "voems_results_summary",
  "arguments": {
    "job_id": "job-20261211-235144-387198",
    "include_nf2ff": true,
    "include_series": false
  }
}
```

Key values from the real run:

| Value | Result |
|---|---|
| `verdict` | `warning` |
| `trust` | `use with care` |
| `converged` | `false` |
| `S11 min` | **−7.21 dB at 2.15 GHz** |
| `-10 dB band` | none in 2.15–2.75 GHz |
| `cells_total` | 136,880 |
| `timesteps` | 300 |
| `NF2FF` | present, but not reliable for a non-converged run |

This is a realistic first pass: the antenna resonates too low and is not
matched. The MCP diagnosis explains why.

![S11 of the short tutorial run](images/mcp_tutorial_s11.png)

---

## 8. Diagnosis

```json
{
  "tool": "voems_diagnose_run",
  "arguments": {
    "job_id": "job-20261211-235144-387198",
    "include_fixes": true
  }
}
```

The real run reported:

- `max_ts_reached`: 300 timesteps were not enough for the end criterion.
- `not_converged`: fields were still changing when the run stopped.
- `no_match`: S11 never reaches −10 dB.
- `engine_warning`: the NF2FF box is less than λ/4 above the geometry.

The fix proposal raises `sim.max_timesteps` to 200,000. For a better match,
also vary `patch_length` and `feed_pos`, for example with separate patch
projects or a project variable exposed to an MCP sweep.

The diagnosis returns ready-to-use `patch_operations` for the timestep fix.

---

## 9. Export

```json
{
  "tool": "voems_results_export",
  "arguments": {
    "job_id": "job-20261211-235144-387198",
    "format": "csv"
  }
}
```

Creates:

```text
examples/mcp_tutorial/patch_2g45/runs/job-20261211-235144-387198/exports/sparams.csv
```

Other formats: `touchstone`, `json`, `png`, `report`.

---

## 10. Knowledge search

The local documentation is available over MCP too:

```json
{
  "tool": "voems_knowledge_search",
  "arguments": {
    "query": "lumped port PML end criteria",
    "limit": 3
  }
}
```

The answer contains cited hits with path, line range and excerpt. It is
read-only and needs no network.

---

## 11. Project layout

```text
examples/mcp_tutorial/
  run_tutorial.py
  patch_2g45/
    patch_2g45.fcsim.json
    runs/
      job-20261211-235144-387198/
        manifest.json
        project_copy.json
        csx.xml
        sim_log.txt
        report.json
        report.txt
        sparams/
          sparams.json
          sparams.s1p
          sparams.png
        nf2ff/
          nf2ff.json
          nf2ff_summary.png
        exports/
          sparams.csv
        fields/
          Et_substrate_slice.png
```

Large solver HDF5/NPZ intermediates were removed from the repository; the
report, CSX, S-parameters and exports remain, so the MCP result tools still
work.

---

## 12. Reproduce it

Fast path without a solver:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset
```

Full 300-step run:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset --run
```

Alternatively, double-click `examples\mcp_tutorial\run_tutorial.bat`. Without
arguments the batch runs the fast setup with `--reset`; arguments are passed
through, for example `run_tutorial.bat --reset --run`.

The script starts the MCP server over stdio, creates the project, applies the
patch, builds the mesh and optionally runs the solver. `--reset` recreates the
sample project; the bundled 300-step run is replaced by the new run.

---

## 13. Watch it in the running GUI

The second tutorial script drives the running GUI through the local live
bridge. You can watch the project, Mesh Viewer, solver log and S-parameters
while the script works.

1. Start VisualopenEMS (or let the script start `dist\VisualOpenEMS.exe` if it
   exists) and open **Settings → MCP (AI control)**. Enable *MCP server and GUI
   control* and *Allow MCP clients to control this running window* (both are
   off by default). The red **MCP ACTIVE** badge must be visible.
2. Run:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_gui_tutorial.py --reset
```

Even easier: double-click `examples\mcp_tutorial\run_gui_tutorial.bat`.
Without arguments the batch uses `--reset`; other options such as
`--steps 300` or `--pause 2` are passed through.

The flow:

- MCP creates a **new** project `patch_2g45_gui` and opens it with `live=true`.
- An MCP patch sets `end_criteria=0.01`, the short-run `max_timesteps` and
  `run_check_mode="warn"`; the GUI reloads the saved change automatically.
  The pre-run check logs its warnings instead of opening a dialog the bridge
  would have to wait for.
- The bridge starts **Build Mesh** in the GUI and then shows the Mesh Viewer.
- The bridge starts **Run Simulation**. The solver log and progress run in the
  GUI window; the script waits for the run to finish.
- The bridge commits the staged run and shows the S-parameter tab.
- MCP then reads the summary, diagnosis and CSV export.

The script pauses briefly between steps (`--pause`, default 1 s). The
300-step run takes a few minutes depending on the machine. It creates a
separate project and leaves the headless sample `patch_2g45` untouched.

The GUI must have no unsaved changes and no open modal dialog. The bridge
reports the reason otherwise (`busy`, `staged_results`, `modal_dialog`). The
GUI tutorial needs the bridge actions from VisualopenEMS 0.23.1 or newer.

---

## 14. Safety and limits

- Writes have no effect without `dry_run=false`.
- Solver runs require `confirm=true`.
- One run per project; concurrent runs return `E_BUSY`.
- Results become the active project run only after a successful commit.
- The 300-step run is a demonstration. A robust design needs more timesteps,
  a tuned patch length/feed position and a larger NF2FF margin.
- The live GUI bridge and HTTP/SSE transports are optional; the tutorial works
  fully headless.

The complete tool reference is in `MCP_INTEGRATION_EN.md`; installation and
operation are in `MCP_PROTOTYPE_EN.md`.
