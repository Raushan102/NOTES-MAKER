import sys
from types import SimpleNamespace

import pytest

from agent_ecosystem.pdf_extraction import PyMuPDFExtractor


def test_pdf_extractor_preserves_page_boundaries_and_metadata(monkeypatch):
    class Page:
        def __init__(self, text):
            self.text = text

        def get_text(self, mode):
            assert mode == "text"
            return self.text

    class Document:
        metadata = {"title": "Lecture notes", "author": "Teacher"}

        def __init__(self):
            self.closed = False

        def __iter__(self):
            return iter((Page("Page one"), Page("Page two")))

        def close(self):
            self.closed = True

    document = Document()
    monkeypatch.setitem(
        sys.modules,
        "fitz",
        SimpleNamespace(open=lambda **kwargs: document),
    )
    result = PyMuPDFExtractor().extract(b"%PDF fixture", "application/pdf")

    assert result.text == "Page one\n\nPage two"
    assert result.page_count == 2
    assert result.page_text == ("Page one", "Page two")
    assert result.metadata["title"] == "Lecture notes"
    assert result.metadata["page_reference_format"] == "1-based PDF page number"
    assert document.closed


def test_pdf_extractor_rejects_other_content_types():
    extractor = PyMuPDFExtractor()
    assert not extractor.supports("text/html")
    with pytest.raises(ValueError, match="Unsupported"):
        extractor.extract(b"not pdf", "text/html")
