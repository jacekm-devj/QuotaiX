# SPEC.md — Specification: QuotaiX

## Goal

An always-visible indicator of Claude Code and OpenAI Codex limits on the
Windows 10/11 taskbar — so there is no need to open a terminal or the
providers' websites, and so a limit never comes as a surprise mid-work.

## Functional requirements

1. A **5h** and a **7d** bar for Claude Code (window usage percentage).
2. Equivalent bars for Codex (session + weekly window) — each provider can be
   enabled/disabled independently.
3. Countdown (hh:mm) to the reset of each window.
4. A tray icon per enabled provider, with a badge showing the 5h window usage %;
   tooltip with the full values; left click = show/hide the taskbar widget.
5. Context menu (tray and widget): Refresh, Models (Claude/Codex on/off),
   Refresh interval, Start with Windows, Reset position, Quit.
6. Warning colors: green < 70%, yellow 70–90%, red > 90%.
7. Background refresh every N seconds (60 by default; configurable).
8. Export of the current state to `%APPDATA%/QuotaiX/usage.json` after every
   poll, so other tools (a stream deck plugin, a status bar, a script) read the
   limits from disk instead of querying the vendor APIs again. Always on, with
   no setting to turn it off. Details in "Limit export" below.

## Data sources (hard requirement)

### Claude Code
- Credentials: `~/.claude/.credentials.json` → the OAuth token field
  (key `claudeAiOauth.accessToken`; verify the exact structure against the
  user's local file).
- Usage: the authorized Anthropic usage endpoint (Bearer token). Extract the
  exact URL and response format from the CodeZeno/Claude-Code-Usage-Monitor code.
- Fallback: if the usage endpoint is unavailable — read the rate-limit headers
  from an ordinary request to the Messages API (the way CodeZeno does it).
- Expired token: run the local `claude` in the background so the CLI refreshes
  the token, then read the file again. Never write credentials yourself.
- WSL support (stage 4): if there are no credentials on Windows, try
  `\\wsl$\<distro>\home\<user>\.claude\.credentials.json`.

### Codex
- Credentials: `$CODEX_HOME/auth.json`, fallback `~/.codex/auth.json`.
- Usage: the ChatGPT/Codex usage/rate-limits endpoint — extract the URL and
  format from CodeZeno or steipete/CodexBar (CLI `codexbar usage -p codex`).
- Expired token: same approach, refresh via the local `codex` CLI.

## Non-functional requirements

- Python 3.11+, PySide6, pywin32, requests. Single process, low CPU usage.
- Zero telemetry; network access only to both providers' usage endpoints.
- Settings: `%APPDATA%/QuotaiX/settings.json`
  (widget position, interval, enabled models, autostart, language in the future).
- Log: `%TEMP%/quotaix.log`, `--diagnose` flag.
- Distribution (stage 5): PyInstaller `--onefile --noconsole`; document in the
  README the known antivirus false positives and the "run from source" alternative.

## Roadmap

### Stage 1 — data core (CLI, no UI)
- `providers/claude.py`, `providers/codex.py`, a shared `UsageSnapshot` model
  (session_pct, weekly_pct, session_resets_at, weekly_resets_at, raw).
- `python -m src.main --cli` prints both providers' limits to the console.
- Unit tests for response parsing (against saved JSON fixtures).
- Definition of done: values match `claude /usage` and the Codex status.

### Stage 2 — tray
- QSystemTrayIcon per provider; % badge drawn dynamically (QPainter).
- Tooltip, context menu, poller thread (QThread) with backoff.
- Definition of done: the app lives in the tray, values update on their own.

### Stage 3 — taskbar widget (the key stage)
- Frameless PySide6 window: `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint`
  + `WS_EX_TOOLWINDOW` style (out of Alt+Tab).
- `win32_taskbar.py`: find `Shell_TrayWnd` (and `Shell_SecondaryTrayWnd` for
  additional monitors), read its rectangle, place the widget over a free
  section of the taskbar. Primary approach: **overlay** (a topmost window
  positioned on the taskbar). Optional approach behind a settings flag:
  `SetParent` into Shell_TrayWnd (works well on Win10; on Win11 stay with the overlay).
- Handle: `SetProcessDpiAwareness` (per-monitor DPI), `WM_DISPLAYCHANGE`
  (resolution/monitor changes), `explorer.exe` restart (detect that
  Shell_TrayWnd is gone and re-embed), widget dragging and position saving.
- Definition of done: the widget sits stably on the taskbar in a multi-monitor
  configuration with mixed DPI, and survives an explorer restart.

### Stage 4 — polish
- Autostart (Run key in the registry), monitor selection, interval from the menu,
  WSL credentials support, handling of not being logged in (a "log in to the
  claude/codex CLI" state instead of an error).

### Stage 5 — distribution
- PyInstaller build, GitHub Actions release, README with instructions.

### Stage 6 (future) — active sessions
- Claude Code hooks (SessionStart / Stop / Notification) append state to
  `%APPDATA%/QuotaiX/sessions.json`; the widget shows the number of active
  sessions and their projects. The hook architecture mirrors the user's
  existing toast-notifier project.

## Limit export (usage.json)

QuotaiX polls both providers anyway, so it publishes the result for other
tools: `core/export.py` writes `%APPDATA%/QuotaiX/usage.json` after every
successful and every failed poll (`app.py`: `_on_snapshot`, `_on_poll_failed`).
The write is atomic (tmp + `replace`, like `core/settings.py`) and a failure
only reaches the log — the export must never take down polling or the UI.

- Format: `{"version": 1, "updatedAt": <UTC ISO 8601 with Z>, "providers": [...]}`.
  A provider entry carries `name`, `label`, `ok`, `error`, `errorText`,
  `fetchedAt` and `windows` (plus `scoped` and `resetCredits`); consumers
  ignore fields they do not know.
- `providers` holds only the providers enabled in the settings, always in the
  order claude, codex.
- `windows` holds only the windows a provider really reports — a window with
  no percentage is left out. Codex having no 5h window is a normal state, not
  an error. `key`: `session` / `weekly`, `label`: `5h` / `7d`.
- On an error: `ok: false`, `error` is one of `no_credentials`,
  `auth_required`, `token_expired`, `request_failed`, `unknown`, and
  `errorText` is the exception message. The last known `windows` and the
  `fetchedAt` of the last successful read are kept, so a consumer can grey
  them out the way the taskbar widget does. Empty until the first success.
- No secrets: never a token, credentials or `UsageSnapshot.raw` — the file is
  meant to be copied to another machine (e.g. over a redirected RDP drive).

## Out of scope (do not implement)
- Browser cookies and any kind of custom login.
- Providers other than Claude and Codex (the providers/ architecture should
  nevertheless make it easy to add more).
- Cost tracking from JSONL logs (may come back later).
