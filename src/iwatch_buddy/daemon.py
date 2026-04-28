"""The iwatch-buddy daemon: holds the ntfy.sh SSE subscription and serves hook requests.

Architecture (one asyncio loop)::

    ┌─ outer reconnect loop (1→2→5→10→30s backoff) ──────┐
    │  each iteration:                                    │
    │    open NtfyClient (starts SSE subscription)        │
    │    launch reader task                               │
    │    run until it crashes → retry                     │
    └─────────────────────────────────────────────────────┘

    UDS server stays up across reconnects. Hook requests that arrive while
    the ntfy stream is down get ``fallthrough`` (reason=``ntfy_down``), so
    Claude Code still sees its terminal dialog.

IPC on the Unix socket uses JSON-lines. Schema::

    hook → daemon:  {"op":"prompt", "tool":"Bash", "hint":"rm -rf /tmp/foo"}
    daemon → hook:  {"op":"decision", "behavior":"allow"|"deny"}
                    {"op":"fallthrough", "reason":"..."}

No heartbeats: ntfy is a push pipe, not a long-lived BLE link. A prompt is
POSTed once when it becomes pending; if the ``serve`` dies the Watch
notification persists harmlessly (tapping it eventually hits a dead daemon
and the hook times out → fallthrough).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import signal
import uuid
from dataclasses import dataclass
from typing import Any

from iwatch_buddy import ntfy, paths
from iwatch_buddy.config import NtfyConfig

log = logging.getLogger("iwatch_buddy.daemon")

PROMPT_TIMEOUT_S = 24.0  # < hook.py's IPC timeout (< Claude's 30 s).

# Reconnect backoff schedule. Indexes past the end cap at the last value.
RECONNECT_BACKOFF_S: tuple[float, ...] = (1.0, 2.0, 5.0, 10.0, 30.0)


@dataclass
class Pending:
    """The single in-flight approval (we only support one at a time)."""
    id: str
    tool: str
    hint: str
    future: asyncio.Future  # resolved to {"behavior":"allow"|"deny"} or None


class Daemon:
    def __init__(self, cfg: NtfyConfig) -> None:
        self.cfg = cfg
        self.client: ntfy.NtfyClient | None = None
        self.pending: Pending | None = None
        self._stop = asyncio.Event()         # overall shutdown (signal or fatal)
        self._session_end = asyncio.Event()  # one session ended; recycle
        self._connected = asyncio.Event()    # client is currently alive

    # ------------------------------------------------------------------
    # Entry point
    # ------------------------------------------------------------------
    async def run(self) -> int:
        sock_path = paths.socket_path()
        paths.ensure_home()
        # Clean a stale socket from a previous run.
        if sock_path.exists():
            try:
                sock_path.unlink()
            except OSError:
                pass

        self._install_signal_handlers()

        server = await asyncio.start_unix_server(
            self._handle_client, path=str(sock_path),
        )
        os.chmod(sock_path, 0o600)
        log.info("daemon listening on %s", sock_path)

        try:
            async with server:
                await self._reconnect_loop()
        finally:
            with contextlib.suppress(FileNotFoundError):
                sock_path.unlink()
            log.info("daemon stopped")
        return 0

    # ------------------------------------------------------------------
    # Outer reconnect loop
    # ------------------------------------------------------------------
    async def _reconnect_loop(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            ok = await self._run_one_session()
            if self._stop.is_set():
                break
            # Reset backoff on clean session; climb on back-to-back failures.
            if ok:
                attempt = 0
            delay = RECONNECT_BACKOFF_S[min(attempt, len(RECONNECT_BACKOFF_S) - 1)]
            attempt += 1
            log.info("ntfy session ended; reconnecting in %.0fs", delay)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
                break  # stop fired → exit outer loop
            except asyncio.TimeoutError:
                pass

    async def _run_one_session(self) -> bool:
        """One connect/run/disconnect cycle.

        Returns True if we ever reached the "connected" state.
        """
        self._session_end.clear()
        self._connected.clear()

        try:
            self.client = ntfy.NtfyClient(
                self.cfg.server, self.cfg.prompt_topic, self.cfg.response_topic,
            )
            await self.client.connect(timeout=10.0)
        except Exception as e:  # noqa: BLE001
            log.error("ntfy connect failed: %s", e)
            self.client = None
            return False

        self._connected.set()
        log.info(
            "connected; prompt_topic=%s response_topic=%s",
            self.cfg.prompt_topic, self.cfg.response_topic,
        )

        reader_task = asyncio.create_task(self._reader(), name="ntfy-reader")

        stop_wait = asyncio.create_task(self._stop.wait())
        end_wait = asyncio.create_task(self._session_end.wait())
        try:
            await asyncio.wait(
                {stop_wait, end_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for t in (stop_wait, end_wait, reader_task):
                t.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
            self._connected.clear()
            # Cancel any in-flight prompt; hook gets fallthrough.
            if self.pending is not None and not self.pending.future.done():
                self.pending.future.set_result(None)
            if self.client is not None:
                await self.client.disconnect()
                self.client = None
        return True

    # ------------------------------------------------------------------
    # Signal / shutdown
    # ------------------------------------------------------------------
    def _install_signal_handlers(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, self._stop.set)

    # ------------------------------------------------------------------
    # Reader: dispatch permission responses to the pending future.
    # ------------------------------------------------------------------
    async def _reader(self) -> None:
        assert self.client is not None
        try:
            async for obj in self.client.messages():
                if obj.get("cmd") == "permission":
                    self._on_permission(obj)
                else:
                    log.debug("ignored msg: %s", obj)
        except Exception as e:  # noqa: BLE001
            log.error("reader crashed: %s", e)
        finally:
            # Stream dead → recycle session.
            self._session_end.set()

    def _on_permission(self, obj: dict[str, Any]) -> None:
        rid = obj.get("id")
        decision = obj.get("decision")
        if self.pending is None or self.pending.future.done():
            log.debug("stray permission response (no pending): %s", obj)
            return
        if self.pending.id != rid:
            log.debug("permission for stale id %s (want %s)", rid, self.pending.id)
            return
        if decision == "once":
            result = {"behavior": "allow"}
        elif decision == "deny":
            result = {"behavior": "deny"}
        else:
            log.warning("unknown decision %r; fallthrough", decision)
            result = None
        self.pending.future.set_result(result)

    # ------------------------------------------------------------------
    # UDS server: one short-lived hook connection at a time.
    # ------------------------------------------------------------------
    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
    ) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=2.0)
            if not line:
                return
            try:
                req = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                await self._write(writer, {"op": "fallthrough", "reason": "bad_request"})
                return

            if not isinstance(req, dict) or req.get("op") != "prompt":
                await self._write(writer, {"op": "fallthrough", "reason": "bad_op"})
                return

            if self.pending is not None and not self.pending.future.done():
                await self._write(writer, {"op": "fallthrough", "reason": "busy"})
                return

            if (
                not self._connected.is_set()
                or self.client is None
                or not self.client.is_connected
            ):
                await self._write(writer, {"op": "fallthrough", "reason": "ntfy_down"})
                return

            rid = uuid.uuid4().hex[:12]
            loop = asyncio.get_running_loop()
            self.pending = Pending(
                id=rid,
                tool=str(req.get("tool") or "tool"),
                hint=str(req.get("hint") or ""),
                future=loop.create_future(),
            )

            # Push prompt immediately (one HTTP POST → one APNs notification).
            try:
                await self.client.send({
                    "prompt": {"id": rid, "tool": self.pending.tool, "hint": self.pending.hint},
                })
            except Exception as e:  # noqa: BLE001
                log.error("prompt POST failed: %s", e)
                self.pending = None
                await self._write(writer, {"op": "fallthrough", "reason": "send_failed"})
                return

            # React to hook-process disconnect (e.g. user killed Claude Code).
            watcher = asyncio.create_task(self._watch_disconnect(reader))

            try:
                result = await asyncio.wait_for(
                    self.pending.future, timeout=PROMPT_TIMEOUT_S,
                )
            except asyncio.TimeoutError:
                result = None
            finally:
                watcher.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await watcher
                self.pending = None

            if result is None:
                await self._write(writer, {"op": "fallthrough", "reason": "timeout_or_cancel"})
            else:
                await self._write(writer, {"op": "decision", **result})
        except Exception as e:  # noqa: BLE001
            log.error("client handler error: %s", e)
            with contextlib.suppress(Exception):
                await self._write(writer, {"op": "fallthrough", "reason": "server_error"})
        finally:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    async def _watch_disconnect(self, reader: asyncio.StreamReader) -> None:
        """If the hook-proxy closes the socket, cancel the pending future."""
        try:
            while True:
                data = await reader.read(64)
                if not data:
                    break
        except Exception:  # noqa: BLE001
            pass
        if self.pending is not None and not self.pending.future.done():
            log.info("hook client disconnected; cancelling pending prompt")
            self.pending.future.set_result(None)

    async def _write(self, writer: asyncio.StreamWriter, obj: dict[str, Any]) -> None:
        writer.write((json.dumps(obj) + "\n").encode("utf-8"))
        await writer.drain()


def run_daemon(cfg: NtfyConfig) -> int:
    """Blocking entry point for the ``serve`` CLI command."""
    daemon = Daemon(cfg)
    return asyncio.run(daemon.run())


# ---- Minimal file logging setup ------------------------------------------

def configure_logging() -> None:
    import logging.handlers
    paths.ensure_home()
    root = logging.getLogger("iwatch_buddy")
    root.setLevel(logging.INFO)
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s %(levelname)-5s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(
        paths.log_path(), maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    root.addHandler(fh)
    root.addHandler(sh)
