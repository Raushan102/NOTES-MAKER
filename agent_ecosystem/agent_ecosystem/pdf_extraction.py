"""Optional PyMuPDF-backed PDF text extraction.

Install the optional extra with: pip install -e ".[research-pdf]"
"""
from __future__ import annotations

from .acquisition import ExtractedDocument, ResearchAcquisitionError


class PyMuPDFExtractor:
    """Extract PDF text page-by-page while retaining stable 1-based page refs."""

    def supports(self, content_type: str) -> bool:
        return content_type.lower().split(";", 1)[0].strip() == "application/pdf"

    def extract(self, body: bytes, content_type: str) -> ExtractedDocument:
        if not self.supports(content_type):
            raise ValueError(f"Unsupported content type: {content_type}")
        try:
            import fitz
        except ImportError as exc:
            raise ResearchAcquisitionError(
                "PDF extraction requires the optional 'research-pdf' dependency"
            ) from exc

        document = None
        try:
            document = fitz.open(stream=body, filetype="pdf")
            pages = tuple(page.get_text("text") for page in document)
            metadata = {
                str(key): str(value)
                for key, value in (document.metadata or {}).items()
                if value not in (None, "")
            }
            return ExtractedDocument(
                text="\n\n".join(pages),
                content_type="application/pdf",
                page_count=len(pages),
                page_text=pages,
                metadata={
                    **metadata,
                    "page_reference_format": "1-based PDF page number",
                },
            )
        except Exception as exc:
            raise ResearchAcquisitionError("Unable to extract text from PDF") from exc
        finally:
            if document is not None:
                document.close()
