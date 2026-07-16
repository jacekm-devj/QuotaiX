# Hooki QuotaiX — licznik aktywnych sesji Claude Code

Po skonfigurowaniu hooków widget QuotaiX pokazuje liczbę aktualnie
działających sesji Claude Code (⚡n). Hook to samodzielny skrypt
(`quotaix_hook.py`, wyłącznie stdlib), który dopisuje stan sesji do
`%APPDATA%/QuotaiX/sessions.json`. QuotaiX tylko czyta ten plik.

## Instalacja

Dopisz do `~/.claude/settings.json` (scal z istniejącą sekcją `hooks`,
jeśli już ją masz). Podmień ścieżkę na swoją lokalizację repo:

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

Sesje w WSL: dodaj analogiczny wpis w `~/.claude/settings.json` wewnątrz
dystrybucji, wskazując skrypt przez ścieżkę do dysku Windows, np.
`python3 /mnt/c/repos/QuotaiX/hooks/quotaix_hook.py` — skrypt sam zapisze
do katalogu konfiguracyjnego danego środowiska.

## Jak to działa

| Zdarzenie | Efekt |
|---|---|
| `SessionStart` | dodaje sesję (id + katalog projektu) |
| `SessionEnd` | usuwa sesję |
| `Stop`, `Notification` | odświeża znacznik aktywności |
| brak aktywności > 12 h | wpis usuwany automatycznie |

Hook zawsze kończy się kodem 0 — nawet gdy coś pójdzie nie tak, nie
przeszkadza w pracy Claude Code.

Licznik można ukryć ustawiając `"show_sessions": false` w
`%APPDATA%/QuotaiX/settings.json`.
