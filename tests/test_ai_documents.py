"""Datasheet/image reading for AI project generation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.ai.documents import read_datasheet  # noqa: E402


def test_pdf_text_is_extracted(tmp_path):
    fitz = pytest.importorskip("fitz")
    path = tmp_path / "datasheet.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "WR62 waveguide 15.7988 mm x 7.8994 mm")
    doc.save(str(path))
    doc.close()

    source = read_datasheet(path)
    assert source.is_pdf and not source.is_image
    assert "15.7988" in source.text
    assert "7.8994" in source.text
    assert "Extracted" in source.note


def test_image_is_attached_with_a_vision_note(tmp_path):
    from PIL import Image

    path = tmp_path / "datasheet.png"
    Image.new("RGB", (40, 30), "white").save(path)
    source = read_datasheet(path)
    assert source.is_image and not source.is_pdf
    assert source.text == ""
    assert "vision" in source.note.lower()


def test_unsupported_extension_is_rejected(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a datasheet", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        read_datasheet(path)
