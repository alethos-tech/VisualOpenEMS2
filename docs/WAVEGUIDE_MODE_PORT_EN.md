# Waveguide port with 2-D mode solver (CST-style)

Port type **`waveguide`** ("Waveguide (2-D mode solver)") works like a CST
waveguide port. You place a port face over the end of a guide; a 2-D eigenmode
solver finds the opening in that face and computes its TE and TM modes. openEMS
then feeds the selected mode and measures it.

Requires **openEMS 0.37** for the simulation, because 0.36 cannot read the mode
files. Select the 0.37 environment in *Settings → Paths*. The GUI environment
needs scipy, h5py and matplotlib.

## Why it is needed

CST solves the port modes for you, so a port face on any cross-section just
works. openEMS has no port mode solver. Its waveguide ports take the mode as
input:

- `rect_waveguide` and `circ_waveguide` cover only those two analytic
  shapes, and the port box must equal the guide exactly.
- `AddWaveGuidePort` accepts any mode, but someone has to compute it first.

The new port type computes it before each run, from the geometry actually in the
model. This makes ridged, dog-bone and slotted guides, rounded corners and
off-centre openings usable.

## Using it

1. Add a port (*Port dialog*) and choose type **`waveguide`**.
2. **Propagation axis**: the axis normal to the port face (x, y or z).
3. **Start / Stop**: a box whose two transverse extents span the port face.
   - The face may be **larger than the opening**, as in CST. Metal inside the
     face is excluded, and the edge of the face acts as an electric wall. Avoid
     reaching into a neighbouring guide unless you want both openings in one
     port.
   - Its length along the axis is the openEMS port length; one or two cells
     is enough.
   - **sign(Stop − Start)** along the axis must point into the structure.
     *Reverse* swaps it.
4. **Mode number**: which mode to feed. Modes are counted in order of cut-off
   frequency over TE and TM together; 1 is the fundamental.
5. **Mode solver cell**:
   - *auto* gives about 40 000 cells on the face.
   - A smaller value resolves a thin slot or a fine ridge.
   - This setting is independent of the FDTD mesh.

As with any openEMS waveguide port, **the guide must continue into the PML
behind the port**. Unlike CST's, the openEMS port does not absorb on its own.

## Checking the modes before a run

**Build Mesh** runs the same solve as the simulation. For each port it writes:

- `port_modes/<port>_modes.png`: |E| and the E-field arrows of every mode.
  The excited mode is marked. This is the equivalent of CST's port mode
  overview.
- `port_modes/<port>_modes.json`: the table of modes, with cut-off and state
  in the band.
- `port_modes/<port>_mode<N>_E.h5` and `_H.h5`: the mode files openEMS reads.

The log lists every mode with its cut-off frequency. It warns when the excited
mode is below cut-off somewhere in the band, and when further modes propagate.
The port feeds and measures only the selected mode; the others are neither
absorbed nor measured.

## What it computes

The face is sampled through CSXCAD, so the highest-priority property at each
point wins, as in the FDTD:

- metal, conducting sheets and materials with κ > 1000 S/m are walls;
- everything else is open, with its ε_r.

On the open cells the solver solves:

- **TE**: −∇²H_z = k_c² H_z, with ∂H_z/∂n = 0 on the walls;
- **TM**: −∇²E_z = k_c² E_z, with E_z = 0 on the walls.

It uses cell-centred finite volumes, with the wall on the cell faces.

- **Transverse fields**: E follows from the potential, and H = ẑ × E.
- **Degenerate pairs** (square or circular guides) are rotated into a
  u-polarised and a v-polarised mode, so mode 1 is reproducible.
- **Re-entrant corners**: the field spike is clipped at the 99th percentile.
- **S-parameters** use the exact wave impedance:
  - Z_TE = k₀Z₀/β;
  - Z_TM = βZ₀/(k₀ε_r).

  openEMS's own `WaveguidePort.CalcPort` only has the air-filled TE formula.
- **Power normalisation**: between two mode-solver ports of different cross
  section, S_ij is power-normalised, with S_ij = (U_ref,i / U_inc,j) ·
  √(Z_j/Z_i).

## Limits

- **Homogeneous fill only**: the open part of the face must have a single
  ε_r. A partly filled section has hybrid modes this solver does not model.
  The log warns, and uses the most common ε_r.
- **No TEM modes**: k_c = 0 modes (several separate conductors, e.g. coax)
  are not returned. Use the coaxial or line ports for those.
- **One mode per port**: as above, only the selected mode is fed and
  measured.

## Verification

- **`tests/test_wg_modes.py`**: closed-form cut-offs with the mode order
  and the TE/TM kinds, for rectangular (TE10/TE20/TE01/TE11/TM11) and
  circular (TE11 pair, TM01) guides. It also covers:
  - a face larger than an off-centre opening;
  - x/y/z axes;
  - the mode-file layout.
- **`tests/waveguide_mode_port_smoke.py`** (openEMS 0.37): a straight WR-12
  guide in a metal block along x, y and z, with 5 × 3.6 mm port faces over
  the 3.1 × 1.55 mm opening.
  - Against openEMS's analytic `AddRectWaveGuidePort` on the exact opening:
    max |ΔS21| < 1·10⁻⁴, and |S21| = 0.000 dB.
  - |S11| ≤ −28.8 dB (analytic port: −32 dB). Both sit at the floor of the
    discretised guide.
- **Preset**: *Presets → WR62 Waveguide, CST-style Mode-Solver Ports* loads the
  WR62 preset with port faces that cover the walls.
