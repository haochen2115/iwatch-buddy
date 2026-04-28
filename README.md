# iwatch-buddy

Mirror Claude Code `PermissionRequest` hooks to your **Apple Watch** via
[ntfy.sh](https://ntfy.sh) push notifications.

This is a sibling of [cli-buddy](https://github.com/haochen2115/cli-buddy)
(which targets the M5 hardware buddy). Instead of BLE, iwatch-buddy uses
HTTP + SSE to ntfy.sh — push notifications are delivered to the ntfy iOS app
on your iPhone, and iOS auto-mirrors them (including action buttons) to your
paired Apple Watch. No custom Watch app, no Developer account, no Bluetooth.

```
┌─────────────────┐  stdin   ┌──────────────────┐ HTTP POST  ┌──────────┐       ┌───────┐
│ claude /        │─subproc─►│ iwatch-buddy     │───────────►│ ntfy.sh  │─APNs─►│iPhone │
│ claude-internal │◄decision─│  daemon (serve)  │◄──SSE──────│          │◄──────│ ntfy  │
└─────────────────┘          └──────────────────┘            └──────────┘       └───┬───┘
                                                                        mirrors to ▼
                                                                          Apple Watch
                                                             ← tap Allow/Deny →
```

**Design**: the terminal dialog is unchanged. The Watch is a second approval
channel — whoever answers first (keyboard or wrist) wins. If anything goes
wrong (daemon down, ntfy unreachable, timeout) the hook silently falls
through and you still get Claude Code's terminal dialog. The hook is never
allowed to *deny* something Claude Code wouldn't have denied on its own.

## Status

Alpha. Python 3.10+. Tested on macOS but the transport is OS-agnostic.

## Requirements

- Python 3.10+
- An iPhone with the [ntfy iOS app](https://apps.apple.com/app/ntfy/id1625396347) installed
- An Apple Watch paired to that iPhone (notification mirroring on by default)
- Internet access on the machine running the daemon

## Install

```bash
pip install -e .          # from this repo
# or: pipx install iwatch-buddy    (once published)
```

## Quick Start

1. **Install ntfy on iPhone** and subscribe to two topic names you make up:
   - `claude-prompt-<your-random-string>`   — iPhone subscribes
   - `claude-resp-<your-random-string>`     — daemon subscribes
   
   The topic names are your only credential on public ntfy.sh — pick long
   random strings (e.g. include some random bytes). Anyone who guesses the
   name gets your prompts.

2. **Configure + test on your Mac**:
   ```bash
   iwatch-buddy setup \
     --prompt-topic   claude-prompt-hao-x7k9m2q \
     --response-topic claude-resp-hao-x7k9m2q
   ```
   This sends a test notification. If your iPhone/Watch lights up, you're set.

3. **Install the Claude Code hook**:
   ```bash
   iwatch-buddy install-hook --tool claude --path ~/.claude/settings.json
   ```

4. **Run the daemon** (keep this terminal open):
   ```bash
   iwatch-buddy serve
   ```

5. Use Claude Code normally. When it asks for permission, tap Allow / Deny
   on your Watch.

To remove: `Ctrl-C` the daemon, then `iwatch-buddy uninstall-hook --tool claude`.

## Commands

| Command | What it does |
|---|---|
| `iwatch-buddy setup`                              | Interactively configure ntfy topics, save to `~/.iwatch-buddy/config.toml`, send a test notification. |
| `iwatch-buddy install-hook --tool X --path P`     | Append our entry to `hooks.PermissionRequest[]` in `P`. Writes a `.bak`. Idempotent. |
| `iwatch-buddy uninstall-hook --tool X`            | Remove that entry. Reads path from `~/.iwatch-buddy/state.json` unless `--path` given. |
| `iwatch-buddy serve`                              | Foreground daemon. Holds the SSE subscription, serves hook requests over `~/.iwatch-buddy/daemon.sock`. Ctrl-C to stop. |
| `iwatch-buddy hook --tool X`                      | Internal. Called by Claude Code per the installed hook config. |

## Files

- `~/.iwatch-buddy/config.toml` — ntfy server + topic names (mode 0600)
- `~/.iwatch-buddy/state.json`  — which tools have hooks installed where
- `~/.iwatch-buddy/daemon.sock` — IPC socket (mode 0600)
- `~/.iwatch-buddy/daemon.log`  — rotating log

## Hook protocol

When Claude Code is about to show a permission dialog, it invokes our hook
subprocess with a JSON event on stdin:

```json
{
  "hook_event_name": "PermissionRequest",
  "tool_name": "Bash",
  "tool_input": {"command": "rm -rf /tmp/foo"},
  "session_id": "…"
}
```

The hook connects to the daemon over UDS and writes:

```json
{"op":"prompt", "tool":"Bash", "hint":"rm -rf /tmp/foo"}
```

The daemon replies with one of:

```json
{"op":"decision", "behavior":"allow"}
{"op":"decision", "behavior":"deny"}
{"op":"fallthrough", "reason":"<why>"}
```

Fallthrough reasons: `bad_request`, `bad_op`, `busy`, `ntfy_down`,
`timeout_or_cancel`, `send_failed`, `server_error`.

On a decision, the hook writes `hookSpecificOutput` JSON to stdout. On
fallthrough (or any error) the hook exits 0 with empty stdout — Claude Code
then shows its normal terminal dialog.

## How the ntfy notification is assembled

For a prompt with id `abc123`, tool `Bash`, hint `rm -rf /tmp/foo`, the
daemon sends a single POST:

```
POST https://ntfy.sh/<prompt-topic>
Content-Type: text/plain
Title: Claude permission request
Priority: high
Tags: lock
Actions: http, ✅ Allow, https://ntfy.sh/<response-topic>, method=POST, body=approve:abc123, clear=true;
         http, ❌ Deny,  https://ntfy.sh/<response-topic>, method=POST, body=deny:abc123,    clear=true

Bash: rm -rf /tmp/foo
```

When you tap Allow on the Watch, the iOS ntfy app POSTs `approve:abc123` to
the response topic. The daemon's SSE subscription picks that up and resolves
the pending prompt. `deny:abc123` works the same way.

## Fail-safe behaviour

| Scenario | Result |
|---|---|
| Daemon not running              | hook silent → terminal dialog |
| ntfy.sh unreachable             | daemon → `fallthrough` → terminal dialog |
| Another prompt already pending  | daemon → `busy` → terminal dialog |
| No response within ~24 s        | daemon → `fallthrough` → terminal dialog |
| `exit 2` (denies the tool)      | **never**. Comms failures never become denials. |

## Known limitations

- One prompt at a time (mirrors cli-buddy; rare to have two concurrent prompts)
- No automatic daemon start on login (run `serve` from a shell, tmux, or your own launchd plist)
- Public ntfy.sh: topic names are the only credential. Use long random strings
  or self-host ntfy and pass `--server` (self-host config writes to `config.toml`)
- iPhone must have a network connection to receive notifications

## Development

```bash
python3 -m venv venv && . venv/bin/activate
pip install -e ".[dev]"
pytest
```

## Licence

MIT.
