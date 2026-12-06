"""Policy-gated Playwright renderer for web pages.

Chromium never opens an external socket. Every HTTP(S) request is intercepted
and fulfilled by the existing trusted single-hop fetcher after destination,
robots, terms, rate-limit, DNS/IP, redirect, and byte-budget checks.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from urllib.parse import urlsplit

from .acquisition import ExtractedDocument, FetchedDocument, ResearchAcquisitionService
from .research import ResearchPolicyDenied, canonicalize_source_url


class BrowserAcquisitionError(RuntimeError):
    pass


@dataclass(frozen=True)
class BrowserRenderLimits:
    max_requests: int = 80
    max_total_bytes: int = 12_000_000
    max_resource_bytes: int = 3_000_000
    max_redirects: int = 5
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        if self.max_requests < 1 or self.max_total_bytes < 1 or self.max_resource_bytes < 1:
            raise ValueError("Browser request and byte limits must be positive")
        if self.max_redirects < 0 or self.timeout_seconds <= 0:
            raise ValueError("Browser redirect and timeout limits are invalid")


@dataclass(frozen=True)
class BrowserSearchInteraction:
    """One safe public GET search form interaction; never an authenticated form."""

    input_selector: str
    query: str
    submit_selector: str

    def __post_init__(self) -> None:
        for name, value in (
            ("input_selector", self.input_selector),
            ("submit_selector", self.submit_selector),
        ):
            if not isinstance(value, str) or not value.strip() or len(value) > 300:
                raise ValueError(f"{name} must contain 1 to 300 characters")
        if not isinstance(self.query, str) or not self.query.strip() or len(self.query) > 500:
            raise ValueError("query must contain 1 to 500 characters")


class BrowserNetworkGateway:
    """Fetch browser subresources exclusively through research policy adapters."""

    def __init__(
        self,
        acquisition: ResearchAcquisitionService,
        *,
        limits: BrowserRenderLimits | None = None,
    ) -> None:
        self.acquisition = acquisition
        self.limits = limits or BrowserRenderLimits()
        self._request_count = 0
        self._total_bytes = 0
        self._lock = asyncio.Lock()

    @property
    def usage(self) -> tuple[int, int]:
        return self._request_count, self._total_bytes

    async def fetch(self, url: str, *, method: str = "GET", redirect_depth: int = 0) -> FetchedDocument:
        if method not in {"GET", "HEAD"}:
            raise ResearchPolicyDenied("Browser network gateway permits only GET and HEAD")
        if redirect_depth > self.limits.max_redirects:
            raise ResearchPolicyDenied("Browser redirect limit exceeded")
        current = canonicalize_source_url(url)
        async with self._lock:
            self._request_count += 1
            if self._request_count > self.limits.max_requests:
                raise ResearchPolicyDenied("Browser request-count limit exceeded")

        robots, terms = await self.acquisition.permission_checker.check(current)
        authorized = self.acquisition.policy.authorize_url(
            current, robots=robots, terms=terms
        )
        domain = (urlsplit(authorized).hostname or "").lower()
        await self.acquisition.rate_limiter.acquire(domain)
        response = await self.acquisition.fetcher.fetch(
            authorized,
            max_bytes=min(
                self.limits.max_resource_bytes,
                self.acquisition.policy.max_document_bytes,
            ),
            timeout_seconds=self.limits.timeout_seconds,
        )
        from .acquisition import _validate_public_transport
        _validate_public_transport(response)
        if canonicalize_source_url(response.url) != authorized:
            raise ResearchPolicyDenied("Browser fetcher returned an unexpected URL")
        if response.status_code not in {200, 201, 202, 203, 204, 206, 301, 302, 303, 304, 307, 308, 404, 410}:
            raise BrowserAcquisitionError(
                f"Browser resource returned unsupported HTTP status {response.status_code}"
            )
        if len(response.body) > self.limits.max_resource_bytes:
            raise ResearchPolicyDenied("Browser resource exceeds its byte limit")
        async with self._lock:
            self._total_bytes += len(response.body)
            if self._total_bytes > self.limits.max_total_bytes:
                raise ResearchPolicyDenied("Browser total transfer limit exceeded")
        return response


class PlaywrightBrowserRenderer:
    """Render acquired web pages with all network requests policy-routed.

    JavaScript may execute inside Chromium, but every external HTTP(S) request
    is intercepted and fetched through BrowserNetworkGateway. WebSockets,
    downloads, service workers, non-GET methods, and untrusted redirects are
    blocked. The browser process must be run in an isolated worker/container.
    """

    def __init__(
        self,
        acquisition: ResearchAcquisitionService | None = None,
        *,
        gateway=None,
        limits: BrowserRenderLimits | None = None,
        javascript_enabled: bool = False,
    ) -> None:
        if (acquisition is None) == (gateway is None):
            raise ValueError("Provide exactly one of acquisition or a remote gateway client")
        self.gateway = gateway or BrowserNetworkGateway(acquisition, limits=limits)
        self.limits = limits or getattr(self.gateway, "limits", BrowserRenderLimits())
        self.javascript_enabled = javascript_enabled

    @staticmethod
    def _redirect_depth(request) -> int:
        depth = 0
        previous = request.redirected_from
        while previous is not None:
            depth += 1
            previous = previous.redirected_from
        return depth

    async def _submit_public_get_search(self, page, search: BrowserSearchInteraction) -> None:
        """Fill one non-secret text/search input in a same-origin GET form."""
        input_locator = page.locator(search.input_selector)
        if await input_locator.count() != 1:
            raise BrowserAcquisitionError("Search input selector must match exactly one element")
        input_metadata = await input_locator.evaluate(
            "(el) => ({type: (el.getAttribute('type') || 'text').toLowerCase(), "
            "disabled: el.disabled, readOnly: el.readOnly, hasForm: Boolean(el.form)})"
        )
        if (
            input_metadata["type"] not in {"text", "search"}
            or input_metadata["disabled"]
            or input_metadata["readOnly"]
            or not input_metadata["hasForm"]
        ):
            raise BrowserAcquisitionError(
                "Only an enabled text/search input in a public GET form may be used"
            )

        form_locator = input_locator.locator("xpath=ancestor::form[1]")
        form_metadata = await form_locator.evaluate(
            "(form) => ({method: (form.method || 'get').toLowerCase(), action: form.action})"
        )
        if form_metadata["method"] != "get":
            raise BrowserAcquisitionError("Browser interactions permit public GET search forms only")
        if await form_locator.locator('input:not([type="submit"])').count() != 1:
            raise BrowserAcquisitionError(
                "Search forms may contain only the selected text/search input"
            )
        if await form_locator.locator("select, textarea").count():
            raise BrowserAcquisitionError("Search forms cannot submit additional form fields")
        action = canonicalize_source_url(form_metadata["action"])
        current = urlsplit(page.url)
        target = urlsplit(action)
        if (current.scheme, current.hostname, current.port) != (
            target.scheme, target.hostname, target.port
        ):
            raise BrowserAcquisitionError("Search form action must remain on the same origin")

        submit = form_locator.locator(search.submit_selector)
        if await submit.count() != 1:
            raise BrowserAcquisitionError("Search submit selector must match exactly one form control")
        submit_tag = await submit.evaluate("(el) => el.tagName.toLowerCase()")
        if submit_tag == "button":
            submit_type = (await submit.get_attribute("type") or "submit").lower()
        elif submit_tag == "input":
            submit_type = (await submit.get_attribute("type") or "text").lower()
        else:
            raise BrowserAcquisitionError("Only a button or submit input may trigger a search form")
        if submit_type != "submit":
            raise BrowserAcquisitionError("Only a submit control may trigger a search form")
        await input_locator.fill(search.query)
        await submit.click()
        await page.wait_for_load_state("domcontentloaded")

    async def render(
        self, url: str, *, search: BrowserSearchInteraction | None = None
    ) -> ExtractedDocument:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:
            raise BrowserAcquisitionError(
                "Install the optional 'research-browser' dependency and Chromium"
            ) from exc

        start_url = canonicalize_source_url(url)
        denial: list[str] = []
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                headless=True,
                args=["--disable-background-networking", "--disable-component-update"],
            )
            try:
                context = await browser.new_context(
                    java_script_enabled=self.javascript_enabled,
                    accept_downloads=False,
                    service_workers="block",
                    permissions=[],
                )
                page = await context.new_page()
                page.set_default_navigation_timeout(int(self.limits.timeout_seconds * 1000))
                page.set_default_timeout(int(self.limits.timeout_seconds * 1000))

                async def route_request(route):
                    request = route.request
                    try:
                        parsed = urlsplit(request.url)
                        if parsed.scheme not in {"http", "https"}:
                            raise ResearchPolicyDenied("Browser blocked a non-HTTP(S) request")
                        depth = self._redirect_depth(request)
                        response = await self.gateway.fetch(
                            request.url,
                            method=request.method,
                            redirect_depth=depth,
                        )
                        headers = {
                            key: value
                            for key, value in response.headers.items()
                            if key.lower() in {
                                "content-type", "content-language", "last-modified",
                                "cache-control", "etag", "location",
                            }
                        }
                        if response.redirect_location:
                            headers["location"] = response.redirect_location
                        await route.fulfill(
                            status=response.status_code,
                            headers=headers,
                            body=b"" if request.method == "HEAD" else response.body,
                        )
                    except Exception as exc:
                        denial.append(type(exc).__name__)
                        await route.abort("blockedbyclient")

                await page.route("**/*", route_request)
                # When scripts are enabled, require explicit websocket routing.
                # The deployment must additionally deny direct browser egress.
                if self.javascript_enabled and not hasattr(page, "route_web_socket"):
                    raise BrowserAcquisitionError(
                        "This Playwright version cannot enforce websocket policy"
                    )
                if hasattr(page, "route_web_socket"):
                    async def block_websocket(websocket_route):
                        await websocket_route.close()
                    await page.route_web_socket("**/*", block_websocket)

                try:
                    await page.goto(start_url, wait_until="domcontentloaded")
                    if search is not None:
                        await self._submit_public_get_search(page, search)
                    await page.wait_for_load_state("networkidle", timeout=min(
                        int(self.limits.timeout_seconds * 1000), 5000
                    ))
                except Exception as exc:
                    if denial:
                        raise BrowserAcquisitionError(
                            f"Browser navigation was blocked by research policy ({denial[-1]})"
                        ) from exc
                    raise BrowserAcquisitionError("Browser page failed to load within its limits") from exc

                title = await page.title()
                text = await page.locator("body").inner_text(timeout=int(self.limits.timeout_seconds * 1000))
                requests, transferred = self.gateway.usage
                return ExtractedDocument(
                    text=text[:2_000_000],
                    content_type="text/html",
                    metadata={
                        "title": title[:500],
                        "final_url": page.url,
                        "renderer": "playwright-policy-gateway",
                        "browser_requests": str(requests),
                        "transferred_bytes": str(transferred),
                        "javascript_enabled": str(self.javascript_enabled).lower(),
                    },
                )
            finally:
                await browser.close()
