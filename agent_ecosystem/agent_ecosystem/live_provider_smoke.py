"""Explicitly opt-in smoke checks for public research search APIs.

Run only after reviewing the current robots.txt and API terms for each provider.
All HTTP requests pass through AiohttpPinnedFetcher; this module never uses a
second HTTP client or bypasses DNS pinning.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from .acquisition import DocumentFetcher, SearchRequest
from .arxiv_search import ArxivSearchProvider
from .crossref_search import CrossrefSearchProvider
from .http_transport import AiohttpPinnedFetcher
from .mediawiki_search import MediaWikiSearchProvider
from .research import ResearchPolicyDenied, canonicalize_source_url


@dataclass(frozen=True)
class ProviderTarget:
    name: str
    host: str
    path: str


TARGETS = {
    "mediawiki": ProviderTarget("mediawiki", "en.wikipedia.org", "/w/api.php"),
    "arxiv": ProviderTarget("arxiv", "export.arxiv.org", "/api/query"),
    "crossref": ProviderTarget("crossref", "api.crossref.org", "/works"),
}


class LiveSmokePolicyError(RuntimeError):
    """A live smoke request was blocked by explicit operator policy."""


class RobotsAndTermsGuardedFetcher:
    """Gate provider API calls on reviewed terms and live robots permission."""

    def __init__(
        self,
        *,
        transport: DocumentFetcher,
        targets: tuple[ProviderTarget, ...],
        terms_review_confirmed: bool,
        robots_max_bytes: int = 256_000,
    ) -> None:
        if not terms_review_confirmed:
            raise LiveSmokePolicyError(
                "Review each provider's current API terms and pass --confirm-api-terms"
            )
        if not targets:
            raise ValueError("At least one provider target is required")
        self.transport = transport
        self.targets = {(item.host, item.path): item for item in targets}
        self.robots_max_bytes = robots_max_bytes
        self._robots: dict[str, RobotFileParser] = {}

    async def _robots_for(self, host: str, *, timeout_seconds: float) -> RobotFileParser:
        cached = self._robots.get(host)
        if cached is not None:
            return cached
        robots_url = f"https://{host}/robots.txt"
        response = await self.transport.fetch(
            robots_url, max_bytes=self.robots_max_bytes, timeout_seconds=timeout_seconds
        )
        parser = RobotFileParser(robots_url)
        if response.url != robots_url:
            raise LiveSmokePolicyError("Robots transport returned an unexpected URL")
        if response.status_code in {404, 410} or 400 <= response.status_code < 500:
            # RFC 9309 treats unavailable (4xx) robots files as no restrictions.
            parser.parse(["User-agent: *", "Allow: /"])
        elif response.status_code == 200:
            if response.content_type.split(";", 1)[0].strip().lower() not in {
                "text/plain", "application/octet-stream"
            }:
                raise LiveSmokePolicyError(f"Unexpected robots.txt content type for {host}")
            try:
                text = response.body.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise LiveSmokePolicyError(f"robots.txt for {host} is not UTF-8") from exc
            parser.parse(text.splitlines())
        else:
            # 5xx, redirects, and other ambiguous responses fail closed.
            raise LiveSmokePolicyError(
                f"Cannot establish robots permission for {host} (HTTP {response.status_code})"
            )
        self._robots[host] = parser
        return parser

    async def fetch(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ):
        canonical = canonicalize_source_url(url)
        parsed = urlsplit(canonical)
        if parsed.scheme != "https" or parsed.port not in (None, 443):
            raise ResearchPolicyDenied("Live provider smoke tests require HTTPS on port 443")
        target = self.targets.get((parsed.hostname or "", parsed.path))
        if target is None:
            raise ResearchPolicyDenied("Live smoke fetch target is not an approved provider API")
        robots = await self._robots_for(target.host, timeout_seconds=timeout_seconds)
        if not robots.can_fetch("NOTES-MAKER-AgentEcosystem/1.0", canonical):
            raise LiveSmokePolicyError(f"robots.txt disallows the provider API path: {target.host}")
        return await self.transport.fetch(
            canonical, max_bytes=max_bytes, timeout_seconds=timeout_seconds
        )


def _provider_map(fetcher: DocumentFetcher):
    return {
        "mediawiki": MediaWikiSearchProvider(fetcher=fetcher),
        "arxiv": ArxivSearchProvider(fetcher=fetcher),
        "crossref": CrossrefSearchProvider(fetcher=fetcher),
    }


async def run_live_smoke(
    *,
    query: str,
    selected: tuple[str, ...],
    terms_review_confirmed: bool,
) -> dict[str, dict[str, object]]:
    unknown = set(selected) - set(TARGETS)
    if unknown:
        raise ValueError(f"Unknown provider(s): {', '.join(sorted(unknown))}")
    if not selected:
        raise ValueError("Select at least one provider")
    if not query.strip():
        raise ValueError("A non-empty search query is required")
    targets = tuple(TARGETS[name] for name in selected)
    guarded = RobotsAndTermsGuardedFetcher(
        transport=AiohttpPinnedFetcher(),
        targets=targets,
        terms_review_confirmed=terms_review_confirmed,
    )
    providers = _provider_map(guarded)
    report: dict[str, dict[str, object]] = {}
    for name in selected:
        try:
            results = await providers[name].search(SearchRequest(query=query, max_results=3))
            report[name] = {
                "status": "passed" if results else "no_results",
                "result_count": len(results),
                "results": [
                    {
                        "title": item.title,
                        "url": item.url,
                        "publisher": item.publisher,
                        "published_at": item.published_at,
                    }
                    for item in results
                ],
            }
        except Exception as exc:
            report[name] = {
                "status": "failed",
                "error_type": type(exc).__name__,
                "error": str(exc)[:500],
            }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in live smoke test for policy-gated public research APIs."
    )
    parser.add_argument("--query", default="multi-agent systems")
    parser.add_argument(
        "--providers", default="mediawiki,arxiv,crossref",
        help="Comma-separated subset: mediawiki,arxiv,crossref",
    )
    parser.add_argument(
        "--confirm-api-terms", action="store_true",
        help="Confirm you reviewed the current API terms for every selected provider.",
    )
    parser.add_argument(
        "--enable-live-network", action="store_true",
        help="Explicitly permit real outbound requests to the selected public APIs.",
    )
    args = parser.parse_args(argv)
    if not args.enable_live_network:
        parser.error("Live requests are disabled; pass --enable-live-network explicitly")
    if not args.confirm_api_terms:
        parser.error("Review API terms first, then pass --confirm-api-terms")
    selected = tuple(part.strip() for part in args.providers.split(",") if part.strip())
    try:
        report = asyncio.run(run_live_smoke(
            query=args.query,
            selected=selected,
            terms_review_confirmed=args.confirm_api_terms,
        ))
    except Exception as exc:
        logging.error("Live smoke test could not start: %s", exc)
        return 2
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if all(item["status"] in {"passed", "no_results"} for item in report.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
