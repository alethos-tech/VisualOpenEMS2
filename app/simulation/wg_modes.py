"""2-D eigenmode solver for CST-style waveguide ports.

CST places a waveguide port on a face, solves the 2-D eigenmodes of whatever
cross-section lies in that face and feeds the chosen mode. openEMS can feed an
arbitrary mode too (``AddWaveGuidePort`` with ``E_WG_file`` / ``H_WG_file``,
openEMS >= 0.37), but it has no mode solver: the mode has to be supplied. This
module is that solver.

The port is a box: its two transverse extents span the face (it may be larger
than the opening, as in CST - metal inside the face is excluded and the edge of
the face is an electric wall), and its extent along the propagation axis is the
openEMS port length. The cross-section is sampled on a uniform grid; every cell
that is not metal is "open". On the open cells it solves

* TE modes: ``-lap(Hz) = kc^2 Hz`` with ``dHz/dn = 0`` on the walls,
* TM modes: ``-lap(Ez) = kc^2 Ez`` with ``Ez = 0`` on the walls,

by cell-centred finite volumes (the wall lies on the cell faces), and orders the
TE and TM modes together by cut-off frequency, as CST does. The transverse
fields follow from the potential; ``H = z x E`` is the pair openEMS expects.

Limits: the open part of the face must be homogeneous (one dielectric) - an
inhomogeneous section has hybrid modes this solver does not model - and TEM
modes (several separate conductors, e.g. a coax) have kc = 0 and are not
returned; use the coaxial / line ports for those.

The module is pure numpy/scipy apart from :func:`csx_lookup` (duck-typed CSXCAD
calls) and the lazily imported h5py/matplotlib writers.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

import numpy as np

C0 = 299_792_458.0
Z0 = 376.730313668

#: Materials conducting better than this (S/m) are treated as walls.
WALL_KAPPA = 1.0e3
#: Default number of solver cells on the port face.
DEFAULT_TARGET_CELLS = 40_000
#: Relative cut-off spacing below which two modes count as degenerate.
DEGENERATE_TOL = 5e-3

AXES = "xyz"

#: ``lookup(coord) -> (is_wall, eps_r)``; eps_r is ignored for walls.
Lookup = Callable[[Sequence[float]], tuple[bool, float]]


# --------------------------------------------------------------------------- data
@dataclass
class CrossSection:
    """The sampled port face: open (non-metal) cells on a uniform grid."""

    axis: int
    plane: float
    u: np.ndarray  #: cell centres along the first transverse axis, (axis+1) % 3
    v: np.ndarray  #: cell centres along the second transverse axis, (axis+2) % 3
    hu: float  #: cell size along u
    hv: float  #: cell size along v
    open: np.ndarray  #: bool (len(u), len(v)); the outer ring is always wall
    eps_r: float = 1.0
    notes: list[str] = field(default_factory=list)

    @property
    def h(self) -> float:
        return 0.5 * (self.hu + self.hv)

    @property
    def u_axis(self) -> int:
        return (self.axis + 1) % 3

    @property
    def v_axis(self) -> int:
        return (self.axis + 2) % 3

    def n_regions(self) -> int:
        from scipy import ndimage

        return int(ndimage.label(self.open)[1])


@dataclass
class PortMode:
    """One eigenmode; fields live on the cross-section's cell centres."""

    kind: str  #: "TE" or "TM"
    kc: float  #: cut-off wavenumber in rad per drawing unit
    psi: np.ndarray  #: Hz (TE) or Ez (TM) potential
    eu: np.ndarray
    ev: np.ndarray
    hu: np.ndarray
    hv: np.ndarray
    label: str = ""

    def kc_per_m(self, unit_m: float) -> float:
        return self.kc / float(unit_m)

    def fc_hz(self, unit_m: float, eps_r: float = 1.0) -> float:
        return self.kc_per_m(unit_m) * C0 / (2.0 * math.pi * math.sqrt(eps_r))


# --------------------------------------------------------------------------- sampling
def solver_cell(span_u: float, span_v: float, target_cells: int = DEFAULT_TARGET_CELLS) -> float:
    """Return a cell size giving roughly *target_cells* cells on the face."""
    area = abs(span_u * span_v)
    if area <= 0.0:
        raise ValueError("the port face has zero area")
    return math.sqrt(area / max(100, int(target_cells)))


def sample_cross_section(
    lookup: Lookup,
    axis: int | str,
    start: Sequence[float],
    stop: Sequence[float],
    cell: float | None = None,
    target_cells: int = DEFAULT_TARGET_CELLS,
) -> CrossSection:
    """Sample the face of the port box ``start``-``stop`` with *lookup*.

    The face is the box's transverse rectangle, taken half-way along the port
    length (or at ``start`` for a zero-length port), so a port that starts
    exactly on a metal face still sees the opening behind it. Cell faces are
    aligned to the box edges; one wall cell pads each side.
    """
    ax = AXES.index(axis) if isinstance(axis, str) else int(axis)
    ua, va = (ax + 1) % 3, (ax + 2) % 3
    lo = [min(a, b) for a, b in zip(start, stop)]
    hi = [max(a, b) for a, b in zip(start, stop)]
    span_u, span_v = hi[ua] - lo[ua], hi[va] - lo[va]
    if span_u <= 0.0 or span_v <= 0.0:
        raise ValueError(
            f"the port box needs a non-zero extent along {AXES[ua]} and {AXES[va]} "
            f"(the face normal to the propagation axis {AXES[ax]})"
        )
    h = float(cell) if cell and cell > 0.0 else solver_cell(span_u, span_v, target_cells)
    nu = max(3, int(round(span_u / h)))
    nv = max(3, int(round(span_v / h)))
    # Cell faces land exactly on the box edges; cells are nearly square.
    hu, hv = span_u / nu, span_v / nv
    u = lo[ua] + (np.arange(-1, nu + 1) + 0.5) * hu
    v = lo[va] + (np.arange(-1, nv + 1) + 0.5) * hv
    plane = 0.5 * (start[ax] + stop[ax])

    is_open = np.zeros((u.size, v.size), dtype=bool)
    eps = np.ones((u.size, v.size))
    coord = [0.0, 0.0, 0.0]
    coord[ax] = plane
    for i in range(1, u.size - 1):
        coord[ua] = float(u[i])
        for j in range(1, v.size - 1):
            coord[va] = float(v[j])
            wall, e = lookup(coord)
            if not wall:
                is_open[i, j] = True
                eps[i, j] = e
    notes: list[str] = []
    eps_r = 1.0
    if is_open.any():
        vals, counts = np.unique(np.round(eps[is_open], 6), return_counts=True)
        eps_r = float(vals[np.argmax(counts)])
        if vals.size > 1:
            notes.append(
                "inhomogeneous port face (eps_r "
                + ", ".join(f"{x:g}" for x in vals)
                + f"): modes are computed for eps_r = {eps_r:g} - place the port "
                "where the guide has a single filling for an exact mode"
            )
    return CrossSection(ax, float(plane), u, v, hu, hv, is_open, eps_r, notes)


def cross_section_from_mask(
    open_mask: np.ndarray, h: float, origin: Sequence[float] = (0.0, 0.0), axis: int = 2
) -> CrossSection:
    """Build a CrossSection from a boolean mask (tests, imported outlines)."""
    m = np.zeros((open_mask.shape[0] + 2, open_mask.shape[1] + 2), dtype=bool)
    m[1:-1, 1:-1] = open_mask
    u = origin[0] + (np.arange(-1, open_mask.shape[0] + 1) + 0.5) * h
    v = origin[1] + (np.arange(-1, open_mask.shape[1] + 1) + 0.5) * h
    return CrossSection(axis, 0.0, u, v, float(h), float(h), m)


def opening_edges(
    lookup: Lookup, cs: CrossSection, max_lines: int = 12, iterations: int = 40
) -> dict[str, list[float]]:
    """Return the exact wall coordinates of the opening, per transverse axis.

    The FDTD mesh needs lines on the walls of the opening, or its guide is
    staircased and no longer matches the solved mode (CST's mesher snaps to the
    geometry by itself). Each open/wall transition on the solver grid is
    bisected with *lookup* to the true wall position, the results are
    clustered, and an axis with more than *max_lines* distinct walls (a curved
    opening) keeps only its two outermost ones.
    """
    out: dict[str, list[float]] = {AXES[cs.u_axis]: [], AXES[cs.v_axis]: []}
    if not cs.open.any():
        return out
    for k, (centres, other, h) in enumerate(((cs.u, cs.v, cs.hu), (cs.v, cs.u, cs.hv))):
        mask = cs.open if k == 0 else cs.open.T
        # (coarse face position, row index, inner centre, outer centre)
        hits: list[tuple[float, int, float, float]] = []
        a, b = mask[:-1], mask[1:]
        for i, j in zip(*np.nonzero(a != b)):
            inner, outer = (centres[i], centres[i + 1]) if a[i, j] else (centres[i + 1], centres[i])
            hits.append((0.5 * (centres[i] + centres[i + 1]), int(j), inner, outer))
        if not hits:
            continue
        hits.sort(key=lambda t: t[0])
        clusters: list[list[tuple[float, int, float, float]]] = [[hits[0]]]
        for hit in hits[1:]:
            if hit[0] - clusters[-1][-1][0] <= 0.75 * h:
                clusters[-1].append(hit)
            else:
                clusters.append([hit])
        if len(clusters) > max_lines:
            clusters = [clusters[0], clusters[-1]]
        axis = (cs.u_axis, cs.v_axis)[k]
        cross = (cs.v_axis, cs.u_axis)[k]
        # The face edge is a wall too: an opening that fills the face ends there.
        face_lo, face_hi = centres[0] + 0.5 * h, centres[-1] - 0.5 * h
        for cluster in clusters:
            _pos, row, lo_open, hi_wall = cluster[len(cluster) // 2]
            coord = [0.0, 0.0, 0.0]
            coord[cs.axis] = cs.plane
            coord[cross] = float(other[row])
            for _ in range(iterations):
                mid = 0.5 * (lo_open + hi_wall)
                coord[axis] = mid
                if lookup(coord)[0]:
                    hi_wall = mid
                else:
                    lo_open = mid
            wall = min(max(0.5 * (lo_open + hi_wall), face_lo), face_hi)
            # "+ 0.0" turns a rounded -0.0 into 0.0: openEMS snaps a box corner
            # of -0.0 differently from 0.0 and then drives the wrong cells.
            out[AXES[axis]].append(round(wall, 9) + 0.0)
    return out


def opening_box(
    start: Sequence[float], stop: Sequence[float], axis: int | str, edges: dict[str, list[float]]
) -> tuple[list[float], list[float]]:
    """Return the port box shrunk, across the face, to the opening's bounding box.

    The mode is zero outside the opening, so this changes nothing for openEMS'
    excitation and probes, but easyMesh then sees the opening (as with an
    analytic port drawn on it) and grades the mesh towards its walls. Along
    the propagation axis the box is unchanged.
    """
    ax = AXES.index(axis) if isinstance(axis, str) else int(axis)
    new_start, new_stop = [float(v) for v in start], [float(v) for v in stop]
    for k in ((ax + 1) % 3, (ax + 2) % 3):
        vals = edges.get(AXES[k]) or []
        if len(vals) < 2:
            continue
        lo, hi = min(vals), max(vals)
        if new_start[k] <= new_stop[k]:
            new_start[k], new_stop[k] = lo, hi
        else:
            new_start[k], new_stop[k] = hi, lo
    return new_start, new_stop


# --------------------------------------------------------------------------- solver
def _laplacian(open_mask: np.ndarray, hu: float, hv: float, dirichlet: bool):
    """Return the cell-centred finite-volume -Laplacian on the open cells."""
    import scipy.sparse as sp

    index = -np.ones(open_mask.shape, dtype=int)
    n = int(open_mask.sum())
    index[open_mask] = np.arange(n)
    diag = np.zeros(n)
    mats = []
    for (du, dv), h in (((1, 0), hu), ((0, 1), hv)):
        w = 1.0 / h**2
        a = index[: index.shape[0] - du, : index.shape[1] - dv]
        b = index[du:, dv:]
        both = (a >= 0) & (b >= 0)
        i, j = a[both], b[both]
        mats.append(sp.coo_matrix((np.full(i.size, w), (i, j)), shape=(n, n)))
        np.add.at(diag, i, w)
        np.add.at(diag, j, w)
        if dirichlet:
            # A wall face sits h/2 from the cell centre: flux (psi - 0) / (h/2).
            wa = a[(a >= 0) & (b < 0)]
            wb = b[(b >= 0) & (a < 0)]
            np.add.at(diag, wa, 2.0 * w)
            np.add.at(diag, wb, 2.0 * w)
    adj = mats[0] + mats[1]
    adj = (adj + adj.T).tocsr()
    return (sp.diags(diag) - adj).tocsc(), index


def _face_gradients(
    psi: np.ndarray, open_mask: np.ndarray, hu: float, hv: float, dirichlet: bool
):
    """Return d(psi)/du, d(psi)/dv at the cell centres from the face gradients."""
    out = []
    for ax, h in ((0, hu), (1, hv)):
        p = np.moveaxis(psi, ax, 0)
        m = np.moveaxis(open_mask, ax, 0)
        a, b = p[:-1], p[1:]
        ma, mb = m[:-1], m[1:]
        g = np.zeros(a.shape)
        both = ma & mb
        g[both] = (b[both] - a[both]) / h
        if dirichlet:
            only_a = ma & ~mb
            only_b = mb & ~ma
            g[only_a] = (0.0 - a[only_a]) / (0.5 * h)
            g[only_b] = (b[only_b] - 0.0) / (0.5 * h)
        # cell gradient = mean of its two faces
        grad = np.zeros(p.shape)
        grad[:-1] += 0.5 * g
        grad[1:] += 0.5 * g
        grad[~m] = 0.0
        out.append(np.moveaxis(grad, 0, ax))
    return out[0], out[1]


def _fields(kind: str, psi: np.ndarray, cs: CrossSection):
    dirichlet = kind == "TM"
    du, dv = _face_gradients(psi, cs.open, cs.hu, cs.hv, dirichlet)
    if kind == "TE":
        eu, ev = dv, -du  # E = grad(Hz) x z
    else:
        eu, ev = -du, -dv  # E = -grad(Ez)
    return eu, ev


def _cap_singularities(eu: np.ndarray, ev: np.ndarray, open_mask: np.ndarray) -> None:
    """Clip the integrable field spike at re-entrant (270 degree) corners."""
    mag = np.hypot(eu, ev)
    vals = mag[open_mask]
    if vals.size < 16:
        return
    cap = float(np.percentile(vals, 99.0))
    if cap <= 0.0 or vals.max() < 1.5 * cap:
        return
    over = mag > cap
    eu[over] *= cap / mag[over]
    ev[over] *= cap / mag[over]


def _extend_into_walls(arr: np.ndarray, open_mask: np.ndarray) -> np.ndarray:
    """Copy the nearest open value into wall cells one cell deep.

    openEMS interpolates the mode file at its own grid nodes; a node on the
    wall line then sees the field just inside rather than half of it.
    """
    from scipy import ndimage

    if open_mask.all():
        return arr
    dist, idx = ndimage.distance_transform_edt(~open_mask, return_indices=True)
    ext = arr[tuple(idx)]
    keep = open_mask | (dist <= 1.5)
    return np.where(keep, ext, 0.0)


def _align_degenerate(modes: list[PortMode], cs: CrossSection) -> None:
    """Rotate degenerate pairs to a u-polarised and a v-polarised mode.

    Degenerate eigenvectors (square or circular guides) come out in an
    arbitrary rotation; aligning them makes "mode 1" reproducible.
    """
    k = 0
    while k + 1 < len(modes):
        a, b = modes[k], modes[k + 1]
        if a.kind != b.kind or abs(b.kc - a.kc) > DEGENERATE_TOL * max(a.kc, 1e-30):
            k += 1
            continue
        m = np.array(
            [
                [np.sum(a.eu * a.eu), np.sum(a.eu * b.eu)],
                [np.sum(a.eu * b.eu), np.sum(b.eu * b.eu)],
            ]
        )
        _, vecs = np.linalg.eigh(m)
        c, s = vecs[:, 1]  # maximises the u-component
        new = []
        for cc, ss in ((c, s), (-s, c)):
            new.append(
                PortMode(
                    a.kind,
                    a.kc,
                    cc * a.psi + ss * b.psi,
                    cc * a.eu + ss * b.eu,
                    cc * a.ev + ss * b.ev,
                    cc * a.hu + ss * b.hu,
                    cc * a.hv + ss * b.hv,
                )
            )
        new[0].label, new[1].label = "pol. u", "pol. v"
        modes[k], modes[k + 1] = new
        k += 2


def solve_modes(cs: CrossSection, n_modes: int = 6) -> list[PortMode]:
    """Return the lowest *n_modes* TE and TM modes, ordered by cut-off."""
    from scipy import ndimage
    from scipy.sparse.linalg import eigsh

    open_mask = cs.open
    n_open = int(open_mask.sum())
    if n_open < 9:
        raise ValueError(
            "the port face has no opening: every sample is metal - check that "
            "the port box covers the waveguide cross-section"
        )
    n_regions = int(ndimage.label(open_mask)[1])
    span = max(cs.u.size * cs.hu, cs.v.size * cs.hv)
    sigma = -0.01 * (math.pi / span) ** 2
    found: list[tuple[float, str, np.ndarray]] = []
    for kind in ("TE", "TM"):
        lap, _index = _laplacian(open_mask, cs.hu, cs.hv, dirichlet=(kind == "TM"))
        n_zero = n_regions if kind == "TE" else 0
        k = min(n_open - 2, n_modes + n_zero + 1)
        vals, vecs = eigsh(lap, k=k, sigma=sigma, which="LM")
        order = np.argsort(vals)
        vals, vecs = vals[order], vecs[:, order]
        tol = 1e-6 * max(float(vals.max()), 1e-30)
        for lam, vec in zip(vals, vecs.T):
            if kind == "TE" and lam < max(tol, 1e-9 * abs(sigma)):
                continue  # the constant (static) solutions, one per region
            psi = np.zeros(open_mask.shape)
            psi[open_mask] = vec
            found.append((math.sqrt(max(lam, 0.0)), kind, psi))
    found.sort(key=lambda t: t[0])
    modes: list[PortMode] = []
    for kc, kind, psi in found[:n_modes]:
        eu, ev = _fields(kind, psi, cs)
        modes.append(PortMode(kind, kc, psi, eu, ev, -ev, eu))
    _align_degenerate(modes, cs)
    for m in modes:
        _cap_singularities(m.eu, m.ev, open_mask)
        scale = float(np.max(np.hypot(m.eu, m.ev))) or 1.0
        # Sign convention: the dominant E component points along +u / +v.
        dom = m.eu if np.sum(m.eu**2) >= np.sum(m.ev**2) else m.ev
        if dom.flat[np.argmax(np.abs(dom))] < 0:
            scale = -scale
        m.eu, m.ev = m.eu / scale, m.ev / scale
        m.hu, m.hv = -m.ev, m.eu.copy()
        m.psi = m.psi / scale
    return modes


# --------------------------------------------------------------------------- output
def write_mode_files(
    cs: CrossSection, mode: PortMode, stem: Path
) -> tuple[str, str]:
    """Write the openEMS mode files ``<stem>_E.h5`` / ``<stem>_H.h5``.

    Format (openEMS >= 0.37): datasets ``/x`` and ``/y`` hold the sample
    coordinates in drawing units along the port's first and second transverse
    axes, ``/Vx`` and ``/Vy`` the field components along them, shaped
    ``(len(x), len(y))``; attribute ``Version`` = 1.0.
    """
    import h5py

    stem.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "E": (mode.eu, mode.ev),
        "H": (mode.hu, mode.hv),
    }
    paths = []
    for kind, (fu, fv) in data.items():
        path = stem.with_name(f"{stem.name}_{kind}.h5")
        with h5py.File(path, "w") as f:
            f.create_dataset("x", data=cs.u)
            f.create_dataset("y", data=cs.v)
            f.create_dataset("Vx", data=_extend_into_walls(fu, cs.open))
            f.create_dataset("Vy", data=_extend_into_walls(fv, cs.open))
            f.attrs["Version"] = 1.0
        paths.append(str(path))
    return paths[0], paths[1]


def mode_table(
    modes: list[PortMode], unit_m: float, eps_r: float, f_min: float, f_max: float
) -> list[dict]:
    """Return one row per mode: kind, cut-off and whether it propagates in band."""
    rows = []
    for n, m in enumerate(modes, start=1):
        fc = m.fc_hz(unit_m, eps_r)
        if fc <= f_min:
            state = "propagates in the whole band"
        elif fc < f_max:
            state = "cut-off inside the band"
        else:
            state = "evanescent in the band"
        rows.append(
            {
                "mode": n,
                "kind": m.kind,
                "label": m.label,
                "fc_GHz": fc / 1e9,
                "kc_per_m": m.kc_per_m(unit_m),
                "state": state,
            }
        )
    return rows


def plot_modes(
    cs: CrossSection,
    modes: list[PortMode],
    rows: list[dict],
    path: Path,
    title: str,
    selected: int,
) -> None:
    """Write a PNG with |E| and the E-field arrows of every mode (CST-style)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = len(modes)
    cols = min(3, n)
    rows_n = int(math.ceil(n / cols))
    fig, axs = plt.subplots(rows_n, cols, figsize=(4.2 * cols, 3.6 * rows_n), squeeze=False)
    step = max(1, int(max(cs.u.size, cs.v.size) / 28))
    uu, vv = np.meshgrid(cs.u, cs.v, indexing="ij")
    for k, (m, row) in enumerate(zip(modes, rows)):
        ax = axs[k // cols][k % cols]
        mag = np.where(cs.open, np.hypot(m.eu, m.ev), np.nan)
        ax.pcolormesh(cs.u, cs.v, mag.T, shading="nearest", cmap="viridis")
        ax.contour(cs.u, cs.v, cs.open.T.astype(float), levels=[0.5], colors="w", linewidths=0.8)
        sl = (slice(None, None, step), slice(None, None, step))
        msk = cs.open[sl]
        ax.quiver(
            uu[sl][msk], vv[sl][msk], m.eu[sl][msk], m.ev[sl][msk],
            color="w", scale=None, width=0.004,
        )
        mark = "  << excited" if k + 1 == selected else ""
        ax.set_title(
            f"mode {k + 1}: {m.kind} {m.label}  fc = {row['fc_GHz']:.3f} GHz{mark}",
            fontsize=9,
        )
        ax.set_aspect("equal")
        ax.set_xlabel(AXES[cs.u_axis])
        ax.set_ylabel(AXES[cs.v_axis])
    for k in range(n, rows_n * cols):
        axs[k // cols][k % cols].axis("off")
    fig.suptitle(title, fontsize=10)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=110)
    plt.close(fig)


# --------------------------------------------------------------------------- openEMS glue
def csx_lookup(csx, wall_kappa: float = WALL_KAPPA) -> Lookup:
    """Return a lookup that classifies a point of a CSXCAD model.

    Metal and conducting-sheet properties are walls, as is a material
    conducting better than *wall_kappa*; any other material (or nothing, the
    background) is open with its relative permittivity. The highest-priority
    property at the point wins, as in the FDTD itself.
    """
    metal_bit, material_bit = 4, 2  # CSProperties::METAL / ::MATERIAL

    def _eps_kappa(prop) -> tuple[float, float]:
        def _get(name: str, default: float) -> float:
            try:
                val = prop.GetMaterialProperty(name)
            except Exception:  # noqa: BLE001 - property without that value
                return default
            arr = np.atleast_1d(np.asarray(val, dtype=float))
            return float(arr.mean()) if arr.size else default

        return _get("epsilon", 1.0), _get("kappa", 0.0)

    def _classify(prop) -> tuple[bool, float] | None:
        if prop is None:
            return False, 1.0
        ptype = int(prop.GetType())
        if ptype & metal_bit:
            return True, 1.0
        if ptype & material_bit:
            eps, kappa = _eps_kappa(prop)
            return (kappa > wall_kappa), eps
        return None  # probe, dump, excitation, lumped element ...

    prims_cache: list = []

    def _slow(coord) -> tuple[bool, float]:
        if not prims_cache:
            for prim in csx.GetAllPrimitives():
                prop = prim.GetProperty()
                if int(prop.GetType()) & (metal_bit | material_bit):
                    prims_cache.append((prim.GetPriority(), prim, prop))
            prims_cache.sort(key=lambda t: -t[0])
        for _prio, prim, prop in prims_cache:
            if prim.IsInside(coord):
                res = _classify(prop)
                if res is not None:
                    return res
        return False, 1.0

    def lookup(coord: Sequence[float]) -> tuple[bool, float]:
        res = _classify(csx.GetPropertyByCoordPriority(list(coord)))
        return res if res is not None else _slow(coord)

    return lookup


def attach_wave_impedance(pobj, kind: str, kc_per_m: float, eps_r: float = 1.0) -> None:
    """Make ``pobj.CalcPort`` use the exact TE/TM wave impedance.

    openEMS' ``WaveguidePort.CalcPort`` uses ``k Z0 / beta``: the TE impedance
    of an air-filled guide. For a dielectric fill (k = n k0) it is off by n,
    and for TM modes it is the wrong formula. This override sets
    ``Z_TE = k0 Z0 / beta`` or ``Z_TM = beta Z0 / (k0 eps_r)`` and then runs
    the generic wave separation.
    """
    import types

    from openEMS.ports import Port

    def _calc(self, sim_path, freq, ref_impedance=None, ref_plane_shift=None,
              signal_type="pulse", ZL=-1):  # noqa: N803 - openEMS signature
        f = np.asarray(freq, dtype=float)
        k0 = 2.0 * np.pi * f / C0
        beta = np.sqrt((k0**2) * eps_r - kc_per_m**2 + 0j)
        beta = np.where(beta.imag > 0, np.conj(beta), beta)  # decaying root
        self.beta = beta
        if kind == "TM":
            zl = beta * Z0 / (k0 * eps_r)
        else:
            zl = k0 * Z0 / beta
        self.ZL = zl
        if ref_impedance is None:
            self.Z_ref = zl
        Port.CalcPort(self, sim_path, freq, ref_impedance, ref_plane_shift, signal_type)

    pobj.CalcPort = types.MethodType(_calc, pobj)
    pobj.mode_kind = kind
    pobj.mode_eps_r = eps_r


@dataclass
class PortFaceSolution:
    """What :func:`solve_port_face` found and wrote for one port."""

    cross_section: CrossSection
    modes: list[PortMode]
    rows: list[dict]
    mode_no: int
    e_file: str
    h_file: str
    plot: Path
    #: The port box shrunk to the opening (see :func:`opening_box`).
    port_start: list[float] = field(default_factory=list)
    port_stop: list[float] = field(default_factory=list)

    @property
    def mode(self) -> PortMode:
        return self.modes[self.mode_no - 1]


def solve_port_face(
    csx,
    port,
    number: int,
    start: Sequence[float],
    stop: Sequence[float],
    unit_m: float,
    f_min: float,
    f_max: float,
    out_dir: Path,
    log: Callable[[str], None] = print,
) -> PortFaceSolution:
    """Solve the modes of a port face in a CSXCAD model and write the results.

    Writes ``<out_dir>/<port>_modes.png`` and ``_modes.json`` (the CST-style
    mode overview) and the mode files of the selected mode, and logs the mode
    table with warnings for a mode below cut-off or extra propagating modes.
    """
    opts = dict(getattr(port, "options", {}) or {})
    mode_no = int(opts.get("wg_mode_index", 1) or 1)
    n_modes = max(mode_no, int(opts.get("wg_modes_shown", 4) or 4))
    cell = float(opts.get("wg_solver_cell", 0.0) or 0.0)
    axis = str(getattr(port, "direction", "z") or "z").strip().lower()
    name = str(getattr(port, "name", f"port{number}"))
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)

    lookup = csx_lookup(csx)
    cs = sample_cross_section(lookup, axis, start, stop, cell=cell or None)
    modes = solve_modes(cs, n_modes=n_modes)
    edges = opening_edges(lookup, cs)
    # The mesher puts lines on these (app.meshing.port_align), so the FDTD
    # guide has the walls the mode was solved for.
    try:
        port._wg_opening_lines = edges
    except AttributeError:  # a frozen/foreign port object: no mesh hints
        pass
    if mode_no > len(modes):
        raise ValueError(f"waveguide port '{name}': mode {mode_no} requested, "
                         f"the face has only {len(modes)} non-TEM modes")
    rows = mode_table(modes, unit_m, cs.eps_r, f_min, f_max)
    mode = modes[mode_no - 1]
    sel = rows[mode_no - 1]

    log(f"waveguide port '{name}' (#{number}): 2-D mode solve on the "
        f"{AXES[cs.u_axis]}{AXES[cs.v_axis]} face at {axis} = {cs.plane:g}, "
        f"{cs.u.size - 2} x {cs.v.size - 2} cells of {cs.h:.4g}, "
        f"{cs.n_regions()} opening(s), eps_r = {cs.eps_r:g}")
    for r in rows:
        flag = "  <- excited mode" if r["mode"] == mode_no else ""
        log(f"    mode {r['mode']}: {r['kind']:2s} {r['label']:6s} "
            f"fc = {r['fc_GHz']:9.4f} GHz  ({r['state']}){flag}")
    for note in cs.notes:
        log(f"  WARNING: {note}")
    if sel["state"] != "propagates in the whole band":
        log(f"  WARNING: the excited mode {mode_no} is {sel['state']} "
            f"({f_min / 1e9:g}-{f_max / 1e9:g} GHz): S-parameters below its "
            "cut-off are meaningless")
    others = [r for r in rows if r["mode"] != mode_no and r["fc_GHz"] * 1e9 < f_max]
    if others:
        log("  NOTE: further modes propagate in the band ("
            + ", ".join(f"mode {r['mode']} {r['kind']} {r['fc_GHz']:.2f} GHz" for r in others)
            + "); the port feeds and measures only the selected one")
    if cs.n_regions() > 1:
        log("  NOTE: the face holds several separate openings; each mode may "
            "span all of them (see the mode plot)")
    log("  opening walls (mesh lines): " + "; ".join(
        f"{ax} " + ", ".join(f"{v:g}" for v in vals) for ax, vals in edges.items() if vals))

    out_dir = Path(out_dir)
    e_file, h_file = write_mode_files(cs, mode, out_dir / f"{safe}_mode{mode_no}")
    summary = {
        "port": name,
        "number": number,
        "axis": axis,
        "plane": cs.plane,
        "face_axes": [AXES[cs.u_axis], AXES[cs.v_axis]],
        "cell": [cs.hu, cs.hv],
        "cells": [int(cs.u.size - 2), int(cs.v.size - 2)],
        "openings": cs.n_regions(),
        "eps_r": cs.eps_r,
        "excited_mode": mode_no,
        "modes": rows,
        "notes": cs.notes,
        "opening_walls": edges,
        "E_file": e_file,
        "H_file": h_file,
    }
    (out_dir / f"{safe}_modes.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    plot = out_dir / f"{safe}_modes.png"
    try:
        plot_modes(cs, modes, rows, plot,
                   f"Waveguide port '{name}' - port modes ({axis} = {cs.plane:g})", mode_no)
        log(f"  mode plot: {plot}")
    except Exception as exc:  # noqa: BLE001 - the plot is a convenience
        log(f"  mode plot skipped: {exc}")
    port_start, port_stop = opening_box(start, stop, cs.axis, edges)
    return PortFaceSolution(
        cs, modes, rows, mode_no, e_file, h_file, plot, port_start, port_stop
    )


def add_mode_solver_port(
    fdtd,
    csx,
    port,
    number: int,
    start: Sequence[float],
    stop: Sequence[float],
    unit_m: float,
    f_min: float,
    f_max: float,
    out_dir: Path,
    excite: float,
    **port_kw,
):
    """Solve the port face's modes and add the chosen one as an openEMS port.

    Calls ``AddWaveGuidePort(..., E_file=..., H_file=...)`` (openEMS 0.37) and
    gives the port the exact TE/TM wave impedance for ``CalcPort``.
    """
    symmetry = port_kw.pop("symmetry", None)
    sol = solve_port_face(csx, port, number, start, stop, unit_m, f_min, f_max, out_dir)
    name = str(getattr(port, "name", f"port{number}"))
    if symmetry is not None:
        # A symmetry wall must match the mode's parity on the port face, or the
        # half guide cannot carry it (PEC on a plane where E lies: cut-off).
        from app.meshing.symmetry import check_port_mode

        problems = check_port_mode(sol.cross_section, sol.mode, symmetry, name)
        if problems:
            raise RuntimeError("symmetry plane does not fit the port mode: " + "; ".join(problems))
    axis = str(getattr(port, "direction", "z") or "z").strip().lower()
    mode, cs = sol.mode, sol.cross_section
    e_file, h_file = sol.e_file, sol.h_file
    kc_m = mode.kc_per_m(unit_m)
    try:
        pobj = fdtd.AddWaveGuidePort(
            number, sol.port_start, sol.port_stop, axis, None, None, kc_m,
            excite=excite, E_file=e_file, H_file=h_file, **port_kw,
        )
    except TypeError as exc:
        raise RuntimeError(
            f"waveguide port '{name}': this openEMS cannot read mode files "
            f"({exc}); the 2-D mode-solver port needs openEMS 0.37 - select the "
            "0.37 environment in Settings -> Paths"
        ) from exc
    attach_wave_impedance(pobj, mode.kind, kc_m, cs.eps_r)
    return pobj
