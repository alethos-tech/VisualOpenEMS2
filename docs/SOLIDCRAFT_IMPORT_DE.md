# Solidcraft → VisualopenEMS

VisualopenEMS liest ein **Solidcraft-Handoff-Paket**: ein Manifest plus
Geometrie. Solidcraft bleibt der CAD-Master; VisualopenEMS übernimmt
Materialrollen, Ports, Frequenz, Ränder und Mesh-Hinweise.

```
solidcraft_handoff/
  solidcraft_openems.json     Manifest
  stl/Body1.stl, ...          geometry.mode = "stl"
  model.json                  geometry.mode = "snapshot"
  model.step                  geometry.mode = "step"
```

## Import in der GUI

**Geometry → Import → Solidcraft Package…** (oder **File → Import**).

Der Dialog zeigt Bodies, Materialien, Ports und Warnungen. Optionen:

| Option | Bedeutung |
|---|---|
| **Merge** | Bodies per Name aktualisieren/hinzufügen; nicht genannte Bodies und Ports bleiben. |
| **Replace geometry** | Nur die Bodies/Ports desselben Pakets ersetzen; Benutzer-Ports bleiben. |
| **Replace all** | Alle Bodies und Ports ersetzen (Bestätigung erforderlich). |
| **Ports dieses Imports ersetzen** | Alte importierte Ports entfernen, auch im Merge-Modus. |
| **Body ohne Material** | `error`, `ignore` oder ein vorhandenes Projektmaterial. |
| **Metallnamen → PEC** | Nur offensichtliche Metallnamen; Dielektrika werden nie geraten. |
| **Max. Dreiecke/Body** | Schutzgrenze gegen zu feine Solidcraft-Meshes. |
| **Sheet-Schwelle** | `representation: auto` behandelt dünnere Bodies als Fläche. |
| **Material-Zuordnung** | Solidcraft-Materialname → VisualopenEMS-Material; wird im Projekt und global gespeichert. |

## Geometriemodi

| Modus | Erzeugung | Hinweis |
|---|---|---|
| `primitive` | CSX-Parameter direkt im Manifest | **keine STL**, exakte Box/Zylinder/Kugel/Polygon; ideal für parametrischen Austausch |
| `snapshot` | `solidcraft-cli export-snapshot` | empfohlen für gemischte Modelle; Single-Primitive-Bodies werden automatisch exakt übernommen |
| `stl` | eine STL pro Body | Fallback für Freiformgeometrie; Materialien/Ports aus dem Manifest |
| `step` | STEP-Export | Fallback; Tessellierung über FreeCADCmd, nur Identitäts-Transform. Solidcrafts STEP-Writer benennt das Produkt oft nach der Datei; der Importer mappt Einzelkörper bzw. gleiche Anzahl in Reihenfolge und warnt. |

## Manifest (Kurzfassung)

```json
{
  "format": "solidcraft-openems-v1",
  "schema_version": 1,
  "source": {
    "design": "part.sc",
    "import_id": "msl-001",
    "solidcraft_version": "0.53.0"
  },
  "units": { "geometry": "mm", "frequency": "Hz" },
  "materials": [
    { "name": "PEC", "source": ["Aluminum"], "kind": "pec" },
    { "name": "FR4", "source": ["FR4"], "kind": "dielectric",
      "epsilon": 4.4, "tand": 0.02 }
  ],
  "geometry": { "mode": "stl" },
  "bodies": [
    { "name": "Trace", "material": "PEC", "representation": "sheet",
      "mesh": "stl/Trace.stl" },
    { "name": "Substrate", "material": "FR4", "representation": "solid",
      "mesh": "stl/Substrate.stl" }
  ],
  "ports": [
    { "name": "p1", "type": "msl",
      "start": [0, -1.5, 1.6], "stop": [10, 1.5, 0],
      "prop_direction": "x", "exc_direction": "z", "excite": true }
  ],
  "frequency": { "start_hz": 1e9, "stop_hz": 4e9 },
  "mesh": { "preset": "high", "min_cellsize_mm": 0.2 },
  "options": { "import_mode": "merge", "unmapped_material": "error" }
}
```

### Reine Parameter (ohne STL)

`geometry.mode = "primitive"` transportiert die CSX-Parameter direkt:

```json
{
  "format": "solidcraft-openems-v1",
  "schema_version": 1,
  "units": { "geometry": "mm", "frequency": "Hz" },
  "materials": [{ "name": "PEC", "kind": "pec" }],
  "geometry": { "mode": "primitive" },
  "bodies": [
    { "name": "Plate", "material": "PEC",
      "primitive": { "kind": "box",
                     "start": [0, 0, 0], "stop": [10, 5, 2] } },
    { "name": "Pin", "material": "PEC",
      "primitive": { "kind": "cylinder",
                     "start": [5, 2.5, 0], "stop": [5, 2.5, 8],
                     "radius": 0.5 } },
    { "name": "Ball", "material": "PEC",
      "primitive": { "kind": "sphere",
                     "center": [8, 2.5, 5], "radius": 1.5 } }
  ]
}
```

Unterstützt: `box` (`start`/`stop`), `cylinder` (`start`/`stop`/`radius`),
`sphere` (`center`/`radius`) und `polygon` (`axis`, `coord`, `points`,
`length`). Ein Polygon mit `length = 0` ist eine null-dicke Fläche
(`AddPolygon`), mit `length > 0` ein extrudierter Prismenzug (`AddLinPoly`);
Löcher werden nicht unterstützt.

Bei `geometry.mode = "snapshot"` erkennt der Importer Bodies, die aus **genau
einem** Solidcraft-Box-/Zylinder-/Kugel-Feature oder einem einfachen
Extrude-Feature mit geraden, geschlossenen Außenkanten bestehen, und legt sie
exakt an (ohne STL); alles andere bleibt Mesh. Mit
`options.use_primitives = false` lässt sich das abschalten.

Vollständiges Schema:
[`docs/schemas/solidcraft-openems-v1.schema.json`](schemas/solidcraft-openems-v1.schema.json),
Beispiele:
[`solidcraft-openems-v1.example.json`](schemas/solidcraft-openems-v1.example.json)
und
[`solidcraft-openems-v1.primitives.example.json`](schemas/solidcraft-openems-v1.primitives.example.json).

## Paket erzeugen

### Snapshot (empfohlen)

```powershell
python tools/solidcraft_export.py --design part.sc --out handoff `
  --mode snapshot --param width=30 `
  --materials-json em_materials.json --ports-json ports.json
```

`em_materials.json` und `ports.json` sind Listen im Manifest-Format. Ohne
`--materials-json` wird ein PEC-Default verwendet; ohne `--ports-json` werden
keine Ports angelegt.

### STEP

```powershell
python tools/solidcraft_export.py --design part.sc --out handoff --mode step
```

### STL pro Body

```powershell
python tools/solidcraft_export.py --design part.sc --out handoff --mode stl `
  --bodies Body1,Body2 --materials-json em_materials.json --ports-json ports.json
```

## Rückweg: VisualopenEMS → Solidcraft

**File → Export Solidcraft Package…** (oder
`tools/visualopenems_to_solidcraft.py`) schreibt:

- `solidcraft_openems.json` mit `geometry.mode = "primitive"` und den
  CSX-Parametern,
- `solidcraft_build.json` mit `parameters.add` für benannte Maße sowie
  `solid.box`, `solid.cylinder`, `solid.sphere` oder Skizze + `solid.extrude`.
  Die Größenfelder referenzieren die Parameter (`"p0_L"`, `"p0_W"`, …),
  sodass sie in Solidcraft editierbar bleiben.

```powershell
python tools/visualopenems_to_solidcraft.py `
  --project work/demo/demo.fcsim.json --out work/demo/solidcraft_export
solidcraft-cli run work/demo/solidcraft_export/solidcraft_build.json `
  --save work/demo/solidcraft_export/demo.sc
```

**Box, Zylinder, Kugel und extrudierte Polygone** werden parametrisch
exportiert. Null-dicke Polygon-Sheets stehen im Manifest, aber noch nicht im
`solidcraft_build.json` (Solidcraft-Surface-Befehl fehlt); RotPoly,
Wire/Curve und STL-Bodies werden mit Warnung ausgelassen. Für diese ist
**File → Export STEP** der richtige Weg (Geometrie, aber nicht parametrisch).

## Parameter-Sweep

Die Sweep-Bridge variiert benannte Solidcraft-Parameter und führt pro Punkt
einen eigenen openEMS-Lauf aus. Basis ist ein **Snapshot-Paket** (kein
`primitive`/`stl`/`step`-Paket).

```powershell
# 1. Planen (kein Solver)
python tools/solidcraft_sweep.py `
  --package work/demo/handoff --out work/demo/sweep `
  --project work/demo/demo.fcsim.json `
  --param p0_L=10:20:2 --param p0_W=5

# 2. Import/Skripte prüfen, ohne Solver
python tools/solidcraft_sweep.py ... --setup-only

# 3. Laufen lassen (interaktiv bestätigen)
python tools/solidcraft_sweep.py ... --run

# 4. Automatisierung / Wiederaufnahme
python tools/solidcraft_sweep.py ... --run --yes --resume
```

Punkte lassen sich auch als JSON oder CSV übergeben:

```json
[
  {"p0_L": 10, "p0_W": 5},
  {"values": {"p0_L": 12, "p0_W": 5}, "label": "breit"}
]
```

```csv
p0_L,p0_W,label
10,5,schmal
12,5,breit
```

Für jeden Punkt wird `export-snapshot --param NAME=VALUE` ausgeführt, das
Ergebnis mit `replace_all` importiert und in
`sweep/point-NNN/point_project.json` gespeichert. Das Basisprojekt und das
Solidcraft-Design bleiben unverändert.

Ergebnisse im `--out`-Ordner:

| Datei | Inhalt |
|---|---|
| `sweep.json` | Punkte, Werte, Status, S-Parameter-/NF2FF-Pfade |
| `sweep.csv` | eine Zeile pro Punkt mit Parametern und S-Parameter-Kennzahlen |
| `sweep.png` | Kennzahl über dem ersten Parameter (bei zwei variierten Parametern als Streudiagramm) |
| `sweep_summary.json` | Metriken, Artefakte, Warnungen |
| `sweep_report.txt` | lesbare Übersicht |
| `plots/point-NNN.png` | S-Parameter des jeweiligen Punkts |
| `touchstone/point-NNN.sNp` | kopiertes Touchstone des Punkts, falls vorhanden |

**Sicherheit:** Ohne `--run` wird kein Solver gestartet; ohne `--yes` fragt
die CLI interaktiv nach. Im MCP-Tool liefert `confirm=false` nur die
Punkteliste, `confirm=true` startet den asynchronen Job.
`--setup-only` exportiert und importiert alle Punkte, führt aber keinen
Solver aus.

**Grenzen:** Ein Punkt ist ein Lauf mit dem im Manifest angeregten Port; eine
vollständige Mehrport-S-Matrix pro Punkt ist noch nicht automatisiert.
Parameterwerte gelten in der Zeichnungseinheit von Solidcraft (Standard mm);
das Design muss die Parameter bereits enthalten. `--collect-nf2ff` aktiviert
NF2FF, `--collect-fields` behält die Dumps aus dem Manifest.

## Materialien

Solidcraft-Materialien sind mechanisch (Dichte, E-Modul); EM braucht εr, μr,
κ und tanδ. Deshalb:

- `materials[].source` mappt Solidcraft-Namen (case-insensitiv) auf
  VisualopenEMS-Materialien.
- `bodies[].material` referenziert `materials[].name`.
- `options.material_map` (`{"Aluminum": "PEC"}`) überschreibt die
  Quell-Zuordnung aus `materials[].source`; Namen werden case-insensitiv
  verglichen.
- Der Importdialog zeigt eine Zuordnungstabelle und schlägt das
  Manifest-Mapping als Vorauswahl vor. Die Zuordnung wird in
  `SolidcraftSpec.material_map` am Projekt und in den Einstellungen
  (`solidcraft_material_map`) global gespeichert.
- `kind`: `pec`, `dielectric`, `conducting_sheet`, `ignore`.
- Ein Dielektrikum ohne εr/tanδ ist ein Fehler, keine stille Annahme.
- `conducting_sheet` wird in VisualopenEMS aktuell mit Dicke 0 gebaut;
  `thickness_mm` ist nur Dokumentation.

## Ports

Unterstützt: `lumped`, `msl`, `rect_waveguide`, `circ_waveguide`, `coaxial`,
`stripline`, `cpw`, `curve`.

- `start`/`stop` in mm, nach dem optionalen Transform.
- Genau ein Port mit `excite: true`, außer
  `options.require_excitation` ist `false`.
- Ports werden über `validate_port()` geprüft.
- `source_face`/`source_body` halten die Herkunft eines Ports.
- `options.extra_ports` transportiert Ports, die im Importdialog aus
  Snapshot-Flächen erzeugt wurden.

### Face-basierte Ports (Snapshot)

Der Tab **Ports** listet alle Snapshot-Flächen mit Body, Name, Fläche,
Mittelpunkt und Normale/Achse. Aus der Auswahl werden Ports abgeleitet:

- **Eine Fläche, Lumped:** Linie über die längste Flächenausdehnung.
- **Eine Fläche, MSL:** Flächennormale = Ausbreitungsrichtung, die kleinere
  In-Plane-Ausdehnung = Substratrichtung (`exc_direction`).
- **Eine Fläche, Rechteck-Hohlleiter:** Bounding-Box als Start/Stop,
  `wg_a`/`wg_b` aus den Querachsen, `direction` = Normale.
- **Eine Fläche, Rund-Hohlleiter:** nur bei kreisförmiger Fläche; Radius aus
  der Fläche, `wg_mode = TE11`.
- **Zwei Flächen, Lumped:** Start/Stop sind die beiden Mittelpunkte, z. B.
  Massefläche ↔ Leiterfläche. Die Richtung wird aus dem Verbindungsvektor
  abgeleitet.

Erzeugte Ports stehen unter **Erzeugte Flächen-Ports**, lassen sich entfernen
und werden als `options.extra_ports` im Projekt gespeichert. Beim Re-Import
werden sie über `source_face` wiederhergestellt. Start/Stop, Typ und
Widerstand bleiben im normalen Port-Dialog editierbar; die Fläche liefert nur
den Vorschlag.

Grenzen: MSL und Hohlleiter brauchen eine achsenparallele ebene Fläche;
Zylinderflächen werden nicht automatisch zu Koaxports, und eine einzelne
Fläche definiert keinen zweiten Leiter.

### Ports direkt im Solidcraft-Design

Es gibt zwei Wege, Ports schon im `.sc`-File zu hinterlegen. Beide werden von
`tools/solidcraft_export.py` automatisch gelesen und in normale
Manifest-Ports übersetzt.

#### 1. Design-Metadaten (empfohlen)

Der Block `com.visualopenems.ports` liegt in den Design-Metadaten und
referenziert stabile Face-Namen:

```json
{
  "format": "visualopenems-ports-v1",
  "units": "mm",
  "ports": [
    {
      "name": "p1",
      "type": "lumped",
      "faces": [
        {"body": "Plate", "name": "F1:+z"},
        {"body": "Plate", "name": "F1:-z"}
      ],
      "resistance": 50.0,
      "excite": true
    }
  ]
}
```

Start/Stop werden beim Export aus den aktuellen Faces abgeleitet. Ändern sich
Parameter oder verschieben sich Faces, wandern die Ports mit. Explizite
`start`/`stop`, `wg_a`, `wg_b`, `wg_radius`, `prop_direction`,
`exc_direction` und `sparam_ref_*` überschreiben die Ableitung.

Setzen per CLI:

```powershell
python tools/solidcraft_ports.py --design part.sc list-faces --body Plate
python tools/solidcraft_ports.py --design part.sc add `
  --name p1 --type lumped `
  --face "Plate|F1:+z" --face "Plate|F1:-z" `
  --resistance 50 --excite --apply
python tools/solidcraft_ports.py --design part.sc list
python tools/solidcraft_ports.py --design part.sc remove --name p1 --apply
```

Ohne `--apply` wird nur der neue Metadatenblock angezeigt. Das Schema steht in
[`docs/schemas/solidcraft-ports-v1.schema.json`](schemas/solidcraft-ports-v1.schema.json).

#### 2. `PORT_*`-Marker

Ein Body, dessen Name mit `PORT_` beginnt, wird als Port-Marker behandelt und
**nicht** als EM-Geometrie importiert:

- `PORT_p1` oder `PORT_p1_lumped`
- `PORT_p2_msl`
- `PORT_p3_rect` / `PORT_p3_rect_waveguide`
- `PORT_p4_circ` / `PORT_p4_circ_waveguide`
- Suffix `_ex` oder `_excite` setzt `excite=true`, z. B.
  `PORT_p1_lumped_ex`.

Bei einem **soliden** Marker liefert die Bounding-Box Start/Stop:
`lumped` nimmt die längste Achse als Richtung, `rect_waveguide` die kürzeste
als Normale, `msl` die längste als Ausbreitung und die kürzeste als
Substratrichtung. Bei einem **Surface-/Sheet-Marker** wird die größte ebene
Fläche verwendet.

Marker-Ports haben standardmäßig `excite=false`; `_ex`/`_excite` im Namen
setzt die Anregung, alternativ über die Design-Metadaten oder das Manifest.

#### Plugin / Reihenfolge

Der native SolidCraft-Plugin-Build liegt unter
`tools/solidcraft_plugin/visualopenems-ports.zip` (Quelle und Tests daneben).
Installation: **Preferences → Plugins → Install plugin…**. Danach Fläche(n)
im Modell auswählen und **VisualopenEMS Ports → set-port** ausführen.

`tools/solidcraft_export.py` liest beide Quellen nur im Modus `snapshot`.
`--no-design-ports` schaltet sie ab; `--ports-json` hat Vorrang. Bei gleichem
Namen gewinnt die explizite Design-Metadaten-Definition vor einem
`PORT_*`-Marker; doppelte Namen werden mit einer Warnung nur einmal übernommen.

## MCP

```json
{
  "tool": "voems_geometry_import",
  "arguments": {
    "source_path": "C:/work/handoff",
    "format": "solidcraft",
    "options": {
      "import_mode": "replace_geometry",
      "unmapped_material": "error"
    }
  }
}
```

Das Format wird bei einem Ordner/ZIP mit `solidcraft_openems.json` auch
automatisch erkannt.

## Grenzen (Schema 1)

- Kein direkter `.sc`-Parser.
- Design-Ports (Metadaten und `PORT_*`-Marker) brauchen `mode=snapshot`; STL/
  STEP können sie nicht geometrisch auflösen.
- Face-Ports nur aus Snapshot-Flächen; keine automatische Koax-Ableitung aus
  Zylinderflächen und keine Solidcraft-`attributes`.
- Keine dispersiven/anisotropen Materialien.
- Keine `dumps`/`nf2ff`-Übernahme (Schema 2).
- Kein Live-Sync und keine automatische Parameter-Sweep-Kopplung; der
  Snapshot-/STL-Import ist bewusst dateibasiert.
- STEP unterstützt nur den Identitäts-Transform; für Rotation/Flip STL oder
  Snapshot verwenden.

## Referenz

Die Planung, Mapping-Regeln und Modulstruktur stehen in
[`SOLIDCRAFT_INTEGRATION_PLAN_DE.md`](SOLIDCRAFT_INTEGRATION_PLAN_DE.md).
