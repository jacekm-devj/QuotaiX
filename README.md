# QuotaiX

Lekki widget na pasek zadań **Windows 10/11** pokazujący na żywo limity użycia
**Claude Code** i **OpenAI Codex** — żeby limit nie zaskakiwał w środku pracy.

- paski **5h** i **7d** dla Claude Code (procent zużycia + odliczanie do resetu),
- analogiczne okna (sesyjne + tygodniowe) dla Codexa,
- ikony w trayu z badge % zużycia okna 5h,
- kolory ostrzegawcze: 🟢 < 70 %, 🟡 70–90 %, 🔴 > 90 %,
- licznik aktywnych sesji Claude Code (opcjonalne hooki),
- zero telemetrii — jedyne połączenia sieciowe to endpointy usage
  Anthropic i OpenAI/ChatGPT.

## Skąd aplikacja bierze dane

**Wyłącznie z lokalnych credentiali CLI** — aplikacja niczego nie zapisuje
i nie loguje się samodzielnie:

| Provider | Credentiale | Endpoint |
|---|---|---|
| Claude Code | `~/.claude/.credentials.json` (także WSL) | `api.anthropic.com/api/oauth/usage` |
| Codex | `$CODEX_HOME/auth.json` lub `~/.codex/auth.json` | `chatgpt.com/backend-api/wham/usage` |

Musisz być zalogowany w `claude` i/lub `codex` CLI. Gdy token wygaśnie,
QuotaiX uruchamia w tle lokalne CLI, które samo go odświeża.

## Instalacja

### Wariant A: gotowy plik (release)

1. Pobierz `QuotaiX.exe` z [Releases](../../releases).
2. Uruchom. Aplikacja pojawi się w trayu i jako widget na pasku zadań.

> **Uwaga — antywirusy.** Pliki budowane PyInstallerem (`--onefile`) bywają
> błędnie flagowane przez niektóre antywirusy (znany false-positive,
> dotyczy wielu projektów open source w Pythonie). Build jest w 100 %
> odtwarzalny przez GitHub Actions z tego repozytorium — możesz porównać
> hash z artefaktem release. Jeśli nie chcesz ufać binarce, użyj wariantu B.

### Wariant B: uruchomienie ze źródeł

```
git clone https://github.com/jacekm-devj/QuotaiX.git
cd QuotaiX
pip install -r requirements.txt
python -m src.main
```

Wymagany Python 3.11+.

## Użycie

```
python -m src.main            # pełny widget + tray
python -m src.main --cli      # jednorazowy wydruk limitów w konsoli
python -m src.main --diagnose # szczegółowy log diagnostyczny
```

- **Lewy klik na ikonę tray** — pokaż/ukryj widget.
- **Prawy klik (tray lub widget)** — menu: Odśwież, Modele (Claude/Codex),
  Częstotliwość odświeżania, Monitor, Start z Windows, Reset pozycji, Zakończ.
- **Przeciągnij widget** — pozycja zapisuje się automatycznie
  (Reset pozycji przywraca domyślną: przy zegarze).

## Licznik aktywnych sesji (opcjonalny)

QuotaiX może pokazywać liczbę aktualnie działających sesji Claude Code
(⚡n na widgecie). Wymaga to dopisania hooków do `~/.claude/settings.json` —
instrukcja w [hooks/README.md](hooks/README.md).

## Konfiguracja i logi

| Co | Gdzie |
|---|---|
| Ustawienia | `%APPDATA%/QuotaiX/settings.json` |
| Aktywne sesje | `%APPDATA%/QuotaiX/sessions.json` |
| Log | `%TEMP%/quotaix.log` |

Flaga `attach_to_taskbar` w settings.json (domyślnie `false`) włącza
eksperymentalne osadzenie widgetu wewnątrz paska (`SetParent`) — działa
dobrze na Win10; na Win11 zostaw overlay.

## Rozwój

```
pip install -r requirements-dev.txt
python -m pytest tests/
```

Struktura: `src/providers/` to czysta logika (bez UI — będzie przenoszona
do wersji iOS), `src/ui/` to PySide6 + win32, `src/core/` to poller,
harmonogram i ustawienia. Szczegóły architektury: `CLAUDE.md` i `SPEC.md`.

## Podziękowania

Wzorce i format endpointów usage pochodzą z:
[CodeZeno/Claude-Code-Usage-Monitor](https://github.com/CodeZeno/Claude-Code-Usage-Monitor),
[steipete/CodexBar](https://github.com/steipete/CodexBar),
[niccolo-sabato/claude-usage-widget](https://github.com/niccolo-sabato/claude-usage-widget).
