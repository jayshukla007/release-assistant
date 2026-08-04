"""LLM access layer.

Design rules:
- The rest of the codebase depends only on the LLMClient protocol, never on a
  vendor SDK. Swapping vendors is config (see config.yaml) + an eval re-run.
- Every call returns (parsed_object, UsageRecord) — token accounting is
  first-party and never depends on an external observability service.
- Langfuse tracing is optional and fail-open: if it is not configured or
  errors, analysis proceeds untraced.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Protocol, TypeVar

from pydantic import BaseModel

from ..config import LLMConfig
from .schemas import UsageRecord

T = TypeVar("T", bound=BaseModel)

RETRYABLE_MARKERS = ("429", "rate limit", "quota", "resource_exhausted", "resource exhausted", "503", "unavailable", "timeout", "overloaded", "500")


class LLMError(RuntimeError):
    pass


class LLMClient(Protocol):
    async def structured(self, *, system: str, user: str, schema: type[T], stage: str) -> tuple[T, UsageRecord]:
        """Run one structured-output call. Returns the validated object and its usage."""
        ...


def _langfuse_callbacks() -> list:
    """Build Langfuse callback handlers if configured. Never raises."""
    if not os.environ.get("LANGFUSE_PUBLIC_KEY"):
        return []
    try:  # langfuse v3
        from langfuse.langchain import CallbackHandler

        return [CallbackHandler()]
    except Exception:
        pass
    try:  # langfuse v2
        from langfuse.callback import CallbackHandler

        return [CallbackHandler()]
    except Exception:
        return []


class ChatModelClient:
    """Vendor-agnostic client built on LangChain's init_chat_model."""

    def __init__(self, cfg: LLMConfig):
        api_key = os.environ.get(cfg.api_key_env, "")
        if not api_key:
            raise LLMError(
                f"No API key found in ${cfg.api_key_env}. "
                f"Get a free Gemini key in ~2 minutes at https://aistudio.google.com/apikey, "
                f"then: cp .env.example .env && set {cfg.api_key_env}=<your key>"
            )
        from langchain.chat_models import init_chat_model

        self._model = init_chat_model(
            cfg.model,
            model_provider=cfg.provider,
            temperature=cfg.temperature,
            api_key=api_key,
        )
        self._cfg = cfg
        self._callbacks = _langfuse_callbacks()

    async def structured(self, *, system: str, user: str, schema: type[T], stage: str) -> tuple[T, UsageRecord]:
        runnable = self._model.with_structured_output(schema, include_raw=True)
        messages = [("system", system), ("human", user)]
        run_config: dict = {"run_name": stage}
        if self._callbacks:
            run_config["callbacks"] = self._callbacks

        delay = 3.0
        last_error: Exception | None = None
        for attempt in range(self._cfg.max_retries):
            start = time.monotonic()
            try:
                out = await runnable.ainvoke(messages, config=run_config)
            except Exception as exc:  # network / rate limit / server errors
                message = str(exc).lower()
                last_error = exc
                if attempt < self._cfg.max_retries - 1 and any(m in message for m in RETRYABLE_MARKERS):
                    await asyncio.sleep(delay)
                    delay = min(delay * 1.8, 60)
                    continue
                raise LLMError(f"LLM call failed at stage '{stage}': {exc}") from exc

            parsed = out.get("parsed")
            raw = out.get("raw")
            if parsed is None:
                # Model returned malformed structured output — retry, it is usually transient.
                last_error = out.get("parsing_error")
                if attempt < self._cfg.max_retries - 1:
                    await asyncio.sleep(delay)
                    continue
                raise LLMError(f"Structured output parsing failed at stage '{stage}': {last_error}")

            usage_meta = getattr(raw, "usage_metadata", None) or {}
            usage = UsageRecord(
                stage=stage,
                model=self._cfg.model,
                input_tokens=int(usage_meta.get("input_tokens", 0)),
                output_tokens=int(usage_meta.get("output_tokens", 0)),
                latency_ms=int((time.monotonic() - start) * 1000),
            )
            return parsed, usage

        raise LLMError(f"LLM call failed at stage '{stage}' after {self._cfg.max_retries} attempts: {last_error}")


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int, pricing: dict[str, dict[str, float]]) -> float:
    rates = pricing.get(model)
    if not rates:
        return 0.0
    return round((input_tokens * rates["input"] + output_tokens * rates["output"]) / 1_000_000, 6)
