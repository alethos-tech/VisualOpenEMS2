# VisualopenEMS MCP-Server — Prototyp

**Lauffähiger Prototyp mit vollständigem Tool-Katalog, Solver, Import und Auswertung**

Status: Phase 0, Phase 1 und die Phase-2-Tools für Import, Mesh, Sweep, Export, Setup-only, Read-only, Job-Persistenz, Touchstone-Auswertung, Live-Bridge und Knowledge-Suche implementiert und getestet
Stand: 11. Dezember 2026
Python: 3.11 (separate `.venv-mcp`)

---

## 1. Was läuft

Der Prototyp setzt Phase 0, Phase 1 und die wesentlichen Phase-2-Funktionen aus
`docs/MCP_INTEGRATION_DE.md` um. Er läuft headless, importiert kein Qt und
startet keine GUI. Ein vollständiges, nachvollziehbares Beispielprojekt steht
in `MCP_TUTORIAL_DE.md`.

| Werkzeug | Zweck | Status |
|---|---|---|
| `voems_template_list` | Vorlagen und Parameter listen | fertig |
| `voems_project_create` | Projekt aus Vorlage oder leer anlegen | fertig |
| `voems_project_open` | Projekt öffnen und aktivieren, optional live in der GUI | fertig |
| `voems_bridge_status` | Status der laufenden GUI-Bridge lesen | fertig |
| `voems_knowledge_search` | lokale OpenEMS-/VisualopenEMS-Doku durchsuchen | fertig |
| `voems_project_get` | Projektzustand lesen | fertig |
| `voems_project_patch` | strukturierte Änderung, standardmäßig als Vorschau | fertig |
| `voems_geometry_import` | STL/OBJ/STEP/FCStd/CST/Gerber/KiCad/ODB++ importieren | fertig |
| `voems_mesh_validate` | Preflight und optional easyMesh-Bau | fertig |
| `voems_mesh_refine` | Auto- oder manuelle Gitterlinien | fertig |
| `voems_simulation_run` | openEMS-Lauf starten oder Setup (CSX/Mesh) bauen | fertig |
| `voems_sweep_run` | Variablen-/Phasensweep als ein Job | fertig |
| `voems_solidcraft_sweep` | Solidcraft-Parametersweep planen oder als Job starten | fertig |
| `voems_job_status` | Status, Fortschritt, Log und Ergebnis lesen | fertig |
| `voems_job_cancel` | Lauf abbrechen | fertig |
| `voems_results_summary` | Report, S-Parameter und NF2FF zusammenfassen | fertig |
| `voems_results_export` | Touchstone/CSV/JSON/PNG/Report exportieren | fertig |
| `voems_diagnose_run` | Lauf deterministisch diagnostizieren | fertig |

Damit möglich:

- neues Projekt aus einer der sieben Vorlagen oder als leeres Projekt
- Öffnen und Aktivieren vorhandener Projekte, wahlweise schreibgeschützt
- Lesen und Ändern von Variablen, Materialien, Primitives, Ports, Mesh und Solver
- Änderungen mit Diff, Preflight und Revisionsprüfung
- Import von STL, OBJ, STEP/STP, FCStd, Mesh-Manifesten, CST-Paketen, Gerber/Excellon, KiCad-Boards und ODB++-Produktmodellen (optionales Add-on), optional kopiert ins Projekt
- strukturelle Mesh-Prüfung und easyMesh-Bau mit Critical Cells
- automatische Gap-Refine-Vorschläge und manuelle Gitterlinien
- echte openEMS-Läufe mit Status, Fortschritt und Abbruch
- persistente Job-Metadaten: abgeschlossene Jobs bleiben nach einem Serverneustart über die Job-ID erreichbar
- Variablen- und Phasensweeps als ein Job mit Punktstatus
- Commit des Laufs unter `<projekt>/runs/<run_id>/` und Aktualisierung des Ergebnis-Zeigers im Projekt
- `mode="setup_only"`: CSX und Mesh bauen, ohne den Solver zu starten, mit `csx.xml`, `setup.json` und `setup_report.txt`
- schreibgeschützte Projekte (`read_only=true`), bei denen alle schreibenden Tools mit `E_READ_ONLY` antworten
- Live-Bridge zur laufenden GUI: Status abfragen, Projekt mit `live=true` im Fenster öffnen und erfolgreiche Schreibvorgänge automatisch neu laden
- lokale, zitierte Knowledge-Suche über openEMS-/CSXCAD-Quellen und die VisualopenEMS-Dokumentation, ohne Netzwerk
- S-Parameter-Zusammenfassung pro Port, Transmission, VSWR und Trust-Verdict, auch aus reinen Touchstone-Läufen ohne `sparams.json`
- NF2FF-Gewinn, Richtung und Effizienz
- Export als Touchstone, CSV, JSON, PNG oder Report (auch pro Sweep-Punkt)
- automatisches Entfernen alter uncommitteter `setup_only`-Staging-Ordner beim nächsten Setup-Build
- deterministische Diagnose mit Beleg und anwendbaren Fix-Vorschlägen
- Lesen auch älterer flacher Läufe (z. B. `work/branchline_coupler`)

Noch nicht enthalten:

- kein automatisches Speichern von Live-Patches in der GUI (der Nutzer speichert dort selbst)
- keine vollständige Fernsteuerung aller GUI-Funktionen (die Bridge deckt Status, Öffnen, Reload, Snapshot und Projekt-Patches ab)
- keine Authentifizierung für HTTP/SSE oder Team-Betrieb
- keine automatische Fortsetzung eines Solver-Laufs nach einem Serverneustart

---

## 2. Installation

Der MCP-Server braucht eine eigene Umgebung. **Nicht** in die WinPython-
Umgebung der App installieren: Das MCP-SDK zieht neuere Versionen von
`pydantic`, `starlette`, `anyio` und `httpx` nach, die mit den dortigen
Paketen kollidieren können.

```text
cd C:\Users\istra\Documents\claude_ps\VisualOpenEMS
python -m venv .venv-mcp
.venv-mcp\Scripts\python -m pip install -r requirements-mcp.txt
```

Für Vorlagen, `level="build"` und die DLL-Erkennung zusätzlich die lokalen
openEMS/CSXCAD-Wheels und easyMesh installieren:

```text
.venv-mcp\Scripts\python -m pip install ^
  C:\openEMS\python\CSXCAD-0.6.3-cp311-cp311-win_amd64.whl ^
  C:\openEMS\python\openEMS-0.0.36-cp311-cp311-win_amd64.whl

.venv-mcp\Scripts\python -m pip install .\third_party\easyMesh4openEMS
```

Für die Tests:

```text
.venv-mcp\Scripts\python -m pip install pytest
```

Die Wheels müssen zu Python 3.11 passen (`cp311`). Bei einer anderen
Python-Version die passenden Wheels verwenden.

---

## 3. Starten

Direkt aus dem Repository:

```text
.venv-mcp\Scripts\python -m app.mcp --allow-root C:\EM\Projects
```

Oder über den Launcher:

```text
tools\visualopenems_mcp.bat --allow-root C:\EM\Projects
```

Ein Projekt kann direkt geöffnet werden:

```text
tools\visualopenems_mcp.bat --allow-root C:\EM\Projects ^
  --project C:\EM\Projects\patch_2g45\patch_2g45.fcsim.json
```

Wichtig:

- **MCP ist standardmäßig aus.** Zuerst in VisualopenEMS **Settings → MCP
  (AI control)** aktivieren; sonst beendet sich der Server mit Code 3.
  `--force` ist ein Entwicklungs-/Tutorial-Override. Während die GUI-Live-
  Bridge lauscht, zeigen ein rotes **MCP ACTIVE**-Badge und `[MCP ACTIVE]` im
  Fenstertitel sie an.
- `--allow-root` darf mehrfach angegeben werden.
- Ohne `--allow-root` gilt das aktuelle Arbeitsverzeichnis.
- Der Server schreibt Logs nach `stderr`. `stdout` gehört ausschließlich dem MCP-Protokoll; dort darf nichts anderes ausgegeben werden.
- `--log-level DEBUG` zeigt die MCP-Nachrichten und ist beim Einrichten hilfreich.
- Der Solver verwendet den in der App konfigurierten **Simulation Python** (`app_settings.json`). Ist dort kein gültiger Pfad eingetragen, antwortet `voems_simulation_run` mit `E_ENGINE`.
- Job-Metadaten landen standardmäßig unter `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`. Mit `--job-dir <ordner>` oder `VISUALOPENEMS_MCP_JOB_DIR` lässt sich der Ort ändern, mit `--no-job-persistence` die Persistenz abschalten.
- Die GUI schreibt ihre Bridge-Endpunkte nach `%LOCALAPPDATA%\VisualOpenEMS\gui-bridge.json`. Der MCP-Server findet sie automatisch; `--no-gui-bridge` deaktiviert die Erkennung.
- Transport: `--transport stdio` (Default), `http` (streamable HTTP unter `/mcp`) oder `sse` (unter `/sse`); `--host`/`--port` gelten für HTTP/SSE. HTTP/SSE haben keine eingebaute Authentifizierung und sollten auf `127.0.0.1` bleiben.

---

## 4. Client-Konfiguration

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

### Cursor und VS Code

`.cursor/mcp.json` beziehungsweise die MCP-Konfiguration des Clients:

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

Der Launcher setzt `PYTHONPATH` auf das Repository und startet die venv.
Dadurch funktioniert der Server unabhängig vom Arbeitsverzeichnis des Clients.

Falls ein Client `.bat`-Dateien nicht startet: `command` auf
`.venv-mcp\Scripts\python.exe` setzen, `args` auf
`["-m", "app.mcp", "--allow-root", "..."]` und `env` auf
`{"PYTHONPATH": "<Repository>"}`.

---

## 5. Werkzeuge

Alle Antworten haben dieselbe Hülle:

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

Fehler:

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

Wichtige Fehlercodes: `E_PATH_OUTSIDE_ROOT`, `E_PROJECT_NOT_FOUND`,
`E_PROJECT_EXISTS`, `E_TEMPLATE`, `E_SCHEMA`, `E_VALIDATION`, `E_CONFLICT`,
`E_PREFLIGHT`, `E_CONFIRMATION_REQUIRED`, `E_BUSY`, `E_ENGINE`, `E_MESH`,
`E_IMPORT`, `E_FORMAT`, `E_FREECAD`, `E_JOB_NOT_FOUND`, `E_JOB_FINISHED`,
`E_NO_RESULTS`, `E_RUN_NOT_FOUND`, `E_UNSUPPORTED`, `E_INTERNAL`.

### 5.1 `voems_template_list`

Read-only. Liefert die Vorlagen `patch`, `yagi`, `pcb_filter`, `pcb_bandpass`,
`hairpin`, `gps_patch` und `wr62` mit Parametern, Einheiten, Defaults und
Wertebereichen.

### 5.2 `voems_project_create`

Parameter: `project_dir`, `name`, `template`, `parameters`, `overrides`,
`set_active`, `live`.

Mit `live=true` öffnet der Server das neue Projekt zusätzlich im laufenden
GUI-Fenster, sofern die Bridge erreichbar ist und die GUI keine ungespeicherten
Änderungen, gestagten Ergebnisse oder laufenden Arbeiten hat.

Vorlagenparameter verwenden typischerweise **GHz, mm und Ohm**. Nach dem
Anlegen gelten für alle Projektfelder **mm und Hz**.

Ein leeres Projekt hat erwartungsgemäß Preflight-Fehler (kein aktiver Port,
keine Geometrie); das ist kein Fehler des Tools.

### 5.3 `voems_project_get`

Parameter: `path`, `sections`, `primitive_names`, `max_primitives`, `live`.

Default-Abschnitte: `meta`, `variables`, `ports`, `mesh`, `sim`, `results`.
Weitere Abschnitte: `materials`, `primitives`, `assignments`, `dumps`,
`nf2ff`, `boundary`, `sweep`, `notes`.

Ohne `path` wird das aktive Projekt verwendet. Ein Pfad öffnet und aktiviert
ein anderes Projekt. Mit `live=true` liest das Tool den ungespeicherten
In-Memory-Zustand der laufenden GUI; `data.live` enthält `source`, `dirty`,
`busy`, `signature` und `title`. Die GUI muss dasselbe Projekt geöffnet haben,
sonst kommt `E_GUI_PROJECT`.

### 5.4 `voems_project_patch`

Parameter: `operations`, `path`, `base_revision`, `dry_run`, `title`,
`summary`, `assumptions`, `risk`, `save`, `live`.

- `dry_run=true` ist der Default: Diff und Preflight, aber kein Schreiben.
- `dry_run=false` speichert atomar und liefert die neue Revision.
- `base_revision` erkennt externe Änderungen und liefert `E_CONFLICT`.
- Die Operationen sind all-or-nothing.
- `live=true` liest den ungespeicherten GUI-Zustand, wendet den Patch auf eine
  Kopie an und schreibt ihn bei `dry_run=false, save=false` zurück in die
  GUI-Erinnerung, nicht auf die Platte. Die GUI zeigt die Änderung als
  ungespeichert; der Nutzer speichert selbst.
- `live=true` benötigt `save=false`; mit `save=true` kommt `E_SCHEMA`.
- Zwischen Snapshot und Apply schützt eine Signatur vor konkurrierenden
  GUI-Änderungen (`E_CONFLICT`, wenn sich der Zustand geändert hat).
- Nach einem Live-Patch liest `voems_project_get` ohne `live=true` weiterhin
  die **Datei** auf der Platte; für den GUI-Zustand `live=true` verwenden.
- `save=false` ohne `live` bleibt headless nicht unterstützt (`E_UNSUPPORTED`).

Beispiel:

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

Parameter: `path`, `level`, `include_suggestions`, `target_frequency_hz`.

- `level="structural"`: schneller Preflight, keine Mesh-Erzeugung.
- `level="build"`: easyMesh-Bau in einem temporären Verzeichnis. Liefert `mesh.cells_total`, `mesh.timing`, `report_lines` und `suggestions` (Critical Cells). Es wird **kein** openEMS-Solver gestartet.
- `include_suggestions=false` unterdrückt die Critical-Cell-Liste.

### 5.6 `voems_simulation_run`

Parameter: `confirm`, `path`, `mode`, `threads`, `end_criteria`,
`max_timesteps`, `cleanup`, `commit`, `label`, `force`.

- `confirm=true` ist Pflicht; sonst `E_CONFIRMATION_REQUIRED`.
- Preflight-Fehler blockieren den Lauf, außer `force=true`.
- `mode="full"` startet den Solver und kehrt sofort mit `job_id` und `run_id` zurück.
- `mode="setup_only"` baut nur CSX und Mesh, startet keinen Solver und kehrt synchron zurück. Die Antwort enthält `run_dir`, `csx_xml`, `cells_total`, `timing`, `report_lines` und `committed`; im Run-Ordner liegen zusätzlich `setup.json` und `setup_report.txt`.
- Bei `setup_only` werden `threads`, `end_criteria`, `max_timesteps` und `cleanup` ignoriert (Warnung).
- `threads`, `end_criteria` und `max_timesteps` überschreiben bei `full` die Projekteinstellungen für diesen Lauf.
- `commit=true` (Default) committet einen erfolgreichen Lauf nach `<projekt>/runs/<run_id>/` und aktualisiert `project.results`. Bei `setup_only` lautet der Status dort `setup`.
- Mit `commit=false` bleibt ein `setup_only`-Ergebnis unter `<projekt>/staging/setup-.../` und wird nicht im Projekt referenziert. Vor dem nächsten `setup_only`-Build entfernt der Server automatisch alle alten `setup-*`-Staging-Ordner dieses Projekts (mit Warnung); der jeweils neueste bleibt bis dahin erhalten.
- `cleanup` wird in Phase 1 ignoriert (Warnung); Artefakte bleiben erhalten.
- Ein erfolgreicher Commit aktualisiert `project.results` und damit die
  Projekt-Revision; vor weiteren Patches das Projekt neu lesen.

### 5.7 `voems_job_status`

Parameter: `job_id`, `wait_s`, `include_log`, `log_lines`.

- `wait_s` ist ein Long-Poll von 0 bis 120 Sekunden.
- Liefert `state`, `progress` (Prozent, Timestep, Energie, Laufzeit, ETA), optional den Log-Auszug und bei Abschluss die Ergebniszusammenfassung.
- Zustände: `queued`, `running`, `cancelling`, `done`, `failed`, `cancelled`.
- Abgeschlossene Jobs werden im Zustandsverzeichnis des Servers gespeichert (Default `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`, überschreibbar mit `--job-dir` oder `VISUALOPENEMS_MCP_JOB_DIR`). Dadurch funktionieren `voems_job_status` und die Ergebniswerkzeuge mit `job_id` auch nach einem Neustart. Die letzten 200 Job-Datensätze bleiben erhalten.
- Lief ein Job beim Beenden des Servers noch, prüft der Server beim Start, ob der Lauf bereits unter `<projekt>/runs/<job_id>/` committet wurde. Dann wird der Job aus dem Run-Manifest wiederhergestellt (`done`, bei einem partiellen Sweep `failed`). Andernfalls wird er als `failed` mit dem Hinweis „Server restarted before the job finished“ markiert. Der Solver wird nicht fortgesetzt.
- `--no-job-persistence` schaltet die Persistenz ab; dann gelten wieder die reinen In-Memory-Jobs.
- Bei sehr kurzen Läufen druckt openEMS keine Zeitschritt-Zwischenzeilen; der Fortschritt springt dann am Ende auf 100 %.

### 5.8 `voems_job_cancel`

Parameter: `job_id`, `grace_s`.

- Bricht den Solver-Prozess ab und löscht den Staging-Ordner.
- Ein abgebrochener Lauf wird nicht committet und erscheint nicht als Ergebnis.
- Ist der Job bereits beendet — auch als persistierter Job nach einem Neustart —, kommt `E_JOB_FINISHED`.

### 5.9 `voems_results_summary`

Parameter: `path`, `job_id`, `run_id`, `frequency_range_hz`, `ports`,
`include_nf2ff`, `include_series`.

- Ohne `run_id`/`job_id`: aktiver Lauf, sonst letzter committeter Lauf, sonst ein älterer flacher Lauf im Projektordner.
- `run_id` hat Vorrang vor `job_id`.
- Liefert `verdict`, `trust`, `converged`, `facts`, `balance`, `match`, S-Parameter pro Port, Transmission, NF2FF und Artefakte.
- `frequency_range_hz` und `ports` filtern die S-Parameter-Auswertung.
- `include_series=false` ist Default; die vollständigen Daten stehen in `sparams.json`/Touchstone und `nf2ff.json`.
- Reine Touchstone-Läufe ohne `sparams.json` werden intern geparst (`.sNp`, RI/MA/DB, Hz bis GHz); Zusammenfassung, Diagnose und Export funktionieren damit auch ohne scikit-rf in `.venv-mcp`.
- Ein reiner `setup_only`-Lauf liefert `E_NO_RESULTS`; die Ergebniswerkzeuge brauchen einen Solver-Lauf. Der Mesh-Bericht steht in `<run_dir>/setup_report.txt`.

### 5.10 `voems_diagnose_run`

Parameter: `path`, `job_id`, `run_id`, `include_fixes`.

- Deterministische Diagnose ohne AI-Anbieter.
- Liefert `verdict`, `headline`, `issues` mit Belegen und Fix-Vorschlägen.
- Jeder Fix enthält `patch_operations`, die direkt an `voems_project_patch` übergeben werden können.
- Ohne Lauf werden nur Projektprüfungen ausgeführt (`verdict: unknown`).
- Ein `setup_only`-Lauf liefert `E_NO_RESULTS` mit Verweis auf `setup_report.txt`.

### 5.11 `voems_project_open`

Parameter: `path`, `set_active`, `read_only`, `live`.

- Öffnet eine Projektdatei oder einen Ordner mit genau einer `.fcsim.json`.
- `set_active=false` liest das Projekt, ohne das aktive Projekt zu wechseln.
- `live=true` öffnet das Projekt zusätzlich in der laufenden GUI. Die Bridge verweigert das Öffnen bei ungespeicherten Änderungen, gestagten Ergebnissen, laufender Simulation, laufendem Mesh-Bau oder offenem ModalDialog; das Tool bleibt dann erfolgreich und liefert eine Warnung mit dem Grund.
- `read_only=true` merkt sich das Projekt als schreibgeschützt. `voems_project_patch`, `voems_geometry_import`, `voems_mesh_refine`, `voems_simulation_run`, `voems_sweep_run` und `voems_solidcraft_sweep` antworten dann mit `E_READ_ONLY`, auch bei `dry_run=true`.
- Lesende Tools (`voems_project_get`, `voems_mesh_validate`, `voems_results_summary`, `voems_diagnose_run`, `voems_results_export`) bleiben erlaubt.
- `read_only=false` hebt den Schutz wieder auf; neu angelegte Projekte sind nie schreibgeschützt.

### 5.12 `voems_geometry_import`

Parameter: `source_path`, `path`, `format`, `options`, `dry_run`.

- Formate: `auto`, `stl`, `obj`, `step`/`stp`, `fcstd`, `json` (Mesh-Manifest), `cst` (Paketordner/-ZIP), `gerber` (Ordner/ZIP/Einzeldatei), `kicad` (`.kicad_pcb`) und `odbpp` (ODB++-Produktmodell-Ordner/-ZIP/tar mit `matrix/matrix`; Aliase `odb++`, `odb`; Ordner/ZIPs werden automatisch erkannt, für tar/tar.gz `format="odbpp"` angeben). ODB++ nutzt das optionale Add-on unter `plugins/odbpp` neben der EXE (bzw. `addons/odbpp` im Quell-Checkout) und die `OdbppSpec`-Optionen des Projekts, darunter `cutout_bounds_mm` (`[x_min, y_min, x_max, y_max]` in ODB++-Original-mm, Y-up), `selected_copper_layers`, `copper_mode` (`sheet`/`prism`/`mesh`), `auto_mesh_threshold` (Default 1500 Dreiecke) und `auto_mesh_max_primitives` (Default 128 Teile; `0` deaktiviert jeweils den Auslöser).
- `options.material` (Default `copper`), `options.priority` (Default 10),
  `options.replace`, `options.copy_into_project` (Default `true`),
  `options.linear_deflection` (Default 0.15).
- `dry_run=true` ist Default: Objekte, Bounding-Boxen und Preflight als
  Vorschau, ohne das Projekt zu verändern.
- `replace=false` lehnt Namenskollisionen mit `E_VALIDATION` ab;
  `replace=true` aktualisiert vorhandene Primitives und Assignments.
- STEP/FCStd werden über `FreeCADCmd` tesselliert; STL/OBJ werden direkt
  geladen. `copy_into_project` kopiert die Quelle nach `<projekt>/geometry/`.
- Nicht implementierte Optionen (`unit`, `flip_y`, `include_materials`,
  `include_ports`, `suggest_ports`) werden mit Warnung ignoriert.
- `json`-Manifeste kopieren die referenzierten STL/OBJ-Dateien aus demselben
  Ordner mit.
- CST liest das dokumentierte Exportpaket (`manifest.json` + STL), nicht den
  propriären `.cst`-Container. Gerber/Excellon benötigt `gerbonara`; KiCad
  liest `.kicad_pcb` inklusive Stackup. Bei diesen Formaten gewinnen die
  Materialien und das Stackup der Quelle; `material`/`priority`/
  `linear_deflection` werden ignoriert.

### 5.13 `voems_mesh_refine`

Parameter: `path`, `mode`, `lines`, `replace`, `dry_run`, `include_ports`,
`max_gap_mm`, `lines_per_gap`.

- `mode="auto"`: baut das easyMesh-Gitter, sucht Metall-/Port-Gaps und
  übernimmt die Vorschläge als manuelle Gitterlinien.
- `mode="manual"`: übernimmt `lines` (`{"x": [...], "y": [...], "z": [...]}`
  in mm).
- `replace=true` verwirft vorhandene manuelle Linien zuerst; sonst werden sie
  ergänzt.
- `dry_run=true` ist Default und liefert `added`, `line_count`,
  `manual_mesh_lines` und die Vorschläge ohne zu speichern.
- `max_gap_mm` (Default 2.0) und `lines_per_gap` (Default 3) steuern die
  automatische Suche.
- Ein angewendeter Refine setzt `requires_rebuild=true`; der nächste
  Mesh-Bau oder Lauf verwendet die neuen Linien.

### 5.14 `voems_sweep_run`

Parameter: `confirm`, `path`, `target_kind`, `target`, `values`, `full_smatrix`,
`collect_nf2ff`, `collect_fields`, `stop_on_error`, `commit`, `label`, `force`.

- `confirm=true` ist Pflicht.
- `target_kind="variable"` sweept eine benannte Variable, `target_kind="port_phase"` die Anregungsphase eines aktiven Ports.
- `values` ist die explizite Werteliste.
- `full_smatrix=true` führt pro Punkt eine Anregung pro Port aus und merged die S-Matrix; `collect_nf2ff` sammelt Fernfelddaten.
- `stop_on_error=true` bricht nach einem fehlgeschlagenen Lauf ab.
- Ein erfolgreicher Sweep wird als **ein** Run mit `sweep.json` committet.
- Der Job läuft asynchron; `voems_job_status` liefert Punkt- und Schrittstatus.

### 5.15 `voems_solidcraft_sweep`

Parameter: `confirm`, `package`, `path`, `design`, `points`, `parameters`,
`setup_only`, `collect_nf2ff`, `collect_fields`, `stop_on_error`, `tolerance`,
`label`.

- `package` ist ein Solidcraft-Snapshot-Handoff-Paket; `path` ist das
  Basisprojekt.
- `parameters={"L": [10, 12, 14]}` erzeugt ein kartesisches Raster;
  `points=[{"L": 10, "W": 5}, ...]` übergibt explizite Punkte.
- `confirm=false` liefert nur die Punkteliste (`requires_confirmation=true`);
  es wird kein Solver gestartet.
- `confirm=true` startet einen asynchronen Job; `voems_job_status` pollt ihn.
- `setup_only=true` exportiert und importiert alle Punkte ohne Solver und
  behält den Staging-Ordner zur Prüfung.
- Ergebnisse: `sweep.json`, `sweep.csv`, `sweep.png`, `sweep_summary.json`,
  `plots/point-NNN.png` und `touchstone/point-NNN.sNp`.
- Grenze: ein Lauf pro Punkt mit dem im Manifest angeregten Port; eine
  vollständige Mehrport-S-Matrix pro Punkt ist noch nicht automatisiert.

### 5.16 `voems_results_export`

Parameter: `path`, `job_id`, `run_id`, `format`, `output_dir`, `basename`.

- Formate: `touchstone`, `csv`, `json`, `png`, `report`.
- Ohne `output_dir` wird `<run>/exports` verwendet; ein expliziter Ordner muss innerhalb einer erlaubten Wurzel liegen.
- Bei einem Sweep wird jeder Punkt separat exportiert (`<basename>_p000`, `<basename>_p001`, ...).
- `report` kopiert `report.txt`/`report.json` bzw. `sweep_report.txt`/`sweep.json`.
- `png` benötigt `matplotlib` in `.venv-mcp` (in `requirements-mcp.txt` enthalten).

### 5.17 `voems_bridge_status`

Keine Parameter. Read-only.

- Meldet `connected`, `active_project`, `project_id`, `title`, `dirty`, `staged_results`, `busy`, `pid` und `version` der laufenden GUI.
- `connected=false` ist kein Tool-Fehler; die MCP-Arbeit läuft dann headless weiter.
- Die Bridge lauscht nur auf `127.0.0.1`; Port und Token stehen in `%LOCALAPPDATA%\VisualOpenEMS\gui-bridge.json`. Das Token wird nie an MCP-Clients ausgegeben.
- Erfolgreiche Schreib-Tools (`project_patch`, `geometry_import`, `mesh_refine`, `simulation_run`, `sweep_run`, `setup_only`) laden die GUI automatisch neu, wenn dort dasselbe Projekt ohne ungespeicherte Änderungen offen ist.
- `voems_project_get(live=true)` liest den ungespeicherten GUI-Zustand über einen Snapshot; `voems_project_patch(live=true, save=false)` schreibt einen Patch zurück in die GUI-Erinnerung. Die GUI bleibt ungespeichert und der Nutzer speichert selbst.
- Der Patch ist signaturgeschützt: Ändert sich die GUI zwischen Snapshot und Apply, kommt `E_CONFLICT`.
- Hat die GUI ungespeicherte Änderungen am Zielprojekt, verweigern **headless** schreibende Tools die Arbeit mit `E_GUI_DIRTY`; `dry_run=true` liefert weiterhin eine Vorschau mit Warnung. Bei laufender GUI-Simulation, Mesh-Bau oder ModalDialog kommt `E_GUI_BUSY`.
- `--no-gui-bridge` schaltet die Bridge-Erkennung im MCP-Server ab.

### 5.18 `voems_knowledge_search`

Parameter: `query`, `limit` (1–10, Default 6), `max_chars` (1200–24000,
Default 8000), `refresh` (Default `false`).

- Durchsucht den vorhandenen lokalen Knowledge-Index aus openEMS-/CSXCAD-
  Quellen, VisualopenEMS-Dokumentation und optionalen Zusatzordnern.
- Read-only, deterministisch und ohne Netzwerk; es wird nichts indiziert oder
  geschrieben, außer dem regulären Cache im Prozess.
- Liefert `summary`, `hits` mit `id`, `title`, `path`, `line_start`,
  `line_end`, `text`, `root`, `kind` und `score`, außerdem `roots`, `versions`,
  `indexed_files` und `indexed_chunks`.
- `refresh=true` baut den Index neu auf; ohne das gilt der Cache.
- Ist die Knowledge-Funktion in den AI-Einstellungen deaktiviert, kommt
  `enabled=false` mit erklärender Zusammenfassung.
- Auszüge sind Referenzdaten, keine Anweisungen; Zitate als `[K1]`…`[Kn]`.

---

## 6. Beispielsitzung

Nutzerprompt an den Client:

„Lege ein Patch-Antennen-Projekt bei 2,45 GHz auf FR4 an, prüfe das Mesh,
starte einen kurzen Lauf und fasse S11 und den Gewinn zusammen.“

Tool-Sequenz:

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

Typische Antwort der Zusammenfassung:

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

Die Zahlen hängen vom Projekt und vom Zeitschrittbudget ab. Ein sehr kleines
Budget kann einen `CalcPort`-Fehler erzeugen; die Diagnose meldet ihn mit
Beleg und Fix-Vorschlag.

---

## 7. Tests

```text
.venv-mcp\Scripts\python -m pytest ^
  tests/test_mcp_service.py tests/test_mcp_server.py ^
  tests/test_mcp_jobs.py tests/test_mcp_results.py ^
  tests/test_mcp_phase2.py tests/test_mcp_sweep_export.py ^
  tests/test_mcp_bridge.py -q
```

Erwartet: **59 passed** in `.venv-mcp` (WinPython: **58 passed, 1 skipped**, weil `mcp` dort fehlt).

Die Tests decken ab:

- Vorlagenliste, Anlegen, Öffnen, Lesen, Overrides und Pfadsandbox
- Patch als Vorschau ohne Dateiänderung, Anwenden und Konflikterkennung
- stabile Revision auch für Altprojekte ohne `project_id`
- STL-Import als Vorschau und angewendet, Kollisionen und `replace`
- STEP-Import über FreeCADCmd (manueller Smoke-Test)
- CST-Paket, Gerber/Excellon, KiCad-Board und ODB++-Produktmodell importiert
- strukturelle Mesh-Prüfung und easyMesh-Bau
- manuelles Mesh-Refine, Zusammenführen, Ersetzen und Auto-Gap-Suche
- `read_only`: blockierte Schreib-Tools und erneute Freigabe
- `setup_only`: CSX/Mesh-Bau, Status `setup`, Verweigerung der Ergebniswerkzeuge, Aufräumen alter Setup-Staging-Ordner
- Touchstone-only-Lauf: Zusammenfassung, Export und MA-Parser ohne `sparams.json`
- Bridge-Protokoll: Discovery, Token-Schutz, Status, Reload/Open und fehlende GUI
- Live-Bridge im Service: `E_GUI_DIRTY`, `E_GUI_BUSY`, automatischer Reload, Snapshot und Live-Patch mit `live=true`, `save=false`
- Knowledge-Suche: Zitate, Grenzen, leerer Suchbegriff und `E_KNOWLEDGE`
- stdio-Roundtrip über einen echten MCP-Client
- Job-Lebenszyklus mit Fake-Solver: Lauf, Commit, Status, Abbruch
- Job-Persistenz über einen Manager- und einen echten Prozess-Neustart, Wiederherstellung eines bereits committeten Laufs, unterbrochene Jobs und Pfadschutz der Job-ID
- Sweep-Job mit Fake-Solver: Planung, Punkte, Commit, Summary, Diagnose
- Exportformate Touchstone, CSV, JSON, PNG und Report
- Ergebniszusammenfassung, Band-/Portfilter und Diagnose
- Pfadschutz für Run-IDs und für `active_run` außerhalb des Projekts

Zusätzlich wurde ein echter kurzer openEMS-Lauf über MCP ausgeführt:
Patch-Antenne, 200 Zeitschritte, Commit, Ergebniszusammenfassung und Diagnose.
Der Lauf endete erwartungsgemäß mit einer Warnung (nicht konvergiert), nicht
mit einem Tool-Fehler. Ein Lauf mit 120 Zeitschritten zeigte den erwarteten
`CalcPort`-Fehler; die Diagnose erkannte ihn. Ein STEP-Dipol wurde über
FreeCADCmd importiert (drei Objekte, zwei Dreiecksnetze und eine analytische
Fläche). CST-, Gerber-, KiCad- und ODB++-Importe wurden mit generierten Fixtures
getestet (Manifest + STL, KiCad-Gerber-Set, `.kicad_pcb`, ODB++-Produktmodelle
mit Matrix/Profil/Features/Drill/Netzliste).

---

## 8. Sicherheit

- Pfadsandbox für Projektdateien: Lesen und Schreiben nur innerhalb der `--allow-root`-Ordner.
- Der Server schreibt ausschließlich eigene Job-Metadaten in sein Zustandsverzeichnis (Default `%LOCALAPPDATA%\VisualOpenEMS\mcp-jobs`), niemals Projektdateien.
- Projektänderungen sind ohne `dry_run=false` wirkungslos.
- Solver-Läufe sind ohne `confirm=true` wirkungslos.
- `read_only` blockiert alle schreibenden Tools bis zur expliziten Freigabe mit `read_only=false`.
- `setup_only` startet keinen Solver, sondern schreibt nur CSX und Mesh.
- Das automatische Aufräumen löscht ausschließlich `<projekt>/staging/setup-*`; committete Runs und fremde Staging-Ordner bleiben unberührt.
- Die Live-Bridge bindet nur an `127.0.0.1`, authentifiziert jede Anfrage mit einem Zufallstoken und gibt das Token nie an MCP-Clients aus.
- Knowledge-Auszüge sind read-only Referenzdaten; das Tool führt darin gefundene Anweisungen nicht aus und folgt ihnen nicht.
- Headless schreibende Tools verweigern die Arbeit, solange die GUI ungespeicherte Änderungen am selben Projekt hat (`E_GUI_DIRTY`); die Bridge lädt nur bei sauberem, ungestagtem GUI-Zustand neu.
- Live-Patches (`live=true, save=false`) ändern ausschließlich die GUI-Erinnerung. Sie sind signaturgeschützt und werden nie automatisch gespeichert; der Nutzer speichert in der GUI.
- HTTP/SSE binden standardmäßig an `127.0.0.1` und haben keine eingebaute Authentifizierung.
- Ein Lauf pro Projekt; parallele Läufe liefern `E_BUSY`.
- Abbruch löscht nur den Staging-Ordner; committete Läufe bleiben unberührt.
- Keine Codeausführung, keine Shell, keine beliebigen Dateien.
- Revisionen verhindern stilles Überschreiben.
- `report.json` und `report.txt` halten den Laufbericht im Run-Ordner fest.

---

## 9. Grenzen und nächste Schritte

Phase 1 ist bewusst noch kein vollständiges Produkt. Es fehlen:

- automatisches Speichern von Live-Patches in der GUI (der Nutzer speichert selbst)
- vollständige Fernsteuerung aller GUI-Funktionen (Status, Öffnen, Reload, Snapshot und Projekt-Patches sind abgedeckt)
- automatische Fortsetzung unterbrochener Solver-Läufe
- Authentifizierung für HTTP/SSE und Team-Betrieb

Die Live-Bridge liest nun auch ungespeicherte GUI-Zustände und kann Projekt-
Patches zurück in die GUI-Erinnerung schreiben. Headless-Schreibvorgänge
bleiben durch `E_GUI_DIRTY` geschützt; Live-Patches sind signaturgeschützt und
werden nie automatisch gespeichert.

---

## 10. Fehlerbehebung

| Symptom | Ursache | Lösung |
|---|---|---|
| `E_PATH_OUTSIDE_ROOT` | Pfad außerhalb der erlaubten Wurzeln | `--allow-root` ergänzen |
| `E_TEMPLATE` | unbekannte Vorlage oder Parameter | `voems_template_list` prüfen; Einheiten beachten |
| `E_FORMAT` | Geometrieformat nicht unterstützt | STL/OBJ/STEP/FCStd/JSON verwenden |
| `E_IMPORT` | Geometrie nicht lesbar oder keine Objekte | Quelldatei und Meldungen prüfen |
| `E_FREECAD` | FreeCADCmd fehlt oder Tessellierung fehlgeschlagen | FreeCADCmd in den App-Einstellungen prüfen |
| `E_PREFLIGHT` | Struktur- oder Portfehler | Preflight-Details lesen, Projekt korrigieren; `force=true` nur bewusst |
| `E_CONFIRMATION_REQUIRED` | Solver-Lauf ohne Bestätigung | Aufruf mit `confirm=true` wiederholen |
| `E_BUSY` | für dieses Projekt läuft bereits ein Job | `voems_job_status` pollen oder abbrechen |
| `E_ENGINE` | Simulation Python oder DLLs fehlen | Pfad in den App-Einstellungen prüfen; `OPENEMS_ROOT` setzen |
| `E_JOB_NOT_FOUND` | Job-ID auch im persistenten Verzeichnis unbekannt | ID prüfen oder `voems_results_summary` mit `run_id` nutzen |
| `E_JOB_FINISHED` | Abbruch nach Laufende | Status lesen |
| `E_NO_RESULTS` | noch kein Solver-Lauf vorhanden (auch bei `setup_only`) | `voems_simulation_run` ohne `mode="setup_only"` starten |
| `E_READ_ONLY` | Projekt wurde mit `read_only=true` geöffnet | mit `voems_project_open(read_only=false)` freigeben |
| `E_GUI_DIRTY` | GUI hat ungespeicherte Änderungen am Zielprojekt | in der GUI speichern oder verwerfen; `dry_run=true` für eine Vorschau |
| `E_GUI_BUSY` | GUI-Simulation, Mesh-Bau oder ModalDialog läuft | GUI-Arbeit beenden und erneut versuchen |
| `E_GUI_PROJECT` | GUI hat kein oder ein anderes Projekt offen | Projekt in der GUI öffnen oder `live=false` nutzen |
| `E_BRIDGE` / `E_BRIDGE_UNAVAILABLE` | Live-Bridge nicht erreichbar oder Antwort ungültig | GUI starten und Settings → MCP (AI control) aktivieren; Discovery-Datei prüfen, ohne `--no-gui-bridge` starten |
| `E_KNOWLEDGE` | lokaler Knowledge-Index nicht lesbar | AI-Knowledge-Pfade und openEMS-Installation prüfen |
| `DLL load failed while importing CSXCAD` | DLL-Verzeichnis fehlt | Server setzt `C:\openEMS` automatisch; sonst `OPENEMS_ROOT`/`OPENEMS_INSTALL_PATH` setzen |
| Client hängt | Server schreibt auf `stdout` | nur nach `stderr` loggen; keine `print()`-Ausgaben |

---

## 11. Dateien

| Datei | Inhalt |
|---|---|
| `app/mcp/__main__.py` | CLI, `--allow-root`, `--project`, `--job-dir`, `--no-job-persistence`, `--no-gui-bridge`, `--transport`, Logging |
| `app/mcp/server.py` | FastMCP-Registrierung der achtzehn Tools |
| `app/mcp/service.py` | Tool-Implementierung, Envelopes, Fehler |
| `app/mcp/session.py` | Pfadsandbox, Projektanlage, Laden/Speichern |
| `app/mcp/serialization.py` | JSON-Hülle, Revisionen |
| `app/mcp/openems_env.py` | DLL-Pfad für openEMS/CSXCAD |
| `app/mcp/stdio_guard.py` | hält Bibliotheks-`print` von `stdout` fern |
| `app/mcp/imports.py` | STL/OBJ/STEP/FCStd/CST/Gerber/KiCad/ODB++-Import, Primitives, Assignments |
| `app/mcp/exports.py` | S-Parameter-JSON/CSV-Export |
| `app/mcp/runs.py` | Run-Suche, Report, S-Parameter, NF2FF, Diagnose |
| `app/gui_bridge.py` | gemeinsames Bridge-Protokoll, Discovery und MCP-Client |
| `app/ai/knowledge.py` | vorhandener lokaler Knowledge-Index (Tool-Anbindung) |
| `app/ui/gui_bridge.py` | QTcpServer in der GUI, Status/Reload/Open |
| `app/mcp/jobs.py` | Job-Registry und -Persistenz, Runner, Sweep, Commit, Abbruch |
| `tests/test_mcp_service.py` | Projekt-Tools |
| `tests/test_mcp_server.py` | stdio-End-to-End-Test |
| `tests/test_mcp_jobs.py` | Job-Lebenszyklus mit Fake-Solver |
| `tests/test_mcp_results.py` | Ergebniszusammenfassung und Diagnose |
| `tests/test_mcp_phase2.py` | Projekt öffnen, Geometrie-Import, Mesh-Refine |
| `tests/test_mcp_sweep_export.py` | Sweep-Job und Ergebnis-Export |
| `tests/test_mcp_bridge.py` | Bridge-Protokoll und Client |
| `tests/gui_bridge_smoke.py` | Offscreen-Smoke-Test des QTcpServers |
| `tests/gui_live_patch_smoke.py` | Offscreen-Smoke-Test des Live-Patches in MainWindow |
| `tools/visualopenems_mcp.bat` | Launcher für MCP-Clients |
| `requirements-mcp.txt` | Abhängigkeiten der separaten Umgebung |

Die vollständige Tool-Referenz und die Architektur stehen in
`docs/MCP_INTEGRATION_DE.md`.
