"""Qt-free mesh build + validate core.

Extracted from ``MainWindow._build_and_validate`` so the heavy easyMesh /
validator / CSX-XML-export work can run in a worker thread. Only plain Python +
CSXCAD/openEMS is used here — no Qt, no matplotlib, no GUI state. The GUI
wrapper (:meth:`MainWindow._on_build_mesh`) keeps the patch-preset fallback, the
mesh viewer update, the result recording and the matplotlib PNG preview on the
GUI thread.

``log`` is an optional ``callable(str)``; the GUI passes its thread-safe
``_log`` (which queues onto the GUI thread).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.csxcad_builder.quantize import f32 as _f32
from app.csxcad_builder.quantize import inflate_sheet_box, zero_extent_axes
from app.models.port_specs import port_axes, validate_port
from app.models.port_width import lumped_port_direction_error


# easyMesh's mesh hint for ports (decorateOriginalMethods.default_auto_mesh_hint_for_ports).
_PORT_MESH_HINT = {"is_port": True, "metal_edge_res": None, "dirs": "xyz"}


class _PortMeshBox:
    """Stand-in for an openEMS port object in easyMesh's primitive registry.

    easyMesh meshes a port from its ``start``/``stop``/``priority`` only.
    """

    def __init__(self, start, stop, priority: int = 0) -> None:
        import numpy as np

        self.start = np.array(start, np.double)
        self.stop = np.array(stop, np.double)
        self.priority = priority


@dataclass
class MeshBuildResult:
    """Everything the GUI needs from a mesh build."""

    lines: list[str] = field(default_factory=list)
    csx: object = None
    fdtd: object = None
    #: auto grid (per axis) BEFORE the manual Mesh-Editor overrides were applied
    auto_mesh_lines: dict = field(default_factory=dict)
    #: :class:`app.meshing.timing.MeshTiming` of this build (None without a mesh)
    timing: object = None
    #: :class:`app.meshing.coord_diag.CoordDiag` of this build (Phase-0 probe)
    coord_diag: object = None
    #: :class:`app.meshing.critical_cells.CriticalCell` list (Mesh Viewer marks)
    critical_cells: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _domain_grid_lines(primitives, mesh, boundary, targets):
    """FDTD domain box corners from the geometry bbox + air margin, or None."""
    import math

    from app.meshing.bounds import cartesian_primitive_bbox
    from app.meshing.rules import air_margin_units

    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for pr in primitives:
        bb = cartesian_primitive_bbox(pr)
        if bb is None:
            continue
        for i in range(3):
            lo[i] = min(lo[i], float(bb[0][i]))
            hi[i] = max(hi[i], float(bb[1][i]))
    if not all(math.isfinite(v) for v in lo):
        return None
    margins = air_margin_units(mesh, list(boundary.air_margin), targets)
    dlo = [lo[i] - float(margins[2 * i]) for i in range(3)]
    dhi = [hi[i] + float(margins[2 * i + 1]) for i in range(3)]
    from app.meshing.symmetry import clip_box

    return clip_box(dlo, dhi, boundary)


def build_scene_csx(
    project,
    primitives,
    work_dir: Path | str,
    log: Callable[[str], None] | None = None,
) -> MeshBuildResult:
    """Build the CSX (geometry + ports + boundary) WITHOUT meshing.

    The grid is set to the domain box (geometry bbox + air margin) only, so the
    Mesh Viewer shows the geometry, the FDTD domain and the NF2FF box and the
    user can add every mesh line by hand (Mesh Editor). Nothing is written to
    disk (no csx.xml). ``auto_mesh_lines`` holds the domain-corner base grid so
    editor edits build up the grid visibly.
    """
    return build_mesh_and_validate(
        project, primitives, work_dir, log=log, build_mesh=False
    )


def build_mesh_and_validate(
    project,
    primitives,
    work_dir: Path | str,
    log: Callable[[str], None] | None = None,
    build_mesh: bool = True,
) -> MeshBuildResult:
    """Build the CSX, (optionally) run easyMesh / validate / export ``csx.xml``.

    With ``build_mesh=False`` the CSX is built with the geometry, ports and
    boundary but NO easyMesh; the grid is set to the domain box only (see
    :func:`build_scene_csx`). Returns the report lines plus the live CSX/FDTD
    objects. Raises on hard errors (the caller reports them); soft warnings are
    appended to ``lines``.
    """
    import json
    import warnings

    import numpy as np

    from app.meshing.coord_diag import analyse_coord_diag, min_cellsize_units
    from app.meshing.coord_diag import report_lines as coord_report_lines
    from app.meshing.coord_diag import requested_min_cellsize, source_coordinates
    from app.meshing.critical_cells import find_critical_cells, source_summary
    from app.meshing.critical_cells import summary_line as critical_summary
    from app.meshing.easy_wrapper import apply_boundary, enhance_csx, enhance_fdtd, generate_mesh
    from app.meshing.repair import enforced_floors, protected_coordinates, repair_report
    from app.meshing.repair import min_cell as grid_min_cell
    from app.meshing.repair import unit_label
    from app.meshing.rules import compute_targets
    from app.meshing.timing import analyse_mesh_timing, report_lines
    from app.meshing.validators import report_to_lines, validate_mesh
    from app.meshing.preview import export_csx_xml
    from openEMS import openEMS
    from CSXCAD import ContinuousStructure

    def _log(msg: str) -> None:
        if log is not None:
            log(msg)

    work_dir = Path(work_dir)
    lines: list[str] = []
    timing = None
    coord = None
    critical: list = []

    # Mesh spec with the antenna-mode overrides applied (no-op when the mode is
    # off). The excitation centre frequency still comes from the project's
    # design frequency, NOT from the meshing reference f_max.
    mesh = project.effective_mesh()
    _cs = 1 if mesh.is_cylindrical else 0
    FDTD = openEMS(NrTS=1000, EndCriteria=1e-3, CoordSystem=_cs)
    f0 = project.mesh.target_frequency or 2.45e9
    fc = 0.5 * abs(project.mesh.stop_frequency - project.mesh.start_frequency) or 1e6
    FDTD.SetGaussExcite(f0, fc)
    CSX = ContinuousStructure(CoordSystem=_cs)
    FDTD.SetCSX(CSX)
    primitives_mesh_setup: dict = {}
    CSX = enhance_csx(CSX, primitives_mesh_setup)
    FDTD = enhance_fdtd(FDTD, primitives_mesh_setup)
    targets = compute_targets(mesh, eps_max=1.0)
    apply_boundary(FDTD, project.boundary, mesh, targets)
    CSX.GetGrid().SetDeltaUnit(mesh.unit_to_meters())

    mat_by_name = {m.name: m for m in project.materials}
    # Imported CST projects often carry a whole material library while only a
    # few entries are actually assigned.  Creating a CSX property for every
    # library entry makes openEMS print "No primitives found in property: ..."
    # for each unused one (which looks like missing copper).  Only material
    # names used by a primitive need a property.
    used_materials = {
        str(pr.get("material") or "copper").lower()
        for pr in primitives
        if str(pr.get("kind", "box")) != "lumped"
    }
    props: dict = {}
    sheet_boxes: list = []  # (box, axes) widened after the mesh is built
    for mat in project.materials:
        if mat.name.lower() not in used_materials:
            continue
        if mat.kind == "pec":
            props[mat.name] = CSX.AddMetal(mat.name)
        elif mat.kind == "dielectric":
            kwargs = {"epsilon": mat.epsilon}
            if mat.kappa:
                kwargs["kappa"] = mat.kappa
            props[mat.name] = CSX.AddMaterial(mat.name, **kwargs)
        elif mat.kind == "conducting_sheet":
            props[mat.name] = CSX.AddConductingSheet(mat.name, conductivity=mat.kappa)

    def _prop_for(mat_name: str):
        if mat_name in props:
            return props[mat_name]
        m = mat_by_name.get(mat_name)
        if m is None:
            if mat_name in ("copper", "pec") or "copper" in mat_name:
                props[mat_name] = CSX.AddMetal(mat_name)
            else:
                props[mat_name] = CSX.AddMaterial(mat_name, epsilon=2.2)
            return props[mat_name]
        if m.kind == "pec":
            props[mat_name] = CSX.AddMetal(m.name)
        elif m.kind == "conducting_sheet":
            props[mat_name] = CSX.AddConductingSheet(m.name, conductivity=m.kappa)
        else:
            kwargs = {"epsilon": m.epsilon}
            if m.kappa:
                kwargs["kappa"] = m.kappa
            props[mat_name] = CSX.AddMaterial(m.name, **kwargs)
        return props[mat_name]

    for pr in primitives:
        kind = pr.get("kind", "box")
        name = str(pr.get("name", "prim"))
        if mesh.is_cylindrical:
            from app.meshing.polar import ensure_polar_primitive

            ensure_polar_primitive(kind, name)
        if kind == "lumped":
            from app.csxcad_builder.lumped import add_lumped_element

            add_lumped_element(CSX, pr)
            continue
        mat = pr.get("material", "copper")
        pri = int(pr.get("priority", 10))
        prop = _prop_for(mat)
        if kind == "box":
            _start = [_f32(x) for x in pr["start"]]
            _stop = [_f32(x) for x in pr["stop"]]
            _box = prop.AddBox(start=_start, stop=_stop, priority=pri)
            _md = mat_by_name.get(mat)
            if _md is not None:
                _sheet = _md.kind in ("pec", "conducting_sheet")
            else:  # unnamed metal fallback, see _prop_for()
                _sheet = mat in ("copper", "pec") or "copper" in mat
            if _sheet:
                _axes = zero_extent_axes(_start, _stop)
                if _axes:  # widened after meshing, see inflate_sheet_box()
                    sheet_boxes.append((_box, _axes))
            if pr.get("edges2grid"):
                try:
                    FDTD.AddEdges2Grid(
                        dirs=pr.get("edges2grid", "xy"),
                        properties=prop,
                        metal_edge_res=pr.get("metal_edge_res"),
                    )
                except Exception as e:  # noqa: BLE001
                    _log(f"AddEdges2Grid warning: {e}")
        elif kind == "cylinder":
            prop.AddCylinder(
                [_f32(x) for x in pr["start"]],
                [_f32(x) for x in pr["stop"]],
                float(pr.get("radius", 0.5)),
                priority=pri,
            )
        elif kind == "cylindrical_shell":
            width = float(pr.get("shell_width", 0.0) or 0.0)
            if width <= 0.0:
                raise ValueError(
                    f"Cylindrical shell primitive '{name}' needs a wall thickness > 0"
                )
            prop.AddCylindricalShell(
                [_f32(x) for x in pr["start"]],
                [_f32(x) for x in pr["stop"]],
                float(pr.get("radius", 0.5)),
                width,
                priority=pri,
            )
        elif kind == "rotpoly":
            pts = pr.get("points") or []
            if len(pts) < 3:
                raise ValueError(f"RotPoly primitive '{name}' needs >= 3 points")
            # points are 2-D [u, v] pairs in the plane defined by norm_dir;
            # CSXCAD expects columnar [us, vs].
            us = [_f32(pt[0]) for pt in pts]
            vs = [_f32(pt[1]) for pt in pts]
            angle = pr.get("angle") or [0.0, 6.283185307179586]
            if len(angle) != 2:
                angle = [0.0, float(angle)]
            prop.AddRotPoly(
                [us, vs],
                pr.get("norm_dir", "x"),
                _f32(pr.get("elevation", 0.0)),
                pr.get("rot_axis", "z"),
                [float(angle[0]), float(angle[1])],
                priority=pri,
            )
        elif kind in ("wire", "curve"):
            pts = [pt for pt in (pr.get("points") or []) if len(pt) >= 3]
            if len(pts) < 2:
                raise ValueError(
                    f"{kind.capitalize()} primitive '{name}' needs >= 2 points"
                )
            cols = [[_f32(pt[k]) for pt in pts] for k in range(3)]
            if kind == "wire":
                prop.AddWire(
                    cols,
                    float(pr.get("radius", 0.5)),
                    priority=pri,
                )
            else:
                prop.AddCurve(cols, priority=pri)
        elif kind == "polygon":
            pts = pr.get("points") or []
            if len(pts) < 3:
                raise ValueError(f"Polygon primitive '{name}' needs >= 3 points")
            # CSXCAD expects columnar [xs, ys], NOT a list of [x, y] pairs
            xs = [_f32(pt[0]) for pt in pts]
            ys = [_f32(pt[1]) for pt in pts]
            length = float(pr.get("length") or 0.0)
            if length > 0:
                prop.AddLinPoly(
                    [xs, ys],
                    pr.get("axis", "z"),
                    _f32(pr.get("coord", 0)),
                    _f32(length),
                    priority=pri,
                )
            else:
                prop.AddPolygon(
                    [xs, ys],
                    pr.get("axis", "z"),
                    _f32(pr.get("coord", 0)),
                    priority=pri,
                )
        elif kind == "sphere":
            center = [_f32(x) for x in pr.get("center", [])]
            if len(center) != 3:
                raise ValueError(f"Sphere primitive '{name}' needs a 3D center")
            prop.AddSphere(center, float(pr.get("radius", 0.5)), priority=pri)
        elif kind == "spherical_shell":
            center = [_f32(x) for x in pr.get("center", [])]
            if len(center) != 3:
                raise ValueError(
                    f"Spherical shell primitive '{name}' needs a 3D center"
                )
            width = float(pr.get("shell_width", 0.0) or 0.0)
            if width <= 0.0:
                raise ValueError(
                    f"Spherical shell primitive '{name}' needs a wall thickness > 0"
                )
            prop.AddSphericalShell(
                center,
                float(pr.get("radius", 0.5)),
                width,
                priority=pri,
            )
        elif kind == "stl":
            from app.csxcad_builder.triangle_mesh import add_triangle_mesh

            path = pr.get("path") or pr.get("mesh_path")
            stl_path = pr.get("stl_path") or ""
            if stl_path and not Path(stl_path).exists():
                stl_path = ""
            if (not path or not Path(path).exists()) and (not stl_path):
                raise FileNotFoundError(f"STL primitive '{name}' missing: {path}")
            tris = None
            if path and Path(path).exists() and Path(path).suffix.lower() == ".npy":
                tris = np.load(path)
            # CSXCAD has no AddMesh — use Polyhedron / PolyhedronReader
            add_triangle_mesh(
                prop,
                name=name,
                triangles=tris,
                stl_path=stl_path or None,
                mesh_path=path if path and Path(path).exists() else None,
                priority=pri,
                align=bool(getattr(mesh, "align_coordinates", True)),
            )
            if pr.get("edges2grid"):
                try:
                    FDTD.AddEdges2Grid(
                        dirs=pr.get("edges2grid", "xy"),
                        properties=prop,
                        metal_edge_res=pr.get("metal_edge_res"),
                    )
                except Exception as e:  # noqa: BLE001
                    _log(f"AddEdges2Grid warning (stl): {e}")
        else:
            raise ValueError(f"Unknown primitive kind: {kind}")

    # MSL ports need the generated grid lines -> build them after the mesh.
    # Switched-off ports are not part of the run (script_gen drops them before
    # numbering, so the run's mesh has no lines at their coordinates) — skip them
    # here as well so the preview mesh matches the simulated one.
    active_ports = [p for p in project.ports if bool(getattr(p, "active", True))]
    deferred_msl_ports: list[tuple[int, object, list, list]] = []
    deferred_coax_ports: list[tuple[int, object, list, list]] = []
    deferred_strip_ports: list[tuple[int, object, list, list]] = []
    deferred_cpw_ports: list[tuple[int, object, list, list]] = []
    deferred_curve_ports: list[tuple[int, object, list, list]] = []
    for idx, port in enumerate(active_ports, start=1):
        start = [_f32(x) for x in port.start]
        stop = [_f32(x) for x in port.stop]
        excite = 1.0 if port.excite_port else 0.0
        if port.type == "msl":
            deferred_msl_ports.append((idx, port, start, stop))
        elif port.type == "coaxial":
            deferred_coax_ports.append((idx, port, start, stop))
        elif port.type == "stripline":
            deferred_strip_ports.append((idx, port, start, stop))
        elif port.type == "cpw":
            deferred_cpw_ports.append((idx, port, start, stop))
        elif port.type == "curve":
            deferred_curve_ports.append((idx, port, start, stop))
        elif port.type == "rect_waveguide":
            try:
                a_wg = float(getattr(port, "wg_a", 0.0) or 0.0)
                b_wg = float(getattr(port, "wg_b", 0.0) or 0.0)
                if a_wg <= 0.0 or b_wg <= 0.0:
                    raise ValueError(
                        "waveguide width a / height b are not set (Port dialog)"
                    )
                unit = float(project.mesh.unit_to_meters())
                FDTD.AddRectWaveGuidePort(
                    idx,
                    start,
                    stop,
                    port.direction,
                    a_wg * unit,
                    b_wg * unit,
                    str(getattr(port, "wg_mode", "") or "TE10").strip().upper(),
                    excite=excite,
                )
            except Exception as e:  # noqa: BLE001
                _log(f"rect_waveguide port preview failed: {e}")
        elif port.type == "circ_waveguide":
            try:
                radius = float(getattr(port, "wg_radius", 0.0) or 0.0)
                if radius <= 0.0:
                    raise ValueError(
                        "circular waveguide radius is not set (Port dialog)"
                    )
                unit = float(project.mesh.unit_to_meters())
                from app.simulation.script_gen import _circ_wg_mode_funcs

                e_func, h_func, kc = _circ_wg_mode_funcs(
                    radius,
                    str(getattr(port, "wg_mode", "") or "TE11").strip().upper(),
                    float(getattr(port, "wg_pol_ang", 0.0) or 0.0),
                    unit,
                )
                FDTD.AddWaveGuidePort(
                    idx,
                    start,
                    stop,
                    port.direction,
                    e_func,
                    h_func,
                    kc,
                    excite=excite,
                )
            except Exception as e:  # noqa: BLE001
                _log(f"circ_waveguide port preview failed: {e}")
        elif port.type == "waveguide":
            # CST-style port: the run script solves the port face's modes. The
            # mesh build does the same solve, so the modes can be checked
            # before a run (log + port_modes/<port>_modes.png); the openEMS
            # port itself (mode files, openEMS 0.37) is left to the run.
            if build_mesh:
                try:
                    from app.simulation.wg_modes import solve_port_face

                    b_start, b_stop = port.oriented(start, stop)
                    _sol = solve_port_face(
                        CSX,
                        port,
                        idx,
                        b_start,
                        b_stop,
                        float(project.mesh.unit_to_meters()),
                        float(project.mesh.start_frequency),
                        float(project.mesh.stop_frequency),
                        work_dir / "port_modes",
                        log=_log,
                    )
                    # The run adds this port with AddWaveGuidePort, and the
                    # easyMesh wrapper registers its box as a mesh primitive.
                    # Register the same box here, so the preview grid is the
                    # grid the solver builds.
                    primitives_mesh_setup[
                        _PortMeshBox(_sol.port_start, _sol.port_stop)
                    ] = dict(_PORT_MESH_HINT)
                except Exception as e:  # noqa: BLE001 - a preview, not the run
                    _log(f"waveguide port '{port.name}': mode preview failed: {e}")
        else:
            # openEMS raises a bare "start and stop may not be identical in
            # excitation direction"; name the port and axis instead.
            error = lumped_port_direction_error(port, start=start, stop=stop)
            if error:
                raise ValueError(error)
            FDTD.AddLumpedPort(
                idx,
                port.resistance,
                start,
                stop,
                port.direction,
                excite,
                priority=15,
            )

    if build_mesh:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            # Authored coordinates: a repair must never remove one of these
            # lines (genuine gaps, port faces, dump/NF2FF edges, manual lines).
            try:
                _protected = protected_coordinates(
                    source_coordinates(project, primitives, mesh.manual_mesh_lines)
                )
            except Exception:  # noqa: BLE001 — protection must not block a build
                _protected = None
            try:
                from app.meshing.stl_planes import stl_plane_setup

                _stl_planes = stl_plane_setup(project, primitives, mesh.manual_mesh_lines)
            except Exception as e:  # noqa: BLE001 — never block a build
                _log(f"imported-solid face planes skipped: {e}")
                _stl_planes = None
            setup = generate_mesh(
                CSX,
                mesh,
                project.boundary,
                targets,
                primitives_mesh_setup=primitives_mesh_setup,
                ports=active_ports,
                protected=_protected,
                stl_planes=_stl_planes,
            )
        # Zero-thickness PEC sheets only get their 1 nm thickness once the grid
        # exists — the mesher must see the authored geometry.
        for _box, _axes in sheet_boxes:
            inflate_sheet_box(_box, _axes)
    else:
        # Scene only: no easyMesh — set the grid to the domain box corners so the
        # viewer shows geometry + domain (+ NF2FF) and the editor can add lines.
        setup = {}
        domain = _domain_grid_lines(primitives, mesh, project.boundary, targets)
        if domain is None:
            raise ValueError("No geometry / primitives to size the domain from")
        _grid = CSX.GetGrid()
        for _d in range(3):
            _grid.SetLines(_d, [float(domain[0][_d]), float(domain[1][_d])])
        setup["auto_mesh_lines"] = {
            "x": [float(domain[0][0]), float(domain[1][0])],
            "y": [float(domain[0][1]), float(domain[1][1])],
            "z": [float(domain[0][2]), float(domain[1][2])],
        }
        _log("Scene prepared (geometry + domain + NF2FF box; no mesh built)")

    # MSL ports need the grid: AddMSLPort(nr, metal, start, stop, prop_dir, exc_dir)
    from app.simulation.msl import extend_zero_propagation, resolve_msl_axes

    for idx, port, start, stop in (deferred_msl_ports if build_mesh else []):
        try:
            prop_dir, exc_dir = resolve_msl_axes(port)
            # A CST/mesh-viewer MSL port may sit exactly on a plane (zero length
            # along the line).  The generator extends it by one grid cell; the
            # preview must do the same, otherwise openEMS rejects it with
            # "Start coordinate must not be equal to stop coordinate".
            pi = ("x", "y", "z").index(prop_dir)
            start, stop, widened = extend_zero_propagation(
                start,
                stop,
                prop_dir,
                CSX.GetGrid().GetLines(pi),
                reverse=bool(getattr(port, "reverse", False)),
            )
            if widened:
                _log(
                    f"MSL port '{port.name}': zero length along {prop_dir} -> "
                    f"extended by one cell"
                )
            start, stop = port.oriented(start, stop)
            metal = CSX.AddMetal(f"msl_{idx}_{port.name}_strip")
            FDTD.AddMSLPort(
                idx,
                metal,
                start,
                stop,
                prop_dir,
                exc_dir,
                Feed_R=float(getattr(port, "resistance", 50.0) or 50.0),
                excite=1.0 if port.excite_port else 0.0,
                priority=15,
            )
        except Exception as e:  # noqa: BLE001
            _log(f"MSL port '{port.name}' preview failed: {e}")

    # Coaxial port preview: the embedded 0.36 bindings cannot create a
    # CoaxialPort, so draw the same conductors/dielectric the 0.37 port will
    # add. This is visual only; the generated script creates the real port.
    for idx, port, start, stop in (deferred_coax_ports if build_mesh else []):
        try:
            error = validate_port(port, start=start, stop=stop)
            if error:
                raise ValueError(error)
            b_start, b_stop = port.oriented(start, stop)
            r_i = float(getattr(port, "coax_r_i", 0.0) or 0.0)
            r_o = float(getattr(port, "coax_r_o", 0.0) or 0.0)
            r_os = float(getattr(port, "coax_r_os", 0.0) or 0.0)
            pec_name = str(
                getattr(port, "coax_pec_material", "")
                or getattr(port, "metal", "")
                or "copper"
            )
            pec = _prop_for(pec_name)
            pec.AddCylinder(b_start, b_stop, r_i, priority=15)
            pec.AddCylindricalShell(
                b_start,
                b_stop,
                0.5 * (r_o + r_os),
                r_os - r_o,
                priority=15,
            )
            dielectric_name = str(
                getattr(port, "coax_dielectric_material", "") or ""
            ).strip()
            if dielectric_name:
                _prop_for(dielectric_name).AddCylindricalShell(
                    b_start,
                    b_stop,
                    0.5 * (r_i + r_o),
                    r_o - r_i,
                    priority=14,
                )
            _log(
                f"Coaxial port '{port.name}' preview (openEMS 0.37 creates the "
                "port geometry at run time)"
            )
        except Exception as e:  # noqa: BLE001
            _log(f"Coaxial port '{port.name}' preview failed: {e}")

    # Stripline/CPW/curve preview: draw the metal the 0.37 port will add; the
    # probes and the actual port are created only in the generated script.
    for idx, port, start, stop in (deferred_strip_ports if build_mesh else []):
        try:
            error = validate_port(port, start=start, stop=stop)
            if error:
                raise ValueError(error)
            prop_dir, height_axis = port_axes(port, start, stop)
            b_start, b_stop = port.oriented(start, stop)
            metal_name = str(getattr(port, "metal", "") or "copper")
            _prop_for(metal_name).AddBox(
                start=b_start, stop=b_stop, priority=15
            )
            _log(
                f"Stripline port '{port.name}' preview (prop={prop_dir}, "
                f"height={height_axis})"
            )
        except Exception as e:  # noqa: BLE001
            _log(f"Stripline port '{port.name}' preview failed: {e}")
    for idx, port, start, stop in (deferred_cpw_ports if build_mesh else []):
        try:
            error = validate_port(port, start=start, stop=stop)
            if error:
                raise ValueError(error)
            prop_dir, gap_axis = port_axes(port, start, stop)
            b_start, b_stop = port.oriented(start, stop)
            metal_name = str(getattr(port, "metal", "") or "copper")
            _prop_for(metal_name).AddBox(
                start=b_start, stop=b_stop, priority=15
            )
            _log(
                f"CPW port '{port.name}' preview (prop={prop_dir}, "
                f"gap_dir={gap_axis})"
            )
        except Exception as e:  # noqa: BLE001
            _log(f"CPW port '{port.name}' preview failed: {e}")
    for idx, port, start, stop in (deferred_curve_ports if build_mesh else []):
        try:
            error = validate_port(port, start=start, stop=stop)
            if error:
                raise ValueError(error)
            b_start, b_stop = port.oriented(start, stop)
            metal_name = str(getattr(port, "metal", "") or "copper")
            _prop_for(metal_name).AddCurve(
                [
                    [b_start[0], b_stop[0]],
                    [b_start[1], b_stop[1]],
                    [b_start[2], b_stop[2]],
                ],
                priority=15,
            )
            _log(f"Curve port '{port.name}' preview")
        except Exception as e:  # noqa: BLE001
            _log(f"Curve port '{port.name}' preview failed: {e}")

    if build_mesh:
        report = validate_mesh(
            CSX,
            targets,
            ports=active_ports,
            max_grading=mesh.effective_max_grading_ratio(),
            coord_system=mesh.coord_system,
            boundary=project.boundary,
        )
        lines.extend(report_to_lines(report))
        # Timing / feasibility picture of THIS mesh (smallest cell -> timestep,
        # cells per wavelength, DFT resolution vs. the sweep) so the developer
        # can judge the simulation before it starts.
        _eps_max = max(
            [float(getattr(m, "epsilon", 1.0) or 1.0) for m in project.materials]
            or [1.0]
        )
        timing = analyse_mesh_timing(
            CSX, mesh, project.sim, targets, eps_max=_eps_max
        )
        lines.extend(report_lines(timing))
        # Phase-0 coordinate probe (read-only, no behaviour change): count
        # near-duplicate grid lines, authored coordinates without a grid line
        # and cells far below the requested min_cellsize.
        coord = analyse_coord_diag(
            CSX,
            project,
            primitives,
            mesh,
            targets,
            manual_lines=mesh.manual_mesh_lines,
            unit=str(getattr(mesh, "drawing_unit", "mm") or "mm"),
            unit_m=float(mesh.unit_to_meters()),
        )
        lines.extend(coord_report_lines(coord))
        # Critical cells as 3-D boxes: the same thresholds the validators use,
        # so the Mesh Viewer can show *where* a finding sits (right-click toggle).
        try:
            _grid_lines: dict = {}
            for _ax in "xyz":
                try:
                    _grid_lines[_ax] = np.asarray(
                        CSX.GetGrid().GetLines(_ax), dtype=float
                    )
                except Exception:  # noqa: BLE001
                    _grid_lines[_ax] = np.asarray([], dtype=float)
            # P2: name the source that forced each flagged cell (switchable).
            _sources = None
            if bool(getattr(mesh, "diagnose_cell_sources", True)):
                _sources = source_coordinates(
                    project, primitives, mesh.manual_mesh_lines
                )
            critical = find_critical_cells(
                _grid_lines,
                targets,
                # Only what the user asked for: the derived fallback of
                # min_cellsize_units would mark every ordinary graded cell.
                min_cellsize=requested_min_cellsize(mesh),
                sources=_sources,
                accepted=getattr(mesh, "accepted_cells", None),
            )
            lines.append("")
            lines.append(critical_summary(critical))
            if _sources is None:
                lines.append(
                    "Fine-cell attribution off (MeshSpec.diagnose_cell_sources)"
                )
            else:
                lines.extend(source_summary(critical))
        except Exception as e:  # noqa: BLE001 — a mark list must not fail the build
            critical = []
            lines.append(f"(critical-cell marks failed: {e})")
        manual = setup.get("manual_mesh_lines") if isinstance(setup, dict) else None
        if manual:
            lines.append("")
            lines.append("Manual mesh lines (Mesh Editor):")
            for _k in sorted(manual):
                _s = manual[_k]
                _extra = (
                    f", {_s['replaced']} snapped"
                    if _s.get("replaced")
                    else ""
                )
                lines.append(
                    f"  {_k}: +{_s['added']} / -{_s['removed']}{_extra}"
                )
                if _s.get("drift", 0.0) > 0.0:
                    lines.append(
                        f"    (removal snapped by up to {_s['drift']:.4g} to the nearest line)"
                    )
                for _c in _s.get("missed", []):
                    lines.append(
                        f"    WARNING: no grid line near {_c:.4g} to remove "
                        "(did the mesh change?)"
                    )
                for _c in _s.get("outside", []):
                    lines.append(
                        f"    WARNING: manual line at {_c:.4g} is outside the domain — ignored"
                    )
        repairs = setup.get("mesh_repairs") if isinstance(setup, dict) else None
        if repairs:
            lines.extend(repair_report(repairs, float(mesh.unit_to_meters())))
        if bool(getattr(mesh, "enforce_min_cellsize", False)):
            _u = unit_label(float(mesh.unit_to_meters()))
            _req = enforced_floors(mesh)
            _gl: dict = {}
            for _ax in "xyz":
                try:
                    _gl[_ax] = np.asarray(CSX.GetGrid().GetLines(_ax), dtype=float)
                except Exception:  # noqa: BLE001
                    _gl[_ax] = np.asarray([], dtype=float)
            lines.append("")
            if not _req:
                lines.append(
                    "Min cell enforcement is ON but no Min cell size is set — "
                    "nothing to enforce (set the smallest cell first)."
                )
            else:
                _parts = ", ".join(
                    f"{_ax} {_req[_ax]:.6g} {_u}" for _ax in "xyz" if _ax in _req
                )
                lines.append(
                    "Min cell enforcement (MeshSpec.enforce_min_cellsize): "
                    f"requested {_parts}"
                )
                for _ax in "xyz":
                    if _ax not in _req or _gl[_ax].size < 2:
                        continue
                    _ach = grid_min_cell(_gl[_ax])
                    _note = ""
                    if _ach < _req[_ax] * (1.0 - 1e-6):
                        _note = (
                            " — not reached: the remaining cells are bounded by "
                            "authored coordinates (the geometry needs them)"
                        )
                    lines.append(f"  {_ax}: achieved {_ach:.6g} {_u}{_note}")
        lines.append("")
        lines.append("Mesh setup:")
        lines.append(json.dumps(setup, indent=2, default=str))

        # Keep the built mesh next to the project so a re-opened project shows it
        # without meshing again (separate from the run's <sim>/csx.xml).
        try:
            xml = export_csx_xml(CSX, work_dir / "csx.xml")
            lines.append(f"CSX XML: {xml}")
        except Exception as e:  # noqa: BLE001
            lines.append(f"(csx xml export failed: {e})")
        _log("Mesh build finished")
    else:
        lines.append(
            "Scene only: geometry + domain box + NF2FF box (NO mesh built)."
        )
        lines.append(
            "Add mesh lines in the Mesh Editor, then use Build Mesh to mesh."
        )
        _log("Scene prepared (no mesh)")
    auto_grid = setup.get("auto_mesh_lines") if isinstance(setup, dict) else None
    return MeshBuildResult(
        lines=lines,
        csx=CSX,
        fdtd=FDTD,
        auto_mesh_lines=auto_grid or {},
        timing=timing,
        coord_diag=coord,
        critical_cells=critical,
    )
