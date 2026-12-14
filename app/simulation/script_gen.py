"""Generate a reproducible openEMS simulation script from a Project."""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.csxcad_builder.quantize import f32
from app.models.port_specs import validate_port
from app.models.project import Project
from app.platform_tools import default_freecad_cmd


#: Bessel zeros p'_nm (zeros of J_n') for the supported circular TE modes.
_CIRC_TE_PNM = {
    (0, 1): 3.832, (1, 1): 1.841, (2, 1): 3.054,
    (0, 2): 7.016, (1, 2): 5.331, (2, 2): 6.706,
    (0, 3): 10.174, (1, 3): 8.536, (2, 3): 9.970,
}


def _circ_wg_mode_funcs(
    radius_draw: float,
    mode: str = "TE11",
    pol_ang_deg: float = 0.0,
    unit_m: float = 1e-3,
) -> tuple[list[str], list[str], float]:
    """Analytic TE_nm mode functions for a circular waveguide port.

    Mirrors openEMS' AddCircWaveGuidePort.m (Pozar 3rd ed.) but calls the
    generic ``AddWaveGuidePort`` binding, which older openEMS builds (0.0.36)
    also provide.  Returns ``(E_func, H_func, kc_1_per_m)``.
    """
    import math

    name = str(mode or "TE11").strip().upper()
    if len(name) != 4 or not name.startswith("TE"):
        raise ValueError(f"circ_waveguide: invalid TE mode {mode!r}")
    n, m = int(name[2]), int(name[3])
    pnm = _CIRC_TE_PNM.get((n, m))
    if pnm is None:
        raise ValueError(f"circ_waveguide: unsupported TE mode {mode!r}")
    if radius_draw <= 0.0:
        raise ValueError("circ_waveguide: radius must be > 0")

    kc_draw = pnm / float(radius_draw)  # 1 / drawing unit
    ang = "a-{}".format(float(pol_ang_deg) * math.pi / 180.0)
    r = float(radius_draw)
    k = kc_draw

    er = f"{-1.0 / k**2:.15g}/rho*cos({ang})*j1({k:.15g}*rho)"
    ea = (
        f"{1.0 / k:.15g}*sin({ang})*0.5*"
        f"(j0({k:.15g}*rho)-jn(2,{k:.15g}*rho))"
    )
    hr = (
        f"{-1.0 / k:.15g}*sin({ang})*0.5*"
        f"(j0({k:.15g}*rho)-jn(2,{k:.15g}*rho))"
    )
    ha = f"{-1.0 / k**2:.15g}/rho*cos({ang})*j1({k:.15g}*rho)"

    ex = f"({er}*cos(a) - {ea}*sin(a))*(rho<{r:.15g})"
    ey = f"({er}*sin(a) + {ea}*cos(a))*(rho<{r:.15g})"
    hx = f"({hr}*cos(a) - {ha}*sin(a))*(rho<{r:.15g})"
    hy = f"({hr}*sin(a) + {ha}*cos(a))*(rho<{r:.15g})"
    # kc in 1/m for WaveguidePort.CalcPort (start/stop are drawing units)
    return [ex, ey, "0"], [hx, hy, "0"], kc_draw / float(unit_m)


def _stl_primitive_from(
    project: Project,
    name: str,
    mesh: str,
    stl_path: str,
    bounds_min: list | None,
    bounds_max: list | None,
    fmt: str,
    src: str,
) -> dict:
    """kind=stl primitive for a meshed CAD/FreeCAD object (material from assignments)."""
    mat = "copper"
    pri = 10
    for a in project.assignments:
        if a.object_name == name and a.role != "ignore":
            mat = a.material or ("copper" if a.role == "pec" else a.role)
            pri = int(a.priority)
    return {
        "kind": "stl",
        "name": name,
        "material": mat,
        "priority": pri,
        "path": mesh,
        "mesh_path": mesh,
        "stl_path": stl_path or "",
        "start": list(bounds_min or [0, 0, 0]),
        "stop": list(bounds_max or [0, 0, 0]),
        "source_format": fmt,
        "source_file": src,
    }


def generate_run_script(
    project: Project,
    project_path: Path | str,
    work_dir: Path | str,
    primitives: list[dict] | None = None,
) -> Path:
    """Write project_run.py + companion JSON files into work_dir."""
    # Waveguide-port compatibility warnings (validation itself lives in the
    # port registry below).
    for port in project.ports:
        if port.type != "rect_waveguide" or not bool(getattr(port, "active", True)):
            continue
        _mode = str(getattr(port, "wg_mode", "") or "TE10").strip().upper()
        if len(_mode) == 4 and _mode[3] != "0":
            from app.simulation.openems_compat import rect_wg_second_axis_bug

            if rect_wg_second_axis_bug():
                print(
                    f"WARNING: rect_waveguide port '{port.name}' uses {_mode}; "
                    "this openEMS builds the second transverse coordinate from "
                    "the first axis, so TE01/TE11 modes do not match and the "
                    "port reads as isolated (see app/simulation/"
                    "openems_compat.py)."
                )
    # Validate every active port through the single registry, with the
    # float32 coordinates the generated run will actually use.
    for port in project.ports:
        if not bool(getattr(port, "active", True)):
            continue
        error = validate_port(
            port,
            start=[f32(x) for x in port.start],
            stop=[f32(x) for x in port.stop],
        )
        if error:
            raise ValueError(error)
    # Keep paths absolute (no symlink resolution): openEMS asserts
    # os.getcwd() == os.path.realpath(sim_path) after chdir().
    project_path = Path(os.path.abspath(os.fspath(project_path)))
    work_dir = Path(os.path.abspath(os.fspath(work_dir)))
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / "project_run.py"
    from app.paths import app_root as resolve_app_root

    app_root = resolve_app_root()

    prims = list(primitives or [])
    # Analytic primitives (box/cylinder/...) fully define the geometry for
    # presets like the Yagi. Tessellating a reference STEP next to them would
    # add duplicate STL primitives — skip CAD meshing in that case.
    has_analytic = any(p.get("kind") not in (None, "stl") for p in prims)
    # If project references STEP/FCStd/STL geometry without mesh primitives, mesh it now
    try:
        if project.geometry_files and not has_analytic and not any(
            p.get("kind") == "stl" and (p.get("path") or p.get("mesh_path"))
            for p in prims
        ):
            from app.freecad_io.freecad_mesh import tessellate_cad_to_meshes

            mesh_dir = work_dir / "cad_meshes"
            mesh_dir.mkdir(parents=True, exist_ok=True)
            freecad_cmd = (
                Path(project.freecad_cmd)
                if project.freecad_cmd
                else default_freecad_cmd()
            )
            for gf in project.geometry_files:
                src = Path(gf.path)
                fmt = (gf.format or src.suffix.lower().lstrip(".")).lower()
                if not src.exists():
                    print(f"generate_run_script: geometry missing {src}")
                    continue
                if fmt in {"step", "stp", "fcstd"}:
                    print(f"generate_run_script: tessellating {src}")
                    res = tessellate_cad_to_meshes(src, freecad_cmd, mesh_dir)
                    from app.freecad_io.freecad_mesh import analytic_prim_dict

                    have = {p.get("name") for p in prims}
                    for obj in res.objects:
                        if obj.name in have:
                            continue
                        if obj.primitive:
                            # analytic shape (box/cylinder/sphere/polygon) —
                            # no STL needed
                            prims.append(
                                analytic_prim_dict(
                                    obj, project.assignments, fmt, str(src)
                                )
                            )
                            continue
                        npy = obj.npy_path or ""
                        if not npy or not Path(npy).exists():
                            continue
                        prims.append(
                            _stl_primitive_from(project, obj.name, npy, obj.stl_path or "",
                                                obj.bounds_min, obj.bounds_max, fmt, str(src))
                        )
                elif fmt in {"stl", "obj", "json"} or src.is_dir():
                    from app.freecad_io.stl_import import load_stl_meshes

                    print(f"generate_run_script: loading FreeCAD meshes {src}")
                    mesh_res = load_stl_meshes(src, out_dir=mesh_dir)
                    for w in mesh_res.warnings:
                        print(f"generate_run_script: WARNING: {w}")
                    for obj in mesh_res.objects:
                        prims.append(
                            _stl_primitive_from(project, obj.name, obj.npy_path or obj.stl_path,
                                                obj.stl_path, obj.bounds_min, obj.bounds_max,
                                                fmt, str(src))
                        )
                else:
                    print(f"generate_run_script: unsupported geometry format {fmt} ({src})")
    except Exception as e:  # noqa: BLE001
        print(f"generate_run_script: CAD tessellation warning: {e}")

    geometry_json = work_dir / "geometry_primitives.json"
    geometry_json.write_text(json.dumps(prims, indent=2), encoding="utf-8")

    # Use Project.save so the run snapshot also stores paths relative to the
    # project folder (it can be copied together with the results).
    project_json = project.save(work_dir / "project_copy.json")

    script = SCRIPT_TEMPLATE
    script = script.replace("__APP_ROOT__", str(app_root))
    script = script.replace("__WORK_DIR__", str(work_dir))
    script = script.replace("__PROJECT_JSON__", str(project_json))
    script = script.replace("__GEOM_JSON__", str(geometry_json))
    out.write_text(script, encoding="utf-8")
    return out


SCRIPT_TEMPLATE = r'''#!/usr/bin/env python3
# Auto-generated by VisualopenEMS — reproducible simulation script
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np

APP_ROOT = Path(os.path.abspath(r"__APP_ROOT__"))
WORK_DIR = Path(os.path.abspath(r"__WORK_DIR__"))
PROJECT_JSON = Path(os.path.abspath(r"__PROJECT_JSON__"))
GEOM_JSON = Path(os.path.abspath(r"__GEOM_JSON__"))

if str(APP_ROOT) not in sys.path:
    # Append, do not prepend: the onefile GUI bundle carries its own openEMS
    # 0.0.36 and CSXCAD packages.  Prepending APP_ROOT would shadow the
    # openEMS build of the selected simulation Python (e.g. 0.37 in venv313).
    sys.path.append(str(APP_ROOT))
_EASY = Path(r"__APP_ROOT__") / "third_party" / "easyMesh4openEMS"
if _EASY.is_dir() and str(_EASY) not in sys.path:
    sys.path.insert(0, str(_EASY))

from app.models.project import Project
from app.simulation.script_gen import _circ_wg_mode_funcs
from app.meshing.easy_wrapper import enhance_csx, enhance_fdtd, apply_boundary, generate_mesh
from app.meshing.coord_diag import source_coordinates
from app.meshing.repair import protected_coordinates
from app.meshing.polar import ensure_polar_primitive
from app.meshing.rules import compute_targets
from app.meshing.bounds import (
    nf2ff_auto_fit,
    nf2ff_box_center,
    nf2ff_center_offset,
)
from app.meshing.validators import validate_mesh, report_to_lines
from app.postproc import fields as fld
from app.postproc import nf2ff as nf
from app.postproc import sparams as sp
from app.csxcad_builder.quantize import (
    f32,
    inflate_sheet_box,
    zero_extent_axes,
)
from app.simulation.grid_dedupe import dedupe_grid_lines, get_domain_box
from app.simulation.msl import extend_zero_propagation, resolve_msl_axes
from app.models.port_specs import port_axes
from app.simulation.excitation import apply_excitation


def load_project() -> Project:
    return Project.load(PROJECT_JSON)


def load_primitives() -> list:
    if not GEOM_JSON.exists():
        return []
    return json.loads(GEOM_JSON.read_text(encoding="utf-8"))


def ensure_simulation_meshes(project: Project, work_dir: Path, prims: list) -> list:
    """Ensure STEP/FCStd geometry_files have triangle meshes for openEMS.

    openEMS cannot read BREP STEP directly — FreeCAD tessellates to STL/npy.
    If primitives already contain valid stl meshes, nothing is done.
    """
    import numpy as np

    def _valid_stl(p: dict) -> bool:
        if p.get("kind") != "stl":
            return False
        path = p.get("path") or p.get("mesh_path") or ""
        return bool(path) and Path(path).exists()

    # Analytic primitives fully define the geometry — do not tessellate a
    # reference STEP/FCStd next to them (that duplicates the structure).
    has_analytic = any(p.get("kind") not in (None, "stl") for p in prims)
    if prims and (has_analytic or any(_valid_stl(p) for p in prims)):
        return prims

    mesh_dir = work_dir / "cad_meshes"
    mesh_dir.mkdir(parents=True, exist_ok=True)
    freecad_cmd = (
        Path(project.freecad_cmd)
        if project.freecad_cmd
        else default_freecad_cmd()
    )
    if not freecad_cmd.exists():
        try:
            from app.settings import AppSettings

            freecad_cmd = Path(AppSettings.load().freecad_cmd)
        except Exception:
            pass

    existing = {p.get("name") for p in prims}
    for gf in project.geometry_files:
        src = Path(gf.path)
        if not src.exists():
            print(f"WARNING: geometry file missing: {src}")
            continue
        fmt = (gf.format or src.suffix.lower().lstrip(".")).lower()
        if fmt in {"step", "stp", "fcstd"}:
            try:
                from app.freecad_io.freecad_mesh import analytic_prim_dict, tessellate_cad_to_meshes

                print(f"Tessellating FreeCAD CAD for simulation: {src}")
                res = tessellate_cad_to_meshes(src, freecad_cmd, mesh_dir)
                for w in res.warnings:
                    print("WARNING:", w)
                for obj in res.objects:
                    if obj.name in existing:
                        print(f"  primitive already present: {obj.name}")
                        continue
                    if obj.primitive:
                        # analytic shape (box/cylinder/sphere/polygon) — no STL
                        existing.add(obj.name)
                        prims.append(
                            analytic_prim_dict(obj, project.assignments, fmt, str(src))
                        )
                        print(
                            f"  analytic primitive: {obj.name} "
                            f"({obj.primitive.get('kind')})"
                        )
                        continue
                    npy = obj.npy_path or ""
                    if not npy or not Path(npy).exists():
                        print(f"WARNING: no mesh for {obj.name}")
                        continue
                    existing.add(obj.name)
                    # material from assignment if present
                    mat = "copper"
                    pri = 10
                    for a in project.assignments:
                        if a.object_name == obj.name and a.role != "ignore":
                            mat = a.material or ("copper" if a.role == "pec" else a.role)
                            pri = int(a.priority)
                    print(f"  mesh primitive: {obj.name} ({obj.triangle_count} tris) -> {npy}")
                    prims.append(
                        {
                            "kind": "stl",
                            "name": obj.name,
                            "material": mat,
                            "priority": pri,
                            "path": npy,
                            "mesh_path": npy,
                            "stl_path": obj.stl_path or "",
                            "start": list(obj.bounds_min or [0, 0, 0]),
                            "stop": list(obj.bounds_max or [0, 0, 0]),
                            "source_format": fmt,
                            "source_file": str(src),
                        }
                    )
            except Exception as e:  # noqa: BLE001
                print(f"ERROR: FreeCAD tessellation failed for {src}: {e}")
        elif fmt in {"stl", "obj", "json"} or src.is_dir():
            # FreeCAD per-object meshes: single STL/OBJ, export manifest or stl/ folder
            try:
                from app.freecad_io.stl_import import load_stl_meshes

                print(f"Loading FreeCAD meshes for simulation: {src}")
                mesh_res = load_stl_meshes(src, out_dir=mesh_dir)
                for w in mesh_res.warnings:
                    print("WARNING:", w)
                for obj in mesh_res.objects:
                    mesh = obj.npy_path or obj.stl_path
                    if not mesh or not Path(mesh).exists():
                        print(f"WARNING: no mesh for {obj.name}")
                        continue
                    if obj.name in existing:
                        print(f"  mesh primitive already present: {obj.name}")
                        continue
                    existing.add(obj.name)
                    # material from assignment if present
                    mat = "copper"
                    pri = 10
                    for a in project.assignments:
                        if a.object_name == obj.name and a.role != "ignore":
                            mat = a.material or ("copper" if a.role == "pec" else a.role)
                            pri = int(a.priority)
                    print(f"  mesh primitive: {obj.name} ({obj.triangle_count} tris) -> {mesh}")
                    prims.append(
                        {
                            "kind": "stl",
                            "name": obj.name,
                            "material": mat,
                            "priority": pri,
                            "path": mesh,
                            "mesh_path": mesh,
                            "stl_path": obj.stl_path or "",
                            "start": list(obj.bounds_min or [0, 0, 0]),
                            "stop": list(obj.bounds_max or [0, 0, 0]),
                            "source_format": fmt or obj.format,
                            "source_file": str(src),
                        }
                    )
            except Exception as e:  # noqa: BLE001
                print(f"ERROR: mesh import failed for {src}: {e}")
        else:
            print(f"WARNING: unsupported geometry format for simulation: {fmt} ({src})")

    # Drop primitives that point to missing mesh files
    out = []
    for p in prims:
        if p.get("kind") == "stl":
            path = p.get("path") or p.get("mesh_path") or ""
            if not path or not Path(path).exists():
                print(f"Dropping stl primitive with missing mesh: {p.get('name')}")
                continue
        out.append(p)
    return out


def get_or_create_prop(CSX, mat_name: str, materials):
    # Always create via CSX.Add*: easyMesh enhance_csx may pre-create empty
    # properties whose AddBox is unusable; wrappers register primitives.
    for m in materials:
        if m.name != mat_name:
            continue
        if m.kind == "pec":
            return CSX.AddMetal(m.name)
        if m.kind == "conducting_sheet":
            return CSX.AddConductingSheet(m.name, conductivity=m.kappa)
        if m.kind == "dielectric":
            kwargs = {"epsilon": m.epsilon}
            if m.kappa:
                kwargs["kappa"] = m.kappa
            return CSX.AddMaterial(m.name, **kwargs)
        return CSX.AddMaterial(m.name, epsilon=1.0)
    # Fallback for primitives that reference a material NOT in project.materials
    # (e.g. the importer uses "copper"). These are metals — creating them as a
    # dielectric (epsilon=1) loses the PEC and easyMesh's metal-edge refinement
    # (the port then no longer sits on a mesh line). Mirror builder._prop_for.
    mate = str(mat_name or "copper")
    if mate in ("copper", "pec", "ground") or "copper" in mate or "ground" in mate:
        return CSX.AddMetal(mate)
    return CSX.AddMaterial(mate, epsilon=1.0)


# ``get_domain_box`` / ``dedupe_grid_lines`` live in app/simulation/grid_dedupe.py
# (imported above) so the exact code that runs here is unit-testable.


def clamp_box_into_domain(start, stop, dom_lo, dom_hi, pad=1.0):
    """Shrink [start, stop] so it stays strictly inside the FDTD domain.

    openEMS silently disables any dump/NF2FF box lying outside the field domain.
    Returns (start, stop) or None if the box cannot fit with the given pad.
    """
    out_start: list[float] = []
    out_stop: list[float] = []
    for i in range(3):
        lo = max(float(start[i]), float(dom_lo[i]) + pad)
        hi = min(float(stop[i]), float(dom_hi[i]) - pad)
        if lo > hi:
            return None
        out_start.append(lo)
        out_stop.append(hi)
    return out_start, out_stop


def main() -> int:
    project = load_project()
    # Mesh spec with the antenna-mode overrides applied (no-op when off): while
    # antenna_mode is on the reference wavelength is taken at f_max and the air
    # cell size is capped at wavelength(f_max)/density.
    mesh = project.effective_mesh()
    prims = load_primitives()
    # FreeCAD STEP/FCStd → triangle meshes (openEMS AddMesh) if needed
    prims = ensure_simulation_meshes(project, WORK_DIR, prims)

    if getattr(mesh, "is_cylindrical", False) and project.ports:
        # openEMS's LumpedPort is not cylindrical-mesh aware: its Capacity
        # computation returns NaN on a polar grid, which poisons the
        # excitation and the whole field (Energy ~nan).  The cylindrical-aware
        # CoaxialPort exists only in openEMS >= 0.37; allow it and let its
        # runtime guard report a 0.36 engine, but keep blocking the other types.
        _non_coax = [
            p
            for p in project.ports
            if bool(getattr(p, "active", True))
            and str(getattr(p, "type", "")) != "coaxial"
        ]
        if _non_coax:
            raise ValueError(
                "Ports are not supported in cylindrical (polar) mode except "
                "for coaxial ports with openEMS 0.37: the LumpedPort is not "
                "cylindrical-mesh aware and produces NaN fields "
                "(Capacity=nan). Remove the other ports (free-response run "
                "with dumps), use a coaxial port with openEMS 0.37, or switch "
                "Mesh Parameters -> Coordinate system to cartesian."
            )

    from openEMS import openEMS
    from CSXCAD import ContinuousStructure
    from openEMS.nf2ff import nf2ff as NF2FFBox

    f0 = project.mesh.target_frequency or 0.5 * (project.mesh.start_frequency + project.mesh.stop_frequency)
    fc = max(1e6, 0.5 * abs(project.mesh.stop_frequency - project.mesh.start_frequency))
    nr_ts = int(project.sim.max_timesteps or 100000)

    # CoordSystem=1 => cylindrical (r, alpha, z) operator; 0 = cartesian (default)
    _cs = 1 if mesh.is_cylindrical else 0
    _sim = project.sim
    _init = dict(NrTS=nr_ts, EndCriteria=_sim.end_criteria, CoordSystem=_cs)
    if getattr(_sim, "over_sampling", None):
        _init["OverSampling"] = int(_sim.over_sampling)
    if getattr(_sim, "time_step_factor", None):
        _init["TimeStepFactor"] = float(_sim.time_step_factor)
    _tsm = getattr(_sim, "time_step_method", None)
    # openEMS's default is Rennings2.  With a very thin copper layer next to a
    # coarse substrate cell (0.0178 mm / 0.71 mm, grading ~39) that method can
    # inject late-time energy; the field never settles and S11 exceeds 0 dB.
    # CFL is the stable default for this app; an explicit 3 stays available.
    _init["TimeStepMethod"] = int(_tsm) if _tsm else 1
    if getattr(_sim, "cell_constant_material", False):
        _init["CellConstantMaterial"] = 1
    FDTD = openEMS(**_init)
    # Excitation waveform from Mesh Parameters (gauss / sinus / step / dirac /
    # custom CSV). A custom file path is resolved against this script's folder.
    _exc = apply_excitation(FDTD, mesh, f0=f0, fc=fc, base_dir=PROJECT_JSON.parent)
    print(f"FDTD excitation = {_exc} (f0={f0:g} Hz, fc={fc:g} Hz)")
    if getattr(_sim, "max_time", None):
        FDTD.SetMaxTime(float(_sim.max_time))
        print(f"FDTD max. simulated time = {float(_sim.max_time):g} s")

    CSX = ContinuousStructure(CoordSystem=_cs)
    FDTD.SetCSX(CSX)

    # Shared dict: easyMesh auto-registers primitives/ports when objects are added
    primitives_mesh_setup = {}
    properties_mesh_setup = {}

    # easyMesh wrappers BEFORE SetBoundaryCond and geometry
    CSX = enhance_csx(CSX, primitives_mesh_setup)
    FDTD = enhance_fdtd(FDTD, primitives_mesh_setup)

    targets = compute_targets(mesh, eps_max=1.0)
    apply_boundary(FDTD, project.boundary, mesh, targets)

    CSX.GetGrid().SetDeltaUnit(mesh.unit_to_meters())

    # Create materials ONCE and reuse the same CSX properties for primitives.
    # (Creating twice left empty Property #0..#2 placeholders in openEMS dumps.)
    props = {}
    sheet_boxes = []  # (box, axes) widened after the mesh is built
    for mat in project.materials:
        if mat.kind == "pec":
            props[mat.name] = CSX.AddMetal(mat.name)
        elif mat.kind == "conducting_sheet":
            props[mat.name] = CSX.AddConductingSheet(mat.name, conductivity=mat.kappa)
        elif mat.kind == "dielectric":
            kwargs = {"epsilon": mat.epsilon}
            if mat.kappa:
                kwargs["kappa"] = mat.kappa
            props[mat.name] = CSX.AddMaterial(mat.name, **kwargs)
        else:
            props[mat.name] = CSX.AddMaterial(mat.name, epsilon=1.0)

    for pr in prims:
        kind = pr.get("kind", "box")
        name = pr["name"]
        if project.mesh.is_cylindrical:
            ensure_polar_primitive(kind, name)
        if kind == "lumped":
            from app.csxcad_builder.lumped import add_lumped_element

            add_lumped_element(CSX, pr)
            continue
        mat = pr.get("material", "copper")
        pri = int(pr.get("priority", 10))
        if mat not in props:
            props[mat] = get_or_create_prop(CSX, mat, project.materials)
        prop = props[mat]
        if kind == "box":
            _start = [f32(x) for x in pr["start"]]
            _stop = [f32(x) for x in pr["stop"]]
            _box = prop.AddBox(
                start=_start,
                stop=_stop,
                priority=pri,
            )
            _md = next((m for m in project.materials if m.name == mat), None)
            if _md is not None:
                _sheet = _md.kind in ("pec", "conducting_sheet")
            else:
                _sheet = mat in ("copper", "pec") or "copper" in mat
            if _sheet:
                _axes = zero_extent_axes(_start, _stop)
                if _axes:  # widened after meshing, see inflate_sheet_box()
                    sheet_boxes.append((_box, _axes))
            if pr.get("edges2grid"):
                dirs = pr.get("edges2grid", "xy")
                try:
                    FDTD.AddEdges2Grid(dirs=dirs, properties=prop, metal_edge_res=pr.get("metal_edge_res"))
                except Exception as e:
                    print("AddEdges2Grid warning:", e)
        elif kind in ("wire", "curve"):
            pts = [pt for pt in (pr.get("points") or []) if len(pt) >= 3]
            if len(pts) < 2:
                raise ValueError(
                    f"{kind.capitalize()} primitive '{name}' needs >= 2 points"
                )
            cols = [[f32(pt[k]) for pt in pts] for k in range(3)]
            if kind == "wire":
                prop.AddWire(cols, float(pr.get("radius", 0.5)), priority=pri)
            else:
                prop.AddCurve(cols, priority=pri)
        elif kind == "polygon":
            axis = pr.get("axis", "z")
            coord = f32(pr.get("coord", 0.0))
            pts = pr.get("points") or []
            if len(pts) < 3:
                raise ValueError(f"Polygon primitive '{name}' needs >= 3 points")
            # CSXCAD expects columnar [xs, ys], NOT a list of [x, y] pairs
            xs = [f32(pt[0]) for pt in pts]
            ys = [f32(pt[1]) for pt in pts]
            length = float(pr.get("length") or 0.0)
            if length > 0:
                # extruded solid prism (thickness = length)
                prop.AddLinPoly([xs, ys], axis, coord, f32(length), priority=pri)
            else:
                prop.AddPolygon([xs, ys], axis, coord, priority=pri)
        elif kind == "sphere":
            center = [f32(x) for x in pr.get("center", [])]
            if len(center) != 3:
                raise ValueError(f"Sphere primitive '{name}' needs a 3D center")
            prop.AddSphere(center, float(pr.get("radius", 0.5)), priority=pri)
        elif kind == "spherical_shell":
            center = [f32(x) for x in pr.get("center", [])]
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
        elif kind == "cylinder":
            prop.AddCylinder(
                [f32(x) for x in pr["start"]],
                [f32(x) for x in pr["stop"]],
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
                [f32(x) for x in pr["start"]],
                [f32(x) for x in pr["stop"]],
                float(pr.get("radius", 0.5)),
                width,
                priority=pri,
            )
        elif kind == "rotpoly":
            pts = pr.get("points") or []
            if len(pts) < 3:
                raise ValueError(
                    f"RotPoly primitive '{name}' needs >= 3 points"
                )
            us = [f32(pt[0]) for pt in pts]
            vs = [f32(pt[1]) for pt in pts]
            angle = pr.get("angle") or [0.0, 6.283185307179586]
            if len(angle) != 2:
                angle = [0.0, float(angle)]
            prop.AddRotPoly(
                [us, vs],
                pr.get("norm_dir", "x"),
                f32(pr.get("elevation", 0.0)),
                pr.get("rot_axis", "z"),
                [float(angle[0]), float(angle[1])],
                priority=pri,
            )
        elif kind == "stl":
            path = pr.get("path") or pr.get("mesh_path")
            stl_path = pr.get("stl_path") or ""
            if stl_path and not Path(stl_path).exists():
                stl_path = ""
            if (not path or not Path(path).exists()) and (not stl_path):
                raise ValueError(f"STL primitive '{name}' missing path: {path}")
            tris = None
            if path and Path(path).exists() and Path(path).suffix.lower() == ".npy":
                tris = np.load(path)
            from app.csxcad_builder.triangle_mesh import add_triangle_mesh

            # CSXCAD 0.6.x: no ContinuousStructure.AddMesh — Polyhedron instead
            mesh_prim = add_triangle_mesh(
                prop,
                name=name,
                triangles=tris,
                stl_path=stl_path or None,
                mesh_path=path if path and Path(path).exists() else None,
                priority=pri,
                align=bool(getattr(mesh, "align_coordinates", True)),
            )
            ntri = 0 if tris is None else len(tris)
            prim_type = type(mesh_prim).__name__
            if prim_type == "CSPrimBox":
                kind_txt = "axis-aligned box"
            elif prim_type == "CSPrimPolygon":
                kind_txt = "planar sheet polygon"
            else:
                kind_txt = "polyhedron"
            print(f"Added mesh primitive '{name}' as openEMS {kind_txt} ({ntri} triangles)")
            if pr.get("edges2grid"):
                dirs = pr.get("edges2grid", "xy")
                try:
                    FDTD.AddEdges2Grid(
                        dirs=dirs, properties=prop, metal_edge_res=pr.get("metal_edge_res")
                    )
                except Exception as e:
                    print("AddEdges2Grid warning (stl):", e)
        else:
            raise ValueError("Unknown primitive kind " + str(kind))

    port_objects = []
    # MSL (microstrip) ports are built AFTER the mesh exists: AddMSLPort samples
    # the propagation-direction grid lines and needs >= 5 of them, and its
    # signature is AddMSLPort(nr, metal_prop, start, stop, prop_dir, exc_dir).
    deferred_msl = []
    # Coaxial ports also sample the grid (measurement plane + probe boxes), so
    # they are created after the mesh as well.
    deferred_coax = []
    # The 0.37 line/curve ports all sample the grid: defer them too.
    deferred_strip = []
    deferred_cpw = []
    deferred_curve = []
    # Switched-off ports (active=False) are not written at all: openEMS numbers
    # ports consecutively, so only the active ones count (1, 2, 3, …).
    active_ports = [p for p in project.ports if bool(getattr(p, "active", True))]
    # Excitation phase is defined at the project's target frequency.  openEMS
    # takes a time delay; exp(-j*2*pi*f*delay) means a non-negative delay of
    # (360-phase) degrees reproduces the requested +phase at f0.
    _f_exc = float(
        project.mesh.target_frequency
        or 0.5 * (project.mesh.start_frequency + project.mesh.stop_frequency)
        or 1e9
    )

    def _excitation_kwargs(port) -> dict:
        if not bool(getattr(port, "excite_port", False)):
            return {}
        phase = float(getattr(port, "excite_phase_deg", 0.0) or 0.0)
        if abs(phase) < 1e-12 or _f_exc <= 0.0:
            return {}
        delay = ((360.0 - phase) % 360.0) / (360.0 * _f_exc)
        return {"delay": delay} if delay > 0.0 else {}

    inactive = [p for p in project.ports if not bool(getattr(p, "active", True))]
    if inactive:
        print(
            "Inactive port(s) skipped: "
            + ", ".join(str(getattr(p, "name", "?")) for p in inactive)
        )
    for idx, port in enumerate(active_ports, start=1):
        start = [f32(x) for x in port.start]
        stop = [f32(x) for x in port.stop]
        if port.type == "lumped":
            # "reverse" flips the port polarity (Start/Stop swapped)
            b_start, b_stop = port.oriented(start, stop)
            pobj = FDTD.AddLumpedPort(
                idx,
                port.resistance,
                b_start,
                b_stop,
                port.direction,
                1.0 if port.excite_port else 0.0,
                priority=15,
                edges2grid=port.mesh_dirs if port.mesh_dirs else "xy",
                **_excitation_kwargs(port),
            )
            port_objects.append((port, pobj))
        elif port.type == "msl":
            # the swap happens after the zero-length extension below
            deferred_msl.append((idx, port, start, stop))
        elif port.type == "coaxial":
            deferred_coax.append((idx, port, start, stop))
        elif port.type == "stripline":
            deferred_strip.append((idx, port, start, stop))
        elif port.type == "cpw":
            deferred_cpw.append((idx, port, start, stop))
        elif port.type == "curve":
            deferred_curve.append((idx, port, start, stop))
        elif port.type == "rect_waveguide":
            a_wg = float(getattr(port, "wg_a", 0.0) or 0.0)
            b_wg = float(getattr(port, "wg_b", 0.0) or 0.0)
            mode = str(getattr(port, "wg_mode", "") or "TE10").strip().upper()
            if a_wg <= 0.0 or b_wg <= 0.0:
                raise ValueError(
                    f"rect_waveguide port '{port.name}': the waveguide width a "
                    "and height b must be > 0 - set them in the Port dialog "
                    "('Waveguide a' / 'Waveguide b')"
                )
            unit = float(project.mesh.unit_to_meters())
            pobj = FDTD.AddRectWaveGuidePort(
                idx,
                start,
                stop,
                port.direction,
                a_wg * unit,
                b_wg * unit,
                mode,
                excite=1.0 if port.excite_port else 0.0,
                **_excitation_kwargs(port),
            )
            port_objects.append((port, pobj))
            if bool(getattr(port, "reverse", False)):
                print(
                    f"rect_waveguide port '{port.name}': 'reverse' is ignored "
                    "(its mode direction comes from the Direction field)"
                )
        elif port.type == "circ_waveguide":
            radius = float(getattr(port, "wg_radius", 0.0) or 0.0)
            if radius <= 0.0:
                raise ValueError(
                    f"circ_waveguide port '{port.name}': the waveguide radius "
                    "must be > 0"
                )
            mode = str(getattr(port, "wg_mode", "") or "TE11").strip().upper()
            unit = float(project.mesh.unit_to_meters())
            e_func, h_func, kc = _circ_wg_mode_funcs(
                radius,
                mode,
                float(getattr(port, "wg_pol_ang", 0.0) or 0.0),
                unit,
            )
            pobj = FDTD.AddWaveGuidePort(
                idx,
                start,
                stop,
                port.direction,
                e_func,
                h_func,
                kc,
                excite=1.0 if port.excite_port else 0.0,
                **_excitation_kwargs(port),
            )
            port_objects.append((port, pobj))
            if bool(getattr(port, "reverse", False)):
                print(
                    f"circ_waveguide port '{port.name}': 'reverse' is ignored "
                    "(its mode direction comes from the Direction field)"
                )
        elif port.type == "waveguide":
            # CST-style port: a 2-D eigenmode solve of the port face (all the
            # geometry is in CSX by now) writes the mode files openEMS feeds.
            from app.simulation.wg_modes import add_mode_solver_port

            b_start, b_stop = port.oriented(start, stop)
            pobj = add_mode_solver_port(
                FDTD,
                CSX,
                port,
                idx,
                b_start,
                b_stop,
                float(project.mesh.unit_to_meters()),
                float(project.mesh.start_frequency),
                float(project.mesh.stop_frequency),
                WORK_DIR / "port_modes",
                excite=1.0 if port.excite_port else 0.0,
                symmetry=project.boundary,
                **_excitation_kwargs(port),
            )
            port_objects.append((port, pobj))
        else:
            print("Unsupported port type:", port.type)

    _dump_boxes = {}  # dump name -> its CSXCAD box, refitted once the grid exists
    if project.sim.field_dumps_enabled:
        for dump in project.dumps:
            if not dump.enabled:
                continue
            _dump_types = {
                "E": 10,
                "H": 11,
                "J": 12,
                "Jtot": 13,
                "D": 14,
                "B": 15,
                "SAR": 20,
                "SAR1g": 21,
                "SAR10g": 22,
                "SARraw": 29,
            }
            qty = str(getattr(dump, "quantity", "E"))
            is_sar = qty in {"SAR", "SAR1g", "SAR10g", "SARraw"}
            if qty == "custom":
                dump_type = int(getattr(dump, "custom_dump_type", 10) or 10)
            else:
                dump_type = _dump_types.get(qty, 10)
                # Types 0..5 are the time-domain forms of 10..15.  SAR only
                # exists in the frequency domain (20..22, 29).
                if not is_sar and not dump.frequency_domain:
                    dump_type -= 10
            props_kw = dict(
                file_type=int(getattr(dump, "file_type", 1) or 1),
                dump_mode=int(getattr(dump, "dump_mode", 1) or 1),
            )
            if is_sar and not dump.frequency_domain:
                print(f"WARNING: SAR dump '{dump.name}' forced to frequency domain")
            if dump.frequency_domain or is_sar:
                freqs = getattr(dump, "frequencies", None) or [dump.frequency]
                props_kw["frequency"] = [float(f) for f in freqs]
            if any(int(s) != 1 for s in dump.sub_sampling):
                props_kw["sub_sampling"] = list(dump.sub_sampling)
            opt_res = getattr(dump, "opt_resolution", None)
            if isinstance(opt_res, (list, tuple)) and len(opt_res) == 3 and all(
                float(v) > 0.0 for v in opt_res
            ):
                props_kw["opt_resolution"] = [float(v) for v in opt_res]
            d = CSX.AddDump(dump.name, dump_type=dump_type, **props_kw)
            _dump_boxes[dump.name] = d.AddBox(
                [f32(x) for x in dump.start], [f32(x) for x in dump.stop]
            )

    print("Registered easyMesh primitives:", len(primitives_mesh_setup))
    # easyMesh can emit numpy RuntimeWarnings (mean of empty slice) — not fatal
    import warnings

    # Authored coordinates (primitives, ports, dumps, NF2FF, manual lines): the
    # repair pass must never remove one of these lines. Same input as the
    # preview build, so the solver script and the preview agree.
    try:
        _protected = protected_coordinates(
            source_coordinates(project, prims, mesh.manual_mesh_lines)
        )
    except Exception as _e:  # noqa: BLE001 — protection must not block a run
        print(f"  repair protection skipped: {_e}")
        _protected = None
    try:
        from app.meshing.stl_planes import stl_plane_setup

        _stl_planes = stl_plane_setup(project, prims, mesh.manual_mesh_lines)
    except Exception as _e:  # noqa: BLE001 — never block a run
        print(f"  imported-solid face planes skipped: {_e}")
        _stl_planes = None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        setup = generate_mesh(
            CSX,
            mesh,
            project.boundary,
            targets,
            primitives_mesh_setup=primitives_mesh_setup,
            properties_mesh_setup=properties_mesh_setup,
            ports=active_ports,
            protected=_protected,
            stl_planes=_stl_planes,
        )
    # Zero-thickness PEC sheets only get their 1 nm thickness once the grid
    # exists — the mesher must see the authored geometry.
    for _box, _axes in sheet_boxes:
        inflate_sheet_box(_box, _axes)
    print("Mesh setup:", json.dumps(setup, indent=2, default=str))

    dedupe_grid_lines(
        CSX,
        ulp_align=bool(getattr(mesh, "align_coordinates", True)),
        protect=_protected,
    )

    # Now that the mesh exists, add the deferred MSL ports. AddMSLPort adds the
    # microstrip metal strip (prop_dir x transverse) and needs the grid lines.
    for idx, port, start, stop in deferred_msl:
        try:
            prop_dir, exc_dir = resolve_msl_axes(port)
        except ValueError as e:
            print(f"ERROR: MSL port '{port.name}' skipped: {e}")
            continue
        # A zero length along the line tells openEMS nothing about the
        # propagation direction (MSLPort.direction = sign(stop-start) -> 0 ->
        # zero-weight current probes) and gives no strip, so the box is extended
        # by one grid cell here. The port in the project keeps its zero length.
        pi = ("x", "y", "z").index(prop_dir)
        start, stop, widened = extend_zero_propagation(
            start,
            stop,
            prop_dir,
            CSX.GetGrid().GetLines(pi),
            reverse=bool(getattr(port, "reverse", False)),
        )
        if widened:
            print(
                f"MSL port '{port.name}': zero length along {prop_dir} -> "
                f"extended by one cell ({start[pi]:g} .. {stop[pi]:g})"
            )
        # "reverse" flips the propagation/port sense (Start/Stop swapped); done
        # after the extension so a zero-length port still gets its cell.
        start, stop = port.oriented(start, stop)
        if bool(getattr(port, "reverse", False)):
            print(f"MSL port '{port.name}': reversed (propagation sense flipped)")
        metal = CSX.AddMetal(f"msl_{idx}_{port.name}_strip")
        pobj = FDTD.AddMSLPort(
            idx,
            metal,
            start,
            stop,
            prop_dir,
            exc_dir,
            # An MSL port is a measurement plane, not a termination.  Without a
            # matched feed the line ends open at the port and reflects almost
            # everything (S11 ~ 0 dB, passivity > 1).  Feed_R terminates the
            # line with the port's own resistance, like the lumped port.
            Feed_R=float(getattr(port, "resistance", 50.0) or 50.0),
            excite=1.0 if port.excite_port else 0.0,
            priority=15,
            **_excitation_kwargs(port),
        )
        port_objects.append((port, pobj))
        print(f"MSL port {idx} '{port.name}': prop_dir={prop_dir} exc_dir={exc_dir}")
    # Coaxial ports (openEMS >= 0.37) also need the mesh: they create their
    # inner/outer conductors and sample the grid for the measurement plane.
    for idx, port, start, stop in deferred_coax:
        if not hasattr(FDTD, "AddCoaxialPort"):
            raise RuntimeError(
                f"coaxial port '{port.name}' requires openEMS >= 0.37, but the "
                "selected simulation Python provides no AddCoaxialPort. Switch "
                "Settings -> Paths -> Simulation Python to the 0.37 environment "
                "(or change the port type)."
            )
        b_start, b_stop = port.oriented(start, stop)
        pec_name = str(
            getattr(port, "coax_pec_material", "")
            or getattr(port, "metal", "")
            or "copper"
        )
        pec_prop = props.get(pec_name) or get_or_create_prop(
            CSX, pec_name, project.materials
        )
        dielectric_name = str(
            getattr(port, "coax_dielectric_material", "") or ""
        ).strip()
        mat_prop = None
        if dielectric_name:
            mat_prop = props.get(dielectric_name) or get_or_create_prop(
                CSX, dielectric_name, project.materials
            )
        # The port's Z_ref and probes are finite differences across adjacent
        # grid lines; warn when the mesh does not resolve the conductor radii.
        _pi = ("x", "y", "z").index(port.direction)
        _trans = [i for i in range(3) if i != _pi]
        _radii = [
            float(getattr(port, "coax_r_i", 0.0) or 0.0),
            float(getattr(port, "coax_r_o", 0.0) or 0.0),
            float(getattr(port, "coax_r_os", 0.0) or 0.0),
        ]
        _missing_radii: list[str] = []
        try:
            _grid = CSX.GetGrid()
            for _axis in _trans:
                _lines = np.asarray(_grid.GetLines(_axis), dtype=float)
                _center = float(b_start[_axis])
                for _radius in _radii:
                    for _coord in (_center - _radius, _center + _radius):
                        if _lines.size and np.min(np.abs(_lines - _coord)) > 1e-6:
                            _missing_radii.append(
                                f"{_axis}={_coord:g}"
                            )
        except Exception:  # noqa: BLE001 - warning only
            _missing_radii = []
        if _missing_radii:
            print(
                f"WARNING: coaxial port '{port.name}': the mesh has no grid line "
                f"at {', '.join(sorted(set(_missing_radii)))}. Z_ref and the "
                "S-parameters need the radii r_i/r_o/r_os resolved; add manual "
                "mesh lines or reduce min_cellsize."
            )
        pobj = FDTD.AddCoaxialPort(
            idx,
            pec_prop,
            mat_prop,
            b_start,
            b_stop,
            port.direction,
            float(getattr(port, "coax_r_i", 0.0) or 0.0),
            float(getattr(port, "coax_r_o", 0.0) or 0.0),
            float(getattr(port, "coax_r_os", 0.0) or 0.0),
            excite=1.0 if port.excite_port else 0.0,
            priority=15,
            **_excitation_kwargs(port),
        )
        port_objects.append((port, pobj))
        print(
            f"Coaxial port {idx} '{port.name}': dir={port.direction} "
            f"r_i={float(port.coax_r_i):g} r_o={float(port.coax_r_o):g} "
            f"r_os={float(port.coax_r_os):g}"
        )
    # Stripline (openEMS >= 0.37): the port adds the strip metal itself and
    # samples the grid for its voltage/current probes.
    for idx, port, start, stop in deferred_strip:
        if not hasattr(FDTD, "AddStripLinePort"):
            raise RuntimeError(
                f"stripline port '{port.name}' requires openEMS >= 0.37, but the "
                "selected simulation Python provides no AddStripLinePort. Switch "
                "Settings -> Paths -> Simulation Python to the 0.37 environment "
                "(or change the port type)."
            )
        prop_dir, height_axis = port_axes(port, start, stop)
        b_start, b_stop = port.oriented(start, stop)
        metal_name = str(getattr(port, "metal", "") or "copper")
        metal = props.get(metal_name) or get_or_create_prop(
            CSX, metal_name, project.materials
        )
        pobj = FDTD.AddStripLinePort(
            idx,
            metal,
            b_start,
            b_stop,
            prop_dir,
            height_axis,
            float(getattr(port, "strip_height", 0.0) or 0.0),
            excite=1.0 if port.excite_port else 0.0,
            priority=15,
            **_excitation_kwargs(port),
        )
        port_objects.append((port, pobj))
        print(
            f"Stripline port {idx} '{port.name}': prop={prop_dir} "
            f"height={height_axis} h={float(port.strip_height):g}"
        )
    # CPW (openEMS >= 0.37): metal + slot probes are created by the port.
    for idx, port, start, stop in deferred_cpw:
        if not hasattr(FDTD, "AddCPWPort"):
            raise RuntimeError(
                f"cpw port '{port.name}' requires openEMS >= 0.37, but the "
                "selected simulation Python provides no AddCPWPort. Switch "
                "Settings -> Paths -> Simulation Python to the 0.37 environment "
                "(or change the port type)."
            )
        prop_dir, gap_axis = port_axes(port, start, stop)
        b_start, b_stop = port.oriented(start, stop)
        metal_name = str(getattr(port, "metal", "") or "copper")
        metal = props.get(metal_name) or get_or_create_prop(
            CSX, metal_name, project.materials
        )
        pobj = FDTD.AddCPWPort(
            idx,
            metal,
            b_start,
            b_stop,
            prop_dir,
            gap_axis,
            float(getattr(port, "cpw_gap", 0.0) or 0.0),
            excite=1.0 if port.excite_port else 0.0,
            priority=15,
            **_excitation_kwargs(port),
        )
        port_objects.append((port, pobj))
        print(
            f"CPW port {idx} '{port.name}': prop={prop_dir} "
            f"gap_dir={gap_axis} gap={float(port.cpw_gap):g}"
        )
    # Curve (openEMS >= 0.37): a one-cell 1-D port on the nearest mesh edge.
    for idx, port, start, stop in deferred_curve:
        if not hasattr(FDTD, "AddCurvePort"):
            raise RuntimeError(
                f"curve port '{port.name}' requires openEMS >= 0.37, but the "
                "selected simulation Python provides no AddCurvePort. Switch "
                "Settings -> Paths -> Simulation Python to the 0.37 environment "
                "(or change the port type)."
            )
        b_start, b_stop = port.oriented(start, stop)
        pobj = FDTD.AddCurvePort(
            idx,
            float(getattr(port, "resistance", 50.0) or 50.0),
            b_start,
            b_stop,
            excite=1.0 if port.excite_port else 0.0,
            priority=15,
            **_excitation_kwargs(port),
        )
        port_objects.append((port, pobj))
        if bool(getattr(port, "reverse", False)):
            print(
                f"curve port '{port.name}': 'reverse' is ignored "
                "(its direction is the dominant Start/Stop delta)"
            )
        print(f"Curve port {idx} '{port.name}': R={float(port.resistance):g}")
    # Keep S-param indexing in port-number order (deferred ports were added
    # last): compute_sparams_from_ports numbers the columns by list position.
    port_objects.sort(key=lambda po: getattr(po[1], "number", 0))

    report = validate_mesh(
        CSX,
        targets,
        ports=active_ports,
        max_grading=mesh.effective_max_grading_ratio(),
        coord_system=mesh.coord_system,
        boundary=project.boundary,
    )
    for line in report_to_lines(report):
        try:
            print(line)
        except UnicodeEncodeError:
            # e.g. rho/phi axis labels on a cp1252 Windows console
            print(line.encode("cp1252", errors="replace").decode("cp1252"))
    if not report.ok:
        print("ERROR: mesh validation failed — aborting simulation")
        return 2

    nf2ff_box = None
    domain = get_domain_box(CSX)
    if domain is not None:
        from app.meshing.bounds import fit_dump_box_to_grid as _fit_dump

        _grid_lines = [list(CSX.GetGrid().GetLines(a)) for a in "xyz"]
        for dump in project.dumps:
            if not dump.enabled or dump.name not in _dump_boxes:
                continue
            fitted = _fit_dump(dump.start, dump.stop, _grid_lines)
            if fitted is None:
                print(
                    f"WARNING: dump '{dump.name}' box {dump.start} -> {dump.stop} is outside "
                    f"the FDTD domain {domain[0]} -> {domain[1]}; openEMS will disable it"
                )
                continue
            lo, hi, notes = fitted
            if notes:
                _dump_boxes[dump.name].SetStart([f32(v) for v in lo])
                _dump_boxes[dump.name].SetStop([f32(v) for v in hi])
                print(f"Field dump '{dump.name}' adjusted: " + "; ".join(notes))
    if project.sim.nf2ff_enabled and project.nf2ff.enabled and project.mesh.is_cylindrical:
        print("NF2FF skipped: far-field post-processing is not supported in "
              "cylindrical mode (S-params and field dumps still run)")
    if (
        project.sim.nf2ff_enabled
        and project.nf2ff.enabled
        and not project.mesh.is_cylindrical
    ):
        # "Automatic" NF2FF placement must be applied before the box is built.
        # A freshly generated project carries the model default (-1..1 mm);
        # on a 1 m dipole that snaps to a single grid line and produces a
        # degenerate zero-area NF2FF surface.  Fit it here as well as in the
        # GUI, so headless runs (project_run.py) are safe too.
        _box_mode = str(getattr(project.nf2ff, "box_mode", "auto") or "auto").lower()
        if _box_mode == "auto":
            _fit = nf2ff_auto_fit(
                prims, mesh, project.sim, project.boundary, targets
            )
            if _fit is not None:
                _fit_start, _fit_stop = _fit
                project.nf2ff.start = [float(v) for v in _fit_start]
                project.nf2ff.stop = [float(v) for v in _fit_stop]
                project.nf2ff.center = [
                    0.5 * (float(_fit_start[i]) + float(_fit_stop[i]))
                    for i in range(3)
                ]
                print(
                    "NF2FF auto-fit to geometry: "
                    f"{project.nf2ff.start} -> {project.nf2ff.stop}"
                )
        nf_start = [f32(x) for x in project.nf2ff.start]
        nf_stop = [f32(x) for x in project.nf2ff.stop]
        if domain is not None:
            clamped = clamp_box_into_domain(nf_start, nf_stop, domain[0], domain[1])
            if clamped is None:
                print(
                    f"WARNING: NF2FF box {nf_start} -> {nf_stop} does not fit into the FDTD "
                    f"domain {domain[0]} -> {domain[1]}; openEMS will disable it"
                )
            else:
                if any(
                    abs(a - b) > 1e-9
                    for a, b in zip(clamped[0] + clamped[1], nf_start + nf_stop)
                ):
                    print(f"NF2FF box clamped into FDTD domain: {nf_start} -> {nf_stop} => {clamped[0]} -> {clamped[1]}")
                # A face that crossed a symmetry plane belongs ON the plane:
                # the clamp's pad would push it off (1 drawing unit inside the
                # cut domain edge), so nf2ff_faces no longer sees it there and
                # mirrors nothing - the far field of a quarter model then comes
                # from a box face cutting through the structure (horn: Dmax
                # 14.1 -> 9.0 dBi, Prad / 10).  Pin it back onto the plane.
                from app.meshing.symmetry import pin_to_planes as _pin_to_planes

                nf_start, nf_stop = _pin_to_planes(
                    project.boundary, nf_start, nf_stop, clamped[0], clamped[1]
                )
        # Snap all six box faces onto existing grid lines. openEMS expands
        # each dump face independently to the enclosing cell: a zero-extent
        # face snaps to the nearest line while a finite-extent face expands
        # outward.  If the box coordinates are not exactly on grid lines the
        # adjacent faces end up on different lines and the recording surface
        # has gaps -> leaked fields -> systematically underestimated Prad /
        # efficiency.  Snapping the corner coordinates to the grid makes all
        # six faces share the same lines, closing the surface.
        _grid = CSX.GetGrid()
        _snapped = False
        for _ny in range(3):
            _lines = np.asarray(_grid.GetLines(_ny), dtype=float)
            if _lines.size == 0:
                continue
            _s = float(_lines[int(np.argmin(np.abs(_lines - nf_start[_ny])))])
            _e = float(_lines[int(np.argmin(np.abs(_lines - nf_stop[_ny])))])
            if _s > _e:
                _s, _e = _e, _s
            if _s == _e:
                print(
                    f"WARNING: NF2FF box collapses in axis {_ny} after grid snap "
                    f"({_s}); NF2FF surface will be degenerate"
                )
            if _s != nf_start[_ny] or _e != nf_stop[_ny]:
                _snapped = True
            nf_start[_ny] = _s
            nf_stop[_ny] = _e
        if _snapped:
            print(f"NF2FF box snapped to grid lines: {nf_start} -> {nf_stop}")
        # NF2FF box placement rule (app.meshing.bounds): at least lambda/10
        # off the geometry and at least lambda/4 inside the PML, on the box as
        # snapped above.  Printed in the '[WARNING] code: ...' form so the run
        # status lists each violation as its own finding.  A warning, never a
        # block: a manually placed box stays the user's decision.
        try:
            from app.meshing.bounds import (
                nf2ff_box_clearance_units,
                nf2ff_clearance_limits_units,
                nf2ff_pml_clearance_units,
                nf2ff_required_air_margin_units,
            )

            from app.meshing.symmetry import planes as _sym_planes_chk

            _geo_min, _pml_min = nf2ff_clearance_limits_units(targets)
            # Against the full structure: a face on a symmetry plane stands
            # for its mirror image, so unfold the box across each plane.
            _chk_start, _chk_stop = list(nf_start), list(nf_stop)
            for _ax, (_kind, _plane) in _sym_planes_chk(project.boundary).items():
                _i = "xyz".index(_ax)
                _far = max(_chk_start[_i], _chk_stop[_i])
                if min(_chk_start[_i], _chk_stop[_i]) <= _plane + 1e-9:
                    _chk_start[_i], _chk_stop[_i] = 2.0 * _plane - _far, _far
            _clearance, _clear_face = nf2ff_box_clearance_units(
                prims, _chk_start, _chk_stop
            )
            if np.isfinite(_clearance) and _clearance < _geo_min:
                print(
                    f"[WARNING] nf2ff_geometry_clearance: NF2FF box is only "
                    f"{_clearance:.4g} from the geometry on {_clear_face} "
                    f"(rule: >= lambda/10 = {_geo_min:.4g}); move it out or "
                    "use 'Fit NF2FF to Geometry'.",
                    flush=True,
                )
            from app.meshing.symmetry import planes as _sym_planes_pml

            _bnd = project.boundary
            _pml_cells = [
                int(getattr(_bnd, "pml_size", 8) or 8)
                if str(getattr(_bnd, _face, "")).upper().startswith("PML")
                else 0
                for _face in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")
            ]
            # The min face of an axis cut by a symmetry plane is the PEC/PMC
            # wall on the plane, not a PML: no clearance applies there.
            for _sym_ax in _sym_planes_pml(_bnd):
                _pml_cells[2 * "xyz".index(_sym_ax)] = 0
            _pml_clear, _pml_face = nf2ff_pml_clearance_units(
                [np.asarray(_grid.GetLines(_ax), dtype=float) for _ax in range(3)],
                _pml_cells,
                nf_start,
                nf_stop,
            )
            if np.isfinite(_pml_clear) and _pml_clear < _pml_min:
                print(
                    f"[WARNING] nf2ff_pml_clearance: NF2FF box is only "
                    f"{_pml_clear:.4g} from the PML on {_pml_face} (rule: >= "
                    f"lambda/4 = {_pml_min:.4g}); the recorded fields are "
                    "corrupted near the absorber. Shrink the box (auto mode / "
                    "'Fit NF2FF to Geometry') or enlarge the air margin to >= "
                    f"{nf2ff_required_air_margin_units(targets):.4g}.",
                    flush=True,
                )
            elif np.isfinite(_pml_clear):
                print(
                    f"NF2FF box clearance: geometry {_clearance:.4g} "
                    f"({_clear_face}), PML {_pml_clear:.4g} ({_pml_face})",
                    flush=True,
                )
        except Exception as _e:  # noqa: BLE001 — a warning must not block
            print(f"NF2FF clearance check skipped: {_e}", flush=True)
        # The far-field sphere is centred on project.nf2ff.center; the box must be
        # centred on that same point, otherwise the surface integral is evaluated
        # off-centre and the pattern comes out distorted (a dipole went from
        # Dmax 2.1 / 78 deg to 3.3 dBi / 45 deg with center z=6.15). This is the
        # common stale-state bug after the old asymmetric "Fit". Snap to the box
        # centre — an off-centre reference is never wanted.
        # Symmetry planes: the face on a plane is not recorded but mirrored
        # (PEC/PMC image), and the far-field centre stays on the plane.
        from app.meshing.symmetry import nf2ff_faces as _nf2ff_sym_faces

        nf_start, nf_stop, _nf_dirs, _nf_mirror, _nf_sym_centre = _nf2ff_sym_faces(
            project.boundary, nf_start, nf_stop
        )
        if any(_nf_mirror):
            print(f"NF2FF symmetry: mirrored faces {_nf_mirror} (1 = PEC, 2 = PMC)")
        _box_center = nf2ff_box_center(nf_start, nf_stop)
        for _i, _v in enumerate(_nf_sym_centre):
            if _v is not None:
                _box_center[_i] = _v
        _c = [float(x) for x in (getattr(project.nf2ff, "center", None) or [0.0, 0.0, 0.0])]
        _off = max(abs(_c[_i] - _box_center[_i]) for _i in range(3))
        if _off > 1e-6:
            print(
                f"WARNING: NF2FF center {_c} != box center {_box_center} "
                f"(off by {_off:.3g}); an off-centre reference distorts the far "
                f"field -> using the box center"
            )
            project.nf2ff.center = _box_center
        # Force all six faces: FDTD.CreateNF2FFBox derives directions/mirror from
        # the *domain* boundary types (PEC/PMC face -> skip + mirrored copy),
        # which is only correct for a box pinned to the domain edges — and the
        # installed openEMS build cannot override the derived directions.
        # Our box is explicitly placed (usually interior): build it directly with
        # every face recorded and no mirroring.
        nf2ff_box = NF2FFBox(
            CSX, "nf2ff", nf_start, nf_stop, directions=_nf_dirs, mirror=_nf_mirror
        )

    # Keep the meshed CSX in the project folder: when the project is re-opened
    # the GUI restores the Mesh Viewer (exact mesh + geometry) and the S-param
    # Viewer from the recorded paths. Written here so it exists for --mesh-only
    # builds too and survives a later FDTD failure/crash.
    try:
        WORK_DIR.mkdir(parents=True, exist_ok=True)
        CSX.Write2XML(str(WORK_DIR / "csx.xml"))
        print("CSX saved:", WORK_DIR / "csx.xml")
    except Exception as e:  # noqa: BLE001
        print("WARNING: could not save CSX xml:", e)

    if "--mesh-only" in sys.argv[1:]:
        print("MESH ONLY: CSX + easyMesh build verified, skipping FDTD run")
        return 0

    # The 0.0.36 build labels TimeStepMethod=1 as "Rennings_1" and can still
    # choose a timestep far above the CFL limit for a 0.0178 mm copper cell.
    # Force the conservative CFL step explicitly for the default (auto/1)
    # path; an explicit Rennings2 (3) stays untouched.  openEMS >= 0.37
    # computes its own (smaller) CFL step and warns when a larger one is
    # forced, so there the engine value is kept; TimeStepFactor still applies.
    if _tsm not in (3,):
        try:
            from app.simulation.openems_compat import needs_forced_cfl_timestep

            _force_cfl = needs_forced_cfl_timestep()
        except Exception:  # noqa: BLE001 - unknown build: keep old behaviour
            _force_cfl = True
        if not _force_cfl:
            print("FDTD timestep: openEMS >= 0.37 calculates the CFL step")
        else:
            try:
                import math as _math
                from app.meshing.timing import courant_timestep

                _lines = {
                    axis: np.asarray(CSX.GetGrid().GetLines(i), dtype=float)
                    for i, axis in enumerate("xyz")
                }
                _eps = max(
                    [1.0]
                    + [
                        float(getattr(m, "epsilon", 1.0) or 1.0)
                        for m in getattr(project, "materials", [])
                    ]
                )
                _dt_cfl = courant_timestep(_lines, mesh.unit_to_meters())
                if _dt_cfl > 0.0:
                    _dt_cfl /= _math.sqrt(_eps)
                    _factor = float(getattr(_sim, "time_step_factor", 0.0) or 1.0)
                    FDTD.SetTimeStep(_dt_cfl * min(1.0, _factor) * 0.98)
                    print(
                        "FDTD timestep forced to CFL: "
                        f"{_dt_cfl * min(1.0, _factor) * 0.98 * 1e12:.5g} ps "
                        f"(eps_max={_eps:g})"
                    )
            except Exception as _e:  # noqa: BLE001 - never block the run
                print(f"WARNING: could not force the CFL timestep: {_e}")

    # Project folder layout: raw openEMS outputs (et/ht, port dumps, nf2ff_*.h5)
    # live in WORK_DIR/simulation (FDTD.Run creates it itself), processed
    # results go to WORK_DIR/sparams, WORK_DIR/fields and WORK_DIR/nf2ff.
    out_dir = WORK_DIR / "simulation"
    cleanup_old = bool(getattr(_sim, "cleanup", True))
    # Strict layout: exactly one run folder, <project>/simulation.  A rerun
    # overwrites it instead of creating timestamped sibling folders (those used
    # to make the Field Viewer search the wrong directory).
    if out_dir.exists():
        import shutil

        print("Cleaning old simulation directory:", out_dir)
        shutil.rmtree(out_dir, ignore_errors=True)
        if out_dir.exists():
            raise RuntimeError(
                f"Old simulation folder is locked and cannot be overwritten:\n"
                f"{out_dir}\n\nClose open HDF5/CSX/field viewers and run again."
            )
    if not cleanup_old:
        out_dir.mkdir(parents=True, exist_ok=True)
    print("Running openEMS into", out_dir)
    run_kw: dict = {
        "verbose": int(getattr(_sim, "verbose", 3) or 0),
        "cleanup": cleanup_old,
    }
    n_threads = int(getattr(_sim, "num_threads", 0) or 0)
    if n_threads > 0:
        run_kw["numThreads"] = n_threads
        print(f"FDTD threads (numThreads) = {n_threads}")
    else:
        print("FDTD threads: auto (all cores)")
    _eng = str(getattr(_sim, "engine", "") or "").strip()
    if _eng:
        run_kw["engine"] = _eng
    for _key, _attr in (
        ("disable_dumps", "disable_dumps"),
        ("dump_statistics", "dump_statistics"),
        ("debug_material", "debug_material"),
        ("debug_PEC", "debug_pec"),
        ("debug_boxes", "debug_boxes"),
        ("debug_operator", "debug_operator"),
        ("debug_CSX", "debug_csx"),
        ("showProbeDiscretization", "show_probe_discretization"),
        ("legacyHDF5Dumps", "legacy_hdf5_dumps"),
    ):
        if getattr(_sim, _attr, False):
            run_kw[_key] = True
    if getattr(_sim, "setup_only", False):
        run_kw["setup_only"] = True
    print("Solver options:", run_kw)
    # openEMS 0.0.36's Run() asserts os.getcwd() == os.path.realpath(sim_path):
    # a drive-letter case difference (getcwd returns 'c:' but realpath 'C:') or a
    # short/symlink name trips it (openEMS issues #113/#284). Passing the
    # realpath makes the chdir'd cwd match, so the assertion passes.
    FDTD.Run(os.path.realpath(str(out_dir)), **run_kw)
    if run_kw.get("setup_only"):
        print("setup_only: FDTD setup done — skipping the run and post-processing")
        return 0
    print("Simulation finished (FDTD.Run complete)")
    print(
        "Post-processing started - the solver has exited; the next steps only "
        "read its output files (no more FDTD computation)."
    )

    # Evaluate S-params over the EXCITATION band only. Outside
    # [f_start, f_stop] the Gaussian pulse carries (almost) no energy, so
    # |S11| = |uf_ref| / |uf_inc| divides noise by ~zero and explodes
    # (|S11| >> 1) — that garbage dominated the S-param plots. The mesh is
    # sized for this band, so a resonance can only be trusted here anyway.
    freqs = np.linspace(project.mesh.start_frequency, project.mesh.stop_frequency, 201)
    print(
        "[1/3] S-parameters: %d port(s) x %d frequencies ..." % (len(port_objects), len(freqs)),
        flush=True,
    )
    s_table = {}
    written = {}
    # Per-port S-param reference: "auto" follows openEMS (R for lumped/curve,
    # extracted line/waveguide impedance for MSL/coax/stripline/CPW/waveguide),
    # "port" forces R/Feed_R, "fixed" uses sparam_ref_z0.  The Touchstone header
    # records the excited port's value (Touchstone 1.0 has one z0).
    _exc = next(
        (po for po in port_objects if getattr(po[0], "excite_port", False)),
        port_objects[0] if port_objects else None,
    )
    ref_z = 50.0

    def _reference_z() -> float:
        if not _exc:
            return 50.0
        _value = sp.port_reference_impedance(_exc[0], _exc[1])
        if _value is not None:
            return float(_value)
        return float(getattr(_exc[0], "resistance", 50.0) or 50.0)

    try:
        s_table = sp.compute_sparams_from_ports(out_dir, port_objects, freqs)
        ref_z = _reference_z()
        print(f"S-param reference impedance: {ref_z:g} ohm")
        _all_refs = [
            (str(getattr(_pd, "name", "?")), sp.port_reference_impedance(_pd, _po))
            for _pd, _po in port_objects
        ]
        _distinct = {round(_v, 6) for _n, _v in _all_refs if _v is not None}
        if len(_distinct) > 1:
            _txt = ", ".join(
                f"{_n}={_v:g}" for _n, _v in _all_refs if _v is not None
            )
            print(
                "WARNING: ports use different S-param reference impedances "
                f"({_txt}); the S-matrix mixes them and Touchstone z0 records "
                "the excited port. Set 'S-param reference' to a fixed value "
                "on all ports for one common reference."
            )
        print("S-param keys:", list(s_table.keys()))
        finite_ok = False
        for k, v in s_table.items():
            if k == "freq":
                continue
            arr = np.asarray(v, dtype=complex)
            if arr.size and np.any(np.isfinite(arr)):
                finite_ok = True
                break
        if not finite_ok:
            print("ERROR: S-param table has no finite values (CalcPort failed?)", flush=True)
        print(
            "      CalcPort done - writing JSON / Touchstone / plot to %s ..."
            % (WORK_DIR / "sparams"),
            flush=True,
        )
        written = sp.export_sparams(s_table, WORK_DIR / "sparams", basename="sparams", z0=ref_z)
        print("S-param outputs:", {k: str(v) for k, v in written.items()})
        touch = written.get("touchstone")
        if touch and Path(touch).exists():
            print("Wrote Touchstone:", touch)
        json_out = written.get("json")
        if not json_out or not Path(json_out).exists():
            print("ERROR: sparams.json was not written")
            return 4
    except Exception as e:
        print(f"S-param postproc FAILED: {e}")
        import traceback

        traceback.print_exc()
        return 3

    _enabled_dumps = [d for d in project.dumps if getattr(d, "enabled", True)]
    print(
        "[2/3] Field slices: %d enabled dump(s) -> %s ..."
        % (len(_enabled_dumps), WORK_DIR / "fields"),
        flush=True,
    )
    try:
        _slices = fld.plot_field_slices(out_dir, project.dumps, WORK_DIR / "fields")
        print("      wrote %d slice image(s)" % len(_slices or []), flush=True)
    except Exception as e:
        print("Field postproc warning:", e, flush=True)

    if nf2ff_box is not None:
        print("[3/3] NF2FF: transforming the near-field box -> %s ..."
              % (WORK_DIR / "nf2ff"), flush=True)
        try:
            # auto: S11 minimum; count: N points over the mesh range; list: explicit
            f_eval = nf.resolve_eval_frequencies(project, s_table)
            # P_acc is the authoritative accepted power (incoming - reflected)
            # from openEMS' CalcPort.  It avoids the waveguide/lumped U-I
            # normalization mismatch of the raw probe DFT fallback.
            pin_ports = nf.accepted_power_from_ports(port_objects, freqs, f_eval)
            # Symmetry planes: the ports carry 1/2 (1/4, 1/8) of the full
            # structure's power while the mirrored far field is the full one.
            from app.meshing.symmetry import power_fraction as _sym_fraction

            _frac = _sym_fraction(project.boundary)
            if pin_ports is not None and _frac < 1.0:
                pin_ports = [float(v) / _frac for v in pin_ports]
                print(
                    f"NF2FF symmetry: port power scaled by {1.0 / _frac:g} to the "
                    "full structure", flush=True
                )
            if pin_ports is not None:
                print("NF2FF accepted power P_acc from CalcPort:", pin_ports, flush=True)
            result = nf.compute_and_export(
                out_dir,
                nf2ff_box,
                f_eval,
                project.nf2ff,
                WORK_DIR / "nf2ff",
                pin=pin_ports,
            )
            print("NF2FF summary:", result.get("summary"), flush=True)
        except Exception as e:
            print("NF2FF postproc warning:", e, flush=True)
    else:
        print("[3/3] NF2FF: no NF2FF box - skipped", flush=True)

    print("DONE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
