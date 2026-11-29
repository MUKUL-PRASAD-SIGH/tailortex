"""Tiny LLM client: Gemini (free tier), Anthropic Claude, or any OpenAI-compatible
endpoint (Groq, OpenRouter, local Ollama). Plain HTTP, no SDKs."""
from __future__ import annotations

import os

import requests

DEFAULT_MODELS = {
    "gemini": "gemini-2.5-flash",
    "anthropic": "claude-sonnet-5-5",
    "openai": "llama-3.3-70b-versatile",   # Groq default; change for your endpoint
}
DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"   # Ollama: http://localhost:11434/v1
KEY_ENV = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}


class LLM:
    def __init__(self, provider: str, api_key: str | None = None, model: str | None = None,
                 base_url: str | None = None, timeout: int = 120):
        if provider not in DEFAULT_MODELS:
            raise ValueError(f"provider must be one of {list(DEFAULT_MODELS)}")
        self.provider = provider
        self.api_key = api_key or os.getenv(KEY_ENV[provider], "")
        self.model = model or DEFAULT_MODELS[provider]
        self.base_url = (base_url or os.getenv("OPENAI_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout

    def complete(self, system: str, user: str) -> str:
        return getattr(self, f"_{self.provider}")(system, user)

    def _gemini(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        r = requests.post(url, params={"key": self.api_key}, timeout=self.timeout, json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
        })
        r.raise_for_status()
        return r.json()["candidates"][0]["content"]["parts"][0]["text"]

    def _anthropic(self, system: str, user: str) -> str:
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=self.timeout, headers={
            "x-api-key": self.api_key, "anthropic-version": "2023-06-01",
        }, json={
            "model": self.model, "max_tokens": 8000, "temperature": 0.3, "system": system,
            "messages": [{"role": "user", "content": user}],
        })
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json()["content"])

    def _openai(self, system: str, user: str) -> str:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        r = requests.post(f"{self.base_url}/chat/completions", timeout=self.timeout,
                          headers=headers, json={
            "model": self.model, "temperature": 0.3,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        })
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
