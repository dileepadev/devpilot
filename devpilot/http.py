"""A tiny HTTP layer on the standard library.

Everything that talks to the network (the LLM client and the Vercel,
Supabase and GitHub tools) goes through :class:`HttpClient`. Tests swap in
a fake transport, so the suite never touches the network.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator


class HttpError(Exception):
    def __init__(self, status: int, message: str, body: str = ""):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.body = body


@dataclass
class Request:
    method: str
    url: str
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    timeout: float = 60.0
    follow_redirects: bool = True


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    text: str

    def json(self) -> Any:
        return json.loads(self.text) if self.text else None


@dataclass
class StreamResponse:
    """A response read line by line, for server-sent events."""
    status: int
    headers: dict[str, str]
    lines: Iterator[str]

    def read_text(self) -> str:
        return "\n".join(self.lines)


Transport = Callable[[Request], Response]


# What a failed connection raises: refused, reset, dropped, timed out, or cut off part way.
# urllib wraps only some of these in URLError (an OSError).
NETWORK_ERRORS = (OSError, http.client.HTTPException)

_KEY_HEADERS = {"authorization", "api-key", "x-api-key"}


def _unreachable(url: str, error: BaseException) -> HttpError:
    reason = str(getattr(error, "reason", None) or error) or type(error).__name__
    return HttpError(0, f"could not reach {urllib.parse.urlsplit(url).netloc}: {reason}")


def _same_service(old: str, new: str) -> bool:
    """Whether a redirect stays on the same scheme, host and port. Moving from http to https is fine too."""
    default = {"http": 80, "https": 443}
    a, b = urllib.parse.urlsplit(old), urllib.parse.urlsplit(new)
    if a.hostname != b.hostname:
        return False
    ports = (a.port or default.get(a.scheme), b.port or default.get(b.scheme))
    return (a.scheme == b.scheme and ports[0] == ports[1]) or (a.scheme, b.scheme, *ports) == ("http", "https", 80, 443)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class _KeepKeysHome(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but send a key only to the service it belongs to. urllib would pass it on to any host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not _same_service(req.full_url, new.full_url):
            new.headers = {k: v for k, v in new.headers.items() if k.lower() not in _KEY_HEADERS}
        return new


def _open(req: urllib.request.Request, timeout: float, follow_redirects: bool = True) -> Any:
    handler = _KeepKeysHome() if follow_redirects else _NoRedirect()
    return urllib.request.build_opener(handler).open(req, timeout=timeout)


def urllib_transport(req: Request) -> Response:
    """Default transport: urllib from the standard library."""
    r = urllib.request.Request(req.url, data=req.body, headers=req.headers, method=req.method)
    try:
        with _open(r, req.timeout, req.follow_redirects) as resp:
            text = resp.read().decode("utf-8", errors="replace")
            return Response(resp.status, {k.lower(): v for k, v in resp.headers.items()}, text)
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", errors="replace") if e.fp else ""
        return Response(e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, text)
    except NETWORK_ERRORS as e:
        raise _unreachable(req.url, e) from e


class HttpClient:
    def __init__(self, transport: Transport | None = None):
        self.transport = transport or urllib_transport

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any = None,
        timeout: float = 60.0,
        follow_redirects: bool = True,
    ) -> Response:
        if params:
            items = params.items() if isinstance(params, dict) else params
            clean = [(k, str(v)) for k, v in items if v is not None]
            if clean:
                url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(clean)}"
        hdrs = {"Accept": "application/json", "User-Agent": "devpilot-cli"}
        hdrs.update(headers or {})
        body = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        return self.transport(Request(method, url, hdrs, body, timeout, follow_redirects))

    def post_stream(self, url: str, *, headers: dict[str, str] | None = None, json_body: Any = None,
                    timeout: float = 120.0) -> StreamResponse:
        """POST and read the reply line by line as it arrives.

        With a test transport the whole body comes back at once and is split
        into lines, so a fake stream is a body of ``data:`` lines.
        """
        hdrs = {"Accept": "text/event-stream", "User-Agent": "devpilot-cli", "Content-Type": "application/json"}
        hdrs.update(headers or {})
        body = json.dumps(json_body).encode("utf-8")
        if self.transport is not urllib_transport:
            resp = self.transport(Request("POST", url, hdrs, body, timeout))
            return StreamResponse(resp.status, resp.headers, iter(resp.text.splitlines()))
        r = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
        try:
            resp = _open(r, timeout)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf-8", errors="replace") if e.fp else ""
            return StreamResponse(e.code, {k.lower(): v for k, v in (e.headers or {}).items()},
                                  iter(text.splitlines()))
        except NETWORK_ERRORS as e:
            raise _unreachable(url, e) from e

        def lines() -> Iterator[str]:
            try:
                for raw in resp:
                    yield raw.decode("utf-8", errors="replace").rstrip("\r\n")
            except TimeoutError as e:
                raise HttpError(0, f"the stream from {urllib.parse.urlsplit(url).netloc} went quiet") from e
            except NETWORK_ERRORS as e:
                raise HttpError(0, f"the stream from {urllib.parse.urlsplit(url).netloc} was cut off: {e}") from e
            finally:
                resp.close()

        return StreamResponse(resp.status, {k.lower(): v for k, v in resp.headers.items()}, lines())

    def get_json(self, url: str, **kwargs: Any) -> Any:
        resp = self.request("GET", url, **kwargs)
        raise_for_status(resp)
        return resp.json()

    def stream_lines(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        max_lines: int = 200,
        timeout: float = 15.0,
    ) -> list[str]:
        """Read up to ``max_lines`` from an endpoint that may stream forever.

        Stops at ``max_lines``, at the end of the body, or when no new line
        arrives within ``timeout`` seconds, and returns what it has.
        """
        if self.transport is not urllib_transport:
            resp = self.request("GET", url, params=params, headers=headers, timeout=timeout)
            raise_for_status(resp)
            return resp.text.splitlines()[:max_lines]

        if params:
            clean = [(k, str(v)) for k, v in params.items() if v is not None]
            url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(clean)}"
        hdrs = {"Accept": "application/stream+json, application/json", "User-Agent": "devpilot-cli"}
        hdrs.update(headers or {})
        lines: list[str] = []
        try:
            with _open(urllib.request.Request(url, headers=hdrs), timeout) as resp:
                for raw in resp:
                    lines.append(raw.decode("utf-8", errors="replace").rstrip("\n"))
                    if len(lines) >= max_lines:
                        break
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            raise_for_status(Response(e.code, {}, body))
        except TimeoutError:
            pass  # a quiet stream: return what arrived
        except NETWORK_ERRORS as e:
            if not lines and not isinstance(getattr(e, "reason", None), TimeoutError):
                raise _unreachable(url, e) from e
        return lines


def raise_for_status(resp: Response) -> None:
    if resp.status >= 400:
        message = resp.text[:500]
        try:
            data = json.loads(resp.text)
            if isinstance(data, list) and len(data) == 1:
                data = data[0]  # Gemini wraps its errors in a list
            if isinstance(data, dict):
                err = data.get("error") or data.get("message") or data
                if isinstance(err, dict):
                    err = err.get("message") or json.dumps(err)
                message = str(err)[:500]
        except (ValueError, TypeError):
            pass
        raise HttpError(resp.status, message, resp.text)


def iter_ndjson(text: str) -> Iterator[dict]:
    """Parse newline-delimited JSON, skipping blank or broken lines."""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item
