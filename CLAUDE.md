# CLAUDE.md — QuotaiX

**QuotaiX** (quota + AI + X) — nazwa marki. Ten projekt to wersja Windows
("QuotaiX Bar"); w przyszłości powstanie siostrzana aplikacja iOS, dlatego
logika providerów (endpointy, parsowanie odpowiedzi) ma być czysto oddzielona
od UI i dobrze udokumentowana — będzie przepisywana do Swifta.

## Czym jest ten projekt

Lekki widget na pasek zadań Windows 10/11 (wzorowany na CodeZeno/Claude-Code-Usage-Monitor
i steipete/CodexBar), który pokazuje na żywo limity użycia:

- **Claude Code** — okno 5h i 7d, procent zużycia, odliczanie do resetu
- **OpenAI Codex** — okno 5h i tygodniowe, procent zużycia, odliczanie do resetu

Pełna specyfikacja i plan etapów: patrz `SPEC.md`. Zawsze czytaj SPEC.md przed
rozpoczęciem pracy nad nowym etapem.

## Kluczowe decyzje (nie zmieniaj bez pytania)

1. **Źródło danych: WYŁĄCZNIE lokalne credentiale CLI.**
   - Claude: token OAuth z `~/.claude/.credentials.json`
   - Codex: `$CODEX_HOME/auth.json` lub `~/.codex/auth.json`
   - ŻADNYCH cookies przeglądarki, żadnego logowania w aplikacji, żadnego
     zapisywania credentiali przez aplikację. Aplikacja tylko czyta te pliki.
   - Wygasły token: NIE odświeżamy go sami — wywołujemy lokalne CLI
     (`claude` / `codex`), które robi refresh, po czym czytamy plik ponownie.

2. **Stack:** Python 3.11+, PySide6 (UI), pywin32 (integracja z paskiem zadań),
   requests (HTTP). Bez Electrona, bez tkintera, bez frameworków webowych.

3. **Prywatność:** zero telemetrii, jedyne połączenia sieciowe to endpointy
   usage Anthropic i OpenAI/ChatGPT. Żadnych innych hostów.

4. **Target:** Windows 10 (główny, u użytkownika) i Windows 11. Multi-monitor
   i DPI-awareness są wymagane od etapu 3.

## Struktura projektu

```
src/
  providers/          # logika per-provider
    claude.py         # odczyt credentiali + klient usage API Anthropic
    codex.py          # odczyt credentiali + klient usage API Codex
    base.py           # wspólny interfejs: UsageSnapshot(session_pct, weekly_pct, resets_at, ...)
  ui/
    tray.py           # ikona/ikony w trayu z badge % (QSystemTrayIcon)
    taskbar_widget.py # okno-widget nad paskiem zadań (frameless, topmost)
    win32_taskbar.py  # pywin32: Shell_TrayWnd, pozycjonowanie, DPI, WM_DISPLAYCHANGE
  core/
    poller.py         # wątek odświeżający (QThread), cache, backoff przy błędach
    settings.py       # %APPDATA%/QuotaiX/settings.json
  main.py             # entrypoint
tests/
```

## Konwencje

- Type hints wszędzie, dataclassy dla modeli danych.
- Logowanie przez `logging` do `%TEMP%/quotaix.log`; flaga `--diagnose`.
- Błędy sieci/parsowania nigdy nie crashują UI — widget pokazuje stan "?" i
  ponawia z backoffem.
- Sekrety (tokeny) nigdy nie trafiają do logów.
- Commituj małymi krokami, po każdym etapie z SPEC.md aplikacja musi się uruchamiać.

## Uruchamianie

```
pip install -r requirements.txt
python -m src.main            # pełny widget
python -m src.main --cli      # jednorazowy wydruk limitów w konsoli (etap 1)
python -m src.main --diagnose # log diagnostyczny
```

## Repozytoria referencyjne

Gdy brakuje szczegółów (dokładne URL-e endpointów, format odpowiedzi, nagłówki),
sprawdź implementacje w tych repo zamiast zgadywać:

- https://github.com/CodeZeno/Claude-Code-Usage-Monitor — Rust; wzorzec dla całości:
  odczyt credentiali Claude/Codex, endpointy usage, fallback na nagłówki rate-limit
  z Messages API, refresh tokenów przez CLI, obsługa WSL
- https://github.com/steipete/CodexBar — oryginał macOS; logika providerów
- https://github.com/niccolo-sabato/claude-usage-widget — Python; pozycjonowanie
  widgetu na wolnym miejscu paska zadań Windows
- https://github.com/babakarto/CodexBar-Win — Python; prosty tray dla Claude+Codex
