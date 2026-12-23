# Anleitung: Antenne in FreeCAD zeichnen und mit der GUI simulieren

> English version: **[ANLEITUNG_EN.md](ANLEITUNG_EN.md)**

**Projekt:** VisualopenEMS  
**Ziel:** 3D-Antenne in FreeCAD modellieren, als STEP importieren, mit openEMS simulieren und S-Params auswerten  
**Sprache der GUI:** Englisch (Anleitung: Deutsch)

---

## 1. Überblick

| Schritt | Werkzeug | Ergebnis |
|--------|----------|----------|
| Antenne zeichnen | FreeCAD | FCStd / STEP |
| Export | FreeCAD → Export STEP | `.step` |
| Import | GUI **Import Geometry…** oder **FreeCAD…** | Triangle-Meshes + stl-Primitives |
| Anbindung | **Geometry → Add → Port…**, **Geometry → Add → Assignment…** | 50 Ω Port, Material |
| Simulation | **Build Mesh** → **Run Simulation** | S-Params, Field |
| Auswertung | **S-Params Viewer**; **Antenna**-Tab | S11/S21, Smith, Marker; Muster (Gain/Direktivität) |

**Wichtig:** openEMS liest BREP-STEP nicht direkt. Die GUI tesselliert CAD automatisch zu Dreiecks-Meshes (`CSX.AddMesh`).

**Kompakte Schritt-für-Schritt-Anleitung (FreeCAD → Geometry → Ports → Import → Simulation):**
**[docs/FREECAD_WORKFLOW_DE.md](FREECAD_WORKFLOW_DE.md)** — mit Checkliste und Fehler-Tabelle.
Details nur zur Port-Markierung: **[docs/FREECAD_PORTS_DE.md](FREECAD_PORTS_DE.md)**.

---

## 2. FreeCAD: Antenne zeichnen

Empfehlung: **Ein Solide = ein Objekt**, mit klarer Bezeichnung (geht später als Name ins Projekt).

### 2.1 Einheiten

- FreeCAD: **View → Units** → **mm**
- Objekte in mm zeichnen (GUI-Default `drawing_unit=mm`)

### 2.2 Konkretes Beispiel: Patch-Antenne 2,45 GHz (FR4, εr≈4,4, h=1,6 mm)

![Querschnitt der Zielgeometrie](images/geometry_section.png)

**Querschnitt der Zielgeometrie.** So muss die Skizze aussehen: Patch auf 1,6 mm FR4 über dem durchgehenden Ground, der Port als rote Linie in der Mitte. Das gezeigte Gitter ist schon auf die dünne Schicht verfeinert — im Mesh Viewer, nicht in FreeCAD.

Orientierung: **Z = Höhe**, Patch in XY-Ebene.

| Bauteil | Maße (mm) | FreeCAD-Tipp |
|---------|-----------|--------------|
| Substrat | 60 × 60 × 1,6 | Box, Position z = 0…1,6 |
| Ground (GND) | 60 × 60 × 1 | Box, z = −1…0 |
| Patch | ~36 × 28 × 1 | Box auf Substrat, z = 1,6…2,6 |
| Feed-Stelle | 5–7 mm vom Patchrand | spätere Port-Definition |

**Namen im Modell** (Object Tree): `gnd`, `substrate`, `patch`.

**Port (lumped):**  
Lumped-Port an einer Kante des Patches: start/stop am Patch, 50 Ω, Richtung `x` oder `y` (später in der GUI).

**Ports schon in FreeCAD markieren (empfohlen):**  
Punkte `PORT_in1_start` / `PORT_in1_stop` anlegen → Import fügt den Port automatisch hinzu.  
Schritt-für-Schritt: **[docs/FREECAD_PORTS_DE.md](FREECAD_PORTS_DE.md)**

### 2.3 Draht-/Yagi-Struktur (alternativ)

- **Preset: Yagi Antenna…** in der GUI (referenced, 2,45 GHz) oder FreeCAD-Zylinder/Part-Tools
- Koordinaten-System Yagi: **X = Elemente, Y = Boom, Z = oben**
- Treiber-Dipol mit Lücke → dort Port
- Geometrie des Presets: Reflektor 0,500 λ bei y = −0,25 λ, Treiber 0,425 λ
  (2 mm Lücke), Directoren 0,4085/0,3800/0,3515 λ bei y = 0,20/0,39/0,58 λ
- Validierter Lauf (openEMS 0.37, Endkriterium −30 dB): **S11 −14,8 dB**,
  **Dmax 8,47 dBi** bei θ = 90°, φ ≈ 100° (+Y, vorwärts), **η ≈ 67 %**

### 2.4 FreeCAD-Export

1. **File → Export…**
2. Typ: **STEP** (`*.step` / `*.stp`) — empfohlen
3. Speichern unter z. B.  
   `C:\Users\istra\Documents\claude_ps\VisualOpenEMS\work\freecad_export\antenne.step`
4. Optional zusätzlich: **FCStd** speichern oder **STL** exportieren

---

## 3. GUI starten

![Hauptfenster beim Start](images/main_window.png)

**Hauptfenster beim Start.** Tabs Geometry / Mesh Viewer / S-Params / Antenna / Field Viewer, links der Projektbaum, in der Mitte die Import- und Materialbereiche, unten Log und Mesh-Report.

Jeder Viewer-Kopf zeigt **Project: &lt;Name&gt;**; auch die Pop-out-Titel von
Mesh Viewer, 3D Design, S-Params, Antenna und Field Viewer enthalten den
aktuellen Projektnamen. Er folgt New / Open / Save As automatisch.


```text
C:\Users\istra\Documents\claude_ps\VisualOpenEMS
python app\main.py
```

**Windows-Schnellstart:** `VisualOpenEMS.bat` im Projektordner doppelklicken.
Die BAT sucht ein `pythonw.exe` mit PySide6 (lokale `.venv`, die WinPython-
Installation dieses Projekts oder `PATH`) und startet die GUI ohne
Konsolenfenster. Mit `VISUALOPENEMS_PYTHON=C:\pfad\pythonw.exe` lässt sich der
Interpreter überschreiben.

**Menüleiste:** `File` (New/Open/Save, Import Geometry, mit Add-on **ODB++…**, Open Work Folder, Exit),
`Project` (Presets), `Geometry` (Box/Cylinder/Port/Dump, Ports / Dumps… = **Strg+Umschalt+D**, Edit/Duplicate/Delete Selected = **Strg+D**/**Entf**, Fit NF2FF — das Gleiche per Rechtsklick auf einen Tree-Eintrag),
`Mesh` (`Build CSX + Mesh + Validate` = **Strg+M**), `Simulation` (`Run Simulation` = **Ctrl+R**, Script,
S-Params Viewer, Antenna Pattern Viewer / Pop-out Antenna Graph),
`View` (Tabs, Log Panel = **Ctrl+L**, Project / Geometry Panel = **Ctrl+B**),
`Settings` (General Settings…, Simulation engine…, Viewer settings → Field Viewer / 3D Design / 3D Antenna Pattern / Mesh-Viewer, MCP),
`Help` (Help = **F1**, **Install ODB++ add-on…** sowie mit Add-on **ODB++ add-on…**,
**Documentation & tutorials…** lädt die separaten Doku-/Tutorial-ZIPs
SHA-256-geprüft neben die EXE, ANLEITUNG, README, About).

Das **Projekt-/Geometrie-Panel** links (Tree) lässt sich per **Rechtsklick** auf
die leere Fläche darunter oder über `View` → **Project / Geometry Panel**
(**Ctrl+B**) aus- und wieder einblenden (Zustand wird gespeichert).

**Gruppierter Projektbaum.** Der Baum gruppiert Primitive statt einer flachen
Liste: PCB-Importe (ODB++, Gerber/KiCad) erscheinen nach Kupferlage von oben
nach unten (`Layer: <Name>`), danach `Substrate / Dielectric`, `Vias`,
`Plated Holes (Barrels)`, `Slots`, `NPTH Holes` und weitere Geometriearten;
allgemeine Projekte werden nach Primitive-Art gruppiert. `Materials` und
`Ports` sind eigene aufklappbare Bereiche und nach Materialart (`PEC /
Conductors`, `Dielectrics`, `Conducting Sheets`, `Lumped RLC`, `Ignored`)
bzw. Port-Typ (`Lumped Ports`, `MSL / Microstrip Ports`, …) unterteilt.
Alle Gruppen starten **zugeklappt** und tragen native Qt-Pfeile; Doppelklick
auf die Überschrift oder der Rechtsklick-Eintrag **Expand/Collapse
'<Gruppe>'** klappt sie ein/aus (der Zustand bleibt beim Neuaufbau erhalten).
Jede Geometrie-Gruppe hat eine Checkbox, die alle Objekte der Lage/Gruppe im
Mesh-Viewer und 3D-Design ein-/ausblendet (nur Anzeige, Simulation
unverändert; ausgeblendete Einträge werden grau). `Materials`-/`Ports`-
Überschriften sind nicht abhakbar; Auswahl, Bearbeiten und Hervorheben
einzelner Einträge bleiben wie gewohnt. Rechtsklick auf eine Gruppe bietet
Expand/Collapse sowie **Show/Hide selected objects**; Gruppen-Überschriften
können nicht gelöscht werden und heben kein Einzelobjekt hervor.

Das **Log-Panel** (unterhalb der Tabs, ein-/ausblendbar mit **Ctrl+L**) hat drei
Tabs: **Log** (openEMS-/App-Log), **Mesh Report** (der Mesh-Check-Report,
einzige Quelle nach Build) und **Mesh Viewer Scene Info** (Szene-Infos des
Mesh-Viewers). In der Knopfzeile filtern die Checkboxen **Errors**, **Warnings**,
**Status** und **Simulation** die Ansicht: Fehler, Warnungen,
Status-/Ergebnismeldungen und die normale openEMS-Ausgabe (Timestep-Fortschritt,
Setup-Dumps). Alle Zeilen bleiben im Hintergrund erhalten, der Zähler zeigt
`sichtbar / gesamt`, und die Auswahl wird gespeichert. Die Checkboxen
**Auto-scroll**, **Timestamps** und **Word wrap** schalten das Mitlaufen ans
Ende, Zeitstempel `[HH:MM:SS.mmm]` vor neuen Zeilen und den Zeilenumbruch an der
Panelbreite; Timestamps und Word wrap werden gespeichert. **Clear** leert den
Puffer, **Save log…** speichert die sichtbaren Zeilen, **Save full log…** im
Rechtsklickmenü alle Zeilen. **Rechtsklick im gesamten Log-Bereich** (Text,
Tab-Leiste, Knopfzeile, Zeilenzähler oder der Trenner darüber) öffnet die
Log-Optionen: Log-Panel und Projekt-/Geometrie-Panel ein-/ausblenden, Log-Tab
wählen, Word wrap, Auto-scroll, Log-Filter, Save log…, Save full log…, Pop out
log…. Im Text stehen darüber zusätzlich Copy / Select All. Das gleiche Menü
liegt auf der Statuszeile ganz unten.
New Project, Projekt öffnen und Geometrie-Importe setzen die Statuszeile
zurück: alte Fortschrittsbalken, Laufzeit/ETA und Meldungen verschwinden.

**Settings → General Settings…** (einmalig; der frühere Menüpunkt hieß nur
*Settings…*):

| Feld | Wert |
|------|------|
| FreeCADCmd | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCADCmd.exe` |
| FreeCAD GUI | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCAD.exe` |
| Simulation Python | `c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe` |
| openEMS root | `c:\openEMS` |
| Work dir | `C:\Users\istra\Documents\claude_ps\VisualOpenEMS\work` |
| Scratch dir | leer = `%LOCALAPPDATA%\VisualOpenEMS\scratch` (Mesh-Preview-PNG, AppCSXCAD-View-XML, Vorgabe für gespeicherte Logs; bleibt aus dem Work dir heraus) |

**MCP (KI-Steuerung, standardmäßig aus).** Der Settings-Dialog enthält die
Gruppe *MCP (AI control)*:

- *Enable MCP server and GUI control* ist der Master-Schalter und **standardmäßig
  aus**. Erst dann darf `python -m app.mcp` starten und ein lokaler MCP-Client
  Projekte lesen/schreiben; Solver-Läufe verlangen weiterhin `confirm=true`.
- *Allow MCP clients to control this running window (live bridge)* erlaubt
  zusätzlich die Steuerung dieses Fensters. Die Bridge lauscht nur auf
  `127.0.0.1` und nutzt ein Zufallstoken; ohne Master-Schalter bleibt sie aus.
- Ist die Bridge aktiv, erscheint unten rechts ein rotes **MCP ACTIVE**-Badge,
  zusätzlich `[MCP ACTIVE]` im Fenstertitel und *MCP: ACTIVE* im
  Settings-Menü. Ist nur der Master-Schalter an, zeigt das Badge orange
  **MCP ENABLED (no GUI bridge)**. Ein Klick auf den Menüeintrag öffnet den
  Dialog zum Abschalten.
- Änderungen greifen sofort beim Speichern. `tools\visualopenems_mcp.bat`
  startet ohne `--force` nicht, solange MCP ausgeschaltet ist; `--force` ist
  nur für Entwicklung und die mitgelieferten Tutorials gedacht.

> **Linux:** Die Pfade oben sind Windows-Beispiele. Unter Linux liegen die
> Programme z. B. in `.venv/bin/python`, `/usr/bin/FreeCADCmd` und
> `~/opt/openEMS-0.37`; die vollständige Installation (venv, PEP 668,
> openEMS 0.37, easyMesh) steht in **[LINUX.md](LINUX.md)**.

### 3.1 openEMS 0.0.36 und 0.37 (Side-by-Side)

VisualopenEMS nutzt zwei openEMS-Umgebungen:

| Zweck | openEMS / CSXCAD | Python | Ort |
|---|---|---|---|
| GUI-Bundle, CSX-Aufbau, Vorschau | 0.0.36 / 0.6.3 | 3.11.5 (gebündelt) | in der EXE / im Quellbaum |
| FDTD-Simulation, S-Parameter, NF2FF | **0.37.0 / 0.7.0** | 3.13 (`venv313`) | `C:\openEMS-0.37` |

Die GUI und der CSX-Aufbau bleiben auf 0.0.36, weil die EXE mit Python 3.11
gebaut ist. Das erzeugte `project_run.py` läuft dagegen mit dem **externen
Simulation-Python** und kann daher 0.37 nutzen.

**Einrichten:** openEMS 0.37.0 und CSXCAD 0.7.0 in ein eigenes
Python-3.13-venv installieren (Windows-Wheels: cp313), dann
**Settings → General Settings… → Paths**:

| Feld | Wert |
|---|---|
| openEMS root | `C:\openEMS-0.37` |
| Simulation Python | `C:\openEMS-0.37\venv313\Scripts\python.exe` |

Mit **Check simulation environment…** im selben Dialog prüfst du vor dem ersten
Lauf die tatsächlichen Python-/openEMS-/CSXCAD-Versionen und Modulpfade.
Der GUI-Bundle bleibt unverändert. Zum Zurückschalten die beiden Pfade wieder
auf `C:\openEMS` und den WinPython-3.11-Interpreter setzen.

**Was sich ändert:** 0.37 berechnet den CFL-Zeitschritt selbst (die GUI
erzwingt ihn nur bei < 0.37); Frequenzdumps liegen als komplexes
`FieldData/FD/f0` statt `f0_real`/`f0_imag` vor (der Field Viewer liest beides);
die MPI-Engine wurde in 0.37 entfernt. Validierung: Patch-Antenne 2,45 GHz
191,7 s statt 317,5 s (1,66×), S-Parameter konsistent; MSL-Zweitor und NF2FF
auf 0.37 geprüft.

Ausführliche Schritt-für-Schritt-Installation inklusive exakter Befehle,
DLL-Setup (`sitecustomize.py`), Verifikation, Testlauf, Fehlerbehebung und
Checkliste: [OPENEMS_037.md](OPENEMS_037.md).

---

## 4. Modell in die GUI bringen

### Variante A — Import (Standard)

1. **Import Geometry…**
2. Datei wählen: `.step` / `.stp` / `.fcstd` / `.stl` / `.obj` / `openems_export.json`
   (auch ein Ordner mit Objekt-STLs, z. B. `stl/`, ist möglich)
3. FreeCADCmd tesselliert STEP/FCStd → `.npy`-Meshes; STL/Manifest werden direkt
   geladen — **ein Primitiv pro FreeCAD-Objekt**, Objektnamen bleiben erhalten
4. Objekte erscheinen als **stl-Primitives** (Default Material: copper / PEC)
5. Log prüfen: Mesh-Pfade, ggf. WARNINGS

### Variante B — FreeCAD-Tools in der GUI

![FreeCAD-Tools](images/dialog_freecad_tools.png)

**FreeCAD-Tools.** Pfade zu FreeCADCmd und zur FreeCAD-GUI (Beispiel), Work-Verzeichnis, Deflection und Importformat. **Launch FreeCAD** öffnet FreeCAD mit diesem Arbeitsordner, **Export CAD…** schreibt STEP/STL ins Projekt.

1. **FreeCAD…**
2. **Launch FreeCAD** (öffnet FreeCAD, cwd = Work-Dir) — zeichnen/ändern, STEP exportieren
3. **Export CAD…**
   - Quelle: `.fcstd` (bevorzugt — Objektnamen bleiben erhalten) oder `.step`
   - **Import as:** `STEP` (tesselliert die App später) oder
     `STL (one mesh per FreeCAD object)` (nutzt `openems_export.json`, kein FreeCAD zur Sim-Zeit nötig)
   - Deflection: 0,1 mm (Standard)
   - Häkchen **Import meshes into project after export**
4. OK → Export → Auto-Import ins Projekt

Headless (ohne GUI):

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_stl_import_example.py
```

### Variante C — Preset (nur zum Testen der Simulation)

![Nach dem Laden des Presets](images/main_window_gps_preset.png)

**Nach dem Laden des Presets.** Projektbaum mit Ground, Substrat und Patch, Materialien, Port und NF2FF-Box; im Geometrie-Text stehen die Kennwerte des Presets und der Hinweis, wie man den AR-Dip über eine Frequenzliste sichtbar macht.


1. **Preset: Patch Antenna…**, **Preset: Yagi Antenna…** oder **Preset: PCB Filter…**
2. **PCB Filter** = 2-Port-Mikrostreifen-Notchfilter auf FR4 (Stopband bei 2,45 GHz):
   zwei Lumped-Ports, damit misst das Beispiel beide S-Matrix-Spalten.
   Die Geometrie kommt aus **FreeCAD** (FCStd → STL, 35 µm Kupfer); `--analytic`
   nutzt alternativ die analytischen Box-Primitives zum Vergleich

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_filter_example.py
```

Ergebnis (`work\pcb_filter\simulation\`): FreeCAD-Lauf **−29,99 dB bei 2,450 GHz**
Zielwert, Durchlass −0,72 dB bei 0,3 GHz; analytischer Lauf −28,96 dB bei 2,429 GHz
(0,9 % Unterschied = echte 35 µm Kupferschicht vs. null dicke Leiterbahn im Tutorial).

Hinweise:

- **Achsenparallele** FreeCAD-Körper werden als openEMS-**Box** angelegt (exakte
  Metallkanten auf den Gitterlinien), alles andere bleibt STL-`PolyhedronReader`.
  In-Memory-`Polyhedron`-Primitive simuliert openEMS **nicht** (Warnung
  *Unused primitive*).
- `[WARNING] grading_jump: Axis z 9.14` ist normal: die 35 µm Kupfer erzwingen
  0,035-mm-Zellen neben den 0,32-mm-Substratzellen — nur eine Warnung, Exit-Code 0.
- `Max. number of timesteps was reached` ist hier erwartet; das Stopband ist stabil
  (0,019 dB Änderung von 50 000 auf 150 000 Schritte, `work\pcb_filter_conv`).

#### PCB-Bandpass 5,6 GHz (fünf Stubs, Teflon)

**Preset: PCB Bandpass (5.6 GHz)…** lädt einen 5-poligen Chebyshev-Bandpass
(0,1 dB Welligkeit) auf **PTFE/Teflon** (0,254 mm, εr = 2,1, tanδ = 0,0002,
35 µm Kupfer). Fünf **offene λ/2-Stubs** hängen an einer 50-Ω-Leitung, dazwischen
liegen vier **λ/4-Verbindungsleitungen** als Impedanz-Inverter — ohne Vias, also
einseitig planar.

| Element | Z (Ω) | Breite (mm) | Länge (mm) |
|---|---|---|---|
| Stub 1 / 5 (außen) | 50,8 | 0,80 | 18,37 |
| Stub 2 / 4 | 15,0 | 3,74 | 18,69 |
| Stub 3 (Mitte) | 68,0 | 0,50 | 22,91 |
| Linie 1 / 4 | 43,9 | 1,01 | 11,78 |
| Linie 2 / 3 | 61,0 | 0,60 | 8,04 |

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_bandpass_example.py
```

Ergebnis (`work\pcb_bandpass\sparams\`): **|S11| < −10 dB von 4,90 bis
6,45 GHz**, Durchlass **−0,1 … −0,3 dB**, Sperrdämpfung **−42 dB bei 4,0 GHz**
und **−38 dB bei 7,2 GHz** (2 FDTD-Läufe, je eine S-Matrix-Spalte, danach
zusammengeführt; Laufzeit ≈ 80 s pro Port auf 8 Kernen).

Hinweise:

- Das Gitter nutzt `min_cellsize = 0,15 mm` (schmalster Stub 0,50 mm) und
  `min_cellsize_z = 0,085 mm` (drei Zellen im 0,254-mm-Substrat).
- `smooth_metal_edge = False` und `handle_closely_placed_edges = False`:
  easyMesh erzeugte sonst zwischen 0,41 mm und 0,50 mm breiten Leiterkanten eine
  4-µm-Zelle, die den CFL-Zeitschritt um Faktor 8 verkleinert (Simulation lief
  nicht aus).
- Die Sperrdämpfung ist bei Stub-Bandpässen prinzipbedingt nur im Bereich um f0
  gut; bei 2·f0 entsteht ein weiterer Durchlass (Spurious-Passband).

#### PCB-Hairpin-Bandpass 2,4 GHz (fünf gefaltete Resonatoren, RT/duroid)

**Preset: PCB Hairpin Bandpass (2.4 GHz)…** lädt einen 5-poligen
Chebyshev-Bandpass (0,1 dB Welligkeit, 10 % Bandbreite → 2,28–2,52 GHz) auf
**RT/duroid 6010LM** (1,27 mm, εr = 10,2, tanδ = 0,0023, 35 µm Kupfer). Fünf
**gefaltete λ/2-Resonatoren** (Hairpins) sind über ihre Armlänge gekoppelt;
**getappte 50-Ω-Zuleitungen** enden bei 65 % der Armlänge auf den äußeren
Armen. Die Faltungen wechseln zwischen unten und oben, damit die einander
zugewandten Arme benachbarter Resonatoren passende Ströme führen. Ohne Vias,
Leiterbild 34,0 × 13,5 mm.

| Größe | Wert |
|---|---|
| Mittenfrequenz f0 / Bandbreite | 2,40 GHz / 10 % (simuliert 10,6 %) |
| λg im ungeradzahligen Modus | 51,23 mm (εeff = 5,946) |
| Streifenbreite (alle Arme) | 1,186 mm (50 Ω) |
| Armlänge | 13,468 mm (Skalierung 1,14) |
| Innenabstand der U-Arme | 0,80 mm |
| Faltung außen / elektrisch | 3,172 / 1,986 mm |
| Koppelspalte innen s1…s4 | 0,694 / 0,876 / 0,876 / 0,694 mm (Skalierung 0,50) |
| Synthese-Referenz s0…s5 | 0,316 / 1,387 / 1,753 / 1,753 / 1,387 / 0,316 mm |
| Feed-Tap | 65 % der Armlänge (8,754 mm vom Faltungsende) |
| J-Inverter (normiert) | 0,370 / 0,125 / 0,096 / 0,096 / 0,125 / 0,370 |
| Z0e / Z0o | 75,4/38,3 · 57,1/44,5 · 55,2/45,7 Ω |

Synthese: Die beiden Arme eines Hairpins tragen Gegenströme, der Resonator
schwingt also im **ungeradzahligen Modus** des Arm-Paares. Die Armlänge folgt
deshalb εeff,odd = 5,946 (nicht dem Einzelleiter-εeff — damit wären die Arme
~15 % zu kurz). Die inneren Spalte liefert das Hammerstad-Jensen-Modell
(even/odd) über die J-Inverter der Chebyshev-Prototypparameter. Die
seitlich über die volle Armlänge gekoppelten Endleitungen des ersten Entwurfs
paßten nicht zur Resonatorkette; der Preset verwendet deshalb getappte
Zuleitungen. Der FDTD-Abgleich ergab zwei Korrekturen: Die Arme werden um
Faktor 1,14 verlängert (Tap-Last verschiebt die Resonanz nach oben) und die
inneren Spalte auf 0,50 skaliert (das Modell überschätzte die Kopplung auf
diesem hoch-ε Substrat).

```powershell
c:\Python\WPy64-31150\python-3.11.5.amd64\python.exe examples\run_pcb_hairpin_example.py
```

Simuliert ist der **komplette 5-Pol-Filter** mit dem getappten Preset:
**S21 = −0,63 dB**, **S11 = −27,9 dB**, **S22 = −29,3 dB** und
**S12 = −0,66 dB** bei **2,400 GHz**; −3-dB-Band **2,218–2,471 GHz**
(10,6 %), Passivität (Zeilensumme) ≤ 0,995. Als Gegenprobe resonierte der
**Einzelresonator** (Arm 11,814 mm, seitliche Kopplung 0,316 mm) bei
**2,365 GHz** mit **S21 = −0,16 dB** und **S11 = −47,6 dB** (Qe ≈ 12,5,
Synthese 13,1).

Hinweise:

- **Simulationsdauer:** Die DFT-Auflösung ist 1/T_sim. Für 240 MHz Durchlass
  mit ~50 MHz Modenabstand braucht es T_sim ≳ 60 ns (≳ 1,2 Mio. Schritte).
  Wegen tanδ = 0,0023 (Q0 ≈ 435) klingt das Sperrband sehr langsam ab. Das
  Preset stoppt deshalb bei `end_criteria = 1e-4` (−40 dB) und
  `max_timesteps = 600_000`.
- **Validierungsstand:** Einzelresonator und Einzelkopplung sind im FDTD
  verifiziert. Kurze Läufe (< 200 k Schritte) lösen den Modenabstand des
  Filters nicht auf und zeigen dann keinen sauberen Durchlass — für die volle
  5-Pol-Kurve den Lauf wie oben verlängern.
- Gitter: `min_cellsize = min(s)/3 = 0,105 mm`, die 1,387-mm-Spalte liegt in
  vier Zellen, Streifenkanten auf Gitterlinien (`edges2grid = "xy"`).

---

## 5. Projekt konfigurieren

Das **Geometry**-Menü ist nach Aufgaben gruppiert: **Add ▸** legt Objekte an
(Box, Cylinder, Cylindrical Shell, Sphere, Spherical Shell, Polygon, Wire,
Curve, Lumped Element, dann Material, Assignment, Port, Field Dump),
**Import ▸** liest CAD/PCB-Daten ein (Gerber,
KiCad, CST, Solidcraft, mit optionalem Add-on ODB++ sowie Port-Vorschläge
aus KiCad/Gerber/ODB++), **NF2FF ▸** enthält die Far-Field-Box. Darunter
stehen nur noch *Edit/Duplicate/Delete Selected*, *Variables…* und
*Ports / Dumps…* (Ctrl+Shift+D) — dieselben Befehle wie im Rechtsklick-Menü des
Projektbaums.

**Große PCB-Layouts:** Gerber-/KiCad-Importer filtern Kupferflächen mit
Löchern über vorbereitete GEOS-Prädikate deutlich schneller; ODB++
Standard-Rundsymbole werden als 24-Eck statt 96-Eck tesselliert und komplexe
bzw. stark fragmentierte Kupferlagen automatisch als ein Mesh-Primitive
ausgegeben (siehe §5.13).

**Hohlkörper.** *Cylindrical Shell…* und *Spherical Shell…* erzeugen offene
Röhren bzw. Kugelschalen (`AddCylindricalShell` / `AddSphericalShell`).
`Radius` ist der **Innenradius**, `Wall thickness` die nach außen wachsende
Wandstärke. Beide Primitive gibt es in openEMS 0.0.36 und 0.37; sie werden im
Viewer, im Mesh und beim STEP-Export als echte Hohlkörper behandelt.

### 5.0 Simulations-Parameter (eigenes Fenster)

![Simulation Parameters](images/dialog_sim_params.png)

**Simulation Parameters.** Zwei Tabs; oben die berechneten Werte (f_max, λ, Zellgrößen, Luftrand), darunter Endkriterium, Timesteps, Threads und Randbedingungen.


**Menü → Simulation → Simulation Parameters…** (oder **Strg+Umschalt+P**) öffnet
ein eigenes, verschiebbares Fenster mit **allen** Simulationsparametern —
zwei Tabs:

| Tab | Inhalt |
|-----|--------|
| **Simulation-Parameter** | Computed (read-only), Excitation & convergence (End criteria, NrTS), Boundary conditions ×6 + PML, **All sides equal** (PEC/PMC/MUR/PML + Apply to all six), Air margin, Mesh-Overrides, Patch-Geometrie |
| **NF2FF-Parameter** | Enable far-field (NF2FF), **Evaluation frequencies** (Mode: *Auto (S11 minimum)* / *N points (mesh range)* / *Frequency list*), θ/φ-Steps, Fit/Edit NF2FF-Box |

**Pre-run checks (Vor dem Start).** Die Option *Pre-run checks* im Tab
Simulation-Parameter steuert, was vor jedem Run passiert: *Ask before
starting* (Dialog), *Abort on problems* (Lauf ablehnen), *Warn in log and
continue* (nur protokollieren) oder *Ignore*. Geprüft werden zu wenige
Timesteps, weniger als drei Exzitationsperioden, eine NF2FF-Box im reaktiven
Nahfeld und ein NF2FF-Zentrum außerhalb der Boxenmitte. Der Dialog bietet
*Continue anyway*, *Apply fixes and continue* (setzt NrTS auf den
Empfehlungswert und zentriert die NF2FF-Box) und *Abort*. Eine zu geringe
NF2FF-Distanz erfordert einen größeren Luftrand oder den Antenna-Modus mit
anschließendem Build Mesh; sie wird gemeldet, nicht still geändert.

**Evaluation frequencies** (NF2FF-Tab) legen fest, an wie vielen Frequenzen
das Fernfeld nachgerechnet wird:

| Mode | Wirkung |
|------|---------|
| **Auto (S11 minimum)** | eine Frequenz am S11-Tal (bzw. Ziel-Frequenz) |
| **N points (mesh range)** | N Punkte gleichmäßig über den Mesh-Frequenzbereich (start/stop vom Mesh-Tab) — z. B. 11 Punkte von 2,0…2,8 GHz → Kurve *Gain vs Frequency* im Antenna-Tab |
| **Frequency list** | explizite Liste, jeder Eintrag mit Einheit **Hz / kHz / MHz / GHz** ( nackte Zahl = Hz), z. B. `2.4 GHz, 2.45 GHz, 2500 MHz` |

**Band grid (Fast/Very fast).** Bei mehr als 8 Auswertungsfrequenzen rechnet
die Fernfeld-Integration standardmäßig auf einem **91×181**-Gitter statt
181×361 (**Fast**). Am 41-Frequenz-Horn war das **2,2× schneller**; Dmax
änderte sich um < 0,01 dB, Prad um < 0,1 %. **Very fast (46×91)** ist
**3,3× schneller**, aber Prad ca. **1 %** niedriger; **Off** behält die
gewünschte 1°-Auflösung. Einzel-Frequenz-Läufe bleiben immer auf dem
gewünschten Gitter. Ein vorhandenes `nf2ff/nf2ff_result.h5` wird nur
wiederverwendet, wenn Frequenzen, Winkel, Box, Zentrum und die
Nahfelddateien unverändert sind (`nf2ff_result.meta.json`); das macht ein
erneutes Postprocessing ohne Neuberechnung möglich.

| Knopf | Wirkung |
|-------|---------|
| **Apply** | Schreibt die Werte ins Projekt, spiegelt sie in das (versteckte) Sim-Params-Panel (Speichern/Build nutzen es) und aktualisiert `work/<Projekt>/project_run.py`, falls es schon existiert (ein offenes Script-Editor-Fenster lädt die Datei neu, solange dort keine ungesicherten Änderungen sind) |
| **Close** | Verwirft nicht angewandte Änderungen |

Das Fenster ist **modeless** — ein zweiter Menüklick bringt dasselbe Fenster
nach vorn und synchronisiert es mit dem aktuellen Projekt. Änderungen wirken
erst nach **Apply**; danach **Build Mesh**, damit das Netz sie übernimmt.

**Menü → Mesh → Mesh Parameters…** (oder **Strg+Umschalt+M**) öffnet ein
eigenes, verschiebbares Fenster mit **allen** Mesh-Parametern (preset,
Zeicheneinheit, f0/fc, start/stop, Air margin). **Apply** schreibt sie ins
Projekt und spiegelt sie in die Mesh-Form, **Close** verwirft nicht
angewandte Änderungen. Das Fenster ist ebenfalls **modeless**.

### 5.1 Mesh / Frequenzen

![Mesh-Parameter](images/dialog_mesh_params.png)

**Mesh-Parameter.** Preset, Frequenzbereich (f0/fc), Anregung und die Overrides für die Zellgrößen an einer Stelle; **Apply** schreibt sie ins Projekt.

Mesh-Parameter (siehe §5.0):

| Parameter | Patch 2,45 GHz | Yagi 2,45 GHz |
|-----------|----------------|---------------|
| start_frequency | 2.2e9 | 2.2e9 |
| stop_frequency | 2.7e9 | 2.7e9 |
| target_frequency | 2.45e9 | 2.45e9 |
| drawing_unit | mm | mm |
| max_timesteps | 150000+ | 200000 (Preset, Endkriterium -30 dB) |

**Koordinaten-Ausrichtung (Standard: an).** In *Mesh Parameters* steht
„Align coordinates (float32 grid)". Damit liegen **alle** Geometriekoordinaten
auf demselben float32-Raster, auf dem CSXCAD Boxen/Ports/Dumps speichert — auch
die Dreiecksnetze aus STEP/STL/FCStd. Ein Vertex und eine Boxfläche, die gleich
sein sollen, sind dann bit-identisch (kein zweiter Gitterpunkt, keine
Sliver-Zelle, die den Zeitschritt kollabieren lässt). Ausschalten stellt das
alte Verhalten wieder her (Dreiecksnetze werden dezimal auf 0,1 µm gerundet);
das ist nur für A/B-Vergleiche sinnvoll. Bereits gespeicherte `.npy`-Netze
behalten ihre alte Rundung, bis sie neu importiert werden.

**Massive Metallwände (Option, Standard: aus).** Die Checkbox „Skip solid
metal wall gaps" verhindert, dass easyMesh die Dicke *eines* massiven
Metallkörpers (z. B. einer 2-mm-Hohlleiterwand) als kleinen Spalt auffüllt.
easyMesh behandelt 1,5–3 mm Metallabstand zwischen benachbarten Kanten als
Spalt; liegt am selben Koordinatenwert zusätzlich ein Hohlleiter-Port-Rand,
kann eine Wand fein und die gegenüberliegende grob werden. Mit der Option
werden Flächen desselben Metall-Primitivs übersprungen und die Metall-Boxkante
gegenüber einem gleichliegenden Port-Rand bevorzugt — beide Wände erhalten
dann dieselbe normale Zellgröße. Ohne die Option bleibt das bisherige Netz.

**Zuordnung zu feiner Zellen (P2, Standard: an).** Die Checkbox „Attribute fine
cells to their source" schreibt an jede vom Mesh-Bericht beanstandete Zelle die
Geometrie, die sie erzwingt (z. B. `box:feed + manual`) — sichtbar in den Marken
des Mesh-Viewers und im Bericht unter „Fine-cell sources". Zellen ohne
Autoren-Quelle stammen aus easyMesh selbst (Kreis-/Bogenerkennung, Grading,
PML-Übergang).

**Kritische Zellen im Mesh-Viewer (Standard: aus).** Rechtsklick →
„Mark critical cells (N)" blendet die Zellen ein, die Laufzeit kosten: die
kleinsten Zellen jeder Achse (sie setzen den Zeitschritt), Zellen unter der
geforderten Mindestgröße und — nach einem Lauf — die Zelle, die der Solver als
kleinsten Zeitschritt meldet. Sie erscheinen als gestrichelte Umrisse in den
Schnitten (das Netz bleibt sichtbar) und als Bänder in den *Cell sizes*-Plots;
zusammenhängende Zellen werden zu einer Region zusammengefasst. Grading-Sprünge
und zu große Zellen stehen weiterhin nur im Mesh-Bericht. Die Marken werden
immer berechnet, aber erst auf Wunsch gezeichnet; die Zahl im Menüeintrag sagt
vorher, ob es etwas zu sehen gibt.

**Zellen reparieren (opt-in, Vorschau zuerst).** Rechtsklick auf eine Marke →
„Critical cells (N open)" bietet: *Repair this x/y/z region…* (Vorschau mit
entfernten Linien, neuer kleinster Zelle und dt vorher/nachher; OK speichert die
Regel im Projekt), *Remove the offending line…* (eine Auto-Linie löschen),
*Snap onto the neighbour line…* (nur bei Duplikat-Slivers), *Accept region (do
not repair)* (grau, zählt nicht mehr als offener Befund) und *Explain…* (Ursache,
Quelle, Laufzeit-Strafe). Repariert wird nur, was nicht durch autorisierte
Koordinaten geschützt ist; eine Zelle mit zwei Geometrie-Flächen bleibt und wird
als `geometry` berichtet. Die Reparatur läuft als letzter Schritt der
Mesherzeugung — Vorschau und generiertes Solver-Skript erzeugen dasselbe Gitter.

**Mindestzellgröße erzwingen (V2, Standard: aus).** In *Mesh Parameters* macht
„Enforce min cell size (repair)" aus „Min cell size" eine harte Untergrenze
(„Min cell size (Z)" überschreibt die Schichtdicke): Zellen darunter werden in
den kleineren Nachbarn verschmolzen, das Grading wird neu verteilt; echte Spalte
(beide Flächen aus der Geometrie) bleiben und stehen als „not reached" im
Bericht. Der Schalter ist opt-in, damit bestehende Presets unverändert
reproduzierbar bleiben; easyMesh bekommt die Untergrenze dabei nicht mehr zu
sehen (sonst verfeinert es die lateralen Achsen gegen die Reparatur).

Beides liegt auch im **Mesh-Menü** unter *Critical cells (N open)*: Overlay-
Schalter, Repair/Remove/Snap/Accept/Explain für den schlimmsten offenen Befund
und der Enforce-Schalter. Die Aktionen sind dort nur aktiv, wo sie auch im
Rechtsklick-Menü aktiv wären.

Ausführliche Beschreibung: **F1 → „Mesh Repair"** (auch Help-Knopf im
Reparatur-Dialog und Help → „Mesh repair (critical cells)…").

### 5.1.1 PEC-Innenräume vergrößern (optional)

**Mesh → Coarsen PEC interiors…** entfernt Gitterlinien, die **strikt im
Inneren eines massiven PEC-Kastens** liegen. Im FDTD ist PEC eine Randbedingung:
Das Feld dringt nicht ein, Zellen im Metall kosten nur Laufzeit. Der Lauf
erfolgt app-seitig **nach** easyMesh, zeigt vorher eine Vorschau und speichert
`mesh_repairs`-Regeln mit `kind = "pec_interior"`; das Solver-Skript baut
dasselbe Gitter.

**Wann ein Kasten geeignet ist:** Das Gitter ist pro Achse global – eine Linie
bei `y = c` wird an jedem x/z verwendet. Deshalb wird eine Linie nur entfernt,
wenn der PEC-Kasten in den **anderen beiden Achsen das volle Simulationsgebiet**
abdeckt. Dann ist die gesamte Querschnittsfläche an dieser Linie Metall.

- Hohlleiterwand (x/z voll, 2 mm in y) → y-Intervall geeignet.
- Gehäuseboden (x/y voll, 2 mm in z) → z-Intervall geeignet.
- PEC-Block mitten im Luftraum → **nicht** geeignet; eine globale Linie dort
  würde auch die Luft daneben vergröbern. Der Dialog listet ihn unter
  „Not eligible“.
- Ein Kasten, der die Achse selbst voll ausfüllt, hat keine Dicke zu vergröbern.

**Bedienung:** erst **Build Mesh** (Strg+M), dann **Mesh → Coarsen PEC
interiors…**, Vorschau prüfen, Floor wählen (Standard = *Max cell size*;
höher = weniger Zellen, maximal bis zur harten Zellgrenze aus *Max cell size*
und λ/10), **Apply repair**. **Mesh → Clear PEC interior rules** entfernt die
Regeln; ein erneutes **Build Mesh** stellt das feine Gitter wieder her. Ein
kleinerer Floor braucht ebenfalls Clear + Build, weil der Lauf nur entfernt und
innerhalb des PEC keine Linien zurückfügt.

**Beispiel WR-62-Hohlleiter** (10 GHz, Max cell 1 mm):

| | vorher | nachher (Floor 1 mm) |
|---|---|---|
| y-Linien | 36; linke Wand 8 × 0,25 mm, rechte Wand 2 × 1 mm | 30; beide Wände 2 × 1 mm |
| z-Linien | 34; beide Wände 4 × 0,5 mm | 30; beide Wände 2 × 1 mm |
| Zellen | 175 560 | 127 832 |
| dt(CFL) | 0,5633 ps | 0,7182 ps |
| Laufzeit-Schätzung | – | ~1,75× kürzer |

Die x-Intervalle der Wände sind **nicht** geeignet (sie decken die y/z-
Querschnittsfläche nicht voll ab); x bleibt bei 153 Linien. Ist
„Skip solid metal wall gaps“ bereits aktiv, liefert easyMesh die 2 × 1 mm
y-Wände schon selbst; der PEC-Lauf vergröbert dann nur noch z.

**Nicht geeignet / Grenzen:** Nur achsparallele Boxen (Phase 1); Zylinder,
Polygone und STL-Körper werden übersprungen. Zellen im PEC bleiben durch die
harte Maximalzelle begrenzt – eine 2-mm-Wand mit Max cell 1 mm behält zwei
Zellen. Für eine einzige 2-mm-Zelle *Max cell size* in den Mesh Parameters auf
≥ 2 mm setzen und den Lauf wiederholen. Ports, Dumps, NF2FF-Ränder und manuelle
Linien sind geschützt und bleiben stehen; die PEC-Oberflächen selbst werden
nie verschoben. Der Lauf ändert nur die Laufzeit, nicht die Physik – danach
Mesh-Bericht und dt prüfen und die Simulation neu starten.

Ausführliche Beschreibung: **F1 → „PEC Interiors"** (auch Help → „PEC
interiors…").

### 5.1.2 Wellenleiter-Portkästen nicht als Spalt verfeinern (optional)

**Mesh Parameters → „Skip waveguide port box gaps"** (Standard: aus)
verhindert, dass easyMesh die **Dicke eines Wellenleiter-Portkastens** (z. B.
eines 2 mm dicken `RectWGPort`) wie einen Metallspalt mit `min_cellsize`
auffüllt. Nur die Portebenen müssen auf Gitterlinien liegen; die 2-mm-Dicke
ist keine physikalische Spalte.

**Was ohne den Schalter passiert (WR-62):** `mesh_small_gaps()` füllt den
Portkasten `x = -50 … -48` mit 7 Zellen à 0,2857 mm. `SmoothMeshLines` glättet
von diesem feinen Band nach außen; auf der PML-/Air-Seite (0,9115-mm-Zellen)
entsteht die sichtbare Staffelung `-50,332, -50,756, -51,297, -51,986,
-52,865 …` (0,33–0,91 mm). Auf der Hohlleiterseite verdeckt der 1,0-mm-
Max-Cell-Cap den Effekt, daher wirkt das Netz links/rechts asymmetrisch.

**Beispiel WR-62** (Min cell 0,25 mm, Max cell 1,0 mm):

| | aus | an |
|---|---|---|
| x-Minzelle | 0,332 mm | 0,600 mm |
| x-Linien | 153 | 151 |
| Zellen | 175 560 | 173 250 |
| dt(CFL) | 0,5633 ps | 0,6216 ps (+10,3 %) |

Mit bereits vergröberten Wänden (**„Skip solid metal wall gaps"** an):
dt 0,7182 → **0,8528 ps** (+18,7 %). Die Genauigkeit bleibt gleich: 1,0 mm ist
bei 10 GHz bereits ca. λg/95; die 0,286-mm-Verfeinerung im Feed ist reine
Überauflösung. Die Portebenen `-50` und `-48` bleiben auf dem Gitter, der
Port-Validator meldet keine Verschiebung.

**Was genau übersprungen wird:** nur Gaps, bei denen **alle** Kanten an beiden
Koordinaten Wellenleiter-Ports sind (`openEMS.ports.WaveguidePort`, also
`RectWGPort`/`CircWGPort`). Eine gleichliegende Metallkante deaktiviert den
Skip. Lumped- und MSL-Ports bleiben unangetastet, weil dort ein echter
Feed-Spalt vorliegen kann. Der z-Zweig von `mesh_small_gaps()` prüft dasselbe.

**Upstream-Hinweis für easyMesh:** In `easyMesh/meshingUtils.py` in
`mesh_small_gaps()` den Key `skip_waveguide_port_gaps` aus
`global_mesh_setup` lesen und **vor** dem Spaltfüllen (x/y und z) prüfen, ob
alle Kanten an beiden Gap-Koordinaten
`isinstance(..., openEMS.ports.WaveguidePort)` sind; dann `continue`, ohne
`mesh_data` zu verändern. Die normalen Port-Anker
(`add_ports_to_mesh_data` / `port_anchor_lines`) bleiben erhalten. Im
VisualOpenEMS-Submodul liegen genau diese Helfer
(`_is_waveguide_port`, `_is_waveguide_port_pair`); die Änderung ist additiv und
standardmäßig aus, kann also ohne Verhaltensänderung upstream übernommen
werden.

Ausführliche Beschreibung: **F1 → „Waveguide Port Gaps"** (auch Help →
„Waveguide port gaps…").

### 5.2 Material / Assignment

![Material](images/dialog_material.png)

**Material.** Art (dielectric / pec), εr, κ und tan δ — für FR4: εr 4,4, tan δ 0,02; Kupfer als pec.

1. **Geometry → Add → Material…** — z. B. `substrate` (εr=4,4, tanδ=0,02), `copper`
2. **Geometry → Add → Assignment…**
   - Object: `substrate` (oder Substrat-Name aus Import)
   - Role: `dielectric` / `pec` / `conductor` …
   - Material wählen
3. Assignment synchronisiert stl-Primitives (pec → copper, dielectric → substrate …)

### 5.3 Port

![Port](images/dialog_port.png)

**Port.** lumped, 50 Ω, Anregungsrichtung, Mesh dirs und Start/Stop in mm. Beispiel: der Probe-Port des GPS-Presets — 1 mm × 1 mm von der Ground-Ebene (z = 0) bis zur Patch-Oberkante (z = 1,6 mm).

1. **Geometry → Add → Port…**
2. Typ: **lumped** (Patch) — Resistanz **50**
3. start / stop: Kante des Patches (mm), z. B.  
   `start=[-1.0, 0.0, 0.0]`, `stop=[1.0, 0.0, 1.6]`
4. **Excitation direction:** `z` (Masse → Patch-Oberkante). Start und Stop
   müssen auf dieser Achse verschieden sein. Die Breite in x/y
   (`Width (lumped)`) gibt nur die Sheet-Breite, keine Portlänge.
5. `excite_port = true` (Port 1)
6. Geometrie prüfen: Viewer / Mesh-Preview

> Ein Lumped-Port mit Breite in x, aber ohne Länge in z ist **ungültig**.
> Der Dialog meldet das jetzt mit Portname und Achse, statt openEMS'
> rohe `start and stop may not be identical in excitation direction`-Exception
> zu zeigen.

**S-param-Bezug.** Jeder Port hat im Dialog das Feld **S-param reference**:

- **Auto** (Standard) — openEMS' eigener Bezug: Bei `lumped` und `curve` ist
  das die Port-Resistanz; bei `msl`, `coaxial`, `stripline` und `cpw` die aus
  der Geometrie extrahierte Leitungsimpedanz, bei Wellenleiterports die
  analytische Wellenimpedanz (`CalcPort` ohne `ref_impedance`).
- **Port resistance** — erzwingt R bzw. `Feed_R` als Bezug.
- **Fixed value** — normiert auf den eingetragenen Wert, z. B. 50 Ω.

Intern rufen **Port resistance** und **Fixed value**
`CalcPort(ref_impedance=...)` auf; **Auto** lässt das Argument weg, damit
openEMS seine eigene `Z_ref` behält. Der Touchstone-Header (`z0`) und
`sparams.json` übernehmen den Bezug des angeregten Ports. Wenn mehrere Ports
unterschiedliche Bezüge haben, für eine gemeinsame Touchstone-Datei auf allen
Ports **Fixed value** wählen.

**MSL-Ports (Mikrostreifenleitung).** Typ `msl` statt `lumped` wählen. Die
**Linienrichtung** läuft entlang der Leiterbahn, die **Substratrichtung**
geht durch das Substrat (normalerweise `z`). Ein MSL-Port ist eine Meßebene
und kein Abschluss: Er schließt die Leitung mit seiner Resistanz ab
(`Feed_R`, normalerweise 50 Ω). Die S-Parameter werden standardmäßig auf die
von openEMS extrahierte Leitungsimpedanz bezogen, nicht auf `Feed_R` — das
entspricht dem openEMS-`CalcPort`-Standard. Über **S-param reference** lässt
sich pro Port stattdessen *Port resistance* (`Feed_R`) oder ein fester Wert
(z. B. 50 Ω) wählen. Ohne diesen Abschluss endet die Leitung offen im
Freiraum; fast die gesamte Welle wird reflektiert, und S11/S21 werden
unphysikalisch (S11 ≈ 0 dB).

![Coaxial port](images/dialog_port_coax.png)

**Koaxialports (openEMS 0.37).** Typ `coaxial` wählen; die
**Ausbreitungsrichtung** läuft entlang des Kabels. Die drei Radien sind
`r_i` (Innenleiter), `r_o` (Außenseite des Dielektrikums) und `r_os`
(Außenseite des Außenleiters), mit `r_i < r_o < r_os`. Metall- und
Dielektrikumsmaterial werden im Dialog gewählt; leeres Dielektrikum bedeutet
Luft. Der Port erzeugt Innenleiter, Außenleiter und Dielektrikum **selbst** —
diese Geometrie nicht zusätzlich als Primitive zeichnen. Die S-Parameter
werden im Auto-Modus auf die aus der Geometrie extrahierte Leitungsimpedanz
bezogen, nicht auf einen festen 50-Ω-Wert; **S-param reference** kann das pro
Port überschreiben. Das Mesh sollte `r_i`, `r_o` und `r_os` auflösen
— die Port-Ausrichtung legt dafür automatisch Gitterlinien an; bei sehr
grober Auflösung trotzdem `min_cellsize` prüfen. Koaxialports benötigen
openEMS 0.37; mit 0.36 blockiert der Run mit einer klaren Meldung.

**Stripline, CPW und Curve (openEMS 0.37).** Typ `stripline`, `cpw` oder
`curve` wählen. Bei **Stripline** läuft die Ausbreitung entlang des Streifens,
die **Höhe** zeigt zu den Ground-Ebenen; Start und Stop müssen auf der
Höhenachse gleich sein, die dritte Ausdehnung ist die Streifenbreite
(`Strip height` = Abstand zu jeder Ground-Ebene). Bei **CPW** läuft die
Ausbreitung entlang der Leitung, die **Gap-Richtung** quer über die beiden
Schlitze; die Normale muss in Start/Stop null sein (`CPW gap` = Schlitzbreite).
Beide Ports erzeugen nur den Mittelleiter — Ground-Ebenen bzw. Substrat
zeichnet man wie in der realen Struktur selbst. Der **Curve-Port** ist ein
1-D-Port auf einer Mesh-Kante; seine Richtung folgt aus Start/Stop, die
Resistanz ist der Auto-Bezug (über **S-param reference** änderbar). Alle drei
benötigen openEMS 0.37.

**Alternativ (FreeCAD):** Ports als `PORT_*`-Punkte im FCStd markieren — dann erscheinen sie beim Import automatisch.  
→ **[docs/FREECAD_PORTS_DE.md](FREECAD_PORTS_DE.md)**

### 5.4 NF2FF (Strahlungsdiagramm)

![NF2FF-Box](images/dialog_nf2ff.png)

**NF2FF-Box.** Start/Stop in mm; sie muss die Antenne samt Keule umschließen. Beispiel: die Box des GPS-Presets (±55 mm, z −25 … 28,2 mm). **Fit NF2FF to Geometry** setzt sie automatisch.

1. **Edit NF2FF Box…** oder **Fit NF2FF to Geometry**
2. Box um Antenne, z. B. Start `[-40,-40,-20]`, Stop `[40,80,20]`, Center `[0,20,0]`
3. `enabled = true`
4. **Evaluation frequencies** wählen (Sim Params → NF2FF-Tab, siehe §5.0):
   *Auto* (eine Frequenz am S11-Minimum), *N points* (Kurve Gain vs Frequency)
   oder eine explizite Liste mit Einheiten (z. B. `2.4 GHz, 2.45 GHz`).
5. Der **Mesh Viewer** zeigt die neue Box sofort an (violett strich-punkt Linie) —
   vorausgesetzt, das Mesh wurde bereits gebaut; die schwarze gestrichelte Linie ist
   die Simulationsdomain und ändert sich erst beim nächsten **Build Mesh**.

Das Ergebnis liegt als `nf2ff/nf2ff.json` (Frequenzen, Winkel, Dmax, Efficiency,
Verweise) plus `nf2ff/nf2ff_data.npz` (große D/Gain/Prad- und E-Feld-Arrays)
vor. Beide Dateien gehören zusammen; der Antenna-Tab lädt sie transparent.
Ältere, vollständig in JSON gespeicherte Ergebnisse bleiben lesbar.

### 5.5 Projekt speichern

**Save…** → z. B. `work\meine_antenne\antenne.fcsim.json`

Das Projekt-JSON wird atomar geschrieben. Ein Run oder Build Mesh verändert die
gespeicherte Projektdatei nicht; Simulationsergebnisse bleiben im
projektlokalen `staging/`-Ordner, bis **Simulation → Commit staged results**
gewählt wird. **Save As** legt ein neues Projekt an und lässt die alte
Projektdatei, den alten Datenordner und alle alten Runs unangetastet.

### 5.6 Domain-Größe (schwarzer Rahmen im Mesh Viewer)

![Domain und Boxen](images/mesh_viewer_overview.png)

**Domain und Boxen.** Die Overview-Ansicht zeigt alle drei Projektionen: schwarz gestrichelt die Rechen-Domain, violett gestrichelt die NF2FF-Box, dazu Zellzahlen pro Achse und die Domain-Größe. Der schwarze Rahmen im Mesh Viewer ist genau diese Domain.

Die Domain lässt sich nicht direkt bearbeiten — sie ergibt sich aus **Geometrie +
Air-Margin + Gitterrundung**. Hebel:

| Hebel | Wirkung |
|-------|---------|
| **Air margin auto** (Sim Params → Boundary conditions) | λ/4 bei **Stop-Frequenz**, immer εr=1 (bei 2,7 GHz = 27,76 mm pro Fläche). Wer die Stop-Frequenz ändert, ändert damit ebenfalls das Margin |
| **Air margin (all faces)** | Auto aus → fester Wert in mm für alle 6 Flächen. In der Projekt-JSON als 6er-Liste `boundary.air_margin` = `[xmin,xmax,ymin,ymax,zmin,zmax]` pro Fläche einstellbar (die GUI schreibt allen denselben Wert) |
| **Geometrie** | Domain = Geometrie-BBox + Margin (easyMesh `boundary_distance`) |
| **PML size** | pro PML-Fläche hängt easyMesh `PML_size + 1` Zellen **außerhalb** an → Domain größer. Wirkung nur bei Boundary = PML; bei MUR ohne Effekt |
| **Mesh-Preset / min cell size** | Luftzellen wachsen bis λ/10…λ/40 je Preset (`max_cellsize_air`) → die äußere Gitterlinie wird darauf gerundet: Abweichung um wenige mm, pro Seite leicht unterschiedlich (das ist die kleine Asymmetrie der schwarzen Linie) |

**Ablauf:** Werte ändern → **Build Mesh** (schwarze Linie aktualisiert sich) →
**Fit NF2FF to Geometry**, damit die violette Box innerhalb bleibt. Das Ergebnis
steht im Info-Panel des Viewers als *Domain size*.

**Grenzen:** zu klein → Warnung `outside the field domain`, NF2FF/Dumps werden
geklemmt oder deaktiviert; zu groß → deutlich mehr Zellen (RAM/Laufzeit).
Geometrie, die über die schwarze Linie hinausragt, meldet der Validator als
`primitive_outside_domain` (**error**, blockiert den Lauf; Dumps/Probes nur als
Warning) — der Mesh Viewer umrahmt solche Primitive rot und schreibt
*OUTSIDE DOMAIN* in die Übersicht.

---

### 5.7 Variablen-Sweep

Ein Sweep ist ein **Projektobjekt im Projektbaum**, kein CSX-Geometrieelement.
Der Eintrag `Sweep: …` lässt sich per Doppelklick konfigurieren und über
`Sweep enabled` ein- oder ausschalten. Es gibt zwei Zieltypen:

* **Geometry variable** – eine Variable aus *Geometry → Variables…*. Der Wert
  wird pro Punkt gesetzt und alle Ausdrücke in Primitives, Ports, Dumps und der
  NF2FF-Box werden neu ausgewertet. Abhängige Variablen folgen automatisch.
  Bei einer Formelvariable ersetzt der Sweep-Wert für diesen Punkt die Formel;
  der Dialog weist ausdrücklich darauf hin.
* **Port excitation phase** – die Erregungsphase eines aktiven Ports in Grad.
  Geometrie, Mesh und Variablen bleiben unverändert. Dieser Modus ist für
  Antennenmuster gedacht; NF2FF wird automatisch eingeschaltet und eine
  vollständige S-Matrix ist deaktiviert, weil S-Parameter in einem linearen
  Netzwerk nicht von der globalen Erregungsphase abhängen. Der aktuelle Runner
  startet trotzdem pro Phase ein normales Skript; die Wiederverwendung eines
  gemeinsamen Meshes ist eine spätere Optimierung.

Werte werden über **Start / Stop / Points** oder eine **explizite Liste**
eingegeben (maximal 200 Punkte). Der Dialog zeigt:
* ob die Variable überhaupt in einem Feld verwendet wird,
* wie viele Punkte × Ports als FDTD-Läufe entstehen,
* ob ein neues Mesh pro Punkt nötig ist,
* bei Port-Phase: ob der Port `excite_port` ist und warum ein einzelner Port
  nur eine globale Phasenverschiebung erzeugt.

**Simulation → Run Sweep** legt einen gestagten Run mit einem Unterordner pro
Punkt an (`sweep/point-000`, `sweep/point-001`, …). Jeder Punkt enthält einen
eigenen Projekt-Snapshot, ein eigenes Skript und – wenn aktiviert – ein eigenes
`nf2ff/nf2ff.json` + `nf2ff/nf2ff_data.npz`; das geöffnete Projekt selbst wird nicht verändert. Bei
mehreren Ports kann pro Punkt die vollständige S-Matrix über alle Erregungen
berechnet werden. Für Geometriepunkte wird das Mesh pro Punkt/Port-Lauf neu
gebaut; der Dialog warnt vor Laufzeit und Plattenplatz. Feld-Dumps sind
standardmäßig aus, NF2FF ist bei Port-Phase verpflichtend.

Nach dem Lauf öffnet **Simulation → Sweep Results…** die Punktübersicht:
Sij auswählen, alle Punkte überlagern, als CSV/PNG exportieren oder einen Punkt
als aktuelles S-Parameter-Netzwerk bzw. als Referenz laden. Der Run wird wie
jeder andere Lauf committed oder verworfen; `sweep.json` bleibt Teil des Runs.

### 5.8 Antennenmuster im Sweep

Wenn pro Punkt NF2FF gesammelt wurde, öffnet **Sweep Results… → Antenna
patterns…** oder **Simulation → Sweep Antenna Patterns…** einen eigenen
Muster-Browser. Er benötigt `nf2ff/nf2ff.json` plus `nf2ff_data.npz` pro Punkt.

* **2D-Schnitte** (E-Plane, H-Plane, Azimuth) werden für alle angehakten Punkte
  in **einem Diagramm** überlagert und nach Sweep-Wert eingefärbt. Bei einer
  Phasen-Sweep ist die Farbskala zyklisch (hsv, 0…360°).
* **Gain vs Frequency** und **Radiated Efficiency vs Frequency** zeigen alle
  Punkte als Kurvenschar.
* **3D Pattern** wird nicht als Stapel überlagert, sondern als **Film**
  abgespielt: Slider, Play/Pause, fps und Frame-Anzeige. Ein 0…360°-Sweep kann
  nahtlos loopen. GIF/MP4-Export zeichnet genau diese Frames auf.
* CSV/PNG-Export, Help-Button und Erklärungen zu Achsen, Feldern und
  Phasen-Caveats sind direkt im Dialog.

**Wichtig zur Phase:** `excite_phase_deg` wirkt nur auf Ports mit
`excite_port=True`. Bei **einem** erregten Port verschiebt eine Phasenänderung
nur das gesamte komplexe Fernfeld; die Gain-/Directivity-Magnitude bleibt
gleich. Für eine sichtbare Musteränderung müssen **mindestens zwei Ports
gleichzeitig** erregt werden und die **relative Phase** eines Ports gesweept
werden (typisch: Dual-Feed einer CP-Antenne). S-Parameter sind für diesen
Vergleich nicht das richtige Ergebnis; NF2FF und der Muster-Browser sind es.

Die ausführliche Hilfe ist außerdem über **Help → Variable Sweep** und
**Help → Sweep Antenna Patterns** sowie über die Help-Buttons in beiden
Dialogen erreichbar.

### 5.9 KI-Fehlerassistent

**Optionales Add-on.** Ab 0.16.0 sind KI-Chat, Projektgenerierung und der
PDF-Datenblattleser nicht mehr in der Basis-EXE enthalten. Installation über
**AI → Install AI add-on…** mit `VisualopenEMS_AI_v<Version>.zip`; das Add-on
landet in `plugins\ai` neben der EXE. Ohne Add-on gibt es keinen AI-Dock, keinen
OpenCode-Aufruf, keinen lokalen Wissensindex und keine PDF-Bibliotheken.
Entfernen: VisualopenEMS schließen und `plugins\ai` löschen. Details:
`docs/AI_ADDON_DE.md`.

Mit installiertem Add-on ist der KI-Assistent ein rechtes Dock
(**AI → AI Assistant**, `Ctrl+Shift+A`). Das Dock startet mit 420 px (Minimum
400 px); reicht die Höhe nicht für alle Zeilen, scrollt der Inhalt vertikal. In
der Kopfzeile stehen Symbolknöpfe für AI-Einstellungen und Hilfe (Tooltip).
Diagnose und Chat nutzen eine 10-pt-Schrift; der leere Bereich „Suggested
fixes“ wird ausgeblendet, bis es tatsächlich einen Fix gibt. Der Assistent
arbeitet in zwei Stufen:

1. **Deterministische Diagnose** – funktioniert immer und ohne Netzwerk. Sie
   liest den `RunReport` des letzten Laufs, die Projektübersicht und die
   relevanten Logzeilen. Bekannte Muster werden direkt erklärt:
   Exit-Code, fehlende S-Parameter, `max_timesteps`, Energie-Endkriterium,
   Passivität, kein aktiver/erregter Port, Zielfrequenz außerhalb des Sweeps,
   NF2FF-Flags.
2. **OpenCode-Erklärung** – optional. Der lokale `opencode`-Befehl nutzt die
   vorhandene OpenCode-Anmeldung/Subscription; VisualopenEMS speichert keinen
   API-Key. Der Prompt wird nur nach **Explain last run** oder **Send** gesendet.
   OpenCode läuft in einem neutralen temporären Ordner mit einem pro Anfrage
   angelegten Agenten `visualopenems`, der alle Werkzeuge verweigert; er kann
   also keine Dateien lesen/schreiben und keine Shell-Befehle ausführen.

**Was gesendet wird:** Projektübersicht (kein vollständiges JSON), der
RunReport, gefilterte Logzeilen, optional ein Auszug aus `project_run.py` und
die besten passenden lokalen OpenEMS-/CSXCAD-Dokumentationsauszüge. Über
**What the AI sees…** lässt sich der exakte Prompt vor dem Senden anzeigen.
Pfade unter dem Benutzerprofil und offensichtliche Tokens werden redigiert.

**Lokales Wissen (read-only):** standardmäßig aktiv. Der Assistent indiziert
eine fokussierte Auswahl lokaler Textdateien – die installierten
openEMS-/CSXCAD-Python-Pakete, openEMS-Tutorials/Doku/include,
VisualopenEMS-Doku/Beispiele/Hilfe, easyMesh und optionale Zusatzordner.
Indizierung und Ranking laufen auf diesem Rechner; nichts wird heruntergeladen
oder geschrieben, keine Quelldatei wird ausgeführt. Das Modell erhält nur die
ausgewählten Auszüge, gekennzeichnet als `[K1]`, `[K2]`, …; **Sources…** zeigt
Pfade, Zeilenbereiche und erkannte Versionen. In **AI → AI settings…** lässt
sich das Wissen abschalten, das Zeichenbudget (Default 8000) setzen und
Zusatzordner ergänzen; **Check sources** baut einen Beispielindex, ohne etwas zu
senden. Der Index liegt im Speicher und wird nach Einstellungsänderungen oder
etwa zwei Minuten neu aufgebaut.

**Sichere Fixes:** Der Assistent darf nur wenige, klar begrenzte Felder
ändern – u. a. `sim.max_timesteps`, `sim.end_criteria`, NF2FF-Schalter,
Mesh-Preset/Zellgrößen, PML-Lagen sowie Port-Active/Excite/Phase. Jeder Vorschlag
zeigt einen exakten Diff. Der Kandidat wird auf einer Kopie validiert
(JSON-Roundtrip plus Variablen-/Port-Auflösung), erst dann wird das Projekt
geändert. **Apply fix** startet keine Simulation. **AI → Undo AI
change** stellt den Snapshot vor der letzten Änderung wieder her.

**Grenzen:** Der Assistent sieht keine CAD-Solids und kann keine Physik
erfinden. Er ist eine priorisierte Checkliste, kein Ersatz für RunReport und
Solver-Log. Lokales Wissen ist lexikalisch, nicht semantisch; konkrete Begriffe
wie `PML`, `NF2FF`, `AddLumpedPort` oder `end_criteria` liefern die besten
Treffer. PDF/DOCX/Bilder werden nicht indiziert. Bei fehlendem OpenCode,
fehlender Anmeldung oder Timeout bleibt die deterministische Diagnose verfügbar.
Einstellungen: **AI → AI settings…** (Provider, Modell, Timeout, Logzeilen,
Sprache, Skript-Auszug, lokales Wissen, Budget, Zusatzordner).

### 5.10 Projektgenerierung und KI-Projektänderungen

Die folgenden Funktionen benötigen das optionale AI-Add-on (siehe 5.9); ohne
Add-on enthält das AI-Menü nur **Install AI add-on…** und die Hilfe.

**AI → Generate project…** erzeugt ein neues Projekt aus einer validierten
Vorlage:

* Probe-fed Patch
* Yagi-Uda
* Microstrip-Notchfilter
* Open-Stub-Bandpass
* Hairpin-Bandpass
* GPS-L1-Patch
* WR62-Wellenleiter

Der Dialog startet kompakt (700 × 600); sein Inhalt scrollt bei Bedarf vertikal,
während Statuszeile und **Preview / Create / Help / Cancel** sichtbar bleiben.

Jede Vorlage zeigt nur ihre relevanten Parameter (Frequenz, Substrat, Maße,
Ports). Die Werte sind **Startwerte**, keine Garantie für das Ziel. Die
Geometrie wird als normale Projekt-Primitives angelegt und ist danach wie
gewohnt editierbar. Mit **Preview / preflight** wird das Kandidatenprojekt
gebaut und strukturell geprüft; **Create project** ist nur ohne Preflight-Fehler
aktiv. Warnungen sind erlaubt.

**AI suggest** beschreibt die Anforderung in natürlicher Sprache. OpenCode
bekommt den Template-Katalog und das Parameterschema und muss genau ein
JSON-Objekt liefern:

```json
{"template": "patch", "parameters": {"f0": 2.45}, "assumptions": ["..."]}
```

Ungültige Templates, unbekannte Parameter oder kaputte Werte werden abgelehnt; mit **What AI sees** lässt sich der Prompt vorher anzeigen. Das Formular wird nur bei einer gültigen Antwort gefüllt. Danach prüfst du die
Werte und startest selbst die Vorschau. Im Offline-Modus bleibt das manuelle
Formular verfügbar.

**AI → Generate from prompt / datasheet…** (auch der Knopf im AI-Assistant-Dock)
erzeugt ein **komplettes Projekt aus einer Beschreibung und/oder einem
Datenblatt/Bild**. Der Dialog hat ein Prompt-Feld und eine optionale Dateiauswahl:

Der Dialog startet kompakt (760 × 640; Editiermodus 720 × 600). Eingabe- und
Ergebnisbereich scrollen bei Bedarf vertikal; Statuszeile und Aktionsknöpfe
bleiben sichtbar.

* **Prompt:** z. B. „2,45-GHz-Patch auf FR4, 1,6 mm, 50 Ohm, S11 unter −10 dB
  von 2,4–2,5 GHz“. OpenCode liefert einen strukturierten Projekt-Patch mit
  Materialien, Primitives, Ports, Mesh-, Boundary- und Solver-Einstellungen.
* **Datenblatt/Bild:** PDF, PNG, JPG, BMP, TIFF oder WebP bis 25 MB. PDF-Text
  wird lokal mit PyMuPDF/pypdf extrahiert und in den Prompt übernommen; die
  Datei wird zusätzlich per `--file` an OpenCode angehängt. Bilder werden
  unverändert angehängt und brauchen ein **vision-fähiges Modell**; sonst die
  relevanten Maße in den Prompt schreiben.
* Der Prompt startet von einem leeren Projekt. Der AI-Patch muss alle
  Materialien, Primitives und mindestens einen aktiven Port anlegen, mm und Hz
  verwenden und fehlende/unklare Maße unter „assumptions“ nennen.
* Der Patch wird auf eine Kopie angewendet und durch den Preflight geprüft;
  der Dialog zeigt Operations-Diff, Annahmen und Preflight. **Create project**
  ist nur ohne Fehler aktiv. Das neue Projekt ist ungespeichert; danach
  **File → Save As**.
* Kann OpenCode nicht antworten (aufgebrauchtes Gratis-Kontingent, fehlende
  Anmeldung oder fehlender Befehl), zeigt der Vorschaubereich den Grund und
  einen nächsten Schritt; es wird nichts übernommen.
* Ein vollständiger Vorschlag kann einige Minuten dauern; die Projektgenerierung
  wartet mindestens 300 s, bevor sie einen Timeout meldet.
* Antwortet das Modell statt mit einem freien Patch mit einer der validierten
  Vorlagen, nutzt der Dialog den Template-Fallback und zeigt dessen
  Zusammenfassung/Preflight.
* **What AI sees** zeigt den exakten Prompt inklusive extrahiertem
  Datenblatttext und Dateinamen. PDF-Text wird lokal gelesen; die angehängte
  Datei geht an den konfigurierten OpenCode-Provider. Keine Datei wird vom
  Assistenten geschrieben oder ausgeführt.
* Beispiel WR-62: Datenblatt-PDF mit `a = 15.7988 mm`, `b = 7.8994 mm`
  anhängen, Prompt „WR62, 10 GHz, TE10, 100 mm“ ergänzen; der Preflight prüft
  u. a. die Wellenleiter-Portmaße (`wg_a`, `wg_b`).

**AI → Edit project with AI…** fragt nach einer Änderung und erwartet einen
strukturierten Projekt-Patch, keinen freien Python-Code:

* `set` für sichere Einzelfelder
* `set_variable` / `remove_variable`
* `set_port` / `add_port` / `remove_port`
* `add_primitive` / `update_primitive` / `remove_primitive`
* `add_material` / `update_material`
* `set_mesh` / `set_sim` / `set_nf2ff` / `set_boundary`

Unbekannte Operationen oder Felder werden vor der Vorschau abgelehnt. Der
Dialog zeigt Operationsliste/Diff, Annahmen und Preflight. **Apply** ist bei
Fehlern deaktiviert. Apply baut kein Mesh und startet keinen Solver; danach
musst du **Build Mesh** und **Run Simulation** selbst ausführen.

Der Preflight prüft u. a.:

* Projekt-JSON-Roundtrip
* Variablen und Ausdrücke
* doppelte/fehlende Namen von Primitives, Ports und Materialien
* Primitives/Ports gegen die geschätzte FDTD-Domain
* Portgeometrie, Porttyp und Metallkontakt (Warnung)
* Wellenleiter-Portmaße für KI-Projekte (`wg_a`/`wg_b` bei Rechteck,
  `wg_radius` bei Rund, Radienreihenfolge bei Koaxial)
* aktiven/erregten Port
* Start-/Ziel-/Stopfrequenz, Mesh-Zellen und Timestep-Budget
* Dump-/NF2FF-Ausdrücke
* NF2FF-Box innerhalb der geschätzten Domain (Warnung)

**Wichtig:** Der Preflight ist eine strukturelle Prüfung, kein Mesh-Build und
keine EM-Simulation. Generierte Projekte werden **nicht automatisch
gespeichert**; verwende anschließend **File → Save As**. Beim Anwenden eines
KI-Patches wird der vorherige Projektzustand für **AI → Undo AI change**
gesichert (eine Stufe). Es gibt keine automatischen Schreib-, Shell- oder
Solver-Aktionen.

**Grenzen:** Vorlagen sind ingenieurmäßige Startpunkte; Maße, Substrat und
Matching müssen mit Mesh und Simulation verifiziert werden. Phase 2 enthält
keine freie CAD-/STEP-Generierung und keine Mehrvariablen-Optimierung.

### 5.11 Benutzer-Projektvorlagen

**Speichern:** **Presets → Save current project as template…** speichert die
aktuelle Geometrie, Materialien, Variablen, Ports, Dumps, Anzeigeoptionen und
Mesh-/Solver-Einstellungen als wiederverwendbare `.fcsim.json`-Datei. Name und
eine optionale Beschreibung angeben. Simulationsergebnisse, Marker und die
S-Parameter-Referenz werden nicht übernommen.

**Erzeugen:** **Presets → New project from template…** listet alle Vorlagen mit
Beschreibung, Erstellungsdatum, Inhalt und Vorschau. **New project** (oder
Doppelklick) erzeugt ein frisches, **ungespeichertes** Projekt mit neuer
Projekt-ID; anschließend **File → Save As** verwenden. Bei ungespeicherten
Änderungen fragt VisualopenEMS vor dem Ersetzen des Editorinhalts.

**Ordner:** Standard ist ein `templates`-Ordner neben `app_settings.json` (beim
EXE-Build neben der EXE). Der Manager bietet **Change folder…** und **Open
folder**. Jede normale `.fcsim.json`, die in diesen Ordner kopiert wird, wird
ebenfalls gelistet; ungültige Dateien sind markiert und können gelöscht werden.
Löschen entfernt nur die Vorlagendatei, keine Projektdaten oder committeten
Läufe.

**Hinweise:** CAD-/STEP-/STL-Referenzen werden relativ zum Vorlagenordner
gespeichert; das Verschieben einer Vorlage allein kann externe Dateiverweise
brechen. Eine Vorlage ist ein Startpunkt – Frequenz/Substrat/Maße anpassen,
Mesh neu bauen und erneut simulieren, bevor das Ergebnis verwendet wird.

### 5.12 KI-Implementierung (Referenz)

Die ausführliche Implementierungsdokumentation steht in
**[AI_IMPLEMENTATION_DE.md](AI_IMPLEMENTATION_DE.md)** (englische Fassung:
[AI_IMPLEMENTATION_EN.md](AI_IMPLEMENTATION_EN.md)). Sie beschreibt:

* Architektur und Datenfluss von Diagnose, OpenCode-Backend, Prompt-Aufbau,
  sicheren Fixes, Vorlagen, strukturierten Patches und Preflight.
* der lokale Read-only-Wissensindex: Wurzeln, Scan-Limits, Chunking, Ranking,
  Cache, Zitate und Einstellungen.
* Modulübersicht unter `app/ai/` und `app/ui/`.
* OpenCode-Kommando, JSONL-Events, Sessions und Windows-`.cmd`-Auflösung.
* Kontextgrenzen, Redaktion und was das Programm tatsächlich verlässt.
* Allow-Listen, Typ-/Bereichsprüfungen, Undo und die Sicherheitsschranken.
* Tests, Live-Verifikation und Erweiterungspunkte (neues Backend, neue Vorlage,
  neue Patch-Operation, neue Diagnoseregel).

Dieselbe Übersicht ist in der Anwendung über **Help → AI implementation
details…** und im Hilfethema **AI Implementation** erreichbar.

Kurz zusammengefasst:

* `app/ai/` ist Qt-frei und enthält den deterministischen Kern.
* `app/ai/backend.py` kapselt OpenCode hinter `AiBackend`; ein anderes Backend
  (z. B. Copilot SDK) kann später dieselbe Diagnose-, Kontext- und
  Validierungsschicht nutzen.
* `app/ai/fixes.py` erlaubt nur wenige Solver-/Mesh-/Port-Felder.
* `app/ai/project_patch.py` akzeptiert nur deklarative Operationen und feste
  Feld-Allow-Listen; freier Python-Code und beliebige Dateipfade werden
  abgelehnt.
* `app/ai/preflight.py` prüft Struktur und Domain, baut aber kein Mesh und
  startet keinen Solver.
* Änderungen werden auf einer Deep Copy validiert und erst nach explizitem
  Apply/Create übernommen; Undo gilt für eine Stufe.

Phase 3 (Mehrvariablen-Optimierung, `StudySpec`, Zielfunktionen aus S-Parametern
und NF2FF) ist geplant, aber nicht implementiert.

### 5.13 ODB++-Layouts importieren (optionales Add-on)

ODB++ ist als **optionales, nachladbares Modul** umgesetzt; die Basis-EXE
enthält keinen ODB++-Parser, keinen Dialog und keine Menüeinträge. Im
Quell-Checkout wird `addons/odbpp` direkt geladen; in der installierten EXE
liegt das Add-on unter `plugins/odbpp` neben der EXE.

- **Installation:** `dist/VisualopenEMS_ODBPP_v<Version>.zip` (erzeugt mit
  `python build_odbpp_addon.py`) über **Help → Install ODB++ add-on…**
  installieren und neu starten, oder den ZIP-Inhalt nach
  `<EXE-Ordner>\plugins\odbpp\` entpacken. Die Basis-EXE baut weiterhin
  `python build_exe.py` ohne ODB++-Code.
- **Entfernen:** VisualopenEMS schließen und `plugins\odbpp` löschen (im
  Quell-Checkout `addons/odbpp`). Projekte mit gespeichertem `odbpp`-Abschnitt
  bleiben lesbar; der Abschnitt wird ignoriert, solange das Add-on fehlt.
- **Menüs (nur mit installiertem Add-on):** **File → ODB++…**,
  **Geometry → Import → ODB++…**, **Geometry → Import → Ports from ODB++…**
  sowie **Help → ODB++ add-on…** (öffnet in der App das Hilfethema
  **ODB++ Import**).
- **Eingabe:** ODB++-Produktmodell als Ordner, ZIP- oder tar/tar.gz-Archiv
  (`matrix/matrix`, `steps/`, `symbols/`, …). Der native Python-Parser liest
  Matrix (Lagenreihenfolge, Polarität, Drill-Spans), Step-Profil,
  Kupfer-Features (Pads, Linien, Bögen, Surfaces, Positiv-/Negativ-Malerei,
  Standard- und Benutzer-Symbole), Drill-Tools (`VIA`/`PLATED`/`NON_PLATED`,
  Fertigmaße, Slots), Einheiten (`MM`/`INCH`) und Netlisten
  (`refnet`/`cadnet`). Erzeugt werden native openEMS/CSXCAD-Primitive: Kupfer
  pro Lage (`cu_<Layer>`), Substrat (`odbpp_substrate`), Vias/Barrels,
  NPTH-Zylinder und Slots. Lötstoppmaske, Silk, Paste und Dokumentationslagen
  werden im Stackup angezeigt, aber nicht als EM-Geometrie importiert.
- **Importdialog:** erkanntes Produkt/Step und Stackup-Tabelle, Kupfer-Modus
  (`sheet` AddPolygon, `prism` AddLinPoly oder `mesh` ein STL/Polyhedron pro
  Lage), Board-/Kupferdicke, Substratname/εr/tanδ, Bohrungsoptionen (Vias,
  plattierte Bohrungen, NPTH), Genauigkeit (Arc-Toleranz, Vereinfachung,
  Min.-Fläche, Umriss-Clipping), Y-Spiegelung und automatische
  Port-Vorschläge; **Standardwerte** setzt alles zurück.
- **Ausschnitt und Kupferlagen:** Der Bereich **Ausschnitt / Kupferlagen**
  erlaubt einen rechteckigen Ausschnitt (`X min/Y min/X max/Y max`) in
  **ODB++-Originalkoordinaten** (mm, Y-up, noch nicht zentriert; der
  Board-Umriss wird als Startwert eingetragen). Features außerhalb werden vor
  der Geometrieerzeugung verworfen, Umriss/Kupfer/Slots zugeschnitten, der
  Ausschnitt am Ursprung zentriert; Bohrungen zählen nur, wenn ihr Mittelpunkt
  im Fenster liegt. Die Kupferlagen-Checkliste wählt einzelne Lagen aus
  (mindestens eine; abgewählte Lagen werden gar nicht verarbeitet).
  Ausgewählte Lagen behalten ihre ursprüngliche z-Position aus dem vollen
  Stapel, das Substrat bleibt über die ganze Board-Dicke, Via-/Blind-Buried-
  Spans folgen der Matrix. Beide Einstellungen stehen in `OdbppSpec`
  (`cutout_bounds_mm`, `selected_copper_layers`) und werden bei Re-Import und
  MCP wiederverwendet; Port-Vorschläge nutzen denselben Ausschnitt und
  dieselben Lagen.
- **Automatischer Mesh-Fallback:** Auch im Folien-/Prisma-Modus wird eine
  Kupferlage als ein STL/Polyhedron-Mesh ausgegeben (mit Warnung im
  Importbericht), wenn die geschätzte Triangulierung
  `auto_mesh_threshold` (Standard `1500` Dreiecke; `0` aus) oder die
  geschätzte Zahl getrennter Teile `auto_mesh_max_primitives` (Standard
  `128`; `0` aus) überschreitet. Die Zusammenfassung nennt pro Lage den
  tatsächlichen `mode`, `estimated_triangles` und `estimated_primitives`.
- **Hintergrund / Bedienbarkeit:** Die Inspektion zeigt einen Wartecursor;
  der eigentliche Import und die optionale Port-Suche laufen in
  Hintergrund-Threads mit modalem Fortschrittsdialog und Logmeldungen pro
  Lage, sodass die GUI bei großen Layouts bedienbar bleibt. Auch der
  automatische Mesh-Bau beim Öffnen des Mesh-Viewers läuft über denselben
  Hintergrund-Worker wie **Build Mesh** (siehe §6.2). Standard-Rundsymbole
  werden als 24-Eck statt 96-Eck tesselliert, was Primitive und Importzeit
  deutlich reduziert.
- **Projekt und erneuter Import:** Quellpfad und alle Optionen stehen im
  Projekt-JSON (`odbpp`-Abschnitt, `OdbppSpec`). Ein Re-Import ersetzt nur
  Primitive derselben Quelle und behält manuelle Material-/Prioritäts-
  änderungen nach Primitive-Namen; eine `GeometryFile` mit `format="odbpp"`
  wird registriert. Im Projektbaum tragen die Kupfer-Primitive ihren
  ursprünglichen `layer_name`; gruppierte Lagen, Standard-Zuklappung, native
  Pfeile und Sichtbarkeits-Checkboxen stehen in §3.
- **MCP:** `voems_geometry_import` akzeptiert `format="odbpp"` (Aliase
  `"odb++"`, `"odb"`) und erkennt Ordner/ZIPs mit `matrix/matrix` automatisch;
  es gelten die `OdbppSpec`-Optionen des Projekts, `dry_run=true` zeigt eine
  Vorschau. Das Add-on muss installiert sein (bzw. im Quell-Checkout
  `addons/odbpp` enthalten sein).
- **Grenzen:** `STEP-REPEAT` wird nicht expandiert (Warnung, nur primärer
  Step); Negativlagen brauchen einen Board-Umriss (Umriss minus Feature-Bild);
  bei mehreren Steps wird der primäre mit Warnung importiert. Details und
  Dateiliste: [`ODBPP_ADDON_DE.md`](ODBPP_ADDON_DE.md).

## 6. Simulieren

1. **Build Mesh**
   - Prüfen: Mesh-Zellen, Ports, Preview (`mesh_preview.png` im Scratch dir)
   - Viewer zeigt 3D-Geometrie
2. **Run Simulation**
   - Log-Panel: openEMS läuft, max_timesteps, end_criteria
   - Warnung bei `max_timesteps < 150000` möglich
   - Der Lauf schreibt nach `work\<Projektname>\staging\run-…\`; das bisher
     aktive Ergebnis bleibt unberührt
3. **Simulation → Commit staged results**
   - Übernimmt den gestagten Lauf nach `work\<Projektname>\runs\<run-id>\` und
     macht ihn zum aktiven Ergebnis. Ältere Runs bleiben erhalten.
   - **File → Save** speichert die Projektdefinition; ist ein Lauf gestagt,
     fragt Save, ob er committet werden soll. **Yes** veröffentlicht ihn,
     **No** lässt ihn im Staging-Ordner. Beim Schließen stehen
     Commit/Keep/Discard/Cancel zur Wahl. Beim erneuten Öffnen werden
     liegengebliebene Staging-Läufe erkannt und können geladen, committet oder
     verworfen werden.
   - **Discard staged results** löscht nur den Staging-Ordner.
   - **Run history…** listet committete Runs und schaltet den aktiven Run um.
4. **Script…** (Simulation-Menü) — `project_run.py` ansehen und bearbeiten
   - Das generierte Staging-Skript ist das, was openEMS wirklich ausführt (Pfade,
     Mesh, Ports, Export)
   - **Save** / **Revert** / **Regenerate from project**
   - **Run Simulation** erzeugt das Skript neu; eigene Änderungen werden vorher nach
     `project_run_edited.py` gesichert — die GUI fragt, ob neu erzeugt oder dein
     bearbeitetes Skript so wie es ist ausgeführt werden soll
   - Manuell: `<python> work\<Projektname>\staging\run-…\project_run.py`
5. Ergebnis-Dateien des aktiven Runs unter `work\<Projektname>\runs\<run-id>\`
   (`project_run.py`, `csx.xml`, `sparams\`, `fields\`, `nf2ff\`) plus
   `manifest.json`

![Script-Editor](images/dialog_script_editor.png)

**Script-Editor.** Zeigt project_run.py — das Skript, das openEMS wirklich ausführt — mit Save, Revert und Regenerate from project. Eigene Änderungen werden vor dem Neuerzeugen als project_run_edited.py gesichert.

### 6.1 Mesh- und Simulationsdiagnose

Zwei Berichte beantworten die Frage „ist dieser Lauf belastbar?" – noch bevor
bzw. nachdem der Solver gelaufen ist:

* **Mesh ➤ Mesh Timing / Feasibility…** (Inhalt steht direkt nach *Build Mesh*
  auch im Tab **Mesh Report** und als eine Zeile im Log): kleinste Zelle je
  Achse und das daraus folgende `dt` (Courant-Grenze im Vakuum plus untere
  Schranke durch das dichteste Dielektrikum), Zellen pro Wellenlänge bei
  `f_max`, der Laufzeit-Faktor einer überfeinerten Zelle gegenüber einer
  typischen Zelle, die Timesteps für einen Durchlauf durch das Gebiet und die
  Frequenzauflösung `1/(max_timesteps·dt)` im Verhältnis zum eingestellten
  Sweep-Raster. Jede Warnung nennt die konkrete Abhilfe (z. B. „max_timesteps
  auf ≥ 389 000 erhöhen" oder welche Zelle zu grob ist).
* **Simulation ➤ Simulation Status…** (nach jedem Lauf, erfolgreich oder nicht;
  derselbe Block wird an das Ende des Logs angehängt): Fehler und Warnungen aus
  dem Solver-Log – einschließlich der Mesh-Validierung von vor dem Lauf –,
  Konvergenz (Endkriterium erreicht oder max. Timesteps), die exakten
  Engine-Werte (`dt`, Nyquist-Rate, Anregungslänge, Operator-/Feldgröße,
  Schritte/Energie/Geschwindigkeit), der Abgleich der Mesh-Schätzung gegen den
  Engine-Wert, die tatsächliche Auflösung des DFT-Fensters und die Passivität
  der S-Parameter (`|S11|²+|S21|² ≤ 1`) über der Frequenz – getrennt nach
  Kernband und Sweep-Rand (eine Überschreitung nur am Rand ist ein
  DFT-Fensterartefakt und harmlos). Am Ende steht ein Fazit
  (`OK` / `WARNING` / `ERROR`) mit „Trust: reliable / use with care / unusable".

### 6.2 Mesh-Viewer

![Mesh-Viewer, XY-Schnitt in der Patch-Ebene](images/mesh_viewer.png)

**Mesh-Viewer, XY-Schnitt bei z = 1,6 mm.** Das Gitter erscheint als Linien, die Geometrie als Flächen: 75-mm-Board (blau), Patch mit den beiden Treppen-Fasen (orange), Port (rot), NF2FF-Box (violett gestrichelt) und Rechen-Domain (schwarz gestrichelt). Man sieht, wie die Zellen über dem Patch feiner werden und nach außen auf die maximal erlaubte Zellgröße wachsen. Der Schieber neben „Plane" legt den Schnitt, „Mesh grid" blendet das Gitter, „Cell sizes" färbt die Zellgrößen, „Overview" zeigt die 3D-Ansicht. Rechtsklick auf eine markierte Zelle öffnet die Reparatur-Aktionen aus §6.1. Der Plot nutzt die volle Tab-Breite und -Höhe (Legende im Bild); **Fit** setzt Zoom/Pan zurück, die Mesh-Zellen bleiben immer quadratisch (1:1) und die Geometrie wird nicht verzerrt, **Maximize** blendet das Log-Panel für die volle Fensterhöhe aus (Restore bzw. Tab-Wechsel stellt es wieder her), **Pop-out…** öffnet ein maximiertes eigenes Fenster. Beim **ersten** Öffnen des Mesh-Viewer-Tabs in einer Sitzung wird automatisch maximiert und eingepasst; spätere Besuche behalten das gewählte Layout. Beim Projektwechsel und beim Öffnen des Tabs wird ein mehr als 3× zu großer Alt-Zoom automatisch eingepasst; ein bewusster Zoom bleibt beim Mesh-Rebuild erhalten. Ist der Mesh-Viewer-Tab beim Laden eines Presets oder Projekts bereits offen, wird das neue Mesh sofort geladen bzw. gebaut; sonst passiert das beim nächsten Öffnen des Tabs.

Beim automatischen Mesh-Neuaufbau (Öffnen/Aktualisieren des Mesh-Viewers mit
veraltetem Mesh) läuft die echte easyMesh-Berechnung über denselben
Hintergrund-Worker wie **Build Mesh** statt synchron im GUI-Thread; das Log
zeigt „Building mesh in the background“, eine aktive Objekt-Hervorhebung wird
danach wieder fokussiert, und Fehler erscheinen im Log und im Tab **Mesh
Report**. So bleibt die Oberfläche auch bei großen PCB-Layouts bedienbar.

### 6.3 3D Design

Der Tab **3D Design** ist eine schreibgeschützte 3D-Inspektion des aktuellen
Projekts (VTK, ohne Feld-/Slice-/Playback-Steuerung). Er folgt dem Projekt
automatisch; Änderungen an Geometrie, Ports, NF2FF oder Materialien erscheinen,
sobald der Baum aktualisiert.

- **Szene:** **Geometry** (Boxen, Zylinder, Kugeln, Polygone, importierte
  STL-Meshes; pro Objekt Farbe/Transparenz/Sichtbarkeit aus dem Projekt sowie
  die Sichtbarkeits-Checkboxen der Geometrie-Gruppen aus dem Projektbaum),
  **Opacity** (global), **Mesh edges**, **Domain box**, **Ports** (aktive rot,
  inaktive grau) und **NF2FF box** (violett).
- **Mesh edges (Standard: aus):** Im normalen 3D-Design werden
  Dreiecks-/Tessellierungskanten der Oberflächen ausgeblendet, sodass
  Kupferflächen, Pours und importierte Netze als zusammenhängende, glatte
  Körper erscheinen (keine sichtbaren Linien zwischen den Segmenten). Die
  Option lässt sich im Scene-Panel über **Mesh edges** oder per Rechtsklick im
  Kontextmenü über **Mesh edges (triangle lines)** einblenden; die
  Pop-out-Ansicht übernimmt den Zustand. Der **High-contrast**-Modus
  (Rechtsklick → **High contrast objects**) zeichnet weiterhin seine helle
  Umrandung.
- **Auswahl:** Eine Prim-/Port-Zeile im Projektbaum umrandet das Objekt hier
  und im Mesh-Viewer gelb; ein zweiter Klick auf die Zeile schaltet die
  Hervorhebung um. Gruppen-Überschriften heben kein Einzelobjekt hervor.
- **Ansichten/Werkzeuge:** View-Combo (isometrisch/Achsen), **Fit**,
  **Pop out** und **AppCSXCAD** (wenn ein CSX gebaut ist); das
  Rechtsklick-Menü enthält Achsen/Lineal, Koordinatenoptionen, Tape-Maß und
  High-Contrast.

---

## 7. Auswertung

![S-Params](images/sparams_viewer.png)

**S-Params.** Smith-Chart, |S| dB, Phase, VSWR; Marker per Klick, "Go to S-min" springt auf das Resonanzminimum, "Pop out" löst den Plot in ein eigenes Fenster. Die Markerliste zeigt für jede markierte Frequenz die Werte aller sichtbaren Traces aller geladenen Dateien. **Files & traces:** Bis zu vier Dateien; **Add…** öffnet eine Häkchenliste (Browse… für einen anderen Ordner), **Remove** entfernt die ausgewählte Datei. Jede Datei lässt sich aufklappen; jeder Trace hat sein eigenes **Smooth %** (Doppelklick auf die Zelle, 0 = Rohdaten; Mausrad über der Zelle ändert in 0,1-%-Schritten). Klick auf eine Trace-Zeile aktiviert sie; Häkchen blenden jeden Trace/jede Datei aus, auch die aktive. Die Markerliste zeigt alle sichtbaren Traces aller geladenen Dateien; **Smooth all visible…** setzt einen Wert (0,1-%-Schritte) für alle sichtbaren Traces. |S| in dB und Phase werden getrennt gemittelt, damit eine schnell drehende Phase (Kabel-/Delay-Welligkeit) den Pegel nicht auslöscht. Rechtsklick auf eine Datei → **Set as reference**; Delta vergleicht die aktive Datei mit ihr, die anderen Dateien werden im Delta-Modus ausgeblendet. Port-Mapping und Vergleichs-Exporte bleiben erhalten. **Zoom/Pan** über die Werkzeugleiste; solange Zoom oder Pan aktiv ist, setzen Klicks keine Marker. Marker hinzufügen, ausblenden, löschen oder leeren behält den aktuellen Zoom.


1. **S-Params Viewer**
   - S11 / S21, dB, Phase
   - Marker: Frequenz plus S, Γ, Z/Y, VSWR, RL für jeden angehakten Trace
   - Smith-Chart: Z- und Y-Marker
   - **Export…** / Rechtsklick → Export S-parameters: Touchstone (.sNp),
     CSV (Frequenz + jedes Sij als dB/Phase/Real/Imaginär) und ASCII-Tabelle;
     der Dateiname folgt der aktuell geladenen S-Parameter-Datei
   - **Compare ▾ → Open reference file…** lädt eine zweite Touchstone- oder
     `sparams.json`-Datei als gestrichelte Vergleichsspur (z. B. aus einem
     früheren Lauf oder einem anderen Projekt). **Delta** zeichnet die Differenz
     zum aktuellen Lauf, die Markerliste zeigt zusätzlich Referenzwert und Δ dB.
     Verglichen wird nur der gemeinsame Frequenzbereich; die Referenzimpedanz
     wird auf die aktuelle Z0 umgerechnet. **Compare ▾ → Previous committed
     run** bzw. **Simulation → Compare with previous run** nimmt den neuesten
     festgeschriebenen Lauf vor dem aktiven; **Simulation → Run history… → Use
     as S-param reference** erlaubt jeden anderen Lauf, ohne den aktiven Run zu
     wechseln. In der Liste **Scan…** lädt ein Rechtsklick eine Datei als
     aktuellen Lauf oder über **Use as reference** als Vergleichsspur.
     **Compare ▾ → Port mapping…** ordnet die aktuellen Ports den Referenzports
     zu (bei unterschiedlicher Portzahl oder anderer Reihenfolge); die Zuordnung
     wird mitgespeichert. **Compare ▾ → Show reference / Clear reference** blendet
     die Spur aus oder verwirft sie. **Export… → Comparison CSV** schreibt
     aktuelle/referenzierte Werte und Δ-Spalten, **Comparison report** eine
     Zusammenfassung mit max/RMS ΔdB, Frequenz bei max, ΔPhase und max|ΔS|. Die
     gewählte Referenz wird im Projekt gespeichert und beim Öffnen
     wiederhergestellt.
2. **Pop-out S-Graph** — Plot in Extra-Fenster
3. **Antenna**-Tab / **Simulation → Antenna Pattern Viewer** — NF2FF-Fernfeld:
   3D-Polar des Gewinns, 2D-Polarschnitte (E/H-Ebene), Direktivität/Gain/η
   über Frequenz; **Pop-out Antenna Graph** = Extra-Fenster; der aktive Run
   hält Feld-Dumps unter `work/<projekt>/runs/<run-id>/fields/` (S-Parameter in
   `.../sparams/`, NF2FF in `.../nf2ff/`).
   **Polarization…** (Button im Antenna-Tab) zeigt Größen aus demselben
   NF2FF-Ergebnis — ohne neuen Lauf: **Axial Ratio** (dB, Drehsinn
   RHCP/LHCP, Tilt; linear → „linear") und **Phase Center** (Δx/Δy/Δz in mm
   plus RMS des Phasen-Fits) relativ zum NF2FF-Boxmittelpunkt. Der
   Phase-Center-Wert ist eine Schätzung für einen klaren Hauptstrahl; passt
   der Fit nicht, steht „—" mit „phase not well-defined". Details:
   F1 → „Polarization & Phase Center".
4. **2-Port (S2P)** — ein FDTD-Lauf misst **eine** Spalte der S-Matrix (für 2 Ports:
   S11 + S21). Weitere Spalten brauchen weitere Läufe mit anderem erregtem Port
   (`excite_port` umschalten); die JSON-Ergebnisse werden danach zusammengeführt —
   Beispiel: `examples\run_pcb_filter_example.py`.
   Nicht gemessene Einträge bleiben leer (NaN) in `sparams.json`, die Touchstone-Datei
   (`.s2p`) entsteht erst, wenn die Matrix vollständig ist.
5. **Field Viewer** — 3D-Ansicht der Felddumps (F1 für die Hilfe). Die
   Vektor-Pfeile („Vectors") **ersetzen** die farbige Felddarstellung
   (ParaView-Stil), damit keine opake Schnitt-/Oberflächenebene die Pfeile
   verdeckt; mit „field below" läßt sich die Überlagerung wieder
   einschalten. Beim manuellen Durchschalten einer Serie meldet die
   Schritt-Anzeige, wie viele Pfeile sich gegenüber dem vorigen Schritt gedreht
   haben — damit ist sofort sichtbar, ob die Pfeile dem Feld wirklich folgen.
   Bei ausgeschaltetem „same length" zeigt die Pfeillänge die Amplitude; die
   Referenz wird einmal über die ganze Serie gemessen, die Längen sind also
   von Bild zu Bild vergleichbar.
   Der Export schreibt zusätzlich eine ParaView-Collection (`<dump>.pvd`) neben
   die Schritt-Dateien, damit die ganze Serie in ParaView aus einer Datei läuft
   — siehe §12.5.

### 7.1 Antenna-Tab in Bildern

![Antenna-Tab, H-Ebene](images/antenna_tab_polar.png)

**Antenna-Tab, H-Ebene.** Links die gefundenen NF2FF-Ergebnisse und der Details-Block (Dmax, Gmax, η, Prad, Raster), rechts der Polarschnitt mit dBi-Ringen. Rechtsklick auf den Plot öffnet das Analyse-Menü (HPBW, Vor-Rück-Verhältnis, Marker, Pop-out). Beispiel: der 2,45-GHz-Patch aus §2.2.

![Axial-Ratio-Schnitt](images/antenna_ar_cut.png)

**Plottyp „Axial Ratio (theta cut)".** AR über θ bei wählbarem Azimut (Wähler „AR φ" in der Plot-Toolbar, 0…315°). Das grüne Band ist der Bereich AR ≤ 3 dB; Punktlinie und Text nennen die größte Auslenkung ab Boresight, die diese Grenze noch einhält. Beispiel: GPS-L1-Patch bei 1,57542 GHz — 1,70 dB bei θ = 0°, ≤ 3 dB bis θ = 62°. Beim linear polarisierten 2,45-GHz-Beispiel liegt der AR durchgehend über 10 dB; dort taugt der Schnitt nur als Kontrolle.

![3D-Muster](images/antenna_3d_pattern.png)

**3D-Muster.** VTK-Renderer mit feiner Kugel, Gouraud-Schattierung, echter Key-/Fill-/Rim-Beleuchtung, MSAA/FXAA, Skalarleiste und Orientierungsmarker; ohne OpenGL wird auf die Matplotlib-3D-Ansicht zurückgefallen. Das 3D-Muster lässt sich als eigenes VTK-Fenster herauslösen; Freq, Cmap, Feld, dBi-Fenster, Kamera und Zoom werden synchron gehalten. 2D-Plots nutzen weiterhin das Standard-Pop-out. Die drei Raumrichtungen sind mit x/y/z beschriftet. Der Radius ist auf das dBi-Fenster normiert (Regler „dBi min" in der Toolbar), die absoluten Werte liefert die Farbskala rechts. Navigation: linke Maustaste dreht, mittlere Maustaste verschiebt, Mausrad oder +/− zoomt; Rechtsklick öffnet den Analyse-Dialog. Im 3D-Modus setzt Home Ansicht und Zoom zurück, die Diskette exportiert ein hochauflösendes PNG; die Matplotlib-Pan/Zoom/Subplot/Customize-Buttons sind dort ausgeblendet.

![Polarization-Dialog](images/polarization_dialog.png)

**Dialog „Polarization…".** Eine Zeile pro Frequenz mit AR am Strahlmaximum, Drehsinn, Tilt, Peak-Richtung und Phasenzentrum (Δx/Δy/Δz, RMS). Die Kopfzeile nennt Anzahl der Punkte, Anteil mit AR ≤ 3 dB und die vorkommenden Drehsinne. „phase not well-defined" heißt: der Phasen-Fit ist für dieses Muster nicht belastbar.

### 7.2 Feldbild

![E-Feld im Substrat](images/e_field_slice.png)

**|Et| im Substrat, Schnitt aus dem Felddump Et_substrate (2,45-GHz-Beispiel).** Zwei Maxima links und rechts der Mitte, dazwischen die Moden-Null. Die Achsen stehen in Metern, die Farbskala in V/m. Solche Schnitte schreibt das Postprocessing als PNG neben den Dump (`work/<projekt>/fields/`). Die interaktive Ansicht bietet der Tab **Field Viewer**: Schnittflächen und Iso-Flächen, Vektorpfeile („Vectors") für die Feldrichtung, Serien-Playback über die Zeit- oder Frequenzschritte, Export als VTK-Serie inklusive ParaView-Collection (`<dump>.pvd`) und als MP4/GIF.

Aufbau: oben die Aktionsleiste (`Open`, `Export ▾`, `Video`, `Pop out`, `Reset view`), links das einklappbare Display-Panel mit **Data**, **Slice / Iso**, **Colour** und **Vectors**, unten die Playback-Leiste. Der Slice-/Iso-Block erscheint nur bei den passenden Darstellungen; die Export-Details (per-step, step stride) liegen im `Export ▾`-Menü. Unter `Settings` → **Viewer settings** → **Field Viewer…** → Tab **Viewer** → **Layout** ist wählbar: **B** = Panel fest links, **C** = Minimal-Ansicht mit `Display…`-Popup.

Drei Schalter erweitern die Ansicht in Richtung ParaView:

| Schalter | Wirkung |
|----------|---------|
| **3 planes** | zeigt die X-, Y- und Z-Schnittfläche gleichzeitig; die gewählte Achse folgt dem Schieber, die beiden anderen schneiden durch die Mitte ihres Bereichs |
| **Contours** | legt 2…24 Iso-Linien des gewählten Arrays auf die Schnittflächen |
| **Streamlines** | zeichnet Feldlinien durch das Volumen (`vtkStreamTracer`, als Röhrchen), eingefärbt vom Feldwert; Start ist eine Seed-Ebene durch die Mitte |

Die Stromlinien brauchen ein Vektor-Array mit drei Komponenten. Der VTK-Export schreibt es als `field`, sobald der Dump xyz-Komponenten enthält — genau dann ist der Schalter aktiv. Ein Dump, der nur den Betrag speichert, lässt ihn ausgegraut, und der Tooltip nennt den Grund.

Unter `Settings` → **Viewer settings** → **Field Viewer…** liegen alle Field-Viewer-Defaults in den Tabs **Colours** (Farben/Deckkraft), **Viewer** (Layout, Auto-play, Standardansicht, Vektorpfeile) und **Colour Scale** (Farbskala, Farbleiste und Titel); dazu kommt **Mouse** für die 3D-Navigation. Die **Farbskala** bietet Colormap (jet, turbo, viridis, plasma, inferno, magma, coolwarm, rainbow, grayscale), **Reverse the colours**, Anzahl der **Colour steps** (256 = weicher Verlauf, bis 2 = diskrete Farbbänder) und eine Live-Vorschau. Die Einstellung wirkt sofort auf Fläche und Farbleiste und wird gespeichert; der Default bleibt die klassische Blau-nach-Rot-Tabelle. Die Zahlen-Grenzen bleiben im Viewer (`Auto`, `min`, `max`, `Log scale`). Der Farbleisten-Titel wird unter **Colour bar title** eingestellt: links neben oder über dem Balken, mit X/Y-Position (normierte Viewport-Koordinaten), Textgröße und Drehwinkel. Der Balken selbst hat unter **Colour bar** X/Y-Position, Breite/Höhe, Schriftart (Arial/Times/Courier) und Label-Schriftgröße. **Preview** wendet die Einstellungen ohne Speichern auf den Viewer an; **Cancel** stellt den vorherigen Zustand wieder her, **Save** übernimmt sie.

Unter `Settings` → **Viewer settings** liegen die getrennten Einträge
**Field Viewer…**, **3D Design…**, **3D Antenna Pattern…** und
**Mesh-Viewer…**. Jeder Eintrag öffnet einen eigenen Dialog mit den Farben und
Effekten des jeweiligen Viewers (der Mesh-Viewer zusätzlich
Critical-Cell-Schwellwert sowie Farbe und Deckkraft des
3D-Design-Mesh-Gitters):
**Field Viewer** (Hintergrund, Geometrie-Ghosts, Kanten, X/Y/Z-Achsen und
Ruler, Feldrahmen, Farbleisten-Text; **Geometry opacity** und
**Surface transparency**), **3D Design** (Hintergrund, Achsen,
Domain-/NF2FF-/Port-Rahmen, Selektionsumriss; **Geometry opacity** und
**Overlay transparency**) und **Antenna Pattern 3D** (Gradienten-Hintergrund,
Referenzgitter, Wireframe, Peak-Marker, Farbleiste, Titel,
Orientierungsachsen; **Surface opacity**, **Wireframe transparency** und
**Grid transparency**). **Field Viewer…** enthält zusätzlich die Tabs
**Viewer**, **Colour Scale** und **Mouse**. Jeder Dialog hat einen
**Reset … to defaults**-Knopf;
**Preview** wendet die Palette ohne Speichern auf die offenen Viewer und deren
Pop-outs an, **Cancel** stellt den Ausgangszustand wieder her, **Save**
speichert sie in `app_settings.json`. Die 2D-Mesh-Viewer-Farben und das
3D-Design-Mesh-Gitter liegen jetzt unter
**Viewer settings → Mesh-Viewer…**.

![Magic Tee 10 GHz](images/field_viewer_magic_tee.png)

**3 planes, Contours und Streamlines an einem Magic Tee (WR-90, 10 GHz).** Netz 0,75 mm, 149 000 Dump-Punkte, logarithmische Farbskala. Das helle Band ist der Knoten, an dem sich die Welle auf die beiden Arme aufteilt.

---

## 8. Workflow-Checkliste (Antenne 2,45 GHz)

- [ ] FreeCAD: `gnd`, `substrate`, `patch` in mm
- [ ] Ports in FreeCAD: `PORT_in1_start` / `PORT_in1_stop` (optional, empfohlen)
- [ ] Export: `.step` (oder `.fcstd` mit Ports)
- [ ] GUI: **New Project**
- [ ] Mesh: 2,2–2,7 GHz, target 2,45e9, unit mm
- [ ] **Import Geometry…** → STEP / FCStd
- [ ] **Geometry → Add → Assignment…** Substrat (dielectric) + copper
- [ ] **Geometry → Add → Port…** lumped 50 Ω am Feed (oder FreeCAD-Ports prüfen)
- [ ] **Fit NF2FF to Geometry** + enabled
- [ ] **Save…**
- [ ] **Build Mesh** → **Run Simulation**
- [ ] **S-Params Viewer** → S11-Minimum nahe 2,45 GHz

---

## 9. Häufige Probleme

| Problem | Ursache / Lösung |
|---------|------------------|
| Import macht nichts bei STEP | FreeCADCmd-Pfad in Settings prüfen |
| Port fehlt oder falsch | start/stop nicht auf Kante des Patches |
| S11 schlecht | Feed-Lage, Patchmaße, Mesh zu grob, max_timesteps zu niedrig |
| Material falsch | Assignment fehlt; Default ist copper/PEC |
| FreeCAD startet nicht | Settings **FreeCAD GUI** (`FreeCAD.exe` neben `FreeCADCmd`) |
| Export ohne STL | In FreeCAD exportieren / FreeCAD… → Export CAD… |
| Sim bricht ab / leere S-Params | Mesh/Port prüfen; Log-Pfad `work\<Projekt>\` |
| `[ERROR] port_alignment … is not on a mesh line` | Port-Koordinate lag auf keiner Gitterlinie (z. B. Klick im Port-Modus). Die GUI setzt die Port-Koordinaten inzwischen selbst als Gitterlinie (nahe Zwischenlinien werden verschoben, „port alignment: …" im Mesh-Log); nur direkt an einer Metallkante bleibt ein Versatz < 15 % einer Zelle (Warnung `port_snapped`). Nach dem Update **Build Mesh** erneut ausführen. |
| `AssertionError` in `openEMS.Run` | `project_run.py` hat relative Pfade (`WORK_DIR=…`) → Skript neu erzeugen (Pfade werden absolut gespeichert) |
| Warnung `outside the field domain` | Dump/NF2FF-Box zu klein → **Fit NF2FF to Geometry**; das Skript warnt und klemmt die Box in den FDTD-Bereich |
| Domain (schwarzer Rahmen) zu groß/klein | **Air margin** in Sim Params → Boundary conditions (auto = λ/4 bei Stop-Frequenz, sonst mm-Wert für alle Flächen) → danach **Build Mesh** + **Fit NF2FF** (siehe 5.6) |
| S11 flach bei ≈ 0 dB, Prad ≈ 0 | Port kurzgeschlossen — bei der Yagi der Boom: Preset setzt `gfrp` (Dielektrikum, Assignment `boom`) mit Priorität 5, also unter dem Lumped-Port (15), nicht `copper` |
| Eigenes Skript nach dem Run „weg" | `project_run.py` wird bei jedem Run neu erzeugt — deine Fassung liegt in `project_run_edited.py`; die GUI fragt vorher (neu erzeugen oder Skript so ausführen) |
| Bei 2-Port fehlen S12/S22 | ein Lauf = eine Spalte → zweiter Lauf mit anderem `excite_port`, danach zusammenführen (`examples\run_pcb_filter_example.py`) |

---

## 10. Tipps

- **Preset zuerst:** Patch/Yagi-Preset testen, dann eigene FreeCAD-Geometrie importieren.
- **Deutliche Objektnamen** in FreeCAD (`patch`, `gnd`, `via`) — erscheinen als Primitive-Namen.
- **STEP-Import:** Tessellation-Deflection ~0,1 mm; für feine Pins kleiner wählen.
- **FreeCAD-Export-Helper (CLI):**  
  `examples\freecad_export_for_openems.py` (FreeCADCmd mit `FREECAD_SOURCE` / `FREECAD_OUT_DIR`)
- Nach Materialänderung **Build Mesh** erneut ausführen.
- **Skript-Änderungen über „Script…"** machen — dann sichert der nächste Run deine
  Fassung automatisch nach `project_run_edited.py` und fragt, ob neu erzeugt oder so
  ausgeführt werden soll.
- **2-Port-Beispiel (Filter):** `Preset: PCB Filter…` in der GUI oder
  `examples\run_pcb_filter_example.py` — beide S-Matrix-Spalten, fertiges `sparams.s2p`.
- **2-Port-Beispiel (Bandpass 5,6 GHz):** `Preset: PCB Bandpass (5.6 GHz)…` oder
  `examples\run_pcb_bandpass_example.py` — 5 offene λ/2-Stubs auf Teflon,
  |S11| < −10 dB von 4,90–6,45 GHz, fertiges `sparams.s2p`.
- **2-Port-Beispiel (Hairpin-Bandpass 2,4 GHz):** `Preset: PCB Hairpin Bandpass
  (2.4 GHz)…` oder `examples\run_pcb_hairpin_example.py` — 5 gefaltete
  λ/2-Resonatoren auf RT/duroid 6010 (εr 10,2, 1,27 mm), kompakt (~25 mm lang),
  ohne Vias, fertiges `sparams.s2p`.

---

## 11. Pfade & Tools (Referenz)

| Zweck | Pfad |
|-------|------|
| GUI starten | `app\main.py` |
| FreeCADCmd | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCADCmd.exe` |
| FreeCAD GUI | `c:\FreeCAD_1.1.4-Windows-x86_64\bin\FreeCAD.exe` |
| openEMS (GUI-Vorschau) | `c:\openEMS` (0.0.36) |
| openEMS (Simulation, empfohlen) | `C:\openEMS-0.37` (0.37.0), Python `C:\openEMS-0.37\venv313\Scripts\python.exe` |
| Work-Verzeichnis | `work\` |
| Export-Skript | `examples\freecad_export_for_openems.py` |
| Port-Marker Demo | `examples\freecad_add_port_marks.py` |
| Dipol + Ports | `examples\freecad_dipole_ports.py`, `examples\run_dipole_ports_example.py` |
| FreeCAD-Port-Anleitung | `docs\FREECAD_PORTS_DE.md` |
| Yagi-Beispiel | `examples\freecad_yagi_model.py`, `work\yagi_antenna\` |
| Smoke-Tests | `tests\freecad_gui_smoke.py`, `tests\freecad_mesh_smoke.py`, `tests\port_marks_smoke.py`, `tests\dipole_ports_smoke.py` |

---

## 12. Export & Austausch (CAD, CST, ParaView)

Vier Ausgabewege sind für den Datenaustausch gedacht: **STEP** (Geometrie),
**Gitter-JSON** (Mesh-Linien), **Touchstone** (S-Parameter) und **VTK**
(Felddaten). Die ersten drei liest ein anderer Solver wie CST Studio Suite
direkt; VTK ist das neutrale Format für Felder.

### 12.1 STEP — Geometrie nach CAD / CST

**File → Export STEP…**

- Exportiert wird die *effektive* Geometrie, also genau die Primitives, aus
  denen auch das Simulationsskript gebaut wird: analytische Boxen, Zylinder,
  Kugeln und extrudierte Polygone sowie alle importierten Dreiecksnetze.
  Importiertes STEP/FCStd kommt dabei **tesselliert** an (nicht als originales
  BREP) — der Export zeigt, was openEMS tatsächlich rechnet.
- Ausgabe: **AP214 STEP in Millimetern**. Die Zeichnungseinheit aus
  *Mesh → Drawing unit* wird umgerechnet, es gibt also keine Einheiten-Raterei.
- **Objektnamen bleiben erhalten**: jedes Solid kommt in CST unter dem Namen an,
  den es im Mesh Viewer / Projektbaum hat (STEP-`PRODUCT`).
- Eine **null-dicke Metallfläche** (z. B. das `patch` des Patch-Presets) wird
  als **planare Fläche** geschrieben, nicht als degenerierter Solid — openEMS
  bläht sie erst nach dem Meshing auf 2 nm auf, was als CAD unbrauchbar wäre.
- **Geschlossene Netze** werden Solids, **offene Hüllen** bleiben Hüllen. Beides
  ist gültiges STEP und in CST materialisierbar.
- Nicht darstellbare Geometrie (Punkt, Linie, fehlendes Mesh) landet als Warnung
  im Log und wird übersprungen; der Rest der Datei entsteht trotzdem.
- Voraussetzung: **FreeCADCmd** (wie beim STEP-Import), Pfad unter *Settings*.

> Der FreeCAD-Dialog „Export CAD…“ ist die **Gegenrichtung** (FCStd/STEP →
> per-Object-STL + `openems_export.json` für den Importer), kein Geometrie-Export.

### 12.2 Gitter-JSON — identische Zellen in CST

**Mesh → Export grid (JSON)…**

Sowohl openEMS als auch der CST-Zeitbereichslöser rechnen auf einem
rechtwinkligen (hexaedrischen) Gitter. Gibt man CST dieselben Linienpositionen
(z. B. per `Mesh.SetLines`), laufen beide auf **identischen Zellen** — statt auf
zwei unabhängig vermaschten Modellen. Genau dort würden sich die Solver sonst
unterscheiden.

- Quelle ist die CSX des **Mesh Viewers**, also das Gitter, das wirklich gebaut
  wurde (keine Neuberechnung). Vorher „Build Mesh“.
- Alles in **mm**, plus Zellzahl, minimale/maximale Zellgröße und die
  FDTD-Domain. Zylindrische Netze exportieren `rho/phi/z`.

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

### 12.3 Mesh-Edits-Roundtrip mit dem P0-Toolkit

**Mesh → Export mesh edits (JSON)…** schreibt die manuellen ADD/REMOVE-Linien
pro Achse (mm) für `mesh-refine --edits-in`. **Import mesh edits (JSON)…**
übernimmt die P0-Empfehlungen (`mesh-refine --edits-out`) als manuelle Linien
und wendet sie sofort an; vorhandene Linien werden nicht doppelt eingefügt.

Das exakt gebaute Gitter lässt sich weiterhin mit **Export grid (JSON)…**
schreiben und im P0-Lauf mit `--grid-in` als Startgitter verwenden:

```powershell
python -m p0workflow mesh-refine modell.xml --axes xz `
  --edits-in gui_edits.json --edits-out p0_edits.json
```

Für den Studienlauf kombiniert P0 den CSX-Export und das Projekt-JSON zu
einem vollständigen openEMS-XML:

```powershell
python -m p0workflow setup-xml csx.xml --project project_copy.json --out base.xml
# project_copy.json oder die Projektdatei *.fcsim.json
```

Damit beginnt die Kette bei der GUI und läuft ohne GUI weiter:
`setup-xml` → `mesh-refine` → `converge run`.

### 12.4 CSX XML

**Mesh → Export CSX XML…** bzw. **Open in AppCSXCAD (3D)…**

Schreibt das komplette CSXCAD-Modell (Geometrie + Gitter, ohne Felddaten) für
AppCSXCAD oder ParaView — nützlich zur Kontrolle und zur Übergabe des Modells.

### 12.5 Felddaten — VTK, `.pvd`, MP4/GIF

**Simulation → Export field dumps to VTK…**

- Pro Dump eine statische Datei `<dump>.vtr` und — bei Zeitreihen — pro
  gespeichertem Schritt `<dump>_0000.vtr` … plus `<dump>.series.json`
  (Labels, Dateien, Zeiten/Frequenzen, Stride) für den eingebauten Viewer.
- Zusätzlich eine **ParaView-Collection `<dump>.pvd`**: in ParaView öffnen und
  die ganze Serie aus *einer* Datei abspielen. Der Slider-Wert ist die
  **physikalische** Schrittposition (Zeit bei TD-Dumps, Frequenz bei FD-Dumps),
  nicht der Schritt-Index. Die `.pvd` wird aus dem Sidecar neu erzeugt, wenn eine
  aktuelle Serie wiederverwendet wird — ältere Exporte werden so vollständig.
- **Inkrementell**: Ausgaben, die neuer als ihr Dump sind, werden
  wiederverwendet; ein zweiter Klick ist sofort fertig. Der Per-Step-Schalter
  schreibt die Serie (viele Dateien), `step_stride` behält nur jeden N-ten
  Schritt.
- Punktdaten: Skalar `magnitude` (aktiv) und bei xyz-Dumps der Vektor `field`
  (Realteil), in rohen openEMS-SI-Einheiten (E in V/m …).

**Simulation → Export field video (MP4)…** bzw. **Export field animation
(GIF)…** rendert die geladene Serie mit der aktuellen Field-Viewer-Ansicht
(fps aus *Settings*). Der „Video…"-Dialog bietet beide Formate; GIF braucht
nur Pillow. MP4 braucht ein **systemweit installiertes FFmpeg** (`ffmpeg.exe`
im `PATH`, oder `IMAGEIO_FFMPEG_EXE` auf die EXE setzen). Fehlt es, zeigt die
App einen Hinweis mit Download-Link; GIF funktioniert ohne FFmpeg. GIF ist
256-farbig und wird bei langen Serien groß.

### 12.6 Netzwerkdaten - Touchstone, CSV, ASCII

Der S-Params-Viewer schreibt **Touchstone** (`.s1p`, `.s2p`, …) - den Standard,
den CST und openEMS beide lesen - sowie **CSV** und **ASCII-Tabellen** über
**Export…** oder das Rechtsklick-Menü im Plot. CSV/ASCII enthalten die Frequenz
und jedes Sij als dB / Phase / Realteil / Imaginärteil. Der vorgeschlagene
Dateiname folgt der aktuell geladenen Datei (`reference_analytic.s2p` →
`reference_analytic.csv` bzw. `reference_analytic.s2p`).

Ein FDTD-Lauf misst **eine** Spalte der S-Matrix; die automatisch geschriebene
Touchstone-Datei entsteht erst, wenn die Matrix vollständig ist (Teilmatrizen
stehen nur in `sparams.json`). Für ein 2-Tor sind also beide
Erregungen nötig (`excite_port` umschalten, Ergebnisse werden zusammengeführt).

### 12.7 Bilder

Jeder Viewer (S-Params, Antenna, Field Viewer) exportiert **PNG**.

### 12.8 Übersicht

| Daten | Format | Richtung | Empfänger |
|---|---|---|---|
| Geometrie | STEP (mm) | raus | CAD, CST, FreeCAD |
| Gitterlinien | grid JSON (mm) | raus | CST-FDTD (Mesh.SetLines) |
| S-Parameter | Touchstone `.sNp` | raus / rein | CST, VNA, scikit-rf |
| S-Parameter | CSV / ASCII | raus | Excel, MATLAB, Skripte |
| E/H-Feldvolumen | VTK `.vtr` + `.pvd` | raus | ParaView |
| Vollmodell (CSX) | CSX XML | raus | AppCSXCAD |
| PCB-Layout | ODB++-Produktmodell (Ordner/ZIP/tar) | rein | openEMS-Primitive (optionales ODB++-Add-on) |
| CAD-Paket | Solidcraft-Handoff-Paket | rein | openEMS-Primitive/Ports (Solidcraft Import) |

### 12.9 Solidcraft — CAD nach openEMS

**Geometry → Import → Solidcraft Package…** liest ein Handoff-Paket aus
Solidcraft: `solidcraft_openems.json` plus **eine STL pro Body**, einen
**Exchange-Snapshot** (Schema 1) oder ein **STEP**-File. Das Manifest trägt
die EM-Semantik: Materialrollen, Ports, Frequenz, Ränder und Mesh-Hinweise.
Der Dialog zeigt Bodies/Materialien/Ports und bietet **Merge**,
**Replace geometry** und **Replace all** sowie eine wiederverwendbare
Zuordnung Solidcraft-Material → VisualopenEMS-Material (pro Projekt und
global gespeichert); ein Re-Import ersetzt nur die
Bodies/Ports desselben Pakets. Dielektrika ohne εr/tanδ werden abgelehnt,
nicht geraten. Für Box/Zylinder/Kugel/Polygon überträgt
`geometry.mode = "primitive"` die CSX-Parameter **ohne STL**; auch ein
Snapshot-Body aus genau einem solchen Feature (inkl. einfachem
Extrude-Polygon) wird exakt als Primitive importiert.
**File → Export Solidcraft Package…** ist der Rückweg (parametrisches
Manifest + `solidcraft_build.json` mit benannten `parameters.add`-Maßen).
Details und das Paketformat:
[`SOLIDCRAFT_IMPORT_DE.md`](SOLIDCRAFT_IMPORT_DE.md). Pakete
erzeugt `tools/solidcraft_export.py` (Snapshot, STEP oder STL pro Body).
`tools/solidcraft_sweep.py` variiert benannte Parameter eines
Snapshot-Pakets, importiert jeden Punkt und sammelt S-Parameter, CSV und
Plots; ohne `--run` wird nur geplant, mit `--resume` werden fertige Punkte
übersprungen. Im Importdialog listet der Tab **Ports** die Snapshot-Flächen:
eine Fläche wird zu einem Lumped-/MSL-/Hohlleiter-Vorschlag, zwei Flächen zu
einem Lumped-Port zwischen ihren Mittelpunkten. Ports lassen sich auch im
Solidcraft-Design speichern: als `com.visualopenems.ports`-Metadaten, als
`PORT_*`-Marker oder über das native Plugin **VisualopenEMS Ports**; der
Exporter löst sie beim Snapshot-Export auf.

### 12.10 Grenzen

- **STEP transportiert nur Geometrie** — keine Materialien, Ports oder
  Randbedingungen. Diese in CST über die erhaltenen Objektnamen zuweisen.
- **Kein Felddaten-Import**: openEMS-Dumps sind HDF5, CST exportiert eigene
  Formate. Verglichen wird über S-Parameter / Fernfeld oder über VTK in
  ParaView.
- Einheiten werden beim Export nach **mm** umgerechnet (STEP und Gitter-JSON);
  Touchstone bleibt in Hz. Quelle ist die Zeichnungseinheit aus *Mesh*.

---

## 13. Galerie

### 13.1 Geometrie, Mesh und Port-Platzierung

![3D-Design-Geometrie](images/VisualopenEMS_GUI_3D_Geometry_Viewer.jpg)

*3D Design: drehbare Geometrie mit Koordinatenlineal, Board-Umriss und
Objekt-Darstellung.*

![Mesh-Viewer YZ-Schnitt](images/VisualopenEMS_GUI_Mesh-Viewer_yz.jpg)

*Mesh Viewer: YZ-Schnitt durch ein Mehrlagenboard mit Gitter, Materialien,
Ports sowie Domain- und NF2FF-Box.*

![Mesh- und Port-Editor](images/VisualopenEMS_GUI_Mesh_Port_Editor.jpg)

*Mesh- und Port-Bearbeitung: Port direkt auf der Geometrie platzieren und
Portbox samt umgebenden Mesh-Zellen prüfen.*

### 13.2 Field Viewer

![Feldverteilung SDARS-Patch](images/FIeld-Viewer_DualFeed_SDARS_Patch.jpg)

*Feldverteilung über dem Dual-Feed-SDARS-Patch, fokussiert auf die strahlende
Patchfläche.*

![Field Viewer Dual-Feed-Patch](images/VisualopenEMS_GUI_Field-Viewer_DualFeed_SDARS-Patch.jpg)

*Field Viewer: 3D-Feldverteilung über dem Dual-Feed-SDARS-Patch.*

![Vivaldi-Feld 1](images/VisualopenEMS_GUI_3D-Field-Viewer_Vivaldi4.jpg)

*Field Viewer: Vivaldi-Feldschnitt mit Antennenstruktur und Feldbetrag.*

![Vivaldi-Feld 4](images/VisualopenEMS_GUI_3D-Field-Viewer_Vivaldi5.jpg)

*Field Viewer: Vivaldi-Feldansicht mit zusätzlichem Geometrie-/Ebenen-Overlay.*

![Feldvektoren](images/VisualopenEMS_GUI_Field_Viewer_Vectors.jpg)

*Field Viewer: Vektorpfeile auf einem Feldschnitt — Richtung und Stärke auf
einen Blick.*

### 13.3 Antennenmuster und Polarisation

![2D-Antennenmuster GNSS](images/VisualopenEMS_GUI_2D-Antenna-Pattern_GNSS-Patch.jpg)

*Antenna-Tab: 2D-E/H-Schnitt eines GNSS-Patch mit Polargitter, Markern und
Muster-Details.*

![3D-Antennenmuster SDARS](images/VisualopenEMS_GUI_3D-Antenna-Pattern_SDARS-Patch.jpg)

*Antenna-Tab: 3D-Gewinnmuster des Dual-Feed-SDARS-Patch mit dBi-Farbskala und
räumlicher Orientierung.*

![Axial Ratio Dual-Feed](images/VisualopenEMS_GUI_AxialRatio_DualFeed_SDARS-Patch.jpg)

*Axial Ratio über der Frequenz für den Dual-Feed-SDARS-Patch.*

![Axial Ratio Single-Feed](images/VisualopenEMS_GUI_AxialRatio_SingleFeed_GNSS-Patch.jpg)

*Axial Ratio über der Frequenz für den Single-Feed-GNSS-Patch inklusive
3-dB-Zirkularpolarisationsband.*

![Strahlungswirkungsgrad](images/VisualopenEMS_GUI_Radiated_Efficiency.jpg)

*Strahlungswirkungsgrad und Gewinn über der Frequenz aus dem geladenen
NF2FF-Ergebnis.*

### 13.4 S-Parameter

![S-Parameter Real/Imaginär/Phase](images/VisualopenEMS_GUI_S-Paramter_RE-Img-Phase.jpg)

*S-Params-Viewer: Real-/Imaginärteil und Phase über der Frequenz mit Markern;
dieselben Daten lassen sich als Touchstone, CSV oder ASCII exportieren.*
