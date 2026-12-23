# Guide: Draw an antenna in FreeCAD and simulate it with the GUI

**Project:** VisualopenEMS  
**Goal:** model a 3D antenna in FreeCAD, import it as STEP, simulate with openEMS and evaluate the S-parameters  
**GUI language:** English (guide: English)

---

## 1. Overview

| Step | Tool | Result |
|------|------|--------|
| Draw antenna | FreeCAD | FCStd / STEP |
| Export | FreeCAD → Export STEP | `.step` |
| Import | GUI **Import Geometry…** or **FreeCAD…** | Triangle meshes + stl primitives |
| Terminations | **Geometry → Add → Port…**, **Geometry → Add → Assignment…** | 50 Ω port, material |
| Simulation | **Build Mesh** → **Run Simulation** | S-params, fields |
| Evaluation | **S-Params Viewer**; **Antenna** tab | S11/S21, Smith, markers; pattern (gain/directivity) |

**Important:** openEMS does not read BREP-STEP directly. The GUI tessellates the CAD into triangle meshes automatically (`CSX.AddMesh`).

**Compact step-by-step guide (FreeCAD → Geometry → Ports → Import → Simulation):**
**[docs/FREECAD_WORKFLOW_EN.md](FREECAD_WORKFLOW_EN.md)** — with checklist and error table.
Details on port marking only: **[docs/FREECAD_PORTS_EN.md](FREECAD_PORTS_EN.md)**.

---

## 2. FreeCAD: draw the antenna

Recommendation: **one solid = one object**, with a clear name (it becomes the name in the project later).

### 2.1 Units

- FreeCAD: **View → Units** → **mm**
- Draw objects in mm (GUI default `drawing_unit=mm`)

### 2.2 Concrete example: patch antenna 2.45 GHz (FR4, εr≈4.4, h=1.6 mm)

![Cross-section of the target geometry](images/geometry_section.png)

**Cross-section of the target geometry.** This is what the sketch has to look like: patch on 1.6 mm FR4 above the continuous ground, the port as a red line in the middle. The grid shown is already refined onto the thin layer — that is the mesh viewer, not FreeCAD.

Orientation: **Z = height**, patch in the XY plane.

| Part | Dimensions (mm) | FreeCAD tip |
|------|-----------------|-------------|
| Substrate | 60 × 60 × 1.6 | Box, position z = 0…1.6 |
| Ground (GND) | 60 × 60 × 1 | Box, z = −1…0 |
| Patch | ~36 × 28 × 1 | Box on substrate, z = 1.6…2.6 |
| Feed point | 5–7 mm from the patch edge | later port definition |

**Names in the model** (object tree): `gnd`, `substrate`, `patch`.

**Port (lumped):**  
Lumped port on an edge of the patch: start/stop on the patch, 50 Ω, direction `x` or `y` (set later in the GUI).

**Mark ports already in FreeCAD (recommended):**  
Create points `PORT_in1_start` / `PORT_in1_stop` → the import adds the port automatically.  
Step-by-step: **[docs/FREECAD_PORTS_EN.md](FREECAD_PORTS_EN.md)**

### 2.3 Wire / Yagi structure (alternative)

- **Preset: Yagi Antenna…** in the GUI (reference, 2.45 GHz) or FreeCAD cylinders / Part tools
- Yagi coordinate system: **X = elements, Y = boom, Z = up**
- Driven dipole with a gap → the port sits there
- Preset geometry: reflector 0.500 λ at y = −0.25 λ, driven 0.425 λ
  (2 mm gap), directors 0.4085/0.3800/0.3515 λ at y = 0.20/0.39/0.58 λ
- Validated run (openEMS 0.37, −30 dB end criterion): **S11 −14.8 dB**,
  **Dmax 8.47 dBi** at θ = 90°, φ ≈ 100° (+Y, forward), **η ≈ 67 %**

### 2.4 FreeCAD export

1. **File → Export…**
2. Type: **STEP** (`*.step` / `*.stp`) — recommended
3. Save to e.g.
   `C:\Users\istra\Documents\claude_ps\VisualOpenEMS\work\freecad_export\antenna.step`
4. Optionally also save **FCStd** or export **STL**

---

## 3. Start the GUI

![Main window after start](images/main_window.png)

**Main window after start.** Tabs Geometry / Mesh Viewer / S-Params / Antenna / Field Viewer, the project tree on the left, the import and material panels in the middle, log and mesh report at the bottom.

Every viewer header shows **Project: &lt;name&gt;**; the Mesh Viewer, 3D Design,
S-Params, Antenna and Field Viewer pop-out window titles carry the same project
name. It follows New / Open / Save As automatically.


```text
C:\Users\istra\Documents\claude_ps\VisualOpenEMS
python app\main.py
```

**Windows quick start:** double-click `VisualOpenEMS.bat` in the project
folder. It finds a `pythonw.exe` with PySide6 (local `.venv`, the WinPython
installation used here, or `PATH`) and starts the GUI without a console
window. Set `VISUALOPENEMS_PYTHON=C:\path\to\pythonw.exe` to override the
interpreter.

**Menu bar:** `File` (New/Open/Save, Import Geometry, **ODB++…** with add-on, Open Work Folder, Exit),
`Project` (Presets), `Geometry` (Box/Cylinder/Port/Dump, Ports / Dumps… = **Ctrl+Shift+D**, Edit/Duplicate/Delete Selected = **Ctrl+D**/**Del**, Fit NF2FF — the same via right-click on a tree entry),
`Mesh` (`Build CSX + Mesh + Validate` = **Ctrl+M**), `Simulation` (`Run Simulation` = **Ctrl+R**, Script,
S-Params Viewer, Antenna Pattern Viewer / Pop-out Antenna Graph),
`View` (Tabs, Log Panel = **Ctrl+L**, Project / Geometry Panel = **Ctrl+B**),
`Settings` (General Settings…, Simulation engine…, Viewer settings → Field Viewer / 3D Design / 3D Antenna Pattern / Mesh-Viewer, MCP),
`Help` (Help = **F1**, **Install ODB++ add-on…** and, with the add-on, **ODB++
add-on…**, **Documentation & tutorials…** downloads the separate docs/tutorial
ZIPs next to the EXE with SHA-256 verification, ANLEITUNG, README, About).

The **Project / Geometry panel** on the left (the tree) can be hidden and shown
again with a **right-click** on the empty area below the tree or via `View` →
**Project / Geometry Panel** (**Ctrl+B**); the state is remembered.

**Grouped project tree.** The tree groups primitives instead of showing a flat
list: PCB imports (ODB++, Gerber/KiCad) appear by copper layer from top to
bottom (`Layer: <name>`), followed by `Substrate / Dielectric`, `Vias`,
`Plated Holes (Barrels)`, `Slots`, `NPTH Holes` and other geometry kinds;
generic projects are grouped by primitive kind. `Materials` and `Ports` are
separate collapsible sections, sub-grouped by material kind (`PEC /
Conductors`, `Dielectrics`, `Conducting Sheets`, `Lumped RLC`, `Ignored`) or
port type (`Lumped Ports`, `MSL / Microstrip Ports`, …). All groups start
**collapsed** and use native Qt expand/collapse arrows; double-click a heading
or use the context menu entry **Expand/Collapse '<group>'** to open/close it
(the expanded state survives tree refreshes). Every geometry group has a
checkbox that shows/hides all objects of that layer/group in the Mesh Viewer
and 3D Design (display only, simulation unchanged; hidden entries are greyed
out). `Materials`/`Ports` headings are not checkable; selecting, editing and
highlighting individual entries keeps working as before. Right-clicking a
group offers Expand/Collapse and **Show/Hide selected objects**; group headings
cannot be deleted and do not highlight a single object.

The **log panel** (below the tabs, toggled with **Ctrl+L**) has three
tabs: **Log** (openEMS/app log), **Mesh Report** (the mesh-check report,
single source after a build) and **Mesh Viewer Scene Info** (the mesh viewer's
scene information). In the log's button row the **Errors**, **Warnings**,
**Status** and **Simulation** check boxes filter the view: errors, warnings,
status/result messages and routine openEMS output (timestep progress, setup
dumps). Every line stays in the buffer, the counter shows `visible / total`,
and the selection is remembered. The **Auto-scroll**, **Timestamps** and
**Word wrap** check boxes follow the newest line, prefix new lines with
`[HH:MM:SS.mmm]` and wrap long lines at the panel width; timestamps and word
wrap are remembered. **Clear** empties the buffer, **Save log…**
writes the visible lines, **Save full log…** in the right-click menu writes all
lines. **Right-click anywhere in the log area** (text, tab bar, button row,
line counter or the divider above it) for the log options: show/hide the Log
and the Project / Geometry panel, pick a log tab, word wrap, auto-scroll, log
filters, Save log…, Save full log…, Pop out log…. In the text, Copy / Select
All are above them. The same menu sits on the status bar at the bottom edge.
New Project, opening a project and geometry imports reset the status line: old
progress bars, runtime/ETA and messages disappear.

**Settings → General Settings…** (once; the menu entry used to be called
*Settings…*):

| Field | Value |
|-------|-------|
| FreeCADCmd | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCADCmd.exe` |
| FreeCAD GUI | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCAD.exe` |
| Simulation Python | `c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe` |
| openEMS root | `c:\openEMS` |
| Work dir | `C:\Users\istra\Documents\claude_ps\VisualOpenEMS\work` |
| Scratch dir | empty = `%LOCALAPPDATA%\VisualOpenEMS\scratch` (mesh preview PNG, AppCSXCAD view XML, default for saved logs; kept out of the work dir) |

**MCP (AI control, off by default).** The Settings dialog contains the *MCP
(AI control)* group:

- *Enable MCP server and GUI control* is the master switch and is **off by
  default**. Only then may `python -m app.mcp` start and a local MCP client
  read/write projects; solver runs still require `confirm=true`.
- *Allow MCP clients to control this running window (live bridge)* additionally
  lets a client operate this window. The bridge listens on `127.0.0.1` only and
  uses a random token; it stays off without the master switch.
- While the bridge is active, a red **MCP ACTIVE** badge appears at the bottom
  right, `[MCP ACTIVE]` is added to the window title, and the Settings menu
  shows *MCP: ACTIVE*. If only the master switch is on, the badge is orange
  and reads **MCP ENABLED (no GUI bridge)**. Clicking the menu entry opens the
  dialog to turn it off.
- Changes take effect immediately on Save. `tools\visualopenems_mcp.bat`
  refuses to start without `--force` while MCP is off; `--force` is intended
  only for development and the shipped tutorials.

> **Linux:** the paths above are Windows examples. On Linux use e.g.
> `.venv/bin/python`, `/usr/bin/FreeCADCmd` and `~/opt/openEMS-0.37`; the
> complete source installation (venv, PEP 668, openEMS 0.37, easyMesh) is in
> **[LINUX.md](LINUX.md)**.

### 3.1 openEMS 0.0.36 and 0.37 (side-by-side)

VisualopenEMS uses two openEMS environments:

| Purpose | openEMS / CSXCAD | Python | Location |
|---|---|---|---|
| GUI bundle, CSX builder, preview | 0.0.36 / 0.6.3 | 3.11.5 (bundled) | inside the EXE / source tree |
| FDTD simulation, S-parameters, NF2FF | **0.37.0 / 0.7.0** | 3.13 (`venv313`) | `C:\openEMS-0.37` |

The GUI and CSX builder stay on 0.0.36 because the EXE is built with Python
3.11. The generated `project_run.py` runs with the **external simulation
Python**, so it can use 0.37.

**Setup:** install openEMS 0.37.0 and CSXCAD 0.7.0 into a separate Python 3.13
venv (Windows wheels: cp313), then **Settings → General Settings… → Paths**:

| Field | Value |
|---|---|
| openEMS root | `C:\openEMS-0.37` |
| Simulation Python | `C:\openEMS-0.37\venv313\Scripts\python.exe` |

Use **Check simulation environment…** in the same dialog to print the actual
Python/openEMS/CSXCAD versions and module paths before the first run.
The GUI bundle is unchanged. To switch back, point both fields at `C:\openEMS`
and the WinPython 3.11 interpreter again.

**What changes:** 0.37 calculates its own CFL timestep (the GUI forces it only
for < 0.37); frequency dumps use one complex `FieldData/FD/f0` dataset instead
of `f0_real`/`f0_imag` (the Field Viewer accepts both); the MPI engine was
removed in 0.37. Validation: patch antenna 2.45 GHz 191.7 s instead of 317.5 s
(1.66×), consistent S-parameters; MSL two-port and NF2FF verified on 0.37.

Detailed step-by-step installation with exact commands, DLL setup
(`sitecustomize.py`), verification, first run, troubleshooting and a checklist:
[OPENEMS_037.md](OPENEMS_037.md).

---

## 4. Bring the model into the GUI

### Variant A — import (standard)

1. **Import Geometry…**
2. Choose the file: `.step` / `.stp` / `.fcstd` / `.stl` / `.obj` / `openems_export.json`
   (a folder of per-object STLs, e.g. `stl/`, also works)
3. FreeCADCmd tessellates STEP/FCStd → `.npy` meshes; STL/manifests are loaded
   directly — **one primitive per FreeCAD object**, object names are preserved
4. Objects appear as **stl primitives** (default material: copper / PEC)
5. Check the log: mesh paths, any WARNINGS

### Variant B — FreeCAD tools in the GUI

![FreeCAD tools](images/dialog_freecad_tools.png)

**FreeCAD tools.** Paths to FreeCADCmd and the FreeCAD GUI (example), work directory, deflection and import format. **Launch FreeCAD** opens FreeCAD with this work folder, **Export CAD…** writes STEP/STL into the project.

1. **FreeCAD…**
2. **Launch FreeCAD** (opens FreeCAD, cwd = work dir) — draw/edit, export STEP
3. **Export CAD…**
   - Source: `.fcstd` (preferred — object names are preserved) or `.step`
   - **Import as:** `STEP` (the app tessellates it later) or
     `STL (one mesh per FreeCAD object)` (uses `openems_export.json`,
     no FreeCAD needed at simulation time)
   - Deflection: 0.1 mm (default)
   - Check **Import meshes into project after export**
4. OK → export → auto-import into the project

Headless (without GUI):

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_stl_import_example.py
```

### Variant C — preset (only to test the simulation)

![After loading the preset](images/main_window_gps_preset.png)

**After loading the preset.** Project tree with ground, substrate and patch, materials, port and NF2FF box; the geometry text carries the preset's figures and the hint how to make the axial-ratio dip visible with a frequency list.


1. **Preset: Patch Antenna…**, **Preset: Yagi Antenna…** or **Preset: PCB Filter…**
2. **PCB Filter** = 2-port microstrip notch filter on FR4 (stopband at 2.45 GHz):
   two lumped ports, so the example measures both S-matrix columns.
   The geometry comes from **FreeCAD** (FCStd → STL, 35 µm copper); `--analytic`
   uses the analytic box primitives for comparison instead

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_filter_example.py
```

Result (`work\pcb_filter\simulation\`): FreeCAD run **−29.99 dB at 2.450 GHz**
target, insertion −0.72 dB at 0.3 GHz; analytic run −28.96 dB at 2.429 GHz
(0.9 % difference = real 35 µm copper layer vs. zero-thickness trace in the tutorial).

Notes:

- **Axis-aligned** FreeCAD solids are created as openEMS **boxes** (exact
  metal edges on the grid lines), everything else stays an STL
  `PolyhedronReader`. In-memory `Polyhedron` primitives are **not** simulated
  by openEMS (warning *Unused primitive*).
- `[WARNING] grading_jump: Axis z 9.14` is normal: the 35 µm copper forces
  0.035 mm cells next to the 0.32 mm substrate cells — just a warning,
  exit code 0.
- `Max. number of timesteps was reached` is expected here; the stopband is
  stable (0.019 dB change from 50 000 to 150 000 steps, `work\pcb_filter_conv`).

#### PCB band-pass 5.6 GHz (five stubs, Teflon)

**Preset: PCB Bandpass (5.6 GHz)…** loads a 5-pole Chebyshev band-pass
(0.1 dB ripple) on **PTFE/Teflon** (0.254 mm, eps_r 2.1, tan_d 0.0002, 35 µm
copper). Five **open lambda/2 stubs** hang off a 50 ohm line, separated by four
**lambda/4 connecting lines** acting as impedance inverters — no vias, so the
board stays single-sided planar.

| Element | Z (ohm) | Width (mm) | Length (mm) |
|---|---|---|---|
| Stub 1 / 5 (outer) | 50.8 | 0.80 | 18.37 |
| Stub 2 / 4 | 15.0 | 3.74 | 18.69 |
| Stub 3 (centre) | 68.0 | 0.50 | 22.91 |
| Line 1 / 4 | 43.9 | 1.01 | 11.78 |
| Line 2 / 3 | 61.0 | 0.60 | 8.04 |

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_bandpass_example.py
```

Result (`work\pcb_bandpass\sparams\`): **|S11| < -10 dB from 4.90 to 6.45 GHz**,
passband **-0.1 … -0.3 dB**, rejection **-42 dB at 4.0 GHz** and **-38 dB at
7.2 GHz** (two FDTD runs, one S-matrix column each, merged; ~80 s per port on
8 cores).

Notes:

- The mesh uses `min_cellsize = 0.15 mm` (narrowest stub 0.50 mm) and
  `min_cellsize_z = 0.085 mm` (three cells through the 0.254 mm substrate).
- `smooth_metal_edge = False` and `handle_closely_placed_edges = False`:
  otherwise easyMesh creates a 4 µm cell between the 0.41 mm and 0.50 mm wide
  trace edges, shrinking the CFL time step by a factor of 8 (the simulation
  never decays).
- Stub band-passes are inherently wideband; the spurious pass-band near 2*f0 is
  a property of the topology, not a meshing artefact.

#### PCB hairpin band-pass 2.4 GHz (five folded resonators, RT/duroid)

**Preset: PCB Hairpin Bandpass (2.4 GHz)…** loads a 5-pole Chebyshev band-pass
(0.1 dB ripple, 10 % bandwidth → 2.28–2.52 GHz) on **RT/duroid 6010LM**
(1.27 mm, eps_r 10.2, tan_d 0.0023, 35 µm copper). Five **folded lambda/2
resonators** (hairpins) couple along their arms; **tapped 50 ohm feed lines**
end on the outer arms at 65 % of the arm length. The folds alternate between
bottom and top so facing arms of neighbouring resonators carry suitable
currents. No vias, copper area 34.0 x 13.5 mm.

| Item | Value |
|---|---|
| Centre frequency f0 / bandwidth | 2.40 GHz / 10 % (simulated 10.6 %) |
| lambda_g in the odd mode | 51.23 mm (eps_eff = 5.946) |
| Strip width (all arms) | 1.186 mm (50 ohm) |
| Arm length | 13.468 mm (scale 1.14) |
| Inner gap between the U arms | 0.80 mm |
| Fold outer / electrical | 3.172 / 1.986 mm |
| Internal coupling gaps s1…s4 | 0.694 / 0.876 / 0.876 / 0.694 mm (scale 0.50) |
| Synthesis reference s0…s5 | 0.316 / 1.387 / 1.753 / 1.753 / 1.387 / 0.316 mm |
| Feed tap | 65 % of the arm (8.754 mm from the fold) |
| J-inverters (normalised) | 0.370 / 0.125 / 0.096 / 0.096 / 0.125 / 0.370 |
| Z0e / Z0o | 75.4/38.3 · 57.1/44.5 · 55.2/45.7 ohm |

Synthesis: the two arms of one hairpin carry opposite currents, so the
resonator runs in the **odd mode** of the arm pair. The arm length therefore
uses eps_eff,odd = 5.946 (not the single-line eps_eff — that makes the arms
~15 % too short). The internal gaps come from the Hammerstad-Jensen even/odd
model via the J-inverters of the Chebyshev prototype. The first design's
side-coupled end feeds over the full arm did not match the resonator chain;
the preset therefore uses tapped feeds. The FDTD comparison required two
corrections: the arms are lengthened by 1.14 (the tap load shifts the resonance
up) and the internal gaps are scaled to 0.50 (the model overestimated the
coupling on this high-eps substrate).

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_hairpin_example.py
```

The **complete 5-pole filter** is simulated with the tapped preset:
**S21 = -0.63 dB**, **S11 = -27.9 dB**, **S22 = -29.3 dB** and
**S12 = -0.66 dB** at **2.400 GHz**; -3 dB band **2.218-2.471 GHz**
(10.6 %), row passivity <= 0.995. As a cross-check, the **single resonator**
(arm 11.814 mm, side coupling 0.316 mm) resonated at **2.365 GHz** with
**S21 = -0.16 dB** and **S11 = -47.6 dB** (Qe ~ 12.5, synthesis 13.1).

Notes:

- **Runtime:** the DFT resolution is 1/T_sim. A 240 MHz pass-band with ~50 MHz
  mode spacing needs T_sim >~ 60 ns (>~ 1.2 M steps). With tan_d = 0.0023
  (Q0 ~ 435) the stop-band decays very slowly. The preset therefore stops at
  `end_criteria = 1e-4` (-40 dB) and `max_timesteps = 600_000`.
- **Validation status:** single resonator and single coupling are verified in
  FDTD. Short runs (< 200 k steps) do not resolve the filter's mode spacing and
  then show no clean pass-band — extend the run as described above for the full
  5-pole curve.
- Mesh: `min_cellsize = min(s)/3 = 0.105 mm`, the 1.387 mm gap is resolved by
  four cells, strip edges sit on grid lines (`edges2grid = "xy"`).

---

## 5. Configure the project

The **Geometry** menu is grouped by task: **Add ▸** creates objects (Box,
Cylinder, Cylindrical Shell, Sphere, Spherical Shell, Polygon, Wire, Curve,
Lumped Element, then Material, Assignment, Port, Field Dump), **Import ▸**
reads CAD/PCB data (Gerber, KiCad, CST, Solidcraft, with the optional add-on
ODB++ and port suggestions from KiCad/Gerber/ODB++), **NF2FF ▸** holds the
far-field box. Below that only
*Edit/Duplicate/Delete Selected*, *Variables…* and *Ports / Dumps…*
(Ctrl+Shift+D) remain — the same commands as in the project tree's right-click
menu.

**Large PCB layouts:** the Gerber/KiCad importers filter copper polygons with
holes much faster using prepared GEOS predicates; ODB++ standard round symbols
are tessellated as 24-gons instead of 96-gons, and complex/fragmented copper
layers automatically become one mesh primitive (see §5.13).

**Hollow objects.** *Cylindrical Shell…* and *Spherical Shell…* create open
tubes and spherical shells (`AddCylindricalShell` / `AddSphericalShell`).
`Radius` is the **inner radius**; `Wall thickness` grows outward. Both
primitives exist in openEMS 0.0.36 and 0.37 and are handled as real hollow
bodies in the viewer, mesh and STEP export.

### 5.0 Simulation parameters (own window)

![Simulation Parameters](images/dialog_sim_params.png)

**Simulation Parameters.** Two tabs; the computed values on top (f_max, λ, cell sizes, air margin), below them the end criterion, timesteps, threads and boundary conditions.


**Menu → Simulation → Simulation Parameters…** (or **Ctrl+Shift+P**) opens a
separate, movable window with **all** simulation parameters — two tabs:

| Tab | Contents |
|-----|----------|
| **Simulation-Parameter** | Computed (read-only), excitation & convergence (end criteria, NrTS), boundary conditions ×6 + PML, **all sides equal** (PEC/PMC/MUR/PML + Apply to all six), air margin, mesh overrides, patch geometry |
| **NF2FF-Parameter** | Enable far-field (NF2FF), **evaluation frequencies** (mode: *Auto (S11 minimum)* / *N points (mesh range)* / *Frequency list*), θ/φ steps, Fit/Edit NF2FF box |

**Pre-run checks.** The *Pre-run checks* option on the Simulation-Parameter
tab controls what happens before every run: *Ask before starting* (dialog),
*Abort on problems* (refuse the run), *Warn in log and continue* (log only)
or *Ignore*. The check looks for too few timesteps, fewer than three
excitation periods, an NF2FF box in the reactive near field and an NF2FF
centre away from the box centre. The dialog offers *Continue anyway*,
*Apply fixes and continue* (raises NrTS to the recommendation and centres
the NF2FF box) and *Abort*. A too-small NF2FF clearance needs a larger air
margin or Antenna simulation mode plus Build Mesh; it is reported, not
changed silently.

**Evaluation frequencies** (NF2FF tab) select at how many frequencies the
far field is recomputed:

| Mode | Effect |
|------|--------|
| **Auto (S11 minimum)** | one frequency at the S11 dip (or the target frequency) |
| **N points (mesh range)** | N points equally spaced over the mesh frequency range (start/stop from the Mesh tab) — e.g. 11 points from 2.0…2.8 GHz → *Gain vs Frequency* curve in the Antenna tab |
| **Frequency list** | explicit list, each entry with a unit **Hz / kHz / MHz / GHz** (bare number = Hz), e.g. `2.4 GHz, 2.45 GHz, 2500 MHz` |

**Band grid (Fast/Very fast).** With more than 8 evaluation frequencies the
far-field integral uses a **91×181** grid instead of 181×361 (**Fast**). On
the 41-frequency horn reference this was **2.2× faster**; Dmax changed by
< 0.01 dB and Prad by < 0.1 %. **Very fast (46×91)** is **3.3× faster** but
Prad is about **1 %** lower; **Off** keeps the requested 1° resolution.
Single-frequency runs always keep the requested grid. An existing
`nf2ff/nf2ff_result.h5` is reused only when frequencies, angles, box, centre
and the near-field dump files are unchanged (`nf2ff_result.meta.json`), so
re-post-processing does not repeat the hour-long transform.

| Button | Effect |
|--------|--------|
| **Apply** | Writes the values into the project, mirrors them into the hidden Sim Params panel (save/build use it) and refreshes `work/<project>/project_run.py` when it already exists (a visible Script editor reloads the file unless it holds unsaved edits) |
| **Close** | Discards unapplied changes |

The window is **modeless** — a second menu click brings the same window
to the front and syncs it with the current project. Changes take effect only
after **Apply**; then **Build Mesh** so the mesh picks them up.

**Menu → Mesh → Mesh Parameters…** (or **Ctrl+Shift+M**) opens a
separate, movable window with **all** mesh parameters (preset, drawing unit,
f0/fc, start/stop, air margin). **Apply** writes them into the project and
mirrors them into the hidden mesh form, **Close** discards unapplied changes.
This window is also **modeless**.

### 5.1 Mesh / frequencies

![Mesh parameters](images/dialog_mesh_params.png)

**Mesh parameters.** Preset, frequency range (f0/fc), excitation and the cell-size overrides in one place; **Apply** writes them into the project.

Mesh parameters (see §5.0):

| Parameter | Patch 2.45 GHz | Yagi 2.45 GHz |
|-----------|----------------|---------------|
| start_frequency | 2.2e9 | 2.2e9 |
| stop_frequency | 2.7e9 | 2.7e9 |
| target_frequency | 2.45e9 | 2.45e9 |
| drawing_unit | mm | mm |
| max_timesteps | 150000+ | 200000 (preset, -30 dB end criterion) |

**Coordinate alignment (default: on).** *Mesh Parameters* has "Align coordinates
(float32 grid)": every geometry coordinate then sits on the same float32 grid
CSXCAD uses for boxes/ports/dumps — triangle meshes from STEP/STL/FCStd included.
A vertex and a box face that are meant to be equal are bit-identical (no second
grid point, no sliver cell that collapses the timestep). Switching it off
restores the old behaviour (triangle meshes rounded decimally to 0.1 µm), which
is only useful for A/B comparisons. Stored `.npy` meshes keep their old rounding
until they are re-imported.

**Solid metal walls (option, default: off).** The checkbox "Skip solid metal
wall gaps" stops easyMesh from filling the thickness of *one* solid metal body
(e.g. a 2 mm waveguide wall) as if it were a small slot. easyMesh treats a
1.5–3 mm metal-to-metal distance between adjacent edge records as a slot; when
a waveguide-port outline sits at the same coordinate, one wall can become fine
while the opposite wall stays coarse. With the option, faces of the same metal
primitive are skipped and the metal box edge wins over a coincident port
outline — both walls then get the same normal cell size. Without the option the
previous mesh is unchanged.

**Fine-cell attribution (P2, default: on).** The checkbox "Attribute fine cells
to their source" writes the geometry that forces each flagged cell onto the mark
(e.g. `box:feed + manual`) — visible in the Mesh Viewer marks and in the report
under "Fine-cell sources". Cells without an authored source come from easyMesh
itself (circle/arc detection, grading, PML transition).

**Critical cells in the Mesh Viewer (default: off).** Right-click →
"Mark critical cells (N)" shows the cells that cost runtime: the smallest
cell of each axis (they set the timestep), cells below the requested minimum size
and — after a run — the cell the solver reports as the smallest timestep. They
appear as dashed outlines in the slices (the grid stays visible) and as bands in
the *Cell sizes* plots; consecutive cells are merged into one region. Grading
jumps and too-large cells stay in the mesh report only. The marks are always
computed but drawn only on request; the count in the menu entry tells you
beforehand whether there is anything to see.

**Repairing cells (opt-in, preview first).** Right-click a mark →
"Critical cells (N open)" offers: *Repair this x/y/z region…* (preview with the
lines removed, the new smallest cell and dt before/after; OK stores the rule in
the project), *Remove the offending line…* (delete one auto line), *Snap onto the
neighbour line…* (duplicate-scale slivers only), *Accept region (do not repair)*
(grey, no longer counted as an open finding) and *Explain…* (cause, source,
runtime penalty). Only unprotected lines are touched; a cell with two geometry
faces stays and is reported as `geometry`. The repair runs as the last step of
the mesh build — the preview and the generated solver script produce the same
grid.

**Enforcing the min cell size (V2, default: off).** In *Mesh Parameters*,
"Enforce min cell size (repair)" turns "Min cell size" into a hard lower bound
("Min cell size (Z)" overrides the layer thickness): cells below it are merged
into the smaller neighbour and the grading is re-spaced; genuine gaps (both faces
from the geometry) stay and are reported as "not reached". The switch is opt-in
so existing presets stay reproducible; easyMesh no longer sees the floor (it
would otherwise refine the lateral axes against the repair).

Both are also in the **Mesh menu** under *Critical cells (N open)*: overlay
toggle, repair/remove/snap/accept/explain for the worst open finding and the
enforcement switch. The actions are only enabled where the right-click menu
would enable them too.

Full description: **F1 → "Mesh Repair"** (also the Help button in the repair
preview and Help → "Mesh repair (critical cells)…").

### 5.1.1 Coarsening PEC interiors (optional)

**Mesh → Coarsen PEC interiors…** removes grid lines that lie **strictly inside
a solid PEC box**. In FDTD, PEC is a boundary condition: fields do not enter, so
cells inside the metal only cost runtime. The pass runs app-side **after**
easyMesh, shows a preview first and stores `mesh_repairs` rules with
`kind = "pec_interior"`; the solver script builds the same grid.

**When a box is eligible:** the grid is global per axis — a line at `y = c` is
used at every x/z. A line is therefore only removed when the PEC box covers the
**full simulation domain in the other two axes**. Then the whole cross-section
at that line is metal.

- Waveguide wall (x/z full, 2 mm in y) → the y interval is eligible.
- Enclosure floor (x/y full, 2 mm in z) → the z interval is eligible.
- A PEC block in the middle of the air → **not** eligible; a global line there
  would coarsen the air beside it. The dialog lists it under "Not eligible".
- A box that fills the axis itself has no thickness to coarsen.

**Usage:** first **Build Mesh** (Ctrl+M), then **Mesh → Coarsen PEC
interiors…**, review the preview, choose the floor (default = *Max cell size*;
higher = fewer cells, up to the hard cell limit, the smaller of *Max cell size*
and λ/10), then **Apply repair**. **Mesh → Clear PEC interior rules** drops the
rules; another **Build Mesh** restores the fine grid. A lower floor also needs
Clear + Build, because the pass only removes lines and never adds them back
inside a PEC.

**Worked example: WR-62 hollow waveguide** (10 GHz, Max cell 1 mm):

| | before | after (floor 1 mm) |
|---|---|---|
| y lines | 36; left wall 8 × 0.25 mm, right wall 2 × 1 mm | 30; both walls 2 × 1 mm |
| z lines | 34; both walls 4 × 0.5 mm | 30; both walls 2 × 1 mm |
| cells | 175,560 | 127,832 |
| dt(CFL) | 0.5633 ps | 0.7182 ps |
| runtime estimate | – | ~1.75× shorter |

The walls' x intervals are **not** eligible (they do not cover the full y/z
cross-section), so x stays at 153 lines. With "Skip solid metal wall gaps"
already on, easyMesh produces the 2 × 1 mm y walls itself; the PEC pass then
only coarsens z.

**Not eligible / limits:** axis-aligned boxes only (Phase 1); cylinders,
polygons and STL bodies are skipped. Cells inside PEC are still bounded by the
hard max cell size — a 2 mm wall with Max cell 1 mm keeps two cells. To get a
single 2 mm cell, set *Max cell size* in Mesh Parameters to ≥ 2 mm and run the
pass again. Ports, dumps, NF2FF edges and manual lines are protected and stay;
the PEC surfaces themselves are never moved. The pass changes runtime, not the
physics — check the mesh report and dt afterwards and restart the simulation.

Full description: **F1 → "PEC Interiors"** (also Help → "PEC interiors…").

### 5.1.2 Do not refine waveguide port boxes as slots (optional)

**Mesh Parameters → "Skip waveguide port box gaps"** (default: off) stops
easyMesh from filling the **thickness of a waveguide-port box** (e.g. a 2 mm
`RectWGPort`) like a metal slot with `min_cellsize`. Only the port planes need
to be on grid lines; the 2 mm thickness is not a physical gap.

**What happens without the switch (WR-62):** `mesh_small_gaps()` fills the port
box `x = -50 … -48` with 7 cells of 0.2857 mm. `SmoothMeshLines` then grades
from that fine band outwards; on the PML/air side (0.9115 mm cells) this creates
the visible sequence `-50.332, -50.756, -51.297, -51.986, -52.865 …`
(0.33–0.91 mm). On the guide side the 1.0 mm max-cell cap hides most of it, so
the mesh looks asymmetric around the port.

**WR-62 example** (Min cell 0.25 mm, Max cell 1.0 mm):

| | off | on |
|---|---|---|
| x min cell | 0.332 mm | 0.600 mm |
| x lines | 153 | 151 |
| cells | 175,560 | 173,250 |
| dt(CFL) | 0.5633 ps | 0.6216 ps (+10.3 %) |

With the walls already coarsened (**"Skip solid metal wall gaps"** on):
dt 0.7182 → **0.8528 ps** (+18.7 %). Accuracy is unchanged: 1.0 mm is already
~λg/95 at 10 GHz; the 0.286 mm feed refinement is over-resolution. The port
planes `-50` and `-48` stay on the grid and the port validator reports no
alignment error.

**What exactly is skipped:** only gaps where **all** edges at both coordinates
are waveguide ports (`openEMS.ports.WaveguidePort`, i.e. `RectWGPort`/
`CircWGPort`). A coincident metal face disables the skip. Lumped and MSL ports
are never skipped because their gap can be a real feed gap. The z branch of
`mesh_small_gaps()` uses the same check.

**Upstream note for easyMesh:** in `easyMesh/meshingUtils.py`,
`mesh_small_gaps()` should read `skip_waveguide_port_gaps` from
`global_mesh_setup` and, before filling the gap (x/y and z), check that every
edge at both gap coordinates is an instance of
`openEMS.ports.WaveguidePort`; then `continue` without touching `mesh_data`.
Keep the normal port anchors (`add_ports_to_mesh_data` / `port_anchor_lines`)
intact. The VisualOpenEMS submodule contains exactly these helpers
(`_is_waveguide_port`, `_is_waveguide_port_pair`); the change is additive and
default-off, so it can be upstreamed without changing existing meshes.

Full description: **F1 → "Waveguide Port Gaps"** (also Help → "Waveguide port
gaps…").

### 5.2 Material / assignment

![Material](images/dialog_material.png)

**Material.** Kind (dielectric / pec), εr, κ and tan δ — FR4: εr 4.4, tan δ 0.02; copper as pec.

1. **Geometry → Add → Material…** — e.g. `substrate` (εr=4.4, tanδ=0.02), `copper`
2. **Geometry → Add → Assignment…**
   - Object: `substrate` (or the substrate name from the import)
   - Role: `dielectric` / `pec` / `conductor` …
   - Choose the material
3. The assignment syncs stl primitives (pec → copper, dielectric → substrate …)

### 5.3 Port

![Port](images/dialog_port.png)

**Port.** Lumped, 50 Ω, excitation direction, mesh dirs and start/stop in mm. Example: the probe port of the GPS preset — 1 mm × 1 mm from the ground plane (z = 0) to the patch top (z = 1.6 mm).

1. **Geometry → Add → Port…**
2. Type: **lumped** (patch) — resistance **50**
3. start / stop: edge of the patch (mm), e.g.
   `start=[-1.0, 0.0, 0.0]`, `stop=[1.0, 0.0, 1.6]`
4. **Excitation direction:** `z` (ground → patch top). Start and Stop must
   differ on this axis. The x/y width (`Width (lumped)`) only sets the
   sheet width, not the port length.
5. `excite_port = true` (port 1)
6. Check the geometry: viewer / mesh preview

> A lumped port with width in x but no length in z is **invalid**. The dialog
> now reports the port name and axis instead of openEMS' bare
> `start and stop may not be identical in excitation direction` exception.

**S-param reference.** Every port has an **S-param reference** field:

- **Auto** (default) — openEMS' own reference: the port resistance for
  `lumped` and `curve`; the line impedance openEMS extracts from the geometry
  for `msl`, `coaxial`, `stripline` and `cpw`; the analytic wave impedance for
  waveguide ports (`CalcPort` without `ref_impedance`).
- **Port resistance** — force R / `Feed_R` as the reference.
- **Fixed value** — renormalise to the entered value, e.g. 50 Ω.

Internally, **Port resistance** and **Fixed value** call
`CalcPort(ref_impedance=...)`; **Auto** omits the argument so openEMS keeps its
own `Z_ref`. The Touchstone header (`z0`) and `sparams.json` record the excited
port's reference. If several ports use different references, select **Fixed
value** on all of them for one common Touchstone file.

**MSL ports (microstrip line).** Choose type `msl` instead of `lumped`. The
**line direction** runs along the trace; the **substrate direction** goes
through the substrate (normally `z`). An MSL port is a measurement plane, not
a termination: it terminates the line with its resistance (`Feed_R`, normally
50 Ω). By default the S-parameters are referenced to the line impedance
extracted by openEMS, not to `Feed_R` — the openEMS `CalcPort` default.
**S-param reference** can force *Port resistance* (`Feed_R`) or a fixed value
(e.g. 50 Ω) per port. Without this termination the line ends open in free
space, almost the whole wave is reflected, and S11/S21 become nonphysical
(S11 ≈ 0 dB).

![Coaxial port](images/dialog_port_coax.png)

**Coaxial ports (openEMS 0.37).** Choose type `coaxial`; the **propagation
direction** runs along the cable. The three radii are `r_i` (inner
conductor), `r_o` (outside of the dielectric) and `r_os` (outside of the outer
conductor), with `r_i < r_o < r_os`. Pick the metal and dielectric materials
in the dialog; an empty dielectric means air. The port creates the inner
conductor, outer conductor and dielectric **itself** — do not draw that
geometry as primitives too. In Auto mode S-parameters are referenced to the
line impedance extracted from the geometry, not to a fixed 50 Ω;
**S-param reference** can override this per port. The mesh alignment inserts
grid lines at `r_i`, `r_o` and `r_os` automatically; still check
`min_cellsize` for very coarse meshes. Coaxial ports need openEMS 0.37; with
0.36 the run is blocked with a clear message.

**Stripline, CPW and curve (openEMS 0.37).** Choose type `stripline`, `cpw`
or `curve`. For a **stripline**, propagation runs along the strip and the
**height** points to the ground planes; Start and Stop must be equal on the
height axis, the third extent is the strip width (`Strip height` = distance to
each ground plane). For **CPW**, propagation runs along the line and the
**gap direction** points across the two slots; the normal axis must have zero
extent in Start/Stop (`CPW gap` = width of each slot). Both ports create only
the centre conductor — draw the ground planes/substrate as in the real
structure. The **curve port** is a 1-D port on one mesh edge; its direction
follows Start/Stop and its resistance is the Auto reference (**S-param
reference** can override it). All three require openEMS 0.37.

**Alternative (FreeCAD):** mark ports as `PORT_*` points in the FCStd — they then appear automatically on import.  
→ **[docs/FREECAD_PORTS_EN.md](FREECAD_PORTS_EN.md)**

### 5.4 NF2FF (radiation pattern)

![NF2FF box](images/dialog_nf2ff.png)

**NF2FF box.** Start/stop in mm; it has to enclose the antenna and its beam. Example: the GPS preset's box (±55 mm, z −25 … 28.2 mm). **Fit NF2FF to Geometry** sets it automatically.

1. **Edit NF2FF Box…** or **Fit NF2FF to Geometry**
2. Box around the antenna, e.g. start `[-40,-40,-20]`, stop `[40,80,20]`, center `[0,20,0]`
3. `enabled = true`
4. Pick the **evaluation frequencies** (Sim Params → NF2FF tab, see §5.0):
   *Auto* (one frequency at the S11 minimum), *N points* (Gain vs Frequency
   curve) or an explicit list with units (e.g. `2.4 GHz, 2.45 GHz`).
5. The **mesh viewer** shows the new box immediately (violet dash-dot line) —
   provided the mesh has already been built; the black dashed line is the
   simulation domain and only changes on the next **Build Mesh**.

The result is stored as `nf2ff/nf2ff.json` (frequencies, angles, Dmax,
efficiency, pointers) plus `nf2ff/nf2ff_data.npz` (large D/gain/Prad and
E-field arrays). Keep both files together; the Antenna tab loads them
transparently. Legacy self-contained JSON results remain readable.

### 5.5 Save the project

**Save…** → e.g. `work\my_antenna\antenna.fcsim.json`

The project JSON is written atomically. Starting a run or building a mesh does
not modify the saved project; simulation results stay in a project-local
`staging/` folder until **Simulation → Commit staged results** is chosen.
**Save As** creates a new project and leaves the old project file, data folder
and committed runs untouched.

### 5.6 Domain size (black frame in the mesh viewer)

![Domain and boxes](images/mesh_viewer_overview.png)

**Domain and boxes.** The overview shows all three projections: black dashed the FDTD domain, violet dashed the NF2FF box, plus the cell count per axis and the domain size. The black frame in the mesh viewer is exactly this domain.

The domain cannot be edited directly — it results from **geometry + air margin +
grid rounding**. Levers:

| Lever | Effect |
|-------|--------|
| **Air margin auto** (Sim Params → Boundary conditions) | λ/4 at the **stop frequency**, always εr=1 (at 2.7 GHz = 27.76 mm per face). Changing the stop frequency therefore also changes the margin |
| **Air margin (all faces)** | Auto off → fixed value in mm for all 6 faces. In the project JSON settable as a 6-element list `boundary.air_margin` = `[xmin,xmax,ymin,ymax,zmin,zmax]` per face (the GUI writes the same value for all) |
| **Geometry** | Domain = geometry bbox + margin (easyMesh `boundary_distance`) |
| **PML size** | per PML face easyMesh adds `PML_size + 1` cells **outside** → larger domain. Only effective for boundary = PML; no effect for MUR |
| **Mesh preset / min cell size** | Air cells grow to λ/10…λ/40 per preset (`max_cellsize_air`) → the outer grid line is rounded to that: deviation of a few mm, slightly different per side (that is the small asymmetry of the black line) |

**Procedure:** change values → **Build Mesh** (black line updates) →
**Fit NF2FF to Geometry** so the violet box stays inside. The result
appears in the viewer info panel as *Domain size*.

**Limits:** too small → warning `outside the field domain`, NF2FF/dumps are
clamped or disabled; too large → significantly more cells (RAM/runtime).
Geometry that sticks out past the black line is reported by the validator as
`primitive_outside_domain` (**error**, blocks the run; dumps/probes only as a
warning) — the mesh viewer outlines such primitives in red and writes
*OUTSIDE DOMAIN* in the overview.

---

### 5.7 Variable sweep

A sweep is a **project object in the project tree**, not a CSX geometry
primitive. The `Sweep: …` entry is edited by double-click and can be enabled or
disabled with `Sweep enabled`. There are two target types:

* **Geometry variable** — a name from *Geometry → Variables…*. The value is set
  per point and all expressions in primitives, ports, dumps and the NF2FF box
  are re-evaluated. Dependent variables follow automatically. For a formula
  variable the point value replaces its formula; the dialog says so explicitly.
* **Port excitation phase** — an active port's excitation phase in degrees.
  Geometry, mesh and variables stay unchanged. This is the antenna-pattern
  mode; NF2FF is switched on automatically and full S-matrix is disabled,
  because S-parameters in a linear network do not depend on the global
  excitation phase. The current runner still launches a normal script per
  phase; sharing one mesh is a later optimization.

Values are entered as **start / stop / points** or an **explicit list** (max
200 points). The dialog shows whether the variable is used in any field, how
many points × ports become FDTD runs, whether the mesh must be rebuilt per
point, and whether a phase port actually has `excite_port` set.

**Simulation → Run Sweep** creates one staged run with a folder per point
(`sweep/point-000`, `sweep/point-001`, …). Every point gets its own project
snapshot, script and - if enabled - its own `nf2ff/nf2ff.json` + `nf2ff/nf2ff_data.npz`; the open project
itself is not modified. With multiple ports, a full S-matrix over all
excitations can be calculated per point. Geometry points rebuild the mesh per
point/port run; the dialog warns about runtime and disk use. Field dumps are
off by default; NF2FF is mandatory for the phase target.

After the run, **Simulation → Sweep Results…** shows the points: choose an Sij,
overlay all points, export CSV/PNG, or load a point as the current S-parameter
network or as a reference. The run is committed or discarded like any other run;
`sweep.json` stays part of the run.

### 5.8 Antenna patterns in the sweep

If NF2FF was collected per point, **Sweep Results… → Antenna patterns…** (or
**Simulation → Sweep Antenna Patterns…**) opens a dedicated pattern browser. It
requires `nf2ff/nf2ff.json` plus `nf2ff_data.npz` for each point.

* **2D cuts** (E-plane, H-plane, azimuth) overlay all checked points in **one
  diagram**, colour-coded by sweep value. A phase sweep uses a cyclic hsv scale
  (0…360°).
* **Gain vs Frequency** and **Radiated Efficiency vs Frequency** show all points
  as a curve family.
* **3D Pattern** is not stacked; it plays as a **film** with slider, play/pause,
  fps and frame display. A 0…360° sweep can loop seamlessly. GIF/MP4 export
  records exactly the frames you see.
* CSV/PNG export, a Help button and explanations of axes, fields and phase
  caveats are built into the dialog.

**Important phase physics:** `excite_phase_deg` only affects ports with
`excite_port=True`. With **one** excited port, a phase change only rotates the
whole complex far field; gain/directivity magnitude stays the same. To see a
pattern change, excite **at least two ports simultaneously** and sweep the
**relative phase** of one port (typically the two feeds of a CP antenna).
S-parameters are not the right result for this comparison; NF2FF and the
pattern browser are.

The detailed help is also available from **Help → Variable Sweep** and
**Help → Sweep Antenna Patterns**, and from the Help buttons in both dialogs.

### 5.9 AI error assistant

**Optional add-on.** From 0.16.0 the AI chat, project generation and the PDF
datasheet reader are no longer part of the base EXE. Install them with
**AI → Install AI add-on…** using `VisualopenEMS_AI_v<version>.zip`; the add-on
is stored in `plugins\ai` next to the EXE. Without the add-on there is no AI
dock, no OpenCode process, no local knowledge index and no PDF libraries.
Remove it by closing VisualopenEMS and deleting `plugins\ai`. Details:
`docs/AI_ADDON_EN.md`.

With the add-on installed, the assistant is a right-side dock
(**AI → AI Assistant**, `Ctrl+Shift+A`). The dock starts at 420 px (minimum
400 px) and scrolls vertically when the window is too short for all rows. The
header keeps the title plus icon buttons for AI settings and help (hover for
tooltips). Diagnosis and chat use a 10 pt font; the empty "Suggested fixes"
area is hidden until a fix is actually offered. It works in two layers:

1. **Deterministic diagnosis** — always available, no network. It reads the last
   `RunReport`, the project summary and the relevant log lines. Known patterns
   are explained directly: exit code, missing S-parameters, `max_timesteps`,
   energy end criterion, passivity, no active/excited port, target frequency
   outside the sweep, NF2FF flag mismatch.
2. **OpenCode explanation** — optional. The local `opencode` command reuses the
   existing OpenCode login/subscription; VisualopenEMS stores no API key. The
   prompt is sent only after **Explain last run** or **Send**. OpenCode runs in
   a neutral temporary directory with a per-request `visualopenems` agent that
   denies every tool, so it cannot read or write files or run shell commands.

**What is sent:** project digest (not the full JSON), the run report, filtered
log lines, optionally an excerpt of `project_run.py`, and the best-matching
local OpenEMS/CSXCAD documentation excerpts. **What the AI sees…** shows the
exact prompt before sending. Paths below the user profile and obvious tokens
are redacted.

**Local knowledge (read-only):** enabled by default, the assistant indexes a
focused set of local text files — the installed openEMS/CSXCAD Python packages,
openEMS tutorials/docs/include, VisualopenEMS docs/examples/help, easyMesh and
optional extra folders. Indexing and ranking happen on this computer; nothing
is downloaded or written, and no source file is executed. The model receives
only the selected excerpts, labelled `[K1]`, `[K2]`, …; **Sources…** shows the
paths, line ranges and detected versions. In **AI → AI settings…** you can
switch it off, set the character budget (default 8000) and add folders;
**Check sources** builds a sample index without sending anything. The index is
cached in memory and rebuilt after settings changes or about two minutes.

**Safe fixes:** the assistant may change only a small allow-list — including
`sim.max_timesteps`, `sim.end_criteria`, NF2FF switches, mesh preset/cell sizes,
PML layers and port active/excite/phase. Every proposal shows an exact field
diff. The candidate is validated on a deep copy (JSON round-trip plus variable/
port resolution) before the live project is touched. **Apply fix** does
not start a simulation. **AI → Undo AI change** restores the snapshot from before
the last applied fix.

**Limits:** the assistant cannot see CAD solids and cannot invent physics. Treat
it as a ranked checklist, not as a replacement for the run report or solver log.
Local knowledge is lexical, not semantic; use concrete terms such as `PML`,
`NF2FF`, `AddLumpedPort` or `end_criteria`. PDF/DOCX/images are not indexed.
If OpenCode is missing, not logged in, or times out, the deterministic diagnosis
remains available. Settings: **AI → AI settings…** (provider, model, timeout,
log lines, language, script excerpt, local knowledge, budget, extra folders).

### 5.10 Project generation and AI project edits

The following functions require the optional AI add-on (see 5.9); without it
the AI menu contains only **Install AI add-on…** and help.

**AI → Generate project…** creates a new project from a validated template:

* probe-fed patch
* Yagi-Uda
* microstrip notch filter
* open-stub band-pass
* hairpin band-pass
* GPS L1 patch
* WR62 waveguide

The dialog starts compact (700 × 600); its content scrolls vertically when
needed, while the status line and **Preview / Create / Help / Cancel** stay
visible.

Each template exposes only its relevant parameters (frequency, substrate,
dimensions, ports). Values are **starting points**, not a guarantee that the
design meets a target. The geometry is written as normal project primitives and
can be edited afterwards. **Preview / preflight** builds the candidate and runs
the structural checks; **Create project** is enabled only without preflight
errors. Warnings are allowed.

**AI suggest** describes the requirement in natural language. OpenCode receives
the template catalogue and parameter schema and must answer with exactly one
JSON object:

```json
{"template": "patch", "parameters": {"f0": 2.45}, "assumptions": ["..."]}
```

Unknown templates/parameters or malformed values are rejected; use **What AI sees** to inspect the prompt first. The form is filled only for a valid answer. Review the values and start the preview
yourself. Offline mode keeps the manual template form.

**AI → Generate from prompt / datasheet…** (also the button in the AI Assistant
dock) creates a **complete project from a description and/or a datasheet or
image**. The dialog has a prompt field and an optional file picker:

The dialog starts compact (760 × 640; edit mode 720 × 600). The input and
result area scroll vertically when needed; the status line and action buttons
stay visible.

* **Prompt:** e.g. "2.45 GHz probe-fed patch on FR4, 1.6 mm, 50 ohm, S11 below
  −10 dB from 2.4–2.5 GHz". OpenCode returns a structured project patch with
  materials, primitives, ports, mesh, boundary and solver settings.
* **Datasheet/image:** PDF, PNG, JPG, BMP, TIFF or WebP up to 25 MB. PDF text is
  extracted locally with PyMuPDF/pypdf and added to the prompt; the file is also
  attached to the OpenCode request with `--file`. Images are attached as-is and
  need a **vision-capable model**; otherwise paste the relevant dimensions into
  the prompt.
* The prompt starts from an empty project. The AI patch must add every material,
  primitive and at least one active port, use mm and Hz, and list missing or
  ambiguous dimensions under "assumptions".
* The patch is applied to a copy and preflighted; the dialog shows the operation
  diff, assumptions and preflight result. **Create project** is enabled only
  without errors. The new project is unsaved; use **File → Save As** afterwards.
* If OpenCode cannot answer (exhausted free quota, missing login or command),
  the proposal pane shows the reason and a next step; nothing is applied.
* A full proposal can take a few minutes; project generation waits at least
  300 s before it reports a timeout.
* If the model answers with one of the validated templates instead of a
  free-form patch, the dialog uses the template fallback and shows its summary
  and preflight result.
* **What AI sees** shows the exact prompt including extracted datasheet text and
  the attached file name. PDF text is read locally; the attached file is sent to
  the configured OpenCode provider. The assistant never writes or executes a
  file.
* WR-62 example: attach a datasheet PDF with `a = 15.7988 mm`,
  `b = 7.8994 mm`, add the prompt "WR62, 10 GHz, TE10, 100 mm"; the preflight
  checks the waveguide-port dimensions (`wg_a`, `wg_b`) among other things.

**AI → Edit project with AI…** asks for a change and expects a structured
project patch, not free-form Python:

* `set` for safe scalar fields
* `set_variable` / `remove_variable`
* `set_port` / `add_port` / `remove_port`
* `add_primitive` / `update_primitive` / `remove_primitive`
* `add_material` / `update_material`
* `set_mesh` / `set_sim` / `set_nf2ff` / `set_boundary`

Unknown operations or fields are rejected before the preview. The dialog shows
the operation list/diff, assumptions and preflight. **Apply** is disabled while
an error remains. Apply does not build the mesh or run the solver; run
**Build Mesh** and **Run Simulation** yourself afterwards.

The preflight checks include:

* project JSON round-trip
* variables and expressions
* duplicate/missing primitive, port and material names
* primitives/ports against the estimated FDTD domain
* port geometry, type and metal contact (warning)
* waveguide-port dimensions for AI projects (`wg_a`/`wg_b` for rectangular,
  `wg_radius` for circular, radius ordering for coaxial)
* active/excited port
* start/target/stop frequency, mesh cells and timestep budget
* dump/NF2FF expressions
* NF2FF box inside the estimated domain (warning)

**Important:** the preflight is a structural check, not a mesh build or EM
simulation. Generated projects are **not saved automatically**; use
**File → Save As** afterwards. Applying an AI patch stores the previous project
state for **AI → Undo AI change** (one level). There are no automatic write,
shell or solver actions.

**Limits:** templates are engineering starting points; dimensions, substrate
and matching must be verified with the mesh and a real simulation. Phase 2 does
not include arbitrary CAD/STEP generation or multi-variable optimisation.

### 5.11 User project templates

**Save:** **Presets → Save current project as template…** stores the current
geometry, materials, variables, ports, dumps, display options and mesh/solver
settings as a reusable `.fcsim.json` file. Give it a name and an optional
description. Simulation results, markers and the S-parameter reference are not
included.

**Create:** **Presets → New project from template…** lists all templates with
description, creation date, contents and a preview. **New project** (or a
double-click) creates a fresh **unsaved** project with a new project id; use
**File → Save As** afterwards. If the current project has unsaved changes,
VisualopenEMS asks before replacing the editor content.

**Folder:** the default is a `templates` folder next to `app_settings.json`
(next to the EXE in the packaged build). The manager offers **Change folder…**
and **Open folder**. Any normal `.fcsim.json` copied into that folder is also
listed; invalid files are marked with a warning and can be deleted. Delete
removes only the template file, never project data or committed runs.

**Notes:** CAD/STEP/STL references are stored relative to the template folder;
moving a template alone can break external file references. A template is a
starting point — adapt frequency/substrate/dimensions, rebuild the mesh and
rerun before trusting the result.

### 5.12 AI implementation (reference)

The detailed implementation documentation is
**[AI_IMPLEMENTATION_EN.md](AI_IMPLEMENTATION_EN.md)** (German version:
[AI_IMPLEMENTATION_DE.md](AI_IMPLEMENTATION_DE.md)). It covers:

* architecture and data flow of diagnosis, the OpenCode backend, prompt
  construction, safe fixes, templates, structured patches and preflight;
* the read-only local knowledge index: roots, scan limits, chunking, ranking,
  cache, citations and settings;
* the module map under `app/ai/` and `app/ui/`;
* the OpenCode command, JSONL events, sessions and the Windows `.cmd`
  resolution;
* context limits, redaction and what actually leaves the application;
* allow-lists, type/range checks, undo and the safety gates;
* tests, live verification and extension points (new backend, template, patch
  operation or diagnosis rule).

The same overview is available in the application from **Help → AI
implementation details…** and in the **AI Implementation** help topic.

In short:

* `app/ai/` is Qt-free and contains the deterministic core.
* `app/ai/backend.py` wraps OpenCode behind `AiBackend`; another backend (for
  example the Copilot SDK) can later reuse the same diagnosis, context and
  validation layer.
* `app/ai/fixes.py` allows only a small set of solver/mesh/port fields.
* `app/ai/project_patch.py` accepts only declarative operations and fixed field
  allow-lists; free-form Python and arbitrary file paths are rejected.
* `app/ai/preflight.py` checks structure and domain but does not build a mesh or
  start a solver.
* Changes are validated on a deep copy and applied only after explicit
  Apply/Create; undo is one level.

Phase 3 (multi-variable optimization, `StudySpec`, objectives from S-parameters
and NF2FF) is planned but not implemented.

### 5.13 Importing ODB++ layouts (optional add-on)

ODB++ is implemented as an **optional loadable module**; the base executable
contains no ODB++ parser, dialog or menu entries. In a source checkout
`addons/odbpp` is loaded directly; in an installed build the add-on lives in
`plugins/odbpp` next to the EXE.

- **Installation:** install `dist/VisualopenEMS_ODBPP_v<version>.zip` (built
  with `python build_odbpp_addon.py`) via **Help → Install ODB++ add-on…** and
  restart, or extract the ZIP into `<EXE folder>\plugins\odbpp\`. The base EXE
  is still built with `python build_exe.py` without ODB++ code.
- **Removal:** close VisualopenEMS and delete `plugins\odbpp` (or
  `addons/odbpp` in a source checkout). Projects with a stored `odbpp` section
  stay readable; the section is ignored while the add-on is missing.
- **Menus (only with the add-on installed):** **File → ODB++…**,
  **Geometry → Import → ODB++…**, **Geometry → Import → Ports from ODB++…**,
  and **Help → ODB++ add-on…** (opens the in-app help topic **ODB++ Import**).
- **Input:** ODB++ product model as a folder, ZIP or tar/tar.gz archive
  (`matrix/matrix`, `steps/`, `symbols/`, …). The native Python parser reads
  the matrix (layer order, polarity, drill spans), step profile, copper
  features (pads, lines, arcs, surfaces with positive/negative paint, standard
  and user-defined symbols), drill tools (`VIA`/`PLATED`/`NON_PLATED`, finished
  sizes, slots), units (`MM`/`INCH`) and netlists (`refnet`/`cadnet`). It emits
  native openEMS/CSXCAD primitives: copper per layer (`cu_<layer>`), substrate
  (`odbpp_substrate`), vias/barrels, NPTH cylinders and slots. Solder mask,
  silk, paste and documentation layers are listed in the stackup but not
  imported as EM geometry.
- **Import dialog:** detected product/step and stackup table, copper mode
  (`sheet` AddPolygon, `prism` AddLinPoly or `mesh` one STL/Polyhedron per
  layer), board/copper thickness, substrate name/εr/tanδ, drill options (vias,
  plated holes, NPTH), precision (arc tolerance, simplification, minimum area,
  outline clipping), Y mirroring and automatic port suggestions; **Standard
  values** restores the defaults.
- **Cutout and copper layers:** the **Ausschnitt / Kupferlagen** section offers
  an optional rectangular cutout (`X min/Y min/X max/Y max`) in **original
  ODB++ coordinates** (mm, Y-up, not yet centred; the board outline is
  pre-filled as a starting point). Features outside are rejected before
  geometry is built, outline/copper/slots are clipped, the cutout is centred at
  the origin; drills are kept only when their centre lies inside the window.
  The copper-layer checklist selects individual layers (at least one;
  deselected layers are not processed at all). Selected layers keep their
  original z position from the full stack, the substrate still spans the full
  board thickness and via/blind-buried spans follow the matrix. Both settings
  are stored in `OdbppSpec` (`cutout_bounds_mm`, `selected_copper_layers`) and
  reused on re-import and MCP; port suggestions use the same cutout and
  layers.
- **Automatic mesh fallback:** even in sheet/prism mode a copper layer is
  emitted as one STL/Polyhedron mesh (with a warning in the import report)
  when its estimated triangulation exceeds `auto_mesh_threshold` (default
  `1500` triangles; `0` disables) or its estimated number of separate parts
  exceeds `auto_mesh_max_primitives` (default `128`; `0` disables). The
  summary lists each layer's actual `mode`, `estimated_triangles` and
  `estimated_primitives`.
- **Background / responsiveness:** inspection shows a wait cursor; the actual
  import and the optional port-suggestion scan run in background threads with
  a modal progress dialog and per-layer log messages, so the GUI stays
  responsive on large layouts. Automatic mesh building on Mesh Viewer entry
  also uses the same background worker as **Build Mesh** (see §6.2).
  Standard round symbols are tessellated as 24-gons instead of 96-gons, which
  noticeably reduces primitive counts and import time.
- **Project and re-import:** source path and all options live in the project
  JSON (`odbpp` section, `OdbppSpec`). A re-import replaces only primitives
  from the same source and keeps manual material/priority overrides by
  primitive name; a `GeometryFile` with `format="odbpp"` is recorded. Copper
  primitives carry their original `layer_name`; grouped layers, default
  collapsed state, native arrows and visibility checkboxes are described in
  §3.
- **MCP:** `voems_geometry_import` accepts `format="odbpp"` (aliases
  `"odb++"`, `"odb"`) and auto-detects folders/ZIPs containing `matrix/matrix`;
  the project's `OdbppSpec` options apply and `dry_run=true` returns a preview.
  The add-on must be installed (or `addons/odbpp` present in a source
  checkout).
- **Limits:** `STEP-REPEAT` is not expanded (warning, primary step only);
  negative layers need a board outline (outline minus feature image); with
  multiple steps the primary one is imported with a warning. Details and file
  list: [`ODBPP_ADDON_EN.md`](ODBPP_ADDON_EN.md).

## 6. Simulate

1. **Build Mesh**
   - Check: mesh cells, ports, preview (`mesh_preview.png` in the scratch dir)
   - Viewer shows the 3D geometry
2. **Run Simulation**
   - Log panel: openEMS running, max_timesteps, end_criteria
   - A warning for `max_timesteps < 150000` is possible
   - The run writes into `work\<project_name>\staging\run-…\`; the previously
     active result is not touched
3. **Simulation → Commit staged results**
   - Publishes the staged run to `work\<project_name>\runs\<run-id>\` and makes
     it the active result. Older runs stay on disk.
   - **File → Save** writes the project definition; if a run is staged, Save
     asks whether to commit it. **Yes** publishes it, **No** keeps it in the
     staging folder. Closing offers Commit/Keep/Discard/Cancel. Reopening a
     project detects leftover staging and offers Load for inspection / Commit
     and load / Discard / Cancel.
   - **Discard staged results** deletes only the staging folder.
   - **Run history…** lists committed runs and can switch the active run.
4. **Script…** (Simulation menu) — view and edit the project-level `project_run.py`
   - The generated staging script is what openEMS actually runs (paths, mesh,
     ports, export)
   - **Save** / **Revert** / **Regenerate from project**
   - **Run Simulation** regenerates the script; your own changes are backed up to
     `project_run_edited.py` first — the GUI asks whether to regenerate or run
     your edited script as-is
   - Manual: `<python> work\<project_name>\staging\run-…\project_run.py`
5. Result files: active run under `work\<project_name>\runs\<run-id>\`
   (`project_run.py`, `csx.xml`, `sparams\`, `fields\`, `nf2ff\`) plus the
   `manifest.json`

![Script editor](images/dialog_script_editor.png)

**Script editor.** Shows project_run.py — the script openEMS actually executes — with Save, Revert and Regenerate from project. Local edits are backed up as project_run_edited.py before a regeneration.

### 6.1 Mesh and simulation diagnostics

Two reports answer "is this run trustworthy?" — before and after the solver ran:

* **Mesh ➤ Mesh Timing / Feasibility…** (the same content appears right after
  *Build Mesh* in the **Mesh Report** tab and as one log line per build): the
  smallest cell per axis and the resulting `dt` (vacuum Courant limit plus the
  lower bound inside the densest dielectric), cells per wavelength at `f_max`,
  the runtime penalty of an over-refined cell against a typical one, the
  timesteps needed to cross the domain, and the frequency resolution
  `1/(max_timesteps·dt)` versus the requested sweep step. Every warning names
  the concrete remedy (e.g. "raise max_timesteps to >= 389000", or which cell is
  too coarse).
* **Simulation ➤ Simulation Status…** (after every run, successful or not; the
  same block is appended to the end of the log): errors and warnings from the
  solver log — including the mesh validation from before the run —, convergence
  (end criteria reached or max timesteps hit), the engine's exact facts
  (`dt`, Nyquist rate, excitation length, operator/field size,
  steps/energy/speed), the mesh estimate cross-checked against the engine value,
  the actual DFT window resolution, and the passivity of the S-parameters
  (`|S11|²+|S21|² ≤ 1`) versus frequency — separated into the core band and the
  sweep edge (a violation at the edge only is a DFT window artefact and
  harmless). It ends in a verdict (`OK` / `WARNING` / `ERROR`) with a trust
  rating ("reliable / use with care / unusable").

### 6.2 Mesh viewer

![Mesh viewer, XY slice in the patch plane](images/mesh_viewer.png)

**Mesh viewer, XY slice at z = 1.6 mm.** The grid appears as lines, the geometry as areas: 75 mm board (blue), patch with its two staircase chamfers (orange), port (red), NF2FF box (violet dashed) and the FDTD domain (black dashed). You can see the cells refine over the patch and coarsen towards the maximum allowed cell size. The slider next to "Plane" moves the cut, "Mesh grid" toggles the lines, "Cell sizes" colours the cell sizes, "Overview" shows the 3D view. Right-clicking a marked cell opens the repair actions from section 6.1. The plot uses the full tab width and height (legend inside the axes); **Fit** resets zoom/pan, the mesh cells always stay square (1:1) so the geometry is not distorted, **Maximize** hides the log panel for the full window height (Restore or leaving the tab brings it back), and **Pop-out…** opens a maximized window. The **first** Mesh Viewer visit in a session maximizes and fits automatically; later visits keep the layout you chose. A project change and opening the tab auto-fit a view more than 3× larger than the domain, while a deliberate zoom survives a mesh rebuild. If the Mesh Viewer tab is already open when a preset or project is loaded, the new mesh is loaded or rebuilt immediately; otherwise it happens on the next tab entry.

When the Mesh Viewer is opened or refreshed with a stale mesh, the actual
automatic easyMesh build runs through the same background worker as **Build
Mesh** instead of synchronously in the GUI thread; the log shows "Building mesh
in the background", an active object highlight is re-focused when the build
finishes, and errors appear in the log and the **Mesh Report** tab. This keeps
the interface responsive even for large PCB layouts.

### 6.3 3D Design

The **3D Design** tab is a read-only 3D inspection of the current project
(VTK, without field/slice/playback controls). It follows the project
automatically; geometry, port, NF2FF or material edits appear as soon as the
tree refreshes.

- **Scene:** **Geometry** (boxes, cylinders, spheres, polygons, imported STL
  meshes; per-object colour/transparency/visibility from the project plus the
  visibility checkboxes of geometry groups in the project tree), **Opacity**
  (global), **Mesh edges**, **Domain box**, **Ports** (active red, inactive
  grey) and **NF2FF box** (violet).
- **Mesh edges (default: off):** in normal 3D Design display the
  triangle/tessellation edges of geometry surfaces are hidden, so copper
  pours, polygons and imported meshes render as connected, smooth solids (no
  visible lines between segments). Enable the option with **Mesh edges** in
  the Scene panel or **Mesh edges (triangle lines)** in the right-click
  context menu; the pop-out copies the option. **High-contrast** mode
  (right-click → **High contrast objects**) still draws its bright outline.
- **Selection:** a Prim/Port row in the project tree outlines the object in
  yellow here and in the Mesh Viewer; a second click on the row toggles the
  highlight. Group headings do not highlight a single object.
- **Views/tools:** view combo (isometric/axis views), **Fit**, **Pop out** and
  **AppCSXCAD** (when a CSX is built); the right-click menu contains
  axes/ruler, coordinate options, tape measure and high contrast.

---

## 7. Evaluation

![S-parameters](images/sparams_viewer.png)

**S-parameters.** Smith chart, |S| dB, phase, VSWR; click markers, "Go to S-min" jumps to the resonance dip, "Pop out" detaches the plot into its own window. The marker list shows every visible trace of every loaded file at the marker frequency. **Files & traces:** up to four files; **Add…** opens a checkbox picker (Browse… for another folder), **Remove** drops the selected file. Expand a file to see its traces; each trace has its own **Smooth %** (double-click the cell, 0 = raw; the mouse wheel over the cell changes it in 0.1 % steps). Click a trace row to activate it; checkboxes hide any trace or file, including the active one. The marker list shows every visible trace of every loaded file; **Smooth all visible…** sets one value (0.1 % steps) for all visible traces. |S| in dB and phase are averaged separately, so fast phase rotation (cable/delay ripple) cannot cancel the level. Right-click a file → **Set as reference**; Delta compares the active file with it and hides the other files in Delta mode. Port mapping and comparison exports stay. **Zoom/pan** with the toolbar; while either tool is active, clicks control the view and do not add markers. Adding, hiding, deleting or clearing markers keeps the current zoom.


1. **S-Params Viewer**
   - S11 / S21, dB, phase
   - Marker: frequency plus S, Γ, Z/Y, VSWR, RL for every ticked trace
   - Smith chart: Z and Y markers
   - **Export…** / right-click → Export S-parameters: Touchstone (.sNp),
     CSV (frequency + every Sij as dB/phase/real/imaginary) and ASCII table;
     the default name follows the currently loaded S-parameter file
   - **Compare ▾ → Open reference file…** loads a second Touchstone or
     `sparams.json` file as a dashed comparison trace (for example from an
     earlier run or another project). **Delta** plots current minus reference,
     and the marker list adds the reference value and Δ dB. Only the common
     frequency range is interpolated; the reference impedance is renormalised
     to the current Z0. **Compare ▾ → Previous committed run** (or
     **Simulation → Compare with previous run**) picks the newest committed run
     before the active one; **Simulation → Run history… → Use as S-param
     reference** works for any other run without switching the active run. In
     the **Scan…** list, right-click a file to load it as current or choose
     **Use as reference**. **Compare ▾ → Port mapping…** maps current ports to
     reference ports (different port count or order) and is saved with the
     reference. **Compare ▾ → Show reference / Clear reference** hides or
     discards the trace. **Export… → Comparison CSV** writes current/reference
     and Δ columns; **Comparison report** summarises max/RMS ΔdB, frequency at
     max, Δphase and max|ΔS|. The choice is saved in the project and restored on
     opening it.
2. **Pop-out S-Graph** — plot in a separate window
3. **Antenna** tab / **Simulation → Antenna Pattern Viewer** — NF2FF far field:
   3D polar gain plot, 2D polar cuts (E/H plane), directivity/gain/η vs
   frequency; **Pop-out Antenna Graph** = separate window; the active run keeps
   field dumps under `work/<project>/runs/<run-id>/fields/` (S-parameters in
   `.../sparams/`, NF2FF in `.../nf2ff/`).
   **Polarization…** (button in the Antenna tab) shows quantities derived from
   the same NF2FF result — no new run: **axial ratio** (dB, RHCP/LHCP sense,
   tilt; linear → "linear") and **phase center** (Δx/Δy/Δz in mm plus the RMS
   of the phase fit) relative to the NF2FF box centre. The phase center is an
   estimate for a well-defined main beam; a fit that does not qualify shows
   "—" / "phase not well-defined". Details: F1 → "Polarization & Phase Center".
4. **2-port (S2P)** — one FDTD run measures **one** column of the S-matrix (for 2 ports:
   S11 + S21). Further columns need further runs with the other excited port
   (`excite_port` switched); the JSON results are merged afterwards —
   example: `examples\run_pcb_filter_example.py`.
   Unmeasured entries stay empty (NaN) in `sparams.json`; the Touchstone file
   (`.s2p`) is only written once the matrix is complete.
5. **Field Viewer** — 3D view of the field dumps (F1 for the in-app help). The
   vector arrows ("Vectors") **replace** the coloured field representation
   (ParaView style), so no opaque slice/surface covers the arrows that point
   into it; tick "field below" to get the overlay back. While stepping
   through a series by hand, the step label reports how many arrows flipped
   compared to the previous step — that makes it obvious whether the arrows
   really follow the field. With "same length" switched off the arrow length
   shows the amplitude; the reference is measured once over the whole series,
   so the lengths are comparable from frame to frame.
   The export writes a ParaView collection (`<dump>.pvd`) next to the per-step
   files, so the whole series can be played in ParaView from one file — see §12.4.

### 7.1 The Antenna tab in pictures

![Antenna tab, H-plane](images/antenna_tab_polar.png)

**Antenna tab, H-plane.** On the left the discovered NF2FF results and the details block (Dmax, Gmax, η, Prad, grid), on the right the polar cut with its dBi rings. Right-clicking the plot opens the analysis menu (HPBW, front-to-back ratio, markers, pop-out). Example: the 2.45 GHz patch from section 2.2.

![Axial ratio cut](images/antenna_ar_cut.png)

**Plot type "Axial Ratio (theta cut)".** AR against θ at a selectable azimuth ("AR φ" selector in the plot toolbar, 0…315°). The green band is AR ≤ 3 dB; the dotted line and its label give the widest angle from boresight that still meets it. Example: GPS L1 patch at 1.57542 GHz — 1.70 dB at θ = 0°, ≤ 3 dB out to θ = 62°. The linearly polarised 2.45 GHz example stays above 10 dB everywhere, so there the cut is only a check.

![3D pattern](images/antenna_3d_pattern.png)

**3D pattern.** VTK renderer with a fine sphere, Gouraud shading, true key/fill/rim lighting, MSAA/FXAA, a scalar bar and an orientation marker; without OpenGL it falls back to the Matplotlib 3D view. The 3D pattern opens as an independent VTK window; Freq, cmap, field, dBi window, camera and zoom stay synchronised. 2D plots use the standard pop-out. The three spatial directions are labelled x/y/z. The radius is normalised to the dBi window ("dBi min" slider in the toolbar); the colour bar carries the absolute values. Navigation: left drag rotates, middle drag pans, mouse wheel or +/− zooms; right-click opens the analysis dialog. In 3D, Home resets the view and zoom, the disk exports a high-resolution PNG, and the Matplotlib pan/zoom/subplot/customize buttons are hidden.

![Polarization dialog](images/polarization_dialog.png)

**"Polarization…" dialog.** One row per frequency with the AR at the pattern peak, the sense, tilt, peak direction and the phase center (Δx/Δy/Δz, RMS). The header line gives the number of points, the fraction with AR ≤ 3 dB and the senses present. "phase not well-defined" means the phase fit is not reliable for this pattern.

### 7.2 Field picture

![E field in the substrate](images/e_field_slice.png)

**|Et| in the substrate, a slice from the field dump Et_substrate (2.45 GHz example).** Two maxima left and right of the centre, with the mode null between them. The axes are in metres, the colour bar in V/m. The post-processing writes such slices as PNG next to the dump (`work/<project>/fields/`). The interactive view is the **Field Viewer** tab: slices and iso-surfaces, vector glyphs ("Vectors") for the field direction, series playback over the time or frequency steps, and export as a VTK series including the ParaView collection (`<dump>.pvd`) and as MP4/GIF.

Layout: an action bar on top (`Open`, `Export ▾`, `Video`, `Pop out`, `Reset view`), the collapsible display panel with **Data**, **Slice / Iso**, **Colour** and **Vectors** on the left, and the playback bar at the bottom. The slice/iso block appears only for those representations; export details (per-step, step stride) live in the `Export ▾` menu. Choose **Layout** under `Settings` → **Viewer settings** → **Field Viewer…** → tab **Viewer**: **B** = docked panel, **C** = minimal UI with a `Display…` popup.

Three switches extend the view towards ParaView:

| Switch | Effect |
|--------|--------|
| **3 planes** | shows the X, Y and Z slice at the same time; the selected axis follows the slider, the other two cut through the centre of their range |
| **Contours** | draws 2…24 iso-lines of the selected array on the slices |
| **Streamlines** | traces field lines through the volume with `vtkStreamTracer` and draws them as tubes, coloured from a seed plane through the centre |

The streamlines need a vector array with three components. The VTK export writes it as `field` as soon as the dump carries xyz components — the switch is enabled exactly then. A dump that stores the magnitude only keeps it greyed out, and the tooltip says why.

Under `Settings` → **Viewer settings** → **Field Viewer…** are all Field Viewer defaults in the tabs **Colours** (colours/opacity), **Viewer** (layout, auto-play, standard view, vector arrows) and **Colour Scale** (colour scale, bar and title); **Mouse** holds the 3D navigation. The **colour scale** offers colour map (jet, turbo, viridis, plasma, inferno, magma, coolwarm, rainbow, greyscale), **Reverse the colours**, the number of **colour steps** (256 = smooth, down to 2 = discrete bands) and a live preview. The setting applies to plot and colour bar immediately and is remembered; the default still is the classic blue → red table. The numeric limits stay in the viewer (`Auto`, `min`, `max`, `Log scale`). The colour-bar title is configured under **Colour bar title**: left of the bar or above it, with X/Y position (normalized viewport coordinates), text size and rotation. The bar itself has X/Y position, width/height, font family (Arial/Times/Courier) and label font size under **Colour bar**. **Preview** applies the settings to the viewer without saving; **Cancel** restores the previous state, **Save** keeps them.

Under `Settings` → **Viewer settings** there are separate entries for
**Field Viewer…**, **3D Design…**, **3D Antenna Pattern…** and
**Mesh-Viewer…**. Each entry opens its own dialog with that viewer's colours
and effects: **Field Viewer**
(background, geometry ghosts, edges, X/Y/Z axes and ruler, field outline,
colour-bar text; **Geometry opacity** and **Surface transparency**), **3D
Design** (background, axes, domain/NF2FF/port frames, selection outline;
**Geometry opacity** and **Overlay transparency**) and **Antenna Pattern 3D**
(gradient background, reference grid, wireframe, peak marker, colour bar,
title, orientation axes; **Surface opacity**, **Wireframe transparency** and
**Grid transparency**). The fourth entry **Mesh-Viewer…** opens a dialog with
the 2D Mesh Viewer overlays, critical-cell threshold and the 3D Design
mesh-grid colour/opacity. **Field Viewer…** additionally contains the tabs
**Viewer**, **Colour Scale** and **Mouse**. Each dialog has a
**Reset … to defaults** button;
**Preview** applies the palette without saving to the open viewers and their
pop-outs, **Cancel** restores the state from when the dialog was opened, and
**Save** stores it in `app_settings.json`. The 2D Mesh Viewer colours remain
under **Viewer settings → Mesh-Viewer…**.

![Magic tee 10 GHz](images/field_viewer_magic_tee.png)

**3 planes, contours and streamlines on a WR-90 magic tee at 10 GHz.** 0.75 mm mesh, 149 000 dump points, logarithmic colour scale. The bright band is the junction where the wave splits into the two arms.

---

## 8. Workflow checklist (2.45 GHz antenna)

- [ ] FreeCAD: `gnd`, `substrate`, `patch` in mm
- [ ] Ports in FreeCAD: `PORT_in1_start` / `PORT_in1_stop` (optional, recommended)
- [ ] Export: `.step` (or `.fcstd` with ports)
- [ ] GUI: **New Project**
- [ ] Mesh: 2.2–2.7 GHz, target 2.45e9, unit mm
- [ ] **Import Geometry…** → STEP / FCStd
- [ ] **Geometry → Add → Assignment…** substrate (dielectric) + copper
- [ ] **Geometry → Add → Port…** lumped 50 Ω at the feed (or check the FreeCAD ports)
- [ ] **Fit NF2FF to Geometry** + enabled
- [ ] **Save…**
- [ ] **Build Mesh** → **Run Simulation**
- [ ] **S-Params Viewer** → S11 minimum near 2.45 GHz

---

## 9. Common problems

| Problem | Cause / fix |
|---------|-------------|
| Import does nothing for STEP | Check the FreeCADCmd path in Settings |
| Port missing or wrong | start/stop not on the edge of the patch |
| S11 bad | feed position, patch dimensions, mesh too coarse, max_timesteps too low |
| Material wrong | assignment missing; default is copper/PEC |
| FreeCAD does not start | Settings **FreeCAD GUI** (`FreeCAD.exe` next to `FreeCADCmd`) |
| Export without STL | export in FreeCAD / FreeCAD… → Export CAD… |
| Simulation aborts / empty S-params | check mesh/port; log path `work\<project>\` |
| `[ERROR] port_alignment … is not on a mesh line` | The port coordinate was not on a grid line (e.g. placed by a port-mode click). The GUI now puts the port coordinates on the grid itself (nearby interpolated lines are moved — see "port alignment: …" in the mesh log); only right next to a metal edge an offset < 15 % of a cell remains (warning `port_snapped`). Run **Build Mesh** again after updating. |
| `AssertionError` in `openEMS.Run` | `project_run.py` has relative paths (`WORK_DIR=…`) → regenerate the script (paths are saved absolute) |
| Warning `outside the field domain` | dump/NF2FF box too small → **Fit NF2FF to Geometry**; the script warns and clamps the box into the FDTD domain |
| Domain (black frame) too large/small | **Air margin** in Sim Params → Boundary conditions (auto = λ/4 at the stop frequency, otherwise an mm value for all faces) → then **Build Mesh** + **Fit NF2FF** (see 5.6) |
| S11 flat at ≈ 0 dB, Prad ≈ 0 | port short-circuited — for the Yagi that is the boom: the preset sets `gfrp` (dielectric, assignment `boom`) at priority 5, below the lumped port (15), not `copper` |
| Own script “gone” after the run | `project_run.py` is regenerated on every run — your version is in `project_run_edited.py`; the GUI asks first (regenerate or run the script as-is) |
| 2-port missing S12/S22 | one run = one column → second run with the other `excite_port`, then merge (`examples\run_pcb_filter_example.py`) |

---

## 10. Tips

- **Preset first:** test the Patch/Yagi preset, then import your own FreeCAD geometry.
- **Clear object names** in FreeCAD (`patch`, `gnd`, `via`) — they appear as primitive names.
- **STEP import:** tessellation deflection ~0.1 mm; choose smaller for fine pins.
- **FreeCAD export helper (CLI):**  
  `examples\freecad_export_for_openems.py` (FreeCADCmd with `FREECAD_SOURCE` / `FREECAD_OUT_DIR`)
- Re-run **Build Mesh** after a material change.
- **Make script changes via "Script…"** — then the next run automatically backs up
  your version to `project_run_edited.py` and asks whether to regenerate or
  run it as-is.
- **2-port example (filter):** `Preset: PCB Filter…` in the GUI or
  `examples\run_pcb_filter_example.py` - both S-matrix columns, ready `sparams.s2p`.
- **2-port example (5.6 GHz band-pass):** `Preset: PCB Bandpass (5.6 GHz)…` or
  `examples\run_pcb_bandpass_example.py` - five open lambda/2 stubs on Teflon,
  |S11| < -10 dB from 4.90-6.45 GHz, ready `sparams.s2p`.
- **2-port example (2.4 GHz hairpin band-pass):** `Preset: PCB Hairpin Bandpass
  (2.4 GHz)…` or `examples\run_pcb_hairpin_example.py` - five folded lambda/2
  resonators on RT/duroid 6010 (eps_r 10.2, 1.27 mm), compact (~25 mm long),
  no vias, ready `sparams.s2p`.

---

## 11. Paths & tools (reference)

| Purpose | Path |
|---------|------|
| Start GUI | `app\main.py` |
| FreeCADCmd | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCADCmd.exe` |
| FreeCAD GUI | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCAD.exe` |
| openEMS (GUI preview) | `c:\openEMS` (0.0.36) |
| openEMS (simulation, recommended) | `C:\openEMS-0.37` (0.37.0), Python `C:\openEMS-0.37\venv313\Scripts\python.exe` |
| Work directory | `work\` |
| Export script | `examples\freecad_export_for_openems.py` |
| Port marker demo | `examples\freecad_add_port_marks.py` |
| Dipole + ports | `examples\freecad_dipole_ports.py`, `examples\run_dipole_ports_example.py` |
| FreeCAD port guide | `docs\FREECAD_PORTS_EN.md` |
| Yagi example | `examples\freecad_yagi_model.py`, `work\yagi_antenna\` |
| Smoke tests | `tests\freecad_gui_smoke.py`, `tests\freecad_mesh_smoke.py`, `tests\port_marks_smoke.py`, `tests\dipole_ports_smoke.py` |

---

## 12. Export & interchange (CAD, CST, ParaView)

Four output paths are meant for data exchange: **STEP** (geometry), **grid JSON**
(mesh lines), **Touchstone** (S-parameters) and **VTK** (field data). Another
solver such as CST Studio Suite reads the first three directly; VTK is the
neutral format for fields.

### 12.1 STEP — geometry to CAD / CST

**File → Export STEP…**

- What is exported is the *effective* geometry, i.e. exactly the primitives the
  simulation script is built from: analytic boxes, cylinders, spheres and
  extruded polygons plus every imported triangle mesh. Imported STEP/FCStd
  arrives **tessellated** (not as the original BREP) — the export shows what
  openEMS actually computes.
- Output: **AP214 STEP in millimetres**. The drawing unit from *Mesh → Drawing
  unit* is converted, so there is no unit guessing on the receiving side.
- **Object names are preserved**: every solid arrives in CST under the name it
  has in the Mesh Viewer / project tree (STEP `PRODUCT`).
- A **zero-thickness metal sheet** (e.g. the `patch` of the patch preset) is
  written as a **planar face**, not as a degenerate solid — openEMS only inflates
  it to 2 nm after meshing, which is useless as CAD.
- **Closed meshes** become solids, **open shells** stay shells. Both are valid
  STEP and either can be assigned a material in CST.
- Geometry that cannot be represented (a point, a line, a missing mesh) is
  reported in the log and skipped; the rest of the file is still written.
- Requires **FreeCADCmd** (as does STEP import), path under *Settings*.

> The FreeCAD dialog's “Export CAD…” is the **opposite direction** (FCStd/STEP →
> per-object STL + `openems_export.json` for the importer), not a geometry
> export.

### 12.2 Grid JSON — identical cells in CST

**Mesh → Export grid (JSON)…**

Both openEMS and the CST time-domain solver run on a rectilinear (hexahedral)
grid. Feeding CST the same line positions (e.g. via `Mesh.SetLines`) makes both
run on **identical cells** instead of two independently meshed models — which is
exactly where the two solvers would otherwise disagree.

- The source is the Mesh Viewer's CSX, i.e. the grid that was actually built (no
  re-derived estimate). Run “Build Mesh” first.
- Everything in **mm**, plus cell count, min/max cell size and the FDTD domain.
  Cylindrical meshes export `rho/phi/z`.

```json
{
  "format": "visualopenems-grid", "version": 1,
  "unit": "mm", "source_unit": "mm", "coord_system": "cartesian",
  "axes": [
    {"name": "x", "lines": [0.0, 0.5, 1.0, 2.0],
     "cells": 3, "cell_size_min": 0.5, "cell_size_max": 1.0}
  ],
  "shape": [3, 2, 2],
  "domain": {"start": [0, 0, 0], "stop": [2, 3, 1.6]}
}
```

### 12.3 Mesh-edit round-trip with the P0 toolkit

**Mesh → Export mesh edits (JSON)…** writes the manual ADD/REMOVE lines per
axis (mm) for `mesh-refine --edits-in`. **Import mesh edits (JSON)…** merges
the P0 suggestions (`mesh-refine --edits-out`) as manual lines and applies
them immediately; existing lines are not duplicated.

The exact built grid can still be written with **Export grid (JSON)…** and
used as the starting grid in the P0 run via `--grid-in`:

```powershell
python -m p0workflow mesh-refine modell.xml --axes xz `
  --edits-in gui_edits.json --edits-out p0_edits.json
```

For a study run, P0 combines the CSX export and the project JSON into a
full openEMS XML:

```powershell
python -m p0workflow setup-xml csx.xml --project project_copy.json --out base.xml
# project_copy.json or the project file *.fcsim.json
```

This starts the chain in the GUI and continues without it:
`setup-xml` → `mesh-refine` → `converge run`.

### 12.4 CSX XML

**Mesh → Export CSX XML…** / **Open in AppCSXCAD (3D)…**

Writes the full CSXCAD model (geometry + grid, no field data) for AppCSXCAD or
ParaView — useful for review and for handing the model over.

### 12.5 Field data — VTK, `.pvd`, MP4/GIF

**Simulation → Export field dumps to VTK…**

- One static `<dump>.vtr` per dump and — for time series — one
  `<dump>_0000.vtr` … per stored step plus `<dump>.series.json` (labels, files,
  times/frequencies, stride) for the built-in viewer.
- Additionally a **ParaView collection `<dump>.pvd`**: open it in ParaView and
  the whole series plays from a *single* file. The slider value is the
  **physical** step position (time for TD dumps, frequency for FD dumps), not the
  step index. The `.pvd` is rebuilt from the sidecar whenever an up-to-date
  series is reused, so older exports become complete too.
- **Incremental**: outputs newer than their dump are reused, so a second click
  finishes instantly. The per-step switch writes the series (many files);
  `step_stride` keeps only every N-th step.
- Point data: scalar `magnitude` (active) and, for xyz dumps, the vector `field`
  (real part), in raw openEMS SI units (E in V/m …).

**Simulation → Export field video (MP4)…** or **Export field animation
(GIF)…** renders the loaded series with the current Field Viewer view (fps
from *Settings*). The "Video…" dialog offers both formats; GIF only needs
Pillow. MP4 needs a **system FFmpeg installation** (`ffmpeg.exe` on `PATH`, or
`IMAGEIO_FFMPEG_EXE` pointing at it). If it is missing, the app shows a hint
with a download link; GIF works without FFmpeg. GIF is 256-colour and gets
large for long series.

### 12.6 Network data — Touchstone, CSV, ASCII

The S-Params viewer writes **Touchstone** (`.s1p`, `.s2p`, …) — the standard both
CST and openEMS read — plus **CSV** and **ASCII** tables via **Export…** or the
plot's right-click menu. CSV/ASCII contain the frequency and every Sij as
dB / phase / real / imaginary. The suggested file name follows the currently
loaded file (`reference_analytic.s2p` → `reference_analytic.csv` or
`reference_analytic.s2p`).

One FDTD run measures **one** column of the S-matrix; the automatically written
Touchstone file is only created once the matrix is complete (partial matrices
stay in `sparams.json`). A 2-port therefore needs both excitations (switch
`excite_port`, results are merged). A manual export writes missing cells as 0
and adds a warning comment to the file.

### 12.7 Images

Every viewer (S-Params, Antenna, Field Viewer) exports **PNG**.

### 12.8 Overview

| Data | Format | Direction | Consumer |
|---|---|---|---|
| Geometry | STEP (mm) | out | CAD, CST, FreeCAD |
| Grid lines | grid JSON (mm) | out | CST FDTD (Mesh.SetLines) |
| S-parameters | Touchstone `.sNp` | out / in | CST, VNA, scikit-rf |
| S-parameters | CSV / ASCII | out | Excel, MATLAB, scripts |
| E/H field volumes | VTK `.vtr` + `.pvd` | out | ParaView |
| Full model (CSX) | CSX XML | out | AppCSXCAD |
| PCB layout | ODB++ product model (folder/ZIP/tar) | in | openEMS primitives (optional ODB++ add-on) |
| CAD package | Solidcraft handoff package | in | openEMS primitives/ports (Solidcraft import) |

### 12.9 Solidcraft — CAD to openEMS

**Geometry → Import → Solidcraft Package…** reads a handoff package:
`solidcraft_openems.json` plus **one STL per body**, one **exchange snapshot**
(schema 1) or one **STEP** file. The manifest carries the EM intent: material
roles, ports, frequency, boundaries and mesh hints. The dialog previews
bodies/materials/ports and offers **Merge**, **Replace geometry** and
**Replace all** plus a reusable Solidcraft-material → VisualopenEMS-material
mapping (stored per project and globally); a re-import replaces only the same
package's bodies/ports.
Dielectrics without epsilon/tan-delta are refused, not guessed. For box/
cylinder/sphere/polygon, `geometry.mode = "primitive"` transfers the CSX
parameters **without STL**; a snapshot body made from exactly one such feature
(including a simple extruded polygon) is also imported as that primitive.
**File → Export Solidcraft Package…** is the
reverse direction (parametric manifest + `solidcraft_build.json` with named
`parameters.add` values). Details and
the package format: [`SOLIDCRAFT_IMPORT_DE.md`](SOLIDCRAFT_IMPORT_DE.md).
`tools/solidcraft_export.py` builds packages (snapshot, STEP or STL per body).
`tools/solidcraft_sweep.py` varies named parameters of a snapshot package,
imports every point and collects S-parameters, CSV and plots; without `--run`
it only plans, and `--resume` skips completed points. In the import dialog the
**Ports** tab lists the snapshot faces: one face becomes a lumped/MSL/waveguide
suggestion, two faces a lumped port between their centroids. Ports can also live
in the Solidcraft design: `com.visualopenems.ports` metadata, `PORT_*` markers,
or the native **VisualopenEMS Ports** plugin; the exporter resolves them during
the snapshot export.

### 12.10 Limits

- **STEP carries geometry only** — no materials, ports or boundaries. Assign
  them in CST using the preserved object names.
- **No field-data import**: openEMS dumps are HDF5; CST exports its own formats.
  Compare solvers via S-parameters / far fields or via VTK in ParaView.
- Units are converted to **mm** on export (STEP and grid JSON); Touchstone stays
  in Hz. The source unit is the drawing unit from *Mesh*.

---

## 13. Gallery

### 13.1 Geometry, mesh and port placement

![3D Design geometry](images/VisualopenEMS_GUI_3D_Geometry_Viewer.jpg)

*3D Design: rotatable geometry with coordinate ruler, board outline and
per-object display.*

![Mesh Viewer YZ slice](images/VisualopenEMS_GUI_Mesh-Viewer_yz.jpg)

*Mesh Viewer: YZ slice through a multi-layer board with mesh, materials,
ports and domain/NF2FF boxes.*

![Mesh and port editor](images/VisualopenEMS_GUI_Mesh_Port_Editor.jpg)

*Mesh and port editing: place a port on the geometry and inspect the port box
plus the surrounding mesh cells.*

### 13.2 Field Viewer

![Field distribution over SDARS patch](images/FIeld-Viewer_DualFeed_SDARS_Patch.jpg)

*Field distribution over the dual-feed SDARS patch, focused on the radiating
patch area.*

![Field Viewer dual-feed patch](images/VisualopenEMS_GUI_Field-Viewer_DualFeed_SDARS-Patch.jpg)

*Field Viewer: 3D field distribution over the dual-feed SDARS patch antenna.*

![Vivaldi field 1](images/VisualopenEMS_GUI_3D-Field-Viewer_Vivaldi4.jpg)

*Field Viewer: Vivaldi field slice with the antenna structure and field
magnitude together.*

![Vivaldi field 4](images/VisualopenEMS_GUI_3D-Field-Viewer_Vivaldi5.jpg)

*Field Viewer: Vivaldi field view with an additional geometry/plane overlay.*

![Field vectors](images/VisualopenEMS_GUI_Field_Viewer_Vectors.jpg)

*Field Viewer: vector glyphs on a field slice — direction and strength at a
glance.*

### 13.3 Antenna patterns and polarization

![2D antenna pattern GNSS](images/VisualopenEMS_GUI_2D-Antenna-Pattern_GNSS-Patch.jpg)

*Antenna tab: 2D E/H-plane pattern of a GNSS patch with polar grid, markers and
pattern details.*

![3D antenna pattern SDARS](images/VisualopenEMS_GUI_3D-Antenna-Pattern_SDARS-Patch.jpg)

*Antenna tab: 3D gain pattern of the dual-feed SDARS patch with the dBi colour
bar and spatial orientation.*

![Axial ratio dual-feed](images/VisualopenEMS_GUI_AxialRatio_DualFeed_SDARS-Patch.jpg)

*Axial ratio versus frequency for the dual-feed SDARS patch.*

![Axial ratio single-feed](images/VisualopenEMS_GUI_AxialRatio_SingleFeed_GNSS-Patch.jpg)

*Axial ratio versus frequency for the single-feed GNSS patch, including the
3 dB circular-polarization band.*

![Radiated efficiency](images/VisualopenEMS_GUI_Radiated_Efficiency.jpg)

*Radiated efficiency and gain versus frequency from the loaded NF2FF result.*

### 13.4 S-parameters

![S-parameter Re/Im/phase](images/VisualopenEMS_GUI_S-Paramter_RE-Img-Phase.jpg)

*S-Params Viewer: real/imaginary and phase traces over frequency with markers;
the same data can be exported as Touchstone, CSV or ASCII.*
