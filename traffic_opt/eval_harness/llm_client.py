# -*- coding: utf-8 -*-
"""Lightweight OpenAI-compatible LLM client with retries, token accounting, and robust JSON extraction."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass
class LLMConfig:
    model: str
    base_url: str
    api_key: str
    temperature: float = 0.2
    max_tokens: int = 16384
    timeout_seconds: int = 300
    max_retries: int = 4
    extra_body: dict[str, Any] | None = None
    use_stream: bool = True


@dataclass
class LLMResponse:
    content: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_seconds: float
    model: str
    raw_finish_reason: str | None = None
    cached_tokens: int = 0
    reasoning_chars: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning_content: str = ""


def extract_json_object(text: str, preferred_keys: tuple[str, ...] = ()) -> dict[str, Any] | None:
    """Extract the most likely top-level JSON object from an LLM reply (tolerating <think> and code fences)."""
    if not text:
        return None
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass

    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    parsed_blocks: list[dict[str, Any]] = []
    for blk in reversed(blocks):
        try:
            obj = json.loads(blk)
            if isinstance(obj, dict):
                parsed_blocks.append(obj)
        except Exception:
            pass
    if parsed_blocks:
        if preferred_keys:
            for obj in parsed_blocks:
                if any(k in obj for k in preferred_keys):
                    return obj
        return parsed_blocks[0]

    candidates: list[dict[str, Any]] = []
    n = len(cleaned)
    i = 0
    while i < n:
        if cleaned[i] == "{":
            depth = 0
            in_str = False
            esc = False
            for j in range(i, n):
                ch = cleaned[j]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                else:
                    if ch == '"':
                        in_str = True
                    elif ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            snippet = cleaned[i : j + 1]
                            try:
                                obj = json.loads(snippet)
                                if isinstance(obj, dict):
                                    candidates.append(obj)
                            except Exception:
                                pass
                            i = j
                            break
        i += 1
    if candidates:
        if preferred_keys:
            matched = [d for d in candidates if any(k in d for k in preferred_keys)]
            if matched:
                matched.sort(key=lambda d: len(json.dumps(d, ensure_ascii=False)), reverse=True)
                return matched[0]
        candidates.sort(key=lambda d: len(json.dumps(d, ensure_ascii=False)), reverse=True)
        return candidates[0]
    return None


class OpenAICompatClient:
    """Zero-dependency OpenAI Chat Completions client."""

    def __init__(self, config: LLMConfig):
        self.config = config
        self.endpoint = config.base_url.rstrip("/")
        if not self.endpoint.endswith("/chat/completions"):
            self.endpoint = self.endpoint + "/chat/completions"
        self._dropped_keys: set[str] = set()
        self._use_max_completion_tokens: bool = False

    def chat(
        self,
        messages: list[dict[str, Any]],
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format_json: bool = False,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any | None = None,
        parallel_tool_calls: bool | None = None,
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
        }
        eff_temp = self.config.temperature if temperature is None else temperature
        if "temperature" not in self._dropped_keys:
            payload["temperature"] = eff_temp
        eff_max = self.config.max_tokens if max_tokens is None else max_tokens
        if self._use_max_completion_tokens:
            payload["max_completion_tokens"] = eff_max
        else:
            payload["max_tokens"] = eff_max
        if tools and "tools" not in self._dropped_keys:
            payload["tools"] = tools
            if tool_choice is not None and "tool_choice" not in self._dropped_keys:
                payload["tool_choice"] = tool_choice
            if parallel_tool_calls is not None and "parallel_tool_calls" not in self._dropped_keys:
                payload["parallel_tool_calls"] = parallel_tool_calls
        elif response_format_json and "response_format" not in self._dropped_keys:
            payload["response_format"] = {"type": "json_object"}
        if self.config.extra_body:
            for k, v in self.config.extra_body.items():
                if k not in self._dropped_keys:
                    payload[k] = v
        if self.config.use_stream and "stream" not in self._dropped_keys:
            payload["stream"] = True
            if "stream_options" not in self._dropped_keys:
                payload["stream_options"] = {"include_usage": True}

        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
        }

        last_err: Exception | None = None
        for attempt in range(self.config.max_retries):
            t0 = time.monotonic()
            req = urllib.request.Request(self.endpoint, data=body_bytes, headers=headers, method="POST")
            try:
                if payload.get("stream"):
                    content_parts: list[str] = []
                    reason_parts: list[str] = []
                    tc_by_idx: dict[int, dict[str, Any]] = {}
                    finish_reason: str | None = None
                    model_out = self.config.model
                    usage: dict[str, Any] = {}
                    with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                        ctype = (resp.headers.get("Content-Type") or "").lower()
                        if "application/json" in ctype and "event-stream" not in ctype:
                            raw = resp.read().decode("utf-8", errors="replace")
                            data = json.loads(raw)
                            choice = data["choices"][0]
                            msg = choice.get("message", {})
                            content = msg.get("content") or ""
                            r_text = msg.get("reasoning_content") or ""
                            tcs = list(msg.get("tool_calls") or [])
                            finish_reason = choice.get("finish_reason")
                            usage = data.get("usage") or {}
                            model_out = data.get("model", self.config.model)
                        else:
                            for raw_line in resp:
                                line = raw_line.decode("utf-8", errors="replace").strip()
                                if not line or not line.startswith("data:"):
                                    continue
                                data_s = line[5:].strip()
                                if data_s == "[DONE]":
                                    break
                                try:
                                    chunk = json.loads(data_s)
                                except Exception:
                                    continue
                                if chunk.get("model"):
                                    model_out = chunk["model"]
                                if chunk.get("usage"):
                                    usage = chunk["usage"]
                                for ch in chunk.get("choices") or []:
                                    if ch.get("finish_reason"):
                                        finish_reason = ch["finish_reason"]
                                    delta = ch.get("delta") or {}
                                    if delta.get("content"):
                                        content_parts.append(str(delta["content"]))
                                    if delta.get("reasoning_content"):
                                        reason_parts.append(str(delta["reasoning_content"]))
                                    for tc_d in delta.get("tool_calls") or []:
                                        idx = int(tc_d.get("index", 0))
                                        entry = tc_by_idx.setdefault(
                                            idx,
                                            {"id": "", "type": "function", "function": {"name": "", "arguments": ""}},
                                        )
                                        if tc_d.get("id"):
                                            entry["id"] = str(tc_d["id"])
                                        if tc_d.get("type"):
                                            entry["type"] = str(tc_d["type"])
                                        fn = tc_d.get("function") or {}
                                        if fn.get("name"):
                                            entry["function"]["name"] += str(fn["name"])
                                        if fn.get("arguments"):
                                            entry["function"]["arguments"] += str(fn["arguments"])
                            content = "".join(content_parts)
                            r_text = "".join(reason_parts)
                            tcs = [tc_by_idx[i] for i in sorted(tc_by_idx)]
                else:
                    with urllib.request.urlopen(req, timeout=self.config.timeout_seconds) as resp:
                        raw = resp.read().decode("utf-8", errors="replace")
                    data = json.loads(raw)
                    choice = data["choices"][0]
                    msg = choice.get("message", {})
                    content = msg.get("content") or ""
                    r_text = msg.get("reasoning_content") or ""
                    tcs = list(msg.get("tool_calls") or [])
                    finish_reason = choice.get("finish_reason")
                    usage = data.get("usage") or {}
                    model_out = data.get("model", self.config.model)

                # Never masquerade length-truncated reasoning as valid assistant JSON content
                if not content and not tcs and r_text and finish_reason != "length":
                    content = r_text
                p_tok = int(usage.get("prompt_tokens") or 0)
                c_tok = int(usage.get("completion_tokens") or 0)
                t_tok = int(usage.get("total_tokens") or (p_tok + c_tok))
                p_details = usage.get("prompt_tokens_details") or {}
                cached_tok = int(p_details.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
                return LLMResponse(
                    content=content,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    total_tokens=t_tok,
                    latency_seconds=round(time.monotonic() - t0, 3),
                    model=model_out,
                    raw_finish_reason=finish_reason,
                    cached_tokens=cached_tok,
                    reasoning_chars=len(r_text),
                    tool_calls=tcs,
                    reasoning_content=r_text,
                )
            except urllib.error.HTTPError as e:
                err_body = ""
                try:
                    err_body = e.read().decode("utf-8", errors="replace")[:400]
                except Exception:
                    pass
                if e.code == 400:
                    err_low = err_body.lower()
                    if "max_tokens" in payload and (
                        "max_completion_tokens" in err_low or "max_tokens" in err_low
                    ):
                        payload["max_completion_tokens"] = payload.pop("max_tokens")
                        self._use_max_completion_tokens = True
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "temperature" in payload and "temperature" in err_low:
                        payload.pop("temperature", None)
                        self._dropped_keys.add("temperature")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "reasoning_effort" in payload and (
                        "reasoning" in err_low or "effort" in err_low or payload.get("reasoning_effort") == "none"
                    ):
                        payload.pop("reasoning_effort", None)
                        self._dropped_keys.add("reasoning_effort")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "stream_options" in payload and ("stream_options" in err_low or "include_usage" in err_low):
                        payload.pop("stream_options", None)
                        self._dropped_keys.add("stream_options")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "reasoning_effort" in payload:
                        payload.pop("reasoning_effort", None)
                        self._dropped_keys.add("reasoning_effort")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "stream_options" in payload:
                        payload.pop("stream_options", None)
                        self._dropped_keys.add("stream_options")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if payload.get("stream"):
                        payload.pop("stream", None)
                        self._dropped_keys.add("stream")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "parallel_tool_calls" in payload:
                        payload.pop("parallel_tool_calls", None)
                        self._dropped_keys.add("parallel_tool_calls")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "tool_choice" in payload and payload.get("tool_choice") == "required":
                        payload["tool_choice"] = "auto"
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if "tools" in payload:
                        payload.pop("tools", None)
                        payload.pop("tool_choice", None)
                        self._dropped_keys.add("tools")
                        if response_format_json and "response_format" not in self._dropped_keys:
                            payload["response_format"] = {"type": "json_object"}
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                    if response_format_json and "response_format" in payload:
                        payload.pop("response_format", None)
                        self._dropped_keys.add("response_format")
                        body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                        continue
                last_err = RuntimeError(f"HTTP {e.code} from {self.config.model}: {err_body}")
            except Exception as e:
                last_err = e

            sleep_s = min(2.0 * (2**attempt), 15.0)
            time.sleep(sleep_s)

        raise RuntimeError(f"LLM call failed after {self.config.max_retries} retries: {last_err}")


def estimate_tokens(text: str) -> int:
    """Fast heuristic token count for local context budgeting."""
    if not text:
        return 0
    return max(1, len(text) // 3)


def default_api_from_env(model: str, base_url: str | None = None, api_key: str | None = None) -> LLMConfig:
    bu = base_url or os.environ.get("EVAL_BASE_URL") or "https://api.openai.com/v1"
    ak = api_key or os.environ.get("EVAL_API_KEY") or ""
    if not ak:
        raise ValueError("Missing API key: pass --api-key or set EVAL_API_KEY environment variable.")
    return LLMConfig(model=model, base_url=bu, api_key=ak)
