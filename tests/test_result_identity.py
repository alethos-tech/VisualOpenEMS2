"""Result files are named after the simulation they come from."""

import json
import os
from pathlib import Path

from app.models.project import normalized_project_path, project_file_stem
from app.postproc.result_identity import identity_labels, result_identity


def _run(data: Path, run_id: str, created: str, band=(72e9, 81e9)) -> Path:
    run = data / "runs" / run_id
    (run / "sparams").mkdir(parents=True)
    (run / "manifest.json").write_text(
        json.dumps({"kind": "run", "project_name": "horn", "run_id": run_id,
                    "created": created, "status": "complete"}),
        encoding="utf-8",
    )
    (run / "project_copy.json").write_text(
        json.dumps({"mesh": {"start_frequency": band[0], "stop_frequency": band[1]}}),
        encoding="utf-8",
    )
    f = run / "sparams" / "sparams.json"
    f.write_text("{}", encoding="utf-8")
    return f


def test_runs_of_one_project_are_told_apart_by_date_and_time(tmp_path):
    a = _run(tmp_path / "horn", "20261214-160908-919495", "2026-12-14T16:09:08+00:00")
    b = _run(tmp_path / "horn", "20261214-162807-40826d", "2026-12-14T16:28:07+00:00")
    ia, ib = result_identity(a), result_identity(b)
    assert ia.kind == "run" and ia.project == "horn"
    assert ia.band_hz == (72e9, 81e9)
    la, lb = identity_labels([ia, ib])
    assert la.startswith("horn · 2026-12-14 ") and lb.startswith("horn · 2026-12-14 ")
    assert la != lb
    assert "20261214-160908-919495" in ia.tooltip()
    assert "72-81 GHz" in ia.tooltip()


def test_same_minute_adds_the_run_id(tmp_path):
    a = _run(tmp_path / "horn", "20261214-160908-aaaaaa", "2026-12-14T16:09:08+00:00")
    b = _run(tmp_path / "horn", "20261214-160930-bbbbbb", "2026-12-14T16:09:30+00:00")
    la, lb = identity_labels([result_identity(a), result_identity(b)])
    assert la.endswith("[aaaaaa]") and lb.endswith("[bbbbbb]")


def test_current_results_and_plain_files(tmp_path):
    cur = tmp_path / "horn" / "sparams" / "sparams.json"
    cur.parent.mkdir(parents=True)
    cur.write_text("{}", encoding="utf-8")
    other = tmp_path / "meas" / "vna_trace.s1p"
    other.parent.mkdir()
    other.write_text("", encoding="utf-8")
    lc, lo = identity_labels([result_identity(cur), result_identity(other)])
    assert lc.startswith("horn · ") and lc.endswith("(current)")
    assert lo.startswith("vna_trace")


def test_legacy_fcsim_project_name_is_shortened(tmp_path):
    f = _run(tmp_path / "x", "20261210-132817-1ebb97", "2026-12-10T13:28:17+00:00")
    manifest = f.parent.parent / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["project_name"] = "HornAntenna.fcsim"
    manifest.write_text(json.dumps(data), encoding="utf-8")
    assert identity_labels([result_identity(f)])[0].startswith("HornAntenna · ")


def test_project_file_names_never_double_the_extension():
    for typed in ("antenna", "antenna.fcsim", "antenna.fcsim.json", "antenna.fcsim.fcsim.json",
                  "Antenna.FCSIM.JSON"):
        assert normalized_project_path(Path("C:/w") / typed).name.lower() == "antenna.fcsim.json"
    assert project_file_stem("my.v2.fcsim.json") == "my.v2"
