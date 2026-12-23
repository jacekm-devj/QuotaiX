# QuotaiX

A lightweight **Windows 10/11** taskbar widget that shows your **Claude Code**
and **OpenAI Codex** usage limits live — so a limit never catches you off guard
mid-task.

- **5h** and **7d** bars for Claude Code (usage percentage + countdown to reset),
- matching windows (session + weekly) for Codex,
- tray icons with a badge showing 5h-window usage % (Claude = square, Codex = circle),
- warning colors: 🟢 < 70 %, 🟡 70–90 %, 🔴 > 90 %,
- a counter of active Claude Code sessions (⚡n, optional hooks),
- zero telemetry — the only network connections are the Anthropic and
  OpenAI/ChatGPT usage endpoints.

## Installation

### Prerequisites

QuotaiX **has no login of its own** — it reads the credentials written by the
official CLIs. Before you start the app, sign in to at least one of them:

```
claude   # Claude Code CLI — creates ~/.claude/.credentials.json
codex    # Codex CLI — creates ~/.codex/auth.json
```

### Option A: prebuilt binary from Releases (recommended)

1. Go to the [Releases](../../releases) page and download `QuotaiX-vX.Y.Z.exe`
   from the latest release.
2. (Optional) verify the checksum against the bundled `.sha256` file:
   `certutil -hashfile QuotaiX-vX.Y.Z.exe SHA256`.
3. Move the file wherever you want it (e.g. `C:\Tools\QuotaiX\`) and run it.
4. The app shows up as tray icons plus a widget on the taskbar.
5. To have it start with the system: right-click the tray icon →
   **Start with Windows**.

> **Note — antivirus software.** Binaries built with PyInstaller (`--onefile`)
> are sometimes flagged incorrectly by certain antivirus products (a known
> false positive affecting many open source Python projects). The build runs
> entirely on GitHub Actions from this repository, and every release ships with
> a SHA-256 hash. If you would rather not trust the binary, use option B.

### Option B: run from source

Requires Python 3.11+.

```
git clone https://github.com/jacekm-devj/QuotaiX.git
cd QuotaiX
pip install -r requirements.txt
python -m src.main
```

The same **Start with Windows** toggle handles autostart from source — the
registry entry then points at `pythonw.exe` + `run_quotaix.py`.

### First run — quick check

```
python -m src.main --cli
```

prints your current limits to the console (or a "not signed in" message if the
credentials are missing). It is the fastest way to confirm everything works
before you launch the full widget.

## How it works

### Where the data comes from

**Exclusively from local CLI credentials** — the app never stores anything and
never signs in on its own:

| Provider | Credentials | Usage endpoint |
|---|---|---|
| Claude Code | `~/.claude/.credentials.json` (including from a WSL distro) | `api.anthropic.com/api/oauth/usage` |
| Codex | `$CODEX_HOME/auth.json` or `~/.codex/auth.json` | `chatgpt.com/backend-api/wham/usage` |
| Antigravity (`agy`, off by default) | Windows Credential Manager entry `gemini:antigravity` | `daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary` |

Antigravity's endpoints are undocumented and were read off the CLI itself.
Its widget block shows the Gemini group's windows; other model groups (Claude
and GPT, Gemini 4 Argon) appear as per-model rows in the detail panel. As of
October 2026 the server returns only the Claude/GPT group to third-party
clients, so Gemini's 5h window comes from per-model quotas and its weekly
window and Argon are not shown yet.

The refresh cycle (every 60 s by default, configurable from the menu):

1. QuotaiX reads the token from the CLI credentials file.
2. If the token has expired, it runs the local `claude`/`codex` in the
   background — the CLI refreshes the token and rewrites the file, then QuotaiX
   reads the file again. The app **never** refreshes or writes tokens itself.
3. It asks the usage endpoint for window usage percentages and reset times.
   For Claude, when the usage endpoint does not respond, it falls back to the
   rate-limit headers from a plain Messages API request.
4. The result lands on the tray icons and the widget. A network error never
   crashes the app — the widget shows "?" and retries with a growing delay
   (exponential backoff, capped at 15 min); the previous values stay visible,
   dimmed.

### A second Claude subscription

A Claude account kept in its own CLI config dir (started with
`CLAUDE_CONFIG_DIR=~/.claude-work claude`) is found automatically: every
`~/.claude-<name>` dir holding a `.credentials.json` becomes an account
labelled after `<name>` ("Work"). It gets its own block on the widget — the
Clawd mark with the label's first letter as a badge — its own tray icon, a
toggle under Models and an entry named `claude-work` in `usage.json`. Dirs are
looked up at startup, so restart QuotaiX after signing in to a new one.

To rename one, change its badge, or add a dir named differently, list it in
settings.json — an entry for a discovered dir overrides it:

```json
"claude_accounts": [
  {"label": "Work", "config_dir": "C:/Users/me/.claude-work", "badge": "W"}
]
```

### Interface elements

- **Taskbar widget** — a compact bar with two rows per provider:
  `5h ▓▓░ 34% 01:30` (percentage + hh:mm countdown to reset). By default it
  settles into the free space on the taskbar next to the clock.
- **Tray icons** — one per enabled provider; the badge shows 5h-window usage
  %, and the tooltip shows the full values. **Left-click** shows/hides the
  widget.
- **Context menu** (right-click the tray icon or the widget): Refresh, Models
  (Claude/Codex on/off), Refresh interval, Monitor, Start with Windows, Reset
  position, Quit.
- **Dragging** — you can drag the widget anywhere; the position is saved
  automatically, and "Reset position" restores the default.

The widget survives an `explorer.exe` restart (a watchdog notices the taskbar
disappearing and re-attaches) as well as resolution/monitor changes
(`WM_DISPLAYCHANGE`). Multi-monitor setups with mixed DPI are supported — pick
the monitor from the menu.

### Active session counter (optional)

QuotaiX can show how many Claude Code sessions are currently running (⚡n on
the widget). This requires adding hooks to `~/.claude/settings.json` — see
[hooks/README.md](hooks/README.md) for instructions. Without the hooks the
counter simply does not appear.

### Session status from another tool (optional)

A session dashboard that knows more than the hooks — which session waits for
your answer, which one just finished — can write a small summary, and the
widget then shows three badges in place of ⚡n: `! n` waiting for you (red),
`▶ n` working (green) and `✓ n` done recently (blue); a zero badge stays, faint. The detail popup lists the
sessions by name, with their project and the question they wait on. Set in
`%APPDATA%/QuotaiX/settings.json`:

```json
{
  "status_file": "%TEMP%/claude-dashboard/panel-summary.json",
  "status_command": "wt.exe -w _quake focus-tab -t 0"
}
```

`status_command` (optional) runs when you click a badge, e.g. to open that
dashboard; `{group}` in it becomes the group of the badge clicked (`waiting`,
`working` or `done`), so the dashboard can open filtered. Without it the click
opens the popup. When more sessions start to wait, the red badge blinks for a
few seconds. The file is read every 3 s; its format is described in
[src/core/status.py](src/core/status.py). When it is missing or its
`updated_at` is older than a minute (the writer is not running) the badges
turn faint with a dash instead of a number.

### Config files and logs

| What | Where |
|---|---|
| Settings | `%APPDATA%/QuotaiX/settings.json` |
| Active sessions | `%APPDATA%/QuotaiX/sessions.json` |
| Exported limits | `%APPDATA%/QuotaiX/usage.json` |
| Log | `%TEMP%/quotaix.log` |

`usage.json` is written after every poll and exists for other tools to read —
a stream deck plugin, a status bar, a script — so that they get the current
limits without querying the vendor APIs themselves. It contains only provider
names, percentages and reset times: no tokens, no credentials and no raw API
responses, so it is safe to copy to another machine.

Handy startup flags:

```
python -m src.main --cli      # one-off printout of limits in the console
python -m src.main --diagnose # detailed diagnostic log
python -m src.main --version  # version number
```

To nudge the widget from its automatic spot by the clock — for instance to
clear a custom tray tool — set `widget_offset_x` / `widget_offset_y` in
settings.json (pixels; negative x moves left, negative y moves up). Unlike a
dragged position, the offset rides along with the automatic anchoring, so it
survives resolution and size changes. It is ignored once you drag the widget,
since that pins an absolute spot; "Reset position" clears the drag and returns
to the auto spot plus the offset.

By default the widget samples the taskbar's colour and paints its background
to match, so it blends into the bar. Because the taskbar is translucent, that
colour is the composited on-screen value and can shift slightly with the
wallpaper behind it. For a fixed, exact match set `widget_bg` in settings.json
to a hex colour (e.g. `"#1c252f"`); leave it `null` to keep auto-matching.

The `attach_to_taskbar` flag in settings.json (`false` by default) enables
experimental embedding of the widget inside the taskbar (`SetParent`) — it
works well on Win10; on Win11, stick with the overlay.

## Releasing a new version

Releases are built by GitHub Actions (Windows, PyInstaller `--onefile
--noconsole`), which publishes `QuotaiX-vX.Y.Z.exe` plus a SHA-256 checksum
with automatic release notes. The procedure:

1. Bump the number in [`src/version.py`](src/version.py) (e.g. `0.2.0`),
   commit, and push to `main`.
2. Kick off the release in one of two ways:
   - **From the browser:** the **Actions → Release → Run workflow** tab, enter
     the version number (e.g. `0.2.0`). The workflow creates the `v0.2.0` tag
     and the release itself.
   - **From the terminal:** `git tag v0.2.0 && git push origin v0.2.0`.
3. The workflow refuses to publish if the tag does not match `src/version.py` —
   a safeguard against releasing a binary with the wrong number.

## Development

```
pip install -r requirements-dev.txt
python -m pytest tests/
```

Structure: `src/providers/` is pure logic (no UI — it will be ported to the
iOS version), `src/ui/` is PySide6 + win32, and `src/core/` holds the poller,
scheduling, and settings. Architecture details: `SPEC.md`. The unit tests
(response parsing, scheduling, hooks) need neither PySide6 nor Windows — CI
runs them on Ubuntu and Windows on every push.
