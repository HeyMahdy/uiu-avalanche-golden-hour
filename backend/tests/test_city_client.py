"""Build step 4: limits, pages and retries in the city client."""

import asyncio
import time

import httpx
import pytest

from app.city import CityClient, CityNoAnswer, CityRejected, CityUnavailable
from app.rate_limiter import RateLimiter


def client_for(*answers) -> tuple[CityClient, list[httpx.Request]]:
    """A client whose requests get these answers, the last one again and again."""
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result = answers[min(len(seen), len(answers)) - 1]
        if isinstance(result, Exception):
            raise result
        return httpx.Response(result[0], json=result[1])

    return CityClient("http://city.test", "key", httpx.MockTransport(answer), retry_base=0.001), seen


def error(status: int, code: str) -> tuple[int, dict]:
    return status, {"error": code, "message": ""}


async def test_limiter_never_allows_more_than_the_limit_in_any_window():
    limiter, starts = RateLimiter(limit=5, window=0.2), []
    for _ in range(16):
        await limiter.wait("R-1")
        starts.append(time.monotonic())
    assert all(later - earlier >= 0.19 for earlier, later in zip(starts, starts[5:], strict=False))


async def test_an_urgent_request_goes_before_lookups_that_came_first():
    limiter, order = RateLimiter(limit=1, window=0.05), []

    async def ask(name: str, urgent: bool = False) -> None:
        await limiter.wait("R-1", urgent)
        order.append(name)

    lookups = [asyncio.create_task(ask(f"lookup {number}")) for number in range(4)]
    await asyncio.sleep(0.01)
    await asyncio.gather(ask("freeze", urgent=True), *lookups)

    assert order == ["lookup 0", "freeze", "lookup 1", "lookup 2", "lookup 3"]


async def test_a_cancelled_request_leaves_the_line():
    limiter = RateLimiter(limit=1, window=0.05)
    await limiter.wait("R-1")
    waiting = asyncio.create_task(limiter.wait("R-1", urgent=True))
    await asyncio.sleep(0.01)
    waiting.cancel()

    await asyncio.wait_for(limiter.wait("R-1"), timeout=1)


async def test_limiter_counts_each_run_separately():
    limiter = RateLimiter(limit=1, window=5)
    started = time.monotonic()
    await limiter.wait("R-1")
    await limiter.wait("R-2")
    assert time.monotonic() - started < 1


async def test_reads_are_repeated_until_answered():
    city, seen = client_for(httpx.ReadTimeout("slow"), error(504, "BANK_TIMEOUT"), (200, {"status": "RUNNING"}))
    assert await city.read_run("R-1") == {"status": "RUNNING"}
    assert len(seen) == 3


async def test_slow_down_is_repeated_even_for_changes():
    city, seen = client_for(error(429, "SLOW_DOWN"), error(429, "SLOW_DOWN"), (201, {"case_id": "K-1"}))
    assert await city.open_case("R-1", ["MSG-1"]) == "K-1"
    assert len(seen) == 3


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error(503, "BANK_UNAVAILABLE"), CityUnavailable),  # did not happen
        (httpx.ConnectError("refused"), CityUnavailable),  # never sent
        (error(504, "BANK_TIMEOUT"), CityNoAnswer),  # may have happened
        (httpx.ReadTimeout("slow"), CityNoAnswer),
        (error(409, "CASE_CLOSED"), CityRejected),
    ],
)
async def test_changes_are_sent_once_and_say_whether_they_may_have_happened(answer, expected):
    city, seen = client_for(answer)
    with pytest.raises((CityUnavailable, CityRejected)) as caught:
        await city.start_action("R-1", "K-1", {"type": "LIST_REQUESTS"}, "key-1")
    assert type(caught.value) is expected
    assert len(seen) == 1


async def test_document_pages_are_followed_to_the_end():
    def page(ids, next_path):
        return 200, {"documents": [{"id": i} for i in ids], "total": 3, "limit": 2, "offset": 0, "next": next_path}

    city, seen = client_for(page(["A", "B"], "/v1/documents?limit=2&offset=2"), page(["C"], None))
    assert [document["id"] for document in await city.list_documents()] == ["A", "B", "C"]
    assert seen[1].url.params["offset"] == "2"


async def test_incomplete_library_is_an_error():
    city, _ = client_for((200, {"documents": [{"id": "A"}], "total": 2, "limit": 50, "offset": 0, "next": None}))
    with pytest.raises(CityUnavailable):
        await city.list_documents()
