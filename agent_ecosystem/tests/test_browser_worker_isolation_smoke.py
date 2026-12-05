import socket

import httpx
import pytest

from agent_ecosystem.browser_worker_isolation_smoke import run_isolation_smoke


class FakeHTTPClient:
    async def get(self, url):
        assert url == "https://gateway.internal/health"
        return httpx.Response(200, json={"status": "ok"})

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_isolation_smoke_requires_gateway_and_confirms_blocked_public_network(monkeypatch):
    def blocked_dns(*_args, **_kwargs):
        raise socket.gaierror("blocked by network policy")

    def blocked_connect(*_args, **_kwargs):
        raise OSError("blocked by network policy")

    monkeypatch.setattr(socket, "getaddrinfo", blocked_dns)
    monkeypatch.setattr(socket, "create_connection", blocked_connect)

    result = await run_isolation_smoke(
        gateway_url="https://gateway.internal",
        client=FakeHTTPClient(),
    )
    assert result == {
        "status": "passed",
        "gateway_health": "reachable",
        "public_dns_blocked": True,
        "direct_public_tcp_blocked": True,
        "tested_from_worker": True,
    }


@pytest.mark.asyncio
async def test_isolation_smoke_fails_if_public_dns_is_available(monkeypatch):
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *_args, **_kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    monkeypatch.setattr(
        socket, "create_connection",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("blocked")),
    )
    with pytest.raises(RuntimeError, match="Public DNS resolution succeeded"):
        await run_isolation_smoke(
            gateway_url="https://gateway.internal",
            client=FakeHTTPClient(),
        )


@pytest.mark.asyncio
async def test_isolation_smoke_rejects_non_tls_remote_gateway():
    with pytest.raises(ValueError, match="must use HTTPS"):
        await run_isolation_smoke(
            gateway_url="http://gateway.internal",
            client=FakeHTTPClient(),
        )
