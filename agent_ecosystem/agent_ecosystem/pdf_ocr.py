"""Optional OCR fallback for scanned PDFs.

All processing is in memory. OCR is applied only to pages with no embedded
text, with page-count, raster-size, DPI, and per-page execution limits.
Install the Python extra and the Tesseract binary separately.
"""
from __future__ import annotations

from io import BytesIO

from .acquisition import ExtractedDocument, ResearchAcquisitionError


class TesseractPDFOCRExtractor:
    """Extract embedded PDF text and OCR image-only pages with strict bounds."""

    def __init__(
        self,
        *,
        max_pages: int = 100,
        dpi: int = 180,
        max_pixels_per_page: int = 20_000_000,
        page_timeout_seconds: float = 20.0,
        language: str = "eng",
    ) -> None:
        if max_pages < 1:
            raise ValueError("max_pages must be positive")
        if not 72 <= dpi <= 300:
            raise ValueError("dpi must be between 72 and 300")
        if max_pixels_per_page < 1:
            raise ValueError("max_pixels_per_page must be positive")
        if page_timeout_seconds <= 0:
            raise ValueError("page_timeout_seconds must be positive")
        if not language or any(not (char.isalnum() or char in "+_") for char in language):
            raise ValueError("Invalid Tesseract language selection")
        self.max_pages = max_pages
        self.dpi = dpi
        self.max_pixels_per_page = max_pixels_per_page
        self.page_timeout_seconds = page_timeout_seconds
        self.language = language

    def supports(self, content_type: str) -> bool:
        return content_type.lower().split(";", 1)[0].strip() == "application/pdf"

    def extract(self, body: bytes, content_type: str) -> ExtractedDocument:
        if not self.supports(content_type):
            raise ValueError(f"Unsupported content type: {content_type}")
        try:
            import fitz
            from PIL import Image
            import pytesseract
        except ImportError as exc:
            raise ResearchAcquisitionError(
                "PDF OCR requires the optional 'research-ocr' dependencies"
            ) from exc

        document = None
        try:
            document = fitz.open(stream=body, filetype="pdf")
            if len(document) > self.max_pages:
                raise ResearchAcquisitionError(
                    f"PDF exceeds the configured page limit ({len(document)} > {self.max_pages})"
                )
            page_texts: list[str] = []
            ocr_pages = 0
            for page in document:
                text = page.get_text("text").strip()
                if not text:
                    scale = self.dpi / 72.0
                    pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    if pixmap.width * pixmap.height > self.max_pixels_per_page:
                        raise ResearchAcquisitionError(
                            "Rendered PDF page exceeds the configured OCR pixel limit"
                        )
                    image = Image.open(BytesIO(pixmap.tobytes("png")))
                    try:
                        text = pytesseract.image_to_string(
                            image,
                            lang=self.language,
                            timeout=self.page_timeout_seconds,
                        ).strip()
                    finally:
                        image.close()
                    ocr_pages += 1
                page_texts.append(text)

            metadata = {
                str(key): str(value)
                for key, value in (document.metadata or {}).items()
                if value not in (None, "")
            }
            metadata.update({
                "page_reference_format": "1-based PDF page number",
                "ocr_pages": str(ocr_pages),
                "ocr_engine": "Tesseract",
            })
            return ExtractedDocument(
                text="\n\n".join(page_texts),
                content_type="application/pdf",
                page_count=len(page_texts),
                page_text=tuple(page_texts),
                metadata=metadata,
            )
        except ResearchAcquisitionError:
            raise
        except Exception as exc:
            raise ResearchAcquisitionError("Unable to OCR scanned PDF") from exc
        finally:
            if document is not None:
                document.close()
