"""Thin wrapper over the Anthropic Messages API that records tokens and latency."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass

import anthropic

from sda.config import settings

# $ per 1M tokens (input, output), used only for cost estimates in reports
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
def price(model: str) -> tuple[float, float]:
    """$ per 1M (input, output) tokens. For models not listed (e.g. Gemini), set SDA_PRICE_IN / SDA_PRICE_OUT."""
    if model in PRICES:
        return PRICES[model]
    return float(os.getenv("SDA_PRICE_IN", "0")), float(os.getenv("SDA_PRICE_OUT", "0"))


FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}  # support server-side refusal fallbacks


@dataclass
class LLMResponse:
    text: str
    input_tokens: int
    output_tokens: int
    latency_ms: float
    stop_reason: str

    def cost(self, model: str) -> float:
        pi, po = price(model)
        return (self.input_tokens * pi + self.output_tokens * po) / 1e6


class ClaudeClient:
    def __init__(self, model: str | None = None, effort: str | None = None):
        self.model = model or settings.llm_model
        self.effort = effort or settings.llm_effort
        self.client = anthropic.Anthropic()

    def complete(self, system: str, messages: list[dict], max_tokens: int = 16000) -> LLMResponse:
        kwargs = dict(model=self.model, max_tokens=max_tokens, system=system, messages=messages,
                      output_config={"effort": self.effort})
        t0 = time.perf_counter()
        if self.model in FALLBACK_MODELS:
            resp = self.client.beta.messages.create(
                **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        else:
            resp = self.client.messages.create(**kwargs)
        latency = (time.perf_counter() - t0) * 1000
        if resp.stop_reason == "refusal":
            text = "<cannot_answer>The model declined to answer this request.</cannot_answer>"
        else:
            text = "".join(b.text for b in resp.content if b.type == "text")
        return LLMResponse(text, resp.usage.input_tokens, resp.usage.output_tokens, latency, resp.stop_reason)


class GeminiClient:
    """Google Gemini via the google-genai SDK. Reads GEMINI_API_KEY from the environment / .env.

    Same interface as ClaudeClient, so the pipeline, experiments and UI work unchanged.
    The free tier has low per-minute limits, so transient errors are retried with bounded backoff.
    """

    # Free tier allows 15 requests/minute per model; pace all threads below that (SDA_GEMINI_RPM, 0 = off).
    _lock = threading.Lock()
    _next_slot = 0.0

    @classmethod
    def _pace(cls) -> None:
        rpm = float(os.getenv("SDA_GEMINI_RPM", "14"))
        if rpm <= 0:
            return
        with cls._lock:
            now = time.monotonic()
            wait = cls._next_slot - now
            cls._next_slot = max(now, cls._next_slot) + 60.0 / rpm
        if wait > 0:
            time.sleep(wait)

    def __init__(self, model: str):
        from google import genai
        from google.genai import types

        self.model = model
        # Keep SDK retries disabled so overload is handled by our bounded, visible retry loop.
        self.client = genai.Client(http_options=types.HttpOptions(
            timeout=45_000, retry_options=types.HttpRetryOptions(attempts=1)))

    def complete(self, system: str, messages: list[dict], max_tokens: int = 16000) -> LLMResponse:
        from google.genai import errors, types

        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages]
        config = types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens)
        t0 = time.perf_counter()
        for attempt in range(3):
            self._pace()
            try:
                resp = self.client.models.generate_content(model=self.model, contents=contents, config=config)
                break
            except errors.APIError as e:
                if e.code in (429, 500, 503, 504) and attempt < 2:
                    print(f"  [gemini {e.code}, retry {attempt + 1}/2]", flush=True)
                    time.sleep(5 * (attempt + 1))  # 5, then 10 seconds
                    continue
                raise
            except Exception as e:  # network timeouts
                if "Timeout" in type(e).__name__ and attempt < 2:
                    print(f"  [gemini timeout, retry {attempt + 1}/2]", flush=True)
                    time.sleep(5 * (attempt + 1))
                    continue
                raise
        latency = (time.perf_counter() - t0) * 1000
        text = resp.text
        finish = str(resp.candidates[0].finish_reason) if resp.candidates else "blocked"
        if not text:  # blocked by safety filters or empty response
            text = "<cannot_answer>The model declined to answer this request.</cannot_answer>"
        u = resp.usage_metadata
        out_tokens = (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)  # thinking is billed as output
        return LLMResponse(text, u.prompt_token_count or 0, out_tokens, latency, finish)


class CachedClient:
    """Disk cache in front of any client (key = model, effort, repeat, system prompt, messages).

    * Resumable runs: a run interrupted by the Gemini free-tier daily quota is simply restarted;
      finished calls come from the cache, so only the remaining questions cost API calls.
    * Repeats: `repeat=r` is part of the key, so repeat 2 of an experiment makes fresh calls while
      re-running repeat 1 (e.g. after a scorer change) costs nothing.
    Only successful responses are cached. Cached responses keep their original latency.
    """

    _lock = threading.Lock()

    def __init__(self, inner, model: str, effort: str | None, repeat: int = 0, path=None):
        self.inner, self.model, self.effort, self.repeat = inner, model, effort, repeat
        path = path or settings.cache_dir / "llm_cache.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        with self._lock:
            self.db.execute("CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT)")
            self.db.commit()
        self.hits = self.misses = 0

    def _key(self, system: str, messages: list[dict]) -> str:
        blob = json.dumps([self.model, self.effort, self.repeat, system, messages], sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def complete(self, system: str, messages: list[dict], max_tokens: int = 16000) -> LLMResponse:
        key = self._key(system, messages)
        with self._lock:
            row = self.db.execute("SELECT value FROM cache WHERE key = ?", (key,)).fetchone()
        if row:
            self.hits += 1
            return LLMResponse(**json.loads(row[0]))
        resp = self.inner.complete(system, messages, max_tokens)
        self.misses += 1
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES (?, ?)", (key, json.dumps(resp.__dict__)))
            self.db.commit()
        return resp


def make_client(model: str | None = None, effort: str | None = None, repeat: int = 0,
                cache: bool | None = None):
    """Pick the provider from the model name: gemini-* -> Gemini, otherwise Claude.
    Wrapped in the response cache unless disabled (SDA_LLM_CACHE=0 or cache=False)."""
    model = model or settings.llm_model
    effort = effort or settings.llm_effort
    inner = GeminiClient(model) if model.startswith("gemini") else ClaudeClient(model, effort)
    if cache if cache is not None else settings.llm_cache:
        return CachedClient(inner, model, None if model.startswith("gemini") else effort, repeat)
    return inner


def list_gemini_models() -> None:
    from google import genai

    client = genai.Client()  # keep a reference: the pager needs the client open while iterating
    for m in client.models.list():
        if "generateContent" in (m.supported_actions or []):
            print(m.name.removeprefix("models/"))


if __name__ == "__main__":  # python -m sda.llm   -> list Gemini models your key can use
    list_gemini_models()
