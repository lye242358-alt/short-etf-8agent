"""Minimal OpenAI-compatible LLM client (stdlib only) with usage / latency accounting and on-disk cache.

- 无 API Key 时 `available` 为 False，所有调用返回 None，调用方必须走确定性回退路径。
- 缓存键 = sha256(model + messages + temperature)，保证评测可复现、重复运行不重复计费。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib import request

HERE = Path(__file__).resolve().parent.parent
DEFAULT_CACHE_DIR = HERE / ".cache" / "llm"


@dataclass
class LLMCallRecord:
    role: str
    ok: bool
    cached: bool
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    error: str | None = None


@dataclass
class LLMClient:
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    temperature: float = 0.0
    timeout: int = 60
    cache_dir: Path = DEFAULT_CACHE_DIR
    calls: list[LLMCallRecord] = field(default_factory=list)

    @classmethod
    def from_env(cls) -> "LLMClient":
        key = (
            os.environ.get("SHORT_AGENT_API_KEY")
            or os.environ.get("SILICONFLOW_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        ).strip()
        if key == "YOUR_API_KEY":
            key = ""
        base = (
            os.environ.get("SHORT_AGENT_BASE_URL")
            or ("https://api.siliconflow.cn/v1" if os.environ.get("SILICONFLOW_API_KEY") else "https://api.openai.com/v1")
        ).rstrip("/")
        model = os.environ.get("SHORT_AGENT_MODEL") or "deepseek-ai/DeepSeek-V3"
        return cls(api_key=key, base_url=base, model=model)

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def _cache_path(self, messages: list[dict]) -> Path:
        h = hashlib.sha256(
            json.dumps([self.model, messages, self.temperature], ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        return self.cache_dir / f"{h}.json"

    def chat(self, messages: list[dict], role: str = "llm") -> str | None:
        if not self.available:
            return None
        cp = self._cache_path(messages)
        if cp.is_file():
            try:
                c = json.loads(cp.read_text(encoding="utf-8"))
                self.calls.append(LLMCallRecord(role, True, True, 0, c.get("prompt_tokens", 0), c.get("completion_tokens", 0)))
                return c["content"]
            except Exception:
                pass
        payload = {"model": self.model, "messages": messages, "temperature": self.temperature}
        req = request.Request(
            url=f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        t0 = time.time()
        try:
            with request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = str(data["choices"][0]["message"]["content"]).strip()
            usage = data.get("usage") or {}
            rec = LLMCallRecord(
                role, True, False, int((time.time() - t0) * 1000),
                int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
            )
            self.calls.append(rec)
            cp.parent.mkdir(parents=True, exist_ok=True)
            cp.write_text(
                json.dumps({"content": content, "prompt_tokens": rec.prompt_tokens, "completion_tokens": rec.completion_tokens},
                           ensure_ascii=False),
                encoding="utf-8",
            )
            return content
        except Exception as exc:  # 网络/鉴权/格式错误一律显式记录，交由调用方回退
            self.calls.append(LLMCallRecord(role, False, False, int((time.time() - t0) * 1000), 0, 0, str(exc)[:200]))
            return None

    def usage_summary(self) -> dict:
        live = [c for c in self.calls if not c.cached]
        return {
            "calls": len(self.calls),
            "cached_calls": sum(1 for c in self.calls if c.cached),
            "failed_calls": sum(1 for c in self.calls if not c.ok),
            "prompt_tokens": sum(c.prompt_tokens for c in self.calls),
            "completion_tokens": sum(c.completion_tokens for c in self.calls),
            "live_latency_ms_total": sum(c.latency_ms for c in live),
        }


def extract_json(text: str | None):
    """Robustly pull the first JSON object/array out of an LLM reply (handles ```json fences)."""
    if not text:
        return None
    s = text.strip()
    if s.startswith("```"):
        s = s.strip("`")
        if s.lower().startswith("json"):
            s = s[4:]
    for opener, closer in (("[", "]"), ("{", "}")):
        i, j = s.find(opener), s.rfind(closer)
        if i != -1 and j > i:
            try:
                return json.loads(s[i:j + 1])
            except json.JSONDecodeError:
                continue
    return None
