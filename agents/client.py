from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import anthropic
from anthropic import AsyncAnthropic
from pydantic import BaseModel
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from agents.pricing import estimate_cost_usd
from config import Settings, settings

T = TypeVar("T", bound=BaseModel)


class AIResponseError(RuntimeError):
    pass


@dataclass
class CallTelemetry:
    agent: str
    phase: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_seconds: float
    thinking: str | None
    slide_number: int | None = None


OnCallHook = Callable[[CallTelemetry], Awaitable[None]]


class ClaudeClient:
    def __init__(self, config: Settings = settings, on_call: OnCallHook | None = None) -> None:
        if not config.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY não configurada")
        self.config = config
        self.client = AsyncAnthropic(api_key=config.anthropic_api_key)
        self.on_call = on_call
        self.usage: dict[str, float] = {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cost_usd": 0.0}
        self.usage_by_model: dict[str, dict[str, float]] = {}

    @staticmethod
    def _json_from_text(text: str) -> Any:
        cleaned = text.strip()
        fenced = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL)
        if fenced:
            cleaned = fenced.group(1).strip()
        try:
            return json.loads(cleaned)
        except json.JSONDecodeError:
            first_object = cleaned.find("{")
            first_array = cleaned.find("[")
            starts = [index for index in (first_object, first_array) if index >= 0]
            if not starts:
                raise AIResponseError("A resposta não contém JSON") from None
            decoder = json.JSONDecoder()
            try:
                value, _ = decoder.raw_decode(cleaned[min(starts) :])
                return value
            except json.JSONDecodeError as exc:
                raise AIResponseError("JSON inválido retornado pelo modelo") from exc

    def _record_usage(self, usage: Any, model: str) -> float:
        cost = estimate_cost_usd(model, usage.input_tokens, usage.output_tokens)
        self.usage["input_tokens"] += usage.input_tokens
        self.usage["output_tokens"] += usage.output_tokens
        self.usage["calls"] += 1
        self.usage["cost_usd"] = round(self.usage["cost_usd"] + cost, 6)

        bucket = self.usage_by_model.setdefault(
            model, {"input_tokens": 0, "output_tokens": 0, "calls": 0, "cost_usd": 0.0}
        )
        bucket["input_tokens"] += usage.input_tokens
        bucket["output_tokens"] += usage.output_tokens
        bucket["calls"] += 1
        bucket["cost_usd"] = round(bucket["cost_usd"] + cost, 6)
        return cost

    async def _notify(self, telemetry: CallTelemetry) -> None:
        if self.on_call:
            await self.on_call(telemetry)

    @staticmethod
    def _extract_thinking(content: list[Any]) -> str | None:
        parts = [block.thinking for block in content if getattr(block, "type", None) == "thinking"]
        text = "\n".join(part for part in parts if part).strip()
        return text or None

    async def _create_message(
        self, *, model: str, max_tokens: int, temperature: float, system: str, content: list[dict[str, Any]],
        thinking_budget: int
    ) -> tuple[Any, bool]:
        request_kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens + thinking_budget if thinking_budget else max_tokens,
            "temperature": 1 if thinking_budget else temperature,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        if thinking_budget:
            request_kwargs["thinking"] = {"type": "enabled", "budget_tokens": thinking_budget}
        try:
            response = await self.client.messages.create(**request_kwargs)
            return response, bool(thinking_budget)
        except anthropic.BadRequestError:
            if not thinking_budget:
                raise
            request_kwargs.pop("thinking", None)
            request_kwargs["temperature"] = temperature
            request_kwargs["max_tokens"] = max_tokens
            response = await self.client.messages.create(**request_kwargs)
            return response, False

    @retry(
        retry=retry_if_exception_type((AIResponseError, TimeoutError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    async def json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[T] | None = None,
        image_paths: list[str | Path] | None = None,
        max_tokens: int = 8192,
        vision: bool = False,
        model: str | None = None,
        agent: str = "unknown",
        phase: str = "unknown",
        slide_number: int | None = None,
        thinking: bool = False,
    ) -> T | dict[str, Any] | list[Any]:
        content: list[dict[str, Any]] = []
        for image_path in image_paths or []:
            path = Path(image_path)
            media_type = mimetypes.guess_type(path.name)[0] or "image/png"
            encoded = base64.b64encode(path.read_bytes()).decode("ascii")
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": encoded},
                }
            )
        schema_instruction = ""
        if schema:
            schema_instruction = (
                "\nRetorne somente JSON válido que obedeça a este JSON Schema:\n"
                + json.dumps(schema.model_json_schema(), ensure_ascii=False)
            )
        content.append({"type": "text", "text": prompt + schema_instruction})

        model = model or (self.config.anthropic_vision_model if vision else self.config.anthropic_text_model)
        budget = self.config.thinking_budget_tokens if (thinking and self.config.enable_thinking) else 0

        started = time.perf_counter()
        response, used_thinking = await self._create_message(
            model=model, max_tokens=max_tokens, temperature=0.2, system=system, content=content,
            thinking_budget=budget,
        )
        duration = time.perf_counter() - started

        thinking_text = self._extract_thinking(response.content) if used_thinking else None
        text = "".join(block.text for block in response.content if block.type == "text")
        cost = self._record_usage(response.usage, model)
        await self._notify(
            CallTelemetry(
                agent=agent, phase=phase, model=model,
                input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens,
                cost_usd=cost, duration_seconds=round(duration, 3), thinking=thinking_text,
                slide_number=slide_number,
            )
        )
        parsed = self._json_from_text(text)
        if schema:
            return schema.model_validate(parsed)
        return parsed

    @retry(
        retry=retry_if_exception_type((AIResponseError, TimeoutError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=8),
        reraise=True,
    )
    async def text(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 12000,
        model: str | None = None,
        agent: str = "unknown",
        phase: str = "unknown",
        slide_number: int | None = None,
        thinking: bool = False,
    ) -> str:
        model = model or self.config.anthropic_text_model
        budget = self.config.thinking_budget_tokens if (thinking and self.config.enable_thinking) else 0

        started = time.perf_counter()
        response, used_thinking = await self._create_message(
            model=model, max_tokens=max_tokens, temperature=0.2, system=system,
            content=[{"type": "text", "text": prompt}], thinking_budget=budget,
        )
        duration = time.perf_counter() - started

        thinking_text = self._extract_thinking(response.content) if used_thinking else None
        text = "".join(block.text for block in response.content if block.type == "text").strip()
        cost = self._record_usage(response.usage, model)
        await self._notify(
            CallTelemetry(
                agent=agent, phase=phase, model=model,
                input_tokens=response.usage.input_tokens, output_tokens=response.usage.output_tokens,
                cost_usd=cost, duration_seconds=round(duration, 3), thinking=thinking_text,
                slide_number=slide_number,
            )
        )
        if not text:
            raise AIResponseError("O modelo retornou resposta vazia")
        return text
