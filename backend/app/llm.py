"""The only module that calls a language model. Every call and its cost is recorded."""

from decimal import Decimal
from typing import Any

import openai
from openai.types.responses import ResponseUsage
from pydantic import BaseModel, ValidationError

from app.db import Sessions
from app.models import LlmCall

# US dollars for a million tokens: input, cached input, cache write, output.
# From developers.openai.com/api/docs/pricing, standard tier, on 1 January 2027.
PRICES = {
    "gpt-6.3-astra": ("8.00", "0.40", "10.00", "40.00"),
    "gpt-6.2-sol": ("2.00", "0.10", "2.50", "10.00"),
    "gpt-6.1-terra": ("1.00", "0.05", "1.25", "5.00"),
    "gpt-6-luna": ("0.10", "0.01", "0.125", "0.50"),
}
TIMEOUT_SECONDS = 180.0
MAX_RETRIES = 4


class LlmError(Exception):
    """The model gave no usable answer. `is_outage`: it was not reached or too busy, so waiting can help."""

    def __init__(self, text: str, is_outage: bool = False) -> None:
        super().__init__(text)
        self.is_outage = is_outage


class Llm:
    def __init__(self, api_key: str, sessions: Sessions, http_client: Any = None) -> None:
        self._sessions = sessions
        self._client = openai.AsyncOpenAI(
            api_key=api_key, timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES, http_client=http_client
        )

    async def close(self) -> None:
        await self._client.close()

    async def extract[T: BaseModel](
        self,
        model: str,
        purpose: str,
        subject: str,
        instructions: str,
        content: list[dict[str, Any]],
        schema: type[T],
        timeout: float = TIMEOUT_SECONDS,
        max_retries: int = MAX_RETRIES,
    ) -> T:
        """Ask for an answer that fits `schema`, using structured outputs."""
        client = self._client.with_options(timeout=timeout, max_retries=max_retries)
        usage: ResponseUsage | None = None
        error: str | None = None
        try:
            response = await client.responses.parse(
                model=model,
                instructions=instructions,
                input=[{"role": "user", "content": content}],
                text_format=schema,
                store=False,
            )
            usage = response.usage
            if response.output_parsed is None:
                error = f"no answer, status {response.status}"
                raise LlmError(error)
            return response.output_parsed
        except openai.APIStatusError as failure:
            error = f"{failure.status_code} {failure.code or type(failure).__name__}"
            raise LlmError(error, failure.status_code == 429 or failure.status_code >= 500) from failure
        except (openai.APIError, ValidationError) as failure:
            error = type(failure).__name__
            raise LlmError(error, isinstance(failure, openai.APIConnectionError)) from failure  # also a timeout
        finally:
            await self._record(model, purpose, subject, usage, error)

    async def _record(
        self, model: str, purpose: str, subject: str, usage: ResponseUsage | None, error: str | None
    ) -> None:
        call = LlmCall(purpose=purpose, subject=subject, model=model, error=error)
        if usage is not None:
            call.input_tokens = usage.input_tokens
            call.cached_tokens = usage.input_tokens_details.cached_tokens or 0
            call.output_tokens = usage.output_tokens
            call.cost_usd = estimate_cost(model, usage)
        async with self._sessions.begin() as session:
            session.add(call)


def estimate_cost(model: str, usage: ResponseUsage) -> Decimal | None:
    if model not in PRICES:
        return None
    fresh_price, cached_price, write_price, output_price = map(Decimal, PRICES[model])
    cached = usage.input_tokens_details.cached_tokens or 0
    written = getattr(usage.input_tokens_details, "cache_write_tokens", 0) or 0
    fresh = usage.input_tokens - cached - written
    total = (
        fresh * fresh_price + cached * cached_price + written * write_price + usage.output_tokens * output_price
    )
    return total / 1_000_000
