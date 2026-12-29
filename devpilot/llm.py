"""Model clients.

:class:`OpenAICompatibleClient` speaks the OpenAI chat-completions protocol,
which almost every provider offers: Gemini, OpenRouter, OpenAI, Groq, Mistral,
DeepSeek, Together, Fireworks, xAI, Cerebras, Hugging Face, Azure OpenAI,
Ollama, LM Studio, vLLM, llama.cpp and more.

:class:`AnthropicClient` speaks Anthropic's Messages API. The agent keeps its
conversation in the OpenAI message format, and this client converts it.

:func:`make_client` picks the right one for a :class:`~devpilot.config.Config`.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator, Protocol
from urllib.parse import urlsplit

from devpilot.http import HttpClient, HttpError, Response, StreamResponse, raise_for_status

TextCallback = Callable[[str], None]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, as the model sent it
    # Fields to send back unchanged with this call, such as Gemini's thought signature.
    extra: dict[str, Any] = field(default_factory=dict)

    def parsed_arguments(self) -> dict[str, Any]:
        if not self.arguments or not self.arguments.strip():
            return {}
        value = json.loads(self.arguments)
        if not isinstance(value, dict):
            raise ValueError("tool arguments must be a JSON object")
        return value


@dataclass
class AssistantMessage:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    # The provider's own content blocks, when a client needs them back unchanged
    # on the next request (Anthropic's thinking blocks). Never shown to anyone.
    raw_blocks: list[dict[str, Any]] | None = None
    # The same for OpenAI-compatible providers: the model's reasoning, which some of them (DeepSeek)
    # require back on every later request that has tools. Never shown to anyone.
    reasoning: dict[str, Any] = field(default_factory=dict)
    # True when the text was already shown as it streamed in.
    streamed: bool = False

    def to_dict(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or "", **self.reasoning}
        if self.raw_blocks is not None:
            msg[RAW_BLOCKS_KEY] = self.raw_blocks
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments or "{}"}, **c.extra}
                for c in self.tool_calls
            ]
        return msg


RAW_BLOCKS_KEY = "_anthropic_blocks"

# Fields of a reply that the next request must repeat. Other unknown fields are dropped, because strict
# providers reject them.
REASONING_KEYS = ("reasoning_content", "reasoning_details")  # DeepSeek and others; OpenRouter
CALL_EXTRA_KEY = "extra_content"  # Gemini puts a tool call's thought signature here


class ChatModel(Protocol):
    model: str

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> AssistantMessage:
        ...


class LLMError(Exception):
    pass


_RETRY_STATUSES = (429, 500, 502, 503, 504, 529)
MAX_WAIT = 90  # seconds. A limit per minute is worth waiting for; one per day is not.
_UNITS = {"ms": 0.001, "s": 1, "m": 60, "h": 3600, "d": 86400}
_SPAN = r"(\d+(?:\.\d+)?) ?(ms|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?|d|days?)(?![a-z])"


def _retry_delay(resp_headers: dict[str, str], body: str, attempt: int) -> float:
    """How long the provider asks to wait: in a header, or in its message ("Please retry in 52.3s", "try again in 6m0s")."""
    retry_after = resp_headers.get("retry-after", "")
    if retry_after.replace(".", "", 1).isdigit():
        return float(retry_after)
    said = re.search(rf"\b(?:retry|try again) in ((?:{_SPAN} ?)+)", body, re.IGNORECASE)
    if said:
        parts = re.findall(_SPAN, said.group(1).lower())
        seconds = sum(float(n) * _UNITS["ms" if unit == "ms" else unit[0]] for n, unit in parts)
        return seconds + 1  # a moment more: just before is refused again
    return 2 ** attempt


def _wait_to_retry(client: Any, status: int, resp_headers: dict[str, str], body: str, attempt: int) -> bool:
    """Wait before the next attempt. False when the provider asks for longer than MAX_WAIT: trying sooner only fails."""
    delay = _retry_delay(resp_headers, body, attempt)
    if delay > MAX_WAIT:
        return False
    if client.on_wait and delay >= 5:
        why = "The model provider's rate limit is reached" if status == 429 else f"The model provider is busy (HTTP {status})"
        client.on_wait(f"{why}. Trying again in {delay:.0f}s.")
    client._sleep(delay)
    return True


def _post_with_retries(client: Any, url: str, headers: dict[str, str], payload: dict[str, Any]) -> Any:
    """POST with retries on network errors, rate limits and server errors."""
    attempt = 0
    while True:
        try:
            resp = client.http.request("POST", url, headers=headers, json_body=payload, timeout=client.timeout)
        except HttpError as e:
            if attempt < client.max_retries:
                attempt += 1
                client._sleep(min(2 ** attempt, 20))
                continue
            hint = " Is Ollama running?" if ":11434" in client.base_url else ""
            raise LLMError(f"Could not reach the model at {client.base_url}.{hint} ({e})") from e
        if resp.status in _RETRY_STATUSES and attempt < client.max_retries:
            attempt += 1
            if _wait_to_retry(client, resp.status, resp.headers, resp.text, attempt):
                continue
        try:
            raise_for_status(resp)
        except HttpError as e:
            raise LLMError(f"The model provider returned an error. {e}") from e
        try:
            return resp.json()
        except ValueError as e:
            raise LLMError(f"{client.base_url} did not answer with JSON, so it may not be a model API: "
                           f"{resp.text.strip()[:200]}") from e


# Statuses after which a provider is retried once without streaming, in case
# it doesn't support it. Auth failures and rate limits are not among them.
_NO_STREAM_STATUSES = {400, 404, 405, 415, 422, 501}


def _stream_with_retries(client: Any, url: str, headers: dict[str, str],
                         payload: dict[str, Any]) -> StreamResponse | None:
    """POST a streaming request. Returns None when the provider seems not to stream."""
    attempt = 0
    while True:
        try:
            resp = client.http.post_stream(url, headers=headers, json_body=payload, timeout=client.timeout)
        except HttpError as e:
            if attempt < client.max_retries:
                attempt += 1
                client._sleep(min(2 ** attempt, 20))
                continue
            hint = " Is Ollama running?" if ":11434" in client.base_url else ""
            raise LLMError(f"Could not reach the model at {client.base_url}.{hint} ({e})") from e
        body = resp.read_text() if resp.status >= 400 else ""
        if resp.status in _RETRY_STATUSES and attempt < client.max_retries:
            attempt += 1
            if _wait_to_retry(client, resp.status, resp.headers, body, attempt):
                continue
        if resp.status in _NO_STREAM_STATUSES:
            return None
        if resp.status >= 400:
            try:
                raise_for_status(Response(resp.status, resp.headers, body))
            except HttpError as e:
                raise LLMError(f"The model provider returned an error. {e}") from e
        return resp


def _read_stream(resp: StreamResponse, on_text: TextCallback,
                 assemble: Callable[[Iterator[dict[str, Any]], TextCallback], AssistantMessage]) -> AssistantMessage:
    """Build a reply from a stream. Not retried when it breaks: part of the answer may be on screen already."""
    try:
        return assemble(sse_events(resp.lines), on_text)
    except HttpError as e:
        raise LLMError(f"The answer stopped part way. {e}") from e


def sse_events(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    """Parse server-sent events into JSON objects.

    A server that ignores ``stream`` and sends one JSON body yields a single
    ``{"__full__": body}`` item instead.
    """
    lines = iter(lines)
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if not stripped.startswith(("data:", "event:", ":", "id:", "retry:")):
            rest = "\n".join([line, *lines])
            try:
                yield {"__full__": json.loads(rest)}
            except ValueError as e:
                raise LLMError(f"Unexpected response from the model: {rest[:300]}") from e
            return
        if not stripped.startswith("data:"):
            continue
        data = stripped[5:].strip()
        if data == "[DONE]":
            return
        try:
            item = json.loads(data)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def assemble_openai_stream(events: Iterator[dict[str, Any]], on_text: TextCallback) -> AssistantMessage:
    """Build one reply from chat-completion chunks, including tool calls split across chunks."""
    text: list[str] = []
    calls: dict[Any, dict[str, Any]] = {}
    usage: dict[str, int] = {}
    reasoning: dict[str, Any] = {}
    for ev in events:
        if "__full__" in ev:
            return parse_completion(ev["__full__"])
        if ev.get("error"):
            err = ev["error"]
            raise LLMError(f"The model provider returned an error. {err.get('message', err) if isinstance(err, dict) else err}")
        if isinstance(ev.get("usage"), dict):
            usage = {k: v for k, v in ev["usage"].items() if isinstance(v, int)}
        for choice in ev.get("choices") or []:
            delta = choice.get("delta") or choice.get("message") or {}
            _add_reasoning(reasoning, delta)
            piece = delta.get("content")
            if isinstance(piece, str) and piece:
                text.append(piece)
                on_text(piece)
            for tc in delta.get("tool_calls") or []:
                key: Any = tc.get("index")
                if key is None:  # some servers send each call whole, with no index
                    key = tc.get("id") or len(calls)
                slot = calls.setdefault(key, {"id": "", "name": "", "arguments": "", "extra": {}})
                slot["extra"].update(_call_extra(tc))
                if tc.get("id"):
                    slot["id"] = tc["id"]
                fn = tc.get("function") or {}
                if fn.get("name") and not slot["name"]:
                    slot["name"] = fn["name"]
                args = fn.get("arguments")
                if isinstance(args, dict):
                    slot["arguments"] = json.dumps(args)
                elif isinstance(args, str):
                    slot["arguments"] += args
    tool_calls = [ToolCall(id=c["id"] or f"call_{i}", name=c["name"], arguments=c["arguments"] or "{}", extra=c["extra"])
                  for i, c in enumerate(calls.values()) if c["name"]]
    content = "".join(text)
    return AssistantMessage(content=content or None, tool_calls=tool_calls, usage=usage, streamed=bool(content),
                            reasoning=reasoning)


def _call_extra(raw: dict[str, Any]) -> dict[str, Any]:
    return {CALL_EXTRA_KEY: raw[CALL_EXTRA_KEY]} if raw.get(CALL_EXTRA_KEY) else {}


def _add_reasoning(reasoning: dict[str, Any], delta: dict[str, Any]) -> None:
    """Add the reasoning in one streamed chunk: text grows, and list items with the same index are one item."""
    for key in REASONING_KEYS:
        new = delta.get(key)
        if isinstance(new, str):
            reasoning[key] = reasoning.get(key, "") + new
        elif isinstance(new, list):
            items = reasoning.setdefault(key, [])
            for part in new:
                last = items[-1] if items else None
                if not isinstance(part, dict) or last is None or "index" not in part or last.get("index") != part["index"]:
                    items.append(dict(part) if isinstance(part, dict) else part)
                    continue
                for k, v in part.items():
                    grows = k in ("text", "summary", "data") and isinstance(v, str) and isinstance(last.get(k), str)
                    if grows or v is not None:
                        last[k] = last[k] + v if grows else v


def _model_ids(data: Any) -> list[str]:
    items = data.get("data") if isinstance(data, dict) else data
    if isinstance(data, dict) and items is None:
        items = data.get("models")
    ids = []
    for item in items or []:
        if isinstance(item, dict):
            ids.append(str(item.get("id") or item.get("name") or ""))
        elif isinstance(item, str):
            ids.append(item)
    return sorted(i.removeprefix("models/") for i in ids if i)  # Gemini lists models/gemini-..., but takes both


class OpenAICompatibleClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        http: HttpClient | None = None,
        auth: str = "bearer",
        on_text: TextCallback | None = None,
        temperature: float | None = 0.2,
        timeout: float = 120.0,
        max_retries: int = 3,
        sleep=time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.http = http or HttpClient()
        self.auth = auth
        self.on_text = on_text
        self.stream = on_text is not None
        self.temperature = temperature
        self.reasoning_effort: str | None = None  # the model's own default
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep
        self.on_wait: TextCallback | None = None  # told about each longer wait

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        if self.auth == "api-key":  # Azure OpenAI
            return {"api-key": self.api_key}
        return {"Authorization": f"Bearer {self.api_key}"}

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> AssistantMessage:
        while True:
            try:
                return self._chat(messages, tools)
            except LLMError as e:
                if not self._adapt(str(e), bool(tools)):
                    raise
            self.stream = self.on_text is not None  # the 400 looked like a provider that doesn't stream

    def _adapt(self, error: str, tools: bool) -> bool:
        """Change a setting that the model has just rejected, from now on. False when there is nothing to change."""
        if "HTTP 400" not in error:
            return False
        if self.temperature is not None and "temperature" in error.lower():
            self.temperature = None  # reasoning models, such as OpenAI's, accept only their own
            return True
        if tools and self.reasoning_effort is None and re.search(r"reasoning[_. ]effort", error, re.IGNORECASE):
            self.reasoning_effort = "none"  # OpenAI's newer models take tools here only without reasoning
            return True
        return False

    def _chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> AssistantMessage:
        payload: dict[str, Any] = {"model": self.model, "messages": _openai_messages(messages)}
        if self.temperature is not None:
            payload["temperature"] = self.temperature
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
            if self.reasoning_effort:
                payload["reasoning_effort"] = self.reasoning_effort
        url = f"{self.base_url}/chat/completions"
        if self.stream and self.on_text:
            resp = _stream_with_retries(self, url, self._headers(), {**payload, "stream": True})
            if resp is not None:
                return _read_stream(resp, self.on_text, assemble_openai_stream)
            self.stream = False  # this provider doesn't stream; stop trying
        return parse_completion(_post_with_retries(self, url, self._headers(), payload))

    def list_models(self) -> list[str]:
        try:
            return _model_ids(self.http.get_json(f"{self.base_url}/models", headers=self._headers(),
                                                 timeout=self.timeout))
        except (HttpError, ValueError) as e:
            raise LLMError(f"Could not list models at {self.base_url}. {e}") from e


def _openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop keys that only another client understands."""
    return [{k: v for k, v in m.items() if k != RAW_BLOCKS_KEY} for m in messages]


def parse_completion(data: Any) -> AssistantMessage:
    if not isinstance(data, dict) or not data.get("choices"):
        raise LLMError(f"Unexpected response from the model provider: {str(data)[:300]}")
    message = data["choices"][0].get("message") or {}
    calls = []
    for i, raw in enumerate(message.get("tool_calls") or []):
        fn = raw.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, dict):  # some local servers send an object, not a string
            args = json.dumps(args)
        calls.append(ToolCall(id=raw.get("id") or f"call_{i}", name=fn.get("name", ""), arguments=args or "{}",
                              extra=_call_extra(raw)))
    content = message.get("content")
    if isinstance(content, list):  # content parts
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    usage = {k: v for k, v in (data.get("usage") or {}).items() if isinstance(v, int)}
    reasoning = {k: message[k] for k in REASONING_KEYS if message.get(k) is not None}
    return AssistantMessage(content=content, tool_calls=calls, usage=usage, reasoning=reasoning)


# --------------------------------------------------------------- Anthropic
ANTHROPIC_VERSION = "2023-06-01"


class AnthropicClient:
    """Anthropic's Messages API, with tool use.

    Sends no sampling parameters: current Claude models choose their own and
    reject ``temperature``. Thinking blocks come back in ``raw_blocks`` and are
    sent back unchanged on the next turn, as the API requires during tool use.
    For the same reason the tools stay in every request of a conversation that
    used them: removing them makes the earlier thinking invalid.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        http: HttpClient | None = None,
        on_text: TextCallback | None = None,
        max_tokens: int = 16000,
        timeout: float = 300.0,
        max_retries: int = 3,
        sleep=time.sleep,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.http = http or HttpClient()
        self.on_text = on_text
        self.stream = on_text is not None
        self.max_tokens = max_tokens
        self._tools: list[dict[str, Any]] = []  # the tools of the last request that had any
        self.timeout = timeout
        self.max_retries = max_retries
        self._sleep = sleep
        self.on_wait: TextCallback | None = None  # told about each longer wait

    def _headers(self) -> dict[str, str]:
        headers = {"anthropic-version": ANTHROPIC_VERSION}
        if self.api_key:
            headers["x-api-key"] = self.api_key
        return headers

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> AssistantMessage:
        system, converted = to_anthropic_messages(messages)
        payload: dict[str, Any] = {"model": self.model, "max_tokens": self.max_tokens, "messages": converted}
        if system:
            payload["system"] = system
        if tools:
            self._tools = payload["tools"] = to_anthropic_tools(tools)
        elif self._tools and any(b.get("type") == "tool_use" for m in converted for b in m["content"]):
            payload["tools"] = self._tools
            payload["tool_choice"] = {"type": "none"}  # no more tool calls, as the caller asked
        url = f"{self.base_url}/messages"
        if self.stream and self.on_text:
            resp = _stream_with_retries(self, url, self._headers(), {**payload, "stream": True})
            if resp is not None:
                return _read_stream(resp, self.on_text, assemble_anthropic_stream)
            self.stream = False
        return parse_anthropic(_post_with_retries(self, url, self._headers(), payload))

    def list_models(self) -> list[str]:
        try:
            return _model_ids(self.http.get_json(f"{self.base_url}/models", params={"limit": 1000},
                                                 headers=self._headers(), timeout=self.timeout))
        except (HttpError, ValueError) as e:
            raise LLMError(f"Could not list models at {self.base_url}. {e}") from e


def to_anthropic_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for t in tools:
        fn = t.get("function", t)
        out.append({"name": fn["name"], "description": fn.get("description", ""),
                    "input_schema": fn.get("parameters") or {"type": "object", "properties": {}}})
    return out


def _tool_input(arguments: str | None) -> dict[str, Any]:
    try:
        value = json.loads(arguments or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def to_anthropic_messages(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Convert OpenAI-format messages to (system, Anthropic messages).

    Tool results become ``tool_result`` blocks, and results that follow one
    another share one user turn, as the API expects.
    """
    system_parts: list[str] = []
    out: list[dict[str, Any]] = []

    def add(role: str, blocks: list[dict[str, Any]]) -> None:
        if out and out[-1]["role"] == role:
            out[-1]["content"].extend(blocks)
        else:
            out.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m.get("role")
        content = m.get("content") or ""
        if role == "system":
            system_parts.append(content)
        elif role == "user":
            if content:
                add("user", [{"type": "text", "text": content}])
        elif role == "tool":
            add("user", [{"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                          "content": content or "(no output)"}])
        elif role == "assistant":
            if m.get(RAW_BLOCKS_KEY) is not None:
                blocks = list(m[RAW_BLOCKS_KEY])
            else:
                blocks = [{"type": "text", "text": content}] if content else []
                for c in m.get("tool_calls") or []:
                    fn = c.get("function") or {}
                    blocks.append({"type": "tool_use", "id": c.get("id", ""), "name": fn.get("name", ""),
                                   "input": _tool_input(fn.get("arguments"))})
            if blocks:
                add("assistant", blocks)
    return "\n\n".join(p for p in system_parts if p), out


def parse_anthropic(data: Any) -> AssistantMessage:
    if not isinstance(data, dict) or not isinstance(data.get("content"), list):
        raise LLMError(f"Unexpected response from Anthropic: {str(data)[:300]}")
    texts: list[str] = []
    calls: list[ToolCall] = []
    for block in data["content"]:
        if block.get("type") == "text":
            texts.append(block.get("text", ""))
        elif block.get("type") == "tool_use":
            calls.append(ToolCall(id=block.get("id", ""), name=block.get("name", ""),
                                  arguments=json.dumps(block.get("input") or {})))
    content = "".join(texts)
    if data.get("stop_reason") == "refusal" and not calls:
        content = content or "The model declined to answer this request."
    raw_usage = data.get("usage") or {}
    usage = {k: v for k, v in raw_usage.items() if isinstance(v, int)}
    if "input_tokens" in usage or "output_tokens" in usage:
        usage["total_tokens"] = usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
    return AssistantMessage(content=content or None, tool_calls=calls, usage=usage, raw_blocks=data["content"])


def assemble_anthropic_stream(events: Iterator[dict[str, Any]], on_text: TextCallback) -> AssistantMessage:
    """Rebuild a Messages API reply from its stream events.

    Thinking blocks keep their signatures, so they can be sent back unchanged.
    """
    blocks: dict[int, dict[str, Any]] = {}
    partial_json: dict[int, list[str]] = {}
    stop_reason = None
    usage: dict[str, int] = {}
    streamed = False
    for ev in events:
        if "__full__" in ev:
            return parse_anthropic(ev["__full__"])
        kind = ev.get("type")
        if kind == "error":
            err = ev.get("error") or {}
            raise LLMError(f"The model provider returned an error. {err.get('message', err)}")
        if kind == "message_start":
            u = (ev.get("message") or {}).get("usage") or {}
            usage.update({k: v for k, v in u.items() if isinstance(v, int)})
        elif kind == "content_block_start":
            blocks[ev.get("index", len(blocks))] = dict(ev.get("content_block") or {})
        elif kind == "content_block_delta":
            i = ev.get("index", 0)
            block = blocks.setdefault(i, {"type": "text", "text": ""})
            delta = ev.get("delta") or {}
            dtype = delta.get("type")
            if dtype == "text_delta":
                piece = delta.get("text", "")
                block["text"] = block.get("text", "") + piece
                if piece:
                    on_text(piece)
                    streamed = True
            elif dtype == "input_json_delta":
                partial_json.setdefault(i, []).append(delta.get("partial_json", ""))
            elif dtype == "thinking_delta":
                block["thinking"] = block.get("thinking", "") + delta.get("thinking", "")
            elif dtype == "signature_delta":
                block["signature"] = block.get("signature", "") + delta.get("signature", "")
        elif kind == "message_delta":
            stop_reason = (ev.get("delta") or {}).get("stop_reason") or stop_reason
            u = ev.get("usage") or {}
            usage.update({k: v for k, v in u.items() if isinstance(v, int)})
    for i, parts in partial_json.items():
        if blocks.get(i, {}).get("type") == "tool_use":
            joined = "".join(parts)
            try:
                blocks[i]["input"] = json.loads(joined) if joined.strip() else {}
            except ValueError:
                blocks[i]["input"] = {}
    content = [blocks[i] for i in sorted(blocks)]
    msg = parse_anthropic({"content": content, "stop_reason": stop_reason, "usage": usage})
    msg.streamed = streamed
    return msg


LOCAL_TIMEOUT = 900.0  # seconds; a model on your own computer can need minutes for one answer


def make_client(cfg: Any, http: HttpClient | None = None,
                on_text: TextCallback | None = None,
                on_wait: TextCallback | None = None) -> OpenAICompatibleClient | AnthropicClient:
    """Build the client that matches the configured provider's protocol.

    Pass ``on_text`` to stream: it gets each piece of the answer as it arrives.
    ``on_wait`` gets a line of text before each longer wait for a rate limit.
    """
    if getattr(cfg, "api", "openai") == "anthropic":
        claude = AnthropicClient(cfg.base_url, cfg.model, cfg.api_key, http=http, on_text=on_text)
        claude.on_wait = on_wait
        return claude
    client = OpenAICompatibleClient(cfg.base_url, cfg.model, cfg.api_key, http=http,
                                    auth=getattr(cfg, "auth", "bearer"), on_text=on_text)
    client.on_wait = on_wait
    if urlsplit(cfg.base_url).hostname in {"localhost", "127.0.0.1", "::1"}:
        client.timeout = LOCAL_TIMEOUT
    return client
