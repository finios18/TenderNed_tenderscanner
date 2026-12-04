"""Local OCR for PDFs without a text layer; no document data leaves the runner."""
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import pypdfium2 as pdfium


OCR_TIMEOUT_S = 600


def tesseract_command():
    configured = os.environ.get("TESSERACT_CMD")
    if configured:
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    windows_path = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tesseract-OCR/tesseract.exe"
    if windows_path.is_file():
        return str(windows_path)
    raise RuntimeError("Tesseract OCR ontbreekt; installeer Tesseract met nld- en eng-taaldata")


def extract_pdf_ocr(blob, timeout_s=OCR_TIMEOUT_S):
    """OCR every page, preserving order; partial OCR is never a successful result."""
    command = tesseract_command()
    deadline = time.monotonic() + timeout_s
    chunks = []
    with tempfile.TemporaryDirectory(prefix="tenderscan-ocr-") as directory, pdfium.PdfDocument(blob) as document:
        for index in range(len(document)):
            if time.monotonic() >= deadline:
                raise TimeoutError("OCR-documentlimiet bereikt")
            page = document[index]
            try:
                width, height = page.get_size()
                # 200 dpi, capped at 12 megapixels for unusually large sheets.
                scale = min(200 / 72, math.sqrt(12_000_000 / max(width * height, 1)))
                bitmap = page.render(scale=scale, grayscale=True)
                try:
                    image = bitmap.to_pil()
                    try:
                        image_path = Path(directory) / "page.png"
                        image.save(image_path)
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            finally:
                page.close()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("OCR-documentlimiet bereikt")
            output = Path(directory) / "page"
            # A failed page aborts the whole document, rather than silently
            # dropping keywords on that page. subprocess enforces a page limit.
            try:
                subprocess.run([command, str(image_path), str(output), "-l",
                                os.environ.get("OCR_LANG", "nld+eng"), "--dpi", "200"],
                               check=True, capture_output=True, timeout=min(45, remaining),
                               creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            except subprocess.TimeoutExpired:
                raise TimeoutError("OCR-paginalimiet bereikt") from None
            chunks.append(output.with_suffix(".txt").read_text(encoding="utf-8"))
            if (index + 1) % 10 == 0 or index + 1 == len(document):
                print(f"[OCR] {index + 1}/{len(document)} pagina's herkend", flush=True)
    return "\n\n".join(chunks)
