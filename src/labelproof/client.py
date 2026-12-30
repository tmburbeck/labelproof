"""Model backends. Each takes one prompt and returns a Reply, or raises CallFailed with a dead-letter reason.

LlamaServer  a llama.cpp server on this computer (default, free)
ClaudeCLI    `claude -p` on the owner's subscription. Uses plan limits, so ask before running it.
"""

from __future__ import annotations

import http.client
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

# A key is optional and billed. What it changes: docs/architecture/SYSTEM.md, "Using a paid API key".
PAID_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CLAUDE_CODE_USE_BEDROCK",
             "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
LOCAL = {"127.0.0.1", "localhost", "::1"}


@dataclass
class Reply:
    model: str
    text: str | None = None
    stop_reason: str | None = None  # Claude's names: end_turn, max_tokens, refusal, schema_enforcement_failed
    http_status: int | None = None
    request_id: str | None = None
    latency_ms: int | None = None
    input_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


@dataclass
class CallFailed(Exception):
    """No usable answer. `reason` is a dead_letters reason; `reply` is what there is to log."""

    reason: str
    message: str
    retryable: bool
    reply: Reply = field(default_factory=lambda: Reply(model="unknown"))
    once: bool = False  # worth one retry, not the run's full number of attempts

    def __str__(self) -> str:
        return f"{self.reason}: {self.message}"


class SpendRefused(RuntimeError):
    pass


def spend_guard(budget_usd: float, env: Mapping[str, str] = os.environ) -> None:
    """A $0 run must not be able to spend. Names the variable, never its value."""
    if budget_usd <= 0 and (found := [k for k in PAID_KEYS if env.get(k)]):
        raise SpendRefused(f"budget is $0 but {', '.join(found)} is set. Unset it, or give the run a budget.")


class LlamaServer:
    def __init__(self, url: str = "http://127.0.0.1:8080", *, max_output: int = 3000, timeout: float = 1800):
        if urlsplit(url).hostname not in LOCAL:
            raise SpendRefused(f"{url} is not on this computer; only a local model server is free and private")
        self.url, self.max_output, self.timeout = url.rstrip("/"), max_output, timeout
        self._open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        try:
            props = self._request("/props")
        except urllib.error.HTTPError:  # it answers, for instance while the model is still loading
            raise
        except urllib.error.URLError as e:
            raise ConnectionError(f"no model server answers at {self.url}. Start llama-server with --port {urlsplit(url).port or 80}, "
                                  f"or give its address with --server ({e.reason})") from e
        self.context = int(props["default_generation_settings"]["n_ctx"])
        self.model = os.path.basename((props.get("model_alias") or props["model_path"]).replace("\\", "/"))  # never a full path

    def _request(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data, {"Content-Type": "application/json"})
        with self._open(req, timeout=timeout or self.timeout) as r:
            return json.loads(r.read())

    def alive(self) -> bool:
        """llama.cpp answers this even while it is busy with a label."""
        try:
            self._request("/health", timeout=30)
        except (OSError, ValueError, http.client.HTTPException):
            return False
        return True

    @staticmethod
    def _messages(system: str, user: str) -> list[dict]:
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    def count(self, system: str, user: str) -> int:
        """Exact prompt size, chat template included."""
        prompt = self._request("/apply-template", {"messages": self._messages(system, user)})["prompt"]
        return len(self._request("/tokenize", {"content": prompt, "add_special": True, "parse_special": True})["tokens"])

    @property
    def input_limit(self) -> int:
        return self.context - self.max_output

    def call(self, system: str, user: str, schema: dict) -> Reply:
        reply, start = Reply(model=self.model), time.monotonic()
        try:
            if (n := self.count(system, user)) > self.input_limit:
                raise CallFailed("input_too_large", f"{n} tokens, limit {self.input_limit}", False, reply)
            d = self._request("/v1/chat/completions", {
                "messages": self._messages(system, user), "temperature": 0, "max_tokens": self.max_output,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_schema", "json_schema": {"name": "extraction", "strict": True, "schema": schema}}})
            choice, usage = d["choices"][0], d.get("usage") or {}
            reply.http_status, reply.request_id, reply.text = 200, d.get("id"), choice["message"].get("content")
            finish = choice.get("finish_reason")
            reply.stop_reason = {"stop": "end_turn", "length": "max_tokens"}.get(finish, str(finish))
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
            reply.input_tokens = usage.get("prompt_tokens", 0) - cached
            reply.cache_read_tokens, reply.output_tokens = cached, usage.get("completion_tokens", 0)
            return reply
        except urllib.error.HTTPError as e:
            reply.http_status = e.code
            detail = e.read(2000).decode("utf-8", "replace")
            if "exceed_context_size" in detail:
                raise CallFailed("input_too_large", detail[:300], False, reply) from e
            if e.code == 429:
                raise CallFailed("rate_limited", detail[:300], True, reply) from e
            raise CallFailed("api_error", f"HTTP {e.code}: {detail[:300]}", e.code >= 500 or e.code == 408, reply) from e
        except TimeoutError as e:  # the same label would most likely be as slow again
            raise CallFailed("api_error", f"no answer in {self.timeout:g} s", True, reply, once=True) from e
        except (OSError, ValueError, KeyError, IndexError, TypeError, http.client.HTTPException) as e:  # connection, malformed response
            raise CallFailed("api_error", f"{type(e).__name__}: {e}", True, reply) from e
        finally:
            reply.latency_ms = int((time.monotonic() - start) * 1000)


class ClaudeCLI:
    """Counts tokens by a cautious estimate, because the command has no token counter."""

    context, max_output = 200_000, 32_000

    def __init__(self, model: str, *, effort: str = "medium", timeout: float = 900, budget_usd: float = 0, binary: str = "claude"):
        spend_guard(budget_usd)
        self.model, self.effort, self.timeout, self.binary = model, effort, timeout, binary
        self.paid = budget_usd > 0

    @property
    def input_limit(self) -> int:
        return self.context - self.max_output

    def count(self, system: str, user: str) -> int:
        return (len(system) + len(user)) // 2

    def call(self, system: str, user: str, schema: dict) -> Reply:
        reply, start = Reply(model=self.model), time.monotonic()
        if (n := self.count(system, user)) > self.input_limit:
            raise CallFailed("input_too_large", f"about {n} tokens, limit {self.input_limit}", False, reply)
        cmd = [self.binary, "-p", "--output-format", "json", "--model", self.model, "--effort", self.effort,
               "--system-prompt", system, "--json-schema", json.dumps(schema), "--tools", "", "--restricted",
               "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"]
        try:
            # An empty folder: no project files or CLAUDE.md can reach the model.
            with tempfile.TemporaryDirectory() as cwd:
                p = subprocess.run(cmd, check=False, input=user, capture_output=True, text=True, encoding="utf-8", timeout=self.timeout, cwd=cwd)
            d = json.loads(p.stdout)
            used = d.get("modelUsage") or {}
            if len(used) == 1:
                reply.model = next(iter(used))
            u = d.get("usage") or {}
            reply.input_tokens, reply.output_tokens = u.get("input_tokens", 0), u.get("output_tokens", 0)
            reply.cache_write_tokens = u.get("cache_creation_input_tokens", 0)
            reply.cache_read_tokens = u.get("cache_read_input_tokens", 0)
            reply.request_id, reply.http_status = d.get("session_id"), d.get("api_error_status")
            reply.stop_reason = d.get("stop_reason")
            if self.paid:  # on a subscription this figure is notional
                reply.cost_usd = d.get("total_cost_usd") or 0.0
            if d.get("is_error"):
                msg = str(d.get("result") or d.get("subtype"))[:300]
                if d.get("subtype") == "error_max_structured_output_retries":
                    raise CallFailed("schema_invalid", msg, True, reply)
                if reply.http_status == 429 or "limit" in msg.lower():
                    raise CallFailed("rate_limited", msg, True, reply)
                raise CallFailed("api_error", msg, True, reply)
            out = d.get("structured_output")
            reply.text = json.dumps(out, ensure_ascii=False) if out is not None else d.get("result")
            if out is not None and reply.stop_reason in (None, "tool_use"):
                reply.stop_reason = "end_turn"  # structured output is returned through a tool call
            return reply
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            raise CallFailed("api_error", f"{type(e).__name__}: {str(e)[:200]}", True, reply) from e
        finally:
            reply.latency_ms = int((time.monotonic() - start) * 1000)
