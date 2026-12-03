import shutil
from dataclasses import dataclass
from pathlib import Path

import pymupdf


@dataclass(frozen=True)
class Page:
    page_number: int
    text: str
    source: str
    ocr_confidence: float | None = None


def extract_pages(path: Path, *, allow_ocr: bool = False) -> list[Page]:
    pages = []
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError("Password-protected PDF cannot be indexed.")
        if len(document) > 500:
            raise ValueError("PDF exceeds the 500-page ingestion limit.")
        for number, page in enumerate(document, 1):
            text = page.get_text(sort=True).strip()
            source = "text_layer" if text else "empty"
            confidence = None
            if len(text) < 30 and allow_ocr:
                if not shutil.which("tesseract"):
                    raise ValueError("OCR requested but tesseract is not installed.")
                import pytesseract
                from PIL import Image

                pix = page.get_pixmap(dpi=200)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                data = pytesseract.image_to_data(
                    image, output_type=pytesseract.Output.DICT, timeout=60
                )
                text = " ".join(word for word in data["text"] if word.strip())
                scores = [float(c) for c in data["conf"] if float(c) >= 0]
                confidence = sum(scores) / len(scores) if scores else None
                source = "ocr" if text else "empty"
            pages.append(Page(number, text, source, confidence))
    return pages
