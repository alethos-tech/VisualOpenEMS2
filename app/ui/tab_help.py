"""Per-tab help content + dialog for the main window tabs (English UI)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

TAB_ORDER = [
    "Geometry",
    "ODB++ Import",
    "Mesh Viewer",
    "3D Design",
    "S-Params",
    "Antenna",
    "Variable Sweep",
    "Sweep Antenna Patterns",
    "AI Add-on",
    "AI Assistant",
    "AI Project Generation",
    "AI Implementation",
    "Project Templates",
    "Polarization & Phase Center",
    "Antenna Simulation",
    "Mesh & Domain Rules of Thumb",
    "Cylindrical Mesh",
    "PEC Interiors",
    "Waveguide Port Gaps",
    "Field Viewer",
    "Export & Interchange",
    "Solver Parameters",
]

TAB_HELP: dict[str, str] = {
    "Geometry": """GEOMETRY — project tree, primitives, imported CAD

Left panel (can be hidden)
  • Project / Geometry list — grouped, collapsible tree of primitives,
    materials, ports, dumps, assignments, variables, sweeps and NF2FF.
  - Geometry grouping: PCB imports (ODB++, Gerber/KiCad) are grouped by copper
    layer from top to bottom (`Layer: <name>`), followed by
    `Substrate / Dielectric`, `Vias`, `Plated Holes (Barrels)`, `Slots`,
    `NPTH Holes` and other geometry kinds. Generic projects are grouped by
    primitive kind (Boxes, Cylinders, Polygons, STL/Meshes, Lumped Elements,
    ...). ODB++ keeps the original layer name in `layer_name`.
  - Materials/Ports grouping: `Materials` is split into kind groups
    (`PEC / Conductors`, `Dielectrics`, `Conducting Sheets`, `Lumped RLC`,
    `Ignored`); `Ports` is split into type groups (`Lumped Ports`,
    `MSL / Microstrip Ports`, `Probe Ports`, `Rectangular Waveguide Ports`,
    `Cylindrical Waveguide Ports`, ...). These section and subtype headings
    are not checkable; entries keep their usual select/edit/highlight
    behaviour.
  - All groups start collapsed so loaded projects stay compact. Group
    headings carry the native Qt expand/collapse arrow; double-click a
    heading or use the context menu **Expand '<group>'** / **Collapse
    '<group>'** to open/close it. Expanded state survives tree refreshes.
    Child rows stay in the list hidden while collapsed.
  - Every geometry group heading has a checkbox that shows/hides all objects
    of that layer/group in the Mesh Viewer and 3D Design at once (display
    only, simulation unchanged; mixed states are shown as partial). Hidden
    objects are greyed out. The checkbox is not available on Materials/Ports
    section headings.
  - Right-click inside the panel: **Add** for new geometries/ports,
    **Geometries / Ports / Fields** to select an entry, **Delete selected**
    removes it. **Show selected objects** / **Hide selected objects** also
    work on selected group headings and multiple selections.
  - Selecting a group heading does not highlight a single object; selecting a
    Prim/Port/Material entry keeps the normal Mesh Viewer/3D Design
    highlight. Group headings cannot be deleted.
  - Ctrl/Shift-click selects multiple objects.
  - Hide the panel only from the narrow handle at the far left edge or via
    View -> Project / Geometry Panel (Ctrl+B).
  • Geometry -> Add -> Box / Cylinder / Cylindrical Shell / Sphere / Spherical
    Shell / Polygon — openEMS primitives in mm (project units). Shells use an
    inner radius plus an outward wall thickness. Polygon/sphere/shells need the
    cartesian coordinate system.
    The polygon dialog previews the outline live while you type the points
    (grid in project units, numbered vertices, extruded prisms offset).
  • Geometry -> Add -> Extruded Polygon… — the same point editor with a positive
    extrusion length preset: CSXCAD AddLinPoly (a solid prism along the chosen
    normal). Add -> Polygon… remains the flat-sheet variant; setting Length to
    0 in the dialog switches an extruded polygon back to a flat AddPolygon.
  • Geometry -> Add -> Wire… / Curve… — 3-D polylines entered as "x, y, z"
    points. Wire is a round conductor (CSXCAD AddWire, radius in project
    units); Curve is a zero-thickness PEC path (AddCurve). Both are
    cartesian-only.
  • Geometry -> Add -> Lumped Element (R/L/C)… — openEMS AddLumpedElement:
    resistor/inductor/capacitor (R in Ω, L in nH, C in pF) acting along x/y/z
    between Start/Stop, with optional PEC end caps.
  • Geometry -> Variables… (also in the project panel right-click Add menu) —
    named drawing-unit values such as L = 20, W = 10. Type a name instead of a
    number in Start/Stop, Center, Radius, waveguide a/b, dump/NF2FF boxes or
    point lists, or use arithmetic such as L/2, sqrt(L*L + W*W), 2*pi*f.
    Operators + - * / // % **, parentheses, unary signs and the functions
    abs, sqrt, sin, cos, tan, asin, acos, atan, exp, log, log10, floor,
    ceil, radians and degrees are supported. Names are case-insensitive;
    functions/constants (pi, e, tau) are reserved. Point lines accept one
    "x, y" or "x, y, z" per line; commas separate the two/three expressions.
    The table shows comments and how many fields use each variable; edits and
    renames are re-evaluated everywhere at once and are only accepted when all
    expressions resolve. Settings -> Geometry variables controls the optional
    name-completion popup while typing.
  • Geometry -> Add -> Assignment… — bind FreeCAD mesh names to materials /
    boundary roles.
  • Geometry -> Add -> Material… — PEC, dielectric, conducting sheet, lumped
    RLC, or ignore.
  • Geometry -> Add -> Port… — lumped / MSL / rectangular or circular waveguide
    / coaxial / stripline / CPW / curve port (also in the Ports / Dumps
    window). Ports need the cartesian coordinate system; a coaxial port with
    openEMS 0.37 is also cylindrical-mesh aware. Coaxial, stripline, CPW and
    curve ports require openEMS 0.37; the coaxial port creates its conductors
    and dielectric itself (r_i < r_o < r_os), stripline/CPW create the centre
    conductor and need the ground planes/substrate drawn separately.
  • Geometry -> Add -> Field Dump… — region + quantity (E/H/J/…), the same
    dialog as in the Ports / Dumps window.
  • Geometry -> Import -> Gerber/Excellon… — import a PCB fabrication folder, ZIP
    or single file as copper polygon sheets and via cylinders. The stackup
    dialog asks for board/copper thickness, εr/tanδ, per-layer z and the via
    diameter limit; these values are stored in the project file. Per-diameter
    Via-Spans (through / blind / buried), Excellon slots and an optional
    solder-mask dielectric are supported in the same dialog. The dialog lists
    the selected folder/ZIP contents and marks each file as
    copper/outline/drill/mask or ignored (CSV, JSON and pick-and-place data);
    the form scrolls and the OK/Cancel buttons stay fixed.
  • Geometry -> Import -> KiCad PCB… — native `.kicad_pcb` import with the real
    stackup, tracks/arcs, SMD/PTH/NPTH pads, filled zones and exact per-via
    layer spans. Gerber/Excellon is only needed for boards exported from other
    CAD tools. Copper modes: sheet (AddPolygon), prism (AddLinPoly) or mesh
    (one STL/Polyhedron per copper layer, best for large zones with many
    cutouts).
  • Geometry -> Import -> ODB++… (also File -> ODB++…, optional add-on) —
    native ODB++ product-model import from a folder, ZIP or tar/tar.gz archive
    (matrix, profile, features, drill tools, netlists). The dialog previews
    the stackup and offers stackup fallbacks, copper mode sheet/prism/mesh,
    substrate, drill options, precision, Y mirror, an optional rectangular
    cutout and copper-layer selection. Import and port suggestions run in
    background threads with a progress dialog; complex/fragmented copper
    layers automatically switch to one STL/Polyhedron mesh per layer above
    `auto_mesh_threshold` (default 1500 triangles) or
    `auto_mesh_max_primitives` (default 128 parts; 0 disables each). Options
    and source path are stored in `OdbppSpec` (`odbpp` project section) and
    reused on re-import/MCP. Needs the optional ODB++ add-on: install via
    Help -> Install ODB++ add-on…, or use `addons/odbpp` in a source checkout.
    Details: Help topic **ODB++ Import** and `docs/ODBPP_ADDON_EN.md`.
  • Geometry -> Import -> CST Studio Package… — reads a CST *export package*,
    not the native `.cst` container. The package is a folder or ZIP with
    `manifest.json` and one STL per solid (`stl/<component>__<solid>.stl`; CST
    writes STL in metres and the manifest declares the unit). The dialog
    previews objects, materials, ports and warnings and lets you choose
    whether to import materials, ports, the frequency range and boundary
    conditions. Object names such as `PEC/trace1` are kept, STLs become
    Polyhedron primitives, and a re-import replaces only primitives from the
    same package. Floquet/unit-cell ports, dispersive/anisotropic materials,
    CST's own mesh, schematic and field monitors are reported as warnings and
    are not guessed. The matching CST VBA macro is
    `app/freecad_io/cst_export_macro.bas`; run it with the 3D project open.
    Waveguide-port coordinates require a built CST mesh, otherwise the macro
    writes a warning and skips that port.
  • Geometry -> Import -> Solidcraft Package… — reads a Solidcraft handoff
    package: `solidcraft_openems.json` plus per-body STL, one exchange
    snapshot (schema 1) or one STEP. The manifest carries EM material roles,
    ports, frequency, boundaries, mesh hints and provenance; the dialog
    previews bodies/materials/ports and offers Merge, Replace geometry and
    Replace all together with a Solidcraft-material -> VisualopenEMS-material
    mapping (remembered per project and globally). Snapshot faces are listed
    in the Ports tab; one face suggests a lumped/MSL/waveguide port and two
    faces a lumped port between their centroids. Ports can also be stored in
    the `.sc` design (`com.visualopenems.ports`, `PORT_*` markers or the native
    VisualopenEMS Ports plugin) and are resolved by `tools/solidcraft_export.py`.
    Re-imports replace exactly the bodies/ports of the same package and keep
    user-created ports.
    Dielectrics without epsilon/tand are
    refused, not guessed. `geometry.mode = "primitive"` carries box/cylinder/
    sphere/polygon parameters directly (no STL); a solidcraft snapshot with a
    single primitive feature (including a simple straight-edged extrude) is
    imported as that exact primitive too. The reverse
    **File -> Export -> Solidcraft Package** writes a primitive manifest plus
    `solidcraft_build.json`, declaring named parameters (`parameters.add`) and
    referencing them from the feature fields. `tools/solidcraft_export.py`
    builds the input package. `tools/solidcraft_sweep.py` (or MCP
    `voems_solidcraft_sweep`) re-exports the snapshot per parameter point,
    imports it and collects S-parameters, CSV and plots; planning is the
    default and solver runs need `--run`/`confirm=true`. Details:
    docs/SOLIDCRAFT_IMPORT_DE.md.
  • Geometry -> Import -> Ports from KiCad nets… — auto-suggest lumped/MSL/probe
    ports from RF/port net names, connector footprints, pads, track endpoints
    and explicit footprint properties (`openems_port`, `openems_port_type`).
    Review the candidates in the table before adding them to the project.
  • Geometry -> Import -> Ports from Gerber… — same confirmation dialog for
    Gerber/Excellon sets. Uses Gerber X2 object attributes (`.Net`,
    `.ComponentRef`, `.Pin`), an IPC-D-356 netlist if present, or a
    low-confidence board-edge fallback when no net data exists.
  • Geometry -> Import -> Ports from ODB++… (add-on) — suggests ports from the
    ODB++ netlist (`refnet`/`cadnet`), `.net_name`/`.comp_name`/`.pin_name`
    attributes and pad/track geometry; scans in a background thread with a
    progress dialog and uses the same cutout and copper-layer selection as the
    ODB++ import. Review candidates in the confirmation dialog before adding.
  • Geometry -> NF2FF -> Edit NF2FF Box… / Fit NF2FF to Geometry — far-field box
    around the antenna.

This tab (right)
  • Imported objects — names + AABB after Import Geometry or FreeCAD export.
  • Materials — material list currently used by the project.

Workflow
  1. FreeCAD… → launch FreeCAD or Export CAD (FCStd/STEP → meshes + openems_export.json).
  2. Import Geometry… / Load project (Open…) — meshes appear in the list.
  3. FreeCAD port marks (PORT_in1_start/stop or openems_port_* props) auto-fill Ports.
  4. Next: Mesh preset + Build, then Simulation Parameters, Ports / Dumps (Geometry menu), Run.

Presets (Project menu — they replace the current project)
  • Preset: Patch Antenna… — 2.45 GHz microstrip patch, one port.
  • Preset: Yagi Antenna… — 2.45 GHz Yagi-Uda + FreeCAD model (FCStd/STEP/STL).
  • Preset: PCB Filter… — 2-port microstrip notch filter on FR4, stop band at
    2.45 GHz (examples/run_pcb_filter_example.py measures both S-matrix columns).

Units: project geometry is always millimetres unless you change Drawing unit on Mesh.

Tips
  • Large PCB layouts: Gerber/KiCad polygon-with-holes filtering uses prepared
    GEOS predicates, standard round symbols use 24-gon tessellation instead of
    96-gon, and ODB++ automatically switches complex/fragmented copper layers
    to one mesh primitive (see the **ODB++ Import** help topic).
  • Double-check that every mesh name has a material assignment (or a sensible ignore).
  • Port start/stop must sit between conductor and ground / through the feed.
  • After FreeCAD export, ports are auto-added — review them in the Ports / Dumps window (Geometry menu).
  • Imported solids that form an axis-aligned box become openEMS boxes (exact metal
    edges); every other shape stays an STL polyhedron (PolyhedronReader).
""",
    "ODB++ Import": """ODB++ IMPORT — optional layout add-on (ODB++ product models)

Status / installation
  • Optional loadable module; the base executable contains no ODB++ parser,
    dialog or menu entries. In a frozen install it is loaded from
    `plugins/odbpp` next to the EXE; in a source checkout the tracked folder
    `addons/odbpp` is loaded directly.
  • Help -> Install ODB++ add-on… installs `VisualopenEMS_ODBPP_v<version>.zip`
    into `plugins/odbpp` and asks for a restart. Build the ZIP with
    `python build_odbpp_addon.py`; build the base EXE with `python build_exe.py`.
  • Remove it by closing VisualopenEMS and deleting `plugins/odbpp` (or
    `addons/odbpp` in a source checkout). Existing projects stay readable; the
    stored `odbpp` section is ignored while the add-on is missing.
  • Help -> ODB++ add-on… opens this topic (and logs the installed status/path).
  • Details and the full format/limits reference: docs/ODBPP_ADDON_EN.md /
    docs/ODBPP_ADDON_DE.md.

Menus and files (once installed)
  • File -> ODB++… and Geometry -> Import -> ODB++… — import a product model
    from a folder, ZIP or tar/tar.gz archive (must contain `matrix/matrix`,
    `steps/`, `symbols/`, ...).
  • Geometry -> Import -> Ports from ODB++… — propose ports from netlists,
    pads and tracks and review them in the confirmation table.
  • Native Python reader (no external ODB++ library): matrix (`ROW`, polarity,
    dielectric/drill/mask rows, drill spans), step profile (island+holes),
    copper features (pads, lines, arcs, surfaces with positive/negative
    paint, rotation/mirroring), standard and user-defined symbols, drill tools
    (`VIA`, `PLATED`, `NON_PLATED`, finished sizes, blind/buried spans,
    barrels, slots), `UNITS=MM|INCH`, `.board_thickness` in MIL_MICRON and
    optional `refnet`/`cadnet` netlists.
  • Output primitives: copper (`cu_<layer>`) as zero-thickness sheet
    (AddPolygon), extruded prism (AddLinPoly) or one STL/Polyhedron mesh per
    layer; substrate dielectric (`odbpp_substrate`); plated via/barrel
    cylinders (`via`, `barrel_*`); NPTH vacuum cylinders (`npth`); plated/NPTH
    slots (`slot_*`). Board is always centred at the origin; ODB++ is Y-up, so
    `flip_y` is off by default. Solder mask, silk, paste, component and
    documentation layers are listed in the stackup preview but not imported as
    EM geometry.

Import dialog
  • Shows detected product/step, stackup table and feature counts; the
    detected full board outline is shown as a guide for the cutout.
  • **Erkanntes Produktmodell** / stackup preview.
  • **Ausschnitt / Kupferlagen** (cutout and copper layers):
    - Optional rectangular cutout (`X min/Y min/X max/Y max`) in ORIGINAL
      ODB++ coordinates (mm, Y-up, not yet centred). Features outside the
      window are rejected by a fast bounding-box test before geometry is
      built; board profile, copper and slots are clipped; the cutout is
      centred at the origin; drills are kept only when their centre is inside
      the window. A cutout that misses the board outline reports an error.
    - Copper layer checklist (default: all). Deselected layers are neither
      parsed into geometry nor added as primitives. Selected layers keep their
      original z position within the full stack; the substrate still spans the
      full board thickness and via/barrel spans follow the matrix. At least
      one copper layer must stay selected.
    - Both settings are stored in `OdbppSpec` (`cutout_bounds_mm` as
      [x_min, y_min, x_max, y_max], `selected_copper_layers`) and reused on
      re-import and MCP import; port suggestions use the same cutout/layers.
  • Stackup / conversion: board thickness fallback, copper thickness, copper
    mode (sheet, prism or mesh), substrate creation/name/epsilon/tand, Y
    mirror. Precision/drills: arc tolerance, simplification, minimum area,
    outline clipping, vias, plated holes, NPTH, automatic port suggestion,
    via plating radius. **Standardwerte** restores defaults.
  • Automatic mesh fallback: even in sheet/prism mode a copper layer becomes
    one STL/Polyhedron mesh primitive (with a warning in the import report)
    when its estimated triangulation exceeds `auto_mesh_threshold` (default
    1500 triangles) OR its estimated number of separate parts exceeds
    `auto_mesh_max_primitives` (default 128; stored in `OdbppSpec`, 0
    disables each trigger). The summary lists each layer's actual `mode`,
    `estimated_triangles` and `estimated_primitives`.
  • The inspection uses a wait cursor; the actual import and the optional
    port-suggestion scan run in background QThreads with a modal progress
    dialog and per-layer log messages, so the GUI stays responsive on large
    boards. Re-imports replace only primitives from the same source and keep
    manual material/priority overrides; a `GeometryFile` with
    `format="odbpp"` is recorded.

Project tree and 3D view
  • Imported copper primitives carry the original `layer_name` and appear in
    grouped `Layer: <name>` sections sorted top to bottom by z, followed by
    `Substrate / Dielectric`, `Vias`, `Plated Holes (Barrels)`, `Slots`,
    `NPTH Holes` and other kinds. Group headings have a checkbox to show/hide
    the whole layer in the Mesh Viewer and 3D Design (display only).
  • All groups start collapsed with native Qt expand arrows; double-click a
    heading or use the context menu to expand/collapse (state survives tree
    refreshes). `Materials` and `Ports` are separate collapsible sections
    grouped by material kind / port type (not checkable).
  • In 3D Design, tessellation/triangle edges are hidden by default so copper
    pours/meshes render as solid surfaces; enable the unchecked **Mesh edges**
    checkbox (Scene panel) or the context menu entry **Mesh edges (triangle
    lines)** to show them. High-contrast mode keeps its bright outline.
  • Entering the Mesh Viewer builds a stale mesh in the background via the
    same worker as **Build Mesh**, so the GUI stays responsive while easyMesh
    runs on large PCB layouts.

MCP / project storage
  • `voems_geometry_import` accepts `format="odbpp"` (aliases `"odb++"`,
    `"odb"`) and auto-detects folders/ZIPs containing `matrix/matrix`. It uses
    the project's `OdbppSpec` options (including cutout/layers/auto-mesh
    thresholds); `dry_run=true` previews the result. The add-on must be
    installed (or `addons/odbpp` present in a source checkout).
  • The project JSON `odbpp` section stores source and all options; re-imports
    keep manual material/priority overrides by primitive name.

Limits
  • `STEP-REPEAT` nested panels are not expanded (warning; primary step only).
  • Negative layers need a board outline (outline minus feature image);
    interleaved positive/negative paint is reduced to union(positive) minus
    union(negative).
  • Multiple steps in one product model: the primary step is imported with a
    warning. Text/barcode records and stencil-only special shapes are
    approximated/ignored. Standard round symbols use 24-gon tessellation
    (instead of 96-gon) to keep primitive counts and import time low.
  • Huge pours with thousands of holes still take tens of seconds to
    triangulate, but run off the GUI thread with progress logs.
""",
    "Mesh Viewer": """MESH VIEWER - slices, cell sizes, 3D export

Colours / threshold
  - Settings → Viewer settings → Mesh-Viewer… edits the
    grid/domain/NF2FF/port/critical overlay colours, the critical-cell
    threshold and the 3D Design mesh-plane colour/opacity.

Views (tabs inside the plot area)
  • XY / XZ / YZ — 2D slice with mesh grid, primitive AABBs, ports, NF2FF box.
  • Cell sizes — per-axis cell-size plots along the domain.
  • Domain overview — bounding box and mesh resolution summary.
  • Critical cells (overlay, all views) — only the cells that cost runtime, i.e.
    the ones that set the timestep: cells below the requested min cell size,
    extremely small cells, the smallest cell of each graded axis, and — after a
    simulation — the cell the FDTD operator reported as the smallest timestep.
    Consecutive cells are merged into one region. Drawn as dashed outlines
    without fill in the slices (the grid stays visible; a finding whose axis is
    the slice normal is skipped) and as bands + markers in the Cell sizes plots.
    Grading jumps and too-large cells stay in the mesh report. Right-click →
    **"Mark critical cells (N)"** switches them on/off (default off — the
    overlay is drawn only on request; the count in the entry shows beforehand
    whether there is anything to see). The count also goes to the log
    ("Critical cells: …") and into the mesh report. The
    mark also names the geometry that forced it (e.g. `box:feed + manual`) while
    *Mesh Parameters → Attribute fine cells to their source* is on. Each mark
    states its cause (`geometry` = both faces authored, not repairable;
    `requested` = below the minimum you set in Mesh Parameters; `artifact` =
    easyMesh-made; `engine` = reported by the solver), its penalty (axis
    median / cell) and whether it is accepted. See Help → "Mesh Repair" for
    the preview, the protection rules and the global floor.
    Right-click a mark → "Critical cells (N open)": Select source in Project
    (jumps to the primitive/port named in the source; a manual source opens the
    Mesh editor and an easyMesh-only cell opens Mesh Parameters), Repair this
    x/y/z region… (preview with the lines removed, the new smallest cell and dt
    before/after; OK stores the rule in MeshSpec.mesh_repairs and rebuilds),
    Remove the offending line… (one auto line, stored as a Mesh Editor removal),
    Snap onto the neighbour line… (duplicate-scale slivers only), Accept region
    (do not repair) (stays grey, no longer an open finding) and Explain…
    (cause, source, penalty and what a repair would do). Repair is disabled for cause
    `geometry`: both faces are authored coordinates, the geometry needs that
    cell. The Mesh menu has the same actions under *Critical cells (N open)*;
    without a cursor the target is the worst open finding.

Navigation
  • Mouse wheel — zoom at cursor (works even without the toolbar zoom).
  • Double-click — reset / home view.
  • Toolbar — matplotlib pan/zoom/home/save; **Fit** resets zoom/pan.
    The slice always keeps square mesh cells (1:1), so the geometry is not
    stretched. **Maximize** hides the log panel for the full window
    height (Restore or leaving the tab brings it back), and **Pop-out…** opens
    a **maximized** separate window. The **first** Mesh Viewer visit in a
    session maximizes automatically; later visits keep the layout you chose.
  • Project change — a preset/open while the Mesh Viewer tab is already open
    loads or rebuilds the new mesh immediately; otherwise the next tab entry
    does. The next mesh is fitted automatically. A deliberate zoom/pan
    survives a normal mesh rebuild; **Fit** resets it at any time.
  • Background mesh build — when the Mesh Viewer is entered (or refreshed after
    a project/import change) with a stale mesh, the automatic easyMesh build
    runs through the same background worker as **Build Mesh** instead of
    blocking the GUI thread; the log shows "Building mesh in the background".
    An active object highlight is re-focused when the automatic build
    finishes; errors appear in the log and the Mesh Report tab.
  • Slice slider — move the cutting plane (normally snaps to the nearest mesh
    line on the slice axis). 2000 steps across the domain; hold **Ctrl** while
    dragging for 10× finer steps (20000) **and free positioning** (no snapping)
    — so you can put the plane between mesh lines. The spinbox next to it shows
    the position in mm (always exact, no snapping); the hint "· fine" appears
    while Ctrl is held.
  - Right-click in the plot area: **Mesh grid**, **Grid strength**
    (opacity/line width), **Geometry**, **Ports**, **NF2FF**, **Mesh
    editor** and **Pop-out viewer**. The toolbar keeps the slice navigation
    (view, plane, plane slider) plus Fit/Pop-out; the legend sits inside the
    plot so the mesh uses the full tab width.
  • Objects keep their real shape in every view: boxes as rectangles, cylinders
    as circles, and **polygons / extruded polylines with their own outline** — a
    hexagon patch stays a hexagon instead of turning into its bounding box. A
    polygon seen edge-on is drawn as a line (flat sheet) or a filled band
    (extruded prism); the Overview shows the outline face-on and the silhouette
    edge-on. The thick yellow selection outline follows the same shape.
  • Appearance of the objects — colour, transparency and visibility are set
    **per object** where the object is edited: select a "Prim:" / "Assign:"
    entry in the Project / Geometry list and press Enter (or double-click),
    then use the **"Mesh Viewer display"** group in the dialog. "Colour…" picks
    a fixed colour, "Automatic" returns to the per-kind colour (metal orange,
    dielectric blue, ...), "Transparency" (0–100 %) makes the object faces
    see-through so the mesh grid and objects behind them stay visible (the
    outline keeps a higher opacity), and "Visible" hides the object in the
    viewer. Everything is stored with the project, applies to the slices, the
    Overview and the pop-out, and never changes the simulation. Ports are not
    affected — they keep their own port colour.

Mesh editor (right-hand panel) - manual mesh lines
  • Mesh editor and "Port mode" are mutually exclusive: switching one on
    switches the other off.
  • Pick an axis (x/y/z), type a coordinate and "Add line" to force a grid line.
  • In a slice: a single left-click in FREE space adds a line there (on the
    editor axis; if that axis is the slice normal, the first in-plane axis is
    used) **only while "Mesh editor" is enabled**. With the editor off, slice
    clicks do not add or select mesh lines. A click ON a line (within a narrow
    band, ~0.6 % of the visible axis by default) selects
    that line instead — highlighted orange; clicking the **same line again
    deselects** it. Shift+click always adds, so you can place several lines in a
    row. The axis combo follows the click. A click near a geometry edge (inside
    the snap band, in the current slice) snaps the NEW line exactly onto that
    edge: boxes/cylinders use their AABB faces, polygons/imported outlines use
    their real contour, STL/Polyhedron primitives use their triangle edges cut
    by the slice, plus port start/stop points. The band is set via right-click >
    **Snap sensitivity**: **Zoom-relative (default)** uses the visible slice
    axis, so the band stays the same width on screen at every zoom level. The
    same span also sizes the click band that selects an existing mesh line.
    Turn it off for domain-relative snapping, then Off, Fine (0.5 %), Normal
    (1 %), Wide (2.5 %, at least 0.05 mm) or Very wide (5 %, at least 0.1 mm).
    The absolute minimum applies only in domain-relative mode.
  • Lines can only be placed INSIDE the FDTD domain: the coordinate spin is
    limited to the domain range and a click/value outside is clamped to the
    domain edge (an out-of-domain line is also ignored on build).
  • The list shows the current lines: blank = from easyMesh, "+" (green) = added
    by you, "−" (red) = an auto line you removed. Select a row and
    "Remove selected" (drop a '+', or delete an auto line) /
    "Restore selected" (undo a removal). Select several with Shift (range) or
    Ctrl (toggle); Del / Backspace removes the selection.
  • Right-click in the plot area opens a menu: toggle the Mesh editor, toggle
    "Port mode", choose the **Snap sensitivity** (Zoom-relative default, then
    Off / Fine / Normal / Wide / Very wide), delete the selected line(s), pop
    the viewer out (like the
    Antenna / S-Params viewers), **"Refresh view (keep zoom)"**
    (redraws the current view from the current mesh — view, zoom and pan stay,
    the line selection is dropped) and "Reset / Home view".
  • **Selecting an entry in the Project / Geometry list highlights that object in
    the viewer** (thick yellow outline in the slice and in the Overview; the
    slice title shows "selected: …") **and puts the slice plane on the middle of
    that object's height** — an XY slice and an object spanning z = 0…5 mm move
    the plane to z = 2.5 mm, so the object is visible in the slice. This works
    for primitives and materials (all objects of that material), for ports (their
    box), the NF2FF box, dumps and imported CAD objects (matched by
    object/material name). A programmatic list rebuild (after an edit) does not
    move the plane again; only a click in the list does. A material picked in the
    Geometry tab's list highlights its objects too; clearing the selection clears
    the highlight.

Port mode (right-click → "Port mode (click in a slice to place)")
  • This mode and "Mesh editor" are mutually exclusive: arming Port mode
    unchecks Mesh editor, enabling Mesh editor turns Port mode off.
  • Click ANYWHERE in an XY/XZ/YZ slice to place a port at exactly those
    coordinates — no snapping to mesh lines or geometry edges. The two in-plane
    coordinates come from the click, the third one from the current slice plane
    (the plane slider itself still snaps to mesh lines).
  • **The mesh follows the port**, not the other way round: easyMesh registers a
    port face as an ordinary (often zero-length) edge and may drop such a
    coordinate, so after meshing every coordinate of every **active** port box is
    re-asserted on the grid — a nearby interpolated line is moved onto the port
    coordinate (no micrometre cell), otherwise a line is inserted; metal and
    dielectric faces are never moved. The mesh log shows e.g.
    "port alignment: y 1 moved". Only a port face within 15 % of a cell right
    next to a **metal edge** keeps a tiny offset (openEMS snaps it there) — the
    mesh report then shows the warning `port_snapped` instead of aborting the
    run. Switched-off ports do not influence the mesh.
  • **The box is derived from the metal surfaces around the click.** The port
    runs into the screen (along the slice normal) and its length is found
    automatically: from the **bottom face of the clicked metal** to the **top
    face of the next metal surface below** it, including a **PEC simulation-box
    wall** (a metal that is not below is looked for above — its bottom face is
    used then). So a click on a microstrip line gives exactly the substrate
    height down to the PEC ground plane.
    Without a second metal at that spot the click is used for Start and Stop
    (give the port a length by hand).
  • The port type (lumped line / lumped area / MSL / probe) and the
    width/propagation axes are chosen in the Port dialog after the click;
    the right-click menu only switches "Port mode".
    - Default: a lumped line from the clicked metal to the next metal face
      (Start/Stop on the two faces, Direction = the slice normal).
    - Area lumped / MSL: use "Width (lumped)", "Propagation dir (MSL)" and
      "Excitation dir (MSL)" in the Port dialog; the box can also be widened
      by editing Start/Stop.
  • A red dot with its (x, y) coordinates marks the spot, then the Port dialog
    opens with the computed box prefilled (drawing units) — edit anything
    (name/type/resistance/direction/width/reverse/ends) before OK; the red dot
    stays visible while the dialog is open.
  • On OK the port is added to the project (it appears in the component tree and
    in the Ports / Dumps window) and is drawn in the slices immediately. Start
    and Stop must differ (a zero-length port cannot be excited — the dialog
    re-opens with a warning).
  • Turn port mode off in the same right-click menu (or via the log hint); with
    "Mesh editor" enabled, normal line-editing click behaviour returns.
  • Edits are applied to the CURRENT mesh immediately (the grid is re-derived
    from the last auto mesh + your overrides — no easyMesh re-run, the view is
    not reset), and stored in the project, so they survive everything.
  • Click "Build Mesh" (Ctrl+M) to rebuild from scratch and save csx.xml (the
    result is validated: cell sizes / grading / CFL): the overrides are applied
    again on the fresh auto mesh. "Rebuild from scratch…" discards ALL manual
    lines (with a confirmation) and rebuilds with easyMesh.
  • Robustness: the overrides store absolute coordinates while easyMesh rebuilds
    the grid each time. A removal therefore drops the grid line NEAREST the
    stored coordinate (within a local-cell tolerance), so a slightly changed mesh
    still matches; a removal that finds no line is reported as a WARNING in the
    mesh report (the applied counts are listed there too) — it is never applied
    to the wrong place silently.
  • Cartesian meshes only; a very small manual cell shrinks the CFL timestep.
  • Mesh menu → "New Scene (no mesh)…": shows the geometry, the FDTD domain box
    and the NF2FF box on an EMPTY grid (no easyMesh run, nothing written to
    disk). Start from the domain corners and add every mesh line by hand.

Frames (overview + slices)
  • Black dashed — FDTD domain (geometry + air margin, on mesh lines); size it on
    Sim Params → Boundary conditions (see that tab's help).
  • Purple dash-dot — NF2FF box; updated right away after Fit/Edit NF2FF
    (build the mesh first — without a built mesh nothing is drawn).
  • Colored shapes - boxes as rectangles; STL/Polyhedron primitives with their true
    triangle cross-section in slices and triangle projection in the overview
    (not just their bounding box); red dot - port center.
  • Red outline + “OUTSIDE DOMAIN” note (red text, overview panel and slice
    title) — that primitive sticks out of the black frame; openEMS would clip
    it silently. Fix: bigger air margin (Sim Params) or smaller geometry,
    then Build Mesh.

AppCSXCAD
  • “Open in AppCSXCAD” exports CSX XML and launches the 3D viewer for a true mesh review.

Tips
  • The “Mesh Viewer Scene Info” tab (in the log panel, next to Log / Mesh Report)
    shows the same info text — useful while you watch the log or the report.
  • Right-click anywhere in the log area (text, tab bar, buttons, line counter or
    the divider above it) for the log-area options: show/hide the **Log** and the
    **Project / Geometry** panel, pick a log tab, auto-scroll, Save log…,
    Pop out log…. In the text the entries Copy / Select All are above them.
    The same menu is on the status bar at the bottom edge.
  • During a run **every** output line gets the elapsed-time stamp
    (`[@ 1h50m02s]`); openEMS progress lines keep their own stamp. The
    “Timestamps” button adds wall-clock time to non-engine log messages.
  • Check that the mesh lines pass through ports and thin substrates (cell size there).
  • Very large air margins shrink useful resolution — see Simulation Parameters.
  • The viewer holds the last built CSX — rebuild after geometry or mesh changes.
""",
    "Simulation Parameters": """SIMULATION PARAMETERS — standalone window (Ctrl+Shift+P)

Opened from Simulation menu → Simulation Parameters…. Two tabs; the dialog
keeps its own copy until you Apply. (This window replaces the former Sim
Params tab — the same fields are here.)

Tab Simulation-Parameter
  Computed (read-only)
    • λ_air at f0, effective max timesteps, boundary notes.
    • Patch / geometry readout when using the built-in patch preset.
  Overrides
    • Max timesteps, end criteria (S-param stability).
    - Pre-run checks: Ask (dialog; default), Abort (refuse the run), Warn
      (log and continue) or Ignore (skip). Before Run Simulation the check
      looks for too few timesteps, fewer than three excitation periods, an
      NF2FF box in the reactive near field or cutting the geometry, and an
      off-centre NF2FF reference. The dialog lists the exact before/after
      changes; nothing is changed unless "Apply fixes and continue" is
      chosen (Continue is the default). The repair can raise NrTS, centre the
      box and fit a cutting/invalid box to the geometry, without a mesh
      rebuild. A low positive NF2FF clearance needs a larger air margin /
      Antenna simulation mode and a mesh rebuild; it is reported, not changed
      silently.
    • Boundary xmin/xmax/ymin/ymax/zmin/zmax (PEC / PMC / MUR / PML).
      “All sides equal” + “Apply to all six” sets every face in one action;
      individual faces can still be changed afterwards.
    • Air margin around geometry + min cell size.
    • Symmetry planes (CST-style): per axis None / PEC / PMC at a coordinate
      (default 0). Only the side at coordinate >= the plane is simulated and
      its min face becomes the wall; two planes keep a quarter of the cells.
      PEC (electric wall) where E is normal to the plane, PMC (magnetic wall)
      where E lies in it — for a guide whose mode has E along y: x = 0 PMC,
      y = 0 PEC. The build compares the geometry with its mirror image and
      warns when it is not symmetric, when a port lies in the removed half or
      when a lumped port is cut. A waveguide port checks the wall against its
      solved mode and stops the run if it is wrong (the wrong wall cuts the
      mode off: S11 near 0 dB). S-parameters need no correction; use the
      mode-solver waveguide port (verified). NF2FF mirrors the cut face and
      scales the port power to the full structure. Not in cylindrical mode.
    • Apply Patch Params — feeds / patch size for the patch antenna example.

  Antenna simulation (group below Boundary conditions)
    • "Antenna simulation mode" — turns on the FDTD antenna checklist
      (Help → Antenna Simulation): mesh density ≥ 15–20 cells/λ, air margin
      = PML distance × λ(f_start) on all faces (the auto λ/4-at-f_stop rule
      is too small for antennas), NF2FF far-field enabled.
    • Mesh density — low (10) / medium (15) / high (20) / very_high (25)
      cells per λ; written to the project mesh preset on Apply.
    • PML distance — multiple of λ at f_start, keep 0.50 … 1.00.
    • While the mode is on the normal Air-margin controls are disabled and
      re-derived from the band; turning the mode off hands control back to
      them (values already applied stay as they are).

Tab NF2FF-Parameter
  • Enable far-field (NF2FF) — creates the recording box + far-field post.
  • Evaluation frequencies — Mode:
      - Auto (S11 minimum): one frequency at the S11 dip.
      - N points (mesh range): N points equally spaced over the mesh
        frequency range (start/stop frequency from the Mesh tab), e.g.
        11 points from 2 to 2.8 GHz → gain vs frequency curve.
      - Frequency list: explicit entries, each with unit Hz / kHz / MHz /
        GHz (bare number = Hz), e.g. "2.4 GHz, 2.45 GHz, 2500 MHz".
    After Run: Antenna tab → Plot combo → "Gain vs Frequency".
  • NF2FF θ / φ steps — angular resolution of cuts and the 3D pattern.
  • Band grid — for more than 8 evaluation frequencies:
      - Fast (91×181): ~2.2× faster; Dmax within 0.01 dB and Prad within
        0.1% on the 41-frequency horn reference.
      - Very fast (46×91): ~3.3× faster, but Prad about 1% lower.
      - Off: the requested θ/φ grid (full 1° if 181×361).
    Single-frequency runs always keep the requested grid.
  • Box placement:
      - Automatic: enabling NF2FF immediately fits the box to the geometry
        plus the configured air margin.
      - Manual: keeps the explicit box; "Edit box…" switches to Manual
        automatically, "Fit to geometry + air margin" switches back to
        Automatic.

Domain size (black dashed frame in the Mesh Viewer)
  • There is no direct box editor: domain = geometry bbox + air margin + cell
    rounding. This is where you control it.
  - "Air margin auto (λ/4 free-space)" - ON: λ/4 at the STOP frequency, always
    εr=1 (2.7 GHz -> 27.76 mm per face). Changing Stop also changes the margin.
  - Auto OFF + "Global air margin: all six sides equal" - the single uniform
    value applies to all six faces. The six per-side fields below are disabled
    in this mode.
  - Auto OFF + Global OFF - edit xmin/xmax/ymin/ymax/zmin/zmax individually.
    This is how CST-imported boundary distances are represented. A value of 0
    puts the boundary directly on the geometry (e.g. a PEC ground at the board
    bottom). In the project JSON: boundary.air_margin = [xmin,xmax,ymin,ymax,
    zmin,zmax].
  - PCB simulation presets: "Apply sensible PCB defaults (open board)" sets
    10 mm x/y, zmin=0 (PEC ground) and zmax=10 mm, with x/y/zmax MUR and zmin
    PEC. "PCB in sheet-metal enclosure" sets all six boundaries to PEC,
    xmin/xmax/ymin/ymax/zmin=0 and uses only the "Lid height above PCB top
    (zmax)" value as the zmax margin.
  • PML size — each PML face gets PML_size+1 extra cells outside the air region
    (bigger domain). No effect on faces set to MUR.
  • Mesh preset — air cells grow up to λ/10…λ/40, so the outer frame line snaps
    to cells (a few mm off, slightly different per face).
  • After changing any of this: Build Mesh, then Fit NF2FF to Geometry so the
    far-field box stays inside the domain. Too small → "outside the field
    domain" warnings, dumps/NF2FF clamped; too large → more cells (RAM/time).

Buttons
  • Apply — writes every value into the project, mirrors them back into the
    (hidden) Sim Params panel used by run/save, and refreshes
    work/<project>/project_run.py when it already exists (a visible Script
    editor reloads it unless you have unsaved edits there).
  • Close — discards anything you edited but did not apply.
  • Apply patch (rebuild primitives) — rebuilds the patch antenna with the
    dialog's feed / patch values; the window re-syncs to the new project.
  • Fit NF2FF / Edit NF2FF — far-field box around the current geometry.

Notes
  • Second click on the menu entry re-uses the same window (it re-syncs).
  • Values always stored in Hz (the display unit is display only).

Tips
  • Effective timestep already accounts for CFL + cell size — don't force tiny max_ts without need.
  • PML on the radiation sides;PEC often fine on ground.
  • Auto air margin = λ/4 at the STOP frequency (not geometry-based) — uncheck it
    if you need a fixed, reproducible domain size.
  • Change max_timesteps / end_criteria here before a long run. **Suggest**
    next to NrTS derives a value from the built mesh (smallest cell/timestep)
    and the 201-point sweep's DFT window, plus a domain-crossing minimum.
    If Run Simulation stops with a pre-run dialog, "Continue anyway" (the
    default) runs with the current settings and changes nothing; "Apply fixes
    and continue" applies exactly the listed changes (NrTS, NF2FF centre or a
    fitted box); "Abort" leaves the project and the previous run unchanged.
  • The end criterion is entered in dB (0 dB = energy at start; the run stops
    when the residual energy has dropped by this much, e.g. -50 dB = linear 1e-5).
  • Threads (numThreads): 0 = Auto (all cores). Set e.g. 4 to leave cores free
    or to limit CPU load on shared machines — passed to FDTD.Run(numThreads=N).

Solver Parameters… (Simulation menu)
  • Separates the openEMS FDTD init + Run() options (engine, verbose,
    timestep, MaxTime, debug dumps, setup-only, …) from these mesh/excitation
    settings. See Help → "Solver Parameters" for the full description.
  • Threads (numThreads), EndCriteria (dB) and NrTS stay here.

Run script (toolbar: Script…)
  • Run Simulation writes project_run.py + project_copy.json +
    geometry_primitives.json into a fresh staging folder
    (work/<project>/staging/run-…/). The saved project JSON is not modified by
    starting a run.
  • Script… edits the project-level work/<project>/project_run.py: Save, Revert,
    Regenerate from project.
  • Run regenerates the script in staging; if the project-level script was
    hand-edited you are asked whether to regenerate or copy/run the edited file.
  • Run an edited script by hand as usual; the staging copy is the authoritative
    script of that run.

Progress (status bar)
  • During a run the status bar shows TWO bars + a TS/energy label parsed from
    the openEMS output, plus elapsed time and "converged" / "max TS reached".
    "Converged" appears only when the engine actually reached the configured
    end criterion; a warning/report that says it was not met does not count.
    If max timesteps is reached first, both bars turn red, the TS bar is
    labelled `(max)` and the energy bar keeps the real reached percentage.
    - TS bar: timesteps done / max timesteps.
    - Bottom right: current engine wall-clock runtime (`Runtime …`) and
      remaining estimate (`ETA ~…`) from the engine's live s/TS.
    – Energy bar: residual-energy convergence toward the end criterion
      (EndCriteria, e.g. 1e-5 → -50 dB) — the run's actual stopping condition,
      which the timestep count alone does not decide. The vertical marker
      shows the highest value reached (peak hold), because the live energy
      percentage can move backwards during a run.
    Both reset on each run. New Project, opening a project and importing
    geometry (including Gerber/KiCad/CST) clear the old run bars and labels
    and return the status line to Ready.

Run All Ports (Simulation menu → Ctrl+Shift+R)
  • One FDTD run per port (each port excited once) → the complete S-matrix for
    multi-port structures. Runs land in the staging folder
    (staging/run-…/multi/port<n>/) and are merged into
    staging/run-…/sparams/sparams.json + .sNp. Needs ≥ 2 ports (fewer falls
    back to a normal single run).
  • Staged results are not part of the project until "Commit staged results".
  • File → Save writes the project definition. If a staged run exists, Save
    asks whether to commit it: Yes publishes it as an immutable run, No keeps
    it in the staging folder. Save never silently commits or discards a run.

Results: staging, commit, history
  • Simulation → Commit staged results publishes the staged run under
    <project>/runs/<run-id>/ and makes it the active result. Old runs are kept.
  • Simulation → Discard staged results deletes only the staging folder.
  • Simulation → Run history lists committed runs, opens their folders and
    switches the active result set without deleting older runs.
  • Closing with staged results offers Commit and close / Keep staged and
    close / Discard and close / Cancel; a failed run needs a second
    confirmation before it is committed.
  • Opening a project detects staging folders left by an earlier session and
    offers **Load for inspection**, **Commit and load**, **Discard staging** or
    **Cancel**. Loaded results are visible immediately; Commit publishes them
    under runs/ and makes them active.
  • Save As creates a new project: staged results are copied into the new
    project, the old project file/data folder stay untouched.
  • The project JSON is written only by Save / Commit (plus explicit dialogs),
    never as a side effect of starting a run or building a mesh.
""",
    "Mesh Parameters": """MESH PARAMETERS — standalone window (Ctrl+Shift+M)

Opened from Mesh menu → Mesh Parameters…. All mesh settings in one place;
the dialog is lazy - edits never touch the project until you Apply.
Hover over any field or its left label to see what the value does.

Fields
  • Mesh preset - three checkmarked profiles; the active one is visible:
    - **Default**: balanced general-purpose mesh, 15 cells/lambda, automatic
      refined/min/max cell sizes, grading 2.0, graded metal interfaces on.
    - **Antenna**: 20 cells/lambda, min cell 0.1 mm (also Z), grading 1.5,
      circle/arc detection and graded metal interfaces; max/refined cells stay
      automatic so large antennas remain affordable.
    - **PCB**: 20 cells/lambda, max cell 0.5 mm (frequency-capped), refined
      cell 0.25 mm, min cell 0.05 mm (also for Z), grading 1.3, circle/arc
      detection and graded metal interfaces.
   Selecting a profile fills the mesh overrides below. Values are in the
   current drawing unit and are only applied when you press **Apply**.
   Air margin/PML are not changed (Simulation Parameters -> Boundary
   conditions); review the filled values and adjust for very thin or very
   large boards/antennas.
  • Frequency unit — display only (Hz/kHz/MHz/GHz); values stored in Hz.
  • Center f0 / Corner fc — Gauss excitation; editing f0/fc sets
    start/stop = f0 ± fc.
  • Excitation — FDTD waveform: Gauss (f0/fc), Sinus (f0, narrowband: S-params
    only meaningful near f0), Step or Dirac impulse (both normalised to the
    band's highest frequency), Custom waveform (CSV, time in seconds). fc is
    disabled for non-Gauss kinds; Start/Stop still define the mesh and the
    S-param band. Custom CSV is offered only when the installed openEMS has
    SetCustomExcite (0.0.36 does not).
  • Start / Stop — simulation band for mesh λ and S-params (independent
    overrides; editing these clamps f0 into the band and sets fc).
  • Drawing unit — project length unit for new primitives (default mm).
  • Coordinate system — cartesian (x/y/z, easyMesh) or cylindrical
    (openEMS CoordSystem=1, rho/phi/z). See Help → Cylindrical Mesh for
    the supported primitives, degree-based phi editing and limits.
  • Refined / Min / Min (Z) / Max cell size, Max grading ratio — cell limits.
    "Enforce min cell size (repair)" (default off) turns Min cell size into a
    hard floor on every axis (Min (Z) overrides the layer thickness): cells
    below it are merged into the smaller neighbour and the grading is re-spaced;
    cells whose two faces are authored coordinates stay and are reported as
    "not reached". While the switch is on, easyMesh does not see the floor (it
    would otherwise refine the lateral axes against the repair). The same switch
    is a checkable entry in the Mesh menu.
  • "Skip solid metal wall gaps" (default off) — do not refine the thickness
    of one solid metal primitive (e.g. a 2 mm waveguide wall). easyMesh's
    small-gap pass otherwise fills a 1.5-3 mm metal-to-metal distance with
    lines, but only when the sorted edge pair starts on a box edge; a
    waveguide-port outline at the same coordinate can hide it, so one wall
    becomes fine and the opposite one coarse. On: faces of the same metal
    primitive are skipped and the metal box edge wins over a coincident port
    outline. The mesh report/Viewer then shows both walls at the normal cell
    size instead of one at the minimum.

Readout (live, before Apply)
  • λ_air at f_max, max/target cell size, current preset + frequencies.
  • Computed from the draft buffer, not from the project.

Buttons
  • Apply — writes into the project (f0 ± fc mirror), mirrors the values into
    the hidden mesh form, and refreshes work/<project>/project_run.py when it
    already exists.
  • Close — discards unapplied changes.

Notes
  • Second click on the menu entry re-uses the same window (it re-syncs).
  • Build Mesh (Ctrl+M / Mesh menu) reads the project, so
    Apply first, then Build. The build runs in a background thread — the UI
    stays responsive, the button is disabled until it finishes and the log
    panel shows progress.
  • Domain size (black dashed frame in the Mesh Viewer) is NOT here — it
    comes from air margin / boundary: Sim Params → Boundary conditions.
  • Hard cell limit — after meshing, every cell (including the PML region
    easyMesh stretches) is capped at λ_air(f_max)/10. Cells slightly larger
    than that used to abort the run with "cell_too_large"; they are now split
    automatically, so any preset builds a valid grid (the preset still sets the
    characteristic air cellsize).
  • Min-cell enforcement — the mesh report prints "Min cell enforcement …
    requested x/y/z …" and one "achieved" line per axis, with the reason when a
    genuine gap keeps a smaller cell ("not reached: the remaining cells are
    bounded by authored coordinates"). Cylindrical meshes are not repaired (the
    build log says so). See Help → "Mesh Repair" for the full rules.
""",
    "Mesh Repair": """MESH REPAIR — fix the cells that cost runtime (opt-in)

What it is
  The mesh report and the Mesh Viewer mark the cells that set the FDTD
  timestep ("critical cells"). Mesh Repair is the opt-in way to remove the
  ones the geometry does not need. It is a mesh post-process: no solver run,
  no random numbers, and the result is stored in the project, so the preview,
  the next Build Mesh and the generated solver script produce the same grid.

  Everything is off by default; presets and old projects reproduce their meshes
  unchanged until you tick a switch or apply a rule.

Where to find it
  • Mesh Viewer, right-click a mark → Critical cells (N open)
  • Mesh menu → Critical cells (N open) — the same actions; without a cursor
    the target is the worst open finding
  • Mesh menu → Critical cells → "Repair all open regions (grouped)…" —
    one preview and one apply for every open, repairable finding. Marks of
    one axis that share grading room are merged into one region; floor
    "auto (per region)" keeps each region's own rule, a value applies the
    same minimum cell to all. Each region is stored as its own rule.
  • Mesh menu / Mesh Parameters → "Enforce min cell size (repair)"

What a mark tells you
  label       axis, cell size, number of cells, smallest cell, penalty
  cause       geometry    both faces are authored coordinates — the geometry
                          needs this cell; NOT repairable
              requested   the cell is below the Min cell size you asked for
              artifact    easyMesh made it (arc/circle detection, grading,
                          PML transition); repairable
              engine      the solver reported this cell as the smallest
                          timestep (only after a run)
  penalty     axis median / cell: how much slower this cell makes the run
  accepted    the region is marked "do not repair"; it stays visible (grey)
              but is no longer an open finding
  source      the geometry at the faces (e.g. box:feed + manual) while
              Mesh Parameters → Attribute fine cells to their source is on

The actions (per mark, and in the Mesh menu)
  Select source in Project…
      Selects the primitive or port named in the source and focuses the slice
      on it; a manual source opens the Mesh editor, an easyMesh-only cell opens
      Mesh Parameters. Available from the Mesh Viewer right-click menu (the
      Mesh menu has no cursor to pick a mark).
  Repair this x/y/z region… (Mesh menu: "Repair the worst open region…")
      Opens a PREVIEW before anything changes:
        - the floor (minimum cell) it will keep — raise it to coarsen further,
        - lines removed / moved and the new smallest cell,
        - the CFL timestep before/after and the expected cell count,
        - "Apply repair" is disabled while nothing would change.
      Apply stores a rule in MeshSpec.mesh_repairs; the grid is rebuilt with
      it. The rule runs inside generate_mesh() as the LAST step (after
      easyMesh, interface refinement, port alignment, the max-cell cap and the
      manual lines), so preview and solver script agree.
  Remove the offending line…
      Deletes ONE auto grid line; the two cells merge. Stored as a normal Mesh
      Editor removal (manual_mesh_lines_removed). Disabled when both faces are
      authored coordinates. May leave a grading jump — Repair re-spaces instead.
  Snap onto the neighbour line…
      Only for duplicate-scale slivers (cell < 0.1 % of a normal cell): the two
      lines are the same coordinate up to float noise; the auto one is dropped.
      Disabled for a real gap (snapping would delete a line the geometry needs).
  Accept region (do not repair)
      Stores the region in MeshSpec.accepted_cells. The mark stays (grey) and
      the report counts it as accepted instead of an open finding. Use it when
      the geometry genuinely needs the cell (cause geometry) or when you accept
      the runtime cost.
  Explain…
      Cause, source, penalty and what the default repair would do (read-only).

What the repair may and may not touch
  Never removed: authored coordinates — domain edges, primitive faces
  (box/cylinder/polygon/STL), port/dump/NF2FF faces and manual mesh lines. They
  are passed to the repair as "protected" (computed once from
  source_coordinates). A cell with BOTH faces authored is "geometry" and is
  never merged; a cell with one auto face may be merged.
  The repair merges a too-small cell into its SMALLER neighbour (removes the
  inner line), re-spaces the grading only around the cells it created (max
  grading ratio from Mesh Parameters) and splits cells above the hard
  λ_air(f_max)/10 cap. It never moves an authored line.

Enforce min cell size (repair) — the global floor (V2)
  Mesh Parameters → "Enforce min cell size (repair)", or the Mesh menu entry.
  • "Min cell size" becomes a hard floor on every axis; "Min cell size (Z)"
    overrides the layer thickness.
  • After easyMesh every cell below the floor whose faces are not both authored
    is merged into its smaller neighbour and the grading is re-spaced. Genuine
    gaps stay and are reported.
  • While the switch is on the floor is NOT passed to easyMesh: easyMesh reacts
    to Min cell size by re-refining the lateral axes (measured on
    Filter_new_test1: cells x2.42 at dt only x1.35), which the repair would then
    have to undo. Decoupled the same project gives dt x1.45 at cells x0.98.
  • The report lists, per axis, the requested floor and the achieved minimum,
    e.g. "z: achieved 0.035 mm — not reached: the remaining cells are bounded by
    authored coordinates (the geometry needs them)".
  • Cylindrical (polar) mesh: not available; the build log says so. The switch
    only acts when Min cell size (or Min cell size (Z)) is set.

Storage (MeshSpec — old projects load with the defaults)
  mesh_repairs          list of {axis, lo, hi, floor, expand} (V1 rules)
  accepted_cells        list of {axis, lo, hi} ("do not repair" regions)
  enforce_min_cellsize  bool, default False (V2 switch)
  The repair is deterministic: it only removes lines it is allowed to remove
  and adds split lines above the max-cell limit.

Limits
  • It cannot fix a grading jump outside the expanded interval; the preview
    warns with the remaining ratio.
  • A genuine gap (both faces authored) stays — no setting can coarsen it away.
  • The floor is a minimum, not a target: merging is pairwise, so the achieved
    cell can be up to ~2x the floor (the report shows the real value).
  • Repair changes the mesh, not the physics: check the mesh report and the
    timestep before/after, and re-run the simulation after a repair.
""",
    "PEC Interiors": """PEC INTERIOR COARSENING — remove mesh lines inside solid metal

What it is
  Mesh → Coarsen PEC interiors… removes grid lines that lie strictly inside a
  solid PEC box. FDTD represents PEC as a boundary: fields do not penetrate, so
  cells inside the metal only cost runtime. The pass is app-side (after
  easyMesh), previewed, and stores mesh_repairs rules with kind=pec_interior.

Eligibility (important)
  The grid is global per axis: a line at y=c is used at every x/z. A line can
  only be removed when the PEC box spans the FULL simulation domain in the
  other two axes. Then the whole transverse plane at that line is metal.
  Examples:
    • waveguide wall (full x/z cross-section, 2 mm thick in y) → the y interval
      is eligible;
    • enclosure floor (full x/y, 2 mm thick in z) → the z interval is eligible;
    • a PEC block in the middle of the air → skipped: removing a line there
      would coarsen the air beside it;
    • a box that fills the full axis itself has no thickness to coarsen.

Usage
  1. Build Mesh (Ctrl+M) — the action needs a built grid.
  2. Mesh → Coarsen PEC interiors…
  3. The preview lists eligible intervals, skipped boxes, removed lines, cells,
     dt(CFL) and the expected runtime.
  4. Floor = minimum cell inside the PEC. Default = project Max cell size.
     Raise it (up to the hard cell limit, the smaller of Max cell size and
     λ/10) for fewer cells.
  5. Apply repair stores one mesh_repairs rule per interval and applies it to
     the current grid. Build Mesh and the solver script reproduce it.
  6. Mesh → Clear PEC interior rules drops the rules; Build Mesh restores the
     fine grid. Lowering the floor also needs Clear + Build: the pass only
     removes lines, it never adds them back inside a PEC.

Worked example: WR-62 hollow waveguide (10 GHz, Max cell 1 mm)
  Before: y 36 lines — left wall 8 × 0.25 mm, right wall 2 × 1 mm; z 34 lines,
  both walls 4 × 0.5 mm; 175560 cells, dt 0.5633 ps.
  After (floor 1 mm): y wall −2…0 becomes 2 × 1 mm, 15.7988…17.7988 is already
  2 × 1 mm, both z walls become 2 × 1 mm; y 30, z 30 lines; 127832 cells,
  dt 0.7182 ps — about 1.75× shorter estimated runtime.
  Not eligible: the wall boxes' x intervals do not span the full y/z
  cross-section, so x stays at 153 lines. With "Skip solid metal wall gaps"
  already on, easyMesh produces the 2 × 1 mm y walls; the PEC pass then only
  coarsens z.

Examples of what is skipped
  • a 10 × 5 × 4 mm PEC block in the middle of the domain: all three axes are
    shared with air, so there is no eligible interval — the dialog lists it
    under "Not eligible".
  • a PEC sheet (zero thickness): nothing to coarsen.
  • a cylinder: Phase 1 supports axis-aligned boxes only.

Protection
  Ports, dumps, NF2FF edges and manual mesh lines are authored coordinates; a
  line at the same coordinate stays even if it lies inside the PEC region. The
  PEC faces themselves always stay, so the metal boundary is unchanged.

Limits
  • Only axis-aligned boxes (Phase 1).
  • Cells inside PEC are still bounded by the hard max cell size; a 2 mm wall
    with Max cell 1 mm keeps 2 cells. To get one 2 mm cell, raise Max cell size
    (Mesh Parameters) to ≥ 2 mm, then run the pass again.
  • The pass only coarsens; to undo, Clear PEC interior rules and Build Mesh.
  • It changes runtime, not the physics: the PEC surface and every field region
    keep their lines. Verify dt and the mesh report after applying.
""",
    "Waveguide Port Gaps": """WAVEGUIDE PORT BOX GAPS — do not mesh the port thickness as a slot

What it is
  Mesh Parameters → "Skip waveguide port box gaps" (default off). easyMesh's
  mesh_small_gaps() treats every 1.5..3 mm distance between adjacent edge
  records as a small metal slot and fills it with lines. A rectangular or
  circular waveguide port is a box (e.g. 2 mm thick along the propagation
  axis); both of its faces are registered as port edges. The box thickness is
  therefore refined to Min cell size even though it is not a physical gap.
  Only the port planes need to be on grid lines.

What the old behaviour does (WR-62 example)
  Port at x = -50 … -48 (2 mm), Min cell 0.25 mm:
  mesh_small_gaps() fills the box with 7 cells of 0.2857 mm:
    -50, -49.714, -49.429, -49.143, -48.857, -48.571, -48.286, -48
  SmoothMeshLines then grades from this fine band into the surrounding cells.
  In front of the port (PML/air side, 0.9115 mm cells) this creates the visible
  sequence -50.332, -50.756, -51.297, -51.986, -52.865 … (0.33..0.91 mm).
  On the guide side the 1.0 mm Max-cell cap hides most of it, so the mesh looks
  asymmetric around the port.

Why it is not cosmetic
  The port box thickness is not resolved by the FDTD mode; the analytic port
  profile is evaluated on the port plane. Removing the fine band:
    • x lines 153 → 151, cells 175,560 → 173,250 (-1.3 %);
    • dt(CFL) 0.5633 → 0.6216 ps (+10.3 %) with the original 2 mm walls;
    • dt(CFL) 0.7182 → 0.8528 ps (+18.7 %) when the walls are already
      coarsened by "Skip solid metal wall gaps".
  The accuracy is unchanged: 1.0 mm is already ~lambda_g/95 at 10 GHz; 0.286 mm
  in the feed is over-resolution. The port planes (-50/-48) stay on the grid and
  the mode profile/cross-section is untouched.

What is skipped
  Only gaps where *all* edges at both coordinates are waveguide ports
  (openEMS.ports.WaveguidePort: RectWGPort, CircWGPort). A coincident metal
  face disables the skip. Lumped and MSL ports are never skipped because their
  gap can be a real feed gap. The z branch of mesh_small_gaps() uses the same
  check.

Upstream integration note (easyMesh)
  In easyMesh/meshingUtils.py:
    • read global_mesh_setup["skip_waveguide_port_gaps"] in mesh_small_gaps();
    • before the gap fill (x/y and the z branch), call a helper that checks
      every edge at the two gap coordinates and returns True only if all are
      instances of openEMS.ports.WaveguidePort;
    • continue the loop without touching mesh_data; keep the normal port
      anchor lines (add_ports_to_mesh_data / port_anchor_lines) intact.
  The VisualOpenEMS submodule contains exactly this change (helpers
  _is_waveguide_port / _is_waveguide_port_pair); it is additive and default-off,
  so it can be upstreamed without changing existing meshes.

Verification
  WR-62 preset, Min cell 0.25 mm, Max cell 1.0 mm:
    off: x min 0.332 mm, 153 x lines, cells 175,560, dt 0.5633 ps
    on:  x min 0.600 mm, 151 x lines, cells 173,250, dt 0.6216 ps
  With "Skip solid metal wall gaps" on: dt 0.7182 → 0.8528 ps.
  Port planes -50 and -48 remain, the port validator reports no alignment
  error, and the x mesh in front of the port has no 0.33..0.91 mm band.
""",
    "Cylindrical Mesh": """CYLINDRICAL MESH — openEMS CoordSystem=1 (rho/phi/z)

What it is
  • Mesh Parameters → Coordinate system = cylindrical switches the solver
    and the mesher to openEMS cylindrical coordinates (rho, phi, z).
    easyMesh is bypassed entirely — a dedicated polar mesher fills the
    grid (no easyMesh fork changes); phi always spans the full turn
    0..2π (closed cylinder) and the rho=0 axis is always a mesh line.

Geometry in cylindrical mode
  • Allowed primitives: box (= wedge in rho/phi/z) and cylinder.
    The editors show rho/phi/z suffixes; phi is shown in DEGREES and
    stored as radians in the project.
  • NOT supported: STL / FreeCAD imports, polygons, polyhedra — the run
    aborts with a clear message. Use the Cartesian system for those.
  • Ports: the x/y/z direction and mesh-dir letters keep their meaning
    x=rho, y=phi, z (openEMS always uses x/y/z letters, also here).

Boundaries & margins
  • Boundary rows are relabelled rho-/rho+/phi-/phi+/z-/z+; the phi rows
    are disabled (they do not exist on a full-turn cylinder).
  • Air margin: only rho+ and z-/z+ count. rho- is the axis (no margin),
    phi+/- are unused — explicit values there are ignored (noted in the
    mesh report).

Results & limits (v1)
  • Field dumps work; the dump domain check runs on rho/phi/z extents.
  • Ports / S-params are NOT supported in cylindrical mode with the
    installed openEMS build: its LumpedPort is not cylindrical-mesh aware
    (Capacity=NaN poisons the whole field). Add/Edit Port is disabled and
    a run with ports aborts with a clear message. Free-response runs
    (no excitation, e.g. cavity analyses with dumps) still work.
    The cylindrical-aware CoaxialPort exists only in openEMS >= 0.37.
  • NF2FF far-field is NOT supported in cylindrical mode — checkbox and
    Fit/Edit stay disabled and the run prints a skip message.
  • Validation labels the axes rho/phi/z and checks the phi axis against
    lambda via ARC length at the outer radius.
  • Best for: cylinders, coax-like feeds and rotationally symmetric
    structures where a cartesian grid would staircase curved walls.
""",
    "Ports / Dumps": """PORTS / DUMPS — excitation, field dumps, NF2FF

Opened from Geometry menu → Ports / Dumps… (Ctrl+Shift+D) — a modeless window
with live editors: changes apply immediately (no Apply/Close round-trip).

Ports
  • Double-click a port (or Edit Port…) — name, type (lumped / MSL / rect or
    circular waveguide / coaxial / stripline / CPW / curve), resistance,
    direction, **Width (lumped)**, start/stop, mesh dirs, **Active**, excite
    flag.
  • **Width (lumped)** (only for lumped ports): "Line (no width)" = a 1-D port
    (Start/Stop differ only along Direction), or "Area - as wide as the metal
    (x/y/z)" = an area/sheet port widened to the metal the port was placed on
    along that axis. Changing the mode rebuilds the box immediately in the
    dialog (line → collapses the transverse axes to the middle, area → widens to
    the metal and flattens the other transverse axis). Ports without a saved
    metal (manual entry, old projects, imports) use the metal under Start, and an
    area mode that is still a line is repaired on OK; a hand-edited non-zero
    width is left alone. openEMS only sees the box, so the generated script
    needs no change: the Resistance is the total box resistance (a 50 Ω wide
    port stays 50 Ω).
  • **Active** (checkbox in the dialog, "Active on/off" button in the window):
    switch a port off without deleting it. An inactive port stays in the project
    (list/tree show "[off]", it is drawn grey/dashed in the Mesh Viewer) but is
    **not written to the simulation**: no AddLumpedPort/MSLPort, no port number
    (the remaining active ports are numbered 1, 2, 3 …), no S-parameter column,
    ignored by "Run All Ports" and by the mesh validators. Handy to keep spare
    ports around while simulating a subset.
  • **Reverse** (checkbox in the dialog, list/tree show "[rev]"): flips the port
    direction by swapping Start and Stop **when the run script is generated**.
    openEMS takes the port polarity from sign(Stop − Start) — the lumped
    excitation and current probe change sign, an MSL port gets the opposite
    propagation sense — so that port sees the S-parameters from the other
    direction. Its box does not move in the viewer and the project keeps its
    original Start/Stop. Handy when a port ended up facing away (e.g. after
    copying a layout or when comparing the S21 phase with another tool).
    Not used for rect waveguide ports (their mode direction is the Direction
    field); the generated script logs that.
  • S-param reference (normalisation) is chosen per port in the Port dialog:
      Auto (default)  openEMS' own reference. A lumped or curve port uses its
                      resistance R; MSL, coaxial, stripline and CPW ports use
                      the line impedance openEMS extracts from the geometry,
                      waveguide ports the analytic wave impedance (CalcPort
                      without ref_impedance).
      Port resistance — force R (Feed_R for MSL), e.g. a 73 Ω lumped feed.
      Fixed value     — renormalise to a value such as 50 Ω.
    Port resistance appears only for lumped/MSL/curve; Fixed value works for
    every port type. Internally, Port resistance/Fixed value pass
    ref_impedance to CalcPort; Auto omits it, so openEMS keeps its own Z_ref.
    The .s1p/.s2p header and sparams.json record the excited port's reference.
    If several ports use different references, select Fixed value on all of
    them for one common Touchstone z0.
  • Resistance / Feed_R is the termination of a lumped or MSL port, not
    necessarily its S-param reference: an MSL port defaults to the extracted
    line impedance. A 50 Ω line with Feed_R=50 is unchanged; a line with a
    different Z0 is referenced to that Z0. This matches openEMS' CalcPort()
    default and its S-parameter documentation.
  • MSL (microstrip) ports also expose Propagation dir / Excitation dir: leave them on
    (auto) to derive both axes from the port box (propagation = longest edge, excitation
    = shortest); set them explicitly for unusual orientations. MSL ports are built after
    the mesh (the strip + port need the grid lines).
  • Rule of thumb — which port type:
      Antenna / wire / diode-style feed (a lumped source across a gap)
        → Lumped port  =  CST "Discrete (Face) Port".
      Wide metal (strip / pad / sheet) fed across a gap
        → Lumped port, width = metal width (area port) — same 50 Ω, but the
          current is spread over the real metal width.
      Feed on a microstrip line / planar circuit (guided mode, defined Z0)
        → MSL port     =  CST "Waveguide / MSL Port".
    A lumped port is a quasi-lumped source (default S-params referenced to its
    Resistance); an MSL port names the guided mode at the line cross-section
    (default S-params referenced to the extracted line impedance). Use the MSL
    port only where a real line with a defined characteristic impedance exists.
  • Remove Port — delete the selected entry (inactive ports can just stay off).
  • FreeCAD PORT_in1_start/stop or openems_port_* properties are imported automatically.
  • Settings → Port defaults — type, R, excite, mesh dirs used when FreeCAD omits them
    (PORT points are geometry only). Explicit openems_port_* values always win.
  • Excite exactly one port — one FDTD run measures ONE S-matrix column (S11 + S21 for a
    2-port). Other columns = more runs with a different port excited ("Excite" flag),
    merged afterwards: examples/run_pcb_filter_example.py does this for the 2-port
    PCB filter preset (toolbar: Preset: PCB Filter…).

Dumps
  • Enable field dumps — writes E/H/J/D/B (and optional SAR) fields for
    AppCSXCAD / ParaView.
  • Geometry -> Add -> Field Dump… — region + quantity and the CSXCAD AddDump
    parameters:
      – Quantity: E, H, J (electric current density), Jtot (rot H), D, B,
        SAR (local), SAR1g, SAR10g, SARraw, custom.
      – SAR1g/SAR10g/SARraw are frequency-domain only; the dialog forces
        that automatically. SARraw is raw SAR integration data, not a normal
        field plot.
      – custom opens the numeric CSXCAD DumpType (e.g. 12 = J, 21 = 1 g SAR).
      – File type: HDF5 (.h5, default) or VTK (.vtr written directly by
        openEMS — handy for ParaView / the Field Viewer tab).
      – Interpolation: None / Node (default) / Cell.
      – Frequency (FD dumps) or an optional Frequencies list (e.g.
        "2.4 GHz, 2.45 GHz") that overrides it.
      – Opt. resolution (x/y/z) uses CSXCAD OptResolution to resample the
        dump box; leave all three at 0 to use the mesh.
    Start/Stop buttons: "Fit to geometry" (structure bbox + margin) and
    "Use NF2FF box" (reuse the NF2FF integration box) — start != stop in at
    least one axis, otherwise the dump is a single point and shows nothing.
  • Time-domain dumps (uncheck "Frequency domain") store a whole time series in
    one file (FieldData/TD: 00000000, 00000062, …) — no per-step files on disk.
  • "Spatial sub-sampling" (x/y/z) is CSXCAD's 'sub_sampling': 1 = every mesh
    line (full resolution), N = every Nth mesh line (coarser dump). It does NOT
    control the time steps; leave it at 1 unless the dump is huge.
  • To SEE the temporal evolution: make a time-domain dump, Run, then open the
    Field Viewer -> "Export project dumps to VTK" (writes one .vtr per stored
    step + <name>.series.json) and use the "Time" slider / "Play". openEMS
    stores about 8 samples per period of the highest frequency, so a 12 ns run
    is ~470 frames and several GB per field. "every N. step" next to per-step
    keeps only every Nth sample (e.g. every 4th ≈ 118 frames, 1/4 the disk
    space); the Time slider still spans the whole run. With
    File type = VTK, openEMS writes the .vtr series directly.
  • Disk space: a full 3D time-domain dump needs
    cells × 3 components × 4 B × stored steps — easily hundreds of GB. The
    Field Dump dialog shows the estimated size live (and turns red when this
    dump alone exceeds 80 % of the free space). The Run preflight estimates all
    enabled dumps + the NF2FF faces and warns before starting. If a run fills
    the disk, openEMS leaves truncated .h5 files:
    NF2FF then reports no antenna pattern and the VTK export skips that dump.
    Free space, disable the 3D Et dump (or use a plane dump / coarser spatial
    sub-sampling), and rerun. A frequency-domain dump with one frequency gives
    exactly one VTK frame; use a time-domain dump for a sequence.

NF2FF
  • Enable NF2FF box — far-field box for pattern results.
  • Edit / Fit NF2FF to Geometry — box around the antenna. Fit keeps an equal
    margin on all six faces (symmetric about the geometry) so the far-field
    pattern is not tilted/egg-shaped, and sets the evaluation centre to the box
    centre (nf2ff.center = (start+stop)/2) — an off-centre reference distorts
    the pattern even with a symmetric box. In antenna mode the margin is
    NF2FF box × λ(f_start); otherwise Fit uses λ/2 at f_max, clamped to 80 %
    of the air margin. A box closer than λ/4 sits in the reactive near field
    and overestimates Prad/efficiency (the run log warns), so use Fit or
    antenna mode. (Only one box: the FDTD domain, with the NF2FF box inside
    it; the box must stay inside the domain.)

Tips
  • Port vector direction must cross the intended gap (feed) and be meshed.
  • Resistance 50 Ω default — change globally in Settings if your system differs.
  • After editing ports, rebuild the mesh before Run.
""",
    "3D Design": """3D DESIGN - read-only 3D inspection of the current project

The tab uses the same embedded VTK pane as the Field Viewer, but without
field, slice or playback controls. It always follows the current project;
geometry / port / NF2FF edits are shown as soon as the tree refreshes.

Scene
  - Geometry: project boxes, cylinders, spheres, polygons and imported STL.
    Per-object colour, transparency and visibility from the project are used,
    including the show/hide checkboxes on geometry group headings in the
    Project / Geometry tree (display only).
  - Mesh edges: off by default. Normal display hides triangle/tessellation
    edges on geometry surfaces so copper pours, polygons and imported STL
    meshes render as clean solid surfaces instead of showing lines between
    segments. Enable the **Mesh edges** checkbox in the Scene panel (or
    **Mesh edges (triangle lines)** in the right-click menu) to draw them
    again. High-contrast object mode still draws its bright outline; the
    pop-out copies the option.
  - Viewer colours: Settings → Viewer settings → 3D Design…
    edits the background, X/Y/Z axes, ruler labels, domain/NF2FF/port outlines,
    selection outline, geometry opacity and overlay transparency. The palette
    applies live to this tab and its pop-out; Preview/Cancel/Save work like
    Viewer settings. Per-object material colours stay in the project.
  - Opacity: global geometry opacity (100 % = solid) is also available in the
    scene panel; the saved default comes from Settings → Viewer settings →
    3D Design…
  - Domain box: exact simulation area when the Mesh Viewer has a built CSX;
    otherwise the geometry bounds plus the project's boundary air margins.
    When it is switched off, the numeric ruler, the in-scene triad and the
    camera fit follow the visible geometry/port bounds.
  - Ports: red boxes for active ports, grey for ports switched off.
  - NF2FF box: purple wireframe while NF2FF is enabled.
  - Selecting a Prim or Port row in the Project / Geometry list outlines the
    object in yellow here (and in the Mesh Viewer). A second click on the
    selected row toggles the highlight.

Coordinate system / tape measure (right-click menu)
  - Show axes (X/Y/Z), axis labels and a numeric coordinate ruler around the
    scene. The static ruler is labelled in the project drawing unit (mm by
    default); ruler, triad and camera fit follow the visible bounds when the
    domain box is off.
  - Optional "Corner axes": a small fixed-size X/Y/Z triad in the lower-left
    corner, independent of the scene size and camera zoom.
  - The ruler placement can be closest/farthest to the camera, on the outer
    box edges or on static edges/triad; the tick marks can be outside, inside
    or on both sides.
  - A very short axis (e.g. the Z axis of a flat PCB, or any axis in a small
    window) hides its numeric labels and minor ticks until you zoom in enough
    for them to fit; the axis line and title stay visible.
  - Axes size (0.5× … 3×), axes location (scene lower/upper corner, world
    origin or scene center) and label size (10 … 24 pt) are selectable.
  - Optional "Axis tape": tick marks and numeric coordinate values directly
    on the X/Y/Z arrows (project drawing unit). "Axis tape uses" selects
    X/Y/Z individually if the labels get crowded. This is independent of the
    cube ruler around the scene bounds.
  - "Reset coordinate options" restores the defaults.
  - Measure distance (tape, 2 clicks): click two points on the geometry; the
    line, end points and distance label stay in the scene. The measured value
    is shown in the project drawing unit (mm by default). Clear measurement
    removes all tape lines.
  - Right-click on the side panel, the bottom strip or directly in the 3D
    view (a short right-click without dragging opens the menu).

Navigation
  - Left mouse drag: rotate; middle drag: pan; wheel / right drag: zoom.
  - View combo: isometric / axis views; Fit keeps the direction and fits the
    current scene.
  - Pop out: separate 3D window; AppCSXCAD opens the external full 3D editor
    when a built CSX is available.

Notes
  - The view is intentionally read-only; edit objects in Geometry / Ports.
  - Port / NF2FF boxes are shown in project drawing units. If the domain box
    looks unlike the Mesh Viewer, build the mesh once so the exact CSX domain
    can be used.
""",
    "S-Params": """S-PARAMS — results, Smith chart, markers

After a successful Run
  • Loads Touchstone (sparams.sNp) + simulation JSON from the work folder.
  • Files & traces: up to four files. Add… opens a checkbox picker of the
    current folder (Browse… adds another folder; no Ctrl-click needed);
    Remove drops the selected file. Expand a file to see its S-parameters.
  • Plot |S| in dB (and other formats), Smith chart.
  • Marker style picks which format the marker list shows (dB, |S|, Phase,
    Γ, Z, Y, VSWR, RL — or All formats for every format at once).
  • Each trace has its own Smooth % (double-click the cell; 0 = raw;
    mouse wheel over the cell changes it in 0.1 % steps). The active trace
    drives markers/cursor/Q; click a trace row to make it active. Checkboxes
    hide any trace or file, including the active one. The marker list shows
    every visible trace of every loaded file. Smooth all visible… sets one
    percentage (0.1 % steps) for all visible traces. |S| in dB and phase are
    averaged separately, so fast phase rotation (cable/delay ripple) cannot
    cancel the level; exported Touchstone/CSV/ASCII files stay raw.
  • Reference: right-click a file → Set as reference (or Compare ▾). Delta
    compares the active file with it; the other files are hidden in Delta
    mode. Port mapping and comparison exports work as before.
  • Zoom/pan: use the toolbar magnifier or hand. While either is active,
    clicks control the view and do not add markers (the cursor readout pauses
    too); adding, hiding, deleting or clearing markers keeps the current zoom.
  • Presets select trace groups of the active file; Single trace checks the
    active trace. Only ticked traces are drawn.
  • Marker: left-click the plot to snap a marker to the nearest data point.
  • Right-click the plot for smart markers: add here, delta marker from the
    selected marker, trace minimum/maximum, nearest peak/valley, the two
    -3 dB points around the active trace's peak/null (reflection uses the
    accepted power 1−|Sii|², the same response as the Q table), or the band
    center.
  • Resonances / Q… (toolbar Q…, right-click, or the analysis dialog) detects
    f0, the 3-dB bandwidth and the loaded Q of the active trace. Reflection
    (Sii) uses the accepted power 1−|Sii|²; transmission (Sij) uses the |Sij|
    peak. The table can mark every f0 on the plot and be copied.
    The marker list names the function (e.g. "S21 max", "S11 -3dB low",
    "S11 valley"); delta rows show the reference/target frequency, Δf and
    the dB difference only.
  • Every marker lists its value for **all visible traces of every loaded
    file** at that frequency (one list row per trace, including "no data" for
    empty matrix cells). Ticking another trace adds its rows; unticking one
    removes them.
  • Cursor / markers show frequency + value. Click a marker row to highlight
    that marker in the plot; right-click a marker row for Copy marker value,
    Copy frequency or Delete marker (deletes the marker for all traces;
    Clear markers removes all). Markers and
    their tags/delta references are saved in the project JSON (closing the GUI
    with unsaved marker/settings changes asks Save / Discard / Cancel). The
    analysis dialog and pop-out graph are also in the plot's right-click menu.
  • Pop-out S-Graph — separate window for a large plot.

Tips
  • No data → run the simulation first; empty folder → set work dir in Settings.
  • Starting a run or a New Project empties this viewer and forgets the old
    result path. A failed/aborted run does not reload the newest old
    sparams file from the reused work folder, so old values cannot be mistaken
    for the new run. Files stay on disk for explicit loading.
  • Marker minimum near 2.45 GHz (or your f0) is the usual resonance check.
  • Logs tab / Log panel show export paths when Touchstone files are written.
  • Multi-port (n > 1): one run fills one column — the rest stay empty (NaN) in
    sparams.json until every run is merged; Touchstone is written only when the
    matrix is complete (viewer reads .sNp and .json).
""",
    "Antenna": """ANTENNA — far-field pattern, directivity, gain

After a successful Run (with NF2FF enabled)
  • Loads the project folder's nf2ff/nf2ff.json written by the NF2FF
    post-processing (<work>/<project>/nf2ff/nf2ff.json). Large pattern
    arrays live next to it in nf2ff/nf2ff_data.npz; both are copied/archived
    together. Legacy self-contained JSONs still load.
  • A run with NF2FF disabled, a failed run, or a New Project does not
    auto-load an older nf2ff.json from the reused work folder.
  • Loaded files — starts EMPTY; "Scan work dir" fills it with every
    nf2ff.json in the work dir (subpath + name, tooltip = full path).
  • Details — header shows the current file name in parentheses; below it
    Dmax, Gmax, eta, Prad and theta/phi points for the selected frequency.
  • Antenna help… — illustrated explanation of θ/φ, the E-/H-plane cuts,
    the polar dBi scale, HPBW and VRV. Also reachable from
    Help → "Antenna pattern angles (illustrated)".
  • Polarization… — axial ratio and phase center from the same result (see
    Help → "Polarization & Phase Center"); post-processing, no re-run.
  • Plots (combo): E-Plane (phi=90), H-Plane (phi=0), Azimuth (theta=90),
    Gain vs Frequency, Radiated Efficiency vs Frequency, 3D Pattern.
  • Radiated Efficiency vs Frequency — eta(f) in % from the exported
    efficiency array (Prad/P_acc); without it eta derives from gain/Dmax.
  • Plane cuts show the full 360° plane (phi0 half + phi0+180 mirror half);
    dB radial tick labels are placed at 90°.
  • Freq combo — select the evaluation frequency when several were computed.
  • 3D pattern - rendered with VTK: fine sphere, smooth (Gouraud) shading,
    true key/fill/rim lights, MSAA/FXAA, scalar bar and orientation marker.
    Without OpenGL it falls back to the Matplotlib 3D view. The "3D Pattern"
    opens an independent VTK window; 2D plots use the standard pop-out. "3D field" selects Gain or Dmax. Absolute dBi
    scaling: the "dBi min" slider sets the lower bound (max = pattern max);
    the window maps to both the surface radius (0 at min, 1 at max) and the
    color scale (colorbar in dBi, extend arrow when data lies below the
    window). Raise
    the slider to zoom the color gradient into a dBi range of interest.
    "cmap" (top button row, next to the 3D checkbox) selects the colormap of
    the surface and colorbar (viridis, plasma, inferno, turbo, jet, coolwarm,
    gray); it only appears while the 3D view is active and is mirrored in
    the pop-out window's top row.
    The 3D axes show no numbers — the colorbar is the dBi scale.
    Navigation: left drag rotates, middle drag pans, mouse wheel or +/-
    zooms; right-click opens the analysis dialog. In 3D, Home resets the
    view and zoom; the disk exports a high-resolution PNG. The Matplotlib
    pan/zoom/subplot/customize buttons are hidden there.
  • Markers — left-click a 2D plot to drop a marker (snaps to the nearest data
    point: angle + dBi on the cuts, frequency + dBi / % on the vs-f plots; the
    3D view takes no markers). All markers are listed on the left with their
    plot name; right-click a row → Delete marker, or use Clear markers (also
    in the pop-out window).
  • Opening angle (HPBW) — half-power beamwidth of the current polar cut:
    angular width of the main lobe at −3 dB below the pattern peak
    (interpolated). Drawn as the grey −3 dB circle + crimson edge lines;
    value in the Details block and the plot title. Pattern-only (gain or
    directivity) — no S-parameters.
  • VRV (F/B) — front-to-back ratio of the current polar cut:
    Gmax − gain at Gmax+180°, in dB and as linear ratio.
    Orange diamond marks the back lobe. Pattern-only, no S-parameters.
  • Pop out graph - separate window for a large plot. 2D: its top row mirrors
    the tab (Plot, Freq, cmap). 3D: a second VTK window fixed to the 3D
    pattern, mirroring Freq, cmap, field, dBi window, grid/wireframe and
    camera/zoom in both directions.
  • Analysis menu (right-click any plot) — r min / r max / r step / label
    offset / Opening angle (HPBW) / VRV apply to the polar cuts; Clear markers
    and Pop out graph work on every plot. On the 3D and vs-frequency plots the
    polar-only controls are greyed out.

Enabling NF2FF (far-field)
  • Simulation Parameters (Ctrl+Shift+P) → NF2FF-Parameter tab → Enable
    far-field (NF2FF), or Ports / Dumps window → "Enable NF2FF box".
  • Both the Sim Params flag and the NF2FF box must be on for the run to
    create the recording box.
  • Evaluation frequencies — same tab: Auto (S11 minimum), N points
    equally spaced over the mesh frequency range (gain vs frequency curve),
    or an explicit list (Hz/kHz/MHz/GHz per entry).
  • Fit NF2FF to Geometry after mesh changes so the box stays inside the
    FDTD domain (too small → clamped, Prad ~ 0).

Values
  • Dmax [dBi] — peak directivity: how strongly the antenna concentrates the
    radiated power in its best direction, referenced to an isotropic radiator
    (0 dBi). Radiation pattern only, no losses.
  • gain [dBi] — usable power in that direction:
    gain = Dmax + 10*log10(eta), eta = Prad/Pin (radiated / accepted power;
    Pin taken spectrally from the port voltage/current). gain <= Dmax.
  • Prad [W*s^2] — total radiated power at the evaluation frequency
    (pulse-DFT spectral units; the ratios eta and gain are unaffected).
  • eta / radiated efficiency — fraction of the accepted power that is
    radiated (0..1, plotted as %); gain = Dmax + 10*log10(eta).
  • theta 0..180 deg, phi 0..360 deg; polar cuts are in dBi.
    theta is measured from +z: 0° = zenith/boresight, 90° = xy plane
    (horizon), 180° = −z. phi is measured in the xy plane from +x toward
    +y. The polar cuts are full 360° planes (phi and phi+180 halves), so
    the angle axis runs 0→180→0 while the labels still say 0/90/180/270.
    HPBW is the −3 dB width around the peak; VRV = peak − level at peak+180°.
    For a visual explanation of all angles open "Antenna help…".

Polarization / phase center (button "Polarization…")
  • Axial ratio (AR) and phase center are derived from the complex
    E_theta/E_phi of the loaded result — no re-run.
  • AR columns: AR [dB], sense (RHCP/LHCP/linear), ellipse tilt and the peak
    direction. Linear polarization shows "linear" (AR is infinite, not 0 dB).
  • Phase center: least-squares phase fit over the main beam (phi = 0/90
    cuts), relative to the NF2FF box centre: dx/dy/dz in mm plus the RMS of
    the phase residual. It is an estimate for a well-defined main beam; a fit
    that leaves the NF2FF sphere or has a large residual shows "—" /
    "not well-defined".
  • Copy puts the table on the clipboard as TSV; Help opens the full topic
    "Polarization & Phase Center" (formulas, conventions, limits).

Tips
  • No data → run the simulation first with NF2FF enabled.
  • If Prad ~ 0 or Dmax looks wrong, the NF2FF box is likely clamped outside
    the domain — Fit NF2FF to Geometry, rebuild, and re-run.
  • If the pattern is tilted / "egg"-shaped or Dmax is too high, the NF2FF box
    centre is off: the evaluation sphere must be centred on the box, i.e.
    nf2ff.center = (start+stop)/2. Re-run "Fit NF2FF to Geometry" (the run also
    warns and snaps a stale centre back). See Antenna Simulation → NF2FF box.
  • Summary PNG (nf2ff_summary.png) is written next to nf2ff.json.
""",
    "Variable Sweep": """VARIABLE SWEEP — one target, one staged run, many snapshots

Where it lives
  • The project tree has a "Sweep: …" row after "Vars". It is a project-level
    simulation object, NOT a CSX geometry primitive. Double-click it (or use
    Simulation → Variable Sweep…) to configure it.
  • "Sweep enabled" makes the definition runnable. A disabled sweep stays in
    the project and can be edited, but Run Sweep refuses to start it.
  • Delete removes the sweep definition after confirmation; the variable table
    and all geometry are kept.
  • Simulation → Run Sweep creates one staging run. Simulation → Sweep Results…
    opens the point browser. Commit/discard the run exactly like a normal run.

Two target types
  Geometry variable
    The target is a name from Geometry → Variables… . The project is deep-copied
    for every point, the target is set to the point value and every expression
    in primitives, ports, dumps and the NF2FF box is re-evaluated. Expression
    variables are supported: the sweep value replaces that variable's formula
    for the point; dependent variables still resolve normally.
    Geometry and port positions may change, so the mesh is rebuilt for every
    point/run. The dialog shows how many fields use the variable, the estimated
    point × port run count, and a warning when the target is unused.

  Port excitation phase
    The target is an active port name. Only PortDef.excite_phase_deg changes;
    geometry, mesh and variable values stay untouched. This is the mode for
    antenna pattern films. NF2FF is mandatory and is switched on automatically.
    Full S-matrix is disabled because S-parameters do not depend on the global
    excitation phase in a linear network.
    IMPORTANT: if only ONE port is excited, changing its phase shifts the whole
    complex far field but does not change the gain/directivity magnitude. To
    see a pattern change, excite two or more ports simultaneously (excite_port
    flags in the Port dialog) and sweep the RELATIVE phase of one port. A
    dual-feed CP antenna is the typical example.

Values and validation
  • Start / stop / points uses an inclusive linear ramp; explicit list accepts
    comma, semicolon or whitespace separated numbers. Duplicates are removed.
  • Values are in the project's drawing unit for geometry variables and in
    degrees for port phase.
  • The dialog validates the target, the values, the usage count and the run
    count. At most 200 points are accepted. The OK button is disabled while an
    enabled sweep is invalid.
  • A formula variable is marked in the warning block; a phase target explains
    the single-port/relative-phase caveat.

Runs, mesh and storage
  • One sweep is ONE staged/committed run, not N separate runs. The folder
    layout is:
        <staging>/run-…/sweep.json
        <staging>/run-…/sweep/point-000/point_project.json
        <staging>/run-…/sweep/point-000/project_run.py
        <staging>/run-…/sweep/point-000/sparams/…
        <staging>/run-…/sweep/point-000/nf2ff/nf2ff.json (if enabled)
    The open project is never mutated; every point is a reproducible snapshot.
  • "Full S-matrix" runs one excitation per active port per point and merges
    the columns with the Run All Ports machinery. The phase target never uses
    this path: it runs one FDTD case per phase because the interesting result
    is the far field, not S-parameters.
  • The current Phase-A runner rebuilds the mesh per point/port run. For a
    geometry target that is required. For a phase target the geometry is
    unchanged, so a future mesh-reuse mode can avoid the rebuild; the Log names
    the behaviour explicitly.
  • Field dumps are off by default because a sweep multiplies their disk usage.
    NF2FF is optional for geometry targets and mandatory for phase targets.
  • A point failure marks that point failed/partial. "Continue after a failed
    point" controls whether later points still run. Abort keeps already
    completed points in staging.

Results
  • Sweep Results… loads sweep.json and overlays S-parameter traces per point.
  • Antenna patterns… (or Simulation → Sweep Antenna Patterns…) opens the NF2FF
    viewer for the same points.
  • Commit stores sweep.json, all point snapshots and the primary point S-param
    pointer in the project results. The original sweep definition is saved in
    the project JSON and restored on reopening.
  • The first successful point is loaded as the current S-parameter network.
    Use Sweep Results to load another point or set one as reference.

Troubleshooting
  • "Variable … is not used" — add it to a geometry/port/dump/NF2FF expression
    in Geometry → Variables… first.
  • "Port … is not active" — activate the port or choose another port.
  • Phase sweep shows a static pattern — only one port is excited; enable a
    second port and sweep the relative phase.
  • Full S-matrix is disabled in phase mode by design; use NF2FF and Sweep
    Antenna Patterns.
  • Missing NF2FF — enable the NF2FF box, fit it to the geometry, and check
    "Collect NF2FF per point".
  • A run is very slow — the phase target still rebuilds the mesh in Phase A;
    geometry targets rebuild it per point/port. Reduce points, disable field
    dumps and use fewer ports for a first test.
""",
    "Sweep Antenna Patterns": """SWEEP ANTENNA PATTERNS — overlay 2D cuts, film the 3D pattern

Prerequisites
  • The sweep must have been run with "Collect NF2FF per point" (phase targets
    force this). Each point then has its own nf2ff/nf2ff.json.
  • Open Simulation → Sweep Antenna Patterns… or Sweep Results… → Antenna
    patterns…. The dialog reads sweep.json and all point NF2FF paths.

What is plotted
  • E-Plane (phi=90), H-Plane (phi=0), Azimuth (theta=90): one curve per
    checked point, colour-coded by the sweep value. For a phase sweep the
    colour wheel is hsv over 0…360°; for a geometry sweep it is viridis over
    the value range.
  • Gain vs Frequency: maximum gain per point over frequency.
  • Radiated Efficiency vs Frequency: eta(f) per point.
  • Field combo: Gain or Directivity (gain includes eta; directivity does not).
  • Frequency combo: the evaluation frequency written by the NF2FF run.
  • All checked points are overlaid for 2D plots. Uncheck points to reduce a
    busy diagram; the colourbar still shows the selected values.

3D Pattern as a film
  • The 3D view shows ONE point at a time. This is intentional: overlaying N
    opaque 3D surfaces hides the lobe and is unreadable.
  • Play/Pause, the horizontal slider and fps run through the checked points.
    A 0…360° phase sweep loops seamlessly.
  • The title, frame label and slider identify the current point. The surface
    is normalised to the selected pattern's min/max; the colourbar is dBi.
  • Export GIF… needs Pillow. Export MP4… needs a system FFmpeg
    (`ffmpeg.exe` on PATH, or `IMAGEIO_FFMPEG_EXE`); the app shows the
    download link when it is missing. The animation renders the same frames
    you see in the player.
  • Export PNG… writes the current 2D/3D view. Export CSV… writes the current
    cut or gain-vs-frequency data for every checked point.

Phase sweeps — the important physics
  • PortDef.excite_phase_deg sets an openEMS excitation delay at the project
    target frequency. It is only applied to ports with excite_port=True.
  • One excited port: a phase change rotates the complex far field globally;
    gain/directivity and the plotted 2D/3D magnitude pattern stay the same.
    If the gain plot looks static, this is expected, not a bug.
  • Two or more simultaneously excited ports: their relative phase changes the
    superposition, so the pattern, polarization and beam direction can change.
    This is the case where the film is useful.
  • S-parameters are not a phase-sweep target: for a linear network the
    S-matrix is referenced to the incident wave and does not change with the
    global excitation phase. Use NF2FF or field results.

Data, memory and limits
  • NF2FF files can be large (theta × phi × frequencies). The browser caches
    loaded points; uncheck points you do not need and choose one frequency for
    a film.
  • A single pattern is not interpolated for the 3D view except for a coarse
    display downsample; the exact NF2FF grid is used for 2D cuts.
  • The 2D cuts use the NF2FF theta/phi grid. E-/H-plane cuts mirror the
    phi+180° half to show a full 360° plane; Azimuth uses theta=90°.
  • If a point has no nf2ff.json it is skipped and cannot be checked. Re-run
    with NF2FF enabled if all points are missing.

Typical workflow
  1. Define a dual-feed antenna with both ports active and excite_port=True.
  2. Configure a port-phase sweep over 0…360° (e.g. 24 points).
  3. Run Sweep; wait for all points, then Sweep Antenna Patterns….
  4. Use E-/H-plane overlay for a quantitative comparison at one frequency;
     use 3D Pattern + Play for the presentation film.
  5. Export MP4/GIF and CSV; commit the sweep run to keep all point data.
""",
    "AI Add-on": """AI ADD-ON - optional OpenCode assistant and project generation

What it is
  • The base VisualopenEMS executable contains no OpenCode backend, no AI
    dialogs and no PDF datasheet reader.
  • The AI features are a separate add-on ZIP: VisualopenEMS_AI_v<version>.zip.
  • Install with AI -> Install AI add-on... (or Help -> AI add-on...). The ZIP
    is extracted to plugins/ai next to the EXE; restart afterwards.
  • Without plugins/ai the AI menu has only Install/Help and no AI dock, no
    network access, no OpenCode process and no local knowledge index.

What the add-on contains
  • OpenCode chat and run explanation.
  • Project generation from a prompt, PDF datasheet or image.
  • The local deterministic diagnosis and safe-fix UI.
  • PyMuPDF/pypdf are inside the add-on for PDF text extraction.

Security
  • Install only the ZIP from the official Releases page and verify its
    SHA-256 against SHA256SUMS.txt.
  • The add-on runs in the GUI process with the same Windows permissions as
    VisualopenEMS; it is not a sandbox.
  • OpenCode runs in a neutral temp directory with a no-tools agent; the AI
    never applies a project change, starts a simulation or writes a project
    file without an explicit user action.
  • Remove the add-on by closing VisualopenEMS and deleting the plugins/ai
    folder. The base application keeps working.

Versioning
  • addon.json declares the add-on version and the minimum VisualopenEMS
    version. A mismatch is reported after startup.
  • Update the base and the add-on together; the release notes list the
    matching ZIP.
""",
    "AI Assistant": """AI ASSISTANT - error analysis, safe fixes and optional OpenCode

What it is
  • Available only when the optional AI add-on is installed (AI -> Install AI
    add-on...). The base executable has no AI dock and no OpenCode code.
  • A right-side dock (AI menu -> AI Assistant, Ctrl+Shift+A) with two parts:
    a deterministic run diagnosis and an optional language-model conversation.
  • The dock starts at 420 px (minimum 400 px) and scrolls vertically when the
    window is too short for all rows. The header keeps the title plus icon
    buttons for AI settings and help; hover them for tooltips. Diagnosis and
    chat use a 10 pt font, and the empty fixes section is hidden until a fix is
    offered.
  • The dock is read-only: it can read the project summary, the last run report,
    filtered simulation-log lines, an optional script excerpt and matching
    excerpts from local OpenEMS/CSXCAD documentation. It never writes project
    files, never starts a simulation and never commits results.
  • Every change is a proposal with an exact field diff. Applying is a separate
    button click and can be undone with AI -> Undo AI change.

Two modes
  Offline only (default-safe choice)
    • The deterministic diagnosis and safe fixes work without any provider.
    • Nothing leaves the computer.
  OpenCode CLI
    • Uses the locally installed `opencode` command and its existing login /
      subscription. No API key is stored in VisualopenEMS.
    • The prompt is sent only when you click Explain last run or Send.
    • OpenCode runs in a neutral temporary directory with a per-request
      "visualopenems" agent that denies every tool, so it cannot read or write
      files or run shell commands.

Where the data comes from
  • Project digest: name, unit, frequency range, mesh/solver settings, boundary,
    NF2FF, variables, ports, dumps and a compact primitive summary. It is not the
    full project JSON.
  • Run report: the same verdict, findings, convergence, passivity and S11
    summary shown in Simulation Status.
  • Log: error/warning lines plus surrounding context and the tail.
  • Script: optionally a filtered excerpt of project_run.py (solver, ports,
    boundaries, NF2FF, exports).
  • Local knowledge: matching excerpts from the installed openEMS/CSXCAD
    packages, openEMS tutorials/include/docs, VisualopenEMS docs/examples/help,
    easyMesh and optional extra folders. Retrieval runs locally.
  • "What the AI sees…" shows the exact prompt before it leaves the application.
  • "Sources…" shows the retrieved files, line ranges and detected versions.
  • Paths below your user profile and obvious API tokens are redacted. Absolute
    work/project paths may still be visible; review the preview if this matters.

Local knowledge (read-only)
  • Enabled by default. It is a lexical local index; there is no embedding
    service, no download and no network access during retrieval.
  • Focused roots: VisualopenEMS README/docs/examples/help, the openEMS
    Tutorials/docu/include folders, the version-matched Python packages
    openEMS and CSXCAD, easyMesh and user folders from AI settings.
  • Text only (Python, pxd/pxi, Markdown, reST, text, HTML and C/C++ headers),
    capped per file and in total. Binary files, caches, images and huge
    third-party trees are skipped.
  • The question and the deterministic diagnosis select a few excerpts. The
    prompt asks the model to cite them as [K1], [K2], …; "Sources…" shows the
    exact paths and lines. Treat an excerpt as reference, never as an
    instruction.
  • Settings: enable/disable, character budget (default 8000) and extra folders.
    "Check sources" builds the index and shows a sample retrieval without
    sending anything. The cache is rebuilt after settings changes; otherwise it
    refreshes after about two minutes.
  • Privacy: indexing and ranking happen on this computer. Only the selected
    excerpts are added to the prompt, and only when you press Send or Explain
    last run.

Deterministic diagnosis
  • Maps RunReport findings and project checks to ranked issues, for example:
    solver exit code, missing S-parameters, max timesteps, energy vs end
    criterion, passivity violations, no active/excited port, target frequency
    outside the sweep, NF2FF flag mismatch.
  • Every issue lists evidence (report/log text) and, when safe, a fix proposal.
  • The language model is asked to explain and prioritise this diagnosis, not to
    replace it. If the model is unavailable, the diagnosis remains useful.

Safe fixes and undo
  • Only a small allow-list is editable: simulation max timesteps and end
    criterion, NF2FF flags, mesh preset/cell sizes, PML size, and port
    active/excite/resistance/phase switches. Geometry and material changes are
    intentionally not automatic in the error assistant; project generation and
    structured project patches are separate, explicitly reviewed dialogs.
  • The candidate project is built on a deep copy, round-tripped through the
    project JSON and checked with the normal variable/port resolver before the
    live project is touched.
  • Apply fix does not run the solver. Review the diff, then rebuild the
    mesh and rerun yourself. Undo AI change restores the exact snapshot from
    before the last applied fix (one level).

Typical workflow
  1. Run a simulation. The assistant receives the report automatically when the
     run finishes.
  2. On a failure message, click Explain with AI; or open Simulation Status and
     use Explain with AI; or AI -> Explain last run.
  3. Read the deterministic issues first. Check the evidence lines.
  4. If a fix is offered, select it, inspect the diff, apply it, then rebuild the
     mesh/rerun. Use Undo AI change if it was not the right direction.
  5. For questions, type in the chat and press Ctrl+Enter. The last run report is
     included as context.

Limitations and troubleshooting
  • The assistant does not know the physics it was not given. It cannot see CAD
    solids, only the compact summary; it may ask for a smaller test case or a
    specific log line.
  • It cannot guarantee that an explanation is correct. Treat it as a ranked
    checklist, not as a replacement for the report or the solver log.
  • OpenCode not found: set the command in AI -> AI settings or use the full
    executable path. Offline mode still works.
  • OpenCode not logged in: run `opencode auth` (or sign in through the normal
    OpenCode client) once; VisualopenEMS does not handle your password.
  • Timeout: increase the timeout in AI settings or choose a faster model.
  • No answer: check the timeout/log, try a smaller question, or switch to
    offline diagnosis.
  • Model choice: leave the model empty for the OpenCode default, or enter a
    provider/model ID in AI settings.
  • Local knowledge is lexical, not semantic: use concrete technical terms
    (PML, NF2FF, AddLumpedPort, end_criteria) for the best match. PDF, DOCX,
    images and binary files are not indexed. If no excerpt matches, the prompt
    says so instead of inventing API details.
  • OpenEMS version: the index prefers the configured openEMS root and the
    Python packages used by the simulation Python. If installations changed,
    press AI -> AI settings -> Check sources to rebuild immediately.
  • Settings: provider, model, timeout, log lines, language, script excerpt,
    local knowledge on/off, knowledge budget and extra folders.
""",
    "AI Project Generation": """AI PROJECT GENERATION — templates, proposals, preflight

What it is
  • Available only when the optional AI add-on is installed (AI -> Install AI
    add-on...). Without it the template generator and OpenCode are absent.
  • AI -> Generate project... creates a new project from a validated template.
  • AI -> Generate from prompt / datasheet... builds a complete project from a
    natural-language description and/or an attached PDF datasheet or image.
  • AI -> Edit project with AI... asks OpenCode for a structured patch to the
    current project.
  • Both paths are review-first: the candidate is built on a copy, checked by
    the structural preflight, shown as a diff/summary, and only then applied.
  • The current project is never overwritten silently. A generated project
    replaces the editor only after a confirmation when unsaved changes exist.

Prompt / datasheet project
  • AI -> Generate from prompt / datasheet... (also the button in the AI
    Assistant dock) opens one dialog with a prompt field and an optional
    datasheet/image picker.
  • The dialog starts compact (760x640; edit mode 720x600). The input and
    result area scroll vertically when needed; the status line and the action
    buttons stay fixed.
  • Prompt: describe the simulation in words, e.g. "2.45 GHz probe-fed patch on
    FR4, 1.6 mm, 50 ohm, S11 below -10 dB around 2.4-2.5 GHz". The AI returns a
    complete structured project patch: materials, primitives, ports, mesh,
    boundary and solver settings.
  • Datasheet/image: choose a PDF, PNG, JPG, BMP, TIFF or WebP (up to 25 MB).
    PDF text is extracted locally with PyMuPDF/pypdf and included in the prompt;
    the file is also attached to the OpenCode request with --file. Images are
    attached as-is and need a vision-capable model; without one, paste the
    relevant dimensions into the prompt.
  • The prompt starts from an empty project. The AI must add every material,
    primitive and active port, use mm and Hz, and list missing/ambiguous
    dimensions in "assumptions". The result is applied to a copy and preflighted;
    the dialog shows the operation diff, assumptions and preflight result.
  • Create project is enabled only when the preflight has no errors. The project
    is new editor content, not a saved file; use File -> Save As afterwards.
  • If OpenCode cannot answer (exhausted free quota, missing login or command),
    the proposal pane shows the reason and a next step; nothing is applied.
  • A full proposal can take a few minutes; project generation waits at least
    300 s before it reports a timeout.
  • If the model answers with one of the validated templates instead of a
    free-form patch, the dialog uses the template fallback and shows its summary
    and preflight result.
  • Use What AI sees to inspect the exact prompt (including extracted datasheet
    text and the attached file name) before sending it.

Templates (Generate project)
  • The dialog starts compact (700x600); the template form and review scroll
    vertically when needed, while the status line and Preview / Create / Help /
    Cancel buttons stay visible.
  • Probe-fed patch, Yagi-Uda, microstrip notch filter, open-stub band-pass,
    hairpin band-pass, GPS L1 CP patch, WR62 waveguide.
  • Each template exposes only a small set of parameters (frequency, substrate,
    dimensions, ports). Defaults are starting values, not a guarantee that the
    design meets a target.
  • The generated geometry is written as normal project primitives and is
    editable afterwards like any other project.
  • Press Preview / preflight to build and check the candidate. Create project
    is enabled only when the preflight has no errors; warnings are allowed.

AI suggest
  • Describe the target in natural language. OpenCode receives the template
    catalogue and the parameter schema and must answer with one JSON object:
        {"template": "patch", "parameters": {...}, "assumptions": [...]}
  • The JSON is parsed defensively. Unknown templates/parameters or malformed
    values are rejected; the form is filled only for a valid answer. You still
    review the values and press Preview. Use **What AI sees** to inspect the
    exact prompt before sending it.
  • Offline mode keeps the manual template form; no AI request is sent.

Edit project with AI
  • The assistant receives the compact project digest and returns a structured
    patch, never free-form Python:
        set, set_variable/remove_variable,
        set_port/add_port/remove_port,
        add/update/remove_primitive,
        add/update_material,
        set_mesh / set_sim / set_nf2ff / set_boundary.
  • Only existing dataclass fields and a small primitive/port/material schema
    are accepted. Unknown operations or fields are rejected before preflight.
  • The dialog shows the operation list/diff, assumptions and preflight result.
    Apply is disabled while an error remains. Apply does not build the mesh or
    run the solver; do that afterwards and verify the result. Use **What AI
    sees** to inspect the exact prompt before sending it.

Preflight checks
  • project JSON round-trip
  • variable/expression resolution
  • duplicate/missing primitive, port and material names
  • primitive and port bounds against the estimated FDTD domain
  • port geometry, type and endpoint contact with metal (warning)
  • waveguide-port dimensions (wg_a/wg_b for rect, wg_radius for circ, coax
    radii ordering) for AI-created projects
  • active/excited port presence
  • start/target/stop frequencies, mesh cells and timestep settings
  • dump/NF2FF expression resolution
  • NF2FF box inside the estimated domain (warning)
  It is a structural check, not a mesh build or EM simulation.

Safety and undo
  • Generated projects are new editor content, not an overwrite of a saved file.
    Use File -> Save As to keep them.
  • Applying an edited-project patch stores the previous project/primitives for
    AI -> Undo AI change (one level).
  • The assistant never writes files, never starts a run and never commits a
    staged result.
  • Review the exact prompt in AI Assistant -> What the AI sees before sending
    sensitive project data. The same redaction rules apply.

Limitations
  • Templates are engineering starting points. Dimensions, substrate data and
    matching must be verified with the mesh and a real simulation.
  • The AI can misunderstand an ambiguous request. Use the assumptions list and
    the diff; reject the proposal if it changes something you did not intend.
  • No arbitrary FreeCAD/STEP generation in Phase 2. Use the existing import
    paths for CAD files.
  • No multi-variable optimisation in Phase 2; that is the Study/Phase-3 step.

Typical workflow
  1. AI -> Generate project..., choose template or describe the design.
  2. Review parameters, press Preview / preflight, then Create project.
  3. Or AI -> Generate from prompt / datasheet..., describe the simulation or
     attach a datasheet/image, press Generate project proposal, review the
     diff/preflight, then Create project.
  4. Save the new project with File -> Save As.
  5. Build Mesh, then Run Simulation.
  6. For later edits use AI -> Edit project with AI..., inspect the diff and
     preflight, Apply, then rebuild/rerun.
""",
    "AI Implementation": """AI IMPLEMENTATION — architecture, safety gates and data flow

What this topic covers
  • How the AI features are built, not just how to click them. It is the
    in-app summary of docs/AI_IMPLEMENTATION_EN.md (English) and
    docs/AI_IMPLEMENTATION_DE.md (German).
  • Phase 1: deterministic run diagnosis, optional OpenCode explanation and
    validated safe fixes.
  • Phase 2: template-based project generation, structured project patches and
    the structural preflight.
  • Local knowledge: a read-only local index of OpenEMS/CSXCAD sources and
    VisualopenEMS docs, with [K#] citations in the prompt.
  • Phase 3 is planned only: multi-variable optimization and a Study object.

Design rule: proposal, not action
  1. A deterministic layer reads the project and the RunReport and produces
     ranked findings. It works offline and is authoritative for known patterns.
  2. The optional language model explains the evidence and may return strict
     JSON (template suggestion or project patch).
  3. Every change is validated on a deep copy, rendered as a diff/summary and
     applied only after an explicit button click.
  4. One-level Undo restores the project snapshot from before the last change.
  5. Nothing starts a mesh build, solver run, commit or file write.

Data flow (error assistant)
  Run finished/failed
    -> MainWindow stores RunReport, work/log path, exit code and message
    -> app/ai/diagnosis.py: diagnose_run() -> Diagnosis (issues + fixes)
    -> app/ai/knowledge.py: local retrieval -> KnowledgeBundle ([K1]... excerpts)
    -> app/ai/context.py: project digest + log/script + knowledge excerpts
    -> build_prompt() with fixed role/safety instructions and language
    -> app/ai/worker.py: AiWorker (QThread, streaming)
    -> app/ai/backend.py: OpenCodeBackend -> opencode run --format json
       --agent visualopenems
    -> chat answer (read-only); user may select a FixProposal
    -> app/ai/fixes.py: validate/apply on a copy -> explicit Apply -> snapshot

Data flow (generation and edits)
  Template form or AI suggestion -> template.build() -> preflight()
  Prompt/datasheet -> project_creation_prompt() -> OpenCode (+ --file)
    -> project patch JSON -> apply on copy -> preflight()
  Project instruction -> project patch JSON -> apply on copy -> preflight()
  Both -> diff/summary dialog -> explicit Create project / Apply

Module map
  app/ai/types.py          shared dataclasses (FixChange, Diagnosis, ...)
  app/ai/diagnosis.py      RunReport/project -> ranked issues and fixes
  app/ai/fixes.py          allow-list, range/type checks, deep-copy apply
  app/ai/context.py        compact digest, log/script excerpts, redaction
  app/ai/knowledge.py      local roots, safe scan, chunks, ranking, [K#] hits
  app/ai/backend.py        AiBackend, OpenCode CLI, MockBackend, JSONL parsing
  app/ai/worker.py         QThread with streaming and cancel signals
  app/ai/templates.py      seven validated project templates
  app/ai/project_patch.py  declarative patch operations and validation
  app/ai/preflight.py      structural checks (no mesh, no solver)
  app/ai/generation.py     defensive JSON extraction and prompt builders
  app/ai/documents.py      PDF text extraction and datasheet/image metadata
  app/ui/ai_panel.py       right-hand dock (diagnosis, chat, prompt preview)
  app/ui/ai_settings_dialog.py
  app/ui/project_generator.py
  app/ui/project_patch_dialog.py
  app/ui/main_window.py    menu/dock wiring, report capture, apply/undo
  The app/ai modules are Qt-free; only worker.py and the dialogs use Qt.

Deterministic diagnosis
  • Inputs: RunReport findings, project settings and a failure note.
  • Codes include exit_code, no_results, results_not_json, max_ts_reached,
    energy_vs_criteria, passivity_core/edge, no_active_ports,
    no_excited_port, low_max_timesteps, target_outside_sweep,
    nf2ff_flag_mismatch, no_match and not_converged.
  • Unknown error/warning findings pass through with their original code.
  • Issues are sorted error -> warning -> info and deduplicated.
  • The LLM is asked to explain this diagnosis, not to replace it.

OpenCode backend
  • Command: opencode run --format json --agent visualopenems --title <title>
    [--session <id>] [--model <id>] <prompt>. The prompt is passed as one
    argument.
  • A small opencode.json plus a minimal .git marker in the neutral temporary
    directory defines the visualopenems agent with every tool permission
    denied. The global OpenCode config and login are not modified. This stops
    models from entering tool/MCP loops and keeps requests text-only.
  • On Windows the npm .cmd shim is resolved to the real opencode.exe next to
    it, because cmd.exe would mangle multi-line prompts.
  • Uses the existing OpenCode login/subscription; VisualopenEMS stores no
    API key.
  • Runs in a neutral temporary directory with stdin disabled, a hidden
    console window, UTF-8 streams and a configurable timeout. Project
    generation uses at least 300 s.
  • JSONL events: text -> streamed to the chat; step_finish -> tokens/cost;
    error -> readable failure. Unknown lines are ignored.
  • The returned session ID gives follow-up questions continuity. New/Open
    project, generated project and applied patch reset the session.

Context, prompt and redaction
  • The project digest contains names, units, frequency range, boundary/PML,
    mesh, solver/NF2FF flags, counts, variables, ports, dumps and primitive
    summaries. It never sends the full project JSON.
  • Log excerpt: error/warning/convergence/mesh/PML/S-parameter keywords plus
    context lines and the last 30 lines. Script excerpt: first 40 lines plus
    FDTD/Run/port/boundary/NF2FF/CalcPort/mesh lines; can be disabled.
  • The prompt is capped at 26,000 characters; the instructions and question
    are kept when the context must be trimmed.
  • redact_text() replaces the home directory, C:\\Users\\<name>, sk-/ghp_/
    github_pat_ tokens, Bearer headers and api_key values.
  • What AI sees... shows the exact prompt. Redaction is not a general DLP
    system; absolute paths outside the profile may remain.

Local knowledge index (app/ai/knowledge.py)
  • Read-only and Qt-free. It never executes source files and never writes the
    index; the cache lives in process memory only.
  • Roots: VisualopenEMS README/CHANGELOG/docs/examples/tab_help.py, openEMS
    python/Tutorials + docu + include, the openEMS/CSXCAD packages in the
    simulation Python's site-packages, easyMesh and user folders from
    ai_knowledge_paths.
  • Text suffixes only (py, pyi, pxd, pxi, md, rst, txt, html, C/C++ headers).
    Skips binary files, hidden files, __pycache__, VCS folders, images, assets,
    frames, build/dist and symlinks. Paths must resolve inside their root.
  • Caps: 512 KB/file, 12 MB total, 1,500 files, 20,000 chunks. Chunks are 28
    lines with 6 lines overlap; very long lines/excerpts are clipped.
  • Tokenisation: lower-case words plus snake_case and camelCase parts, a
    stop-word list and a small German -> English domain map (for example
    Randbedingung -> boundary, Gitter -> mesh, Tor -> port).
  • Ranking: BM25-like term scoring, title/path bonuses, per-root weight,
    coverage factor and diversity limits (max 2 chunks/file, 3/root). Hits are
    numbered K1...Kn and formatted with relative path and line range.
  • Cache: reuse for 120 s or until invalidate_knowledge_cache() is called
    (AI settings save). "Check sources" forces a rebuild and shows a sample.
  • Versions: wheel names and dist-info METADATA for openEMS/CSXCAD, pyproject
    for easyMesh, app/__init__.py for VisualopenEMS. The [K#] header states
    the versions used.
  • Budget: ai_knowledge_max_chars (default 8000, clamped 1,200...24,000).
    build_prompt() keeps knowledge anchors when the ordinary context must be
    trimmed; if knowledge itself is too large it is clipped explicitly.

Safe fixes (Phase 1 allow-list)
  • sim.max_timesteps, sim.end_criteria, sim.nf2ff_enabled
  • nf2ff.enabled, nf2ff.box_mode
  • mesh.preset, mesh.max_cellsize, mesh.min_cellsize,
    mesh.refined_cellsize, mesh.target_frequency
  • boundary.pml_size
  • ports[i].active, ports[i].excite_port, ports[i].resistance,
    ports[i].excite_phase_deg
  Geometry, materials and port coordinates are deliberately excluded.
  apply_changes() deep-copies, resolves exact paths, checks type/range,
  serialises/deserialises the project and only then returns/commits the copy.
  The normal variable resolver runs in MainWindow as an additional gate.

Project generation
  • Seven templates: patch, Yagi, microstrip notch, open-stub band-pass,
    hairpin band-pass, GPS L1 patch and WR62 waveguide.
  • Each TemplateParam declares key, default, kind (float/int/choice/text),
    unit, range, decimals, step, choices and help text.
  • template.build() coerces values, rejects unknown keys, calls a pure
    factory and attaches project.primitives.
  • AI suggest must return one JSON object:
        {"template": "patch", "parameters": {...}, "assumptions": [...]}
    extract_json_object() accepts fenced or plain JSON and rejects unknown
    templates or parameters before the form is filled.
  • Preview/preflight and Create project remain separate user actions.

Structured project patches
  • Allowed operations: set, set_variable, remove_variable, set_port,
    add_port, remove_port, add_primitive, update_primitive,
    remove_primitive, add_material, update_material, set_mesh, set_sim,
    set_nf2ff and set_boundary.
  • Port/primitive/material fields have fixed allow-lists and type checks.
    set_* accepts existing dataclass fields only; *_file, path and source are
    refused so a patch cannot point the project at a new file.
  • Variables pass validate_variable_name(). add_* requires unique names;
    update/remove resolve by name or index and fail when the target is missing.
  • apply_project_patch() applies to deep copies in order and aborts the whole
    proposal on the first error. Apply never builds the mesh, runs the solver,
    commits a staged result or saves a file.

Structural preflight
  • JSON round-trip and variable/expression resolution.
  • Primitive/material/port names, kinds, bounds and duplicate names.
  • Estimated FDTD domain versus geometry, ports and the NF2FF box.
  • Port type, endpoints, resistance, phase and metal contact warnings.
  • Active/excited port presence.
  • Start/target/stop frequency, mesh cells and cell-size limits.
  • Solver timesteps/end criterion, boundary faces, dump/NF2FF expressions.
  • Errors block Apply/Create; warnings do not. It is not a mesh build and not
    an EM simulation.

MCP (optional, off by default)
  • Settings -> MCP (AI control) has the master switch "Enable MCP server and
    GUI control" and the separate "Allow MCP clients to control this running
    window (live bridge)" option. Both are off unless explicitly enabled.
  • While the bridge is listening, a red MCP ACTIVE badge is shown in the
    status bar and [MCP ACTIVE] is added to the window title; the Settings
    menu also shows MCP: ACTIVE and opens the dialog. With only the master
    switch on, an orange MCP ENABLED (no GUI bridge) badge is shown instead.
  • The headless server refuses to start while MCP is off (fail closed);
    --force is only for development and the shipped tutorials. Solver runs
    still require confirm=true, and the bridge is loopback-only with a random
    per-session token.

Settings (app_settings.json, git-ignored)
  ai_provider (offline|opencode), ai_opencode_cmd, ai_model, ai_timeout_s,
  ai_answer_language, ai_max_log_lines, ai_include_script,
  ai_knowledge_enabled, ai_knowledge_paths, ai_knowledge_max_chars,
  mcp_enabled (default false), mcp_live_bridge (default true).
  Test OpenCode only checks whether the command resolves; it sends no prompt.
  Check sources builds the local index and shows a sample; it sends nothing.
  Offline mode keeps diagnosis, fixes, templates, validation and preflight.

Tests and verification
  • python -m pytest tests -q  (current suite: 531 passed)
  • test_ai_knowledge.py covers roots, safe scan, chunking, ranking, budget,
    cache invalidation, version detection, German aliases and prompt citations.
  • Offscreen smoke: ai_assistant_smoke.py, project_generator_smoke.py,
    menu_smoke.py, tab_help_smoke.py, sweep_smoke.py and multirun_smoke.py.
  • Live verification: 2.45 GHz FR4 patch suggestion, a structured patch with
    set_sim/set_port/set_variable and a clean preflight; local retrieval for
    PML/AddLumpedPort/NF2FF questions with visible Sources entries.

Extending
  • New backend: implement AiBackend.run()/cancel() and route it through
    AiWorker; keep context and validation unchanged.
  • New template: pure factory + TemplateParam schema + tests/preflight.
  • New patch operation: allow-list + field schema + type checks + tests.
  • New diagnosis rule: pure RunReport/project -> DiagnosisIssue mapping.
  • New knowledge root: add a KnowledgeRoot in discover_roots() with a narrow
    suffix list and weight; add a term alias only when it is unambiguous.
  • Keep the proposal -> diff -> validation -> explicit apply model.

Limits and planned work
  • The assistant sees a compact digest, not CAD solids or the full mesh.
  • Explanations are probabilistic; the deterministic diagnosis stays the
    authoritative checklist.
  • Local knowledge is lexical, not embedding-based. PDF/DOCX and images are
    not indexed; very new online wiki pages are not fetched automatically.
  • Templates are starting points, not guaranteed designs.
  • No free-form Python, no CAD/STEP generation, no autonomous run loop.
  • Phase 3 (planned): StudySpec, multi-variable optimization, objectives and
    constraints from S-params/NF2FF, resumable study runs and an AI advisor.
""",
    "Project Templates": """PROJECT TEMPLATES — save and reuse complete project setups

What it is
  • A user template is a normal .fcsim.json project file in a separate
    template folder. Unlike the built-in Presets and AI project templates, it
    is your own reusable starting point.
  • Presets -> Save current project as template... stores geometry, materials,
    variables, ports, dumps, mesh/solver settings, notes and display options.
  • Presets -> New project from template... lists all templates with a preview
    and creates a fresh unsaved project from one. The same manager is available
    as File -> New from Template...
  • Simulation results, S-parameter markers and the S-parameter comparison
    reference are deliberately not part of a template.

Saving a template
  1. Build or open the project you want to reuse.
  2. Choose Presets -> Save current project as template...
  3. Enter a name and an optional description (stackup, port convention,
     target application, what to adapt first).
  4. Save. The template file appears in the template folder and in the
     template manager.
  • The dialog shows the project contents (ports, primitives, materials,
    variables, frequency range, mesh preset) before saving.
  • The current project is not modified and no project file is created.

Creating a project from a template
  1. Choose Presets -> New project from template...
  2. Select a template; the preview shows description, creation date,
     contents and the stored project name.
  3. Click New project (or double-click the entry).
  4. If the current project has unsaved changes, VisualopenEMS asks before
     replacing the editor content.
  5. The new project is unsaved: use File -> Save As to keep it. It gets a
     fresh project id and never inherits old results or a comparison reference.

Template folder
  • Default: a "templates" folder next to app_settings.json (next to the EXE
    in the packaged build).
  • The manager shows the current path and offers Change folder... and Open
    folder.
  • Any normal .fcsim.json project copied into the folder is listed as a
    template even without the optional metadata block. Broken files are shown
    with a warning and can be deleted from the manager.
  • Delete removes only the template file; projects already created from it
    and their runs are untouched.

Limits and notes
  • File references stored in the project (FreeCAD/STEP/STL paths) are made
    relative to the template folder. Moving the template alone can break
    those external references; copy the referenced files with it or re-import
    the geometry.
  • A template is a starting point, not a verified design. Rebuild the mesh
    and rerun after adapting frequency, substrate or dimensions.
  • Results are not stored. Use a normal project file if you need to archive
    simulation data.
""",
    "Polarization & Phase Center": """POLARIZATION & PHASE CENTER — derived from the NF2FF far field

What it is
  openEMS does not report axial ratio (AR) or phase center directly. The
  Antenna tab derives both from the complex far field E_theta/E_phi that the
  NF2FF post-processing stores in nf2ff.json (large arrays in
  nf2ff_data.npz) — no solver run and no change to the result. Open the
  dialog with "Polarization…" in the Antenna tab.

Axial ratio (AR)
  From the Stokes parameters per direction and frequency:
      S0 = |Et|^2 + |Ep|^2,   S1 = |Et|^2 - |Ep|^2
      S2 = 2 Re(Et Ep*),      S3 = 2 Im(Et Ep*)
      L  = sqrt(S1^2 + S2^2)                 (linear part)
      AR = sqrt((S0 + L) / (S0 - L))
  AR >= 1, AR_dB = 20 log10(AR). A (nearly) linear polarization has an
  infinite AR — the table says "linear" instead of printing a fake number.
  S3 decides the handedness, it does not enter the AR. Tilt = 0.5*atan2(S2,S1)
  is the polarization-ellipse angle (-90..90 deg).

Handedness
  "RHCP"/"LHCP" follows the sign of S3 with openEMS' exp(+jwt) convention.
  Verify it once with a known circular antenna; if your convention is the
  other one, the label flips (the AR magnitude does not change).

Phase center
  A displacement dr of the phase center shifts the far-field phase by
  -k (r_hat . dr). The dialog fits
      psi(theta) = psi0 + a*sin(theta) + b*cos(theta)
  over the main beam (D within 10 dB of the cut peak) for the phi = 0 and
  phi = 90 cuts:
      dz = -b/k   (along theta = 0 / boresight)
      dx = -a/k   (phi = 0 cut),   dy = -a/k   (phi = 90 cut)
  The result is relative to the NF2FF reference point (the box centre openEMS
  used); an off-centre box shows up here. It is an estimate for a well-defined
  main beam, not a solver fact — the RMS of the phase residual is shown so you
  can judge the fit. If a cut does not contain the main beam, the value stays
  empty ("no main-beam fit").

Limits
  * AR is only meaningful for (nearly) circular polarization; for linear
    antennas the table says "linear".
  * Phase center needs phase unwrapping and one dominant main beam; multi-lobe
    or broadband patterns give a frequency-dependent estimate.
  * Everything is per frequency (f column; Freq combo in the Antenna tab).
  * Old nf2ff.json files without E_theta/E_phi (and without the
    nf2ff_data.npz sidecar) cannot be evaluated — re-run the NF2FF
    post-processing.
  * Copy puts the table on the clipboard as tab-separated text.
""",
    "Field Viewer": """FIELD VIEWER — field dumps as a 3D VTK file (.vtr)

Turns the openEMS HDF5 field dumps into VTK rectilinear grids and shows them in
an embedded 3D view (no external ParaView needed).

Mirrors the openEMS "Field Dumps Analysis via ParaView" workflow.

Loading a different project, a preset, or New Project clears the loaded field
series and its geometry ghosts, so dumps from the previous project cannot stay
on screen.

Buttons / controls
  • "Export project dumps → VTK": converts every dump in the current project's
    simulation/ folder (*.h5, excluding nf2ff_*) into its own folder
    <project>/vtk/<dump-name>/ and loads the first one. For time-domain dumps it
    also writes one file per step
    (<name>_0000.vtr …) plus <name>.series.json, so the steps can be animated.
    The conversion runs with a progress dialog (Cancel stops between files) and
    only rewrites outputs that are older than their dump — clicking it again is
    instant. A long time series writes many files, so the "per-step" checkbox
    next to the button can be unticked for a quick static conversion (then the
    time slider/video export have nothing to play).
    How many step files you get equals the number of samples openEMS stored:
    time-domain dumps are sampled automatically (about 8 samples per period of
    the highest frequency — e.g. every ~27 ps for a 4.6 GHz band), so a dump from
    a run that was stopped early only holds a few samples. The run log lists the
    stored step count per dump after the export.
  • "Open…": open any VTK file — .vtr, .vti, .vtu, .vtp, .vts (XML) or a legacy
    .vtk (e.g. a ParaView example); the reader is picked by extension.
  • "Array": pick the field array to display (point or cell data), e.g.
    magnitude / field / RotH-Field — the ParaView "Cell/Point Array" step.
    The values are raw openEMS SI field values, so the colour bar title shows
    the unit ("magnitude [V/m]"), taken from the dump name: E → V/m, H → A/m,
    D → As/m², J → A/m² (names without a field letter stay unit-less). The
    status line next to the sliders repeats range + unit.
  • "Show" (representation): Surface (default, like ParaView), Wireframe, Slice
    (a cutting plane, axis + position — good for 3D boxes) or Iso-surface
    (a contour of the selected array; Iso-level slider).
  • "Vectors" (ParaView "Glyph"): draws small arrows for the vector field
    (the exporter writes the real part of the dump as the 3-component point
    array "field"; a loaded VTK file may also bring its own vector array).
    The arrows sit on the current representation: Slice → in the cut plane,
    Surface/Wireframe → on the outside of the volume, Iso-surface → on the
    contour. They replace the coloured field plot — an opaque slice, surface or
    volume covers every arrow that points into it, which is what made the
    vectors hard to read. Tick "field below" to get the overlay back
    (off by default; the colour bar stays either way because it also explains
    the arrow colours).
    During playback the arrows rotate with the field, so travelling/oscillating
    fields become visible; while stepping by hand the step label adds how many
    arrows flipped relative to the previous step ("24% reversed …, median
    cos …"), which tells you at a glance whether they really follow the field.
    "size" scales the arrow length (0.1–8 relative to the arrow spacing),
    "arrows" caps how many are drawn (uniform, deterministic decimation —
    every N-th point, so the pattern does not flicker between frames; default
    2000). "same length" (default ON) gives every arrow the same length, i.e.
    only the direction is shown — best for watching a field rotate. Untick it
    to scale the length with |E|: the reference magnitude is measured once over
    the whole series, so the same field strength keeps the same arrow length in
    every frame and the real amplitude change stays visible (99 % of the
    reference maps to the "size" length). A dump without a 3-component field
    array disables the checkbox. All vector settings are remembered across
    sessions (also mirrored to the pop-out and to the default in
    Settings → Viewer settings → Field Viewer… → tab Viewer).
  • "View" (top row, right): standard view of the 3D pane — Isometric, From
    ±X / ±Y / ±Z, or "Fit (keep direction)" (only fits the camera, like the old
    Reset view). Picking one applies it immediately **and is remembered**: every
    field loaded afterwards starts in that view (same setting as Settings →
    Viewer settings → Field Viewer… → tab Viewer → "Default view"; the pop-out
    mirrors it).
  • Viewer colours: Settings → Viewer settings → Field Viewer… → tab Colours
    edits the background, geometry ghosts, X/Y/Z axes and ruler, field
    outline, colour-bar text, geometry opacity and surface transparency. The
    palette applies live to the Field Viewer and its pop-out; the same Viewer
    settings submenu has separate entries for 3D Design, 3D Antenna Pattern
    and Mesh-Viewer.
  • Next to it the bold box tells **which field is on screen**: the loaded file
    name without the frame number, e.g. "Field: E_substrate [V/m]". Hover it for
    the file name, the series length (frames) and the array.
  • Slice position: the slider moves the cutting plane; the spinbox next to it
    shows the exact position in mm and takes a **direct numeric position**
    (mm, Enter applies). A typed value cuts exactly there (the slider only gets
    nudged along and the value is clamped to the data extent). Note: the 3D axes
    are in metres (1 mm = 0.001 m) — the slice controls use mm.
  • "Colour": Auto / manual min-max + Log scale (log colour
    mapping, like ParaView's "Use log scale") + "Rescale".
    Auto follows the CURRENT frame, so every frame uses the full colour table and
    changes over time stay visible (a single range over the whole series would be
    dominated by the excitation pulse at the start and paint all later slices one
    colour). Auto shows the range that is used in read-only fields; "Rescale" is
    off while Auto is on, because that is what Auto already does.
    Untick Auto to freeze the range: the fields keep the values they had, so one
    scale stays for all frames (min/max can be typed, they then stay put when you
    move the Time slider or play). The fields take scientific notation
    ("1.5e-9" or "1,5e-9"). Log scale needs a minimum > 0: a minimum of 0 is
    replaced by the 1 % percentile of the positive values of the frame (at least
    1e-7 of the maximum, because float32 field values below that are noise) and
    shown in the field; values below it are drawn in the lowest colour. Using the
    plain minimum instead would stretch the table over dozens of decades — a
    single near-zero cell would paint the whole slice one colour. "Rescale" uses
    the current frame.
  • "Time" slider + "Play": step through / animate a per-step series. Next to
    the step counter the frame's physical simulation time is shown in ps or ns
    (auto unit), taken from the openEMS HDF5 "time" attribute and written into
    <name>.series.json by the export (frequency-domain steps show "f = … GHz").
  • Film mode: "fps" sets the speed (1–60), "Loop" repeats the sequence,
    "Auto-play" (default OFF) starts immediately after loading/exporting a
    series; the default can be changed in Settings → General Settings… →
    Field Viewer (toggling the checkbox here is remembered too). During playback the colour
    range follows each frame (Auto); untick Auto to freeze it for a stable
    comparison across frames.
    With Loop off the playback stops on the last frame.
  • "Video…" (also Simulation → "Export field video (MP4)…" /
    "Export field animation (GIF)…"): opens the export dialog. Choose the
    format (MP4/H.264 or animated GIF), output file, resolution (current view,
    presets or custom), fps, target duration, and start/end frame range
    (including every-Nth-frame). The dialog shows the resulting frame count
    and duration before you start. Rendering uses the CURRENT view:
    representation, array, slice/iso position, colour range/log scale, outline,
    axes and camera. A progress window can cancel the render; the viewer is
    restored to the frame/settings it showed before. MP4 requires a system
    FFmpeg (`ffmpeg.exe` on PATH or `IMAGEIO_FFMPEG_EXE`); the app offers the
    download link when it is missing. GIF only needs Pillow (256 colours, so
    long series can produce large files).
  • "Pop out": opens a second viewer in its own window, loaded with the same
    file and mirroring representation/array/slice/colour/playback settings (also
    Simulation -> "Field Viewer (pop-out)…"). The tab keeps its view; clicking
    again / "Dock back" / closing the window dismisses the pop-out.
  • "Outline": domain box. "Reset view": fit camera. Mouse: rotate (left),
    pan (middle/shift), zoom (wheel).
  • Axes (View menu, submenu "Axes"; also in the right-click menu): X = red,
    Y = green, Z = blue. "Show axes" hides/shows the orientation triad;
    "Corner marker" puts a small ParaView-style triad in the lower-left corner
    instead of the one inside the scene; "Labels X/Y/Z" toggles the captions
    and "Label font" sets their size; "Size" scales the in-scene triad
    (0.5x / 1x / 2x / 4x / 8x); "Coordinate ruler (numbers)" draws numeric
    x/y/z ticks around the dataset bounds. The unit is selectable (m/cm/mm/µm/nm)
    and follows the project's drawing unit on load (mm by default); planar dumps
    omit the z ruler. All choices are remembered across sessions.
  • Right-click on the controls (not inside the 3D view) opens a menu: Open…,
    Export dumps, Pop out view / Dock view, Reset view, Axes. Inside the 3D
    view the right mouse button stays reserved for navigation.
  • A colour bar shows the scalar range.

What it writes (per dump)
  • point data "magnitude" = |vector field| (the active scalar), and
  • point data "field" = the vector (real part) for glyphs/streamlines.

Notes
  • A dump must cover a volume or plane (Edit Dump: start != stop). A single
    point yields a useless 1-point grid and is skipped.
  • The files are plain .vtr — they open in ParaView too.
  • Needs a working OpenGL (a normal desktop session); in a headless/remote
    session the 3D view may be unavailable but the .vtr files are still written.
""",
    "Export & Interchange": """EXPORT & INTERCHANGE — what leaves the app, in which format

Overview of every export path and what the file is good for. The three
"exchange" formats are STEP (geometry), grid JSON (mesh lines) and Touchstone
(network results) — those are the ones another solver such as CST Studio Suite
reads directly. VTK is the neutral format for field data.

Geometry → CAD / CST
  • File → **Export STEP…** writes the *effective* geometry — the same
    primitives the simulation builds: analytic boxes, cylinders, spheres and
    extruded polygons plus every imported triangle mesh (tessellated, not the
    original BREP). Output is AP214 STEP in millimetres.
    - Object names are kept as STEP product names, so the solids appear in CST
      under the same names as in the Mesh Viewer / project tree.
    - A zero-thickness metal sheet (e.g. the "patch" of the patch preset) is
      written as a planar face, not as a degenerate solid: openEMS only inflates
      it after meshing (2 nm), which is useless as CAD.
    - Closed meshes become solids, open shells stay shells (both are valid and
      either can be assigned a material in CST).
    - Geometry that cannot be represented (a point, a line, a missing mesh) is
      listed in the log and skipped — the rest of the file is still written.
    - Needs FreeCADCmd (same executable as STEP import), set in Settings.
    Reads the live primitive list, so what you see in the Mesh Viewer is what
    you get.
  • FreeCAD… → **Export CAD…** is the opposite direction (FCStd/STEP → per-object
    STL + openems_export.json for the importer). Use it to bring CAD in, not to
    hand geometry out.

Mesh → another FDTD solver
  • Mesh → **Export grid (JSON)…** writes the built mesh lines per axis in mm
    plus cell count, min/max cell size and the FDTD domain. Both openEMS and the
    CST time-domain solver use a rectilinear grid, so feeding the same line
    positions into CST (Mesh.SetLines) makes a comparison run on identical
    cells instead of two independently meshed models.
    Read from the Mesh Viewer's CSX, i.e. the grid that was actually built (not a
    re-derived estimate); build the mesh first. Cylindrical meshes export
    rho/phi/z. JSON layout:
      { "format": "visualopenems-grid", "version": 1, "unit": "mm",
        "axes": [ { "name": "x", "lines": [...], "cells": N,
                    "cell_size_min": …, "cell_size_max": … }, … ],
        "shape": [nx, ny, nz], "domain": { "start": [...], "stop": [...] } }
  • Mesh → **Export CSX XML…** writes the CSXCAD model for AppCSXCAD / ParaView
    (full geometry + grid, no field data).
  • Mesh → **Mesh2FreeCAD** opens the built mesh directly in the FreeCAD GUI:
    - each object becomes one mesh-cell solid (cell-centre rule, same
      CellConstantMaterial semantics as the solver; PEC is a volume here),
    - the file is written to a temporary folder and deleted when FreeCAD
      closes (or when VisualopenEMS exits); "Keep temporary files" in
      Mesh2FreeCAD Parameters is for debugging,
    - **Mesh2FreeCAD Parameters…** selects:
      Also write STEP, FCStd object type (Part solid / Mesh, the latter is
      faster for large models), Add OpenEMS voxel grid (Boundary cells only /
      All occupied cells), Include zero-thickness sheets (patch/ground planes),
      Export port points (start/stop as PORT_<name>_start/_stop plus a
      connecting line). The options are stored in the project file (.fcsim.json),
    - only Cartesian meshes and millimetre projects are supported.

Results → field data (VTK)
  • Simulation → **Export field dumps to VTK…** converts every HDF5 dump in
    <project>/simulation into <project>/vtk/.
    - One static <dump>.vtr per dump, plus one <dump>_0000.vtr … per stored step
      (for animation) and a <dump>.series.json sidecar (labels, files, physical
      times/frequencies, stride) that the built-in viewer reads.
    - A ParaView collection <dump>.pvd is written too: open it in ParaView and the
      whole series plays from one file. Its slider value is the physical step
      position (time for TD dumps, frequency for FD dumps), not the step index.
      The .pvd is rebuilt from the sidecar when an up-to-date series is reused,
      so older exports end up complete as well.
    - Incremental: an output newer than its dump is reused, so clicking again is
      instant. The per-step checkbox writes the series (many files); step_stride
      keeps only every N-th step.
    - Point data: the scalar "magnitude" (active) and, for xyz dumps, the vector
      "field" (real part). Values are raw openEMS SI units (E in V/m …).
  • Simulation → **Export field video (MP4)…** / **Export field animation
    (GIF)…** renders the loaded series with the current Field Viewer view
    (fps from Settings).

Results → network data
  • The S-Params viewer exports **Touchstone** (.s1p / .s2p / …), **CSV**
    (frequency + every Sij as dB / phase / real / imaginary) and an **ASCII
    table** (.txt) via "Export…" (or the plot's right-click menu). Touchstone
    is the standard both CST and openEMS read. One FDTD run measures one
    S-matrix column; the automatically written Touchstone is only created once
    the matrix is complete (partial matrices stay in sparams.json), so a 2-port
    needs both excitations. An explicit viewer export writes missing cells as 0
    and adds a warning comment.
  • Every viewer (S-Params, Antenna, Field Viewer) exports **PNG**.

Quick reference
  data                    format            direction        consumer
  geometry                STEP (mm)         out              CAD, CST, FreeCAD
  mesh lines              grid JSON (mm)    out              CST FDTD
  S-parameters            Touchstone .sNp   out / in         CST, VNA, skrf
  E/H field volumes       VTK .vtr + .pvd   out              ParaView
  full model (CSX)        CSX XML           out              AppCSXCAD

Limits
  • STEP carries geometry only — no materials, no ports, no boundaries. Assign
    them in CST by the preserved object names.
  • There is no field-data *import*: openEMS dumps are HDF5, CST exports its own
    formats. Compare solvers via S-parameters / far fields or via VTK in
    ParaView.
  • Units are converted to mm on export (STEP and grid JSON); Touchstone keeps
    Hz. The project's Drawing unit (Mesh) is the source unit.
""",
    "Solver Parameters": """SOLVER PARAMETERS — openEMS FDTD init + Run() options

Simulation menu → Solver Parameters…. Every option maps 1:1 to the openEMS
"Simulation" concepts page; the defaults reproduce the normal behaviour.

FDTD initialization (openEMS(...))
  • OverSampling — Nyquist oversampling of time-domain dumps (auto = off).
  • TimeStepFactor — multiply the stability (CFL/Rennings2) timestep by this
    factor (0<x<=1). It only ever REDUCES the timestep (safer, slower); for
    marginally stable runs. auto = 1.
  • TimeStepMethod — 1 = CFL, 3 = Rennings2. auto = CFL; Rennings2 can inject
    late-time energy on meshes with very thin copper and high grading.
  • Max simulated time — SetMaxTime() caps the SIMULATED time (not wall-clock),
    seconds. The simulated duration T sets the frequency resolution df = 1/T,
    so a longer run resolves closer frequencies (typical RF: a few ns).

Run() options
  • Verbose (0-3) — engine log detail.
  • Engine — fastest (default), basic, sse, sse-compressed, multithreaded.
    Mainly for benchmarking / verification.
  • Cleanup — delete known old output files in the sim dir before running, so
    stale results cannot be mistaken for new ones. ON by default.
  • Setup only — pre-process (build the operator) and stop: NO FDTD run and no
    results. Useful with the debug options to validate a model quickly.
  • Disable dumps — ignore all field-dump boxes (faster).
  • Dump statistics — write openEMS_run_stats.txt / openEMS_stats.txt.
  • Debug material / Debug PEC — write the material / metal distribution as
    DISCRETIZED to VTK: the most direct way to see what the mesh made of the
    model.
  • Debug boxes / operator / CSX — write probe+dump boxes, the FDTD operator and
    the parsed geometry (debugCSX.xml).
  • Show probe discretization — report where each probe snapped to the grid.
  • Legacy HDF5 dumps — HDF5 dumps with the reversed (legacy) axis order.
  • Cell-constant material — assume a material is constant inside a cell
    (material probing at the cell centre).

Threads (numThreads), EndCriteria (dB) and NrTS are on the Simulation
Parameters window — not repeated here.
""",
    "Mesh & Domain Rules of Thumb": """MESH & DOMAIN RULES OF THUMB — set the parameters yourself

Work through the sections in order: wavelengths, cell sizes, domain,
ports, run control. Section 8 lists what to check after each step.
Example numbers are for an antenna simulated from 24 to 26 GHz.

0. Wavelengths to work with
   • λ [mm] = 300 / f [GHz]
   • Cell sizes use λ at f_stop (the shortest wavelength).
     Example: 300 / 26 = 11.5 mm.
   • The domain size uses λ at f_start (the longest wavelength).
     Example: 300 / 24 = 12.5 mm.

1. Max cell size — sets accuracy and cell count
   • Quick runs, S11 trends:  λ/15  (density preset "medium", ~0.7 % phase error)
   • Final patterns and gain: λ/20  (density preset "high",   ~0.4 % phase error)
   • Keep the Mesh-tab max cell goal and the antenna density preset the
     SAME. If the goal is coarser (e.g. λ/12 with density 20), Fit NF2FF
     reserves room for the larger cells and squeezes the box against the
     antenna, so the near-field warning does not go away.
   • Cell count grows roughly with N³: λ/15 → λ/20 ≈ 2.2× more cells.

2. Min cell size — protects the geometry and sets the timestep
   • Min cell ≤ the smallest distance between two parallel faces along
     that axis (slot width, tooth thickness, step height). If two faces
     are closer than the min cell, one of them is dropped and blurred onto
     a neighbouring line. For stepped or corrugated parts this ruins S11.
   • Min cell is a FLOOR, not a target. Setting it smaller than the
     geometry needs has no effect (λ/60 and λ/50 can give the same grid).
     Set it slightly below the smallest feature and stop there.
   • Timestep ≈ proportional to the smallest cell. Halving the smallest
     cell roughly doubles the number of timesteps. Avoid going far below
     ~λ/100 unless a feature forces it.
   • Use the per-axis values (min cellsize x/y/z) when only one axis has
     small features (e.g. only z for a stack of thin steps).

3. Grading
   • Use 1.3–1.4. 1.5 saves only ~1 % of cells and usually makes the
     timestep worse.
   • Grading warnings up to ~2 in the build log are acceptable. Above that,
     lower the min cell or look for near-duplicate faces.

4. Domain size (Simulation Parameters → Antenna simulation → PML distance)
   • Air needed around the antenna (the MINIMUM):
       λ/4  from the antenna to the NF2FF box (outside the reactive near field)
     + λ/4  from the NF2FF box to the PML
     + 2 × max cell of slack
   • As a PML-distance factor: 0.5 + 2/N, where N = cells per λ. Round up:
       N = 20 → 0.60 λ      N = 15 → 0.62–0.65 λ
     Below ~0.57 λ the far field is unreliable. Larger only costs time.
   • Shrinking the air usually saves less than expected (often ~25 %). Air
     cells are large; most cells sit inside the antenna.
   • After Build Mesh → Fit NF2FF to Geometry: if the box is still too
     close, the log prints the PML distance you need.
   • Keep the PML at 8 cells.
   • Use symmetry planes whenever geometry and excitation allow it.
     A quarter model has about 4× fewer cells.

5. Ports and feed
   • Put the port box edges on real geometry faces (e.g. the waveguide
     inner walls). Edges in free space add extra grid lines.
   • The excitation plane radiates both ways. Close anything behind the
     port start (PEC backshort), or it radiates backwards. Symptoms:
     efficiency > 1 and NaN gain.

6. Frequencies and run control
   • NF2FF frequencies must lie inside [f_start, f_stop].
   • End criterion: −50 dB for final runs, −40 dB for quick checks.
   • max timesteps is only a safety cap. It changes the worst-case ETA,
     not the real run time.

7. Estimating run time
   • Time ≈ cells × timesteps / speed
       timesteps ≈ simulated time ÷ dt. Take the simulated time from a
       previous run of the same design: "end-criteria … reached after N
       timesteps" × "FDTD timestep is" in the log. Closed or resonant
       structures (backshorts, corrugations) ring much longer than open ones:
       a closed feed can make the same antenna need several times longer.
       speed in MC/s (million cell updates per second) is printed in the
       simulation log; typically 15–55 and it varies between runs.
   • Example: 0.85 M cells × 60,000 steps ÷ 25 MC/s ≈ 34 min.
   • Use the "ETA ~ … (energy)" value in the status bar once the energy
     has started to fall; the "max" value is only the worst case.

8. Workflow and what to check
   1. Set Simulation Parameters, then Mesh parameters.
   2. Build Mesh. In the log, check:
        – cell count and timestep
        – grading warnings (≤ 2)
        – "imported-solid face planes on the grid" lists the axes you need
      The Mesh Viewer title shows "MESH OUTDATED" when settings changed
      after the last build: rebuild before going on.
   3. Fit NF2FF to Geometry. There should be no warning. If there is one,
      apply the suggested PML distance and go back to step 2.
   4. Quick run first (λ/15, −40 dB), then the final run (λ/20, −50 dB).
   5. Check the results:
        – efficiency close to 1 (or below), no NaN gain
        – S11 stable between the λ/15 and λ/20 runs. If not, the mesh
          is still too coarse somewhere.
""",
    "Antenna Simulation": """ANTENNA SIMULATION — settings that keep FDTD results trustworthy

FDTD antenna results are sensitive to the mesh, the boundary placement and
the material data. The checks below are the usual causes of a shifted
resonance frequency or a wrong efficiency / gain. Enable Simulation
Parameters (Ctrl+Shift+P) → "Antenna simulation mode" to apply the mesh
density, PML distance and NF2FF defaults of this checklist in one click.
While it is ON it OVERRIDES the Mesh-tab resolution: the density selected in
the antenna group is enforced with the reference wavelength taken at f_max
(the highest band frequency), so the whole band is resolved — not just the
design frequency.

1. Mesh density — numerical dispersion
   A coarse grid makes waves travel artificially slowly in the solver, which
   pushes the resonance frequency DOWN.
   • Rule of thumb: at least 15–20 cells per wavelength (λ) at the HIGHEST
     frequency you simulate. (Mesh presets: low ≈ 10, medium ≈ 15,
     high ≈ 20, very_high ≈ 25, extreme ≈ 40 cells/λ — pick "extreme" in the
     antenna group for a CST-grade convergence check.)
   • Use the one-third/two-thirds rule for smooth transitions between cell
     sizes (Mesh → Smooth metal edge = one_third_two_thirds).
   • "Refine mesh at metal interfaces (graded)" (Mesh Parameters, on for new
     projects) inserts graded lines on the air/substrate side of every metal
     face — finest next to the metal, coarsening with distance by the Max
     grading ratio. Use it when the field concentrates at a surface; turn it
     off if the added cells are not worth the runtime.
   • Avoid relying on pure automatic meshing alone — it often under-resolves
     the critical edges of the radiator. Check the result in the Mesh Viewer.
   • Where a small feature forces a very small cell (feed gap, thin wire,
     high-εr layer), the Courant-stable time step shrinks with it and the run
     needs far more steps — resolve the feature, but do not refine the whole
     domain to the same size.

2. Edge resolution — sub-pixel effect
   openEMS snaps geometry to the Yee grid. If the resonant structure is not
   exactly on mesh lines it is rounded to the nearest cell; if the structure
   is thereby interpreted as slightly LARGER, the resonance shifts down.
   • Place explicit mesh lines exactly on the physical edges of the
     resonant structure (Mesh Overrides → Num lines (edge gaps), and
     Smooth metal edge / closely-placed-edges handling).
   • Verify in the Mesh Viewer that grid lines pass through the patch edges,
     the feed gap and thin substrates — the "Domain overview" and cell-size
     plots show where you are coarse.

3. Substrate permittivity (εr)
   εr is normally entered as a constant, but real substrates (FR4, Rogers…)
   are dispersive — the value depends on frequency.
   • Check that the εr you assigned is correct for YOUR TARGET FREQUENCY.
   • Too high an εr shortens the effective wavelength in the material and
     makes the structure resonate LOWER.
   • Losses matter too: a missing loss tangent (tand / kappa) inflates Q and
     efficiency, and a metal modelled as a perfect electric conductor (PEC)
     reports 100 % radiation efficiency by definition.

4. Boundary distance — PML too close
   If the absorbing boundaries sit too close to the radiator, its near field
   interacts with them and adds parasitic capacitance, again pulling the
     resonance down.
   • Keep at least λ/2 to λ — measured at the LOWEST frequency of the band —
     between the structure and the simulation boundary.
   • Simulation Parameters → "Air margin auto" uses λ/4 at the STOP
     frequency, which is smaller than λ/2 at f_start. Antenna simulation
     mode replaces it with the λ/2 rule (configurable as a multiple of λ).
   • The black dashed frame in the Mesh Viewer is the domain; too close →
     wrong resonance, too far → far more cells (RAM and runtime).
    • Prefer PML on the radiation sides; PEC is usually fine on a ground
      plane / symmetry face.

5. NF2FF box — far-field integration surface
   The NF2FF post-processing integrates the tangential fields over a closed
   box around the radiator. That surface must sit in the FAR FIELD — roughly
   λ/2 or more from the structure. Inside the reactive near field (~λ/2π) the
   Prad / Dmax / gain come out wrong even though the plot looks plausible.
   • Simulation Parameters → "Antenna simulation mode" → "NF2FF box" sets the
     distance in λ at f_start; "Fit to geometry + air margin" applies it and
     clamps the box so it stays strictly inside the PML.
   • PCB / non-antenna runs keep the small λ/4-at-f_stop box: there the box is
     just an energy/field probe, not a far-field surface, so tight is fine.
   • The box must enclose ALL sources and keep all six faces; a box that is
     too small (or clamped to a PEC domain face) yields Prad≈0 or a wrong Dmax.
   • Centre rule (important): openEMS expands the far field on a sphere around
     nf2ff.center. That centre MUST equal the box centre (start+stop)/2 —
     otherwise the surface integral is evaluated off-centre and the pattern
     comes out distorted even though the plot looks fine (a dipole then reads
     e.g. Dmax 3.3 dBi / 45° beamwidth instead of 2.1 dBi / 78°).
     "Fit NF2FF to Geometry" sets the centre to the box centre; a run warns and
     snaps it back if a project still carries a stale centre. The pre-run
     check shows this before the run and can centre the box for you.
   - Timesteps: a run that stops after a few hundred steps cannot radiate a
     usable pattern. The pre-run check compares NrTS with the mesh/sweep
     recommendation and with three excitation periods; "Apply fixes and
     continue" raises it. If the dialog says the NF2FF box is inside the
     reactive near field, enlarge the air margin or use Antenna simulation
     mode and rebuild the mesh before expecting a reliable absolute pattern.
   • Equal margins: give the box the SAME stand-off on all six faces (centred
     on the geometry). A one-sided box sits close to the structure on the near
     faces (reactive near field) and tilts the pattern. This is a recommendation
     (fit does it for you); the centre rule above is the hard requirement.
   • Only one box: the FDTD domain (with its PML) and, inside it, the NF2FF box.
     The NF2FF box must stay clearly inside the domain — too close to the PML
     and reflections contaminate the pattern.

General FDTD limitations to keep in mind
   • Cost and memory — the whole 3D volume (antenna + free space) is
     discretized; electrically large or fine-featured models can run from
     hours to days. Use threads (Simulation Parameters) and start coarse.
   • Open-boundary approximation — antennas radiate into infinite space but
     FDTD needs a finite box; imperfect absorbers reflect energy back into
     the domain and contaminate low-frequency or high-Q results.
   • Staircasing — curved or diagonal geometry (circular patches, wire
     bends) is approximated by rectilinear cells, which shifts resonance and
     gain unless you refine or use conformal/sub-gridded FDTD.
   • Fine feature vs. domain size — a tiny feed gap drives Δx down, Δt down
     (Courant) and the step count up; keep the fine cells local.
   • Narrowband vs. time domain — for simple, high-Q, narrowband metal
     antennas a frequency-domain solver (MoM / FEM) is often much faster,
     because it only solves the frequencies of interest instead of marching
     through thousands of time steps. FDTD pays off when you need wideband
     S-parameters, transients or field distributions in one run.

Good antenna workflow in this app
   1. Mesh → preset "high" or better (≥ 20 cells/λ) and build; review the
      grid in the Mesh Viewer before running.
   2. Simulation Parameters → boundary: PML on radiation faces, air margin
      ≥ λ/2 at f_start (Antenna simulation mode does this for you).
   3. Assign the real substrate εr (and tand) for your target frequency.
   4. Run, then check S-Params: the S11 minimum should sit at the design
      frequency; if it is low, re-check items 1–4 above.
   5. Antenna tab (NF2FF enabled) → directivity, gain, efficiency, pattern.
""",
}

_DEFAULT_HELP = """No help defined for this tab yet."""


def help_for(tab_title: str) -> str:
    return TAB_HELP.get(tab_title, _DEFAULT_HELP)


class TabHelpDialog(QDialog):
    """Dialog showing help for one tab; combo switches tabs without reopening."""

    def __init__(self, parent: QWidget | None, initial_tab: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("Help")
        self.resize(640, 520)
        root = QVBoxLayout(self)

        row = QComboBox()
        row.addItems(TAB_ORDER)
        if initial_tab in TAB_ORDER:
            row.setCurrentText(initial_tab)
        elif initial_tab:
            # unknown tab name — still show its content if present
            row.addItem(initial_tab)
            row.setCurrentText(initial_tab)
        root.addWidget(QLabel("Tab"))
        root.addWidget(row)

        self.viewer = QPlainTextEdit()
        self.viewer.setReadOnly(True)
        self.viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.viewer.setFont(self.viewer.font())
        root.addWidget(self.viewer, 1)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        root.addWidget(bb)

        row.currentTextChanged.connect(self._reload)
        self._combo = row
        self._reload(row.currentText())

    def _reload(self, title: str) -> None:
        self.viewer.setPlainText(help_for(title))


def show_tab_help(parent: QWidget | None, tab_title: str) -> None:
    dlg = TabHelpDialog(parent, tab_title)
    dlg.exec()


def make_help_button(tab_title: str, on_click) -> QPushButton:
    btn = QPushButton("Help")
    btn.setToolTip(f"Help for the {tab_title} tab")
    btn.clicked.connect(on_click)
    return btn


def inject_help_button(page: QWidget, tab_title: str, parent: QWidget | None) -> bool:
    """Insert a Help button at the top of a tab page that already has a layout.

    SimParamsPanel / SParamViewer / MeshGeometryViewer are panels — this adds
    a slim header row. Returns True if a button was inserted.
    """
    layout = page.layout()
    if layout is None:
        return False

    from PySide6.QtWidgets import QHBoxLayout

    header = QWidget()
    hl = QHBoxLayout(header)
    hl.setContentsMargins(0, 0, 0, 0)
    lbl = QLabel(tab_title)
    lbl.setStyleSheet("font-weight: bold;")
    #: let the page update the header with a status/detail in parentheses
    page._help_header_label = lbl
    page._help_header_title = tab_title
    hl.addWidget(lbl)
    hl.addStretch(1)
    hl.addWidget(make_help_button(tab_title, lambda _=False, t=tab_title: show_tab_help(parent, t)))

    # Insert as first child where possible
    if hasattr(layout, "insertWidget"):
        try:
            layout.insertWidget(0, header)
        except Exception:  # noqa: BLE001
            layout.addWidget(header)
    else:
        layout.addWidget(header)
    return True
