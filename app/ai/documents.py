"""Read a datasheet PDF or image for AI project generation.

PDFs with selectable text are extracted locally (PyMuPDF, falling back to
pypdf).  Images are not OCR'd in-process; they are attached to the OpenCode
request and need a vision-capable model.  Scanned PDFs without text are also
attached, with a note telling the user to use a vision model or paste the text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".bmp",
    ".tif",
    ".tiff",
    ".webp",
}
PDF_EXTENSIONS = {".pdf"}
IMAGE_EXTENSIONS = SUPPORTED_EXTENSIONS - PDF_EXTENSIONS
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 12_000


@dataclass
class DatasheetSource:
    path: Path
    text: str = ""
    note: str = ""
    is_pdf: bool = False
    is_image: bool = False

    @property
    def name(self) -> str:
        return self.path.name


def _clean_text(text: str) -> str:
    text = str(text or "").replace("\x00", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf_text(path: Path) -> tuple[str, str]:
    """Return (text, note); never raises for a readable PDF."""
    try:
        import fitz  # PyMuPDF

        parts: list[str] = []
        with fitz.open(str(path)) as doc:
            for number, page in enumerate(doc, start=1):
                page_text = _clean_text(page.get_text("text"))
                if page_text:
                    parts.append(f"--- page {number} ---\n{page_text}")
        text = "\n\n".join(parts)
        if text:
            return text, f"Extracted {len(text)} characters from the PDF."
        return "", (
            "The PDF has no selectable text (probably a scan). The file is "
            "attached; use a vision-capable model or paste the relevant text."
        )
    except Exception as first_error:  # noqa: BLE001 - try pypdf next
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            parts = []
            for number, page in enumerate(reader.pages, start=1):
                page_text = _clean_text(page.extract_text() or "")
                if page_text:
                    parts.append(f"--- page {number} ---\n{page_text}")
            text = "\n\n".join(parts)
            if text:
                return text, f"Extracted {len(text)} characters from the PDF."
            return "", (
                "The PDF has no selectable text (probably a scan). The file is "
                "attached; use a vision-capable model or paste the relevant text."
            )
        except Exception as second_error:  # noqa: BLE001
            return "", (
                "Could not extract text from the PDF "
                f"({first_error}; {second_error}). The file is still attached "
                "to the AI request."
            )


def read_datasheet(path: Path | str) -> DatasheetSource:
    """Inspect one datasheet/image; raise ValueError for unsupported files."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise ValueError(f"File not found: {source}")
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            "Unsupported datasheet/image type "
            f"'{suffix or source.name}'. Use PDF, PNG, JPG, BMP, TIFF or WebP."
        )
    try:
        size = source.stat().st_size
    except OSError as exc:
        raise ValueError(f"Could not read {source.name}: {exc}") from exc
    if size > MAX_FILE_BYTES:
        raise ValueError(
            f"{source.name} is {size / 1024 / 1024:.1f} MB; the limit is "
            f"{MAX_FILE_BYTES / 1024 / 1024:.0f} MB."
        )

    result = DatasheetSource(
        path=source,
        is_pdf=suffix in PDF_EXTENSIONS,
        is_image=suffix in IMAGE_EXTENSIONS,
    )
    if result.is_pdf:
        text, note = _extract_pdf_text(source)
    else:
        text, note = "", (
            "Image attached. The AI needs a vision-capable model to read it; "
            "otherwise paste the relevant dimensions into the prompt."
        )
    result.text = text[:MAX_TEXT_CHARS]
    if len(text) > MAX_TEXT_CHARS:
        note += (
            f" Text truncated to {MAX_TEXT_CHARS} characters for the prompt."
        )
    result.note = note
    return result
