from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any
from urllib.parse import urlparse

import httpx

from app.brain.events import VALID_LLM_SLOTS, LlmResponse, LlmSlot, ToolCallRequest
from app.config import AppConfig
from app.safety.budget import BudgetExceededError, HourlyBudgetLimiter

logger = logging.getLogger(__name__)

_LOCAL_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
_DEFAULT_GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_DATA_URI_RE = re.compile(r"^data:([^;]+);base64,(.+)$", re.DOTALL)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.IGNORECASE | re.DOTALL)


class LlmError(RuntimeError):
    """Base error raised by MultiSlotLlmClient."""

    def __init__(
        self,
        message: str,
        *,
        slot: str | None = None,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.slot = slot
        self.status_code = status_code


class LlmNotConfiguredError(LlmError):
    """Raised when a requested LLM slot lacks credentials or valid provider settings."""


class LlmBudgetExceededError(LlmError):
    """Raised when a slot exceeds its HourlyBudgetLimiter allowance."""

    def __init__(
        self,
        message: str,
        *,
        slot: str | None = None,
        used: int = 0,
        limit: int = 0,
    ) -> None:
        super().__init__(message, slot=slot)
        self.used = int(used)
        self.limit = int(limit)


class _RetryableHttpError(LlmError):
    """Internal marker for transient status codes eligible for retry."""


def _normalize_slot(slot: str | LlmSlot) -> str:
    if isinstance(slot, LlmSlot):
        return slot.value
    key = str(slot).strip().lower()
    if key not in VALID_LLM_SLOTS:
        raise ValueError(f"Unknown LLM slot '{slot}'. Expected one of {VALID_LLM_SLOTS}.")
    return key


def _is_local_url(url: str) -> bool:
    if not url:
        return False
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in _LOCAL_HOSTS


def _estimate_text_tokens(text: str) -> int:
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    other_count = max(0, len(text) - cjk_count)
    return max(1, int(round(cjk_count * 0.8 + other_count / 4.0)))


def _estimate_messages_tokens(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
) -> int:
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += _estimate_text_tokens(content) + 4
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    if "text" in part:
                        total += _estimate_text_tokens(str(part["text"]))
                    elif "image_url" in part or "inlineData" in part or "inline_data" in part:
                        total += 256
        elif content is not None:
            total += _estimate_text_tokens(str(content))
    if tools:
        total += _estimate_text_tokens(json.dumps(tools, ensure_ascii=False))
    return max(1, total)


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    cleaned = (raw_text or "").strip()
    if not cleaned:
        raise LlmError("LLM returned empty content when a JSON object was expected.")

    candidates: list[str] = [cleaned]
    fence_match = _CODE_FENCE_RE.search(cleaned)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())

    brace_start = cleaned.find("{")
    brace_end = cleaned.rfind("}")
    if brace_start != -1 and brace_end > brace_start:
        candidates.append(cleaned[brace_start : brace_end + 1])

    last_err: Exception | None = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_err = exc
            continue
        if isinstance(parsed, dict):
            return parsed
        last_err = ValueError(f"Expected JSON object, got {type(parsed).__name__}")

    raise LlmError(f"Failed to parse JSON object from LLM response: {last_err}")


def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    if isinstance(raw_args, dict):
        return dict(raw_args)
    if raw_args is None:
        return {}
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if not stripped:
            return {}
        try:
            parsed = json.loads(stripped)
            if isinstance(parsed, dict):
                return parsed
            return {"value": parsed}
        except json.JSONDecodeError:
            return {"_raw": stripped}
    return {"value": raw_args}


def _normalize_openai_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("type") == "function" and isinstance(tool.get("function"), dict):
            normalized.append(tool)
        elif "name" in tool:
            fn: dict[str, Any] = {
                "name": str(tool["name"]),
                "description": str(tool.get("description") or ""),
            }
            if "parameters" in tool:
                fn["parameters"] = tool["parameters"]
            normalized.append({"type": "function", "function": fn})
    return normalized


def _sanitize_gemini_schema(schema: Any) -> Any:
    """Strip JSON Schema keys unsupported by Gemini functionDeclarations."""
    if not isinstance(schema, dict):
        return schema

    unsupported = {"$schema", "additionalProperties", "title", "default", "examples"}
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key in unsupported:
            continue
        if key == "type" and isinstance(value, list):
            non_null = [t for t in value if t != "null"]
            out["type"] = non_null[0] if non_null else "string"
            if "null" in value:
                out["nullable"] = True
        elif key == "properties" and isinstance(value, dict):
            out["properties"] = {
                str(prop_k): _sanitize_gemini_schema(prop_v)
                for prop_k, prop_v in value.items()
            }
        elif key == "items":
            out["items"] = _sanitize_gemini_schema(value)
        else:
            out[key] = value
    return out


def _openai_tools_to_gemini_declarations(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    declarations: list[dict[str, Any]] = []
    for tool in _normalize_openai_tools(tools):
        fn = tool["function"]
        decl: dict[str, Any] = {
            "name": str(fn["name"]),
            "description": str(fn.get("description") or ""),
        }
        if isinstance(fn.get("parameters"), dict):
            decl["parameters"] = _sanitize_gemini_schema(fn["parameters"])
        declarations.append(decl)
    return declarations


def _openai_tool_choice_to_gemini_config(tool_choice: Any) -> dict[str, Any] | None:
    if not tool_choice:
        return None
    if isinstance(tool_choice, str):
        choice = tool_choice.strip().lower()
        if choice == "auto":
            return {"functionCallingConfig": {"mode": "AUTO"}}
        if choice == "none":
            return {"functionCallingConfig": {"mode": "NONE"}}
        if choice in {"required", "any"}:
            return {"functionCallingConfig": {"mode": "ANY"}}
        return {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": [tool_choice.strip()],
            }
        }
    if isinstance(tool_choice, dict):
        fn_name = (
            tool_choice.get("function", {}).get("name")
            if isinstance(tool_choice.get("function"), dict)
            else tool_choice.get("name")
        )
        if fn_name:
            return {
                "functionCallingConfig": {
                    "mode": "ANY",
                    "allowedFunctionNames": [str(fn_name)],
                }
            }
    return None


def _convert_content_to_gemini_parts(content: Any) -> list[dict[str, Any]]:
    parts: list[dict[str, Any]] = []
    if isinstance(content, str):
        if content:
            parts.append({"text": content})
        return parts
    if isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                if item:
                    parts.append({"text": item})
                continue
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").lower()
            if item_type == "text" or ("text" in item and item_type == ""):
                text_val = str(item.get("text") or "")
                if text_val:
                    parts.append({"text": text_val})
            elif item_type == "image_url" or "image_url" in item:
                img_obj = item.get("image_url")
                url = img_obj.get("url", "") if isinstance(img_obj, dict) else str(img_obj or "")
                match = _DATA_URI_RE.match(url.strip())
                if match:
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": match.group(1).strip(),
                                "data": match.group(2).strip(),
                            }
                        }
                    )
                elif url:
                    parts.append({"fileData": {"fileUri": url}})
            elif "inlineData" in item:
                parts.append({"inlineData": item["inlineData"]})
            elif "inline_data" in item:
                raw_inline = item["inline_data"]
                if isinstance(raw_inline, dict):
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": raw_inline.get("mime_type", "image/jpeg"),
                                "data": raw_inline.get("data", ""),
                            }
                        }
                    )
    elif content is not None:
        parts.append({"text": str(content)})
    return parts


def _messages_to_gemini_payload(
    messages: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    system_texts: list[str] = []
    contents: list[dict[str, Any]] = []

    for msg in messages:
        role = str(msg.get("role") or "user").strip().lower()
        content = msg.get("content")
        if role == "system":
            if isinstance(content, str) and content.strip():
                system_texts.append(content.strip())
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get("text"):
                        system_texts.append(str(part["text"]).strip())
            continue

        if role == "tool":
            tool_name = str(msg.get("name") or "tool")
            response_obj: Any = content
            if isinstance(content, str):
                try:
                    response_obj = json.loads(content)
                except json.JSONDecodeError:
                    response_obj = {"result": content}
            if not isinstance(response_obj, dict):
                response_obj = {"result": response_obj}
            contents.append(
                {
                    "role": "user",
                    "parts": [
                        {
                            "functionResponse": {
                                "name": tool_name,
                                "response": response_obj,
                            }
                        }
                    ],
                }
            )
            continue

        gemini_role = "model" if role == "assistant" else "user"
        parts = _convert_content_to_gemini_parts(content)

        if role == "assistant" and isinstance(msg.get("tool_calls"), list):
            for tc in msg["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else tc
                name = str(fn.get("name") or "").strip()
                if not name:
                    continue
                args = _parse_tool_arguments(fn.get("arguments", {}))
                parts.append({"functionCall": {"name": name, "args": args}})

        if parts:
            contents.append({"role": gemini_role, "parts": parts})

    if not contents:
        contents.append({"role": "user", "parts": [{"text": ""}]})

    system_instruction = (
        {"parts": [{"text": "\n\n".join(system_texts)}]}
        if system_texts
        else None
    )
    return system_instruction, contents


def _inject_schema_hint(
    messages: list[dict[str, Any]],
    schema_hint: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    if not schema_hint:
        return [dict(m) for m in messages]
    hint_text = (
        "Respond strictly with a valid JSON object matching this schema hint: "
        + json.dumps(schema_hint, ensure_ascii=False)
    )
    copied = [dict(m) for m in messages]
    for msg in copied:
        if str(msg.get("role") or "").lower() == "system" and isinstance(msg.get("content"), str):
            msg["content"] = f"{msg['content']}\n\n{hint_text}"
            return copied
    copied.insert(0, {"role": "system", "content": hint_text})
    return copied


def _invoke_mock_handler(
    handler: Callable[..., Any],
    *,
    mode: str,
    slot: str,
    messages: list[dict[str, Any]],
    temperature: float,
    max_tokens: int,
    tools: list[dict[str, Any]] | None = None,
    schema_hint: dict[str, Any] | None = None,
    tool_choice: str | None = None,
) -> Any:
    available: dict[str, Any] = {
        "slot": slot,
        "mode": mode,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "tools": tools,
        "schema_hint": schema_hint,
        "tool_choice": tool_choice,
    }
    try:
        sig = inspect.signature(handler)
    except (TypeError, ValueError):
        return handler(messages)

    params = list(sig.parameters.values())
    has_var_keyword = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params)
    has_var_positional = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)

    pos_args: list[Any] = []
    kw_args: dict[str, Any] = {}
    used_keys: set[str] = set()
    unknown_pos_params: list[inspect.Parameter] = []

    for param in params:
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if param.name in available:
            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                pos_args.append(available[param.name])
            else:
                kw_args[param.name] = available[param.name]
            used_keys.add(param.name)
        elif param.default is inspect.Parameter.empty and param.kind in (
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        ):
            unknown_pos_params.append(param)

    if unknown_pos_params:
        fallback_vals: list[Any] = [messages]
        if mode == "tools":
            fallback_vals.append(tools or [])
        elif mode == "json":
            fallback_vals.append(schema_hint)
        for idx, param in enumerate(unknown_pos_params):
            val = fallback_vals[idx] if idx < len(fallback_vals) else None
            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                pos_args.append(val)
            else:
                kw_args[param.name] = val

    if has_var_keyword:
        for key, value in available.items():
            if key not in used_keys:
                kw_args[key] = value
    elif has_var_positional and not pos_args and not kw_args:
        pos_args.append(messages)

    return handler(*pos_args, **kw_args)


class MultiSlotLlmClient:
    """Unified async multi-slot LLM client supporting OpenAI-compatible and native Gemini APIs."""

    def __init__(
        self,
        config: AppConfig,
        *,
        budget_limiter: HourlyBudgetLimiter | None = None,
        http_client: httpx.AsyncClient | None = None,
        timeout_sec: float = 30.0,
        max_retries: int = 2,
        mock_handlers: dict[str, Callable[..., Any]] | None = None,
        retry_base_delay_sec: float = 0.25,
    ) -> None:
        self.config = config
        safety_cfg = config.safety if isinstance(config.safety, dict) else {}
        budget_cfg = safety_cfg.get("budget") if isinstance(safety_cfg.get("budget"), dict) else None
        self.budget_limiter: HourlyBudgetLimiter = (
            budget_limiter if budget_limiter is not None else HourlyBudgetLimiter(budget_cfg)
        )
        self._http_client: httpx.AsyncClient | None = http_client
        self._owns_http_client: bool = http_client is None
        self.timeout_sec: float = max(0.01, float(timeout_sec))
        self.max_retries: int = max(0, int(max_retries))
        self._retry_base_delay_sec: float = max(0.0, float(retry_base_delay_sec))
        self._mock_handlers: dict[str, Callable[..., Any]] = {}

        if mock_handlers:
            for slot_key, handler in mock_handlers.items():
                self.set_mock_handler(slot_key, handler)

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http_client is None:
            self._http_client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout_sec))
            self._owns_http_client = True
        return self._http_client

    def set_mock_handler(self, slot: str | LlmSlot, handler: Callable[..., Any]) -> None:
        slot_name = _normalize_slot(slot)
        self._mock_handlers[slot_name] = handler

    def clear_mock_handlers(self) -> None:
        self._mock_handlers.clear()

    def get_slot_config(self, slot: str | LlmSlot) -> dict[str, Any]:
        slot_name = _normalize_slot(slot)
        llm_cfg = self.config.llm if isinstance(self.config.llm, dict) else {}
        providers = llm_cfg.get("providers") if isinstance(llm_cfg.get("providers"), dict) else {}
        slots = llm_cfg.get("slots") if isinstance(llm_cfg.get("slots"), dict) else {}

        slot_entry = slots.get(slot_name) if isinstance(slots.get(slot_name), dict) else {}
        provider_name = str(slot_entry.get("provider") or "").strip()
        provider_entry = (
            providers.get(provider_name)
            if provider_name and isinstance(providers.get(provider_name), dict)
            else {}
        )

        provider_type = str(provider_entry.get("type") or "").strip().lower()
        base_url = str(provider_entry.get("base_url") or "").strip()
        api_key = str(provider_entry.get("api_key") or "").strip()
        model = str(slot_entry.get("model") or "").strip()

        raw_temp = slot_entry.get("temperature", 0.7)
        try:
            temperature = float(raw_temp) if raw_temp is not None else 0.7
        except (TypeError, ValueError):
            temperature = 0.7

        raw_max_tokens = slot_entry.get("max_tokens", 400)
        try:
            max_tokens = max(1, int(raw_max_tokens)) if raw_max_tokens is not None else 400
        except (TypeError, ValueError):
            max_tokens = 400

        return {
            "slot": slot_name,
            "provider": provider_name,
            "provider_type": provider_type,
            "base_url": base_url,
            "api_key": api_key,
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

    def is_slot_configured(self, slot: str | LlmSlot) -> bool:
        slot_name = _normalize_slot(slot)
        if slot_name in self._mock_handlers:
            return True
        cfg = self.get_slot_config(slot_name)
        provider_type = cfg["provider_type"]
        if provider_type not in {"openai_compatible", "gemini"}:
            return False
        if not cfg["model"]:
            return False
        if cfg["api_key"]:
            return True
        if provider_type == "openai_compatible" and _is_local_url(cfg["base_url"]):
            return True
        return False

    def get_slots_summary(self) -> dict[str, dict[str, Any]]:
        summary: dict[str, dict[str, Any]] = {}
        for slot in VALID_LLM_SLOTS:
            cfg = self.get_slot_config(slot)
            summary[slot] = {
                "provider": cfg["provider"] or ("mock" if slot in self._mock_handlers else ""),
                "model": cfg["model"] or ("mock" if slot in self._mock_handlers else ""),
                "configured": self.is_slot_configured(slot),
            }
        return summary

    def _require_configured(self, slot_name: str) -> dict[str, Any]:
        if not self.is_slot_configured(slot_name):
            cfg = self.get_slot_config(slot_name)
            raise LlmNotConfiguredError(
                f"LLM slot '{slot_name}' is not configured (provider='{cfg['provider']}', "
                f"type='{cfg['provider_type']}', model='{cfg['model']}').",
                slot=slot_name,
            )
        return self.get_slot_config(slot_name)

    async def _consume_budget(self, slot_name: str, tokens_est: int) -> None:
        try:
            await self.budget_limiter.consume(slot_name, tokens_est=tokens_est)
        except BudgetExceededError as exc:
            raise LlmBudgetExceededError(
                str(exc),
                slot=exc.slot,
                used=exc.used,
                limit=exc.limit,
            ) from exc

    def _openai_url(self, cfg: dict[str, Any]) -> str:
        base = (cfg["base_url"] or _DEFAULT_OPENAI_BASE_URL).rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _openai_headers(self, cfg: dict[str, Any]) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = f"Bearer {cfg['api_key']}"
        return headers

    def _gemini_url(self, cfg: dict[str, Any], *, streaming: bool) -> str:
        base = (cfg["base_url"] or _DEFAULT_GEMINI_BASE_URL).rstrip("/")
        model = cfg["model"]
        if streaming:
            return f"{base}/models/{model}:streamGenerateContent?alt=sse"
        return f"{base}/models/{model}:generateContent"

    def _gemini_headers(self, cfg: dict[str, Any]) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["x-goog-api-key"] = cfg["api_key"]
        return headers

    async def _post_json_with_retries(
        self,
        slot_name: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        client = self._get_http_client()
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            try:
                response = await asyncio.wait_for(
                    client.post(url, headers=headers, json=payload, timeout=self.timeout_sec),
                    timeout=self.timeout_sec,
                )
                status = response.status_code
                if status in _RETRYABLE_STATUS_CODES:
                    body_preview = response.text[:300]
                    raise _RetryableHttpError(
                        f"Transient LLM HTTP {status} for slot '{slot_name}': {body_preview}",
                        slot=slot_name,
                        status_code=status,
                    )
                if status >= 400:
                    body_preview = response.text[:300]
                    raise LlmError(
                        f"LLM HTTP {status} for slot '{slot_name}': {body_preview}",
                        slot=slot_name,
                        status_code=status,
                    )
                try:
                    data = response.json()
                except ValueError as exc:
                    raise LlmError(
                        f"Invalid JSON response from LLM for slot '{slot_name}': {exc}",
                        slot=slot_name,
                        status_code=status,
                    ) from exc
                if not isinstance(data, dict):
                    raise LlmError(
                        f"Unexpected non-object JSON payload from LLM for slot '{slot_name}'.",
                        slot=slot_name,
                        status_code=status,
                    )
                return data
            except (
                _RetryableHttpError,
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
                TimeoutError,
            ) as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    break
                delay = min(8.0, self._retry_base_delay_sec * (2**attempt))
                if delay > 0:
                    await asyncio.sleep(delay)
            except LlmError:
                raise
            except httpx.HTTPError as exc:
                raise LlmError(
                    f"LLM HTTP error for slot '{slot_name}': {exc}",
                    slot=slot_name,
                ) from exc

        if isinstance(last_exc, LlmError):
            raise LlmError(
                str(last_exc),
                slot=slot_name,
                status_code=last_exc.status_code,
            ) from last_exc
        raise LlmError(
            f"LLM request failed for slot '{slot_name}' after {self.max_retries + 1} attempts: {last_exc}",
            slot=slot_name,
        ) from last_exc

    async def _stream_sse_with_retries(
        self,
        slot_name: str,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        parser: Callable[[dict[str, Any]], list[str]],
    ) -> AsyncIterator[str]:
        client = self._get_http_client()
        last_exc: Exception | None = None

        for attempt in range(self.max_retries + 1):
            emitted_any = False
            try:
                stream_cm = client.stream(
                    "POST",
                    url,
                    headers=headers,
                    json=payload,
                    timeout=self.timeout_sec,
                )
                response = await asyncio.wait_for(
                    stream_cm.__aenter__(),
                    timeout=self.timeout_sec,
                )
                try:
                    status = response.status_code
                    if status in _RETRYABLE_STATUS_CODES:
                        raw_body = await asyncio.wait_for(response.aread(), timeout=self.timeout_sec)
                        preview = raw_body.decode("utf-8", errors="replace")[:300]
                        raise _RetryableHttpError(
                            f"Transient LLM stream HTTP {status} for slot '{slot_name}': {preview}",
                            slot=slot_name,
                            status_code=status,
                        )
                    if status >= 400:
                        raw_body = await asyncio.wait_for(response.aread(), timeout=self.timeout_sec)
                        preview = raw_body.decode("utf-8", errors="replace")[:300]
                        raise LlmError(
                            f"LLM stream HTTP {status} for slot '{slot_name}': {preview}",
                            slot=slot_name,
                            status_code=status,
                        )

                    line_iter = response.aiter_lines()
                    while True:
                        try:
                            line = await asyncio.wait_for(
                                line_iter.__anext__(),
                                timeout=self.timeout_sec,
                            )
                        except StopAsyncIteration:
                            break
                        stripped = line.strip()
                        if not stripped or stripped.startswith(":"):
                            continue
                        if not stripped.startswith("data:"):
                            continue
                        data_str = stripped[5:].strip()
                        if not data_str or data_str == "[DONE]":
                            if data_str == "[DONE]":
                                break
                            continue
                        try:
                            event_obj = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(event_obj, dict):
                            continue
                        for piece in parser(event_obj):
                            if piece:
                                emitted_any = True
                                yield piece
                finally:
                    await stream_cm.__aexit__(None, None, None)
                return
            except (
                _RetryableHttpError,
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
                TimeoutError,
            ) as exc:
                last_exc = exc
                if emitted_any or attempt >= self.max_retries:
                    break
                delay = min(8.0, self._retry_base_delay_sec * (2**attempt))
                if delay > 0:
                    await asyncio.sleep(delay)
            except LlmError:
                raise
            except httpx.HTTPError as exc:
                raise LlmError(
                    f"LLM stream HTTP error for slot '{slot_name}': {exc}",
                    slot=slot_name,
                ) from exc

        if isinstance(last_exc, LlmError):
            raise LlmError(
                str(last_exc),
                slot=slot_name,
                status_code=last_exc.status_code,
            ) from last_exc
        raise LlmError(
            f"LLM stream failed for slot '{slot_name}' after {self.max_retries + 1} attempts: {last_exc}",
            slot=slot_name,
        ) from last_exc

    @staticmethod
    def _parse_openai_sse_event(event: dict[str, Any]) -> list[str]:
        choices = event.get("choices")
        if not isinstance(choices, list) or not choices:
            return []
        delta = choices[0].get("delta") if isinstance(choices[0], dict) else None
        if not isinstance(delta, dict):
            return []
        text = delta.get("content")
        return [text] if isinstance(text, str) and text else []

    @staticmethod
    def _parse_gemini_sse_event(event: dict[str, Any]) -> list[str]:
        candidates = event.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            return []
        content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
        parts = content.get("parts") if isinstance(content, dict) else None
        if not isinstance(parts, list):
            return []
        texts: list[str] = []
        for part in parts:
            if isinstance(part, dict) and not part.get("thought"):
                text = part.get("text")
                if isinstance(text, str) and text:
                    texts.append(text)
        return texts

    def _parse_openai_response(
        self,
        data: dict[str, Any],
        *,
        slot_name: str,
        cfg: dict[str, Any],
        prompt_tokens: int,
    ) -> LlmResponse:
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmError(
                f"OpenAI-compatible response missing 'choices' for slot '{slot_name}'.",
                slot=slot_name,
            )
        message = choices[0].get("message") if isinstance(choices[0], dict) else {}
        if not isinstance(message, dict):
            message = {}

        content = str(message.get("content") or "")
        tool_calls: list[ToolCallRequest] = []
        raw_calls = message.get("tool_calls")
        if isinstance(raw_calls, list):
            for idx, tc in enumerate(raw_calls):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                name = str(fn.get("name") or tc.get("name") or "").strip()
                if not name:
                    continue
                call_id = str(tc.get("id") or f"call_{idx}_{uuid.uuid4().hex[:8]}")
                args = _parse_tool_arguments(fn.get("arguments", tc.get("arguments", {})))
                tool_calls.append(ToolCallRequest(id=call_id, name=name, arguments=args))

        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        completion_tokens = usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")
        if isinstance(completion_tokens, int) and completion_tokens >= 0:
            extra_tokens = completion_tokens
        else:
            extra_tokens = _estimate_text_tokens(content) + sum(
                _estimate_text_tokens(json.dumps(tc.arguments, ensure_ascii=False))
                for tc in tool_calls
            )
        if isinstance(total_tokens, int) and total_tokens > 0:
            tokens_est = total_tokens
        else:
            tokens_est = prompt_tokens + extra_tokens

        if extra_tokens > 0:
            self.budget_limiter.record_tokens(slot_name, extra_tokens)

        return LlmResponse(
            content=content,
            slot=slot_name,
            provider=cfg["provider"] or "openai_compatible",
            model=cfg["model"],
            tool_calls=tool_calls,
            tokens_est=tokens_est,
            raw=data,
        )

    def _parse_gemini_response(
        self,
        data: dict[str, Any],
        *,
        slot_name: str,
        cfg: dict[str, Any],
        prompt_tokens: int,
    ) -> LlmResponse:
        candidates = data.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            raise LlmError(
                f"Gemini response missing 'candidates' for slot '{slot_name}'.",
                slot=slot_name,
            )
        content_obj = candidates[0].get("content") if isinstance(candidates[0], dict) else {}
        parts = content_obj.get("parts") if isinstance(content_obj, dict) else []
        if not isinstance(parts, list):
            parts = []

        text_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for idx, part in enumerate(parts):
            if not isinstance(part, dict):
                continue
            if "text" in part and not part.get("thought"):
                text_val = part.get("text")
                if isinstance(text_val, str) and text_val:
                    text_parts.append(text_val)
            if "functionCall" in part and isinstance(part["functionCall"], dict):
                fc = part["functionCall"]
                name = str(fc.get("name") or "").strip()
                if not name:
                    continue
                call_id = str(fc.get("id") or f"gemini_call_{idx}_{uuid.uuid4().hex[:8]}")
                args = _parse_tool_arguments(fc.get("args", {}))
                tool_calls.append(ToolCallRequest(id=call_id, name=name, arguments=args))

        content = "".join(text_parts)
        usage = data.get("usageMetadata") if isinstance(data.get("usageMetadata"), dict) else {}
        cand_tokens = usage.get("candidatesTokenCount")
        total_tokens = usage.get("totalTokenCount")
        if isinstance(cand_tokens, int) and cand_tokens >= 0:
            extra_tokens = cand_tokens
        else:
            extra_tokens = _estimate_text_tokens(content) + sum(
                _estimate_text_tokens(json.dumps(tc.arguments, ensure_ascii=False))
                for tc in tool_calls
            )
        if isinstance(total_tokens, int) and total_tokens > 0:
            tokens_est = total_tokens
        else:
            tokens_est = prompt_tokens + extra_tokens

        if extra_tokens > 0:
            self.budget_limiter.record_tokens(slot_name, extra_tokens)

        return LlmResponse(
            content=content,
            slot=slot_name,
            provider=cfg["provider"] or "gemini",
            model=cfg["model"],
            tool_calls=tool_calls,
            tokens_est=tokens_est,
            raw=data,
        )

    async def stream_chat(
        self,
        slot: str | LlmSlot,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        slot_name = _normalize_slot(slot)
        cfg = self._require_configured(slot_name)
        temp = cfg["temperature"] if temperature is None else float(temperature)
        max_tok = cfg["max_tokens"] if max_tokens is None else max(1, int(max_tokens))

        prompt_tokens = _estimate_messages_tokens(messages)
        await self._consume_budget(slot_name, prompt_tokens)

        collected: list[str] = []
        try:
            if slot_name in self._mock_handlers:
                handler = self._mock_handlers[slot_name]
                result = _invoke_mock_handler(
                    handler,
                    mode="stream",
                    slot=slot_name,
                    messages=messages,
                    temperature=temp,
                    max_tokens=max_tok,
                )
                if inspect.isawaitable(result):
                    result = await result

                if hasattr(result, "__aiter__"):
                    async for chunk in result:
                        piece = str(chunk)
                        if piece:
                            collected.append(piece)
                            yield piece
                elif isinstance(result, str):
                    if result:
                        collected.append(result)
                        yield result
                elif isinstance(result, LlmResponse):
                    if result.content:
                        collected.append(result.content)
                        yield result.content
                elif isinstance(result, Iterable):
                    for chunk in result:
                        piece = str(chunk)
                        if piece:
                            collected.append(piece)
                            yield piece
                return

            provider_type = cfg["provider_type"]
            if provider_type == "openai_compatible":
                payload = {
                    "model": cfg["model"],
                    "messages": messages,
                    "temperature": temp,
                    "max_tokens": max_tok,
                    "stream": True,
                }
                async for piece in self._stream_sse_with_retries(
                    slot_name,
                    self._openai_url(cfg),
                    self._openai_headers(cfg),
                    payload,
                    self._parse_openai_sse_event,
                ):
                    collected.append(piece)
                    yield piece
            elif provider_type == "gemini":
                system_instruction, contents = _messages_to_gemini_payload(messages)
                payload = {
                    "contents": contents,
                    "generationConfig": {
                        "temperature": temp,
                        "maxOutputTokens": max_tok,
                    },
                }
                if system_instruction is not None:
                    payload["systemInstruction"] = system_instruction

                async for piece in self._stream_sse_with_retries(
                    slot_name,
                    self._gemini_url(cfg, streaming=True),
                    self._gemini_headers(cfg),
                    payload,
                    self._parse_gemini_sse_event,
                ):
                    collected.append(piece)
                    yield piece
            else:
                raise LlmNotConfiguredError(
                    f"Unsupported provider type '{provider_type}' for slot '{slot_name}'.",
                    slot=slot_name,
                )
        finally:
            if collected:
                completion_tokens = _estimate_text_tokens("".join(collected))
                if completion_tokens > 0:
                    self.budget_limiter.record_tokens(slot_name, completion_tokens)

    async def complete_json(
        self,
        slot: str | LlmSlot,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        schema_hint: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        slot_name = _normalize_slot(slot)
        cfg = self._require_configured(slot_name)
        temp = cfg["temperature"] if temperature is None else float(temperature)
        max_tok = cfg["max_tokens"] if max_tokens is None else max(1, int(max_tokens))

        effective_messages = _inject_schema_hint(messages, schema_hint)
        prompt_tokens = _estimate_messages_tokens(effective_messages)
        await self._consume_budget(slot_name, prompt_tokens)

        if slot_name in self._mock_handlers:
            handler = self._mock_handlers[slot_name]
            result = _invoke_mock_handler(
                handler,
                mode="json",
                slot=slot_name,
                messages=effective_messages,
                temperature=temp,
                max_tokens=max_tok,
                schema_hint=schema_hint,
            )
            if inspect.isawaitable(result):
                result = await result
            if isinstance(result, dict):
                self.budget_limiter.record_tokens(
                    slot_name,
                    _estimate_text_tokens(json.dumps(result, ensure_ascii=False)),
                )
                return result
            if isinstance(result, LlmResponse):
                parsed = _parse_json_object(result.content)
                self.budget_limiter.record_tokens(slot_name, _estimate_text_tokens(result.content))
                return parsed
            if isinstance(result, str):
                parsed = _parse_json_object(result)
                self.budget_limiter.record_tokens(slot_name, _estimate_text_tokens(result))
                return parsed
            raise LlmError(
                f"Mock handler for slot '{slot_name}' returned unsupported JSON type: {type(result).__name__}",
                slot=slot_name,
            )

        provider_type = cfg["provider_type"]
        if provider_type == "openai_compatible":
            payload = {
                "model": cfg["model"],
                "messages": effective_messages,
                "temperature": temp,
                "max_tokens": max_tok,
                "stream": False,
                "response_format": {"type": "json_object"},
            }
            data = await self._post_json_with_retries(
                slot_name,
                self._openai_url(cfg),
                self._openai_headers(cfg),
                payload,
            )
            response = self._parse_openai_response(
                data,
                slot_name=slot_name,
                cfg=cfg,
                prompt_tokens=prompt_tokens,
            )
            return _parse_json_object(response.content)

        if provider_type == "gemini":
            system_instruction, contents = _messages_to_gemini_payload(effective_messages)
            payload = {
                "contents": contents,
                "generationConfig": {
                    "temperature": temp,
                    "maxOutputTokens": max_tok,
                    "responseMimeType": "application/json",
                },
            }
            if system_instruction is not None:
                payload["systemInstruction"] = system_instruction

            data = await self._post_json_with_retries(
                slot_name,
                self._gemini_url(cfg, streaming=False),
                self._gemini_headers(cfg),
                payload,
            )
            response = self._parse_gemini_response(
                data,
                slot_name=slot_name,
                cfg=cfg,
                prompt_tokens=prompt_tokens,
            )
            return _parse_json_object(response.content)

        raise LlmNotConfiguredError(
            f"Unsupported provider type '{provider_type}' for slot '{slot_name}'.",
            slot=slot_name,
        )

    async def complete_with_tools(
        self,
        slot: str | LlmSlot,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tool_choice: str = "auto",
    ) -> LlmResponse:
        slot_name = _normalize_slot(slot)
        cfg = self._require_configured(slot_name)
        temp = cfg["temperature"] if temperature is None else float(temperature)
        max_tok = cfg["max_tokens"] if max_tokens is None else max(1, int(max_tokens))

        prompt_tokens = _estimate_messages_tokens(messages, tools)
        await self._consume_budget(slot_name, prompt_tokens)

        if slot_name in self._mock_handlers:
            handler = self._mock_handlers[slot_name]
            result = _invoke_mock_handler(
                handler,
                mode="tools",
                slot=slot_name,
                messages=messages,
                temperature=temp,
                max_tokens=max_tok,
                tools=tools,
                tool_choice=tool_choice,
            )
            if inspect.isawaitable(result):
                result = await result

            if isinstance(result, LlmResponse):
                completion_tokens = _estimate_text_tokens(result.content) + sum(
                    _estimate_text_tokens(json.dumps(tc.arguments, ensure_ascii=False))
                    for tc in result.tool_calls
                )
                if completion_tokens > 0:
                    self.budget_limiter.record_tokens(slot_name, completion_tokens)
                return result
            if isinstance(result, dict):
                raw_calls = result.get("tool_calls") or []
                parsed_calls: list[ToolCallRequest] = []
                for idx, item in enumerate(raw_calls):
                    if isinstance(item, ToolCallRequest):
                        parsed_calls.append(item)
                    elif isinstance(item, dict):
                        fn = item.get("function") if isinstance(item.get("function"), dict) else item
                        name = str(fn.get("name") or "").strip()
                        if not name:
                            continue
                        call_id = str(item.get("id") or f"mock_call_{idx}_{uuid.uuid4().hex[:8]}")
                        args = _parse_tool_arguments(fn.get("arguments", fn.get("args", {})))
                        parsed_calls.append(ToolCallRequest(id=call_id, name=name, arguments=args))
                content = str(result.get("content") or "")
                completion_tokens = _estimate_text_tokens(content) + sum(
                    _estimate_text_tokens(json.dumps(tc.arguments, ensure_ascii=False))
                    for tc in parsed_calls
                )
                if completion_tokens > 0:
                    self.budget_limiter.record_tokens(slot_name, completion_tokens)
                return LlmResponse(
                    content=content,
                    slot=slot_name,
                    provider=cfg["provider"] or "mock",
                    model=cfg["model"] or "mock",
                    tool_calls=parsed_calls,
                    tokens_est=prompt_tokens + completion_tokens,
                    raw=result,
                )
            if isinstance(result, str):
                completion_tokens = _estimate_text_tokens(result)
                if completion_tokens > 0:
                    self.budget_limiter.record_tokens(slot_name, completion_tokens)
                return LlmResponse(
                    content=result,
                    slot=slot_name,
                    provider=cfg["provider"] or "mock",
                    model=cfg["model"] or "mock",
                    tool_calls=[],
                    tokens_est=prompt_tokens + completion_tokens,
                    raw=None,
                )
            raise LlmError(
                f"Mock handler for slot '{slot_name}' returned unsupported type: {type(result).__name__}",
                slot=slot_name,
            )

        provider_type = cfg["provider_type"]
        if provider_type == "openai_compatible":
            payload: dict[str, Any] = {
                "model": cfg["model"],
                "messages": messages,
                "temperature": temp,
                "max_tokens": max_tok,
                "stream": False,
            }
            normalized_tools = _normalize_openai_tools(tools)
            if normalized_tools:
                payload["tools"] = normalized_tools
                if tool_choice:
                    payload["tool_choice"] = tool_choice

            data = await self._post_json_with_retries(
                slot_name,
                self._openai_url(cfg),
                self._openai_headers(cfg),
                payload,
            )
            return self._parse_openai_response(
                data,
                slot_name=slot_name,
                cfg=cfg,
                prompt_tokens=prompt_tokens,
            )

        if provider_type == "gemini":
            system_instruction, contents = _messages_to_gemini_payload(messages)
            payload = {
                "contents": contents,
                "generationConfig": {
                    "temperature": temp,
                    "maxOutputTokens": max_tok,
                },
            }
            if system_instruction is not None:
                payload["systemInstruction"] = system_instruction

            declarations = _openai_tools_to_gemini_declarations(tools)
            if declarations:
                payload["tools"] = [{"functionDeclarations": declarations}]
                tool_cfg = _openai_tool_choice_to_gemini_config(tool_choice)
                if tool_cfg is not None:
                    payload["toolConfig"] = tool_cfg

            data = await self._post_json_with_retries(
                slot_name,
                self._gemini_url(cfg, streaming=False),
                self._gemini_headers(cfg),
                payload,
            )
            return self._parse_gemini_response(
                data,
                slot_name=slot_name,
                cfg=cfg,
                prompt_tokens=prompt_tokens,
            )

        raise LlmNotConfiguredError(
            f"Unsupported provider type '{provider_type}' for slot '{slot_name}'.",
            slot=slot_name,
        )

    async def close(self) -> None:
        if self._http_client is not None and self._owns_http_client:
            await self._http_client.aclose()
            self._http_client = None
