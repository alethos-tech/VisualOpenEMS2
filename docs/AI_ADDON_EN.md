# AI as an optional add-on

**Status:** from VisualopenEMS 0.16.0. The base executable contains no
OpenCode backend code, no AI dialogs and no PDF datasheet reader.

## Goal

Not every user wants AI in a CAD/simulation GUI. The base application therefore
stays fully usable without AI; users who want the features install a separate
add-on. Without the add-on there is:

- no AI dock and no AI project generation,
- no OpenCode process and no model/network request,
- no local knowledge index,
- no bundled PyMuPDF/pypdf libraries.

## Install

1. Download `VisualopenEMS_AI_v<version>.zip` and `SHA256SUMS.txt` from the
   release page.
2. Verify the ZIP's SHA-256.
3. In VisualopenEMS choose **AI → Install AI add-on…** and select the ZIP.
   Alternatively extract it into `<EXE folder>\plugins\ai\`.
4. Restart VisualopenEMS.

The add-on validates `addon.json` (ID, version and minimum app version). An
incompatible or incomplete ZIP is rejected and not loaded.

## Remove

Close VisualopenEMS and delete the `plugins\ai` folder next to the EXE. The
base GUI starts without the AI menu functions again. Project data and settings
are untouched.

## Security boundary

The add-on does **not** enable AI automatically: after installation the
provider remains `Offline only`; OpenCode is used only after an explicit choice
in **AI → AI settings…**.

It is not a sandbox: an installed Python add-on runs in the GUI process with
the same Windows permissions as VisualopenEMS. The split reduces the default
attack surface and allows removal, but does not replace an operating-system
sandbox. Users who need maximum isolation should not install the add-on or
should run the application in a separate account/VM.

The existing guard rails remain inside the add-on:

- OpenCode runs in a neutral temporary directory with a no-tools agent.
- No arbitrary Python/shell commands from the model.
- Project changes are applied to a copy, checked by the preflight and only
  published after an explicit **Apply/Create project**.
- No automatic simulation runs, file writes or commits.
- API keys are not stored in VisualopenEMS; OpenCode uses its own login.

## Build

```powershell
# base EXE without AI
python build_exe.py

# optional AI add-on
python build_ai_addon.py
```

`build_ai_addon.py` creates `dist\VisualopenEMS_AI_v<version>.zip` with the
add-on code and the vendored `pymupdf`, `fitz` and `pypdf` packages. The release
check compares the embedded base sources and all SHA-256 entries; the add-on is
published as its own asset.

## Files

| File | Purpose |
|------|---------|
| `app/addons.py` | Add-on discovery, manifest/version validation, safe ZIP installation and package-path activation |
| `build_ai_addon.py` | Packages `app/ai`, the AI UI modules and PDF dependencies as a ZIP |
| `build_exe.py` | Base EXE; removes AI modules from the PYZ and the embedded source tree |
| `plugins/ai/addon.json` | Installed manifest (version, minimum version) |
