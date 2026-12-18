"""Wrapper around easyMesh4openEMS with correct call order and shared mesh-setup dict."""

from __future__ import annotations

from typing import Any

from app.meshing.rules import MeshTargets, air_margin_units
from app.models.project import BoundarySpec, MeshSpec


def _apply_manual_only_grid(CSX, mesh: MeshSpec) -> None:
    """Set the CSX grid verbatim from ``mesh.manual_mesh_lines``.

    The lists must contain the full domain, including the outer bounds; the
    mesher does not add anything.  Duplicate/near-duplicate coordinates are
    collapsed so no zero-size cell can enter the FDTD operator.
    """
    grid = CSX.GetGrid()
    grid.SetDeltaUnit(mesh.unit_to_meters())
    add = getattr(mesh, "manual_mesh_lines", None) or {}
    for d, name in enumerate(("x", "y", "z")):
        vals: list[float] = []
        for v in add.get(name, []) or []:
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                continue
        vals.sort()
        cleaned: list[float] = []
        for v in vals:
            if not cleaned or abs(v - cleaned[-1]) > 1e-6:
                cleaned.append(v)
        if len(cleaned) >= 2:
            grid.SetLines(d, [float(v) for v in cleaned])


def enhance_csx(CSX, primitives_mesh_setup: dict | None = None):
    from easyMesh import enhance_csx_for_auto_mesh

    return enhance_csx_for_auto_mesh(CSX, primitives_mesh_setup if primitives_mesh_setup is not None else {})


def enhance_fdtd(FDTD, primitives_mesh_setup: dict | None = None):
    from easyMesh import enhance_FDTD_for_auto_mesh

    return enhance_FDTD_for_auto_mesh(FDTD, primitives_mesh_setup if primitives_mesh_setup is not None else {})


def cap_max_cell_size(CSX, mesh: MeshSpec, targets: MeshTargets) -> None:
    """Guarantee no grid cell exceeds the openEMS hard limit (lambda_air/10).

    easyMesh sizes the AIR cells from ``target_frequency`` and then expands the
    PML region (``PML_8``) by ~1.27x, which can push the absorbing-region cells
    just past ``lambda(f_max)/10``; the mesh validator then aborts the whole run.
    Only the oversized cells are split, and the grading next to them restored
    (lines are only added); float-noise duplicate lines are merged.  CSXCAD's ``SmoothMeshLines`` is not used: once one
    cell is too large it re-smooths the whole axis and halves every cell that
    sits at the max size, i.e. it doubles the air grid.
    """
    import numpy as np

    from app.meshing.stl_planes import dedupe_lines, enforce_grading, split_oversized

    grid = CSX.GetGrid()
    max_cell = float(targets.max_cell_units)
    ratio = float(mesh.effective_max_grading_ratio())
    for i, axis in enumerate("xyz"):
        try:
            raw = np.asarray(grid.GetLines(i), dtype=float)
            lines = dedupe_lines(raw)  # SmoothMeshLines used to merge these
            if lines.size < 2:
                continue
            new = split_oversized(lines, max_cell, ratio)
            if new.size != lines.size:
                new = enforce_grading(new, ratio, max_cell)
            elif lines.size == raw.size:
                continue
            grid.SetLines(i, new)
        except Exception as e:  # noqa: BLE001 — never fail a run on the cap
            print(f"  max-cell cap ({max_cell:.4g}) skipped on {axis}: {e!r}")


def apply_boundary(FDTD, boundary: BoundarySpec, mesh: MeshSpec, targets: MeshTargets):
    """Set boundary conditions AFTER enhance_fdtd so easyMesh can track PML."""
    margin = air_margin_units(mesh, boundary.air_margin, targets)
    resolved = list(boundary.air_margin)
    for i, m in enumerate(margin):
        if boundary.air_margin[i] in ("auto", None):
            resolved[i] = float(m)
    FDTD.SetBoundaryCond(boundary.as_openems_list())
    return resolved


def easy_mesh_setup(mesh: MeshSpec, boundary: BoundarySpec, targets: MeshTargets) -> dict:
    """The parameter dict easyMesh gets (pure: no CSX/Qt, unit-testable)."""
    setup = mesh.global_setup(boundary)
    setup["coord_system"] = getattr(mesh, "coord_system", "cartesian")
    if bool(getattr(mesh, "enforce_min_cellsize", False)):
        # V2 (opt-in): the repair pass enforces the floor AFTER easyMesh. Handing
        # the same number to easyMesh as well makes it re-refine the lateral
        # axes - measured on Filter_new_test1 with min=0.1: cells x2.42 and only
        # dt x1.35, so the repair had to undo easyMesh's own reaction. With the
        # floor kept out of easyMesh the same project gives dt x4.18 at cells
        # x0.93. Existing projects are unaffected (switch defaults to off).
        setup.pop("min_cellsize", None)
        setup.pop("min_cellsize_z", None)
    resolved = air_margin_units(mesh, boundary.air_margin, targets)
    setup["boundary_distance"] = resolved
    # easyMesh tutorials store BC as a dict; meshProcessing also accepts a list
    setup["boundary_conditions"] = {"BoundaryCond": boundary.as_openems_list()}
    return setup


def _apply_symmetry(CSX, boundary: BoundarySpec, ports, setup: dict) -> None:
    """Check and apply the symmetry planes (see app.meshing.symmetry)."""
    from app.meshing import symmetry as sym

    if not sym.planes(boundary):
        return
    print(f"  symmetry planes: {sym.describe(boundary)}")
    try:
        import numpy as _np

        from app.simulation.wg_modes import csx_lookup

        _g = CSX.GetGrid()
        _lines = {ax: _np.asarray(_g.GetLines(i), dtype=float) for i, ax in enumerate("xyz")}
        check = sym.check_geometry(csx_lookup(CSX), _lines, boundary)
        for ax, n in check.sampled.items():
            print(
                f"  symmetry check {ax}: {check.mismatched.get(ax, 0)}/{n} sample "
                "points differ from their mirror image"
            )
        warnings_ = list(check.warnings)
    except Exception as e:  # noqa: BLE001 - the check must not block a build
        print(f"  symmetry geometry check skipped: {e}")
        warnings_ = []
    warnings_ += sym.check_ports(ports or [], boundary)
    for w in warnings_:
        print(f"  WARNING symmetry: {w}")
    # a plane outside the domain raises: better a clear error than a wall
    # boundary on an uncut domain
    report = sym.cut_grid(CSX, boundary)
    setup["symmetry"] = {
        "planes": report,
        "fraction": sym.power_fraction(boundary),
        "warnings": warnings_,
    }


def generate_mesh(
    CSX,
    mesh: MeshSpec,
    boundary: BoundarySpec,
    targets: MeshTargets,
    primitives_mesh_setup: dict | None = None,
    properties_mesh_setup: dict | None = None,
    ports: list | None = None,
    protected: dict | None = None,
    stl_planes: dict | None = None,
):
    """Generate mesh via easyMesh (cartesian) or the polar mesher (cylindrical).

    IMPORTANT: pass the SAME primitives_mesh_setup dict that was given to
    enhance_csx/enhance_fdtd — easyMesh reads registered primitives/ports from it.

    ``ports`` (list of PortDef) is only used by the cylindrical branch to keep
    port faces on mesh lines.

    ``protected`` maps axis -> authored coordinates (primitives/ports/dumps/
    NF2FF); the repair pass never removes such a line. ``None`` protects only
    the domain edges and the manual lines.

    ``stl_planes`` (from :func:`app.meshing.stl_planes.stl_plane_setup`) puts
    the flat faces of imported STEP/STL solids on the grid right after
    easyMesh, which only sees their bounding box.
    """
    setup = easy_mesh_setup(mesh, boundary, targets)

    if bool(getattr(mesh, "manual_only", False)):
        # Reference meshes (e.g. the MATLAB corrugated-horn grid) are complete
        # by construction.  Running easyMesh on top of them adds near-duplicate
        # lines and turns sub-0.1 mm gaps into timestep-killing cells, so use
        # the authored grid verbatim.
        _apply_manual_only_grid(CSX, mesh)
        setup["manual_only"] = True
        _apply_symmetry(CSX, boundary, ports, setup)
        return setup

    if getattr(mesh, "coord_system", "cartesian") == "cylindrical":
        # easyMesh is cartesian-only (AABB edge extraction on x/y/z); the polar
        # mesher fills the r/alpha/z grid directly. easyMesh's enhance wrappers
        # above only REGISTER primitives/ports — they stay active so the polar
        # mesher can read faces and port coordinates from the shared dict.
        from app.meshing.polar import generate_polar_mesh

        if bool(getattr(mesh, "enforce_min_cellsize", False)):
            print(
                "  min-cell enforcement: not available for the cylindrical "
                "mesher (skipped; the polar grid is built from r/alpha/z)"
            )
        from app.meshing.symmetry import planes as _sym_planes

        if _sym_planes(boundary):
            print(
                "  WARNING symmetry: not available for the cylindrical mesher "
                "(ignored; the full structure is simulated)"
            )
        polar_report = generate_polar_mesh(
            CSX,
            mesh,
            boundary,
            targets,
            primitives_mesh_setup=primitives_mesh_setup,
            ports=ports,
        )
        setup.update(polar_report)
        return setup

    from easyMesh import GenerateMesh

    # The bundled easyMesh calls ``np.atan`` in its diagonal-edge handler
    # (polygons with 45 deg edges). That alias only exists from NumPy 2.0 on;
    # the runtime ships NumPy 1.26, where it is missing. ``np.arctan`` is the
    # canonical name, so provide the alias when missing (no-op on NumPy 2).
    try:
        import numpy as _np

        if not hasattr(_np, "atan"):
            _np.atan = _np.arctan  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 — never fail a build on the shim
        pass

    # easyMesh tutorial uses start_frequency 0 or f_min; keep project values
    GenerateMesh(
        CSX,
        setup,
        primitives_mesh_setup if primitives_mesh_setup is not None else {},
        properties_mesh_setup if properties_mesh_setup is not None else {},
    )

    # Imported solids: easyMesh meshes only their bounding box, so steps,
    # slots and corrugations would fall inside cells.  Put every flat face on
    # the grid before the refinement/repair passes below see it.
    if stl_planes:
        try:
            from app.meshing.stl_planes import apply_stl_face_planes

            stats = apply_stl_face_planes(
                CSX,
                stl_planes.get("planes"),
                mesh,
                targets,
                protected=stl_planes.get("protected"),
                max_res=setup.get("max_cellsize"),
            )
            if stats:
                print(
                    "  imported-solid face planes on the grid: "
                    + ", ".join(f"{k} +{v}" for k, v in sorted(stats.items()))
                )
            setup["stl_face_planes"] = stats
        except Exception as e:  # noqa: BLE001 — never fail a run on this pass
            print(f"  imported-solid face planes skipped: {e}")

    def _align_ports() -> None:
        """Re-assert the port box coordinates on the grid (see port_align)."""
        try:
            from app.meshing.port_align import describe_stats, ensure_port_lines

            manual = {"x": [], "y": [], "z": []}
            _manual_all = getattr(mesh, "manual_mesh_lines", None)
            if isinstance(_manual_all, dict):
                for _axis in "xyz":
                    for _v in _manual_all.get(_axis) or []:
                        try:
                            manual[_axis].append(float(_v))
                        except (TypeError, ValueError):
                            continue
            stats = ensure_port_lines(CSX, ports, extra_protected=manual)
            if stats:
                print(f"  port alignment: {describe_stats(stats)}")
        except Exception as e:  # noqa: BLE001 — never fail a run on alignment
            print(f"  port alignment skipped: {e}")

    # Graded refinement on the vacuum/dielectric side of metal faces. Runs
    # AFTER easyMesh so the inserted lines survive SmoothMeshLines (the
    # easyMesh-internal graded-transition pass is smoothed away and misses
    # metal-in-air interfaces entirely).
    if getattr(mesh, "add_graded_mesh_lines_at_material_transitions", False):
        try:
            from app.meshing.interface_refine import refine_at_metal_interfaces

            stats = refine_at_metal_interfaces(CSX, mesh, coord_system="cartesian")
            if stats:
                print(
                    "  metal-interface graded refinement: "
                    + ", ".join(f"{k} +{v}" for k, v in sorted(stats.items()))
                    + " line(s)"
                )
        except Exception as e:  # noqa: BLE001 — never fail a run on refinement
            print(f"  metal-interface graded refinement skipped: {e}")
    # A port clicked in the Mesh Viewer keeps its exact coordinate: easyMesh
    # treats the port face as an ordinary edge and may drop it (see port_align).
    _align_ports()
    # Finally clamp EVERY cell (incl. the PML/absorbing region easyMesh may have
    # stretched) to the hard lambda/10 limit the validator enforces.
    cap_max_cell_size(CSX, mesh, targets)

    # Snapshot the auto grid (before the manual overrides) so the Mesh Editor
    # can re-apply edits to the *existing* mesh without re-running easyMesh.
    try:
        import numpy as _np

        _g = CSX.GetGrid()
        auto_lines: dict[str, list[float]] = {}
        for _d, _name in enumerate(("x", "y", "z")):
            _arr = _np.asarray(_g.GetLines(_d), dtype=float)
            if _arr.size:
                auto_lines[_name] = [float(v) for v in _arr]
        setup["auto_mesh_lines"] = auto_lines
    except Exception as e:  # noqa: BLE001
        print(f"  auto-grid snapshot skipped: {e}")

    # Manual Mesh-Editor overrides LAST, so user-placed lines are not smoothed
    # away again by easyMesh / the cap. Removals first, then additions.
    try:
        from app.meshing.manual_mesh import apply_manual_mesh_lines

        stats = apply_manual_mesh_lines(CSX, mesh, coord_system="cartesian")
        if stats:
            parts: list[str] = []
            for k in sorted(stats):
                s = stats[k]
                parts.append(f"{k}: +{s['added']}/-{s['removed']}")
                for c in s.get("missed", []):
                    print(
                        f"  WARNING: manual line removal on {k} found no matching "
                        f"grid line (did the mesh change?) near {c:.4g}"
                    )
                for c in s.get("outside", []):
                    print(
                        f"  WARNING: manual line on {k} at {c:.4g} is outside the "
                        f"domain — ignored"
                    )
                if s.get("drift", 0.0) > 0.0:
                    print(
                        f"  note: manual removal on {k} snapped by up to "
                        f"{s['drift']:.4g} to the nearest grid line"
                    )
            print("  manual mesh lines: " + ", ".join(parts))
        setup["manual_mesh_lines"] = stats
    except Exception as e:  # noqa: BLE001 — never fail a run on the editor
        print(f"  manual mesh lines skipped: {e}")
    # Mesh repairs (V1/V2) LAST: they re-space auto lines that only cost
    # runtime (cells below the floor / below the requested min cell size).
    # Protected lines (authored geometry, ports, manual lines) are never
    # removed, so a genuine gap keeps its resolution.
    try:
        from app.meshing.repair import apply_mesh_repairs

        _prot = dict(protected or {})
        # manual lines are authored coordinates too: a repair must keep them
        for _axis in ("x", "y", "z"):
            _vals = list(_prot.get(_axis) or [])
            _manual = (getattr(mesh, "manual_mesh_lines", None) or {}).get(_axis)
            for _v in _manual or []:
                try:
                    _vals.append(float(_v))
                except (TypeError, ValueError):
                    continue
            _prot[_axis] = _vals
        repairs = apply_mesh_repairs(CSX, mesh, targets, protected=_prot)
        setup["mesh_repairs"] = [
            {
                "axis": r.axis,
                "lo": r.lo,
                "hi": r.hi,
                "floor": r.floor,
                "min_before": r.min_before,
                "min_after": r.min_after,
                "removed": list(r.removed),
                "warning": r.warning,
            }
            for r in repairs
        ]
    except Exception as e:  # noqa: BLE001 — never fail a run on a repair
        print(f"  mesh repair skipped: {e}")
    # The repair may have thinned the graded lines around imported-solid face
    # planes; restore the grading on those axes (adds lines only).
    if setup.get("stl_face_planes"):
        try:
            from app.meshing.stl_planes import regrade_axes

            regraded = regrade_axes(
                CSX,
                setup["stl_face_planes"],
                mesh,
                targets,
                max_res=setup.get("max_cellsize"),
            )
            if regraded:
                print(
                    "  imported-solid planes re-graded: "
                    + ", ".join(f"{k} +{v}" for k, v in sorted(regraded.items()))
                    + " line(s)"
                )
        except Exception as e:  # noqa: BLE001 — never fail a run on grading
            print(f"  imported-solid re-grading skipped: {e}")
    # Symmetry planes: check the geometry and ports against their mirror image
    # on the full grid, then cut the domain at the planes. After the repairs
    # (they work on the full grid, as the preview shows it) and before the
    # face-plane check (which must see the grid openEMS will use).
    _apply_symmetry(CSX, boundary, ports, setup)
    # Final grading pass on the grid openEMS will use: re-space the automatic
    # lines between two fixed lines where the passes above left a jump above
    # the grading ratio (never a smaller cell, never a moved fixed line).
    if protected is not None:
        try:
            from app.meshing.grading import apply_final_grading

            _fixed = {ax: list((protected or {}).get(ax) or []) for ax in "xyz"}
            _manual_all = getattr(mesh, "manual_mesh_lines", None)
            if isinstance(_manual_all, dict):
                for _axis in "xyz":
                    for _v in _manual_all.get(_axis) or []:
                        try:
                            _fixed[_axis].append(float(_v))
                        except (TypeError, ValueError):
                            continue
            # off-grid edges to keep: everything but imported-solid vertices
            # (and NF2FF/dump boxes) - the face-plane setup lists exactly those
            _edges = None
            if stl_planes and isinstance(stl_planes.get("protected"), dict):
                _edges = {
                    ax: list(stl_planes["protected"].get(ax) or []) for ax in "xyz"
                }
            graded = apply_final_grading(CSX, mesh, targets, _fixed, _edges)
            if graded:
                print(
                    "  final grading: "
                    + ", ".join(f"{k} {v} interval(s)" for k, v in sorted(graded.items()))
                    + " re-spaced"
                )
            setup["final_grading"] = graded
        except Exception as e:  # noqa: BLE001 — never fail a run on grading
            print(f"  final grading skipped: {e}")
    # A grid line exactly on a flat face of a solid with an opening (a guide
    # through a plate): CSXCAD may classify the opening on that plane as metal,
    # an invisible PEC sheet across the guide. Detected by sampling; the line is
    # moved 1e-3 of a cell off the face (see app.meshing.face_plane_sheets).
    # Runs in the preview and in the solver script alike.
    try:
        from app.meshing.face_plane_sheets import fix_face_plane_sheets

        try:
            _sheet_max_cell = float(setup.get("max_cellsize") or 0.0) or None
        except (TypeError, ValueError):
            _sheet_max_cell = None
        _sheets = fix_face_plane_sheets(
            CSX,
            unit=str(getattr(mesh, "drawing_unit", "mm") or "mm"),
            max_cell=_sheet_max_cell,
        )
        setup["face_plane_sheets"] = [
            {
                "axis": "xyz"[s.axis],
                "value": s.value,
                "solids": list(s.names),
                "phantom_points": s.phantom,
                "sampled_points": s.sampled,
                "action": s.action or "left",
                "reason": s.reason,
                "new_value": s.new_value,
            }
            for s in _sheets.sheets
        ]
    except Exception as e:  # noqa: BLE001 — never fail a run on the check
        print(f"  face-plane sheet check skipped: {e}")
    # Manual edits may have removed a line a port needs — the run would abort in
    # the validator, so re-assert the port coordinates one last time.
    _align_ports()
    return setup
