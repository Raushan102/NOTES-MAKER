from agent_ecosystem.html_extraction import HTMLTextExtractor


def test_html_extractor_removes_executable_and_navigation_content():
    html = b"""<!doctype html>
    <html><head><title>Useful Article</title><script>alert('x')</script></head>
    <body><nav>Menu links</nav><main><h1>Heading</h1>
    <p>First <strong>important</strong> paragraph.</p>
    <footer>Cookie banner</footer></main></body></html>"""
    result = HTMLTextExtractor().extract(html, "text/html; charset=utf-8")

    assert result.metadata["title"] == "Useful Article"
    assert "Heading" in result.text
    assert "important" in result.text
    assert "alert" not in result.text
    assert "Menu links" not in result.text
    assert "Cookie banner" not in result.text


def test_html_extractor_handles_invalid_utf8_and_rejects_other_types():
    import pytest

    extractor = HTMLTextExtractor()
    result = extractor.extract(b"<p>hello\xff</p>", "text/html")
    assert "hello" in result.text
    assert extractor.supports("application/xhtml+xml")
    with pytest.raises(ValueError):
        extractor.extract(b"plain", "text/plain")
