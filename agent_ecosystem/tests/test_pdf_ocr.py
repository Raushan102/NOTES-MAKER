import sys
from io import BytesIO
from types import SimpleNamespace

import pytest

from agent_ecosystem.pdf_ocr import TesseractPDFOCRExtractor
from agent_ecosystem.acquisition import ResearchAcquisitionError


class FakePixmap:
    width = 100
    height = 100

    def tobytes(self, kind):
        assert kind == "png"
        return b"png"


class FakePage:
    def __init__(self, text):
        self.text = text

    def get_text(self, mode):
        assert mode == "text"
        return self.text

    def get_pixmap(self, matrix, alpha):
        assert alpha is False
        return FakePixmap()


class FakeDocument:
    metadata = {"title": "Scanned notes"}

    def __init__(self, pages):
        self.pages = pages
        self.closed = False

    def __len__(self):
        return len(self.pages)

    def __iter__(self):
        return iter(self.pages)

    def close(self):
        self.closed = True


def test_ocr_fills_only_pages_without_embedded_text(monkeypatch):
    document = FakeDocument([FakePage("Native text"), FakePage("")])
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(
        open=lambda **kwargs: document,
        Matrix=lambda x, y: (x, y),
    ))

    class Image:
        def close(self):
            self.closed = True

    class ImageModule:
        @staticmethod
        def open(stream):
            assert isinstance(stream, BytesIO)
            return Image()

    monkeypatch.setitem(sys.modules, "PIL", SimpleNamespace(Image=ImageModule))
    monkeypatch.setitem(sys.modules, "PIL.Image", ImageModule)
    monkeypatch.setitem(sys.modules, "pytesseract", SimpleNamespace(
        image_to_string=lambda image, **kwargs: "OCR extracted text"
    ))

    result = TesseractPDFOCRExtractor().extract(b"%PDF", "application/pdf")

    assert result.page_text == ("Native text", "OCR extracted text")
    assert result.page_count == 2
    assert result.metadata["ocr_pages"] == "1"
    assert result.metadata["ocr_engine"] == "Tesseract"
    assert document.closed


def test_ocr_rejects_documents_over_page_limit(monkeypatch):
    document = FakeDocument([FakePage("") for _ in range(3)])
    monkeypatch.setitem(sys.modules, "fitz", SimpleNamespace(
        open=lambda **kwargs: document,
        Matrix=lambda x, y: (x, y),
    ))
    monkeypatch.setitem(sys.modules, "PIL", SimpleNamespace(Image=object()))
    monkeypatch.setitem(sys.modules, "pytesseract", SimpleNamespace())
    with pytest.raises(ResearchAcquisitionError, match="page limit"):
        TesseractPDFOCRExtractor(max_pages=2).extract(b"%PDF", "application/pdf")
    assert document.closed


def test_ocr_rejects_unsafe_limits():
    with pytest.raises(ValueError):
        TesseractPDFOCRExtractor(dpi=500)
    with pytest.raises(ValueError):
        TesseractPDFOCRExtractor(max_pages=0)
