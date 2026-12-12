# openEMS 0.37 side-by-side with VisualopenEMS

**Status:** VisualopenEMS 0.24.2 (2026-12-12)

**Scope:** Windows 10/11 x64 with the prebuilt `VisualopenEMS.exe`.

**Result:** the GUI keeps its embedded openEMS 0.0.36 for the CSX builder and
preview; simulations run with openEMS 0.37.0 from a separate Python 3.13
environment. **No separate 0.0.36 installation is required for the GUI.**

This page is the detailed installation guide. It is linked from the README,
the German/English user guides and the v0.24.2 release.

---

## 1. What "using the GUI with 0.37" means

VisualopenEMS always uses **two environments**:

| Purpose | openEMS / CSXCAD | Python | Where |
|---|---|---|---|
| GUI process, CSX builder, Mesh Viewer, embedded preview | **0.0.36 / 0.6.3** | 3.11.5 (bundled) | inside `VisualopenEMS.exe` |
| Generated `project_run.py`: FDTD, S-parameters, NF2FF | **0.37.0 / 0.7.0** | 3.13 (`venv313`) | `C:\openEMS-0.37` (example) |

The GUI is built with Python 3.11 and carries its own openEMS 0.0.36. The
**simulation script is a separate process** started with the interpreter chosen
in **Settings â†’ Paths â†’ Simulation Python**. That interpreter can be the 0.37
environment without touching the GUI's internal 0.36.

**Consequence:** with the prebuilt EXE you do **not** need `C:\openEMS` or a
0.0.36 Python installation at all. You only need the 0.37 environment described
below. The GUI starts and builds the CSX with its embedded 0.36 either way.

> If you run the GUI from source instead of the EXE, the GUI process itself
> still needs the 0.0.36 Python 3.11 bindings. The EXE is the recommended path
> for a 0.37-only machine.

### 1.1 Python and openEMS support matrix

| Component | Python | openEMS / CSXCAD | Status |
|---|---|---|---|
| GUI EXE 0.24.2 (current) | **3.11.5** (bundled) | **0.0.36 / 0.6.3** | current; docs separate, MP4 needs system FFmpeg |
| GUI from source (Windows) | **3.11** | 0.0.36 / 0.6.3 | supported |
| GUI from source (Linux) | **3.10â€“3.12**, 3.11 recommended; 3.12 with bindings built for it | 0.0.36/0.6.3 or 0.37/0.7.0 | supported; see [LINUX.md](LINUX.md) |
| Simulation with 0.36 | **3.11** | 0.0.36 / 0.6.3 | supported, fallback |
| Simulation with 0.37 | **3.13** (validated) | **0.37.0 / 0.7.0** | recommended |
| P0 toolkit | 3.13 with 0.37; 3.11 with 0.36 | both | supported |
| Generated `project_run.py` | 3.11 and 3.13 | both | validated |

Notes:

- **Python 3.12** has no official Windows wheels for either openEMS 0.0.36
  (`cp311`) or 0.37 (`cp313`/`cp314`); it is not a supported simulation target.
- **Python 3.14** wheels exist for openEMS 0.37, but the validated and
  documented environment is 3.13.
- The Windows GUI release target is Python 3.11. The Linux source install
  supports 3.10â€“3.12 (3.11 recommended, 3.12 with openEMS bindings built for
  that interpreter); see [LINUX.md](LINUX.md).
- Do **not** install openEMS 0.37 into the GUI's Python 3.11 runtime. The GUI's
  0.36 and the external 0.37 environment stay separate.
- The GUI's bundled 0.36 is enough for the GUI/CSX builder; an **external
  0.36 simulation** still needs a separate 0.36 Python environment.

---

## 2. Prerequisites

| Requirement | Notes |
|---|---|
| Windows 10/11 x64 | the prebuilt EXE is Windows x64 |
| VisualopenEMS **0.24.2** | [release](https://github.com/istra711/VisualOpenEMS/releases/tag/v0.24.2); 0.12.6 was documentation-only |
| Python **3.13 x64** | required by the official openEMS 0.37 Windows wheels (`cp313`) |
| openEMS **0.37.0** + CSXCAD **0.7.0** | Windows x64, CPython 3.13 wheels, from [openems.de](https://openems.de/) |
| Simulation dependencies | `numpy`, `scipy`, `h5py`, `matplotlib`, `scikit-rf` |
| Writable folder | for the GUI, `work/`, and the 0.37 environment; avoid a read-only `Program Files` folder |
| FFmpeg (optional) | only for MP4 export; `ffmpeg.exe` on `PATH` (or `IMAGEIO_FFMPEG_EXE`). GIF export needs none |

The 0.37 package also contains native DLLs (`openEMS.dll`, `CSXCAD.dll`,
`nf2ff.dll`, â€¦). They stay in the 0.37 installation folder; the steps below make
them visible only to the 0.37 venv.

---

## 3. Install the GUI

1. Download `VisualopenEMS.exe` from the
   [v0.24.2 release](https://github.com/istra711/VisualOpenEMS/releases/tag/v0.24.2).
2. Verify the SHA-256:

   ```text
   3B51D6F734790E94DA5BAAEF58DD76CEC9B2BC730237735257108C72FF1812CF
   ```

   In PowerShell:

   ```powershell
   Get-FileHash .\VisualopenEMS.exe -Algorithm SHA256
   ```

3. Put the EXE in a writable folder, for example `C:\VisualopenEMS\`.
4. Start it once. It creates `app_settings.json` and `work\` next to the EXE.
   The embedded openEMS 0.0.36 is used for the GUI preview; no `C:\openEMS`
   is needed.

> No installer is required: the EXE is a one-file build. Windows SmartScreen may
> ask for confirmation because the EXE is not code-signed; verify the SHA-256
> above.

---

## 4. Install Python 3.13

Install **Python 3.13 x64** from [python.org](https://www.python.org/downloads/)
and enable the **py launcher** during setup. Verify it:

```powershell
py -3.13 --version
```

Expected: `Python 3.13.x`.

If `py` is not available, use the full interpreter path, for example:

```powershell
C:\Users\<you>\AppData\Local\Programs\Python\Python313\python.exe --version
```

Do **not** replace the Python runtime inside the GUI bundle. The GUI remains on
its own Python 3.11; Python 3.13 is only for the external 0.37 environment.

---

## 5. Install openEMS 0.37 into a separate venv

The example uses `C:\openEMS-0.37\venv313`. You may choose another folder, but
use the same folder consistently in the `sitecustomize.py` and in the GUI
settings.

### 5.1 Create the venv

```powershell
py -3.13 -m venv C:\openEMS-0.37\venv313
C:\openEMS-0.37\venv313\Scripts\python.exe -m pip install --upgrade pip
```

The folder name `venv313` is only a convention: **venv** = virtual environment,
**313** = Python 3.13. The GUI calls its `python.exe` directly; you do not need
to activate the venv manually.

### 5.2 Install the openEMS/CSXCAD wheels

Download the **Windows x64 / CPython 3.13** wheels for openEMS 0.37.0 and
CSXCAD 0.7.0 from [openems.de](https://openems.de/). The filenames contain
`cp313` and `win_amd64`; for example:

```powershell
C:\openEMS-0.37\venv313\Scripts\python.exe -m pip install `
  C:\openEMS-0.37\CSXCAD-0.7.0-cp313-cp313-win_amd64.whl `
  C:\openEMS-0.37\openEMS-0.37.0-cp313-cp313-win_amd64.whl
```

`pip` resolves the matching `numpy`/`scipy`/`h5py` dependencies of the wheels.
Do not install a Python 3.11 (`cp311`) wheel into this venv; it will be refused.

### 5.3 Install the simulation dependencies

The generated run script also needs these packages in the 0.37 venv:

```powershell
C:\openEMS-0.37\venv313\Scripts\python.exe -m pip install `
  numpy scipy h5py matplotlib scikit-rf
```

Why:

| Package | Used for |
|---|---|
| `numpy`, `scipy` | openEMS/CSXCAD arrays and numerics |
| `h5py` | reading/writing field and NF2FF HDF5 data |
| `matplotlib` | S-parameter/NF2FF PNGs in the headless post-processing |
| `scikit-rf` | Touchstone export (`.s1p`, `.s2p`, â€¦) |

This is the **simulation** subset. Do not install the GUI's full
`requirements.txt` into this venv; the GUI's PySide6/VTK stack belongs to the
EXE, not to the FDTD process.

### 5.4 Verify the installation

```powershell
C:\openEMS-0.37\venv313\Scripts\python.exe -c `
  "import openEMS, CSXCAD, numpy, scipy, h5py, matplotlib, skrf; `
   print(openEMS.__version__, CSXCAD.__version__); `
   print(openEMS.__file__)"
```

Expected:

```text
0.37.0 0.7.0
C:\openEMS-0.37\venv313\Lib\site-packages\openEMS\__init__.py
```

The `openEMS.__file__` must point into **`venv313`**, not into the GUI bundle.
If it points to a `_MEI...` folder, the wrong interpreter or `PYTHONPATH` is in
use.

---

## 6. Make the 0.37 DLLs visible to the venv

The Python wheels need the native DLLs from the 0.37 installation. The GUI's
runner already prepends **Settings â†’ Paths â†’ openEMS root** to `PATH` for the
generated script. In addition, CSXCAD locates its installation through
`CSXCAD_INSTALL_PATH`. The robust, per-venv solution is a `sitecustomize.py`
that is imported automatically by this venv only:

**File:** `C:\openEMS-0.37\venv313\Lib\site-packages\sitecustomize.py`

```python
import os
from pathlib import Path

ROOT = Path(r"C:\openEMS-0.37")
if ROOT.is_dir():
    os.environ["CSXCAD_INSTALL_PATH"] = str(ROOT)
    os.environ["PATH"] = str(ROOT) + os.pathsep + os.environ.get("PATH", "")
```

Replace `C:\openEMS-0.37` with your actual folder if it differs. Because the
file lives inside `venv313`, the GUI's embedded 0.36 environment is untouched.

Verify from a different working directory:

```powershell
cd C:\
C:\openEMS-0.37\venv313\Scripts\python.exe -c `
  "import os, CSXCAD; print(CSXCAD.__file__); print(os.environ.get('CSXCAD_INSTALL_PATH'))"
```

Expected: the CSXCAD module and `C:\openEMS-0.37`.

**Alternative:** if you prefer a global setup, add `C:\openEMS-0.37` to the
user `PATH`. The venv-local `sitecustomize.py` is safer because it cannot
affect an existing 0.0.36 installation used by another application.

---

## 7. Configure the GUI

Start `VisualopenEMS.exe` and open **Tools â†’ Settingsâ€¦ â†’ Paths**.

| Field | Value for this example | Meaning |
|---|---|---|
| **openEMS root** | `C:\openEMS-0.37` | folder with `openEMS.dll`, `CSXCAD.dll`, `nf2ff.dll`; **not** `openEMS.exe`, **not** `python.exe` |
| **Simulation Python** | `C:\openEMS-0.37\venv313\Scripts\python.exe` | interpreter that runs `project_run.py` |
| **Work dir** | a writable folder, e.g. `C:\VisualopenEMS\work` | simulation projects and results |

Both paths must belong to the **same** 0.37 installation. A common mistake is
to select the 0.37 Python but leave `openEMS root` at `C:\openEMS` (0.0.36).

**New in 0.13.14:** **Settings â†’ Simulation engineâ€¦** detects a 0.37
installation, shows the active engine and can switch both paths together with
one click. The active engine and the 0.37 recommendation are also shown by
**Check simulation environmentâ€¦**. The benchmark basis is
[`P0-ENGINE-COMPARISON.md`](P0-ENGINE-COMPARISON.md): 0.37 was 1.66Ã— faster on
the patch antenna, 2.09Ã— on the Wilkinson divider and 1.82Ã— on the hairpin
filter, with S-parameters within the mesh resolution. **0.0.36 remains the
fallback.**

Click **Check simulation environmentâ€¦** to run a real import probe. It reports:

- the Python version,
- the openEMS and CSXCAD versions,
- the `openEMS.__file__` / `CSXCAD.__file__` paths,
- a warning when `openEMS root` and the imported openEMS version look like
  different installations.

Click **Apply/Save**; the settings are stored in `app_settings.json` next to the
EXE (or in the source tree). No project file needs to change.

---

## 8. First simulation with 0.37

1. Open an existing project or load a small preset, e.g. **Presets â†’ Patch
   antenna 2.45 GHz**.
2. **Mesh â†’ Build CSX + Mesh + Validate**.
3. **Simulation â†’ Run Simulation**.
4. Open the **Log** tab and check the version line:

   ```text
   | openEMS 64bit -- version v0.37.0
   ```

5. With 0.37 the log should no longer warn that an explicitly forced CFL step
   is too large. openEMS 0.37 calculates its own step; the GUI forces the
   conservative step only on older builds.
6. After the run, check the S-Params and Antenna tabs. Field dumps from 0.37 use
   the complex `FieldData/FD/f0` layout; the Field Viewer accepts both 0.36 and
   0.37 files.

A first check on a small project is enough; the GUI will then use 0.37 for every
new run until you change the paths again.

---

## 9. Switching back to 0.36

You do not have to uninstall anything. In **Settings â†’ Paths** set:

| Field | 0.36 value |
|---|---|
| openEMS root | `C:\openEMS` (your existing 0.0.36 installation) |
| Simulation Python | the Python 3.11 interpreter that has openEMS 0.0.36, e.g. `C:\Python\WPy64-31150\python-3.11.5.amd64\python.exe` |

Then rebuild/run. Existing projects are unchanged. If you only installed 0.37,
you can still use the GUI's embedded 0.36 for the CSX builder and preview, but
an **external 0.36 simulation** requires the 0.36 Python environment; the
0.36 inside the EXE is not exposed as a simulation interpreter.

---

## 10. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `ModuleNotFoundError: No module named 'openEMS'` | wrong simulation Python | select `...\venv313\Scripts\python.exe` |
| `ImportError: DLL load failed while importing CSXCAD` | DLLs not visible | create `sitecustomize.py` or add `C:\openEMS-0.37` to `PATH` |
| `DLL load failed while importing _nf2ff` | same DLL issue | check `openEMS root` and `sitecustomize.py` |
| `ModuleNotFoundError: No module named 'skrf'` | missing Touchstone dependency | `...\python.exe -m pip install scikit-rf` |
| `ModuleNotFoundError: No module named 'matplotlib'` | missing post-processing dependency | `...\python.exe -m pip install matplotlib` |
| `ERROR: ... is not a supported wheel on this platform` | wheel is not `cp313`/`win_amd64` | download the Python 3.13 x64 wheel |
| Log still says `v0.0.36` | wrong interpreter or settings not saved | verify Settings â†’ Paths, restart the GUI |
| `Simulation python not found` | path typo or venv deleted | browse to the venv's `python.exe` |
| GUI starts but no simulation | work dir not writable | choose a folder under your user profile |
| S-parameters/NF2FF differ slightly from 0.36 | different timestep/mesh behaviour | expected; compare on the same mesh |
| 0.37-only API feature missing | GUI's CSX builder is 0.36 | the GUI exposes its documented primitives/ports; 0.37-only APIs are not created by the GUI |

If the GUI was started from source and uses the wrong environment, check that
the 0.37 venv is not shadowed by a `PYTHONPATH`/`APP_ROOT` entry. The generated
script appends the GUI's `APP_ROOT` (it does not prepend it) so the 0.37
packages stay first.

---

## 11. Limits and scope

- The GUI's **CSX builder, preview and Mesh Viewer** always use the embedded
  openEMS 0.0.36. This is intentional and does not prevent 0.37 simulations.
- 0.37-specific APIs that the GUI does not expose cannot be created through the
  GUI's normal geometry/port editors. Standard boxes, cylinders, polygons,
  materials, lumped/MSL ports and the documented NF2FF box work with 0.37.
- openEMS 0.37 **removed the MPI engine**; choose a supported local engine in
  the Solver Parameters.
- Cylindrical meshes and ports keep their documented restrictions; see the
  user guide.
- **Linux:** the prebuilt EXE is Windows. Linux users run the GUI from source
  (see `docs/LINUX.md`) and can point the simulation Python at a native 0.37
  build; the Windows cp313 wheel limitation does not apply there, but the GUI
  process still needs a compatible openEMS/CSXCAD binding for its own Python.

---

## 12. Installation checklist

- [ ] `VisualopenEMS.exe` 0.24.2 downloaded and SHA-256 verified
- [ ] Python 3.13 x64 installed (`py -3.13 --version`)
- [ ] `C:\openEMS-0.37\venv313` created
- [ ] openEMS 0.37.0 and CSXCAD 0.7.0 `cp313` wheels installed
- [ ] `numpy scipy h5py matplotlib scikit-rf` installed in the venv
- [ ] `sitecustomize.py` points at the 0.37 folder
- [ ] `import openEMS, CSXCAD` prints `0.37.0 0.7.0`
- [ ] GUI **Settings â†’ Paths** set to the 0.37 root and venv Python
- [ ] **Settings â†’ Simulation engineâ€¦** detects 0.37 (or the paths are set manually)
- [ ] Build Mesh + Run shows `| openEMS 64bit -- version v0.37.0`

---

## Related documents

- [README â€” Requirements and installation](../README.md#requirements)
- [German guide â€” section 3.1](ANLEITUNG_DE.md#31-openems-0036-und-037-side-by-side)
- [English guide â€” section 3.1](ANLEITUNG_EN.md#31-openems-0036-and-037-side-by-side)
- [Linux guide](LINUX.md)
- [Engine comparison: 0.37 vs 0.0.36](P0-ENGINE-COMPARISON.md)
- [Resonance / Q method in the S-Parameter viewer](RESONANCE_Q.md)
- [Changelog](../CHANGELOG.md)
