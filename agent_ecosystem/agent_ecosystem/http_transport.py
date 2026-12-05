"""Hardened, single-hop HTTP transport for research acquisition.

The connector resolves each hostname itself, rejects the entire answer set if any
address is non-global, and gives aiohttp only those validated IPs. The URL keeps
its original hostname, so aiohttp retains hostname-based TLS SNI/certificate
verification. Redirects are never followed here; the acquisition service must
re-authorize every hop.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from .acquisition import FetchedDocument
from .research import ResearchPolicyDenied, canonicalize_source_url


GetAddrInfo = Callable[..., Awaitable[list[tuple]]]


def _validated_addresses(records: list[tuple]) -> tuple[str, ...]:
    """Return unique global IPs; fail closed on malformed or mixed DNS answers."""
    if not records:
        raise ResearchPolicyDenied("DNS returned no addresses")
    addresses: set[str] = set()
    for record in records:
        try:
            address = ipaddress.ip_address(record[4][0].split("%", 1)[0])
        except (IndexError, TypeError, ValueError) as exc:
            raise ResearchPolicyDenied("DNS returned an invalid address") from exc
        if not address.is_global:
            raise ResearchPolicyDenied("DNS returned a non-public address")
        addresses.add(str(address))
    if not addresses:
        raise ResearchPolicyDenied("DNS returned no usable public addresses")
    return tuple(sorted(addresses))


class PublicIPResolver:
    """aiohttp resolver that returns only addresses validated in this lookup."""

    def __init__(self, lookup: GetAddrInfo | None = None) -> None:
        self._lookup = lookup
        self.last_resolved_ips: tuple[str, ...] = ()

    async def resolve(
        self, host: str, port: int = 0, family: int = socket.AF_UNSPEC
    ) -> list[dict[str, object]]:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ResearchPolicyDenied("IP-literal URLs are not supported by the pinned transport")

        lookup = self._lookup or asyncio.get_running_loop().getaddrinfo
        records = await lookup(
            host,
            port,
            family=family,
            type=socket.SOCK_STREAM,
            proto=socket.IPPROTO_TCP,
        )
        addresses = _validated_addresses(records)
        self.last_resolved_ips = addresses
        results: list[dict[str, object]] = []
        for address in addresses:
            parsed = ipaddress.ip_address(address)
            results.append(
                {
                    "hostname": host,
                    "host": address,
                    "port": port,
                    "family": socket.AF_INET6 if parsed.version == 6 else socket.AF_INET,
                    "proto": socket.IPPROTO_TCP,
                    "flags": 0,
                }
            )
        return results

    async def close(self) -> None:
        return None


class AiohttpPinnedFetcher:
    """Production single-request fetcher with DNS pinning and bounded streaming.

    aiohttp is imported lazily and is an optional extra. Ambient proxy variables
    are ignored, automatic redirects are disabled, the connector has no DNS cache,
    and each request uses a fresh connector.
    """

    async def fetch(
        self, url: str, *, max_bytes: int, timeout_seconds: float
    ) -> FetchedDocument:
        if max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

        try:
            import aiohttp
        except ImportError as exc:
            raise RuntimeError(
                "Install the optional research-http dependency to use AiohttpPinnedFetcher"
            ) from exc

        canonical = canonicalize_source_url(url)
        host = urlsplit(canonical).hostname
        if not host:
            raise ResearchPolicyDenied("HTTP destination has no hostname")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ResearchPolicyDenied("IP-literal URLs are not supported by the pinned transport")

        timeout = aiohttp.ClientTimeout(
            total=timeout_seconds,
            connect=timeout_seconds,
            sock_connect=timeout_seconds,
            sock_read=timeout_seconds,
        )
        resolver = PublicIPResolver()
        connector = aiohttp.TCPConnector(
            resolver=resolver,
            use_dns_cache=False,
            force_close=True,
            limit=1,
            ssl=True,
        )
        async with aiohttp.ClientSession(
            connector=connector,
            timeout=timeout,
            trust_env=False,
            auto_decompress=False,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "NOTES-MAKER-AgentEcosystem/1.0",
            },
        ) as session:
            async with session.get(
                canonical,
                allow_redirects=False,
                proxy=None,
            ) as response:
                connection = response.connection
                transport = connection.transport if connection is not None else None
                peer = transport.get_extra_info("peername") if transport else None
                if not peer or not peer[0]:
                    raise ResearchPolicyDenied("Could not verify the connected peer IP")
                try:
                    connected_ip = str(ipaddress.ip_address(peer[0].split("%", 1)[0]))
                except ValueError as exc:
                    raise ResearchPolicyDenied("Connected peer IP is invalid") from exc
                if not ipaddress.ip_address(connected_ip).is_global:
                    raise ResearchPolicyDenied("Connected peer is not a public IP")

                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    try:
                        if int(content_length) > max_bytes:
                            raise ResearchPolicyDenied("Response exceeds the configured byte limit")
                    except ValueError as exc:
                        raise ResearchPolicyDenied("Invalid Content-Length header") from exc

                body = bytearray()
                if response.status not in {301, 302, 303, 307, 308}:
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        if len(body) + len(chunk) > max_bytes:
                            raise ResearchPolicyDenied("Response exceeds the configured byte limit")
                        body.extend(chunk)

                location = response.headers.get("Location")
                headers = {
                    key.lower(): value
                    for key, value in response.headers.items()
                    if key.lower() in {"last-modified", "content-language", "x-document-title", "x-publisher"}
                }
                return FetchedDocument(
                    url=str(response.url),
                    status_code=response.status,
                    content_type=response.headers.get("Content-Type", ""),
                    body=bytes(body),
                    redirect_location=location,
                    resolved_ips=resolver.last_resolved_ips,
                    connected_ip=connected_ip,
                    headers=headers,
                )
