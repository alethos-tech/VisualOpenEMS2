# ODB++-Add-on (optionale Layout-Schnittstelle)

**Status:** optionales, nachladbares Modul ab VisualopenEMS 0.24.4. Die
Basis-EXE enthält keinen ODB++-Parser, keinen ODB++-Dialog und keine
ODB++-Menüeinträge. Das Add-on wird aus `plugins/odbpp` neben der EXE geladen;
in einem Quell-Checkout wird direkt der versionierte Ordner `addons/odbpp`
verwendet.

## Funktionsumfang

Das Add-on liest ein ODB++-Produktmodell (Ordner, ZIP- oder tar/tar.gz-Archiv)
nativ in Python (ohne externe ODB++-Bibliothek) und wandelt es – analog zum
Gerber/Excellon- und KiCad-Import – in native openEMS/CSXCAD-Primitive um:

- **Matrix** (`matrix/matrix`): Kupferlagen-Reihenfolge, Polarität (`POSITIVE`/
  `NEGATIVE`), Dielektrikum-/Drill-/Masken-Zeilen und Drill-Spans
  (`START_NAME`/`END_NAME`). Reihenfolge von oben nach unten über `ROW`.
- **Step-Profil** (`steps/<step>/profile`): Surface aus Island und Holes; fehlt
  sie, wird der Board-Umriss mit Warnung aus der Kupfer-Bounding-Box gebildet.
- **Kupfer-Features** (`steps/<step>/layers/<layer>/features`): Pads, Linien,
  Bögen und Surfaces mit Positiv-/Negativ-Malsemantik, Rotation und Spiegelung,
  Standard-Symbole (Rund, Quadrat, Rechteck, gerundet/abgeschrägt, Oval,
  Raute, Achteck, Ellipse, Dreieck, Sechsecke, Donuts, Thermistoren/Thermals,
  Löcher, Butterfly, Cross, Dogbone, D-Pack, Home-Plate-Formen, Moire) sowie
  benutzerdefinierte Symbole (`symbols/<name>/features`, rekursiv).
- **Drill-Layer** (`layers/<drill>/features` + `tools`): `VIA`-, `PLATED`- und
  `NON_PLATED`-Werkzeuge, Fertigbohrdurchmesser (`FINISH_SIZE`, Fallback
  `DRILL_SIZE`), Blind/Buried-Spans aus der Matrix, plattierte Barrel-Zylinder
  und gefräste Slots.
- **Einheiten und Attribute**: `UNITS=MM|INCH` je Datei, `MIL_MICRON` für
  `.board_thickness` und Standard-Symbolparameter, Dateieinheiten für
  Koordinaten, `.layer_dielectric` in Dateieinheiten, Erkennung von
  `STEP-REPEAT` (Warnung; wird nicht expandiert).
- **Netzlisten** (`netlists/refnet/netlist` oder `netlists/cadnet/netlist`)
  sowie `.net_name`-/`.comp_name`-/`.pin_name`-Feature-Attribute für
  automatische Port-Vorschläge.

Das Board wird immer am Ursprung zentriert. ODB++ nutzt mathematische
Koordinaten (Y nach oben), daher ist `flip_y` standardmäßig `False`.

## Erzeugte Primitive

- **Kupfer** (`cu_<layer>`): ein Primitive-Satz pro Kupferlage, mit
  gleichmäßig über die Board-Dicke verteilter z-Höhe. Drei Modi:
  - `sheet`: null Dicke, `AddPolygon`-Folien (Standard, empfohlen),
  - `prism`: extrudierte `AddLinPoly`-Kupfer mit `copper_thickness_mm`,
  - `mesh`: ein STL/Polyhedron-Primitive pro Kupferlage (schneller bei großen
    Flächen mit vielen Aussparungen; schreibt `.npy`/`.stl`-Dateien).

  Damit große Fertigungslayouts bedienbar bleiben, wird eine Kupferlage auch im
  Folien-/Prisma-Modus automatisch als ein Mesh-Primitive mit Warnung im
  Importbericht ausgegeben, wenn einer der beiden Schwellen überschritten ist:
  - die Triangulierungsschätzung für Flächen mit Löchern überschreitet
    `auto_mesh_threshold` (Standard `1500` Dreiecke; `0` deaktiviert), oder
  - die geschätzte Anzahl getrennter AddPolygon-Teile (einfache Inseln plus
    Dreiecke aus Loch-Polygonen) überschreitet `auto_mesh_max_primitives`
    (Standard `128`; `0` deaktiviert).

  Der zweite Auslöser fasst auch Lagen mit Hunderten getrennten Pads/Traces/
  Flächen zu einem Mesh-Primitive zusammen. Der tatsächlich genutzte Modus
  steht pro Lage in der Zusammenfassung (`mode`, `estimated_triangles`,
  `estimated_primitives`).
- **Substrat** (`odbpp_substrate`, Priorität 10): Dielektrikum-Polygon zwischen
  `-board_thickness/2` und `+board_thickness/2` mit konfigurierbarem εr/tanδ.
- **Vias / Barrels** (`via`, `barrel_...`): Kupferzylinder über den
  `START_NAME..END_NAME`-Bereich der Drill-Lage, Radius = Fertigbohrradius +
  `via_plating_radius_mm`.
- **NPTH** (`npth`, Priorität 130): Vacuum-Zylinder über den Drill-Span
  (`include_npth`).
- **Slots** (`slot_...`): Kupfer- oder Vacuum-Polygonprismen für Linien/Bögen
  auf Drill-/Rout-Lagen.

Lötstoppmasken-, Silk-, Paste-, Bestückungs- und Dokumentationslayer werden in
der Stackup-Tabelle der Inspektion angezeigt, aber nicht als EM-Geometrie
importiert.

## Bedienung

### GUI

Nach der Installation ergänzt das Add-on:

- **File → ODB++…** und **Geometry → Import → ODB++…**
- **Geometry → Import → Ports from ODB++…**
- **Help → ODB++ add-on…** (protokolliert Installationsstatus/-pfad und öffnet
  das In-App-Hilfethema **ODB++ Import** mit Installation, Format und Bedienung)

Produktmodell-Ordner oder ZIP/tar-Archiv auswählen. Der Importdialog zeigt
erkanntes Produkt/Step, Stackup und Feature-Anzahlen und erlaubt Einstellungen
zu Stackup-Fallbacks, Kupfer-Modus, Substratname/εr/tanδ, Bohrungen, Genauigkeit
(Arc-Toleranz, Vereinfachung, Min.-Fläche, Umriss-Clipping), Y-Spiegelung,
optionalem Rechteck-Ausschnitt/Kupferlagen-Auswahl (siehe unten) und
automatischen Port-Vorschlägen.

Die Inspektion zeigt einen Wartecursor; der eigentliche Import und das optionale
Ermitteln der Port-Vorschläge laufen danach in Hintergrund-Threads mit modalem
Fortschrittsdialog und Logmeldungen pro Lage, sodass die GUI auch bei großen
ODB++-Dateien bedienbar bleibt. Auch das Öffnen des Mesh-Viewers blockiert den
GUI-Thread nicht mehr während easyMesh läuft: Es nutzt denselben
Hintergrund-Worker wie **Build Mesh**. In der 3D-Design-Ansicht sind
Dreiecks-/Tessellierungskanten der Kupfer-/Mesh-Oberflächen standardmäßig
ausgeblendet; die Checkbox **Mesh edges** (Scene-Panel) bzw. der
Kontextmenü-Eintrag **Mesh edges (triangle lines)** blendet sie wieder ein
(High-Contrast behält seine helle Umrandung). Standard-Rundsymbole werden als
24-Eck statt 96-Eck tesselliert, um Primitivzahl und Importzeit klein zu
halten.

### Ausschnitte und Kupferlagen-Auswahl

Komplette Fertigungslayouts sind für ein sinnvolles FDTD-Modell meist zu groß
und zu detailliert. Der Dialogbereich **Ausschnitt / Kupferlagen** bietet daher:

- **Rechteckiger Ausschnitt:** Checkbox aktivieren und `X min/Y min/X max/Y max`
  in **ODB++-Originalkoordinaten** (mm, Y-up, noch nicht zentriert) eingeben.
  Der Dialog zeigt den erkannten Board-Umriss als Orientierung und trägt ihn
  als Startwert ein. Features außerhalb des Fensters werden über einen schnellen
  Bounding-Box-Test verworfen, bevor ihre Geometrie erzeugt wird; Board-Umriss,
  Kupfer und Slots werden auf das Fenster zugeschnitten, der Ausschnitt wird am
  Ursprung zentriert, und Bohrungen werden nur übernommen, wenn ihr Mittelpunkt
  im Fenster liegt. Ein Ausschnitt ohne Überlappung mit dem Board-Umriss meldet
  einen Fehler.
- **Gruppierter Projektbaum:** importierte Kupfer-Primitive tragen ihren
  ursprünglichen `layer_name` und werden im Panel „Project / Geometry“ nach
  Lagen gruppiert (`Layer: <Name>`, nach z von oben nach unten sortiert),
  zusammen mit Gruppen für Substrat/Dielektrikum, Vias, plattierte Bohrungen
  (Barrels), Slots und NPTH-Bohrungen. Jede Geometrie-Überschrift hat eine
  Checkbox, um die gesamte Lage im Mesh-Viewer und 3D-Design ein-/auszublenden
  (nur Anzeige; ausgeblendete Einträge werden grau). Alle Gruppen starten
  **zugeklappt** mit nativen Qt-Pfeilen; Doppelklick auf die Überschrift oder
  der Kontextmenü-Eintrag **Expand/Collapse '<Gruppe>'** klappt sie ein/aus
  (Zustand bleibt beim Neuaufbau erhalten). `Materials` und `Ports` sind
  eigene aufklappbare Bereiche, nach Materialart bzw. Port-Typ gruppiert; ihre
  Überschriften sind nicht abhakbar.
- **Kupferlagen:** Lagen einzeln abwählen (Standard: alle). Abgewählte Lagen
  werden weder zu Geometrie verarbeitet noch als Primitive angelegt, was
  Laufzeit und Speicher deutlich reduziert. Ausgewählte Lagen behalten ihre
  ursprüngliche z-Position aus dem vollständigen Kupferstapel; das Substrat
  bleibt über die ganze Board-Dicke, Vias/Blind-Buried-Spans folgen weiterhin
  der Matrix.
- **Port-Vorschläge** verwenden denselben Ausschnitt und dieselbe Layer-Auswahl,
  Kandidaten liegen also nur im importierten Ausschnitt bzw. auf den gewählten
  Referenzlagen.

Beide Einstellungen werden im Projekt in `OdbppSpec` gespeichert
(`cutout_bounds_mm`, `selected_copper_layers`) und beim erneuten Import
verwendet. Beispiel: Auf dem großen Sample `designodb_rigidflex` braucht ein
12×12-mm-Ausschnitt mit zwei gewählten Kupferlagen und den zugehörigen
Bohrlagen ~2,5 s und erzeugt ~140 Primitive (Vollboard-Import dauerte Minuten
und erzeugte zehntausende Primitive).

Optionen und Quellpfad werden im Projekt-JSON gespeichert (`odbpp`-Abschnitt,
`OdbppSpec`). Ein erneuter Import ersetzt nur Primitive derselben Quelle,
behält manuelle Material-/Prioritätsänderungen nach Primitive-Namen und
registriert eine `GeometryFile` mit `format="odbpp"`.

### MCP

`voems_geometry_import` akzeptiert `format="odbpp"` (Aliase `"odb++"`, `"odb"`)
und erkennt Ordner/ZIPs mit `matrix/matrix` automatisch (für tar/tar.gz-Archive
`format="odbpp"` explizit angeben). Es gelten die `OdbppSpec`-Optionen des
Projekts, darunter `cutout_bounds_mm`, `selected_copper_layers`, `copper_mode`,
`auto_mesh_threshold` und `auto_mesh_max_primitives`; `dry_run=true` zeigt das
Ergebnis wie gewohnt als Vorschau. Das Add-on muss neben der EXE installiert
sein (bzw. im Quell-Checkout als `addons/odbpp` vorhanden sein).

### Build / Installation

```powershell
# optionales Add-on-ZIP nach dist/ packen
python build_odbpp_addon.py

# Basis-EXE (weiterhin ohne ODB++-Code)
python build_exe.py
```

`dist/VisualopenEMS_ODBPP_v<version>.zip` über **Help → Install ODB++ add-on…**
installieren und neu starten, oder in `<EXE-Ordner>\plugins\odbpp\` entpacken.
Im Quell-Checkout wird `addons/odbpp` direkt geladen.

Zum Entfernen VisualopenEMS schließen und `plugins/odbpp` löschen (bzw. im
Quell-Checkout `addons/odbpp` entfernen). Bestehende Projekte bleiben lesbar;
der gespeicherte `odbpp`-Abschnitt wird ignoriert, solange das Add-on fehlt.
Wie jedes Python-Add-on läuft es im GUI-Prozess mit denselben Benutzerrechten;
die Aufteilung verkleinert die Basis-App, ist aber keine Betriebssystem-Sandbox.

## Dateien

| Datei | Zweck |
|-------|-------|
| `addons/odbpp/addon.json` | Add-on-Manifest (`id=visualopenems.odbpp`, Versionsprüfung) |
| `addons/odbpp/app/odbpp/features.py` | ODB++-Features-/Profil-Parser (L/P/A/T/B/S, Bögen, Attribute) |
| `addons/odbpp/app/odbpp/product.py` | Ordner/ZIP/tar- + gzip-Leser, Matrix, Tools, Attrlist, Netlist |
| `addons/odbpp/app/odbpp/symbols.py` | Standard-Symbol-Renderer |
| `addons/odbpp/app/odbpp/render.py` | Feature-/User-Symbol-Geometrie, Sweeping, Profile |
| `addons/odbpp/app/odbpp/importer.py` | Importoptionen, Inspektion, Primitive, Projekt-Merge |
| `addons/odbpp/app/odbpp/ports.py` | Port-Kandidaten aus Netlist/Pads/Tracks |
| `addons/odbpp/app/odbpp/dialog.py` | Qt-Importdialog |
| `addons/odbpp/app/odbpp/plugin.py` | Menü-/Controller-Anbindung ans Hauptfenster |
| `app/ui/tab_help.py` | Hilfe-Themen der Basis-App, u. a. **ODB++ Import** |
| `app/addons.py` | Generische Add-on-Erkennung/-Aktivierung/-Installation (AI + ODB++) |
| `app/models/project.py` | Im Projekt-JSON gespeicherte `OdbppSpec` |
| `build_odbpp_addon.py` | Packt `addons/odbpp` in das installierbare ZIP |
| `tests/test_odbpp_import.py` | Synthetische MM/INCH/Negativlagen/ZIP/gzip-Fixtures und Tests |

## Grenzen und bekannte Näherungen

- `STEP-REPEAT`-Nutzen in `stephdr` werden nicht expandiert; es gibt eine
  Warnung und nur der primäre Step wird importiert.
- Negativlagen benötigen einen Board-Umriss; sie werden als Umriss minus
  Feature-Bild gebildet. Verschachtelte Positiv-/Negativ-Malreihenfolge wird
  auf Vereinigung der Positiven minus Vereinigung der Negative reduziert (wie
  beim Gerber-Importer).
- Text- und Barcode-Records werden ignoriert (keine EM-Geometrie).
- Standard-Symbole werden mit fester Tessellierung gerendert (Rundsymbole als
  24-Eck statt 96-Eck, um die Primitivzahl klein zu halten); seltene reine
  Stencil-Formen werden zu einem nicht-leeren Umriss ihrer Nenngröße
  angenähert.
- Lötstoppmasken-Öffnungen werden nicht als Dielektrikum-Maskenschicht erzeugt
  (anders als beim optionalen Gerber-Maskenimport).
- Bei mehreren Steps in einem Produktmodell wird der primäre Step (erste
  Matrix-Spalte/vorhandener Step-Ordner) mit Warnung importiert.
- Sehr große Flächen mit tausenden Löchern werden als ein STL/Polyhedron-Mesh
  pro Lage ausgegeben (siehe `auto_mesh_threshold`); die Triangulierung riesiger
  Layouts kann weiterhin einige zehn Sekunden dauern, läuft aber mit
  Fortschrittsmeldungen außerhalb des GUI-Threads.
- Der automatische Mesh-Build im Mesh-Viewer dauert so lange wie easyMesh für
  das importierte Layout benötigt (im Log sichtbar); er läuft im Hintergrund und
  kann nach Geometrieänderungen neu gebaut werden.
- Ausschnittsgrenzen: Bohrungen werden übernommen, wenn ihr Mittelpunkt im
  Ausschnitt liegt; Tracks/Pads, die die Grenze kreuzen, werden zugeschnitten.
  Der Ausschnitt ist ein Rechteck in der ODB++-X/Y-Ebene (kein gedrehtes oder
  polygonales Fenster).
