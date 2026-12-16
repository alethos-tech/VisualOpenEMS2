# Solidcraft → VisualopenEMS: Phase-0-Vertrag und Integrationsplan

**Status:** Phase 0 abgeschlossen; Phase 1 (dateibasierter Import) umgesetzt  
**Stand:** 2026-12-13  
**Bezug:** Solidcraft 0.53.0, Exchange-Snapshot-Schema 1, VisualopenEMS 0.24.4

Dieses Dokument legt den dateibasierten Übergabevertrag zwischen Solidcraft und
VisualopenEMS fest. Es beschreibt außerdem die Mapping-Regeln, die Referenzmodelle
und die geplante Modulstruktur. Der Vertrag und die Phase-1-Implementierung sind
getrennt: Der Code liegt in `app/freecad_io/solidcraft_import.py`, die
Nutzer-Anleitung in [`SOLIDCRAFT_IMPORT_DE.md`](SOLIDCRAFT_IMPORT_DE.md).

---

## 1. Kurzfassung

Solidcraft bleibt der **CAD-Master**, VisualopenEMS der **EM-Solver**. Die
Kopplung erfolgt über ein versioniertes Handoff-Paket:

```
solidcraft_handoff/
  solidcraft_openems.json     # Manifest (dieser Vertrag)
  stl/Body1.stl, ...          # bei geometry.mode = "stl"
  model.json                  # bei geometry.mode = "snapshot"
  model.step                  # bei geometry.mode = "step"
```

Das Manifest trägt die Informationen, die CAD nicht liefern kann:

- welche Körper PEC, Dielektrikum oder Conducting Sheet sind,
- welche Solidcraft-Materialnamen auf welche EM-Materialien abgebildet werden,
- wo Ports liegen und welchen Typ sie haben,
- Frequenzbereich, Randbedingungen und Mesh-Hinweise,
- Herkunft (Design, Revision, Solidcraft-Version, Import-ID).

Die Geometrie selbst kommt aus einem von drei Modi:

| Modus | Quelle | Einsatz |
|---|---|---|
| `stl` | eine STL pro Body | MVP, kompatibel mit dem vorhandenen STL-Manifest-Import |
| `snapshot` | ein Solidcraft-Exchange-Snapshot | langfristig bevorzugt: Namen, Faces, Materialien, Parameter, kein FreeCADCmd |
| `step` | ein STEP-File | Fallback und Rückweg; Tessellierung über FreeCADCmd |

**Empfehlung:** Phase 1 mit `stl` beginnen, den Vertrag aber so bauen, dass
`snapshot` später ohne Manifest-Bruch dazukommt.

---

## 2. Was bereits vorhanden ist

### VisualopenEMS

- `app/freecad_io/cst_import.py` und `app/ui/cst_import_dialog.py`:
  fertiges Muster für ein Paket aus Manifest + einer STL pro Solid, inkl.
  Materialien, Ports, Frequenz, Rändern und Vorschaudialog.
- `app/freecad_io/step_export.py`: STEP AP214 in mm, Objektnamen bleiben
  STEP-Produkte.
- `app/freecad_io/stl_import.py`: einzelne STLs, Ordner oder Manifest.
- `app/mcp/imports.py`: `import_geometry()` für STEP/STL/OBJ/FCStd/CST/Gerber/KiCad.
- `app/mcp/service.py`: `voems_geometry_import`, `voems_project_patch`,
  `voems_mesh_validate`, `voems_simulation_run`, `voems_sweep_run`,
  `voems_results_summary`, `voems_results_export`.
- `app/models/project.py`: `GeometryFile`, `GeomAssignment`, `MaterialDef`,
  `PortDef`, `BoundarySpec`, `MeshSpec`.
- `app/simulation/sweep.py`: Sweep über Projektvariablen/Port-Phase, nicht über
  externe CAD-Geometrie.

### Solidcraft

- `export-snapshot`: stabiles JSON (Schema 1) mit Parametern, Materialien,
  Bodies, Mesh, benannten Faces/Edges/Corners, Features; deterministisch.
- `file.export_step`: STEP, optional nur ausgewählte Bodies.
- `file.export_stl`: STL pro Body; ein Aufruf pro Body.
- `file.export`: STEP/STL/OBJ/3MF/…; `3mf-tagged` mit B-Rep-Face-Tags.
- `parameters.list/change`, `export-snapshot --param`: Parameterwerte lesen und
  pro Sweep-Punkt eine neue Geometrie erzeugen.
- `document.inspect`, `body_topology`: Bodies/Faces/Kanten für Validierung und
  Port-Platzierung.
- `solidcraft-cli mcp --headless --structured`, `--http`, `--allow-path`:
  deterministische Anbindung ohne GUI.
- Plugins: Exporter-Plugins möglich, aber **Wasm-Sandbox ohne Netzwerk**; ein
  Plugin kann ein Paket schreiben, nicht direkt VisualopenEMS aufrufen.

### Am 2026-12-13 validierte Annahmen

Mit Solidcraft 0.53.0 und einem Wegwerf-Quader im Temp-Ordner geprüft:

- `solidcraft-cli run … --save plate.sc --out plate.step` schreibt ein
  gültiges STEP-File.
- `solidcraft-cli export-snapshot plate.sc --out plate.snapshot.json
  --relative-tolerance 0.001` liefert Schema 1, `unit: mm`, einen Body
  `Plate`, `material: Aluminum`, 96 Dreiecke und Parameter `d1/d2/d3`.
- Das Material im Snapshot ist **physikalisch** (Dichte 2700 kg/m³,
  `properties: []`), nicht EM-spezifisch.
- `attributes` am Body ist leer – wie in der Solidcraft-Dokumentation
  beschrieben. Ports/EM-Rollen müssen deshalb in Schema 1 über das Manifest
  kommen.

Damit sind die zentralen Annahmen dieses Vertrags praktisch bestätigt.

### Die entscheidende Lücke

Solidcrafts Exchange-Snapshot sieht `attributes` auf Bodies/Faces für
„Ports, Boundary Conditions“ vor. Sie sind derzeit **leer**, weil Designs noch
keinen Ort haben, sie zu speichern. Ports und EM-Materialrollen müssen deshalb
in Schema 1 über das Manifest kommen. Das ist kein Nachteil: Die EM-Sicht
gehört ohnehin nicht in das CAD-Modell.

---

## 3. Der Handoff-Vertrag `solidcraft-openems-v1`

Das vollständige JSON-Schema liegt unter:

- `docs/schemas/solidcraft-openems-v1.schema.json`
- Beispiele: `docs/schemas/solidcraft-openems-v1.example.json` (STL) und
  `docs/schemas/solidcraft-openems-v1.primitives.example.json` (reine
  Box/Zylinder/Kugel-Parameter).

### 3.1 Top-Level

```json
{
  "format": "solidcraft-openems-v1",
  "schema_version": 1,
  "source": {},
  "units": { "geometry": "mm", "frequency": "Hz" },
  "transform": {},
  "parameters": {},
  "materials": [],
  "geometry": {},
  "bodies": [],
  "ports": [],
  "frequency": {},
  "boundaries": {},
  "mesh": {},
  "sim": {},
  "options": {},
  "warnings": []
}
```

Pflichtfelder: `format`, `schema_version`, `units`, `geometry`, `bodies`.

### 3.2 `source`

```json
{
  "design": "examples/msl_line.sc",
  "revision": "opaque-token",
  "solidcraft_version": "0.53.0",
  "snapshot_schema": 1,
  "exported_at": "2026-12-13T12:00:00Z",
  "import_id": "msl-line-001"
}
```

- `design` und `revision` sind Provenienz, keine Steuerdaten.
- `import_id` identifiziert einen Bridge-Export. Ein Re-Import mit
  `replace_geometry` entfernt genau die Bodies/Assignments dieses Imports.
- `snapshot_schema` wird beim Import gegen die unterstützte Version geprüft.

### 3.3 `geometry`

```json
{
  "mode": "stl",
  "snapshot": "model.json",
  "step": "model.step",
  "tessellation": {
    "quality": "fine",
    "chord_mm": 0.05,
    "relative_tolerance": 0.0005
  }
}
```

- `mode = "stl"`: `bodies[].mesh` ist Pflicht.
- `mode = "snapshot"`: `geometry.snapshot` ist Pflicht; `bodies[].name` muss
  einem Snapshot-Body entsprechen.
- `mode = "step"`: `geometry.step` ist Pflicht; `bodies[].name` muss einem
  STEP-Produkt entsprechen (oder `bodies[].step_product` nennen).
- `tessellation` ist nur für `step`/`snapshot` relevant; bei `stl` wird die
  mitgelieferte Mesh-Qualität verwendet.

### 3.4 `bodies`

```json
{
  "name": "Substrate",
  "material": "FR4",
  "solidcraft_material": "FR4",
  "representation": "solid",
  "priority": 5,
  "mesh": "stl/Substrate.stl",
  "snapshot_body": "Substrate",
  "step_product": "Substrate",
  "notes": ""
}
```

- `name` ist die autoritative Objektidentität. Sie wird beim Re-Import zum
  Matchen verwendet.
- `material` referenziert `materials[].name`, nicht den Solidcraft-Namen.
- `solidcraft_material` ist optional und dient der automatischen Zuordnung.
- `representation`:
  - `solid`: geschlossenes Volumen,
  - `sheet`: null-dicke Fläche,
  - `auto`: Ableitung aus Dünnheit/Planarität (Warnung im Import).
- `priority` überschreibt die Material-Priorität.

### 3.5 `materials`

```json
{
  "name": "FR4",
  "source": ["FR4", "FR-4"],
  "kind": "dielectric",
  "epsilon": 4.4,
  "permeability": 1.0,
  "kappa": 0.0,
  "tand": 0.02,
  "priority": 5,
  "color": [0.2, 0.6, 0.3, 1.0]
}
```

- `name` ist der Zielname in VisualopenEMS und muss eindeutig sein.
- `source` sind ein oder mehrere Solidcraft-Materialnamen (case-insensitive).
- `kind`:
  - `pec`: perfekter Leiter,
  - `dielectric`: εr, μr, κ, tanδ,
  - `conducting_sheet`: κ; VisualopenEMS baut das Sheet aktuell mit
    Dicke 0 (`thickness_mm` ist nur Dokumentation),
  - `ignore`: Body wird nicht in die Simulation übernommen.
- `lumped_rlc` ist bewusst **nicht** in v1; VisualopenEMS modelliert R/L/C
  nicht als Material.
- Dispersive/anisotrope Materialien sind nicht in v1.

### 3.6 `ports`

Gemeinsame Felder:

```json
{
  "name": "p1",
  "type": "msl",
  "start": [0.0, -1.5, 1.6],
  "stop": [10.0, 1.5, 0.0],
  "active": true,
  "excite": true,
  "excite_phase_deg": 0.0,
  "reverse": false,
  "resistance": 50.0,
  "sparam_ref_mode": "auto",
  "sparam_ref_z0": 50.0,
  "source_face": "F2:side"
}
```

- `start`/`stop` in mm, nach dem Transform.
- `excite`: genau ein Port sollte `true` sein, wenn
  `options.require_excitation = true` (Default).
- `sparam_ref_mode`: `auto`, `port`, `fixed`; siehe VisualopenEMS-Portdialog.
- `source_face`/`source_body` halten die Herkunft; die Platzierung erfolgt
  weiterhin über `start`/`stop`. Der Importdialog kann Ports aus
  Snapshot-Flächen ableiten und als `options.extra_ports` mit dem Projekt
  speichern.

Typ-spezifische Pflichtfelder:

| Typ | Zusätzlich erforderlich |
|---|---|
| `lumped` | `direction` (x/y/z) |
| `msl` | keine; `prop_direction`/`exc_direction` optional |
| `rect_waveguide` | `direction`, `wg_a`, `wg_b`; `wg_mode` default TE10 |
| `circ_waveguide` | `direction`, `wg_radius`; `wg_mode` default TE11, `wg_pol_ang` |
| `coaxial` | `direction`, `coax_r_i`, `coax_r_o`, `coax_r_os`; Materialien optional |
| `stripline` | `strip_height`; `metal`, `prop_direction`, `exc_direction` optional |
| `cpw` | `cpw_gap`; `metal`, `prop_direction`, `exc_direction` optional |
| `curve` | keine; `resistance` ist der Bezug |

Nicht in v1: generischer `waveguide` und `probe`. Beide sind in der GUI nicht
angeboten bzw. liefern keine S-Parameter.

### 3.7 `frequency`, `boundaries`, `mesh`, `sim`

```json
{
  "frequency": {
    "start_hz": 1000000000,
    "stop_hz": 4000000000,
    "target_hz": 2400000000
  },
  "boundaries": {
    "xmin": "PML", "xmax": "PML",
    "ymin": "PML", "ymax": "PML",
    "zmin": "PEC", "zmax": "PML",
    "pml_size": 8,
    "air_margin_mm": ["auto", "auto", "auto", "auto", 0.0, "auto"]
  },
  "mesh": {
    "preset": "high",
    "min_cellsize_mm": 0.2,
    "max_cellsize_mm": 2.0,
    "cells_per_wavelength": 20.0,
    "target_frequency_hz": 2400000000,
    "manual_lines": { "x": [], "y": [], "z": [] }
  },
  "sim": {
    "end_criteria": 1e-5,
    "max_timesteps": 1000000,
    "num_threads": 0
  }
}
```

Alle Blöcke sind optional. Nicht genannte Felder bleiben beim Import unverändert.
`dumps` und `nf2ff` sind bewusst **nicht** in Schema 1; sie kommen additiv in
Schema 2 (ältere strikte Leser lehnen sie dann mit einer klaren Meldung ab).

### 3.8 `options`

```json
{
  "import_mode": "merge",
  "replace_ports": false,
  "unmapped_material": "error",
  "infer_materials": false,
  "allow_missing_bodies": false,
  "require_excitation": true,
  "max_triangles_per_body": 2000000,
  "sheet_thickness_mm": 0.1,
  "copy_geometry_into_project": true
}
```

- `import_mode`:
  - `merge`: Bodies per Name aktualisieren/hinzufügen; nicht genannte Bodies
    und Ports bleiben.
  - `replace_geometry`: nur die Bodies/Assignments desselben `import_id`
    entfernen, dann neu importieren; Benutzer-Ports bleiben.
  - `replace_all`: alle aus diesem Manifest stammenden Bodies, Materialien und
    Ports ersetzen; nur mit expliziter Bestätigung.
- `replace_ports`: Ports aus dem Manifest ersetzen statt hinzuzufügen.
- `unmapped_material`: `error`, `ignore` oder ein Materialname.
- `infer_materials`: nur Metallnamen → PEC; **Dielektrika werden nie geraten**.
- `allow_missing_bodies`: fehlende Bodies nur warnen statt abzubrechen.
- `max_triangles_per_body`: Schutzgrenze; Überschreitung = Fehler (oder
  Warnung mit `allow_large_meshes` in einer späteren Version).
- `sheet_thickness_mm`: Schwelle für `representation = "auto"`.

---

## 4. Mapping-Regeln

### 4.1 Einheiten und Transform

Reihenfolge:

1. `scale`
2. `rotate_z_deg`
3. `flip_y`
4. `translate_mm`

Alle Koordinaten sind danach Millimeter. `units.geometry` ist in v1 auf `mm`
festgelegt. Andere Einheiten werden abgelehnt, nicht still konvertiert.

### 4.2 Namen

- Body-Namen werden getrimmt, case-insensitiv verglichen und in ihrer
  Originalschreibweise gespeichert.
- Kollisionen:
  - `merge`: existierenden Body mit gleichem Namen aktualisieren, wenn er aus
    demselben Import stammt; sonst Fehler (kein stilles Überschreiben).
  - `replace_geometry`: nur Bodies mit gleichem `import_id` entfernen.
  - `replace_all`: alle Manifest-Bodies ersetzen, mit Bestätigung.
- Dateinamen für STLs werden bei Bedarf bereinigt; der Manifestname bleibt
  autoritativ.

### 4.3 Materialien

1. `bodies[].material` muss exakt (case-insensitiv) auf `materials[].name`
   passen.
2. Fehlt `bodies[].material`:
   - `unmapped_material = "error"` → Import bricht ab.
   - `unmapped_material = "ignore"` → Body wird mit Warnung übersprungen.
   - `unmapped_material = "<Name>"` → dieses Material wird verwendet.
3. `materials[].source` dient dem Bridge-Export: Der Exporter kann den
   Solidcraft-Materialnamen automatisch auf den Zielnamen abbilden.
4. `infer_materials` (Default aus) erkennt nur offensichtliche Metalle
   (Aluminum, Aluminium, Copper, Gold, Silver, Brass, Steel, Iron, Nickel,
   Tin, PEC). Alles andere bleibt ein Fehler.
5. Dielektrika ohne εr/tanδ werden **nie** geraten.

### 4.4 Darstellung

| `representation` | Behandlung |
|---|---|
| `solid` | geschlossenes Volumen; `closed=false` → Fehler oder Warnung |
| `sheet` | null-dicke Fläche; Polygon/Sheet, kein Volumen |
| `auto` | dünnste Bounding-Box-Kante ≤ `sheet_thickness_mm` und flächenartig → Sheet; sonst Solid; Entscheidung wird geloggt |

Dünne Kupferlagen (PCB) sollten explizit `sheet` sein. Ein 0,035-mm-Solid als
Volumen kostet unnötig Zellen.

### 4.5 Ports

- Koordinaten werden mit demselben Transform wie die Geometrie belegt.
- `start`/`stop` müssen nach dem Transform endlich und innerhalb der
  Modell-Bounding-Box (mit Toleranz) liegen; sonst Warnung/Fehler.
- Typ-spezifische Validierung erfolgt über `validate_port()` aus
  `app/models/port_specs.py`.
- `excite`-Regel: genau ein `true`, sonst Fehler bei
  `require_excitation=true`.
- Port-Namen müssen eindeutig sein; bei Kollision wird der neue Port
  umbenannt (`p1_2`) oder der Import bricht ab (Option `rename_ports` in
  einer späteren Version).
- Ports werden als `PortDef` mit `options["solidcraft"] = {...}` für
  Provenienz angelegt; das ändert das Projektformat nicht.

### 4.6 Re-Import

Ein erneuter Import desselben `import_id`:

- `merge`: aktualisiert gleiche Body-Namen, behält Benutzer-Ports.
- `replace_geometry`: entfernt vorher genau die Bodies/Assignments des
  Imports und fügt die neuen hinzu; Benutzer-Ports bleiben.
- `replace_all`: ersetzt Bodies, Materialien und Ports; erfordert
  Bestätigung im Dialog.
- Nicht mehr im Manifest enthaltene Bodies werden bei `replace_geometry`
  entfernt; bei `merge` bleiben sie stehen (Warnung).

---

## 5. Referenzmodelle

### Modell A: 50-Ω-Mikrostreifenleitung (MVP)

| Element | Wert |
|---|---|
| Substrat | 60 × 20 × 1,6 mm, FR4, εr 4,4, tanδ 0,02 |
| Leiterbahn | 40 × 3 mm, Kupfer, `sheet` |
| Ground | 60 × 20 mm, Kupfer, `sheet` |
| Ports | zwei MSL-Ports an x = 0 und x = 40 |
| Frequenz | 1–4 GHz, Ziel 2,4 GHz |
| Erwartung | S21 > −1 dB, S11 < −15 dB bei 2,4 GHz (matched) |

Prüft: Materialmapping, dünne Sheets, MSL-Portachsen, Mehrport-Import,
Frequenz-/Mesh-Übernahme.

### Modell B: WR-62-Horn (3D/Wellenleiter)

| Element | Wert |
|---|---|
| Geometrie | PEC-Horn + WR-62-Rechteckwellenleiter |
| Ports | zwei `rect_waveguide`-Ports, TE10 |
| Frequenz | 8–12 GHz |
| Erwartung | S11-Verlauf vergleichbar mit dem vorhandenen WR-62-Preset; Hauptkeule plausibel |

Prüft: Volumenkörper, gekrümmte/flache Mischgeometrie, Waveguide-Ports,
STEP- oder Snapshot-Import.

### Modell C (optional): Gehäuse + PCB

Mehrere Materialien, dünne Lagen, ein Ausschnitt/Gehäuse. Prüft
`replace_geometry`, Materialvielfalt und Benutzer-Ports, die einen Re-Import
überleben.

### Abnahmekriterien Phase 0

- Manifest valides JSON-Schema; Beispiel valide.
- Modell A aus Solidcraft exportiert und manuell (STEP/STL) importiert:
  - Body-Anzahl und Namen stimmen,
  - Bounding-Box weicht < 0,01 mm ab,
  - Materialien und Ports stimmen,
  - Mesh-Build (setup-only) läuft ohne Preflight-Fehler.
- Entscheidung dokumentiert: MVP mit `stl` oder direkt `snapshot`.
- Port-/Material-Autorenschaft entschieden (Sidecar vs. Namenskonvention).

---

## 6. Geplante Modulstruktur

### Neue Dateien

```
app/freecad_io/solidcraft_import.py     # Manifest lesen, prüfen, Projekt bauen
app/freecad_io/solidcraft_snapshot.py   # Exchange-Snapshot lesen (Phase 1b/2)
app/ui/solidcraft_import_dialog.py      # Vorschau-/Optionsdialog
tools/solidcraft_export.py              # Bridge: Solidcraft -> Handoff-Paket
docs/SOLIDCRAFT_INTEGRATION_PLAN_DE.md  # dieses Dokument
docs/schemas/solidcraft-openems-v1.schema.json
docs/schemas/solidcraft-openems-v1.example.json
```

### Geänderte Dateien

```
app/models/project.py
    + @dataclass SolidcraftSpec
    + Project.solidcraft: SolidcraftSpec
    + GeometryFile.format kennt "solidcraft"
    + Project.from_dict(): _make(SolidcraftSpec, ...)

app/mcp/imports.py
    + _normalize_format(): "solidcraft"/"solidcraft-package"
    + _solidcraft_import(...)
    + import_geometry(): Dispatch

app/mcp/service.py
    + voems_geometry_import: format="solidcraft",
      options {import_mode, replace_ports, unmapped_material, ...}

app/ui/main_window.py
    + File -> Import -> SolidCraft Package...
    + Geometry -> Import -> SolidCraft Package...
    + _on_import_solidcraft()

README.md / docs/ANLEITUNG_DE.md / docs/ANLEITUNG_EN.md
    + Workflow, Manifest, Grenzen
```

### Projekt-Spezifikation

```python
@dataclass
class SolidcraftSpec:
    #: Path of the last imported manifest, relative to the project file.
    source: str = ""
    #: Solidcraft design path and opaque revision, for provenance.
    design: str = ""
    revision: str = ""
    #: One id per bridge export; replace_geometry removes exactly these bodies.
    import_id: str = ""
    #: Snapshot schema of the last import (0 when STL/STEP was used).
    snapshot_schema: int = 0
    #: ISO timestamp of the last successful import.
    last_import: str = ""
    #: Ports created by this package; a re-import replaces exactly these.
    port_names: list[str] = field(default_factory=list)
    #: Import options actually used (merge mode, mappings, limits).
    options: dict[str, Any] = field(default_factory=dict)
```

`Project` erhält:

```python
solidcraft: SolidcraftSpec = field(default_factory=SolidcraftSpec)
```

Die Serialisierung erfolgt wie bei `GerberSpec`/`CstSpec` über `asdict()` und
`Project.from_dict()` mit `_make(SolidcraftSpec, ...)`.

### Öffentliche API des Importers

```python
# app/freecad_io/solidcraft_import.py

SOLIDCRAFT_MANIFEST_NAMES = (
    "solidcraft_openems.json",
    "solidcraft_manifest.json",
)

@dataclass
class SolidcraftImportOptions:
    import_mode: str = "merge"          # merge|replace_geometry|replace_all
    replace_ports: bool = False
    unmapped_material: str = "error"    # error|ignore|<material>
    infer_materials: bool = False
    allow_missing_bodies: bool = False
    require_excitation: bool = True
    max_triangles_per_body: int = 2_000_000
    sheet_thickness_mm: float = 0.1
    copy_geometry_into_project: bool = True
    target_unit: str = "mm"

@dataclass
class SolidcraftInspection:
    source_path: str
    root: str
    manifest_path: str
    format: str
    schema_version: int
    source: dict
    geometry: dict
    bodies: list[dict]
    materials: list[dict]
    ports: list[dict]
    frequency: dict | None
    boundaries: dict | None
    mesh: dict | None
    options: dict
    warnings: list[str]
    errors: list[str]
    ok: bool

@dataclass
class SolidcraftImportResult:
    primitives: list[dict]
    assignments: list[GeomAssignment]
    materials: list[MaterialDef]
    ports: list[PortDef]
    frequency: dict | None
    boundaries: dict | None
    mesh: dict | None
    object_names: list[str]
    warnings: list[str]
    ok: bool

def inspect_solidcraft_package(path: Path | str) -> SolidcraftInspection:
    """Manifest + Geometrie prüfen; keine Projektänderung."""

def import_solidcraft_package(
    project: Project,
    inspection: SolidcraftInspection,
    options: SolidcraftImportOptions | None = None,
) -> SolidcraftImportResult:
    """Auf einer Deep Copy prüfen und ein vollständiges Import-Ergebnis bauen."""

def apply_solidcraft_to_project(
    project: Project,
    result: SolidcraftImportResult,
) -> Project:
    """Ergebnis auf das Projekt anwenden; alles-oder-nichts."""
```

### Snapshot-API (Phase 1b/2)

```python
# app/freecad_io/solidcraft_snapshot.py

@dataclass
class SnapshotBody:
    name: str
    material: str | None
    positions: np.ndarray       # (n, 3) mm
    triangles: np.ndarray       # (m, 3) int
    closed: bool
    face_names: list[str]

@dataclass
class SolidcraftSnapshot:
    schema: int
    unit: str
    parameters: dict[str, float]
    materials: list[dict]
    bodies: list[SnapshotBody]

def load_snapshot(path: Path | str) -> SolidcraftSnapshot: ...
def body_triangles(body: SnapshotBody) -> np.ndarray: ...
def body_material(body: SnapshotBody) -> str | None: ...
```

### Bridge-API

```python
# tools/solidcraft_export.py

def export_handoff(
    design: Path,
    out_dir: Path,
    *,
    mode: str = "stl",                 # stl|snapshot|step
    params: dict[str, float] | None = None,
    material_map: Path | None = None,
    port_specs: Path | None = None,
    solidcraft_cli: Path | None = None,
) -> Path:
    """Schreibt ein vollständiges Handoff-Paket und gibt das Manifest zurück."""
```

Der Bridge ruft `solidcraft-cli` als Subprocess auf; keine Änderung an
Solidcraft-Interna. Beispiele:

```powershell
# Snapshot (ein File, alle Metadaten)
solidcraft-cli export-snapshot part.sc --out handoff/model.json `
  --relative-tolerance 0.0005 --param width=30

# STEP (Rückweg/Fallback)
solidcraft-cli run part.sc --out handoff/model.step --quality fine

# STL pro Body (MVP; ein Aufruf pro Body)
solidcraft-cli exec file.export_stl `
  '{"path":"handoff/stl/Body1.stl","bodies":["Body1"],"quality":"fine"}'
```

---

## 7. Validierung, Grenzen, Sicherheit

### Manifest

- Max. 2 MB Manifest, max. 10.000 Bodies, max. 1.000 Ports.
- Alle Zahlen endlich; keine NaN/Infinity.
- Namen max. 256 Zeichen; Pfade max. 1.024 Zeichen.
- Unbekannte Top-Level-Felder werden abgelehnt (Tippfehler-Schutz).
- `schema_version > 1` wird abgelehnt; ältere Versionen werden gelesen.

### Geometrie

- Pfade relativ zum Manifest; absolute Pfade, `..`, Symlinks und Pfade
  außerhalb des Pakets werden abgelehnt.
- ZIP-Pakete werden sicher entpackt (Pfad-Traversal-Schutz).
- STL/OBJ: maximal `max_triangles_per_body`; Summe über alle Bodies begrenzt.
- Snapshot: maximal 20 Mio. Dreiecke (Solidcraft-Limit); VisualopenEMS
  warnt oberhalb einer eigenen Schwelle.
- STEP: FreeCADCmd muss konfiguriert sein; Tessellierungsfehler brechen ab.

### Import

- Alles-oder-nichts: auf einer Deep Copy bauen, erst nach vollständiger
  Validierung anwenden.
- Keine stillen Materialannahmen.
- Keine stillen Port-Umbenennungen.
- Keine automatische Übernahme von Solidcraft-Farben als EM-Materialien.
- `replace_all` nur nach expliziter Bestätigung im Dialog.

### Sicherheit

- Der Bridge-Prozess bekommt nur den Handoff-Ordner als `--allow-path`.
- VisualopenEMS-MCP bleibt auf seine Projekt-Roots beschränkt.
- Keine AI-/Tool-Automatik im Bridge-Pfad; deterministische Kommandos.
- Solidcraft-Version, Snapshot-Schema und Manifest-Schema werden geprüft.

---

## 7.1 Implementierungsstand (Phase 1)

Umgesetzt:

- `app/freecad_io/solidcraft_import.py`: Manifest-Inspektion, STL-/Snapshot-/
  STEP-Import, Material-/Port-Mapping, Merge/Replace, Re-Import über
  `SolidcraftSpec`. Snapshot-Bodies mit genau einem Box-/Zylinder-/Kugel-Feature
  oder einem einfachen Extrude-Polygon werden als exakte CSX-Primitive
  importiert; `geometry.mode = "primitive"` überträgt die Parameter direkt ohne
  STL. Unterstützt: Box, Zylinder, Kugel, Polygon (AddPolygon/AddLinPoly).
- `app/freecad_io/solidcraft_export.py` und
  `tools/visualopenems_to_solidcraft.py`: Rückweg als parametrisches Manifest
  plus `solidcraft_build.json` mit `parameters.add` und
  (`solid.box`/`solid.cylinder`/`solid.sphere`/Skizze+`solid.extrude`).
  Größenfelder referenzieren die benannten Parameter (`"p0_L"`, `"p0_W"`, …).
- Material-Mapping: `options.material_map` im Manifest, Zuordnungstabelle im
  Importdialog, Persistenz in `SolidcraftSpec.material_map` und global in
  `AppSettings.solidcraft_material_map`.
- Parameter-Sweep: `app/freecad_io/solidcraft_sweep.py` und
  `tools/solidcraft_sweep.py` exportieren pro Parameterpunkt einen Snapshot,
  importieren ihn mit `replace_all`, starten den normalen openEMS-Lauf und
  schreiben `sweep.json`, `sweep.csv`, `sweep.png`, Punktplots, Touchstone-
  Kopien und `sweep_summary.json`. MCP:
  `voems_solidcraft_sweep` (Plan ohne `confirm`, asynchroner Job mit
  `confirm=true`, `setup_only` ohne Solver).
- Ports im Solidcraft-Design: `com.visualopenems.ports` in den
  Design-Metadaten (`tools/solidcraft_ports.py`, Schema
  `docs/schemas/solidcraft-ports-v1.schema.json`) und `PORT_*`-Marker-Bodies.
  `tools/solidcraft_export.py` löst beide über die aktuellen Snapshot-Faces auf.
  Nativer Solidcraft-Plugin-Build unter
  `tools/solidcraft_plugin/visualopenems-ports.zip`.
- `app/models/project.py`: `SolidcraftSpec`, `Project.solidcraft`,
  `GeometryFile.format = "solidcraft"`.
- `app/mcp/imports.py` / `app/mcp/service.py`: `voems_geometry_import` mit
  `format="solidcraft"` und den Manifest-Optionen.
- `app/freecad_io/solidcraft_faces.py`: Snapshot-Flächeninventar
  (Name, Fläche, Mittelpunkt, Normale/Achse, Ausdehnung) und Ableitung von
  Lumped-/MSL-/Hohlleiterports aus einer Fläche sowie Lumped-Ports zwischen
  zwei Flächen.
- `app/ui/solidcraft_import_dialog.py`: Vorschau, Importoptionen und
  Flächen-Port-Assistent; erzeugte Ports werden als `options.extra_ports`
  gespeichert und beim Re-Import über `source_face` wiederhergestellt.
- `app/ui/main_window.py`: **File/Geometry → Import → Solidcraft Package…**.
- `tools/solidcraft_export.py`: Paket aus Solidcraft erzeugen
  (`snapshot`, `step`, `stl`).
- `tests/test_solidcraft_import.py`: Manifest, STL, Snapshot, MCP, Re-Import,
  Pfadschutz, Material-/Excite-Regeln, Projekt-Roundtrip.
- Dokumentation: `docs/SOLIDCRAFT_IMPORT_DE.md`, Help-Tab, README.

Noch nicht umgesetzt (Phase 2/3):

- Live-MCP-Sync mit automatischer CAD-Revisionserkennung.
- `dumps`/`nf2ff` im Manifest (Schema 2).
- Solidcraft-Exporter-Plugin.

## 8. Phasenplan

### Phase 0 – Vertrag (dieses Dokument, 1–2 Tage)

- Schema und Beispiel validieren.
- Modell A manuell aus Solidcraft exportieren und importieren.
- Mapping-/Port-Entscheidungen bestätigen.
- MVP-Geometriemodus festlegen (`stl` vs. `snapshot`).

**Exit:** Schema steht, Modell A ist importierbar, Entscheidungen dokumentiert.

### Phase 1 – Dateibasierter MVP (5–8 Tage)

- `solidcraft_import.py` + `SolidcraftImportDialog`.
- `tools/solidcraft_export.py` für `stl` (Phase 1a), optional `snapshot`
  (Phase 1b).
- MCP-Format `solidcraft` in `voems_geometry_import`.
- Tests + Fixture-Paket + Doku.
- Kein Live-Sync, keine Parameter-Sweeps.

### Phase 2 – MCP-Bridge und Sweeps (5–8 Tage)

- Persistente/headless Solidcraft-MCP-Session.
- Parameter-Sweep über `export-snapshot --param` (umgesetzt).
- Automatisierte Läufe über VisualopenEMS-MCP (umgesetzt).
- Ergebnisordner mit Touchstone/CSV/PNG/Report (umgesetzt).

### Phase 3 – Komfort und tiefe Integration (2–4 Wochen)

- Face-basierter Port-Assistent (umgesetzt: Einzelfläche, Flächenpaar,
  Design-Metadaten, `PORT_*`-Marker und natives Solidcraft-Plugin).
- Live-Sync mit Revisionsprüfung.
- Ergebnis-Feedback in Solidcraft (Report/optionales Panel).
- Optional: Solidcraft-Exporter-Plugin.
- Optional: Optimierungsschleife.

---

## 9. Bewusst nicht in v1

- Kein direkter `.sc`-Parser.
- Keine bidirektionale Feature-Tree-Kopplung.
- Face-Ports nur als Start/Stop-Vorschlag aus Snapshot-Flächen; keine
  Koax-Ableitung aus Zylinderflächen.
- Keine Solidcraft-`attributes` (noch nicht persistent).
- Keine dispersiven/anisotropen Materialien.
- Keine `dumps`/`nf2ff`-Übernahme (additiv in Schema 2).
- Kein Live-Sync; Parameter-Sweeps sind vorhanden.
- Keine automatische Dielektrikum-Erkennung.

---

## 10. Offene Entscheidungen

1. **Erster Workflow:** MSL/PCB (Modell A) oder 3D-Horn (Modell B)?
2. **MVP-Geometrie:** `stl` (schnell, vorhandener Importer) oder direkt
   `snapshot` (bessere Metadaten, neuer Parser)?
3. **Port-/Material-Autorenschaft:** Sidecar-Manifest (empfohlen) oder
   Namenskonvention `PORT_*`?
4. **Sweeps:** sofort in Phase 2 oder erst nach ersten manuellen Läufen?
5. **UX:** nur CLI/MCP oder auch GUI-Importdialog in Phase 1?
6. **Plugin:** Solidcraft-Exporter-Plugin jetzt oder erst nach stabilem
   Handoff-Vertrag?

---

## 11. Nächster konkreter Schritt

1. Dieses Schema und das Beispiel reviewen.
2. Modell A (MSL) in Solidcraft bauen und als `stl`-Paket exportieren.
3. Paket mit dem geplanten Importer (Phase 1) manuell testen.
4. Danach entscheiden, ob `snapshot` direkt in Phase 1b folgt.

Bis dahin bleibt der Vertrag die einzige Verbindlichkeit; es wurde kein
Produktcode geändert.
