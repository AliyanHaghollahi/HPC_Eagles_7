"""Answer generation for a tier.

Every tier first RETRIEVES what it needs (a personal fact, the floor map, or the camera
image) and then GENERATES a short sentence:
  - MockBackend: a fixed template; for scene questions it uses a text description of
    the image (simulation). Deterministic, used for the simulated experiments.
  - OllamaBackend: a local model through Ollama. For scene questions it sends the real
    camera image to a vision model (fog: laptop / lab PC).
  - OpenAICompatBackend: a hosted model API that speaks the OpenAI chat format
    (cloud). For scene questions it sends the real image.
The retrieved `value` is returned separately so correctness can be scored.

Config, per tier (config/prototype.yaml):
  backend:
    tiers:
      edge:  {type: mock}
      fog:   {type: ollama, url: http://127.0.0.1:11434, model: qwen2.5vl:3b}
      cloud: {type: openai_compat, url: https://.../v1, model: ..., api_key_env: CLOUD_API_KEY}
"""
from __future__ import annotations

import asyncio
import os

import httpx

SCENE_PROMPTS = {
    "scene_read": (
        "You help a blind traveler in an airport. Read the signs in this photo and answer the "
        "question in one or two short sentences. Quote the sign text that matters (gate numbers, "
        "names) and say which way the arrow points: left, right, or straight ahead.\nQuestion: {q}"),
    "scene_describe": (
        "You help a blind traveler. In one or two short sentences, describe what is in front of "
        "the camera that matters for walking safely: people, luggage, obstacles, open space, signs."
        "\nQuestion: {q}"),
}
FACT_PROMPT = ("You help a visually impaired user. Answer the question in one short sentence, "
               "using only the fact given. Do not add anything else.\nFact: {fact}\nQuestion: {q}\nAnswer:")


def template(op: str, value: str, label: str = "") -> str:
    if op == "personal_lookup":
        return f"Your {label or 'record'} is {value}."
    if op == "position":
        return f"You are at {value}."
    if op == "map_lookup":
        return value
    if op == "scene_read":
        return f"The text says: {value}."
    if op == "scene_describe":
        return f"In front of you: {value}."
    return value


class MockBackend:
    def __init__(self, compute_ms: float = 0):
        self.compute_s = compute_ms / 1000.0

    async def generate(self, op: str, question: str, value: str, label: str = "", image_b64: str | None = None) -> str:
        if self.compute_s:
            await asyncio.sleep(self.compute_s)  # emulate model inference time
        return template(op, value, label)


class OllamaBackend:
    def __init__(self, url: str, model: str, timeout_s: float = 120.0):
        self.url, self.model, self.timeout_s = url.rstrip("/"), model, timeout_s

    async def generate(self, op: str, question: str, value: str, label: str = "", image_b64: str | None = None) -> str:
        body = {"model": self.model, "stream": False, "options": {"temperature": 0, "seed": 0}}
        if image_b64 and op in SCENE_PROMPTS:
            body.update(prompt=SCENE_PROMPTS[op].format(q=question), images=[image_b64])
        else:
            body.update(prompt=FACT_PROMPT.format(fact=(label + ": " if label else "") + value, q=question))
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            r = await client.post(f"{self.url}/api/generate", json=body)
            r.raise_for_status()
            return r.json()["response"].strip()


class OpenAICompatBackend:
    """Any hosted API with an OpenAI-style /chat/completions endpoint that accepts images."""

    def __init__(self, url: str, model: str, api_key_env: str = "CLOUD_API_KEY", timeout_s: float = 60.0):
        self.url, self.model, self.timeout_s = url.rstrip("/"), model, timeout_s
        self.api_key = os.environ.get(api_key_env, "")

    async def generate(self, op: str, question: str, value: str, label: str = "", image_b64: str | None = None) -> str:
        if image_b64 and op in SCENE_PROMPTS:
            content = [{"type": "text", "text": SCENE_PROMPTS[op].format(q=question)},
                       {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}}]
        else:
            content = FACT_PROMPT.format(fact=(label + ": " if label else "") + value, q=question)
        body = {"model": self.model, "temperature": 0, "max_tokens": 120,
                "messages": [{"role": "user", "content": content}]}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            r = await client.post(f"{self.url}/chat/completions", json=body, headers=headers)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip()


def make_backend(cfg: dict, role: str):
    b = cfg["backend"]
    t = (b.get("tiers") or {}).get(role)
    if t:  # per-tier settings (prototype)
        if t["type"] == "ollama":
            return OllamaBackend(t["url"], t["model"])
        if t["type"] == "openai_compat":
            return OpenAICompatBackend(t["url"], t["model"], t.get("api_key_env", "CLOUD_API_KEY"))
        return MockBackend(cfg["tiers"][role].get("compute_ms", 0))
    if b["type"] == "ollama":
        return OllamaBackend(b["ollama_url"], b["models"][role])
    return MockBackend(cfg["tiers"][role].get("compute_ms", 0))
