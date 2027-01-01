"""The only module that calls the Byte City API."""

import asyncio
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.rate_limiter import RateLimiter

READ_ATTEMPTS = 4
SLOW_DOWN_ATTEMPTS = 6
DOCUMENT_PAGE_SIZE = 50
DOCUMENTS_SCOPE = "documents"  # the city counts requests outside a run separately


class CityUnavailable(Exception):
    """The request did not happen, or a read got no answer. Trying again later can work."""


class CityNoAnswer(CityUnavailable):
    """We sent a change and do not know whether it happened. Check before sending it again."""


class CityRejected(Exception):
    """The city understood the request and refused it. Trying again cannot work."""

    def __init__(self, status: int, code: str) -> None:
        super().__init__(f"{status} {code}")
        self.status = status
        self.code = code


class CityClient:
    """Reads are repeated here. Changes are sent once, and the caller decides what is safe."""

    def __init__(
        self,
        url: str,
        key: str,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_base: float = 0.5,
        limiter: RateLimiter | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=10.0,
            transport=transport,
        )
        self._retry_base = retry_base
        self._limiter = limiter or RateLimiter()

    async def close(self) -> None:
        await self._http.aclose()

    # Bank documents

    async def list_documents(self) -> list[dict[str, Any]]:
        """Every document, following `next` until the last page."""
        documents: list[dict[str, Any]] = []
        path: str | None = f"/v1/documents?limit={DOCUMENT_PAGE_SIZE}"
        while path:
            page = (await self._read(DOCUMENTS_SCOPE, path)).json()
            documents += page["documents"]
            path = page["next"]
        if len(documents) != page["total"]:
            raise CityUnavailable(f"got {len(documents)} of {page['total']} documents")
        return documents

    async def read_document_file(self, document_id: str) -> bytes:
        return (await self._read(DOCUMENTS_SCOPE, f"/v1/documents/{document_id}/file")).content

    # Runs

    async def connect_bank(self, run_id: str, bank: str, token: str) -> None:
        await self._change(run_id, f"/banks/{bank}/connect", {"token": token})

    async def read_run(self, run_id: str) -> dict[str, Any]:
        return await self._read_json(run_id, "")

    async def read_inbox(self, run_id: str, after: int) -> list[dict[str, Any]]:
        return (await self._read_json(run_id, "/inbox", {"after": after}))["events"]

    async def read_action(self, run_id: str, action_id: str) -> dict[str, Any]:
        return await self._read_json(run_id, f"/actions/{action_id}")

    async def read_freeze(self, run_id: str, freeze_id: str) -> dict[str, Any]:
        return await self._read_json(run_id, f"/freezes/{freeze_id}")

    async def read_file(self, run_id: str, file_id: str) -> bytes:
        return (await self._read(run_id, f"/v1/runs/{run_id}/files/{file_id}")).content

    async def read_attachment(self, run_id: str, url: str) -> bytes:
        """A file by the address the city gave. Only its path is used, so our key goes to the city alone."""
        return (await self._read(run_id, urlsplit(url).path)).content

    # Lookups

    async def read_transfer(self, run_id: str, transfer_id: str) -> dict[str, Any]:
        return await self._read_json(run_id, f"/transfers/{transfer_id}")

    async def read_account(self, run_id: str, account_id: str) -> dict[str, Any]:
        return await self._read_json(run_id, f"/accounts/{account_id}")

    async def list_transfers(
        self, run_id: str, account_id: str, since: str | None = None, until: str | None = None
    ) -> list[dict[str, Any]]:
        """At most 200, newest first. Use `since` and `until` for older ones."""
        params = {name: value for name, value in (("from", since), ("to", until)) if value}
        return (await self._read_json(run_id, f"/accounts/{account_id}/transfers", params))["transfers"]

    # Changes

    async def reply(self, run_id: str, message_id: str, message: str) -> None:
        await self._change(run_id, f"/messages/{message_id}/reply", {"message": message})

    async def open_case(self, run_id: str, message_ids: list[str]) -> str:
        return (await self._change(run_id, "/cases", {"message_ids": message_ids}))["case_id"]

    async def add_message(self, run_id: str, case_id: str, message_id: str) -> None:
        await self._change(run_id, f"/cases/{case_id}/messages", {"message_id": message_id})

    async def start_action(
        self, run_id: str, case_id: str, request: dict[str, Any], idempotency_key: str
    ) -> dict[str, Any]:
        """Use ActionLedger instead: it records the action and handles a missing answer."""
        headers = {"Idempotency-Key": idempotency_key}
        return await self._change(run_id, f"/cases/{case_id}/actions", request, headers)

    async def close_case(self, run_id: str, case_id: str, closing: dict[str, Any]) -> None:
        await self._change(run_id, f"/cases/{case_id}/close", closing)

    # Sending

    async def _read_json(self, run_id: str, path: str, params: dict[str, Any] | None = None) -> Any:
        return (await self._read(run_id, f"/v1/runs/{run_id}{path}", params)).json()

    async def _read(self, scope: str, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        attempt = 1
        while True:
            try:
                return await self._send(scope, "GET", path, params=params)
            except CityUnavailable:
                if attempt == READ_ATTEMPTS:
                    raise
                await asyncio.sleep(self._retry_base * 2 ** (attempt - 1))
                attempt += 1

    async def _change(
        self, run_id: str, path: str, body: dict[str, Any], headers: dict[str, str] | None = None
    ) -> Any:
        response = await self._send(run_id, "POST", f"/v1/runs/{run_id}{path}", json=body, headers=headers)
        return response.json()

    async def _send(self, scope: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(SLOW_DOWN_ATTEMPTS):
            await self._limiter.wait(scope, urgent=method != "GET")
            try:
                response = await self._http.request(method, path, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as error:
                raise CityUnavailable(type(error).__name__) from error  # never left this computer
            except httpx.TransportError as error:
                raise CityNoAnswer(type(error).__name__) from error
            if response.is_success:
                return response
            if response.status_code != 429:
                break
            await asyncio.sleep(self._retry_base * (attempt + 1))  # refused unread, so safe to repeat

        code = _error_code(response)
        reason = f"{response.status_code} {code}"
        # 401 means our key is wrong. That is our mistake to fix, not an answer about the run.
        if response.status_code in (401, 429, 503):
            raise CityUnavailable(reason)
        if response.status_code >= 500:
            raise CityNoAnswer(reason)
        raise CityRejected(response.status_code, code)


def _error_code(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"])
    except (ValueError, KeyError, TypeError):
        return "UNKNOWN"
