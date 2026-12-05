import socket

import pytest

from agent_ecosystem.http_transport import AiohttpPinnedFetcher, PublicIPResolver
from agent_ecosystem.research import ResearchPolicyDenied


def record(address, family=socket.AF_INET):
    return (family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))


@pytest.mark.asyncio
async def test_public_resolver_returns_only_validated_public_addresses():
    async def lookup(host, port, **kwargs):
        assert host == "example.org"
        assert port == 443
        return [record("93.184.216.34"), record("1.1.1.1")]

    resolver = PublicIPResolver(lookup=lookup)
    resolved = await resolver.resolve("example.org", 443)
    assert {item["host"] for item in resolved} == {"93.184.216.34", "1.1.1.1"}
    assert set(resolver.last_resolved_ips) == {"93.184.216.34", "1.1.1.1"}


@pytest.mark.asyncio
async def test_public_resolver_rejects_mixed_public_and_private_dns_answers():
    async def lookup(host, port, **kwargs):
        return [record("93.184.216.34"), record("10.0.0.8")]

    with pytest.raises(ResearchPolicyDenied, match="non-public"):
        await PublicIPResolver(lookup=lookup).resolve("rebound.example", 443)


@pytest.mark.asyncio
async def test_public_resolver_rejects_loopback_and_empty_dns_answers():
    async def loopback(host, port, **kwargs):
        return [record("127.0.0.1")]

    async def empty(host, port, **kwargs):
        return []

    with pytest.raises(ResearchPolicyDenied):
        await PublicIPResolver(lookup=loopback).resolve("loopback.example", 443)
    with pytest.raises(ResearchPolicyDenied, match="no addresses"):
        await PublicIPResolver(lookup=empty).resolve("empty.example", 443)


@pytest.mark.asyncio
async def test_pinned_transport_rejects_ip_literal_destinations_before_network():
    with pytest.raises(ResearchPolicyDenied, match="IP-literal"):
        await AiohttpPinnedFetcher().fetch(
            "https://93.184.216.34/article", max_bytes=1024, timeout_seconds=2
        )
