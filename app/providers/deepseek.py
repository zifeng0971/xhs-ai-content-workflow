from __future__ import annotations

import json
import re
import time
from typing import Any, Optional

import requests

from app.config import Settings, get_settings, normalize_deepseek_model_name
from app.providers.llm_base import LLMProvider

DEEPSEEK_STABILITY_ADVICE = (
    "Suggestion: DeepSeek response did not complete reliably. Try generating one item with --only, "
    "set DEEPSEEK_USE_RESPONSE_FORMAT=false, clear QUIZ_GENERATION_MAX_TOKENS, "
    "increase DEEPSEEK_REQUEST_TIMEOUT_SECONDS, or temporarily set DEEPSEEK_THINKING_ENABLED=false "
    "if the plan stage keeps timing out."
)


class DeepSeekProvider(LLMProvider):
    def __init__(self, settings: Optional[Settings] = None, model: Optional[str] = None) -> None:
        self.settings = settings or get_settings()
        self.configured_model = model or self.settings.deepseek_model_fast
        self.model = normalize_deepseek_model_name(self.configured_model)
        self.timeout_seconds = int(getattr(self.settings, "deepseek_request_timeout_seconds", 180) or 180)
        self.retry_count = max(0, int(getattr(self.settings, "deepseek_request_retry_count", 2) or 0))
        self.streaming_enabled = bool(getattr(self.settings, "deepseek_use_streaming", False))
        self.use_response_format = bool(getattr(self.settings, "deepseek_use_response_format", True))
        self.thinking_enabled = bool(getattr(self.settings, "deepseek_thinking_enabled", True))
        self.reasoning_effort = str(getattr(self.settings, "deepseek_reasoning_effort", "") or "").strip()
        self.last_usage: dict[str, Any] | None = None
        self.last_response_chars = 0
        self.last_request_config: dict[str, Any] = {}

    def generate_json(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        stage: str | None = None,
        agent: str | None = None,
        batch_index: int | None = None,
    ) -> dict[str, Any]:
        self.settings.require_deepseek()
        base_url = self.settings.deepseek_base_url.rstrip("/")
        endpoint_path = "/chat/completions"
        payload = {
            "model": self.model,
            "temperature": temperature,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.use_response_format:
            payload["response_format"] = {"type": "json_object"}
        if self.thinking_enabled:
            payload["thinking"] = {"type": "enabled"}
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        prompt_chars = len(system_prompt) + len(user_prompt)
        max_tokens_in_payload = "max_tokens" in payload
        response_format_in_payload = "response_format" in payload
        self.last_request_config = {
            "stage": stage or "",
            "agent": agent or "",
            "batch_index": batch_index,
            "model": self.model,
            "streaming_enabled": self.streaming_enabled,
            "response_format_in_payload": response_format_in_payload,
            "max_tokens_in_payload": max_tokens_in_payload,
            "timeout_seconds": self.timeout_seconds,
            "retry_count": 0,
            "prompt_chars": prompt_chars,
        }
        print(
            "[LLM][deepseek][request] "
            f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} "
            f"model={self.model} base_url={base_url} requested_max_tokens={max_tokens} "
            f"streaming_enabled={str(self.streaming_enabled).lower()} "
            f"max_tokens={max_tokens} max_tokens_in_payload={str(max_tokens_in_payload).lower()} "
            f"timeout_seconds={self.timeout_seconds} retry_count=0 max_retry_count={self.retry_count} "
            f"thinking_enabled={str(self.thinking_enabled).lower()} reasoning_effort={self.reasoning_effort or 'none'} "
            f"messages_count={len(payload['messages'])} prompt_chars={prompt_chars} "
            f"response_format={str(response_format_in_payload).lower()} "
            f"response_format_in_payload={str(response_format_in_payload).lower()} "
            f"payload_keys={list(payload.keys())}"
        )
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }
        if self.streaming_enabled:
            return self._generate_json_streaming(
                base_url=base_url,
                endpoint_path=endpoint_path,
                headers=headers,
                payload=payload,
                prompt_chars=prompt_chars,
                requested_max_tokens=max_tokens,
                stage=stage,
                agent=agent,
                batch_index=batch_index,
                retry_count=0,
            )
        response = None
        for attempt in range(self.retry_count + 1):
            self.last_request_config["retry_count"] = attempt
            try:
                response = requests.post(
                    f"{base_url}{endpoint_path}",
                    headers=headers,
                    json=payload,
                    timeout=self.timeout_seconds,
                )
                if not response.ok:
                    raise RuntimeError(
                        _http_error_message(
                            response=response,
                            model=self.model,
                            base_url=base_url,
                            endpoint_path=endpoint_path,
                            requested_max_tokens=max_tokens,
                            prompt_chars=prompt_chars,
                            payload=payload,
                            streaming_enabled=self.streaming_enabled,
                            stage=stage,
                            agent=agent,
                            batch_index=batch_index,
                            retry_count=attempt,
                        )
                    )
                break
            except requests.RequestException as exc:
                if "response ended prematurely" in str(exc).lower():
                    if attempt < self.retry_count:
                        print(
                            "[LLM][deepseek][retry] "
                            f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={attempt + 1} "
                            f"streaming_enabled={str(self.streaming_enabled).lower()} "
                            f"response_format_in_payload={str(response_format_in_payload).lower()} "
                            f"max_tokens_in_payload={str(max_tokens_in_payload).lower()} "
                            f"timeout_seconds={self.timeout_seconds} reason=Response ended prematurely"
                        )
                        time.sleep(min(2 * (attempt + 1), 5))
                        continue
                    raise RuntimeError(
                        f"DeepSeek response ended prematurely: {exc} "
                        f"{_request_debug_context(payload=payload, model=self.model, base_url=base_url, endpoint_path=endpoint_path, requested_max_tokens=max_tokens, prompt_chars=prompt_chars, timeout_seconds=self.timeout_seconds, streaming_enabled=self.streaming_enabled, stage=stage, agent=agent, batch_index=batch_index, retry_count=attempt)}"
                        f"{_deepseek_stability_advice(exc)}"
                    ) from exc
                if attempt < self.retry_count:
                    print(
                        "[LLM][deepseek][retry] "
                        f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={attempt + 1} "
                        f"streaming_enabled={str(self.streaming_enabled).lower()} "
                        f"response_format_in_payload={str(response_format_in_payload).lower()} "
                        f"max_tokens_in_payload={str(max_tokens_in_payload).lower()} "
                        f"timeout_seconds={self.timeout_seconds} reason={type(exc).__name__}: {exc}"
                    )
                    time.sleep(min(2 * (attempt + 1), 5))
                    continue
                raise RuntimeError(
                    "DeepSeek request failed: "
                    f"{exc} model={self.model} base_url={base_url} endpoint_path={endpoint_path} "
                    f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={attempt} "
                    f"streaming_enabled={str(self.streaming_enabled).lower()} "
                    f"requested_max_tokens={max_tokens} max_tokens_in_payload={str(max_tokens_in_payload).lower()} "
                    f"timeout_seconds={self.timeout_seconds} "
                    f"thinking_enabled={str(self.thinking_enabled).lower()} reasoning_effort={self.reasoning_effort or 'none'} "
                    f"prompt_chars={prompt_chars} payload_keys={list(payload.keys())} "
                    f"response_format={str(response_format_in_payload).lower()} "
                    f"response_format_in_payload={str(response_format_in_payload).lower()}"
                    f"{_deepseek_stability_advice(exc)}"
                ) from exc
        if response is None:
            raise RuntimeError("DeepSeek request failed before receiving a response.")

        try:
            data = response.json()
            content = data["choices"][0]["message"]["content"]
            parsed = parse_json_content(content)
        except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError("DeepSeek response was not valid JSON chat content.") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("DeepSeek JSON response must be an object.")
        self.last_usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
        self.last_response_chars = len(content)
        return parsed

    def _generate_json_streaming(
        self,
        *,
        base_url: str,
        endpoint_path: str,
        headers: dict[str, str],
        payload: dict[str, Any],
        prompt_chars: int,
        requested_max_tokens: int | None,
        stage: str | None,
        agent: str | None,
        batch_index: int | None,
        retry_count: int,
    ) -> dict[str, Any]:
        stream_payload = dict(payload)
        stream_payload["stream"] = True
        print(
            "[LLM][deepseek][stream_retry] "
            f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={retry_count} "
            f"model={self.model} base_url={base_url} streaming_enabled={str(self.streaming_enabled).lower()} timeout_seconds={self.timeout_seconds} "
            f"response_format_in_payload={str('response_format' in stream_payload).lower()} max_tokens_in_payload={str('max_tokens' in stream_payload).lower()} "
            f"requested_max_tokens={requested_max_tokens} prompt_chars={prompt_chars}"
        )
        try:
            response = requests.post(
                f"{base_url}{endpoint_path}",
                headers=headers,
                json=stream_payload,
                timeout=self.timeout_seconds,
                stream=True,
            )
            if not response.ok:
                raise RuntimeError(
                    _http_error_message(
                        response=response,
                        model=self.model,
                        base_url=base_url,
                        endpoint_path=endpoint_path,
                        requested_max_tokens=requested_max_tokens,
                        prompt_chars=prompt_chars,
                        payload=stream_payload,
                        streaming_enabled=self.streaming_enabled,
                        stage=stage,
                        agent=agent,
                        batch_index=batch_index,
                        retry_count=retry_count,
                    )
                )
            content_parts: list[str] = []
            usage: dict[str, Any] | None = None
            for raw_line in response.iter_lines(decode_unicode=True):
                if not raw_line:
                    continue
                line = raw_line.strip()
                if not line.startswith("data:"):
                    continue
                data_text = line[5:].strip()
                if data_text == "[DONE]":
                    break
                chunk = json.loads(data_text)
                if isinstance(chunk.get("usage"), dict):
                    usage = chunk["usage"]
                choices = chunk.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        content_parts.append(content)
            content = "".join(content_parts)
            parsed = parse_json_content(content)
        except requests.RequestException as exc:
            raise RuntimeError(
                f"DeepSeek streaming request failed: {exc} "
                f"{_request_debug_context(payload=stream_payload, model=self.model, base_url=base_url, endpoint_path=endpoint_path, requested_max_tokens=requested_max_tokens, prompt_chars=prompt_chars, timeout_seconds=self.timeout_seconds, streaming_enabled=self.streaming_enabled, stage=stage, agent=agent, batch_index=batch_index, retry_count=retry_count)}"
                f"{_deepseek_stability_advice(exc)}"
            ) from exc
        except (ValueError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"DeepSeek streaming response was not valid JSON chat content: {exc}") from exc
        if not isinstance(parsed, dict):
            raise RuntimeError("DeepSeek streaming JSON response must be an object.")
        self.last_usage = usage
        self.last_response_chars = len(content)
        return parsed


def _http_error_message(
    *,
    response: requests.Response,
    model: str,
    base_url: str,
    endpoint_path: str,
    requested_max_tokens: int | None,
    prompt_chars: int,
    payload: dict[str, Any],
    streaming_enabled: bool,
    stage: str | None,
    agent: str | None,
    batch_index: int | None,
    retry_count: int,
) -> str:
    body_label, body = _response_body(response)
    max_tokens_in_payload = "max_tokens" in payload
    return (
        f"DeepSeek HTTP error: {response.status_code} body={body} {body_label}={body} "
        f"model={model} base_url={base_url} endpoint_path={endpoint_path} "
        f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={retry_count} "
        f"streaming_enabled={str(streaming_enabled).lower()} "
        f"requested_max_tokens={requested_max_tokens} max_tokens_in_payload={str(max_tokens_in_payload).lower()} "
        f"prompt_chars={prompt_chars} payload_keys={list(payload.keys())} "
        f"response_format={str('response_format' in payload).lower()} "
        f"response_format_in_payload={str('response_format' in payload).lower()}"
    )


def _request_debug_context(
    *,
    payload: dict[str, Any],
    model: str,
    base_url: str,
    endpoint_path: str,
    requested_max_tokens: int | None,
    prompt_chars: int,
    timeout_seconds: int,
    streaming_enabled: bool,
    stage: str | None,
    agent: str | None,
    batch_index: int | None,
    retry_count: int,
) -> str:
    return (
        f"model={model} base_url={base_url} endpoint_path={endpoint_path} "
        f"stage={stage or ''} agent={agent or ''} batch_index={batch_index} retry_count={retry_count} "
        f"streaming_enabled={str(streaming_enabled).lower()} "
        f"response_format_in_payload={str('response_format' in payload).lower()} "
        f"max_tokens_in_payload={str('max_tokens' in payload).lower()} "
        f"requested_max_tokens={requested_max_tokens} timeout_seconds={timeout_seconds} "
        f"prompt_chars={prompt_chars} payload_keys={list(payload.keys())}"
    )


def _response_body(response: requests.Response) -> tuple[str, str]:
    try:
        return "response_json", json.dumps(response.json(), ensure_ascii=False, separators=(",", ":"))
    except ValueError:
        return "response_text", response.text


def _deepseek_stability_advice(exc: BaseException) -> str:
    message = str(exc).lower()
    if "response ended prematurely" not in message and "read timed out" not in message:
        return ""
    return f" {DEEPSEEK_STABILITY_ADVICE}"


def parse_json_content(content: str) -> Any:
    text = content.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return json.loads(fenced.group(1).strip())
    start_candidates = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not start_candidates:
        raise json.JSONDecodeError("No JSON object or array found", text, 0)
    start = min(start_candidates)
    end = max(text.rfind("}"), text.rfind("]"))
    if end < start:
        raise json.JSONDecodeError("No complete JSON object or array found", text, start)
    return json.loads(text[start : end + 1])
