"""FDTD smoke test of the CST-style waveguide port (needs openEMS >= 0.37).

A straight WR-12 guide is cut through a metal block along x, y or z and
solved twice:

* with the new port - both port faces are 5 x 3.6 mm, much larger than the
  3.1 x 1.55 mm opening, as one would draw them in CST; the 2-D mode solver
  finds the opening, solves TE10 and openEMS feeds it from the mode files;
* with openEMS' analytic ``AddRectWaveGuidePort`` on the exact opening.

The mode-solver port must reproduce the analytic one (complex S11 and S21),
and the guide must be matched and lossless: |S21| = 0 dB, small |S11|.

    python tests/waveguide_mode_port_smoke.py            # all three axes
    python tests/waveguide_mode_port_smoke.py x          # one axis
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

A_MM, B_MM = 3.0988, 1.5494  # WR-12
PORT_Z = 4.0  # ports at -4 and +4 mm along the axis, 0.5 mm long
F0, FC = 75e9, 15e9
F = np.linspace(65e9, 85e9, 81)


def run_axis(axis: str, work: Path, analytic: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Return (S11, S21) of the straight guide along *axis*."""
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    from app.simulation.wg_modes import add_mode_solver_port

    ax = "xyz".index(axis)
    ua, va = (ax + 1) % 3, (ax + 2) % 3

    def vec(along: float, u: float, v: float) -> list[float]:
        out = [0.0, 0.0, 0.0]
        out[ax], out[ua], out[va] = along, u, v
        return out

    # CFL time step, as the app uses: the default Rennings2 method can inject
    # energy where the mesh grades from the guide into the metal.
    fdtd = openEMS(NrTS=60_000, EndCriteria=1e-5, TimeStepMethod=1)
    fdtd.SetGaussExcite(F0, FC)
    fdtd.SetTimeStepFactor(0.95)
    bc = ["PEC"] * 6
    bc[2 * ax], bc[2 * ax + 1] = "PML_8", "PML_8"
    fdtd.SetBoundaryCond(bc)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)

    metal = csx.AddMetal("block")
    metal.AddBox(vec(-20, -3, -2), vec(20, 3, 2), priority=10)
    air = csx.AddMaterial("channel", epsilon=1.0)
    air.AddBox(vec(-20, -A_MM / 2, -B_MM / 2), vec(20, A_MM / 2, B_MM / 2), priority=20)

    lines = {
        ax: np.arange(-12.0, 12.0 + 1e-9, 0.1),
        ua: _graded(A_MM / 2, 31, 3.0),
        va: _graded(B_MM / 2, 16, 2.0),
    }
    for k in range(3):
        grid.SetLines("xyz"[k], np.unique(np.round(lines[k], 6)))

    ports = []
    for number, (z0, z1) in enumerate(((-PORT_Z, -PORT_Z + 0.5), (PORT_Z, PORT_Z - 0.5)), 1):
        excite = 1.0 if number == 1 else 0.0
        if analytic:
            ports.append(fdtd.AddRectWaveGuidePort(
                number, vec(z0, -A_MM / 2, -B_MM / 2), vec(z1, A_MM / 2, B_MM / 2),
                axis, A_MM * 1e-3, B_MM * 1e-3, "TE10", excite=excite,
            ))
        else:
            # The face is 5 x 3.6 mm, much larger than the opening.
            ports.append(add_mode_solver_port(
                fdtd, csx, _Port(f"P{number}", axis), number,
                vec(z0, -2.5, -1.8), vec(z1, 2.5, 1.8),
                1e-3, F[0], F[-1], work / "port_modes", excite=excite,
            ))
    sim = work / ("sim_analytic" if analytic else "sim")
    sim.mkdir(parents=True, exist_ok=True)
    cwd = os.getcwd()
    try:
        fdtd.Run(str(sim), cleanup=True, verbose=0)
    finally:
        os.chdir(cwd)
    for p in ports:
        p.CalcPort(str(sim), F)
    return ports[0].uf_ref / ports[0].uf_inc, ports[1].uf_ref / ports[0].uf_inc


def _graded(half: float, n_half: int, outer: float, ratio: float = 1.3) -> np.ndarray:
    """Uniform lines across the opening, then cells growing by *ratio* to *outer*."""
    inner = np.linspace(-half, half, 2 * n_half + 1)
    step, pos, out = inner[1] - inner[0], half, []
    while pos < outer:
        step *= ratio
        pos = min(outer, pos + step)
        out.append(pos)
    edge = np.array(out)
    return np.unique(np.r_[-edge, inner, edge])


class _Port:
    """The PortDef fields the port builder reads."""

    def __init__(self, name: str, axis: str) -> None:
        self.name, self.direction, self.options = name, axis, {"wg_mode_index": 1}


def _db(x: np.ndarray) -> np.ndarray:
    return 20 * np.log10(np.abs(x))


def main(argv: list[str]) -> int:
    axes = argv or ["z", "x", "y"]
    failed = 0
    for axis in axes:
        # Kept after the run: port_modes/ holds the mode plots to look at.
        work = Path(tempfile.gettempdir()) / "visualopenems_wgport_smoke" / axis
        s11, s21 = run_axis(axis, work)
        a11, a21 = run_axis(axis, work, analytic=True)
        d21 = float(np.max(np.abs(s21 - a21)))
        d11 = float(np.max(np.abs(s11 - a11)))
        ok = (
            np.max(_db(s11)) < -20.0
            and np.max(np.abs(_db(s21))) < 0.05
            and d21 < 0.01
            # Both S11 sit at the ~-29 dB floor of the FDTD-discretised guide;
            # they need only agree at that level.
            and d11 < 0.03
        )
        failed += not ok
        print(
            f"{'PASS' if ok else 'FAIL'} axis {axis}: |S11| max {np.max(_db(s11)):.1f} dB, "
            f"|S21| {np.min(_db(s21)):+.3f} .. {np.max(_db(s21)):+.3f} dB; versus "
            f"openEMS' analytic TE10 port (|S11| max {np.max(_db(a11)):.1f} dB): "
            f"max |dS21| {d21:.1e}, max |dS11| {d11:.1e}"
        )
        print(f"     mode plots: {work / 'port_modes'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
