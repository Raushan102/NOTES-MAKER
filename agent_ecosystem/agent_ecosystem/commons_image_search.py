"""Wikimedia Commons image search through the policy-enforced research transport.

Only returns public image URLs with source-page and license metadata. The
provider does not download, proxy, or persist image binaries.
"""
from __future__ import annotations

import json
from html.parser import HTMLParser
from urllib.parse import urlencode, urlsplit, urlunsplit, quote

from .acquisition import DocumentFetcher, SearchRequest, SearchResult
from .research import canonicalize_source_url


class CommonsImageSearchError(RuntimeError):
    pass


class _MetadataText(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []

    def handle_data(self, data: str) -> None:
        value = " ".join(data.split())
        if value:
            self.parts.append(value)

    def handle_starttag(self, _tag: str, attrs) -> None:
        for key, value in attrs:
            if key == "href" and value:
                self.links.append(value)


def _metadata_text(value: object) -> tuple[str, str | None]:
    parser = _MetadataText()
    parser.feed(str(value or ""))
    parser.close()
    text = " ".join(parser.parts).strip()
    link = next((item for item in parser.links if item.startswith("https://")), None)
    return text, link


class CommonsImageSearchProvider:
    """Search Wikimedia Commons for reusable reference images."""

    def __init__(
        self,
        *,
        fetcher: DocumentFetcher,
        api_url: str = "https://commons.wikimedia.org/w/api.php",
        timeout_seconds: float = 15.0,
        max_response_bytes: int = 1_000_000,
    ) -> None:
        if timeout_seconds <= 0 or max_response_bytes < 1:
            raise ValueError("Commons image search limits must be positive")
        canonical = canonicalize_source_url(api_url)
        parsed = urlsplit(canonical)
        if (
            parsed.scheme != "https"
            or parsed.hostname != "commons.wikimedia.org"
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or parsed.path.rstrip("/") != "/w/api.php"
        ):
            raise ValueError("Commons image search must use the Wikimedia Commons Action API")
        self.fetcher = fetcher
        self.api_url = canonical
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    async def search(self, request: SearchRequest) -> tuple[SearchResult, ...]:
        parsed = urlsplit(self.api_url)
        query = {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"filetype:bitmap {request.query}",
            "gsrnamespace": "6",
            "gsrlimit": str(min(request.max_results, 10)),
            "prop": "imageinfo",
            "iiprop": "url|extmetadata",
            "iiurlwidth": "1400",
            "format": "json",
            "formatversion": "2",
            "utf8": "1",
        }
        url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
        try:
            response = await self.fetcher.fetch(
                url, max_bytes=self.max_response_bytes, timeout_seconds=self.timeout_seconds
            )
        except Exception as exc:
            raise CommonsImageSearchError("Wikimedia Commons image search failed") from exc
        if response.url != url or response.status_code != 200:
            raise CommonsImageSearchError("Wikimedia Commons returned an unexpected response")
        if response.content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise CommonsImageSearchError("Wikimedia Commons returned a non-JSON response")
        if len(response.body) > self.max_response_bytes:
            raise CommonsImageSearchError("Wikimedia Commons response exceeded its byte limit")
        try:
            payload = json.loads(response.body.decode("utf-8"))
            pages = payload["query"]["pages"]
            if not isinstance(pages, list):
                raise TypeError("pages is not a list")
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise CommonsImageSearchError("Wikimedia Commons returned invalid metadata") from exc

        results: list[SearchResult] = []
        for page in pages:
            if not isinstance(page, dict) or not isinstance(page.get("title"), str):
                continue
            title = page["title"].strip()
            image_info = page.get("imageinfo")
            if not title.startswith("File:") or not isinstance(image_info, list) or not image_info:
                continue
            info = image_info[0]
            if not isinstance(info, dict):
                continue
            image_url = info.get("thumburl") or info.get("url")
            source_url = info.get("descriptionurl")
            if not isinstance(image_url, str) or not isinstance(source_url, str):
                continue
            try:
                image_url = canonicalize_source_url(image_url)
                source_url = canonicalize_source_url(source_url)
            except ValueError:
                continue
            if not image_url.startswith("https://") or not source_url.startswith("https://"):
                continue
            image_parts = urlsplit(image_url)
            source_parts = urlsplit(source_url)
            image_host = (image_parts.hostname or "").lower()
            source_host = (source_parts.hostname or "").lower()
            if (
                image_host != "upload.wikimedia.org"
                or source_host != "commons.wikimedia.org"
                or image_parts.port not in (None, 443)
                or source_parts.port not in (None, 443)
                or image_parts.username
                or image_parts.password
                or source_parts.username
                or source_parts.password
            ):
                continue

            metadata = info.get("extmetadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            license_name, _ = _metadata_text(
                (metadata.get("LicenseShortName") or {}).get("value")
            )
            license_text, license_link = _metadata_text(
                (metadata.get("LicenseUrl") or {}).get("value")
            )
            license_url = license_link or (
                license_text if license_text.startswith("https://") else ""
            )
            creator, _ = _metadata_text((metadata.get("Artist") or {}).get("value"))
            description, _ = _metadata_text(
                (metadata.get("ImageDescription") or {}).get("value")
            )
            if not license_name or license_name.casefold() in {"unknown", "unspecified"}:
                continue
            if license_url and not license_url.startswith("https://"):
                license_url = ""

            payload_for_agent = {
                "type": "reference_image",
                "url": image_url,
                "source_url": source_url,
                "source_title": title.removeprefix("File:")[:300],
                "alt_text": (description or title.removeprefix("File:"))[:300],
                "license": license_name[:120],
                "creator": creator[:200] or None,
                "license_url": license_url or None,
            }
            results.append(SearchResult(
                url=source_url,
                title=title[:300],
                snippet=json.dumps(payload_for_agent, ensure_ascii=False)[:3500],
                publisher="Wikimedia Commons",
            ))
            if len(results) >= request.max_results:
                break
        return tuple(results)
