"""HTTP + SSE transport to ntfy.sh.

Mirrors enough of the ble.BLEClient surface that daemon.py can use it as a
drop-in replacement: ``connect / disconnect / send / messages / is_connected``.

Wire model
----------
- **Outbound** (daemon → iPhone): HTTP POST to ``{server}/{prompt_topic}`` with
  the human-readable prompt as the body and an ``Actions:`` header describing
  two HTTP action buttons ("允许" / "拒绝"). iOS ntfy mirrors the notification
  (including action buttons) to the paired Apple Watch.

- **Inbound** (iPhone → daemon): when the user taps a button the iOS ntfy app
  POSTs to ``{server}/{response_topic}`` with a body like ``approve:<id>`` or
  ``deny:<id>``. The daemon is subscribed to ``{server}/{response_topic}/sse``
  and receives those bodies as SSE ``message`` events. We translate each one
  back into the shape daemon.py's ``_on_permission`` already expects:

      {"cmd": "permission", "id": "<id>", "decision": "once" | "deny"}

Why separate prompt/response topics?
------------------------------------
If we used a single topic, the daemon's own outbound POSTs would appear in its
own SSE stream (ntfy echoes everything subscribed) and we'd have to filter them
out by format. Two topics is simpler: "prompt" is what the iPhone subscribes
to; "response" is what the daemon subscribes to. They never overlap.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, AsyncIterator
from urllib.parse import quote

import httpx

log = logging.getLogger("iwatch_buddy.ntfy")


# --- Pure protocol helpers (easy to unit-test) -----------------------------

def build_notification_headers(
    *, response_url: str, prompt_id: str, tool: str, hint: str,
) -> tuple[str, dict[str, str]]:
    """Build (body, headers) for a single permission-prompt notification.

    The body is shown as the notification text on the Watch. The ``Actions``
    header is what renders the Approve / Deny buttons — ntfy has strict syntax
    for it: semicolon-separated actions, each starts with the action type
    (``http``) and has comma-separated positional fields followed by ``key=value``
    fields. We keep the button labels short because watchOS truncates.
    """
    body = f"{tool}: {hint}" if hint else tool
    # Long hints can overflow the iOS lock-screen preview; trim.
    if len(body) > 300:
        body = body[:297] + "..."

    approve_body = f"approve:{prompt_id}"
    deny_body = f"deny:{prompt_id}"
    # NB: HTTP headers must be ASCII. No emojis in the Actions value — httpx
    # will raise UnicodeEncodeError. The ``Tags`` header below decorates the
    # notification body itself, which is UTF-8.
    # "clear=true" dismisses the notification once the button is pressed.
    actions = (
        f"http, Allow, {response_url}, method=POST, body={approve_body}, clear=true; "
        f"http, Deny, {response_url}, method=POST, body={deny_body}, clear=true"
    )
    headers = {
        "Title": "Claude permission request",
        "Priority": "high",
        "Tags": "warning",
        "Actions": actions,
    }
    return body, headers


def parse_response_body(msg: str) -> tuple[str, str] | None:
    """Parse an incoming response body.

    Expected shape: ``approve:<id>`` or ``deny:<id>``. Returns ``(verb, id)``
    on success, ``None`` on anything unparseable. The id is whatever the
    prompt assigned; we don't validate it here — daemon.py matches against
    the current pending request.
    """
    if not isinstance(msg, str) or ":" not in msg:
        return None
    verb, _, rid = msg.partition(":")
    if verb not in ("approve", "deny") or not rid:
        return None
    return verb, rid


def topic_url(server: str, topic: str) -> str:
    """Compose ``{server}/{topic}`` with proper escaping."""
    return f"{server.rstrip('/')}/{quote(topic, safe='')}"


# --- Async client ----------------------------------------------------------

class NtfyClient:
    """HTTP POST + SSE subscribe client.

    Exposes the same surface as ``ble.BLEClient`` so ``daemon.py`` can treat
    both transports identically.
    """

    def __init__(self, server: str, prompt_topic: str, response_topic: str) -> None:
        if not prompt_topic or not response_topic:
            raise ValueError("prompt_topic and response_topic are required")
        self.server = server.rstrip("/")
        self.prompt_topic = prompt_topic
        self.response_topic = response_topic

        self._client: httpx.AsyncClient | None = None
        self._queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self._sse_task: asyncio.Task[None] | None = None
        self._sse_open = asyncio.Event()  # set once SSE stream delivers its first "open"
        self._connected = False

    # ---- URLs ----

    @property
    def prompt_url(self) -> str:
        return topic_url(self.server, self.prompt_topic)

    @property
    def response_url(self) -> str:
        return topic_url(self.server, self.response_topic)

    @property
    def response_sse_url(self) -> str:
        return f"{self.response_url}/sse"

    @property
    def is_connected(self) -> bool:
        return self._connected

    # ---- lifecycle ----

    async def connect(self, timeout: float = 10.0) -> None:
        """Open an HTTP client and start the SSE listener. Raises on failure."""
        # timeout=None on the client itself; per-call timeouts are set on specific
        # requests. SSE streams must not time out by design.
        self._client = httpx.AsyncClient(timeout=None, follow_redirects=True)
        self._sse_open.clear()
        self._sse_task = asyncio.create_task(self._sse_loop(), name="ntfy-sse")
        try:
            await asyncio.wait_for(self._sse_open.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            await self._shutdown_transport()
            raise RuntimeError(
                f"timed out opening SSE stream to {self.response_sse_url}"
            )
        self._connected = True
        log.info(
            "connected: prompt=%s response=%s",
            self.prompt_url, self.response_sse_url,
        )

    async def disconnect(self) -> None:
        """Tear down the SSE listener and HTTP client."""
        self._connected = False
        await self._shutdown_transport()
        # Signal EOF to daemon.py's `messages()` consumer.
        await self._queue.put(None)

    async def _shutdown_transport(self) -> None:
        if self._sse_task is not None:
            self._sse_task.cancel()
            try:
                await self._sse_task
            except (asyncio.CancelledError, Exception):
                pass
            self._sse_task = None
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:  # noqa: BLE001
                pass
            self._client = None

    # ---- I/O ----

    async def send(self, obj: dict[str, Any]) -> None:
        """Publish a prompt to the iPhone.

        ``obj`` is the snapshot dict daemon.py constructs. We only act on
        ``obj["prompt"]``; empty snapshots (heartbeats with no pending prompt)
        are silently dropped — push notifications don't need heartbeats.
        """
        if self._client is None:
            raise RuntimeError("not connected")
        prompt = obj.get("prompt")
        if not prompt or not isinstance(prompt, dict):
            return
        rid = str(prompt.get("id") or "")
        tool = str(prompt.get("tool") or "tool")
        hint = str(prompt.get("hint") or "")
        if not rid:
            log.warning("send: prompt missing id; skipping")
            return
        body, headers = build_notification_headers(
            response_url=self.response_url,
            prompt_id=rid, tool=tool, hint=hint,
        )
        try:
            r = await self._client.post(
                self.prompt_url, content=body.encode("utf-8"),
                headers=headers, timeout=10.0,
            )
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001
            log.error("POST to %s failed: %s", self.prompt_url, e)
            raise

    async def messages(self) -> AsyncIterator[dict[str, Any]]:
        """Yield translated responses from the watch. Ends on disconnect."""
        while True:
            item = await self._queue.get()
            if item is None:
                return
            yield item

    # ---- internals ----

    async def _sse_loop(self) -> None:
        """Subscribe to ``{response_topic}/sse`` and push parsed responses.

        Runs until cancelled. On transient errors (network drop, server hiccup)
        it reconnects with exponential backoff. The outer daemon's reconnect
        loop is a safety net but this inner one handles the common case of
        idle stream drops without churning the whole session.
        """
        assert self._client is not None
        backoff = 1.0
        while True:
            try:
                async with self._client.stream(
                    "GET", self.response_sse_url,
                    headers={"Accept": "text/event-stream"},
                ) as resp:
                    if resp.status_code != 200:
                        log.error("SSE GET %s → %d", self.response_sse_url, resp.status_code)
                        # Hard-fail so the caller sees the problem.
                        self._connected = False
                        await self._queue.put(None)
                        return

                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].lstrip()
                        ev = _safe_json(payload)
                        if ev is None:
                            continue
                        kind = ev.get("event")
                        if kind == "open":
                            self._sse_open.set()
                            backoff = 1.0
                            continue
                        if kind == "keepalive":
                            continue
                        if kind != "message":
                            log.debug("ignoring sse event: %s", kind)
                            continue
                        msg_text = ev.get("message")
                        if not isinstance(msg_text, str):
                            continue
                        parsed = parse_response_body(msg_text.strip())
                        if parsed is None:
                            log.debug("unparseable response body: %r", msg_text[:80])
                            continue
                        verb, rid = parsed
                        self._queue.put_nowait({
                            "cmd": "permission",
                            "id": rid,
                            "decision": "once" if verb == "approve" else "deny",
                        })
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("SSE stream error: %s; retry in %.0fs", e, backoff)
                try:
                    await asyncio.sleep(backoff)
                except asyncio.CancelledError:
                    raise
                backoff = min(backoff * 2, 30.0)


def _safe_json(text: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None
