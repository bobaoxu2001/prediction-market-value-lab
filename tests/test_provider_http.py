"""Provider transport contracts. All responses are local fixtures."""
import asyncio

import httpx
import pytest

from pmvl_markets.providers.http import HttpClient, ProviderError, RateLimiter


async def test_missing_book_does_not_hide_later_strict_404() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(404))
    async with HttpClient("https://example.invalid", name="fixture", cache_ttl_seconds=60, transport=transport) as client:
        assert await client.get_json("/book", allow_404=True) is None
        with pytest.raises(ProviderError, match="404"):
            await client.get_json("/book")
        assert client.stats["requests"] == 2


async def test_cache_bounds_and_snapshot_isolation() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"rows": [1]}))
    async with HttpClient(
        "https://example.invalid", name="fixture", transport=transport,
        cache_max_entries=1, cache_ttl_seconds=60,
    ) as client:
        first = await client.get_json("/a")
        first["rows"].clear()
        cached = await client.get_json("/a")
        assert cached == {"rows": [1]}
        cached["rows"].clear()
        assert await client.get_json("/a") == {"rows": [1]}
        await client.get_json("/b")
        await client.get_json("/a")
        await client.get_json("/a", use_cache=False)
        assert client.stats["requests"] == 4
        assert client.stats["cache_hits"] == 2


@pytest.mark.parametrize("cost", [-1, 0, 3, float("nan"), float("inf")])
async def test_unfulfillable_cost_never_enters_sleep_loop(cost: float) -> None:
    with pytest.raises(ValueError):
        await asyncio.wait_for(RateLimiter(1, burst=2).acquire(cost), timeout=0.5)
