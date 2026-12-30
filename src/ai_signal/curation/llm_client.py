from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from ai_signal.config import is_local_url

logger = logging.getLogger(__name__)

CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)
THINK_TAG_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


@dataclass
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    def add(self, prompt: int, completion: int) -> None:
        self.prompt_tokens += int(prompt or 0)
        self.completion_tokens += int(completion or 0)


class LLMError(RuntimeError):
    """Raised when an LLM API call fails after retries."""


class UnifiedLLMClient:
    """Provider-agnostic structured JSON LLM client (Gemini, OpenAI-compatible/local, Anthropic)."""

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        model: str,
        base_url: str = "",
        timeout: float = 120.0,
        max_retries: int = 3,
        use_json_mode: bool = True,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        self.provider = provider.lower().strip()
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.use_json_mode = use_json_mode
        self.extra_body = dict(extra_body or {})
        self.is_local = is_local_url(self.base_url)
        self.usage = TokenUsage()
        # Bypass HTTP_PROXY/ALL_PROXY for localhost LLM servers (e.g. llama.cpp / vLLM / Ollama)
        self._client = httpx.Client(timeout=timeout, trust_env=not self.is_local)

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
        temperature: float = 0.2,
    ) -> dict[str, Any]:
        if not self.api_key and not self.is_local:
            raise LLMError("LLM_API_KEY is not configured.")

        target_model = model_override or self.model
        last_exc: Exception | None = None

        for attempt in range(self.max_retries):
            try:
                if self.provider == "gemini":
                    raw_text = self._call_gemini(target_model, system_prompt, user_prompt, temperature)
                elif self.provider == "anthropic":
                    raw_text = self._call_anthropic(target_model, system_prompt, user_prompt, temperature)
                elif self.provider in ("openai", "openai_compatible", "deepseek", "openrouter", "local"):
                    raw_text = self._call_openai_compatible(
                        target_model, system_prompt, user_prompt, temperature
                    )
                else:
                    raise LLMError(f"Unsupported LLM_PROVIDER: {self.provider}")

                return extract_json_object(raw_text)
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries - 1:
                    wait_s = 2.0 * (2**attempt)
                    logger.warning(
                        "LLM call failed (attempt %d/%d, provider=%s): %s; retrying in %.1fs",
                        attempt + 1,
                        self.max_retries,
                        self.provider,
                        exc,
                        wait_s,
                    )
                    time.sleep(wait_s)
                    continue
                raise LLMError(f"LLM request failed after {self.max_retries} attempts: {exc}") from exc

        assert last_exc is not None
        raise LLMError(str(last_exc))

    def _call_gemini(
        self, model: str, system_prompt: str, user_prompt: str, temperature: float
    ) -> str:
        base = self.base_url or "https://generativelanguage.googleapis.com/v1beta"
        url = f"{base}/models/{model}:generateContent"
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "responseMimeType": "application/json",
            },
        }
        resp = self._client.post(url, params={"key": self.api_key}, json=payload)
        resp.raise_for_status()
        data = resp.json()

        meta = data.get("usageMetadata") or {}
        self.usage.add(
            meta.get("promptTokenCount", 0),
            meta.get("candidatesTokenCount", 0),
        )
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError(f"Gemini returned no candidates: {data}")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts)
        if not text.strip():
            raise LLMError("Gemini returned empty response text")
        return text

    def _call_openai_compatible(
        self, model: str, system_prompt: str, user_prompt: str, temperature: float
    ) -> str:
        base = self.base_url or "https://api.openai.com/v1"
        url = f"{base}/chat/completions"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "temperature": temperature,
            "max_tokens": 4096,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.use_json_mode:
            payload["response_format"] = {"type": "json_object"}
        if self.extra_body:
            payload.update(self.extra_body)

        resp = self._client.post(url, headers=headers, json=payload)
        if resp.status_code == 400 and "response_format" in payload and "response_format" in resp.text:
            payload.pop("response_format", None)
            resp = self._client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

        usage = data.get("usage") or {}
        self.usage.add(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        choices = data.get("choices") or []
        if not choices:
            raise LLMError(f"OpenAI-compatible API returned no choices: {data}")
        message = choices[0].get("message") or {}
        text = str(message.get("content") or "")
        if not text.strip():
            raise LLMError("OpenAI-compatible API returned empty response content")
        return text

    def _call_anthropic(
        self, model: str, system_prompt: str, user_prompt: str, temperature: float
    ) -> str:
        base = self.base_url or "https://api.anthropic.com/v1"
        url = f"{base}/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": 4096,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        resp = self._client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()

        usage = data.get("usage") or {}
        self.usage.add(usage.get("input_tokens", 0), usage.get("output_tokens", 0))
        blocks = data.get("content") or []
        text = "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
        if not text.strip():
            raise LLMError("Anthropic returned empty response text")
        return text

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> UnifiedLLMClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON safely even if wrapped in <think> blocks, Markdown fences, or prose."""
    text = THINK_TAG_RE.sub("", raw_text).strip()
    try:
        parsed = json.loads(text, strict=False)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    fence_match = CODE_FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1), strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        candidate = text[start : end + 1]
        try:
            parsed = json.loads(candidate, strict=False)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            # Repair common local-LLM trailing commas before ] or }
            repaired = re.sub(r",\s*([}\]])", r"\1", candidate)
            parsed = json.loads(repaired, strict=False)
            if isinstance(parsed, dict):
                return parsed

    # Repair local-LLM responses that forgot closing `}` / `]}` at EOF
    if start != -1:
        tail_candidate = re.sub(r",\s*$", "", text[start:].strip())
        for suffix in ("}", "]}", '"]}', '"}]}'):
            try:
                parsed = json.loads(tail_candidate + suffix, strict=False)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue

    raise ValueError(f"Could not extract valid JSON object from LLM output: {text[:240]}")
