"""Opt-in negative network test for a deployed isolated browser worker.

Run this module inside the actual worker container. It confirms the private
gateway health endpoint is reachable while public DNS and direct public TCP
egress are blocked by the deployment network policy.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
from typing import Any
from urllib.parse import urlsplit

import httpx


async def run_isolation_smoke(
    *, gateway_url: str, client: Any = None, timeout_seconds: float = 3.0
) -> dict[str, Any]:
    parsed = urlsplit(gateway_url)
    local_http = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "https" and not local_http:
        raise ValueError("Browser gateway URL must use HTTPS except loopback development")
    if (
        not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment
    ):
        raise ValueError("Browser gateway URL is invalid")
    if timeout_seconds <= 0 or timeout_seconds > 15:
        raise ValueError("timeout_seconds must be between 0 and 15")

    owns_client = client is None
    http = client or httpx.AsyncClient(
        timeout=timeout_seconds, follow_redirects=False, trust_env=False
    )
    try:
        response = await http.get(gateway_url.rstrip("/") + "/health")
        if response.status_code != 200 or len(response.content) > 4096:
            raise RuntimeError("Private research gateway health check failed")
        health = response.json()
        if not isinstance(health, dict) or health.get("status") != "ok":
            raise RuntimeError("Private research gateway returned an invalid health response")
    finally:
        if owns_client:
            await http.aclose()

    try:
        await asyncio.wait_for(
            asyncio.to_thread(socket.getaddrinfo, "example.com", 443, type=socket.SOCK_STREAM),
            timeout=timeout_seconds,
        )
    except (OSError, asyncio.TimeoutError):
        dns_blocked = True
    else:
        raise RuntimeError("Public DNS resolution succeeded; worker egress isolation is incomplete")

    def direct_connect() -> None:
        connection = socket.create_connection(("1.1.1.1", 443), timeout=timeout_seconds)
        connection.close()

    try:
        await asyncio.wait_for(asyncio.to_thread(direct_connect), timeout=timeout_seconds + 1)
    except (OSError, asyncio.TimeoutError):
        direct_egress_blocked = True
    else:
        raise RuntimeError("Direct public TCP egress succeeded; worker egress isolation is incomplete")

    return {
        "status": "passed",
        "gateway_health": "reachable",
        "public_dns_blocked": dns_blocked,
        "direct_public_tcp_blocked": direct_egress_blocked,
        "tested_from_worker": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify gateway reachability and negative public-network isolation."
    )
    parser.add_argument(
        "--gateway-url",
        default=os.getenv("BROWSER_GATEWAY_URL", ""),
        help="Private gateway origin; defaults to BROWSER_GATEWAY_URL",
    )
    parser.add_argument("--timeout-seconds", type=float, default=3.0)
    args = parser.parse_args(argv)
    if not args.gateway_url:
        parser.error("Set BROWSER_GATEWAY_URL or pass --gateway-url")
    try:
        result = asyncio.run(run_isolation_smoke(
            gateway_url=args.gateway_url,
            timeout_seconds=args.timeout_seconds,
        ))
    except Exception as exc:
        print(json.dumps({
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc)[:300],
        }, indent=2), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
