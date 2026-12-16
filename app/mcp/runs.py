"""Run discovery, report rebuilding and result summaries for MCP."""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from app.mcp.serialization import jsonable
from app.models.project import Project
from app.postproc.nf2ff import load_nf2ff_json
from app.postproc.sparams import load_sparams_json
from app.simulation.report import RunReport, build_report, render
from app.storage.run_store import ProjectStore, find_sparams_in_run

_EXIT_CODE = re.compile(r"\[exit code (-?\d+)\]")


def project_work_dir(project_path: Path | str) -> Path:
    """Data folder next to a project JSON (``<base>/<stem>/``)."""
    path = Path(project_path)
    stem = path.name
    for suffix in (".fcsim.json", ".json"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
            break
    base = path.parent
    if base.name == stem:
        return base
    return base / stem


def load_run_project(project: Project, run_dir: Path | str) -> Project:
    """Project snapshot stored with a run, falling back to the live project."""
    snapshot = Path(run_dir) / "project_copy.json"
    if snapshot.is_file():
        try:
            return Project.load(snapshot)
        except Exception:  # noqa: BLE001 - a damaged snapshot must not hide results
            pass
    return project


def find_sparams_json(run_dir: Path | str) -> Path | None:
    run_dir = Path(run_dir)
    for folder in (run_dir / "sparams", run_dir):
        candidate = folder / "sparams.json"
        if candidate.is_file():
            return candidate
    return None


_TOUCHSTONE_UNITS = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}
_TOUCHSTONE_FORMATS = {"ri", "ma", "db"}


def _touchstone_number(text: str) -> float:
    """Parse Touchstone numbers, including Fortran-style ``D`` exponents."""
    return float(str(text).replace("D", "E").replace("d", "e"))


def load_touchstone_sparams(path: Path | str) -> dict[str, np.ndarray]:
    """Parse a Touchstone ``.sNp`` file into the ``sparams.json`` dictionary form.

    The MCP environment deliberately does not require scikit-rf.  This reader
    covers the Touchstone 1.0 features written by VisualopenEMS and common
    simulators: Hz/kHz/MHz/GHz, S-parameters, RI/MA/DB, R z0 and comments.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    match = re.fullmatch(r"\.s(\d+)p", suffix)
    ports = int(match.group(1)) if match else 0
    unit = 1e9  # Touchstone default: GHz
    value_format = "ma"
    parameter = "s"
    data_lines: list[str] = []

    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("!"):
            continue
        if line.startswith("["):
            head = line[1:].split("]", 1)[0].strip().casefold()
            if head == "number of ports":
                try:
                    ports = int(line.split("]", 1)[1].strip())
                except (IndexError, ValueError):
                    pass
            continue
        if line.startswith("#"):
            parts = line[1:].strip().split()
            index = 0
            if parts and parts[0].casefold() in _TOUCHSTONE_UNITS:
                unit = _TOUCHSTONE_UNITS[parts[0].casefold()]
                index = 1
            if index < len(parts) and parts[index].casefold() in {
                "s", "y", "z", "g", "h"
            }:
                parameter = parts[index].casefold()
                index += 1
            if index < len(parts) and parts[index].casefold() in _TOUCHSTONE_FORMATS:
                value_format = parts[index].casefold()
            continue
        text = line.split("!", 1)[0].strip()
        if text:
            data_lines.append(text)

    if parameter != "s":
        raise ValueError(
            f"Unsupported Touchstone parameter '{parameter}' (only S)."
        )
    tokens = [token for line in data_lines for token in line.split()]
    if not tokens:
        raise ValueError("Touchstone file contains no data.")
    if ports <= 0:
        first = data_lines[0].split()
        pairs = (len(first) - 1) // 2
        guess = int(round(math.sqrt(max(0, pairs))))
        if guess <= 0 or guess * guess != pairs:
            raise ValueError("Cannot determine the Touchstone port count.")
        ports = guess
    if ports > 64:
        raise ValueError(f"Touchstone port count is implausible: {ports}")

    record = 1 + 2 * ports * ports
    if len(tokens) % record:
        raise ValueError(
            "Touchstone data is truncated or does not match the port count."
        )
    points = len(tokens) // record
    freq = np.empty(points, dtype=float)
    values = np.zeros((points, ports, ports), dtype=complex)
    for point in range(points):
        chunk = tokens[point * record : (point + 1) * record]
        try:
            freq[point] = _touchstone_number(chunk[0]) * unit
        except ValueError as exc:
            raise ValueError(
                f"Invalid Touchstone frequency in record {point + 1}."
            ) from exc
        for column in range(ports):
            for row in range(ports):
                offset = 1 + 2 * (column * ports + row)
                try:
                    first = _touchstone_number(chunk[offset])
                    second = _touchstone_number(chunk[offset + 1])
                except (IndexError, ValueError) as exc:
                    raise ValueError(
                        f"Invalid Touchstone value in record {point + 1}."
                    ) from exc
                if value_format == "ri":
                    value = complex(first, second)
                elif value_format == "db":
                    value = 10.0 ** (first / 20.0) * np.exp(
                        1j * np.deg2rad(second)
                    )
                else:
                    value = first * np.exp(1j * np.deg2rad(second))
                values[point, row, column] = value

    order = np.argsort(freq, kind="stable")
    freq = freq[order]
    values = values[order]
    out: dict[str, np.ndarray] = {"freq": freq}
    for column in range(ports):
        for row in range(ports):
            out[f"S{row + 1}{column + 1}"] = values[:, row, column]
    return out


def load_sparams_for_run(
    run_dir: Path | str,
) -> tuple[dict | None, str, str, str]:
    """Return ``(sparams, path, format, parse_error)``; JSON is preferred."""
    run_dir = Path(run_dir)
    json_path = find_sparams_json(run_dir)
    if json_path is not None:
        try:
            return load_sparams_json(json_path), str(json_path), "json", ""
        except Exception as exc:  # noqa: BLE001 - fall back to Touchstone
            json_error = f"{type(exc).__name__}: {exc}"
    else:
        json_error = ""
    touchstone = find_sparams_in_run(run_dir)
    if touchstone is not None:
        suffix = touchstone.suffix.lower()
        fmt = "touchstone" if suffix.startswith(".s") else suffix.lstrip(".")
        try:
            return (
                load_touchstone_sparams(touchstone),
                str(touchstone),
                fmt,
                "",
            )
        except Exception as exc:  # noqa: BLE001 - report the parse failure
            error = f"{type(exc).__name__}: {exc}"
            if json_error:
                error = f"{json_error}; {error}"
            return None, str(touchstone), fmt, error
    return None, "", "", json_error


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _exit_code_from_log(text: str) -> int | None:
    matches = _EXIT_CODE.findall(text)
    if not matches:
        return None
    try:
        return int(matches[-1])
    except ValueError:
        return None


def _results_found(run_dir: Path, sparams_path: str) -> bool:
    if sparams_path:
        return True
    for pattern in ("*.h5", "*.hdf5"):
        if any(run_dir.glob(pattern)):
            return True
    return (run_dir / "fields").is_dir() or (run_dir / "nf2ff").is_dir()


def load_report_for_run(
    project: Project,
    run_dir: Path | str,
) -> tuple[RunReport, str, int | None, Project]:
    """Rebuild the run report from the stored log and S-parameters."""
    run_dir = Path(run_dir)
    run_project = load_run_project(project, run_dir)
    log_path = run_dir / "sim_log.txt"
    if not log_path.is_file():
        log_path = run_dir / "run.log"
    log_text = _read_text(log_path)
    exit_code = _exit_code_from_log(log_text)
    sparams, sparams_path, _fmt, _parse_error = load_sparams_for_run(run_dir)

    report_json = run_dir / "report.json"
    if exit_code is None and report_json.is_file():
        try:
            payload = json.loads(report_json.read_text(encoding="utf-8"))
            raw = payload.get("exit_code")
            exit_code = int(raw) if raw is not None else None
        except Exception:  # noqa: BLE001 - report.json is optional
            pass

    report = build_report(
        log_text=log_text,
        exit_code=exit_code,
        sparams=sparams,
        sparams_path=sparams_path,
        log_path=str(log_path) if log_path.is_file() else "",
        band_hz=(
            run_project.mesh.start_frequency,
            run_project.mesh.stop_frequency,
        ),
        target_hz=run_project.mesh.target_frequency,
        end_criteria=run_project.sim.end_criteria,
        timing=None,
        results_found=_results_found(run_dir, sparams_path),
    )
    return report, render(report), exit_code, run_project


def _db(values: np.ndarray) -> np.ndarray:
    magnitude = np.abs(values)
    magnitude = np.where(np.isfinite(magnitude), magnitude, 0.0)
    return 20.0 * np.log10(np.maximum(magnitude, 1e-12))


def summarize_sparams(
    sparams: dict[str, Any] | None,
    project: Project,
    *,
    band_hz: tuple[float, float] | None = None,
    include_series: bool = False,
) -> dict[str, Any]:
    if not sparams:
        return {
            "available": False,
            "points": 0,
            "ports": [str(port.name) for port in project.ports],
            "summary": [],
            "transmission": [],
        }

    freq = np.asarray(sparams.get("freq", []), dtype=float)
    if band_hz is None:
        band_hz = (project.mesh.start_frequency, project.mesh.stop_frequency)
    lo, hi = sorted((float(band_hz[0]), float(band_hz[1])))
    mask = (freq >= lo) & (freq <= hi)
    if not mask.any():
        mask = np.ones(freq.shape, dtype=bool)

    port_names = [str(port.name) for port in project.ports]
    matrix_keys = [key for key in sparams if re.fullmatch(r"S\d+\d+", key)]
    max_index = 0
    for key in matrix_keys:
        try:
            max_index = max(max_index, int(key[1]), int(key[2]))
        except ValueError:
            continue
    count = max(len(port_names), max_index)
    if count == 0:
        return {
            "available": True,
            "points": int(freq.size),
            "ports": [],
            "summary": [],
            "transmission": [],
        }

    def port_name(index: int) -> str:
        return port_names[index - 1] if 0 < index <= len(port_names) else f"P{index}"

    summary: list[dict[str, Any]] = []
    transmission: list[dict[str, Any]] = []
    for i in range(1, count + 1):
        key = f"S{i}{i}"
        if key not in sparams:
            continue
        values = np.asarray(sparams[key], dtype=complex)
        if values.size != freq.size:
            continue
        selected = values[mask]
        if not selected.size:
            continue
        db = _db(selected)
        index = int(np.nanargmin(db))
        magnitude = np.abs(selected)
        with np.errstate(divide="ignore", invalid="ignore"):
            vswr = (1.0 + magnitude) / (1.0 - magnitude)
        vswr = vswr[np.isfinite(vswr) & (vswr > 0)]
        summary.append(
            {
                "port": port_name(i),
                "s_min_db": float(db[index]),
                "s_min_hz": float(freq[mask][index]),
                "vswr_max": float(np.nanmax(vswr)) if vswr.size else None,
            }
        )

    for i in range(1, count + 1):
        for j in range(1, count + 1):
            if i == j:
                continue
            key = f"S{i}{j}"
            if key not in sparams:
                continue
            values = np.asarray(sparams[key], dtype=complex)
            if values.size != freq.size:
                continue
            selected = values[mask]
            if not selected.size:
                continue
            db = _db(selected)
            index = int(np.nanargmax(db))
            transmission.append(
                {
                    "from": port_name(j),
                    "to": port_name(i),
                    "s_max_db": float(db[index]),
                    "s_max_hz": float(freq[mask][index]),
                }
            )

    data: dict[str, Any] = {
        "available": True,
        "points": int(freq.size),
        "ports": [port_name(i) for i in range(1, count + 1)],
        "band_hz": [lo, hi],
        "summary": summary,
        "transmission": transmission,
    }
    if include_series:
        step = max(1, int(math.ceil(freq.size / 2001)))
        series: dict[str, Any] = {
            "freq_hz": [float(value) for value in freq[::step]],
        }
        for i in range(1, count + 1):
            key = f"S{i}{i}"
            if key not in sparams:
                continue
            values = np.asarray(sparams[key], dtype=complex)
            if values.size == freq.size:
                series[key] = [float(value) for value in _db(values)[::step]]
        data["series"] = series
    return data


def summarize_nf2ff(run_dir: Path | str) -> dict[str, Any] | None:
    path = Path(run_dir) / "nf2ff" / "nf2ff.json"
    if not path.is_file():
        return None
    try:
        data = load_nf2ff_json(path)
    except Exception as exc:  # noqa: BLE001 - a broken file is a warning
        return {"available": False, "path": str(path), "error": str(exc)}

    frequencies = np.asarray(data.get("frequencies", []), dtype=float).ravel()
    theta = np.asarray(data.get("theta_deg", []), dtype=float).ravel()
    phi = np.asarray(data.get("phi_deg", []), dtype=float).ravel()
    gain = np.asarray(data.get("gain_dBi", []), dtype=float)
    dmax = np.asarray(data.get("Dmax_dBi", []), dtype=float).ravel()
    efficiency = np.asarray(data.get("efficiency", []), dtype=float).ravel()

    items: list[dict[str, Any]] = []
    for index, frequency in enumerate(frequencies):
        if gain.ndim == 3:
            plane = gain[index]
        elif gain.ndim == 2:
            plane = gain
        else:
            continue
        if plane.size == 0 or not np.isfinite(plane).any():
            continue
        flat = int(np.nanargmax(plane))
        theta_index, phi_index = np.unravel_index(flat, plane.shape)
        item = {
            "frequency_hz": float(frequency),
            "gain_max_dbi": float(plane[theta_index, phi_index]),
            "theta_deg": float(theta[theta_index]) if theta_index < theta.size else None,
            "phi_deg": float(phi[phi_index]) if phi_index < phi.size else None,
        }
        if index < dmax.size and np.isfinite(dmax[index]):
            item["dmax_dbi"] = float(dmax[index])
        if index < efficiency.size and np.isfinite(efficiency[index]):
            item["efficiency"] = float(efficiency[index])
        items.append(item)

    beam = max(items, key=lambda item: item["gain_max_dbi"]) if items else None
    return {
        "available": True,
        "path": str(path),
        "frequencies_hz": [float(value) for value in frequencies],
        "items": items,
        "gain_max_dbi": beam["gain_max_dbi"] if beam else None,
        "beam": beam,
        "efficiency_max": max(
            (item["efficiency"] for item in items if "efficiency" in item),
            default=None,
        ),
    }


def artifacts_for_run(run_dir: Path | str) -> list[str]:
    run_dir = Path(run_dir)
    names = {
        "csx.xml",
        "sim_log.txt",
        "run.log",
        "report.json",
        "report.txt",
        "project_copy.json",
    }
    found: set[str] = set()
    for name in names:
        if (run_dir / name).is_file():
            found.add(name)
    for folder in ("sparams", "nf2ff"):
        directory = run_dir / folder
        if directory.is_dir():
            for path in directory.iterdir():
                if path.is_file():
                    found.add(path.relative_to(run_dir).as_posix())
    return sorted(found)


def summarize_sweep(
    project: Project,
    run_dir: Path | str,
    *,
    include_nf2ff: bool = True,
    include_series: bool = False,
    band_hz: tuple[float, float] | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    sweep_path = run_dir / "sweep.json"
    payload = json.loads(sweep_path.read_text(encoding="utf-8"))
    raw_points = payload.get("points") or []
    point_data: list[dict[str, Any]] = []
    artifacts = {"sweep.json"}

    extra_summary: dict[str, Any] = {}
    extra_points: dict[int, dict[str, Any]] = {}
    summary_path = run_dir / "sweep_summary.json"
    if summary_path.is_file():
        try:
            loaded = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                extra_summary = loaded
                for item in loaded.get("points") or []:
                    if isinstance(item, dict) and "index" in item:
                        extra_points[int(item["index"])] = item
                artifacts.add("sweep_summary.json")
        except Exception:  # noqa: BLE001 - the summary is optional
            extra_summary = {}
            extra_points = {}
    raw_artifacts = extra_summary.get("artifacts")
    if isinstance(raw_artifacts, dict):
        candidates: list[str] = []
        for key in ("csv", "plot", "report"):
            value = str(raw_artifacts.get(key) or "").strip()
            if value:
                candidates.append(value)
        for key in ("point_plots", "touchstone"):
            values = raw_artifacts.get(key)
            if isinstance(values, list):
                candidates.extend(str(value) for value in values)
        for value in candidates:
            candidate = run_dir / value
            if candidate.is_file() and _within(run_dir, candidate):
                artifacts.add(candidate.relative_to(run_dir).as_posix())

    for point in raw_points:
        if not isinstance(point, dict):
            continue
        rel_work = str(point.get("work_dir") or "")
        point_dir = run_dir / rel_work
        if not _within(run_dir, point_dir):
            point_dir = run_dir
        point_project = project
        rel_project = str(point.get("project_path") or "")
        if rel_project:
            candidate = run_dir / rel_project
            if candidate.is_file() and _within(run_dir, candidate):
                try:
                    point_project = Project.load(candidate)
                except Exception:  # noqa: BLE001
                    point_project = project

        sparams = None
        sparams_path = ""
        sparams_error = ""
        rel_sparams = str(point.get("sparams") or "")
        if rel_sparams:
            candidate = run_dir / rel_sparams
            if candidate.is_file() and _within(run_dir, candidate):
                sparams_path = str(candidate)
                artifacts.add(candidate.relative_to(run_dir).as_posix())
                try:
                    if candidate.suffix.lower() == ".json":
                        sparams = load_sparams_json(candidate)
                    else:
                        sparams = load_touchstone_sparams(candidate)
                except Exception as exc:  # noqa: BLE001
                    sparams = None
                    sparams_error = f"{type(exc).__name__}: {exc}"

        sp_summary = summarize_sparams(
            sparams,
            point_project,
            band_hz=band_hz
            or (
                point_project.mesh.start_frequency,
                point_project.mesh.stop_frequency,
            ),
            include_series=include_series,
        )
        sp_summary["path"] = sparams_path
        sp_summary["format"] = (
            "json"
            if sparams_path.lower().endswith(".json")
            else ("touchstone" if sparams_path else "")
        )
        if sparams_error:
            sp_summary["error"] = sparams_error

        nf2ff = summarize_nf2ff(point_dir) if include_nf2ff else None
        rel_nf2ff = str(point.get("nf2ff") or "")
        if rel_nf2ff:
            candidate = run_dir / rel_nf2ff
            if candidate.is_file() and _within(run_dir, candidate):
                artifacts.add(candidate.relative_to(run_dir).as_posix())

        point_index = int(point.get("index", len(point_data)))
        extra = extra_points.get(point_index) or {}
        metrics = extra.get("metrics")
        point_data.append(
            {
                "index": point_index,
                "label": str(point.get("label") or ""),
                "values": dict(point.get("values") or {}),
                "status": str(point.get("status") or "unknown"),
                "error": str(point.get("error") or ""),
                "sparams": sp_summary,
                "nf2ff": nf2ff,
                "metrics": dict(metrics) if isinstance(metrics, dict) else {},
            }
        )

    statuses = [item["status"] for item in point_data]
    if statuses and all(status == "complete" for status in statuses):
        verdict, trust, headline = "ok", "reliable", "Sweep complete"
    elif any(status in ("complete", "partial") for status in statuses):
        verdict, trust, headline = (
            "warning",
            "use with care",
            "Sweep partially complete",
        )
    else:
        verdict, trust, headline = "error", "unusable", "Sweep failed"

    lines = [
        "SWEEP SUMMARY",
        "=" * 40,
        f"Status: {payload.get('status') or verdict}",
        f"Points: {len(point_data)}",
    ]
    for item in point_data:
        line = f"  {item['label'] or item['index']}: {item['status']}"
        if item["error"]:
            line += f" ({item['error']})"
        lines.append(line)
    text = "\n".join(lines) + "\n"
    return {
        "run_id": run_dir.name,
        "verdict": verdict,
        "headline": headline,
        "trust": trust,
        "sweep": {
            "path": str(sweep_path),
            "status": str(payload.get("status") or ""),
            "spec": payload.get("spec"),
            "points": point_data,
        },
        "artifacts": sorted(artifacts),
        "report_text": text,
    }


def summarize_run(
    project: Project,
    run_dir: Path | str,
    *,
    include_nf2ff: bool = True,
    include_series: bool = False,
    band_hz: tuple[float, float] | None = None,
) -> dict[str, Any]:
    run_dir = Path(run_dir)
    if (run_dir / "sweep.json").is_file():
        return summarize_sweep(
            project,
            run_dir,
            include_nf2ff=include_nf2ff,
            include_series=include_series,
            band_hz=band_hz,
        )
    report, report_text, exit_code, run_project = load_report_for_run(project, run_dir)
    sparams, sparams_path, sparams_format, sparams_error = load_sparams_for_run(
        run_dir
    )
    data: dict[str, Any] = {
        "run_id": run_dir.name,
        "verdict": report.verdict,
        "headline": report.headline,
        "trust": report.trust,
        "converged": report.converged,
        "exit_code": exit_code,
        "facts": jsonable(asdict(report.facts)),
        "balance": jsonable(asdict(report.balance)) if report.balance else None,
        "match": jsonable(asdict(report.match)) if report.match else None,
        "sparams": summarize_sparams(
            sparams,
            run_project,
            band_hz=band_hz
            or (
                run_project.mesh.start_frequency,
                run_project.mesh.stop_frequency,
            ),
            include_series=include_series,
        ),
        "artifacts": artifacts_for_run(run_dir),
        "report_text": report_text,
    }
    data["sparams"]["path"] = sparams_path
    data["sparams"]["format"] = sparams_format
    if sparams_error:
        data["sparams"]["error"] = sparams_error
    if include_nf2ff:
        nf2ff = summarize_nf2ff(run_dir)
        if nf2ff is not None:
            nf2ff["enabled"] = bool(run_project.nf2ff.enabled)
        data["nf2ff"] = nf2ff
    return data


def _within(root: Path, path: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (OSError, ValueError):
        return False


def resolve_run_dir(
    project: Project,
    work_dir: Path | str,
    run_id: str | None = None,
) -> Path | None:
    work_dir = Path(work_dir)
    store = ProjectStore(work_dir)
    if run_id:
        text = str(run_id).strip()
        if not text or text in {".", ".."} or any(ch in text for ch in "/\\:"):
            return None
        candidate = store.runs_root / text
        return candidate if candidate.is_dir() and _within(work_dir, candidate) else None
    active = store.active_run_dir(project.results)
    if active is not None and _within(work_dir, active):
        return active
    for run in store.list_runs():
        if _within(work_dir, run):
            return run
    if (
        (work_dir / "sparams").is_dir()
        or (work_dir / "simulation").is_dir()
        or (work_dir / "sim_log.txt").is_file()
    ):
        return work_dir
    return None


def result_record(
    work_dir: Path | str,
    run_dir: Path | str,
    *,
    status: str = "complete",
) -> dict[str, Any]:
    work_dir = Path(work_dir)
    run_dir = Path(run_dir)
    record: dict[str, Any] = {
        "active_run": str(run_dir),
        "run_id": run_dir.name,
        "status": str(status or "complete"),
        "project_dir": str(work_dir),
        "sim_dir": str(run_dir),
        "time": datetime.now().isoformat(timespec="seconds"),
    }
    csx = run_dir / "csx.xml"
    if csx.is_file():
        record["csx_xml"] = str(csx)
    sparams = find_sparams_in_run(run_dir)
    if sparams is not None:
        record["sparams"] = str(sparams)
    nf2ff = run_dir / "nf2ff" / "nf2ff.json"
    if nf2ff.is_file():
        record["nf2ff"] = str(nf2ff)
    sweep = run_dir / "sweep.json"
    if sweep.is_file():
        record["sweep"] = str(sweep)
    return record


def serialize_diagnosis(diagnosis, *, include_fixes: bool = True) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    for issue in diagnosis.issues:
        fixes: list[dict[str, Any]] = []
        if include_fixes:
            for fix in issue.fixes:
                changes = [
                    {
                        "path": change.path,
                        "label": change.label,
                        "old": jsonable(change.old),
                        "new": jsonable(change.new),
                        "risk": change.risk,
                    }
                    for change in fix.changes
                ]
                fixes.append(
                    {
                        "id": fix.id,
                        "title": fix.title,
                        "description": fix.description,
                        "changes": changes,
                        "patch_operations": [
                            {
                                "op": "set",
                                "path": change.path,
                                "value": jsonable(change.new),
                            }
                            for change in fix.changes
                        ],
                        "requires_rebuild": fix.requires_rebuild,
                        "requires_rerun": fix.requires_rerun,
                        "note": fix.note,
                    }
                )
        issues.append(
            {
                "code": issue.code,
                "severity": issue.severity,
                "title": issue.title,
                "detail": issue.detail,
                "evidence": list(issue.evidence),
                "fixes": fixes,
            }
        )
    return {
        "verdict": diagnosis.verdict,
        "headline": diagnosis.headline,
        "issues": issues,
        "checked": list(diagnosis.checked),
        "context_note": diagnosis.context_note,
        "text": diagnosis.to_text(),
    }
