"""System FFmpeg resolution and separately downloaded documentation paths."""

from __future__ import annotations

from pathlib import Path

from app import paths


def _clear_ffmpeg(monkeypatch) -> None:
    monkeypatch.delenv("IMAGEIO_FFMPEG_EXE", raising=False)
    monkeypatch.setattr(paths.shutil, "which", lambda name: None)
    monkeypatch.setattr(paths, "_common_ffmpeg_paths", lambda: [])


def test_ffmpeg_from_explicit_env_override(tmp_path, monkeypatch) -> None:
    ffmpeg = tmp_path / "ffmpeg.exe"
    ffmpeg.write_bytes(b"")
    monkeypatch.setenv("IMAGEIO_FFMPEG_EXE", str(ffmpeg))
    monkeypatch.setattr(paths.shutil, "which", lambda name: None)
    monkeypatch.setattr(paths, "_common_ffmpeg_paths", lambda: [])

    assert paths.find_system_ffmpeg() == ffmpeg


def test_ffmpeg_from_path_and_configure_sets_imageio_env(tmp_path, monkeypatch) -> None:
    ffmpeg = tmp_path / "ffmpeg.exe"
    ffmpeg.write_bytes(b"")
    monkeypatch.delenv("IMAGEIO_FFMPEG_EXE", raising=False)
    monkeypatch.setattr(paths.shutil, "which", lambda name: str(ffmpeg))
    monkeypatch.setattr(paths, "_common_ffmpeg_paths", lambda: [])

    assert paths.configure_imageio_ffmpeg() == ffmpeg
    assert paths.os.environ["IMAGEIO_FFMPEG_EXE"] == str(ffmpeg)


def test_missing_ffmpeg_returns_none_and_hint(monkeypatch) -> None:
    _clear_ffmpeg(monkeypatch)

    assert paths.find_system_ffmpeg() is None
    assert paths.configure_imageio_ffmpeg() is None
    hint = paths.ffmpeg_install_hint()
    assert paths.FFMPEG_DOWNLOAD_URL in hint
    assert paths.FFMPEG_WINDOWS_BUILD_URL in hint
    assert "winget install Gyan.FFmpeg" in hint
    assert "GIF export works without FFmpeg" in hint


def test_doc_path_prefers_files_next_to_the_exe(tmp_path, monkeypatch) -> None:
    install = tmp_path / "install"
    bundled = tmp_path / "bundle"
    ref = install / "docs" / "ANLEITUNG_DE.md"
    ref.parent.mkdir(parents=True)
    ref.write_text("# Hilfe\n", encoding="utf-8")
    monkeypatch.setattr(paths, "install_dir", lambda: install)
    monkeypatch.setattr(paths, "app_root", lambda: bundled)

    assert paths.docs_dir() == ref.parent
    assert paths.doc_path("docs/ANLEITUNG_DE.md") == ref
    assert paths.doc_path("docs/MISSING.md") is None


def test_doc_path_falls_back_to_the_bundle(tmp_path, monkeypatch) -> None:
    install = tmp_path / "install"
    bundled = tmp_path / "bundle"
    ref = bundled / "docs" / "OPENEMS_037.md"
    ref.parent.mkdir(parents=True)
    ref.write_text("# 0.37\n", encoding="utf-8")
    monkeypatch.setattr(paths, "install_dir", lambda: install)
    monkeypatch.setattr(paths, "app_root", lambda: bundled)

    assert paths.doc_path("docs/OPENEMS_037.md") == ref


def test_build_spec_leaves_docs_and_ffmpeg_binary_out(tmp_path, monkeypatch) -> None:
    import build_exe

    monkeypatch.setattr(build_exe, "BUILD", tmp_path)
    monkeypatch.setattr(build_exe, "SPEC", tmp_path / "VisualopenEMS.spec")
    spec = build_exe._write_spec().read_text(encoding="utf-8")

    assert str(build_exe.ROOT / "docs") not in spec
    assert "app_base" in spec
    assert "app.ai" in build_exe.EXCLUDES
    assert "pymupdf" in build_exe.EXCLUDES
    assert "imageio_ffmpeg/binaries/" in spec
    assert "collect_data_files(\"imageio_ffmpeg\")" not in spec
