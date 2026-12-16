# ODB++ add-on (optional layout interface)

**Status:** optional loadable module, introduced with VisualopenEMS 0.24.4. The
base executable contains no ODB++ parser, dialog or menu code. ODB++ support is
loaded from `plugins/odbpp` next to the EXE; in a source checkout it is loaded
directly from the tracked folder `addons/odbpp`.

## What it does

The add-on reads an ODB++ product model (folder, ZIP or tar/tar.gz archive)
natively in Python (no external ODB++ library) and converts it into native
openEMS/CSXCAD primitives, analogous to the Gerber/Excellon and KiCad importers:

- **Matrix** (`matrix/matrix`): copper layer order, polarity (`POSITIVE` /
  `NEGATIVE`), dielectric/drill/mask rows and drill spans (`START_NAME` /
  `END_NAME`). Layers are ordered top-to-bottom by `ROW`.
- **Step profile** (`steps/<step>/profile`): island + holes surface; if missing,
  the board outline falls back to the copper bounding box with a warning.
- **Copper features** (`steps/<step>/layers/<layer>/features`): pads, lines,
  arcs and surfaces with positive/negative paint semantics, rotations and
  mirroring, standard symbols (round, square, rectangle, rounded/chamfered
  rectangle, oval, diamond, octagon, ellipse, triangle, hexagons, donuts,
  thermals, holes, butterfly, cross, dogbone, D-pack, home-plate shapes, moire)
  and user-defined symbols (`symbols/<name>/features`, recursive).
- **Drill layers** (`layers/<drill>/features` + `tools`): `VIA`, `PLATED` and
  `NON_PLATED` tools, finished hole diameter (`FINISH_SIZE`, fallback
  `DRILL_SIZE`), blind/buried spans from the matrix, plated barrels and
  milled/routed slots.
- **Units and attributes**: `UNITS=MM|INCH` per file, `MIL_MICRON` units for
  `.board_thickness` and standard-symbol parameters, `X`/`Y` file units for
  coordinates, `.layer_dielectric` thicknesses in file units, `STEP-REPEAT`
  detection (reported as warning; not expanded).
- **Netlists** (`netlists/refnet/netlist` or `netlists/cadnet/netlist`) plus
  `.net_name` / `.comp_name` / `.pin_name` feature attributes for automatic port
  suggestions.

The importer always centres the board at the origin. ODB++ coordinates are
standard mathematical coordinates (Y up), so `flip_y` defaults to `False`.

## Output primitives

- **Copper** (`cu_<layer>`): one primitive set per copper layer, with a
  different z height per layer evenly distributed through the board thickness.
  Three modes:
  - `sheet`: zero-thickness `AddPolygon` sheets (default, recommended),
  - `prism`: extruded `AddLinPoly` copper with `copper_thickness_mm`,
  - `mesh`: one STL/Polyhedron primitive per copper layer (faster for large
    pour layers with many cutouts; writes `.npy`/`.stl` files).

  To keep large production layouts responsive, a copper layer is
  automatically emitted as one mesh primitive even in sheet/prism mode, with
  a warning in the import report, when either:
  - the polygon-with-holes triangulation estimate exceeds
    `auto_mesh_threshold` (default `1500` triangles; `0` disables), or
  - the estimated number of separate AddPolygon parts (simple islands plus
    triangles from holed polygons) exceeds `auto_mesh_max_primitives` (default
    `128`; `0` disables).

  The second trigger also consolidates layers with hundreds of disconnected
  pads/traces/pours into one mesh primitive. The mode actually used per layer
  is shown in the layer summary (`mode`, `estimated_triangles`,
  `estimated_primitives`).
- **Substrate** (`odbpp_substrate`, priority 10): dielectric polygon between
  `-board_thickness/2` and `+board_thickness/2` with configurable εr / tanδ.
- **Vias / barrels** (`via`, `barrel_...` names): copper cylinders spanning the
  drill layer's `START_NAME..END_NAME` range, radius = finished hole radius +
  `via_plating_radius_mm`.
- **NPTH** (`npth`, priority 130): vacuum cylinders across the drill span
  (`include_npth`).
- **Slots** (`slot_...`): copper or vacuum polygon prisms for line/arc features
  on drill/rout layers.

Solder mask, silk screen, paste, component and documentation layers are shown
in the inspection stackup table but not imported as EM geometry.

## Usage

### GUI

Once installed, the add-on adds:

- **File → ODB++…** and **Geometry → Import → ODB++…**
- **Geometry → Import → Ports from ODB++…**
- **Help → ODB++ add-on…** (logs the installed status/path and opens the
  in-app help topic **ODB++ Import** with installation, format and usage
  details)

Pick a product-model folder or ZIP/tar archive. The import dialog shows the
detected product/step, layer stackup and feature counts and lets you choose
stackup fallbacks, copper mode, substrate material/εr/tanδ, drill options,
precision (arc tolerance, simplification, minimum area, outline clipping), Y
mirroring, an optional rectangular cutout/copper-layer selection (see below)
and automatic port suggestions.

The inspection step shows a wait cursor, then the actual import and the
optional port-suggestion scan run in background worker threads with a modal
progress dialog and per-layer log messages, so the GUI stays responsive on
large ODB++ files. Entering the Mesh Viewer never blocks the GUI thread while
easyMesh runs either: it uses the same background mesh worker as **Build Mesh**.
In the 3D Design view, triangle/tessellation edges of copper/mesh surfaces are
hidden by default; enable the **Mesh edges** checkbox (Scene panel) or
**Mesh edges (triangle lines)** in the context menu to show them again
(high-contrast mode keeps its bright outline).

### Cutouts and copper-layer selection

Whole production layouts are usually too large and too detailed for a useful
FDTD model. The dialog's **Ausschnitt / Kupferlagen** section therefore offers:

- **Rectangular cutout:** check the box and enter `X min/Y min/X max/Y max` in
  **original ODB++ coordinates** (mm, Y-up, not yet centred). The dialog shows
  the detected full board bounds as a guide and pre-fills them as a starting
  point. Features outside the window are rejected by a fast bounding-box test
  before their geometry is built; board outline, copper and slots are clipped
  to the window, the cutout is centred at the origin, and only drill hits with
  their centre inside the window are imported. A cutout that misses the board
  outline reports an error.
- **Grouped project tree:** imported copper primitives carry their original
  `layer_name` and are grouped by layer in the Project / Geometry panel
  (`Layer: <name>`, sorted top to bottom by z), alongside groups for
  substrate/dielectric, vias, plated holes (barrels), slots and NPTH holes.
  Each geometry heading has a checkbox to show/hide the whole layer in the
  Mesh Viewer and 3D Design (display only; hidden entries are greyed out).
  All groups start **collapsed** with native Qt expand/collapse arrows;
  double-click a heading or use the context menu **Expand/Collapse '<group>'**
  (expanded state survives tree refreshes). `Materials` and `Ports` are
  separate collapsible sections grouped by material kind / port type; their
  headings are not checkable.
- **Copper layers:** check the layers to import (default: all). Deselected
  layers are neither parsed into geometry nor added as primitives, which can
  cut runtime and memory dramatically. Selected layers keep their true z
  position from the full copper stack; the substrate still spans the full
  board thickness and through/blind vias keep their matrix spans.
- **Port suggestions** use the same cutout and layer subset, so candidates are
  restricted to the imported section and its reference layers.

Both settings are stored per project in `OdbppSpec` (`cutout_bounds_mm`,
`selected_copper_layers`) and reused on re-import. Example: on the large
`designodb_rigidflex` sample a 12 x 12 mm cutout with two selected layers and
its drill layers imports in ~2.5 s with ~140 primitives (full-board import
would need minutes and produce tens of thousands of primitives).

The options and source path are stored in the project JSON (`odbpp` section,
`OdbppSpec`), so a re-import replaces only primitives from the same source,
keeps manual material/priority overrides by primitive name, and records a
`GeometryFile` with `format="odbpp"`.

### MCP

`voems_geometry_import` accepts `format="odbpp"` (aliases `"odb++"`, `"odb"`)
and auto-detects folders/ZIPs containing `matrix/matrix` (pass `format="odbpp"`
explicitly for tar/tar.gz archives). The project's `OdbppSpec` options are
used, including `cutout_bounds_mm`, `selected_copper_layers`, `copper_mode`,
`auto_mesh_threshold` and `auto_mesh_max_primitives`; `dry_run=true` previews
the result as usual. The add-on must be installed next to the executable (or
present as `addons/odbpp` in a source checkout).

### Build / install

```powershell
# package the optional add-on ZIP into dist/
python build_odbpp_addon.py

# base EXE (still without ODB++ code)
python build_exe.py
```

Install `dist/VisualopenEMS_ODBPP_v<version>.zip` via **Help → Install
ODB++ add-on…** and restart, or extract it into `<EXE folder>\plugins\odbpp\`.
In a source checkout `addons/odbpp` is used directly.

To remove the add-on, close VisualopenEMS and delete `plugins\odbpp` (or remove
`addons/odbpp` from a source checkout). Existing projects stay readable; the
stored `odbpp` section is ignored until the add-on is available again.
As with any Python add-on, it runs in the GUI process with the same user
permissions; the split keeps the base application footprint down but is not an
operating-system sandbox.

## Files

| File | Purpose |
|------|---------|
| `addons/odbpp/addon.json` | Add-on manifest (`id=visualopenems.odbpp`, version check) |
| `addons/odbpp/app/odbpp/features.py` | ODB++ features/profile parser (L/P/A/T/B/S, arcs, attributes) |
| `addons/odbpp/app/odbpp/product.py` | Folder/ZIP/tar + gzip reader, matrix, tools, attrlist, netlist |
| `addons/odbpp/app/odbpp/symbols.py` | Standard symbol renderer |
| `addons/odbpp/app/odbpp/render.py` | Feature/user-symbol geometry, sweeping, profiles |
| `addons/odbpp/app/odbpp/importer.py` | Import options, inspection, primitives, project merge |
| `addons/odbpp/app/odbpp/ports.py` | Port candidates from netlists/pads/tracks |
| `addons/odbpp/app/odbpp/dialog.py` | Qt import dialog |
| `addons/odbpp/app/odbpp/plugin.py` | Main-window menu/controller glue |
| `app/ui/tab_help.py` | Base-app Help topics, including **ODB++ Import** |
| `app/addons.py` | Generic add-on discovery/activation/installation (AI + ODB++) |
| `app/models/project.py` | `OdbppSpec` stored in the project JSON |
| `build_odbpp_addon.py` | Packages `addons/odbpp` into the installable ZIP |
| `tests/test_odbpp_import.py` | Synthetic MM/INCH/negative-layer/ZIP/gzip fixtures and tests |

## Limits and known approximations

- `STEP-REPEAT` nested panel assembly in `stephdr` is not expanded; a warning is
  reported and only the primary step is imported.
- Negative layers need a board outline; they are built as outline minus the
  feature image. Complex paint ordering with interleaved negative features is
  reduced to union of positives minus union of negatives (matching the Gerber
  importer approach).
- Text and barcode records are ignored (not EM geometry).
- Standard symbols are rendered with fixed tessellation (round symbols use
  24-gons instead of 96-gons to keep primitive counts low); rare stencil-only
  shapes are approximated to a non-empty outline of their nominal size.
- Solder mask openings are not generated as dielectric mask layers (unlike the
  optional Gerber mask import).
- Multiple steps in one product model: the primary step (first matrix column /
  existing step folder) is imported and a warning is reported.
- Very large pours with thousands of holes are converted to one STL/Polyhedron
  mesh per layer (see `auto_mesh_threshold`); triangulation of huge layouts can
  still take tens of seconds, but runs off the GUI thread with progress logs.
- Automatic mesh build in the Mesh Viewer takes as long as easyMesh needs for
  the imported layout (shown in the log); it runs in the background and can be
  replaced/rebuilt after editing geometry.
- Cutout boundary handling: drill hits are kept when their centre lies inside
  the cutout; tracks/pads crossing the boundary are clipped. A cutout is a
  rectangle in the ODB++ X/Y plane (no rotated/polygonal window).
