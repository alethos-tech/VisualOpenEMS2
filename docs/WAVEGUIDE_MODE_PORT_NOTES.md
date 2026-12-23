# CST-style waveguide port: changes and open items

Branch `waveguide-mode-port`, based on `claude-backend`. User documentation:
`docs/WAVEGUIDE_MODE_PORT_EN.md`.

## Goal

A waveguide port that works like a CST port. The user draws a port face, which
may be larger than the guide opening. A 2-D eigenmode solver finds the opening,
computes its TE and TM modes, and openEMS 0.37 feeds the selected mode from
HDF5 mode files.

## What was changed

| Area | File(s) | Change |
|---|---|---|
| Solver | `app/simulation/wg_modes.py` (new) | Samples the port face through CSXCAD (metal = wall). Solves TE (Neumann) and TM (Dirichlet) modes with finite volumes. Finds the exact opening walls and shrinks the openEMS port box to the opening. Writes the mode files, a PNG and a JSON overview. Overrides `CalcPort` with the exact TE/TM wave impedance. |
| Port registry | `app/models/port_specs.py` | Type `waveguide` is now visible in the UI, with a validator and the `show_mode_solver` flag. |
| Run script | `app/simulation/script_gen.py` | New branch for `waveguide`: solve, then `AddWaveGuidePort(E_file, H_file)`. Mode files go to `<work>/port_modes/`. |
| S-parameters | `app/postproc/sparams.py` | Power-normalised S_ij between two `waveguide` ports (√(Z_j/Z_i)). |
| Mesh | `app/meshing/port_align.py` | The opening walls the solver finds become required grid lines. |
| Mesh preview | `app/meshing/build_task.py` | *Build Mesh* runs the same solve, for the log and the PNG. It does not add an openEMS port. |
| Engine gate | `app/simulation/capabilities.py` | `waveguide` needs 0.37: `AddCoaxialPort` is used as the 0.37 marker. |
| Port dialog | `app/ui/geometry_editors.py` | New fields *Mode number* and *Mode solver cell* (stored in `PortDef.options`). |
| Preset | `app/csxcad_builder/primitives.py`, `app/ui/main_window.py` | WR62 preset with `port_type="waveguide"`, plus a menu entry. |
| Small | `settings.py`, `builder.py`, settings dialog | The new type is listed. |
| Tests | `tests/test_wg_modes.py`, `tests/waveguide_mode_port_smoke.py` | Unit tests against closed-form cut-offs, and an FDTD comparison with `AddRectWaveGuidePort` (WR-12 along x, y and z). |

## Observations worth knowing

- **openEMS mode-file convention**: the file's `x`/`y` are the transverse axes
  (axis+1)%3 and (axis+2)%3, in global drawing units. It needs H = ẑ × E.
  This was verified on all three axes.
- **`WaveguidePort.CalcPort`**: openEMS uses k·Z0/β, which is wrong for TM
  modes and for a dielectric fill. That is why the override exists.
- **Probe box over metal**: a probe box that covers a lot of metal degrades
  S11. Shrinking the box to the opening fixed it on WR-12: S11 went from
  −28.9 to −31.7 dB, against −31.9 dB for the analytic port.
- **Phase reference**: S21 phase has a constant offset of about −47° in this
  test geometry, for the analytic port as well. This is openEMS's own
  reference, not a bug.
- **Test meshes**: grading jumps of about 20× with the default Rennings2 time
  step give a non-decaying, unstable run. Use `TimeStepMethod=1` (CFL), as the
  app does.
- **Box corners**: a box corner of `-0.0` is now normalised to `0.0` (this
  was not the cause of the WR62 issue below).
- **Tooling**: neither Python environment has pytest. The unit tests were run
  through a small stand-in runner, and pytest itself has not been run.

## Open items (good first contributions)

1. **WR62 preset: S11 too high** (most important).
   - The symptom: S11 is −17 dB with the mode port against −34 dB with
     `rect_waveguide` at 10 GHz. S21 is fine, and WR-12 is fine.
   - Already ruled out: the mesh inside the guide (identical), the end
     criterion, the solver cell size, the mode-file extent, extending the
     field into the walls, and −0.0.
   - A lead: the excited pulse already differs from the first time samples.
     Compare the excitation and the probe weights openEMS actually applies.
     An earlier same-box run gave −34.5 dB, before the box-shrink and
     face-clamp changes, so bisect those.
2. **Mesh preview versus run mesh.** *Build Mesh* does not add the (shrunk)
   port box, so easyMesh may grade differently than in the run. Add a
   placeholder port box in the preview.
3. **CST import.** CST "waveguide port" currently maps to `rect_waveguide`,
   with a/b inferred from the port box. That is wrong when the CST face is
   larger than the guide. Offer the `waveguide` type instead, keeping the
   planar-port special case.
4. **Pick a face in the 3D view** to create the port, as in CST. Today
   Start/Stop are typed in.
5. **UI wording.** The type combo shows raw kinds (`waveguide` next to
   `rect_waveguide`). Show the registry `label` instead.
6. **Solver limits.** It handles homogeneous fill only (it warns on mixed
   ε_r) and has no TEM modes. Each port feeds and measures one mode only.
   Possible extensions: hybrid modes, and multi-mode ports.
7. **Responsiveness.** Check that the mode solve in *Build Mesh* runs off the
   GUI thread. It takes a few seconds per port.
8. **Docs and tests.**
   - Write a German version of the user doc.
   - Add `tests/waveguide_mode_port_smoke.py` to whatever engine-test routine
     exists.
   - Run the unit tests under real pytest.
