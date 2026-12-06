"""Dependency-free HTML-to-text extraction for acquired web documents."""
from __future__ import annotations

from html.parser import HTMLParser
import re

from .acquisition import ExtractedDocument


_BLOCKED = frozenset({
    "script", "style", "nav", "footer", "header", "form", "button",
    "noscript", "svg", "canvas", "template",
})
_BLOCK = frozenset({
    "address", "article", "blockquote", "br", "dd", "div", "dl", "dt",
    "h1", "h2", "h3", "h4", "h5", "h6", "li", "main", "ol", "p",
    "section", "table", "td", "th", "tr", "ul",
})


class _TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title_parts: list[str] = []
        self._skip_stack: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title" and not self._skip_stack:
            self._in_title = True
        if self._skip_stack:
            if tag not in {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}:
                self._skip_stack.append(tag)
            return
        if tag in _BLOCKED:
            self._skip_stack.append(tag)
            return
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if self._skip_stack:
            if tag in self._skip_stack:
                index = len(self._skip_stack) - 1 - self._skip_stack[::-1].index(tag)
                del self._skip_stack[index:]
            return
        if tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title and not self._skip_stack:
            self.title_parts.append(data)
        if not self._skip_stack:
            self.parts.append(data)


class HTMLTextExtractor:
    """Extract readable page text while dropping executable and boilerplate regions."""

    def supports(self, content_type: str) -> bool:
        return content_type.lower().split(";", 1)[0].strip() in {
            "text/html", "application/xhtml+xml"
        }

    def extract(self, body: bytes, content_type: str) -> ExtractedDocument:
        if not self.supports(content_type):
            raise ValueError(f"Unsupported content type: {content_type}")
        decoded = body.decode("utf-8", errors="replace")
        parser = _TextParser()
        parser.feed(decoded)
        parser.close()
        text = re.sub(r"[\t\r\f\v ]+", " ", "".join(parser.parts))
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
        title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()
        metadata = {"title": title} if title else {}
        return ExtractedDocument(
            text=text,
            content_type=content_type.lower().split(";", 1)[0].strip(),
            metadata=metadata,
        )
