# KI als optionales Add-on

**Status:** ab VisualopenEMS 0.16.0. Die Basis-EXE enthält keinen
OpenCode-Backend-Code, keine KI-Dialoge und keinen PDF-Datenblattleser.

## Ziel

Nicht jeder braucht oder möchte eine KI in einer CAD-/Simulations-GUI. Das
Basisprogramm bleibt deshalb vollständig ohne KI nutzbar; wer die Funktionen
möchte, installiert das separate Add-on. Ohne Add-on gibt es:

- keinen AI-Dock und keine AI-Projektgenerierung,
- keinen OpenCode-Prozess und keine Modell-/Netzwerkanfragen,
- keinen lokalen Wissensindex,
- keine gebündelten PyMuPDF-/pypdf-Bibliotheken.

## Installation

1. Auf der Release-Seite `VisualopenEMS_AI_v<version>.zip` und
   `SHA256SUMS.txt` herunterladen.
2. Die SHA-256 der ZIP prüfen.
3. In VisualopenEMS **AI → Install AI add-on…** wählen und die ZIP auswählen.
   Alternativ die ZIP nach `<Ordner der EXE>\plugins\ai\` entpacken.
4. VisualopenEMS neu starten.

Das Add-on prüft `addon.json` (ID, Version und Mindestversion). Eine nicht
passende oder unvollständige ZIP wird abgelehnt und nicht geladen.

## Entfernen

VisualopenEMS schließen und den Ordner `plugins\ai` neben der EXE löschen.
Danach startet die Basis-GUI wieder ohne AI-Menüfunktionen. Die Projektdaten
und Einstellungen bleiben unberührt.

## Sicherheitsgrenze

Das Add-on macht die KI **standardmäßig nicht automatisch aktiv**: Nach der
Installation ist der Provider weiterhin `Offline only`; OpenCode wird erst
durch eine bewusste Auswahl in **AI → AI settings…** verwendet.

Es ist kein Sandbox-Verfahren: Ein installiertes Python-Add-on läuft im
GUI-Prozess mit denselben Windows-Rechten wie VisualopenEMS. Die Trennung
reduziert die Standard-Angriffsfläche und erlaubt eine Deinstallation, ersetzt
aber keine Betriebssystem-Sandbox. Wer maximale Isolation braucht, sollte das
Add-on nicht installieren oder die Anwendung in einem separaten Konto/einer VM
betreiben.

Innerhalb des Add-ons gelten weiterhin die bisherigen Schranken:

- OpenCode läuft in einem neutralen temporären Ordner mit einem No-Tools-Agent.
- Keine beliebigen Python-/Shell-Kommandos aus dem Modell.
- Projektänderungen werden auf einer Kopie angewendet, durch den Preflight
  geprüft und erst nach explizitem **Apply/Create project** übernommen.
- Keine automatischen Simulationsläufe, Dateischreibvorgänge oder Commits.
- API-Keys werden nicht in VisualopenEMS gespeichert; OpenCode nutzt seine
  eigene Anmeldung.

## Build

```powershell
# Basis-EXE ohne KI
python build_exe.py

# optionales AI-Add-on
python build_ai_addon.py
```

`build_ai_addon.py` erzeugt `dist\VisualopenEMS_AI_v<version>.zip` mit dem
Add-on-Code und den vendorten Paketen `pymupdf`, `fitz` und `pypdf`. Die
Release-Prüfung vergleicht die eingebetteten Basisquellen und alle
SHA-256-Einträge; das Add-on selbst wird als eigenes Asset veröffentlicht.

## Dateien

| Datei | Zweck |
|-------|-------|
| `app/addons.py` | Add-on-Suche, Manifest-/Versionsprüfung, sichere ZIP-Installation und Paketpfad-Aktivierung |
| `build_ai_addon.py` | Packt `app/ai`, die AI-UI-Module und die PDF-Abhängigkeiten als ZIP |
| `build_exe.py` | Basis-EXE; entfernt AI-Module aus PYZ und eingebettetem Quellbaum |
| `plugins/ai/addon.json` | Installiertes Manifest (Version, Mindestversion) |
