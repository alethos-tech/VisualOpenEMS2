# MCP-Beispielprojekt: Patch-Antenne bei 2,45 GHz

**Ziel:** Ein vollständiges Beispielprojekt, das ausschließlich über den
VisualopenEMS-MCP-Server angelegt, geprüft, simuliert und ausgewertet wurde.

**Projekt:** `examples/mcp_tutorial/patch_2g45/`  
**Vorlage:** `patch` (Probe-fed patch antenna)  
**Substrat:** FR4, `eps_r=4.4`, `h=1.6 mm`  
**Frequenzbereich:** 2,15 bis 2,75 GHz, Ziel 2,45 GHz  
**Werkzeuge:** 17 MCP-Tools, stdio, `.venv-mcp`

> Das mitgelieferte Projekt enthält einen kurzen 300-Zeitschritte-Lauf. Er ist
> bewusst ein **erster Entwurf**, kein fertig abgeglichener Antennendesign:
> S11 erreicht nur −7,21 dB, der Lauf konvergiert nicht. Genau daran lässt sich
> die MCP-Diagnose gut nachvollziehen. Für ein belastbares Design müssen
> Patch-Länge, Feed-Position und Zeitschrittbudget angepasst werden.

---

## 1. Voraussetzungen

- VisualopenEMS 0.23.1 oder neuer (das reine Headless-Tutorial läuft auch mit 0.23.0)
- `.venv-mcp` mit `requirements-mcp.txt`, openEMS/CSXCAD und easyMesh
- Ein freigegebener Projektordner, hier `examples/mcp_tutorial`

Server starten:

```text
tools\visualopenems_mcp.bat --allow-root C:\...\VisualOpenEMS\examples\mcp_tutorial
```

Oder direkt:

```text
.venv-mcp\Scripts\python.exe -m app.mcp ^
  --allow-root C:\...\VisualOpenEMS\examples\mcp_tutorial
```

Der Client kann den Server auch selbst starten. Die Tutorial-Skripte tun das
über stdio und setzen `PYTHONPATH` auf das Repository.

---

## 2. Projekt anlegen

Zuerst die Patch-Vorlage ansehen:

```json
{"tool": "voems_template_list"}
```

Die Vorlage `patch` hat unter anderem:

| Parameter | Einheit | Beispiel |
|---|---|---|
| `f0` | GHz | 2.45 |
| `bandwidth` | GHz | 0.6 |
| `eps_r` | – | 4.4 |
| `thickness` | mm | 1.6 |
| `patch_width` | mm | 38.0 |
| `patch_length` | mm | 29.0 |
| `feed_pos` | mm | -7.0 |
| `feed_r` | Ohm | 50 |

Projekt über MCP anlegen:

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

Ergebnis des echten Laufs:

```text
project_id:  e4f44986499a4dfcbaa9f356a9d892c8
revision:    sha256:0d6411dbc1b071c0
preflight:   ok
primitives:  3 (ground, substrate, patch)
ports:       1 (in1, lumped, 50 Ohm, z-Richtung)
mesh:        2.15–2.75 GHz, high preset
```

Die Datei liegt unter:

```text
examples/mcp_tutorial/patch_2g45/patch_2g45.fcsim.json
```

Ein Blick in das Projekt:

```json
{
  "tool": "voems_project_get",
  "arguments": {
    "sections": ["meta", "ports", "mesh", "sim", "primitives"]
  }
}
```

Wichtig sind die Portdefinition `in1` und die drei Primitives `ground`,
`substrate`, `patch`.

---

## 3. Änderung als Vorschau und dann anwenden

Für einen schnellen Demo-Lauf wird das Abbruchkriterium gelockert. Zuerst nur
als Vorschau:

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

Der Diff im echten Lauf:

```text
Proposal: Faster tutorial stop criterion

1. set_sim
   end_criteria: 0.01
```

Jetzt mit der Revision aus der Vorschau anwenden:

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

Neue Revision: `sha256:8afdede8ec7b7514`.

Das Muster ist wichtig: **erst `dry_run=true`**, Diff und Preflight prüfen,
dann mit `base_revision` und `dry_run=false` anwenden. So werden parallele
Änderungen erkannt.

---

## 4. Mesh bauen und prüfen

```json
{
  "tool": "voems_mesh_validate",
  "arguments": {
    "level": "build",
    "include_suggestions": true
  }
}
```

Ergebnis des echten Laufs:

```text
cells_total:        128296
Achsen:             79 x 58 x 28 Zellen
Critical cells:     4 Vorschläge
feinste Zelle:      0.25 mm (z)
```

Mit `level="structural"` würde nur der Preflight laufen, ohne easyMesh.

---

## 5. Schneller Setup-Build ohne Solver

Wer nur CSX und Mesh prüfen will, nutzt:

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

Das ist synchron und startet keinen openEMS-Solver. Es entstehen `csx.xml`,
`setup.json` und `setup_report.txt` unter `runs/<run_id>/`.

Das mitgelieferte Beispielprojekt enthält stattdessen den folgenden kurzen
Solver-Lauf, damit auch Ergebniswerkzeuge gezeigt werden können.

---

## 6. Kurzer Solver-Lauf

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

Der Lauf ist asynchron:

```text
job_id: job-20261211-235144-387198
state:  running
```

Status abfragen:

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

Im echten Tutorial-Lauf dauerte der 300-Schritte-Lauf etwa 5 Minuten und
endete mit:

```text
state:        done
exit_code:    0
verdict:      warning
headline:     not converged (max timesteps); 2 warning(s)
```

Der Lauf wurde als unveränderlicher Run committet:

```text
examples/mcp_tutorial/patch_2g45/runs/job-20261211-235144-387198/
```

---

## 7. Ergebnisse zusammenfassen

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

Die wichtigsten Werte des echten Laufs:

| Wert | Ergebnis |
|---|---|
| `verdict` | `warning` |
| `trust` | `use with care` |
| `converged` | `false` |
| `S11 min` | **−7,21 dB bei 2,15 GHz** |
| `-10-dB-Band` | keines im Bereich 2,15–2,75 GHz |
| `cells_total` | 136.880 |
| `timesteps` | 300 |
| `NF2FF` | vorhanden, wegen nicht konvergiertem Lauf aber nicht belastbar |

Das ist ein typischer erster Entwurf. Die Antenne resoniert zu tief und ist
nicht angepasst. Die MCP-Diagnose erklärt, warum.

![S11 des kurzen Tutorial-Laufs](images/mcp_tutorial_s11.png)

---

## 8. Diagnose

```json
{
  "tool": "voems_diagnose_run",
  "arguments": {
    "job_id": "job-20261211-235144-387198",
    "include_fixes": true
  }
}
```

Der echte Lauf meldete:

- `max_ts_reached`: 300 Zeitschritte reichten nicht für das Endkriterium.
- `not_converged`: Felder waren beim Abbruch noch nicht abgeklungen.
- `no_match`: S11 bleibt über −10 dB.
- `engine_warning`: NF2FF-Box liegt weniger als λ/4 über der Geometrie.

Der Fix-Vorschlag erhöht `sim.max_timesteps` auf 200.000. Für ein besseres
Match sollten zusätzlich `patch_length` und `feed_pos` variiert werden. Die
Patch-Dimensionen sind in dieser Vorlage Primitives, keine Variablen; ein
MCP-Sweep (`voems_sweep_run`) benötigt daher eine eigene Projektvariable oder
mehrere Patch-Projekte. Die Diagnose nennt die konkreten `patch_operations`
für den Zeitschritt-Fix.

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

Erzeugt:

```text
examples/mcp_tutorial/patch_2g45/runs/job-20261211-235144-387198/exports/sparams.csv
```

Weitere Formate: `touchstone`, `json`, `png`, `report`.

---

## 10. Knowledge-Suche

Die lokale Doku lässt sich ebenfalls über MCP durchsuchen:

```json
{
  "tool": "voems_knowledge_search",
  "arguments": {
    "query": "lumped port PML end criteria",
    "limit": 3
  }
}
```

Die Antwort enthält zitierbare Treffer mit Pfad, Zeilenbereich und Text. Sie
ist read-only und benötigt kein Netzwerk.

---

## 11. Projektstruktur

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

Die großen HDF5-/NPZ-Zwischendateien des Solvers wurden aus dem Repository
entfernt; Bericht, CSX, S-Parameter und Exporte bleiben erhalten, damit die
MCP-Ergebniswerkzeuge weiter funktionieren.

---

## 12. Reproduzieren

Schneller Weg ohne Solver:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset
```

Kompletter 300-Schritte-Lauf:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_tutorial.py --reset --run
```

Alternativ genügt ein Doppelklick auf
`examples\mcp_tutorial\run_tutorial.bat`. Ohne Argumente startet die Batch
den schnellen Aufbau mit `--reset`; Argumente werden durchgereicht, zum
Beispiel `run_tutorial.bat --reset --run`.

Das Skript startet den MCP-Server selbst über stdio, legt das Projekt an,
wendet den Patch an, baut das Mesh und führt optional den Solver-Lauf aus.
`--reset` löscht das vorhandene Beispielprojekt und baut es neu; der
mitgelieferte 300-Schritte-Lauf wird dabei durch den neuen Lauf ersetzt.

---

## 13. Zuschauen in der laufenden GUI

Das zweite Tutorial-Skript bedient die laufende GUI über die lokale
Live-Bridge. Man sieht Projekt, Mesh Viewer, Solver-Log und S-Parameter,
während das Skript arbeitet.

1. VisualopenEMS starten (oder das Skript startet
   `dist\VisualOpenEMS.exe`, falls vorhanden) und **Settings → MCP (AI
   control)** öffnen. *MCP server and GUI control* sowie *Allow MCP clients to
   control this running window* aktivieren (beides ist standardmäßig aus). Das
   rote **MCP ACTIVE**-Badge muss sichtbar sein.
2. Im Terminal ausführen:

```text
.venv-mcp\Scripts\python.exe examples\mcp_tutorial\run_gui_tutorial.py --reset
```

Noch einfacher: Doppelklick auf
`examples\mcp_tutorial\run_gui_tutorial.bat`. Ohne Argumente verwendet die
Batch `--reset`; weitere Optionen wie `--steps 300` oder `--pause 2` werden
durchgereicht.

Der Ablauf:

- MCP legt ein **neues** Projekt `patch_2g45_gui` an und öffnet es mit
  `live=true` im Fenster.
- Ein MCP-Patch setzt `end_criteria=0.01`, `max_timesteps` und
  `run_check_mode="warn"` für den kurzen Lauf; die GUI lädt die gespeicherte
  Änderung automatisch neu. Der Pre-run-Check protokolliert seine Warnungen
  im Log, statt einen Dialog zu öffnen, auf den die Bridge warten müsste.
- Die Bridge startet in der GUI **Build Mesh**; danach wird der Mesh Viewer
  angezeigt.
- Die Bridge startet **Run Simulation**. Der Solver-Log und der Fortschritt
  laufen im GUI-Fenster; das Skript wartet, bis der Lauf beendet ist.
- Die Bridge committet den gestagten Lauf und zeigt den S-Parameter-Tab.
- MCP liest anschließend Ergebnis, Diagnose und CSV-Export.

Zwischen den Schritten pausiert das Skript kurz (`--pause`, Default 1 s). Der
300-Schritte-Lauf dauert je nach Rechner einige Minuten. Das Skript legt ein
separates Projekt an und überschreibt das Headless-Beispiel
`patch_2g45` nicht.

Voraussetzung ist, dass die GUI keine ungespeicherten Änderungen und keinen
offenen ModalDialog hat. Bei Problemen meldet die Bridge den Grund
(`busy`, `staged_results`, `modal_dialog`). Das GUI-Tutorial benötigt die
Bridge-Aktionen aus VisualopenEMS 0.23.1 oder neuer.

---

## 14. Sicherheit und Grenzen

- Schreibende Tools sind ohne `dry_run=false` wirkungslos.
- Solver-Läufe benötigen `confirm=true`.
- Ein Lauf pro Projekt; parallele Läufe liefern `E_BUSY`.
- Ergebnisse werden erst nach erfolgreichem Commit zum aktiven Projektlauf.
- Der 300-Schritte-Lauf ist eine Demonstration; für ein belastbares Design
  müssen Zeitschritte, Patch-Länge, Feed-Position und NF2FF-Randabstand
  angepasst werden.
- Die Live-GUI-Bridge und HTTP/SSE-Transporte sind optionale Ergänzungen; das
  Tutorial funktioniert vollständig headless.

Die vollständige Tool-Referenz steht in `MCP_INTEGRATION_DE.md`, die
Installations- und Betriebsanleitung in `MCP_PROTOTYPE_DE.md`.
