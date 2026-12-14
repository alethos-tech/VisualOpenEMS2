"""Result summary and diagnosis tests for the MCP server."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.mcp.runs import project_work_dir
from app.mcp.service import McpService
from app.mcp.session import SessionManager
from app.models.project import Project

LOG = "\n".join(
    [
        "Max. number of timesteps: 1000",
        "[@ 1s] Timestep: 1000 || Speed: 1.0 MC/s (1.0e-06 s/TS)",
        "Energy: ~1e-09 (-90.0dB)",
        "End criteria reached.",
        "[exit code 0]",
    ]
)

SPARAMS = {
    "freq": [2.4e9, 2.45e9, 2.5e9],
    "S11": {"real": [0.1, 0.05, 0.1], "imag": [0.0, 0.0, 0.0]},
    "S21": {"real": [0.9, 0.95, 0.9], "imag": [0.0, 0.0, 0.0]},
    "S22": {"real": [0.2, 0.1, 0.2], "imag": [0.0, 0.0, 0.0]},
    "S12": {"real": [0.9, 0.95, 0.9], "imag": [0.0, 0.0, 0.0]},
}

NF2FF = {
    "frequencies": [2.45e9],
    "theta_deg": [0.0, 90.0],
    "phi_deg": [0.0, 90.0],
    "gain_dBi": [[[1.0, 2.0], [3.0, 4.0]]],
    "Dmax_dBi": [4.0],
    "efficiency": [0.9],
}

TOUCHSTONE = """# Hz S RI R 50
2.4e9 0.1 0 0.9 0 0.9 0 0.2 0
2.45e9 0.05 0 0.95 0 0.95 0 0.1 0
2.5e9 0.1 0 0.9 0 0.9 0 0.2 0
"""


@pytest.fixture()
def service(tmp_path: Path) -> McpService:
    return McpService(SessionManager([tmp_path]))


def _make_run(service: McpService, tmp_path: Path) -> tuple[Path, Path]:
    created = service.project_create(project_dir=str(tmp_path / "proj"))
    assert created["ok"], created
    project_path = Path(created["data"]["project_path"])
    project = Project.load(project_path)
    work_dir = project_work_dir(project_path)
    run_dir = work_dir / "runs" / "run-test"
    run_dir.mkdir(parents=True)
    project.save(run_dir / "project_copy.json")
    (run_dir / "sim_log.txt").write_text(LOG + "\n", encoding="utf-8")
    (run_dir / "sparams").mkdir()
    (run_dir / "sparams" / "sparams.json").write_text(
        json.dumps(SPARAMS), encoding="utf-8"
    )
    (run_dir / "nf2ff").mkdir()
    (run_dir / "nf2ff" / "nf2ff.json").write_text(
        json.dumps(NF2FF), encoding="utf-8"
    )
    return project_path, run_dir


def test_touchstone_only_run_is_summarised(
    service: McpService, tmp_path: Path
) -> None:
    project_path, run_dir = _make_run(service, tmp_path)
    (run_dir / "sparams" / "sparams.json").unlink()
    touchstone = run_dir / "sparams" / "sparams.s2p"
    touchstone.write_text(TOUCHSTONE, encoding="utf-8")

    result = service.results_summary(run_id="run-test", include_nf2ff=False)
    assert result["ok"], result
    sparams = result["data"]["sparams"]
    assert sparams["available"] is True
    assert sparams["format"] == "touchstone"
    assert sparams["path"].endswith(".s2p")
    assert sparams["points"] == 3
    assert len(sparams["summary"]) == 2
    assert [item["port"] for item in sparams["summary"]] == ["P1", "P2"]
    assert sparams["summary"][0]["s_min_db"] < -25.0
    assert sparams["transmission"][0]["s_max_db"] > -1.0

    export = service.results_export(run_id="run-test", format="json")
    assert export["ok"], export
    assert Path(export["data"]["files"][0]).is_file()

    from app.mcp.runs import load_touchstone_sparams

    touch_export = service.results_export(run_id="run-test", format="touchstone")
    assert touch_export["ok"], touch_export
    parsed = load_touchstone_sparams(touch_export["data"]["files"][0])
    assert abs(parsed["S11"][1] - 0.05) < 1e-8
    assert abs(parsed["S21"][1] - 0.95) < 1e-8


def test_touchstone_ma_parser(tmp_path: Path) -> None:
    from app.mcp.runs import load_touchstone_sparams

    path = tmp_path / "one.s1p"
    path.write_text(
        "# Hz S MA R 50\n1e9 0.5 90\n2e9 1.0 0\n", encoding="utf-8"
    )
    data = load_touchstone_sparams(path)
    assert data["freq"].tolist() == [1e9, 2e9]
    assert abs(data["S11"][0] - 0.5j) < 1e-9
    assert abs(data["S11"][1] - 1.0) < 1e-9


def test_results_summary_by_run_id(service: McpService, tmp_path: Path) -> None:
    _make_run(service, tmp_path)
    result = service.results_summary(run_id="run-test", include_nf2ff=True)
    assert result["ok"], result
    data = result["data"]
    assert data["run_id"] == "run-test"
    assert data["exit_code"] == 0
    assert data["sparams"]["points"] == 3
    assert len(data["sparams"]["summary"]) == 2
    assert data["nf2ff"]["gain_max_dbi"] == 4.0
    assert data["nf2ff"]["efficiency_max"] == 0.9
    assert "SIMULATION" in data["report_text"]


def test_results_summary_filters_band_and_ports(
    service: McpService, tmp_path: Path
) -> None:
    _make_run(service, tmp_path)
    result = service.results_summary(
        run_id="run-test",
        frequency_range_hz=[2.44e9, 2.46e9],
        ports=["P1"],
        include_nf2ff=False,
    )
    assert result["ok"], result
    data = result["data"]
    assert data["sparams"]["band_hz"] == [2.44e9, 2.46e9]
    assert [item["port"] for item in data["sparams"]["summary"]] == ["P1"]
    assert all(
        "P1" in (item["from"], item["to"])
        for item in data["sparams"]["transmission"]
    )
    assert data.get("nf2ff") is None


def test_results_summary_uses_latest_run(
    service: McpService, tmp_path: Path
) -> None:
    _make_run(service, tmp_path)
    result = service.results_summary(include_nf2ff=False)
    assert result["ok"], result
    assert result["data"]["run_id"] == "run-test"


def test_results_summary_rejects_path_traversal(
    service: McpService, tmp_path: Path
) -> None:
    _make_run(service, tmp_path)
    result = service.results_summary(run_id="../run-test")
    assert not result["ok"]
    assert result["error"]["code"] == "E_RUN_NOT_FOUND"


def test_project_get_exposes_run_id_as_folder_name(
    service: McpService, tmp_path: Path
) -> None:
    project_path, run_dir = _make_run(service, tmp_path)
    project = Project.load(project_path)
    project.results = {
        "active_run": str(run_dir),
        "run_id": str(run_dir),
        "time": "2026-12-11T00:00:00",
    }
    project.save(project_path)

    got = service.project_get(sections=["results"])
    assert got["ok"], got
    assert got["data"]["results"]["run_id"] == "run-test"


def test_results_summary_ignores_active_run_outside_project(
    service: McpService, tmp_path: Path
) -> None:
    project_path, _run_dir = _make_run(service, tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir(parents=True, exist_ok=True)
    (outside / "sparams").mkdir(exist_ok=True)
    (outside / "sparams" / "sparams.json").write_text(
        json.dumps(SPARAMS), encoding="utf-8"
    )
    project = Project.load(project_path)
    project.results = {
        "active_run": str(outside),
        "run_id": "outside",
        "time": "2026-12-11T00:00:00",
    }
    project.save(project_path)

    result = service.results_summary(include_nf2ff=False)
    assert result["ok"], result
    assert result["data"]["run_id"] == "run-test"


def test_results_export_formats(service: McpService, tmp_path: Path) -> None:
    _make_run(service, tmp_path)
    for fmt, suffix in (
        ("json", ".json"),
        ("csv", ".csv"),
        ("touchstone", ".s2p"),
        ("png", ".png"),
        ("report", ".txt"),
    ):
        result = service.results_export(run_id="run-test", format=fmt)
        assert result["ok"], result
        files = result["data"]["files"]
        assert files, fmt
        path = Path(files[0])
        assert path.is_file(), (fmt, path)
        assert path.suffix.lower() == suffix, (fmt, path)


def test_diagnose_run(service: McpService, tmp_path: Path) -> None:
    _make_run(service, tmp_path)
    result = service.diagnose_run(run_id="run-test")
    assert result["ok"], result
    data = result["data"]
    assert data["run_id"] == "run-test"
    assert "verdict" in data
    assert isinstance(data["issues"], list)
    assert "text" in data


def test_diagnose_without_results_returns_project_checks(
    service: McpService, tmp_path: Path
) -> None:
    service.project_create(project_dir=str(tmp_path / "proj"))
    result = service.diagnose_run()
    assert result["ok"], result
    assert result["data"]["run_id"] == ""
    assert result["data"]["verdict"] == "unknown"
