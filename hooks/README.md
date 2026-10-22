# QuotaiX hooks — active Claude Code session counter

Once the hooks are configured, the QuotaiX widget shows the number of
currently running Claude Code sessions (⚡n). The hook is a standalone script
(`quotaix_hook.py`, stdlib only) that appends session state to
`%APPDATA%/QuotaiX/sessions.json`. QuotaiX only reads that file.

## Installation

Add the following to `~/.claude/settings.json` (merge it with your existing
`hooks` section if you already have one). Replace the path with your own repo
location:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python C:\\repos\\QuotaiX\\hooks\\quotaix_hook.py"
          }
        ]
      }
    ],
    "SessionEnd": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python C:\\repos\\QuotaiX\\hooks\\quotaix_hook.py"
          }
        ]
      }
    ],
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python C:\\repos\\QuotaiX\\hooks\\quotaix_hook.py"
          }
        ]
      }
    ],
    "Notification": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "python C:\\repos\\QuotaiX\\hooks\\quotaix_hook.py"
          }
        ]
      }
    ]
  }
}
```

Sessions in WSL: add an equivalent entry to `~/.claude/settings.json` inside
the distro, pointing at the script through its Windows drive path, e.g.
`python3 /mnt/c/repos/QuotaiX/hooks/quotaix_hook.py` — the script writes to
the config directory of whichever environment it runs in.

A second Claude subscription in its own config dir (`CLAUDE_CONFIG_DIR`,
e.g. `~/.claude-work`) reads its own `settings.json` there — add the same
entries to it. All accounts write to the one `sessions.json`, so ⚡n counts
the sessions of every account that has the hooks.

## How it works

| Event | Effect |
|---|---|
| `SessionStart` | adds the session (id + project directory) |
| `SessionEnd` | removes the session |
| `Stop`, `Notification` | refreshes the activity timestamp |
| no activity for > 12 h | the entry is removed automatically |

The hook always exits with code 0 — even when something goes wrong, it does
not get in the way of Claude Code.

The counter can be hidden by setting `"show_sessions": false` in
`%APPDATA%/QuotaiX/settings.json`.
