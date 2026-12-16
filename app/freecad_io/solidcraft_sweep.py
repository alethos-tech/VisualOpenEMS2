"""Solidcraft parameter sweeps: plan, import and run one openEMS case per point.

The bridge starts from a normal ``solidcraft-openems-v1`` snapshot package
(created by ``tools/solidcraft_export.py``).  Every sweep point re-exports that
snapshot with ``solidcraft-cli export-snapshot --param NAME=VALUE``, imports it
with the regular Solidcraft importer, saves a standalone project and runs the
normal openEMS script generator.

Nothing here mutates the base project or the Solidcraft design.  A sweep is
planned first; solver runs require an explicit confirmation in the CLI or the
MCP tool.
"""

from __future__ import annotations

import copy
import csv
import itertools
import json
import math
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np

from app.ai.preflight import preflight
from app.freecad_io.solidcraft_import import (
    SOLIDCRAFT_MANIFEST_NAMES,
    SolidcraftImportOptions,
    import_solidcraft_package,
    inspect_solidcraft_package,
)
from app.models.project import Project
from app.postproc.sparams import load_sparams_json, plot_sparams
from app.simulation.script_gen import generate_run_script
from app.simulation.sweep import SweepPoint, SweepStep, finish_sweep

DEFAULT_SOLIDCRAFT_CLI = Path(r"C:\Program Files\SolidCraft\solidcraft-cli.exe")
SOLIDCRAFT_SWEEP_VERSION = 1


def default_solidcraft_cli() -> str:
    """Return the Solidcraft CLI path from env, PATH or the Windows default."""
    env = os.environ.get("SOLIDCRAFT_CLI", "").strip()
    if env:
        return env
    found = shutil.which("solidcraft-cli")
    if found:
        return found
    return str(DEFAULT_SOLIDCRAFT_CLI)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _float(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number, got {value!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite, got {value!r}")
    return number


def parse_parameter_values(text: str) -> list[float]:
    """Parse ``1,2,3`` or the inclusive range ``1:5:1``."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("empty parameter value list")
    if ":" in raw:
        parts = [part.strip() for part in raw.split(":")]
        if len(parts) != 3:
            raise ValueError(
                f"range {text!r} must be START:STOP:STEP"
            )
        start = _float(parts[0], "range start")
        stop = _float(parts[1], "range stop")
        step = _float(parts[2], "range step")
        if step == 0.0:
            raise ValueError("range step must not be 0")
        values: list[float] = []
        value = start
        # A small relative tolerance keeps 0.1:0.3:0.1 from missing 0.3.
        tolerance = max(abs(step) * 1e-9, 1e-12)
        if step > 0.0:
            while value <= stop + tolerance:
                values.append(round(value, 12))
                value += step
        else:
            while value >= stop - tolerance:
                values.append(round(value, 12))
                value += step
        if not values:
            raise ValueError(f"range {text!r} contains no values")
        return values
    values = []
    for chunk in raw.replace(";", ",").split(","):
        chunk = chunk.strip()
        if chunk:
            values.append(_float(chunk, "parameter value"))
    if not values:
        raise ValueError(f"no values in {text!r}")
    return values


def expand_parameter_grid(parameters: dict[str, Sequence[float]]) -> list[dict[str, float]]:
    """Cartesian product of named parameter values, preserving name order."""
    names = [str(name).strip() for name in parameters]
    if not names or any(not name for name in names):
        raise ValueError("at least one non-empty parameter name is required")
    columns: list[list[float]] = []
    for name in names:
        values = [_float(value, f"parameter {name}") for value in parameters[name]]
        if not values:
            raise ValueError(f"parameter {name!r} has no values")
        columns.append(values)
    return [
        {name: value for name, value in zip(names, combination)}
        for combination in itertools.product(*columns)
    ]


def _normalise_point(
    raw: Any,
    index: int,
) -> tuple[dict[str, float], str]:
    if not isinstance(raw, dict):
        raise ValueError(f"point {index} must be an object")
    label = str(raw.get("label") or "").strip()
    payload = raw.get("values") if isinstance(raw.get("values"), dict) else raw
    values: dict[str, float] = {}
    for name, value in payload.items():
        if str(name).strip() == "label":
            continue
        name_text = str(name).strip()
        if not name_text:
            raise ValueError(f"point {index} has an empty parameter name")
        values[name_text] = _float(value, f"point {index} parameter {name_text}")
    if not values:
        raise ValueError(f"point {index} has no parameter values")
    return values, label


def load_points_file(path: Path | str) -> list[tuple[dict[str, float], str]]:
    """Read sweep points from JSON or CSV.

    JSON forms::
        [{"L": 10, "W": 5}, {"L": 12, "W": 5}]
        [{"values": {"L": 10}, "label": "short"}]
        {"L": [10, 12], "W": [5]}          # Cartesian grid

    CSV: a header row with parameter names and one numeric row per point.
    """
    source = Path(path)
    if not source.is_file():
        raise ValueError(f"points file not found: {source}")
    suffix = source.suffix.lower()
    if suffix == ".json":
        data = json.loads(source.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and isinstance(data.get("points"), list):
            data = data["points"]
        if isinstance(data, dict):
            columns: dict[str, list[float]] = {}
            for name, value in data.items():
                if isinstance(value, list):
                    columns[str(name)] = [float(item) for item in value]
                else:
                    columns[str(name)] = [float(value)]
            return [
                (values, ", ".join(f"{k}={v:g}" for k, v in values.items()))
                for values in expand_parameter_grid(columns)
            ]
        if not isinstance(data, list):
            raise ValueError("points JSON must be a list or an object of lists")
        return [_normalise_point(item, index) for index, item in enumerate(data)]
    if suffix in {".csv", ".tsv"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle, delimiter=delimiter))
        if not rows:
            raise ValueError("points CSV contains no rows")
        result: list[tuple[dict[str, float], str]] = []
        for index, row in enumerate(rows):
            values: dict[str, float] = {}
            label = str(row.get("label") or "").strip()
            for name, value in row.items():
                if name is None or str(name).strip() in {"", "label"}:
                    continue
                if value is None or not str(value).strip():
                    continue
                values[str(name).strip()] = _float(
                    value, f"CSV row {index + 2} column {name}"
                )
            if not values:
                raise ValueError(f"CSV row {index + 2} has no values")
            result.append((values, label))
        return result
    raise ValueError("points file must be .json, .csv or .tsv")


def _manifest_path(package: Path | str) -> Path:
    root = Path(package)
    if root.is_file() and root.suffix.lower() == ".json":
        return root
    if root.is_dir():
        for name in SOLIDCRAFT_MANIFEST_NAMES:
            candidate = root / name
            if candidate.is_file():
                return candidate
    raise ValueError(
        f"no Solidcraft manifest found in {root}; expected one of "
        + ", ".join(SOLIDCRAFT_MANIFEST_NAMES)
    )


@dataclass
class SolidcraftSweepSpec:
    """Serializable sweep definition stored in ``sweep.json``."""

    design: str = ""
    package: str = ""
    target: str = ""
    target_kind: str = "solidcraft_parameter"
    parameters: dict[str, list[float]] = field(default_factory=dict)
    values: list[float] = field(default_factory=list)
    point_count: int = 0
    tolerance: float = 0.0005
    import_mode: str = "replace_all"
    collect_nf2ff: bool = False
    collect_fields: bool = False
    stop_on_error: bool = True
    resume: bool = False

    def target_name(self) -> str:
        return self.target or ", ".join(self.parameters)

    def summary(self) -> str:
        columns = "; ".join(
            f"{name}: {len(values)} value(s)"
            for name, values in self.parameters.items()
        )
        return (
            f"Solidcraft {columns or 'point list'} "
            f"({self.point_count} point(s))"
        )


@dataclass
class SolidcraftSweepPlan:
    """Planned points plus the source package and Solidcraft design."""

    spec: SolidcraftSweepSpec
    package: Path
    manifest_path: Path
    design: Path
    out_dir: Path
    base_manifest: dict[str, Any]
    cli: str
    points: list[SweepPoint] = field(default_factory=list)
    steps: list[SweepStep] = field(default_factory=list)
    resumed: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _resolve_design(
    base_manifest: dict[str, Any],
    package_root: Path,
    design: str | Path | None,
) -> Path:
    raw = str(design or "").strip()
    if not raw:
        source = base_manifest.get("source")
        if isinstance(source, dict):
            raw = str(source.get("design") or "").strip()
    if not raw:
        raise ValueError(
            "no Solidcraft design path; pass --design or set source.design "
            "in the package manifest"
        )
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        local = package_root / candidate
        candidate = local if local.exists() else Path.cwd() / candidate
    return candidate


def plan_solidcraft_sweep(
    package: Path | str,
    out_dir: Path | str,
    points: list[tuple[dict[str, float], str]] | list[dict[str, float]],
    *,
    design: str | Path | None = None,
    cli: str | Path | None = None,
    tolerance: float = 0.0005,
    collect_nf2ff: bool = False,
    collect_fields: bool = False,
    stop_on_error: bool = True,
    resume: bool = False,
) -> SolidcraftSweepPlan:
    """Validate the package and lay out one point folder per parameter set."""
    if not points:
        raise ValueError("a sweep needs at least one point")
    package_root = Path(package).expanduser()
    manifest_path = _manifest_path(package_root)
    if manifest_path.suffix.lower() == ".json" and package_root.is_file():
        package_root = manifest_path.parent
    try:
        base_manifest = json.loads(
            manifest_path.read_text(encoding="utf-8-sig")
        )
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"cannot read {manifest_path}: {exc}") from exc
    if not isinstance(base_manifest, dict):
        raise ValueError("Solidcraft manifest root must be an object")
    geometry = base_manifest.get("geometry")
    if not isinstance(geometry, dict) or str(geometry.get("mode") or "").lower() != "snapshot":
        raise ValueError(
            "a Solidcraft sweep needs geometry.mode='snapshot'; "
            "primitive/STL/STEP packages carry no re-exportable snapshot"
        )
    snapshot_name = str(geometry.get("snapshot") or "").strip()
    if not snapshot_name:
        raise ValueError("geometry.snapshot is empty")

    design_path = _resolve_design(base_manifest, package_root, design)
    if not design_path.is_file():
        raise ValueError(f"Solidcraft design not found: {design_path}")

    normalised: list[tuple[dict[str, float], str]] = []
    for index, item in enumerate(points):
        if isinstance(item, tuple):
            values, label = item
        else:
            values, label = _normalise_point(item, index)
        if not values:
            raise ValueError(f"point {index} has no values")
        if not label:
            label = ", ".join(f"{name}={value:g}" for name, value in values.items())
        normalised.append((values, label))

    names = list(normalised[0][0])
    for index, (values, _label) in enumerate(normalised):
        if set(values) != set(names):
            raise ValueError(
                f"point {index} uses parameters {list(values)}, expected {names}"
            )

    out_root = Path(out_dir).expanduser()
    sweep_root = out_root / "sweep"
    columns = {name: [point[0][name] for point in normalised] for name in names}
    spec = SolidcraftSweepSpec(
        design=str(design_path),
        package=str(package_root),
        target=", ".join(names),
        parameters=columns,
        values=list(columns.get(names[0], [])),
        point_count=len(normalised),
        tolerance=float(tolerance),
        collect_nf2ff=bool(collect_nf2ff),
        collect_fields=bool(collect_fields),
        stop_on_error=bool(stop_on_error),
        resume=bool(resume),
    )
    plan = SolidcraftSweepPlan(
        spec=spec,
        package=package_root,
        manifest_path=manifest_path,
        design=design_path,
        out_dir=out_root,
        base_manifest=base_manifest,
        cli=str(cli or default_solidcraft_cli()),
    )
    for index, (values, label) in enumerate(normalised):
        point_dir = sweep_root / f"point-{index:03d}"
        point = SweepPoint(
            index=index,
            values=dict(values),
            label=label,
            work_dir=point_dir,
            project_path=point_dir / "point_project.json",
        )
        plan.points.append(point)
        plan.steps.append(
            SweepStep(
                label=label,
                script_path=Path(""),
                work_dir=point_dir,
                point_index=index,
            )
        )
    if resume:
        _apply_resume(plan, out_root / "sweep.json")
    return plan


def _apply_resume(plan: SolidcraftSweepPlan, sweep_path: Path) -> None:
    if not sweep_path.is_file():
        return
    try:
        data = json.loads(sweep_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"cannot read previous sweep {sweep_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("previous sweep.json is not an object")
    previous_spec = data.get("spec")
    if not isinstance(previous_spec, dict):
        raise ValueError("previous sweep.json has no spec")
    if str(previous_spec.get("design") or "") != plan.spec.design:
        raise ValueError(
            "resume refused: the previous sweep used a different Solidcraft design"
        )
    if str(previous_spec.get("package") or "") != plan.spec.package:
        raise ValueError(
            "resume refused: the previous sweep used a different package"
        )
    raw_points = data.get("points")
    if not isinstance(raw_points, list) or len(raw_points) != len(plan.points):
        raise ValueError(
            "resume refused: the previous sweep has a different number of points"
        )
    for point, raw in zip(plan.points, raw_points):
        if not isinstance(raw, dict):
            raise ValueError("resume refused: malformed point entry")
        values = raw.get("values")
        if (
            not isinstance(values, dict)
            or set(values) != set(point.values)
            or any(
                abs(float(values[name]) - value) > 1e-9
                for name, value in point.values.items()
            )
        ):
            raise ValueError(
                "resume refused: the previous sweep used different parameter values"
            )
        if str(raw.get("status") or "") != "complete":
            point.status = "pending"
            continue
        point_dir = Path(str(raw.get("work_dir") or "")).expanduser()
        if not point_dir.is_absolute():
            point_dir = sweep_path.parent / point_dir
        rel_project = str(raw.get("project_path") or "")
        project_path = Path(rel_project)
        if not project_path.is_absolute():
            project_path = sweep_path.parent / project_path
        rel_sparams = str(raw.get("sparams") or "")
        sparams_path = Path(rel_sparams)
        if not sparams_path.is_absolute():
            sparams_path = sweep_path.parent / sparams_path
        if not (project_path.is_file() and sparams_path.is_file()):
            point.status = "pending"
            continue
        point.work_dir = point_dir
        point.project_path = project_path
        point.status = "complete"
        point.sparams = rel_sparams
        point.nf2ff = str(raw.get("nf2ff") or "")
        plan.resumed.append(point.index)


def save_sweep_plan(plan: SolidcraftSweepPlan, path: Path | str) -> Path:
    """Write a human-readable plan without starting any export or solver."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": SOLIDCRAFT_SWEEP_VERSION,
        "created": _now(),
        "spec": asdict(plan.spec),
        "design": str(plan.design),
        "package": str(plan.package),
        "points": [
            {
                "index": point.index,
                "label": point.label,
                "values": point.values,
                "status": point.status,
                "work_dir": point.work_dir.name,
            }
            for point in plan.points
        ],
        "resumed": list(plan.resumed),
    }
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return target


def _run_cli(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise RuntimeError(
            f"Solidcraft command failed ({proc.returncode}): "
            f"{' '.join(args[:4])}\n{detail[-2000:]}"
        )
    return proc


def export_solidcraft_snapshot(
    cli: str | Path,
    design: str | Path,
    out_path: str | Path,
    values: dict[str, float],
    *,
    tolerance: float = 0.0005,
) -> Path:
    """Re-export the design snapshot with ``NAME=VALUE`` overrides."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    args = [
        str(cli),
        "export-snapshot",
        str(design),
        "--out",
        str(target),
        "--relative-tolerance",
        f"{float(tolerance):g}",
    ]
    for name, value in values.items():
        args.extend(["--param", f"{name}={float(value):.12g}"])
    _run_cli(args)
    if not target.is_file():
        raise RuntimeError(f"Solidcraft did not write the snapshot: {target}")
    return target


def _write_point_manifest(
    base_manifest: dict[str, Any],
    point_dir: Path,
    values: dict[str, float],
    index: int,
) -> Path:
    manifest = copy.deepcopy(base_manifest)
    manifest["geometry"] = {"mode": "snapshot", "snapshot": "model.json"}
    parameters = manifest.get("parameters")
    parameters = dict(parameters) if isinstance(parameters, dict) else {}
    parameters.update({name: float(value) for name, value in values.items()})
    manifest["parameters"] = parameters
    source = manifest.get("source")
    source = dict(source) if isinstance(source, dict) else {}
    base_import = str(source.get("import_id") or "solidcraft-sweep")
    source["import_id"] = f"{base_import}-p{index:03d}"
    source["exported_at"] = _now()
    manifest["source"] = source
    target = point_dir / "solidcraft_openems.json"
    target.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return target


def _point_import_options(
    base_project: Project,
    override: SolidcraftImportOptions | None = None,
) -> SolidcraftImportOptions:
    if override is not None:
        options = copy.deepcopy(override)
    elif getattr(base_project, "solidcraft", None) is not None and base_project.solidcraft.source:
        options = base_project.solidcraft.import_options()
    else:
        options = SolidcraftImportOptions()
    options.import_mode = "replace_all"
    options.copy_geometry_into_project = False
    return options


def prepare_solidcraft_point(
    plan: SolidcraftSweepPlan,
    point: SweepPoint,
    *,
    base_project: Project,
    import_options: SolidcraftImportOptions | None = None,
    collect_nf2ff: bool | None = None,
    collect_fields: bool | None = None,
    freecad_cmd: str = "",
) -> Path:
    """Export, import and script one sweep point; return its run script."""
    point_dir = Path(point.work_dir)
    point_dir.mkdir(parents=True, exist_ok=True)
    export_solidcraft_snapshot(
        plan.cli,
        plan.design,
        point_dir / "model.json",
        point.values,
        tolerance=plan.spec.tolerance,
    )
    _write_point_manifest(
        plan.base_manifest, point_dir, point.values, point.index
    )
    inspection = inspect_solidcraft_package(point_dir)
    if not inspection.ok:
        raise ValueError(
            "point package is invalid: " + "; ".join(inspection.errors[:5])
        )
    options = _point_import_options(base_project, import_options)
    result = import_solidcraft_package(
        base_project,
        inspection,
        options,
        mesh_dir=point_dir / "meshes",
        freecad_cmd=freecad_cmd,
    )
    if not result.ok:
        raise ValueError(
            "point import failed: " + "; ".join(result.warnings[:5])
        )
    project = result.project
    project.name = f"{base_project.name} [{point.label}]"
    want_nf2ff = (
        plan.spec.collect_nf2ff if collect_nf2ff is None else bool(collect_nf2ff)
    )
    want_fields = (
        plan.spec.collect_fields if collect_fields is None else bool(collect_fields)
    )
    project.sim.nf2ff_enabled = want_nf2ff
    project.nf2ff.enabled = want_nf2ff
    project.sim.field_dumps_enabled = want_fields
    if not want_fields:
        project.dumps = []
    project_path = Path(point.project_path)
    project_path.parent.mkdir(parents=True, exist_ok=True)
    project.save(project_path)
    primitives = list(project.primitives or [])
    report = preflight(project, primitives)
    if not report.ok:
        messages = [
            f"{issue.code}: {issue.message}"
            for issue in list(report.errors)[:6]
        ]
        raise ValueError("preflight failed: " + "; ".join(messages))
    script = generate_run_script(
        project,
        project_path,
        point_dir,
        primitives=primitives,
    )
    point.project_path = project_path
    return script


def _point_metrics(
    sparams: dict[str, Any] | None,
    project: Project,
    *,
    target_hz: float,
) -> dict[str, float]:
    if not sparams:
        return {}
    freq = np.asarray(sparams.get("freq", []), dtype=float)
    if freq.size == 0:
        return {}
    lo = float(project.mesh.start_frequency or 0.0)
    hi = float(project.mesh.stop_frequency or 0.0)
    mask = (freq >= min(lo, hi)) & (freq <= max(lo, hi)) if hi > lo else np.ones(
        freq.shape, dtype=bool
    )
    if not mask.any():
        mask = np.ones(freq.shape, dtype=bool)
    selected_freq = freq[mask]
    target_index = int(np.argmin(np.abs(selected_freq - float(target_hz)))) if target_hz > 0.0 else 0
    metrics: dict[str, float] = {}
    for key in sorted(
        (name for name in sparams if name.startswith("S") and name[1:].isdigit()),
        key=lambda name: (int(name[1]), int(name[2])),
    ):
        values = np.asarray(sparams[key], dtype=complex)
        if values.size != freq.size:
            continue
        selected = values[mask]
        if selected.size == 0:
            continue
        db = 20.0 * np.log10(np.maximum(np.abs(selected), 1e-12))
        if not np.isfinite(db).any():
            continue
        diagonal = key[1] == key[2]
        index = int(np.nanargmin(db) if diagonal else np.nanargmax(db))
        metrics[f"{key}_{'min' if diagonal else 'max'}_db"] = float(db[index])
        metrics[f"{key}_{'min' if diagonal else 'max'}_hz"] = float(selected_freq[index])
        metrics[f"{key}_at_target_db"] = float(db[target_index])
    return metrics


def _point_dir(work_dir: Path, point: SweepPoint) -> Path:
    path = Path(point.work_dir)
    return path if path.is_absolute() else Path(work_dir) / path


def _load_point_sparams(
    work_dir: Path, point: SweepPoint
) -> dict[str, Any] | None:
    raw = str(point.sparams or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = Path(work_dir) / path
    if path.suffix.lower() != ".json" or not path.is_file():
        return None
    try:
        return load_sparams_json(path)
    except Exception:  # noqa: BLE001 - a broken result is reported, not fatal
        return None


def _write_sweep_csv(
    work_dir: Path,
    points: list[SweepPoint],
    metrics: dict[int, dict[str, float]],
    parameter_names: list[str],
) -> Path:
    all_metric_keys: list[str] = []
    for item in metrics.values():
        for key in item:
            if key not in all_metric_keys:
                all_metric_keys.append(key)
    all_metric_keys.sort()
    path = Path(work_dir) / "sweep.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            ["index", "label", "status", "error", *parameter_names, *all_metric_keys]
        )
        for point in points:
            writer.writerow(
                [
                    point.index,
                    point.label,
                    point.status,
                    point.error,
                    *[point.values.get(name, "") for name in parameter_names],
                    *[metrics.get(point.index, {}).get(key, "") for key in all_metric_keys],
                ]
            )
    return path


def _write_sweep_plot(
    work_dir: Path,
    points: list[SweepPoint],
    metrics: dict[int, dict[str, float]],
    parameter_names: list[str],
) -> Path | None:
    if not parameter_names or not metrics:
        return None
    keys = sorted(
        {key for item in metrics.values() for key in item},
    )
    diagonal = next(
        (key for key in keys if key.endswith("_min_db") and key[1] == key[2]),
        None,
    )
    off_diagonal = next(
        (key for key in keys if key.endswith("_max_db") and key[1] != key[2]),
        None,
    )
    series = [key for key in (diagonal, off_diagonal) if key]
    if not series:
        return None
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    path = Path(work_dir) / "sweep.png"
    fig, ax = plt.subplots(figsize=(8, 4.8))
    first = parameter_names[0]
    x_values = [point.values.get(first, point.index) for point in points]
    second = parameter_names[1] if len(parameter_names) > 1 else ""
    second_values = {
        point.values.get(second, 0.0) for point in points
    } if second else set()
    single_curve = not second or len(second_values) <= 1
    if single_curve:
        for key in series:
            y_values = [metrics.get(point.index, {}).get(key) for point in points]
            ax.plot(
                x_values,
                [np.nan if value is None else value for value in y_values],
                marker="o",
                label=key.replace("_db", "").replace("_", " "),
            )
        ax.set_xlabel(first)
    else:
        colors = [point.values.get(second, 0.0) for point in points]
        key = series[0]
        y_values = [
            np.nan if metrics.get(point.index, {}).get(key) is None
            else metrics[point.index][key]
            for point in points
        ]
        scatter = ax.scatter(x_values, y_values, c=colors, cmap="viridis")
        fig.colorbar(scatter, ax=ax, label=second)
        ax.set_xlabel(first)
    ax.set_ylabel("S-parameter [dB]")
    ax.set_title("Solidcraft parameter sweep")
    ax.grid(True, alpha=0.3)
    if single_curve and series:
        ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def _write_point_plots(
    work_dir: Path,
    points: list[SweepPoint],
    manifest: dict[str, Any],
) -> list[str]:
    written: list[str] = []
    plot_dir = Path(work_dir) / "plots"
    for point in points:
        sparams = _load_point_sparams(Path(work_dir), point)
        if not sparams:
            continue
        try:
            target = plot_dir / f"point-{point.index:03d}.png"
            plot_sparams(sparams, target)
            written.append(target.relative_to(work_dir).as_posix())
        except Exception as exc:  # noqa: BLE001 - plotting must not hide results
            manifest.setdefault("warnings", []).append(
                f"point {point.index}: plot failed: {exc}"
            )
    return written


def _copy_touchstones(
    work_dir: Path,
    points: list[SweepPoint],
    manifest: dict[str, Any],
) -> list[str]:
    copied: list[str] = []
    target_dir = Path(work_dir) / "touchstone"
    for point in points:
        sources: list[Path] = []
        raw = str(point.sparams or "").strip()
        if raw:
            path = Path(raw)
            if not path.is_absolute():
                path = Path(work_dir) / path
            if path.suffix.lower().startswith(".s"):
                sources.append(path)
        folder = _point_dir(Path(work_dir), point) / "sparams"
        if folder.is_dir():
            sources.extend(sorted(folder.glob("*.s*p")))
        seen: set[Path] = set()
        for source in sources:
            if source in seen or not source.is_file():
                continue
            seen.add(source)
            target_dir.mkdir(parents=True, exist_ok=True)
            target = target_dir / f"point-{point.index:03d}{source.suffix.lower()}"
            shutil.copy2(source, target)
            copied.append(target.relative_to(work_dir).as_posix())
            break
    return copied


def _write_sweep_report(
    work_dir: Path,
    spec: SolidcraftSweepSpec,
    points: list[SweepPoint],
    metrics: dict[int, dict[str, float]],
) -> Path:
    lines = [
        "SOLIDCRAFT PARAMETER SWEEP",
        "=" * 48,
        f"Design:  {spec.design}",
        f"Package: {spec.package}",
        f"Points:  {len(points)}",
        "",
    ]
    names = list(spec.parameters)
    header = "  ".join(f"{name:>10}" for name in names)
    lines.append(f"#    {header}  status    result")
    for point in points:
        values = "  ".join(
            f"{point.values.get(name, 0.0):>10.4g}" for name in names
        )
        metric = ""
        for key, value in metrics.get(point.index, {}).items():
            if key.endswith("_min_db") or key.endswith("_max_db"):
                metric = f"{key} {value:.2f} dB"
                break
        suffix = f"  {point.error}" if point.error else ""
        lines.append(
            f"{point.index + 1:<4} {values}  {point.status:<9} {metric}{suffix}"
        )
    path = Path(work_dir) / "sweep_report.txt"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def finish_solidcraft_sweep(
    work_dir: Path | str,
    points: list[SweepPoint],
    spec: SolidcraftSweepSpec,
    base_project: Project,
) -> dict[str, Any]:
    """Collect a finished run: ``sweep.json``, CSV, plots, summary and report."""
    work_dir = Path(work_dir)
    result = finish_sweep(work_dir, points, spec)
    parameter_names = list(spec.parameters)
    metrics: dict[int, dict[str, float]] = {}
    for point in points:
        project = base_project
        project_path = Path(point.project_path)
        if not project_path.is_absolute():
            project_path = work_dir / project_path
        if project_path.is_file():
            try:
                project = Project.load(project_path)
            except Exception:  # noqa: BLE001 - keep the base settings
                pass
        sparams = _load_point_sparams(work_dir, point)
        metrics[point.index] = _point_metrics(
            sparams,
            project,
            target_hz=float(project.mesh.target_frequency or 0.0),
        )
    summary: dict[str, Any] = {
        "version": SOLIDCRAFT_SWEEP_VERSION,
        "created": _now(),
        "spec": asdict(spec),
        "points": [],
    }
    csv_path = _write_sweep_csv(work_dir, points, metrics, parameter_names)
    plot_path = _write_sweep_plot(work_dir, points, metrics, parameter_names)
    point_plots = _write_point_plots(work_dir, points, summary)
    touchstones = _copy_touchstones(work_dir, points, summary)
    report_path = _write_sweep_report(work_dir, spec, points, metrics)
    for point in points:
        summary["points"].append(
            {
                "index": point.index,
                "label": point.label,
                "values": dict(point.values),
                "status": point.status,
                "error": point.error,
                "sparams": point.sparams,
                "nf2ff": point.nf2ff,
                "metrics": metrics.get(point.index, {}),
            }
        )
    summary["artifacts"] = {
        "sweep": "sweep.json",
        "csv": csv_path.name,
        "plot": plot_path.name if plot_path else "",
        "report": report_path.name,
        "point_plots": point_plots,
        "touchstone": touchstones,
    }
    summary_path = work_dir / "sweep_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    result.update(
        {
            "csv": csv_path,
            "plot": plot_path,
            "summary_json": summary_path,
            "report": report_path,
            "metrics": metrics,
            "warnings": summary.get("warnings", []),
        }
    )
    return result


def run_solidcraft_sweep(
    plan: SolidcraftSweepPlan,
    base_project: Project,
    settings: Any,
    *,
    runner_factory: Callable[..., Any] | None = None,
    import_options: SolidcraftImportOptions | None = None,
    freecad_cmd: str = "",
    log_cb: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run every pending point synchronously (CLI/tests); returns the summary."""
    from app.simulation.runner import SimulationRunner

    factory = runner_factory or SimulationRunner
    for point in plan.points:
        if point.status == "complete":
            continue
        point.status = "preparing"
        try:
            script = prepare_solidcraft_point(
                plan,
                point,
                base_project=base_project,
                import_options=import_options,
                freecad_cmd=freecad_cmd,
            )
        except Exception as exc:  # noqa: BLE001 - one point must not kill the run
            point.status = "failed"
            point.error = f"prepare: {exc}"
            if plan.spec.stop_on_error:
                break
            continue
        point.status = "running"
        try:
            runner = factory(settings)
            runner.start(script, log_cb=log_cb)
            code = runner.wait()
        except Exception as exc:  # noqa: BLE001
            point.status = "failed"
            point.error = f"run: {exc}"
            if plan.spec.stop_on_error:
                break
            continue
        if code not in (0, None):
            point.status = "failed"
            point.error = f"exit code {code}"
            if plan.spec.stop_on_error:
                break
        else:
            point.status = "complete"
    return finish_solidcraft_sweep(
        plan.out_dir,
        plan.points,
        plan.spec,
        base_project,
    )
