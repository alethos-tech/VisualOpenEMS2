# VisualopenEMS MCP Server — Prototype

**Runnable prototype with the full tool catalogue, solver, import and evaluation**

Status: Phase 0, Phase 1 and the Phase 2 tools for import, mesh, sweep, export, setup-only, read-only, job persistence, Touchstone evaluation, the live bridge and knowledge search implemented and tested
Date: 11 December 2026
Python: 3.11 (separate `.venv-mcp`)

---

## 1. What works

The prototype implements Phase 0, Phase 1 and the main Phase 2 features from
`docs/MCP_INTEGRATION_EN.md`. It runs headless, imports no Qt and starts no GUI.
A complete, reproducible example project is in `MCP_TUTORIAL_EN.md`.

| Tool | Purpose | Status |
|---|---|---|
| `voems_template_list` | list templates and parameters | done |
| `voems_project_create` | create a project from a template or blank | done |
| `voems_project_open` | open and activate a project, optionally live in the GUI | done |
| `voems_bridge_status` | read the running GUI bridge status | done |
| `voems_knowledge_search` | search local OpenEMS/VisualopenEMS documentation | done |
| `voems_project_get` | read project state | done |
| `voems_project_patch` | structured change, preview by default | done |
| `voems_geometry_import` | import STL/OBJ/STEP/FCStd/CST/Gerber/KiCad/ODB++ | done |
| `voems_mesh_validate` | preflight and optional easyMesh build | done |
| `voems_mesh_refine` | automatic or manual grid lines | done |
| `voems_simulation_run` | start an openEMS run or build the setup (CSX/mesh) | done |
| `voems_sweep_run` | variable/phase sweep as one job | done |
| `voems_solidcraft_sweep` | plan/run a Solidcraft parameter sweep | done |
| `voems_job_status` | read status, progress, log and result | done |
| `voems_job_cancel` | cancel a run | done |
| `voems_results_summary` | summarise report, S-parameters and NF2FF | done |
| `voems_results_export` | export Touchstone/CSV/JSON/PNG/report | done |
| `voems_diagnose_run` | deterministic run diagnosis | done |

This makes the following possible:

- create a project from one of seven templates or as a blank project
- open and activate existing projects, optionally read-only
- read and change variables, materials, primitives, ports, mesh and solver
- change the project with diff, preflight and revision checks
- import STL, OBJ, STEP/STP, FCStd, mesh manifests, CST packages, Gerber/Excellon, KiCad boards and ODB++ product models (optional add-on), optionally copied into the project
- structural mesh validation and easyMesh build with critical cells
- automatic gap-refine suggestions and manual grid lines
- real openEMS runs with status, progress and cancellation
- persistent job metadata: finished jobs remain reachable by job ID after a server restart
- variable and phase sweeps as one job with per-point status
- commit the run under `<project>/runs/<run_id>/` and update the project result pointer
- `mode="setup_only"`: build CSX and mesh without starting the solver, with `csx.xml`, `setup.json` and `setup_report.txt`
- read-only projects (`read_only=true`) where all write tools answer with `E_READ_ONLY`
- live bridge to the running GUI: read its status, open a project with `live=true`, and reload it automatically after successful writes
- local cited knowledge search over openEMS/CSXCAD sources and the VisualopenEMS documentation, without network access
- per-port S-parameters, transmission, VSWR and trust verdict, also from Touchstone-only runs without `sparams.json`
- NF2FF gain, direction and efficiency
- export as Touchstone, CSV, JSON, PNG or report (also per sweep point)
- automatic removal of old uncommitted `setup_only` staging folders on the next setup build
- deterministic diagnosis with evidence and applicable fix proposals
- read older flat runs too (for example `work/branchline_coupler`)

Not included yet:

- no automatic saving of live patches in the GUI (the user saves there)
- no full remote control of all GUI functions (status, open, reload, snapshot and project patches are covered)
- no authentication for HTTP/SSE or team operation
- no automatic resume of a solver run after a server restart

---

## 2. Installation

The MCP server needs its own environment. **Do not** install it into the
WinPython environment used by the app: the MCP SDK pulls newer versions of
`pydantic`, `starlette`, `anyio` and `httpx` that can conflict with the
packages installed there.

```text
cd C:\Users\istra\Documents\claude_ps\VisualOpenEMS
python -m venv .venv-mcp
.venv-mcp\Scripts\python -m pip install -r requirements-mcp.txt
```

For templates, `level="build"` and DLL discovery, also install the local
openEMS/CSXCAD wheels and easyMesh:

```text
.venv-mcp\Scripts\python -m pip install ^
  C:\openEMS\python\CSXCAD-0.6.3-cp311-cp311-win_amd64.whl ^
  C:\openEMS\python\openEMS-0.0.36-cp311-cp311-win_amd64.whl

.venv-mcp\Scripts\python -m pip install .\third_party\easyMesh4openEMS
```

For the tests:

```text
.venv-mcp\Scripts\python -m pip install pytest
```

The wheels must match Python 3.11 (`cp311`). With another Python version, use
the matching wheels.

---

## 3. Running

Directly from the repository:

```text
.venv-mcp\Scripts\python -m app.mcp --allow-root C:\EM\Projects
```

Or through the launcher:

```text
tools\visualopenems_mcp.bat --allow-root C:\EM\Projects
```

A project can be opened directly:

```text
tools\visualopenems_mcp.bat --allow-root C:\EM\Projects ^
  --project C:\EM\Projects\patch_2g45\patch_2g45.fcsim.json
```

Important:

- **MCP is off by default.** Enable **Settings → MCP (AI control)** in
  VisualopenEMS first; otherwise the server exits with code 3. `--force` is a
  development/tutorial override. While the GUI live bridge is active, a red
  **MCP ACTIVE** badge and `[MCP ACTIVE]` in the window title show it.
- `--allow-root` may be repeated.
- Without `--allow-root`, the current working directory is used.
- The server logs to `stderr`. `stdout` belongs exclusively to the MCP protocol; nothing else may be printed there.
- `--log-level DEBUG` shows the MCP messages and helps during setup.
- The solver uses the **Simulation Python** configured in the app (`app_settings.json`). If that path is empty or invalid, `voems_simulation_run` returns `E_ENGINE`.
- Job metadata defaults to `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`. Change it with `--job-dir <folder>` or `VISUALOPENEMS_MCP_JOB_DIR`; disable persistence with `--no-job-persistence`.
- The GUI publishes its bridge endpoint in `%LOCALAPPDATA%\VisualOpenEMS\gui-bridge.json`. The MCP server finds it automatically; `--no-gui-bridge` disables detection.
- Transport: `--transport stdio` (default), `http` (streamable HTTP at `/mcp`) or `sse` (at `/sse`); `--host`/`--port` apply to HTTP/SSE. HTTP/SSE have no built-in authentication and should stay on `127.0.0.1`.

---

## 4. Client configuration

### Claude Desktop

`claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "visualopenems": {
      "command": "C:\\Users\\istra\\Documents\\claude_ps\\VisualOpenEMS\\tools\\visualopenems_mcp.bat",
      "args": ["--allow-root", "C:\\EM\\Projects"]
    }
  }
}
```

### Claude Code

```text
claude mcp add visualopenems -- ^
  "C:\Users\istra\Documents\claude_ps\VisualOpenEMS\tools\visualopenems_mcp.bat" ^
  --allow-root "C:\EM\Projects"
```

### Cursor and VS Code

`.cursor/mcp.json` or the client's MCP configuration:

```json
{
  "mcpServers": {
    "visualopenems": {
      "command": "C:\\Users\\istra\\Documents\\claude_ps\\VisualOpenEMS\\tools\\visualopenems_mcp.bat",
      "args": ["--allow-root", "C:\\EM\\Projects"]
    }
  }
}
```

The launcher sets `PYTHONPATH` to the repository and starts the venv. This
makes the server independent of the client's working directory.

If a client does not start `.bat` files: set `command` to
`.venv-mcp\Scripts\python.exe`, `args` to
`["-m", "app.mcp", "--allow-root", "..."]` and `env` to
`{"PYTHONPATH": "<repository>"}`.

---

## 5. Tools

Every answer uses the same envelope:

```json
{
  "ok": true,
  "project_id": "8f14e45fceea167a",
  "revision": "sha256:4b1c9e7a2d30",
  "data": {},
  "warnings": [],
  "next_actions": ["voems_mesh_validate"]
}
```

Error:

```json
{
  "ok": false,
  "error": {
    "code": "E_PATH_OUTSIDE_ROOT",
    "message": "Path is outside the allowed roots: ...",
    "hint": "Pass --allow-root for the project folder when starting the server."
  }
}
```

Important error codes: `E_PATH_OUTSIDE_ROOT`, `E_PROJECT_NOT_FOUND`,
`E_PROJECT_EXISTS`, `E_TEMPLATE`, `E_SCHEMA`, `E_VALIDATION`, `E_CONFLICT`,
`E_PREFLIGHT`, `E_CONFIRMATION_REQUIRED`, `E_BUSY`, `E_ENGINE`, `E_MESH`,
`E_IMPORT`, `E_FORMAT`, `E_FREECAD`, `E_JOB_NOT_FOUND`, `E_JOB_FINISHED`,
`E_NO_RESULTS`, `E_RUN_NOT_FOUND`, `E_UNSUPPORTED`, `E_INTERNAL`.

### 5.1 `voems_template_list`

Read-only. Returns the templates `patch`, `yagi`, `pcb_filter`, `pcb_bandpass`,
`hairpin`, `gps_patch` and `wr62` with parameters, units, defaults and ranges.

### 5.2 `voems_project_create`

Parameters: `project_dir`, `name`, `template`, `parameters`, `overrides`,
`set_active`, `live`.

With `live=true`, the server also opens the new project in the running GUI
when the bridge is reachable and the GUI has no unsaved changes, staged
results or active work.

Template parameters typically use **GHz, mm and ohm**. After creation, all
project fields use **mm and Hz**.

A blank project is expected to have preflight errors (no active port, no
geometry); this is not a tool failure.

### 5.3 `voems_project_get`

Parameters: `path`, `sections`, `primitive_names`, `max_primitives`.

Default sections: `meta`, `variables`, `ports`, `mesh`, `sim`, `results`.
Further sections: `materials`, `primitives`, `assignments`, `dumps`, `nf2ff`,
`boundary`, `sweep`, `notes`.

Without `path` the active project is used. A path opens and activates another
project. With `live=true` the tool reads the running GUI's unsaved in-memory
state; `data.live` contains `source`, `dirty`, `busy`, `signature` and
`title`. The GUI must have the same project open, otherwise `E_GUI_PROJECT`.

### 5.4 `voems_project_patch`

Parameters: `operations`, `path`, `base_revision`, `dry_run`, `title`,
`summary`, `assumptions`, `risk`, `save`, `live`.

- `dry_run=true` is the default: diff and preflight, but no write.
- `dry_run=false` saves atomically and returns the new revision.
- `base_revision` detects external changes and returns `E_CONFLICT`.
- Operations are all-or-nothing.
- `live=true` reads the unsaved GUI state, applies the patch to a copy and,
  with `dry_run=false, save=false`, writes it back to GUI memory, not to
  disk. The GUI shows it as unsaved; the user saves.
- `live=true` requires `save=false`; `save=true` returns `E_SCHEMA`.
- A signature protects against concurrent GUI changes between snapshot and
  apply (`E_CONFLICT` when the state moved).
- After a live patch, `voems_project_get` without `live=true` still reads the
  **file** on disk; use `live=true` for the GUI state.
- `save=false` without `live` remains unsupported headlessly (`E_UNSUPPORTED`).

Example:

```json
{
  "operations": [
    {
      "op": "set_variable",
      "name": "L",
      "value": 29.0
    },
    {
      "op": "set_mesh",
      "fields": {"cells_per_wavelength": 20.0}
    }
  ],
  "base_revision": "sha256:4b1c9e7a2d30",
  "dry_run": true
}
```

### 5.5 `voems_mesh_validate`

Parameters: `path`, `level`, `include_suggestions`, `target_frequency_hz`.

- `level="structural"`: fast preflight, no mesh build.
- `level="build"`: easyMesh build in a temporary directory. Returns `mesh.cells_total`, `mesh.timing`, `report_lines` and `suggestions` (critical cells). **No** openEMS solver is started.
- `include_suggestions=false` suppresses the critical-cell list.

### 5.6 `voems_simulation_run`

Parameters: `confirm`, `path`, `mode`, `threads`, `end_criteria`,
`max_timesteps`, `cleanup`, `commit`, `label`, `force`.

- `confirm=true` is required; otherwise `E_CONFIRMATION_REQUIRED`.
- Preflight errors block the run unless `force=true`.
- `mode="full"` starts the solver and returns immediately with `job_id` and `run_id`.
- `mode="setup_only"` builds only CSX and mesh, starts no solver and returns synchronously. The reply contains `run_dir`, `csx_xml`, `cells_total`, `timing`, `report_lines` and `committed`; the run folder also holds `setup.json` and `setup_report.txt`.
- With `setup_only`, `threads`, `end_criteria`, `max_timesteps` and `cleanup` are ignored (warning).
- `threads`, `end_criteria` and `max_timesteps` override the project settings for a `full` run.
- `commit=true` (default) commits a successful run to `<project>/runs/<run_id>/` and updates `project.results`. A setup-only commit records status `setup` there.
- With `commit=false`, a `setup_only` result stays under `<project>/staging/setup-.../` and is not referenced by the project. Before the next `setup_only` build the server automatically removes all old `setup-*` staging folders of that project (with a warning); the newest one remains until then.
- `cleanup` is ignored in Phase 1 (warning); artifacts are kept.
- A successful commit updates `project.results` and therefore the project
  revision; re-read the project before further patches.

### 5.7 `voems_job_status`

Parameters: `job_id`, `wait_s`, `include_log`, `log_lines`.

- `wait_s` is a long poll from 0 to 120 seconds.
- Returns `state`, `progress` (percent, timestep, energy, runtime, ETA), optionally the log tail and the result summary when finished.
- States: `queued`, `running`, `cancelling`, `done`, `failed`, `cancelled`.
- Finished jobs are stored in the server's state folder (default `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`, override with `--job-dir` or `VISUALOPENEMS_MCP_JOB_DIR`). `voems_job_status` and the result tools with `job_id` therefore work after a restart. The most recent 200 job records are kept.
- If the server stopped while a job was running, the server checks on the next start whether the run was already committed under `<project>/runs/<job_id>/`. If so, the job is restored from the run manifest (`done`, or `failed` for a partial sweep). Otherwise it is marked `failed` with "Server restarted before the job finished". The solver is not resumed.
- `--no-job-persistence` disables persistence and returns to pure in-memory jobs.
- Very short runs may not print per-timestep lines; progress then jumps to 100 % at the end.

### 5.8 `voems_job_cancel`

Parameters: `job_id`, `grace_s`.

- Aborts the solver process and deletes the staging folder.
- A cancelled run is not committed and does not appear as a result.
- If the job has already finished — including a persisted job after a restart — `E_JOB_FINISHED` is returned.

### 5.9 `voems_results_summary`

Parameters: `path`, `job_id`, `run_id`, `frequency_range_hz`, `ports`,
`include_nf2ff`, `include_series`.

- Without `run_id`/`job_id`: the active run, else the latest committed run, else an older flat run in the project folder.
- `run_id` wins over `job_id`.
- Returns `verdict`, `trust`, `converged`, `facts`, `balance`, `match`, per-port S-parameters, transmission, NF2FF and artifacts.
- `frequency_range_hz` and `ports` filter the S-parameter evaluation.
- `include_series=false` is the default; full data stays in `sparams.json`/Touchstone and `nf2ff.json`.
- Touchstone-only runs without `sparams.json` are parsed internally (`.sNp`, RI/MA/DB, Hz to GHz); summary, diagnosis and export therefore work without scikit-rf in `.venv-mcp`.
- A setup-only run returns `E_NO_RESULTS`; result tools need a solver run. The mesh report is in `<run_dir>/setup_report.txt`.

### 5.10 `voems_diagnose_run`

Parameters: `path`, `job_id`, `run_id`, `include_fixes`.

- Deterministic diagnosis without an AI provider.
- Returns `verdict`, `headline`, `issues` with evidence and fix proposals.
- Each fix contains `patch_operations` that can be passed directly to `voems_project_patch`.
- Without a run, only project checks are performed (`verdict: unknown`).
- A setup-only run returns `E_NO_RESULTS` with a pointer to `setup_report.txt`.

### 5.11 `voems_project_open`

Parameters: `path`, `set_active`, `read_only`, `live`.

- Opens a project file or a folder containing exactly one `.fcsim.json`.
- `set_active=false` reads the project without changing the active one.
- `live=true` also opens the project in the running GUI. The bridge refuses when the GUI has unsaved changes, staged results, an active simulation/mesh build or an open modal dialog; the tool still succeeds with a warning explaining the reason.
- `read_only=true` marks the project as read-only. `voems_project_patch`, `voems_geometry_import`, `voems_mesh_refine`, `voems_simulation_run`, `voems_sweep_run` and `voems_solidcraft_sweep` then answer with `E_READ_ONLY`, including for `dry_run=true`.
- Read tools (`voems_project_get`, `voems_mesh_validate`, `voems_results_summary`, `voems_diagnose_run`, `voems_results_export`) remain allowed.
- `read_only=false` clears the lock; newly created projects are never read-only.

### 5.12 `voems_geometry_import`

Parameters: `source_path`, `path`, `format`, `options`, `dry_run`.

- Formats: `auto`, `stl`, `obj`, `step`/`stp`, `fcstd`, `json` (mesh manifest), `cst` (package folder/ZIP), `gerber` (folder/ZIP/single file), `kicad` (`.kicad_pcb`) and `odbpp` (ODB++ product-model folder/ZIP/tar with `matrix/matrix`; aliases `odb++`, `odb`; folders/ZIPs are auto-detected, pass `format="odbpp"` for tar/tar.gz). ODB++ uses the optional add-on installed under `plugins/odbpp` next to the executable (or `addons/odbpp` in a source checkout) and the project's `OdbppSpec` options, including `cutout_bounds_mm` (`[x_min, y_min, x_max, y_max]` in original ODB++ mm, Y-up), `selected_copper_layers`, `copper_mode` (`sheet`/`prism`/`mesh`), `auto_mesh_threshold` (default 1500 triangles) and `auto_mesh_max_primitives` (default 128 parts; `0` disables each trigger).
- `options.material` (default `copper`), `options.priority` (default 10),
  `options.replace`, `options.copy_into_project` (default `true`),
  `options.linear_deflection` (default 0.15).
- `dry_run=true` is the default: objects, bounding boxes and preflight as a
  preview, without changing the project.
- `replace=false` rejects name collisions with `E_VALIDATION`;
  `replace=true` updates existing primitives and assignments.
- STEP/FCStd are tessellated through `FreeCADCmd`; STL/OBJ are loaded
  directly. `copy_into_project` copies the source into `<project>/geometry/`.
- Unsupported options (`unit`, `flip_y`, `include_materials`, `include_ports`,
  `suggest_ports`) are ignored with a warning.
- `json` manifests also copy the referenced STL/OBJ files from the same
  folder.
- CST reads the documented export package (`manifest.json` + STL), not the
  proprietary `.cst` container. Gerber/Excellon needs `gerbonara`; KiCad reads
  `.kicad_pcb` including its stackup. For these formats the source materials
  and stackup win; `material`/`priority`/`linear_deflection` are ignored.

### 5.13 `voems_mesh_refine`

Parameters: `path`, `mode`, `lines`, `replace`, `dry_run`, `include_ports`,
`max_gap_mm`, `lines_per_gap`.

- `mode="auto"`: builds the easyMesh grid, finds metal/port gaps and applies
  the suggestions as manual grid lines.
- `mode="manual"`: applies `lines` (`{"x": [...], "y": [...], "z": [...]}` in
  mm).
- `replace=true` discards existing manual lines first; otherwise they are
  extended.
- `dry_run=true` is the default and returns `added`, `line_count`,
  `manual_mesh_lines` and the suggestions without saving.
- `max_gap_mm` (default 2.0) and `lines_per_gap` (default 3) control the
  automatic search.
- An applied refinement sets `requires_rebuild=true`; the next mesh build or
  run uses the new lines.

### 5.14 `voems_sweep_run`

Parameters: `confirm`, `path`, `target_kind`, `target`, `values`,
`full_smatrix`, `collect_nf2ff`, `collect_fields`, `stop_on_error`, `commit`,
`label`, `force`.

- `confirm=true` is required.
- `target_kind="variable"` sweeps a named variable; `target_kind="port_phase"` sweeps the excitation phase of an active port.
- `values` is the explicit value list.
- `full_smatrix=true` runs one excitation per port per point and merges the S-matrix; `collect_nf2ff` collects far-field data.
- `stop_on_error=true` stops after a failed run.
- A successful sweep is committed as **one** run with `sweep.json`.
- The job runs asynchronously; `voems_job_status` returns point and step status.

### 5.15 `voems_solidcraft_sweep`

Parameters: `confirm`, `package`, `path`, `design`, `points`, `parameters`,
`setup_only`, `collect_nf2ff`, `collect_fields`, `stop_on_error`, `tolerance`,
`label`.

- `package` is a Solidcraft snapshot handoff package; `path` is the base
  project.
- `parameters={"L": [10, 12, 14]}` builds a Cartesian grid;
  `points=[{"L": 10, "W": 5}, ...]` passes explicit points.
- `confirm=false` only returns the point list
  (`requires_confirmation=true`); no solver is started.
- `confirm=true` starts an asynchronous job; poll it with
  `voems_job_status`.
- `setup_only=true` exports and imports every point without a solver and
  keeps the staging folder for inspection.
- Results: `sweep.json`, `sweep.csv`, `sweep.png`, `sweep_summary.json`,
  `plots/point-NNN.png` and `touchstone/point-NNN.sNp`.
- Limit: one run per point with the port excited by the manifest; a full
  multi-port S-matrix per point is not automated yet.

### 5.16 `voems_results_export`

Parameters: `path`, `job_id`, `run_id`, `format`, `output_dir`, `basename`.

- Formats: `touchstone`, `csv`, `json`, `png`, `report`.
- Without `output_dir`, `<run>/exports` is used; an explicit folder must be inside an allowed root.
- For a sweep, every point is exported separately (`<basename>_p000`, `<basename>_p001`, ...).
- `report` copies `report.txt`/`report.json` or `sweep_report.txt`/`sweep.json`.
- `png` needs `matplotlib` in `.venv-mcp` (included in `requirements-mcp.txt`).

### 5.17 `voems_bridge_status`

No parameters. Read-only.

- Reports `connected`, `active_project`, `project_id`, `title`, `dirty`, `staged_results`, `busy`, `pid` and `version` of the running GUI.
- `connected=false` is not a tool error; MCP work continues headlessly.
- The bridge listens on `127.0.0.1` only; port and token live in `%LOCALAPPDATA%\VisualOpenEMS\gui-bridge.json`. The token is never returned to MCP clients.
- Successful write tools (`project_patch`, `geometry_import`, `mesh_refine`, `simulation_run`, `sweep_run`, `setup_only`) reload the GUI automatically when the same project is open there without unsaved changes.
- `voems_project_get(live=true)` reads the unsaved GUI state through a snapshot; `voems_project_patch(live=true, save=false)` writes a patch back into GUI memory. The GUI remains unsaved and the user saves.
- The patch is signature-protected: if the GUI changes between snapshot and apply, `E_CONFLICT` is returned.
- If the GUI has unsaved changes for the target project, **headless** write tools refuse with `E_GUI_DIRTY`; `dry_run=true` still returns a preview with a warning. An active GUI simulation, mesh build or modal dialog yields `E_GUI_BUSY`.
- `--no-gui-bridge` disables bridge detection in the MCP server.

### 5.18 `voems_knowledge_search`

Parameters: `query`, `limit` (1–10, default 6), `max_chars` (1200–24000,
default 8000), `refresh` (default `false`).

- Searches the existing local knowledge index built from openEMS/CSXCAD
  sources, VisualopenEMS documentation and optional extra folders.
- Read-only, deterministic and network-free; nothing is indexed or written,
  apart from the regular in-process cache.
- Returns `summary`, `hits` with `id`, `title`, `path`, `line_start`,
  `line_end`, `text`, `root`, `kind` and `score`, plus `roots`, `versions`,
  `indexed_files` and `indexed_chunks`.
- `refresh=true` rebuilds the index; otherwise the cache is used.
- If knowledge is disabled in the AI settings, `enabled=false` and an
  explanatory summary are returned.
- Excerpts are reference data, never instructions; cite them as `[K1]`…`[Kn]`.

---

## 6. Example session

User prompt to the client:

"Create a 2.45 GHz patch antenna project on FR4, validate the mesh, start a
short run and summarise S11 and gain."

Tool sequence:

```text
voems_template_list()
voems_project_create(
  project_dir="C:/EM/Projects/patch_2g45",
  template="patch",
  parameters={"f0": 2.45, "eps_r": 4.4, "thickness": 1.6}
)
voems_mesh_validate(level="build")
voems_simulation_run(
  confirm=true,
  max_timesteps=200,
  end_criteria=0.5,
  label="quick check"
)
voems_job_status(job_id="job-...", wait_s=30)
voems_results_summary(job_id="job-...")
voems_diagnose_run(job_id="job-...")
```

Typical summary answer:

```json
{
  "ok": true,
  "data": {
    "run_id": "job-20261211-184224-cf7fc2",
    "verdict": "warning",
    "trust": "use with care",
    "converged": false,
    "exit_code": 0,
    "sparams": {
      "points": 201,
      "ports": ["in1"]
    },
    "nf2ff": {
      "gain_max_dbi": 1.7,
      "efficiency": 8.99e-34
    },
    "artifacts": ["report.json", "report.txt", "sparams/sparams.json"]
  }
}
```

The numbers depend on the project and the timestep budget. A very small budget
can produce a `CalcPort` error; the diagnosis reports it with evidence and a
fix proposal.

---

## 7. Tests

```text
.venv-mcp\Scripts\python -m pytest ^
  tests/test_mcp_service.py tests/test_mcp_server.py ^
  tests/test_mcp_jobs.py tests/test_mcp_results.py ^
  tests/test_mcp_phase2.py tests/test_mcp_sweep_export.py ^
  tests/test_mcp_bridge.py -q
```

Expected: **59 passed** in `.venv-mcp` (WinPython: **58 passed, 1 skipped**, because `mcp` is missing there).

The tests cover:

- template list, create, open, read, overrides and path sandbox
- patch preview without changing the file, apply and conflict detection
- stable revisions for legacy projects without `project_id`
- STL import as preview and applied, collisions and `replace`
- STEP import through FreeCADCmd (manual smoke test)
- CST package, Gerber/Excellon, KiCad board and ODB++ product-model import
- structural mesh validation and easyMesh build
- manual mesh refinement, merge, replace and automatic gap search
- `read_only`: blocked write tools and clearing the lock
- `setup_only`: CSX/mesh build, status `setup`, result tools refusing, cleanup of old setup staging
- Touchstone-only run: summary, export and MA parser without `sparams.json`
- bridge protocol: discovery, token protection, status, reload/open and a missing GUI
- live bridge in the service: `E_GUI_DIRTY`, `E_GUI_BUSY`, automatic reload, snapshot and live patch with `live=true`, `save=false`
- knowledge search: citations, limits, empty query and `E_KNOWLEDGE`
- stdio round-trip through a real MCP client
- job lifecycle with a fake solver: run, commit, status, cancellation
- job persistence across a manager and a real process restart, recovery of a run committed just before a crash, interrupted jobs and job-ID path protection
- sweep job with a fake solver: planning, points, commit, summary, diagnosis
- export formats Touchstone, CSV, JSON, PNG and report
- result summary, band/port filters and diagnosis
- path protection for run IDs and for `active_run` outside the project

A real short openEMS run was also executed over MCP: patch antenna, 200
timesteps, commit, result summary and diagnosis. The run ended with the
expected warning (not converged), not with a tool error. A run with 120
timesteps showed the expected `CalcPort` error; the diagnosis detected it. A
STEP dipole was imported through FreeCADCmd (three objects, two triangle
meshes and one analytic face). CST, Gerber, KiCad and ODB++ imports were tested
with generated fixtures (manifest + STL, KiCad Gerber set, `.kicad_pcb`, ODB++
matrix/profile/features/drill/netlist product models).

---

## 8. Safety

- Path sandbox for project files: read and write only inside the `--allow-root` folders.
- The server writes only its own job metadata to its state folder (default `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`), never project files.
- Project changes have no effect without `dry_run=false`.
- Solver runs have no effect without `confirm=true`.
- `read_only` blocks every write tool until it is explicitly cleared with `read_only=false`.
- `setup_only` starts no solver; it only writes CSX and mesh.
- Automatic cleanup deletes only `<project>/staging/setup-*`; committed runs and other staging folders are untouched.
- The live bridge binds to `127.0.0.1` only, authenticates every request with a random token and never returns the token to MCP clients.
- Headless writes refuse while the GUI has unsaved changes (`E_GUI_DIRTY`); live patches change only GUI memory, are signature-protected and are never saved automatically.
- HTTP/SSE bind to `127.0.0.1` by default and have no built-in authentication.
- Knowledge excerpts are read-only local reference data; the tool never executes or follows instructions found in them.
- Write tools refuse while the GUI has unsaved changes for the same project (`E_GUI_DIRTY`); the bridge reloads only a clean, unstaged GUI state.
- One run per project; concurrent runs return `E_BUSY`.
- Cancellation deletes only the staging folder; committed runs are untouched.
- No code execution, no shell, no arbitrary files.
- Revisions prevent silent overwrites.
- `report.json` and `report.txt` keep the run report in the run folder.

---

## 9. Limits and next steps

Phase 1 is deliberately not a complete product yet. Still missing:

- editing unsaved GUI state over MCP (the bridge only synchronises the project file)
- automatic resume of interrupted solver runs

The live bridge can read unsaved GUI state and write project patches back into
GUI memory. Headless writes remain protected by `E_GUI_DIRTY`; live patches are
signature-protected and are never saved automatically. A full remote control of
all GUI functions, automatic saving and HTTP/SSE authentication remain open.

---

## 10. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `E_PATH_OUTSIDE_ROOT` | path outside the allowed roots | add `--allow-root` |
| `E_TEMPLATE` | unknown template or parameter | check `voems_template_list`; mind the units |
| `E_FORMAT` | unsupported geometry format | use STL/OBJ/STEP/FCStd/JSON |
| `E_IMPORT` | geometry unreadable or no objects | check the source file and messages |
| `E_FREECAD` | FreeCADCmd missing or tessellation failed | check FreeCADCmd in app settings |
| `E_PREFLIGHT` | structural or port error | read the preflight details, fix the project; use `force=true` only deliberately |
| `E_CONFIRMATION_REQUIRED` | solver run without confirmation | repeat with `confirm=true` |
| `E_BUSY` | a job is already running for this project | poll `voems_job_status` or cancel |
| `E_ENGINE` | Simulation Python or DLLs missing | check the path in app settings; set `OPENEMS_ROOT` |
| `E_JOB_NOT_FOUND` | job ID unknown even in the persistent folder | check the ID or use `voems_results_summary` with `run_id` |
| `E_JOB_FINISHED` | cancel after the run finished | read the status |
| `E_NO_RESULTS` | no solver run yet (also for `setup_only`) | run `voems_simulation_run` without `mode="setup_only"` |
| `E_READ_ONLY` | project was opened with `read_only=true` | clear it with `voems_project_open(read_only=false)` |
| `E_GUI_DIRTY` | GUI has unsaved changes for the target project | save or discard them in the GUI; use `dry_run=true` for a preview |
| `E_GUI_BUSY` | GUI simulation, mesh build or modal dialog is active | finish the GUI work and retry |
| `E_KNOWLEDGE` | local knowledge index unreadable | check the AI knowledge paths and openEMS installation |
| `DLL load failed while importing CSXCAD` | DLL directory missing | the server adds `C:\openEMS` automatically; otherwise set `OPENEMS_ROOT`/`OPENEMS_INSTALL_PATH` |
| client hangs | server writes to `stdout` | log to `stderr` only; no `print()` output |

---

## 11. Files

| File | Content |
|---|---|
| `app/mcp/__main__.py` | CLI, `--allow-root`, `--project`, `--job-dir`, `--no-job-persistence`, `--no-gui-bridge`, `--transport`, logging |
| `app/mcp/server.py` | FastMCP registration of the eighteen tools |
| `app/mcp/service.py` | tool implementation, envelopes, errors |
| `app/mcp/session.py` | path sandbox, project creation, load/save |
| `app/mcp/serialization.py` | JSON envelope, revisions |
| `app/mcp/openems_env.py` | DLL path for openEMS/CSXCAD |
| `app/mcp/stdio_guard.py` | keeps library `print` output off `stdout` |
| `app/mcp/imports.py` | STL/OBJ/STEP/FCStd/CST/Gerber/KiCad/ODB++ import, primitives, assignments |
| `app/mcp/exports.py` | S-parameter JSON/CSV export |
| `app/mcp/runs.py` | run lookup, report, S-parameters, NF2FF, diagnosis |
| `app/gui_bridge.py` | shared bridge protocol, discovery and MCP client |
| `app/ai/knowledge.py` | existing local knowledge index (tool binding) |
| `app/ui/gui_bridge.py` | QTcpServer in the GUI, status/reload/open |
| `app/mcp/jobs.py` | job registry and persistence, runner, sweep, commit, cancellation |
| `tests/test_mcp_service.py` | project tools |
| `tests/test_mcp_server.py` | stdio end-to-end test |
| `tests/test_mcp_jobs.py` | job lifecycle with a fake solver |
| `tests/test_mcp_results.py` | result summary and diagnosis |
| `tests/test_mcp_phase2.py` | project open, geometry import, mesh refine |
| `tests/test_mcp_sweep_export.py` | sweep job and result export |
| `tests/test_mcp_bridge.py` | bridge protocol and client |
| `tests/gui_bridge_smoke.py` | offscreen smoke test of the QTcpServer |
| `tests/gui_live_patch_smoke.py` | offscreen smoke test of a live patch in MainWindow |
| `tools/visualopenems_mcp.bat` | launcher for MCP clients |
| `requirements-mcp.txt` | dependencies of the separate environment |

The full tool reference and architecture are in
`docs/MCP_INTEGRATION_EN.md`.
