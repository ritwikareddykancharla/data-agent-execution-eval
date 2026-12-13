"""Model access behind one interface.

``BedrockClient`` calls Amazon Bedrock Converse (native tool use, prompt caching on the
Anthropic models). ``ScriptedClient`` replays a fixed list of replies; it exists for
unit tests and the offline CI run and never produces a number shown as a result.
"""

from __future__ import annotations

import copy
import os
import random
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

# Amazon Bedrock on-demand prices, USD per 1M tokens, us-west-2, Standard tier, read from the
# AWS Price List API (services AmazonBedrock and AmazonBedrockFoundationModels) on 2026-12-11.
# The us.* inference profiles are billed at the regional Standard rate.
PRICES_USD_PER_1M: dict[str, dict[str, float]] = {
    "us.anthropic.claude-haiku-5-5": {
        "input": 0.11,
        "output": 0.55,
        "cache_read": 0.011,
        "cache_write": 0.1375,
    },
    "us.anthropic.claude-sonnet-5-5": {
        "input": 2.20,
        "output": 11.00,
        "cache_read": 0.11,
        "cache_write": 2.75,
    },
    "qwen.qwen3-235b-a22b-2507-v1:0": {
        "input": 0.22,
        "output": 0.88,
        "cache_read": 0.22,
        "cache_write": 0.22,
    },
    "qwen.qwen3-32b-v1:0": {"input": 0.15, "output": 0.60, "cache_read": 0.15, "cache_write": 0.15},
}
PRICE_SOURCE = (
    "AWS Price List API, us-west-2, Standard on-demand tier, retrieved 2026-12-11 "
    "(Claude: AmazonBedrockFoundationModels 'Amazon Bedrock Edition' rows; Qwen: AmazonBedrock rows)"
)

MODEL_LABELS = {
    "us.anthropic.claude-haiku-5-5": "Claude Haiku 5.5",
    "us.anthropic.claude-sonnet-5-5": "Claude Sonnet 5.5",
    "qwen.qwen3-235b-a22b-2507-v1:0": "Qwen3-235B-A22B (open weight)",
    "qwen.qwen3-32b-v1:0": "Qwen3-32B (open weight)",
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens

    def cost(self, model: str) -> float:
        p = PRICES_USD_PER_1M.get(model)
        if p is None:
            return 0.0
        return (
            self.input_tokens * p["input"]
            + self.output_tokens * p["output"]
            + self.cache_read_tokens * p["cache_read"]
            + self.cache_write_tokens * p["cache_write"]
        ) / 1e6

    def as_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
        }


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]  # Converse content blocks
    stop_reason: str
    usage: Usage
    latency_ms: float
    model: str
    simulated: bool = False

    @property
    def text(self) -> str:
        return "\n".join(b["text"] for b in self.content if "text" in b).strip()

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b["toolUse"] for b in self.content if "toolUse" in b]


class LLMTransientError(Exception):
    """Throttling, timeout or another error worth retrying."""


class LLMClient(ABC):
    model: str
    simulated: bool

    @abstractmethod
    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2000,
    ) -> LLMResponse: ...

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2000) -> LLMResponse:
        return self.converse(system, [{"role": "user", "content": [{"text": prompt}]}], max_tokens=max_tokens)


# --------------------------------------------------------------------------- Bedrock
_GLOBAL_SLOTS = threading.BoundedSemaphore(int(os.getenv("BEDROCK_MAX_CONCURRENCY", "6")))


def _clean_block(block: dict[str, Any]) -> dict[str, Any]:
    """Converse returns a few response-only keys (for example toolUse.type); strip them so
    the block can be sent back as conversation history."""
    if "toolUse" in block:
        tu = block["toolUse"]
        return {"toolUse": {"toolUseId": tu["toolUseId"], "name": tu["name"], "input": tu.get("input", {})}}
    return block


class BedrockClient(LLMClient):
    """Amazon Bedrock Runtime Converse. Credentials and region come from the standard AWS
    environment (AWS_PROFILE, AWS_REGION). At most BEDROCK_MAX_CONCURRENCY requests are in
    flight across all clients in the process (default 6; the account is shared with other builds)."""

    simulated = False
    MAX_TRIES = 10
    RETRYABLE = {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "ModelTimeoutException",
        "InternalServerException",
        "ModelNotReadyException",
    }

    def __init__(self, model_id: str, region_name: str | None = None) -> None:
        import boto3
        from botocore.config import Config

        self.model = model_id
        self.region_name = region_name or os.getenv("AWS_REGION", "us-west-2")
        self.cache_prompts = model_id.startswith("us.anthropic.")
        self.retries = 0
        self._client = boto3.client(
            "bedrock-runtime",
            region_name=self.region_name,
            config=Config(retries={"max_attempts": 1}, read_timeout=180, connect_timeout=15),
        )

    def _with_cache_points(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
        sys_blocks: list[dict[str, Any]] = [{"text": system}]
        msgs = [{"role": m["role"], "content": [_clean_block(b) for b in m["content"]]} for m in messages]
        tool_cfg = {"tools": list(tools)} if tools else None
        if self.cache_prompts:
            sys_blocks.append({"cachePoint": {"type": "default"}})
            # A moving cache point on the newest user turn: each agent step re-reads the whole
            # earlier conversation from the cache and pays the write price only for the new part.
            if len(msgs) >= 3 and msgs[-1]["role"] == "user":
                msgs[-1] = {
                    "role": "user",
                    "content": msgs[-1]["content"] + [{"cachePoint": {"type": "default"}}],
                }
        return sys_blocks, msgs, tool_cfg

    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2000,
    ) -> LLMResponse:
        from botocore.exceptions import BotoCoreError, ClientError

        sys_blocks, msgs, tool_cfg = self._with_cache_points(system, copy.deepcopy(messages), tools)
        kwargs: dict[str, Any] = {
            "modelId": self.model,
            "system": sys_blocks,
            "messages": msgs,
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if tool_cfg:
            kwargs["toolConfig"] = tool_cfg
        delay = 2.0
        for attempt in range(self.MAX_TRIES):
            with _GLOBAL_SLOTS:
                t0 = time.perf_counter()
                try:
                    resp = self._client.converse(**kwargs)
                    latency = round((time.perf_counter() - t0) * 1000.0, 1)
                except ClientError as exc:
                    code = exc.response.get("Error", {}).get("Code", "")
                    retryable = code in self.RETRYABLE
                    err: Exception = exc
                except BotoCoreError as exc:
                    retryable, err = True, exc
                else:
                    u = resp.get("usage", {})
                    usage = Usage(
                        int(u.get("inputTokens", 0)),
                        int(u.get("outputTokens", 0)),
                        int(u.get("cacheReadInputTokens", 0)),
                        int(u.get("cacheWriteInputTokens", 0)),
                    )
                    return LLMResponse(
                        content=[_clean_block(b) for b in resp["output"]["message"]["content"]],
                        stop_reason=resp.get("stopReason", ""),
                        usage=usage,
                        latency_ms=latency,
                        model=self.model,
                    )
            if not retryable or attempt == self.MAX_TRIES - 1:
                if retryable:
                    raise LLMTransientError(str(err)) from err
                raise err
            self.retries += 1
            time.sleep(delay * (0.5 + random.random()))
            delay = min(delay * 2, 30.0)
        raise LLMTransientError("retries exhausted")


# -------------------------------------------------------------------------- scripted
@dataclass
class ScriptedTurn:
    text: str = ""
    tool: str | None = None
    tool_input: dict[str, Any] = field(default_factory=dict)


class ScriptedClient(LLMClient):
    """Replays ``turns`` in order, one per call. Token counts are estimated at four
    characters per token. For tests and offline CI only."""

    simulated = True

    def __init__(self, turns: list[ScriptedTurn], model: str = "scripted") -> None:
        self.turns = list(turns)
        self.model = model
        self.calls: list[list[dict[str, Any]]] = []

    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2000,
    ) -> LLMResponse:
        self.calls.append(copy.deepcopy(messages))
        if not self.turns:
            raise RuntimeError("ScriptedClient ran out of turns")
        turn = self.turns.pop(0)
        content: list[dict[str, Any]] = []
        if turn.text:
            content.append({"text": turn.text})
        if turn.tool:
            content.append(
                {"toolUse": {"toolUseId": f"t{len(self.calls)}", "name": turn.tool, "input": turn.tool_input}}
            )
        chars = len(system) + sum(len(str(m)) for m in messages)
        usage = Usage(chars // 4, max(1, len(str(content)) // 4))
        return LLMResponse(content, "tool_use" if turn.tool else "end_turn", usage, 1.0, self.model, True)
