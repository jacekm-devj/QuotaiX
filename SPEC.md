# SPEC.md — Specyfikacja: QuotaiX

## Cel

Zawsze widoczny wskaźnik limitów Claude Code i OpenAI Codex na pasku zadań
Windows 10/11 — żeby nie trzeba było otwierać terminala ani stron providerów,
i żeby limit nie zaskakiwał w środku pracy.

Wzorzec UX: CodeZeno/Claude-Code-Usage-Monitor (widget w pasku + ikony tray
z procentem), wzorzec logiki: steipete/CodexBar.

## Wymagania funkcjonalne

1. Pasek **5h** i **7d** dla Claude Code (procent zużycia okna).
2. Analogiczne paski dla Codex (okno sesyjne + tygodniowe) — możliwość
   włączenia/wyłączenia każdego providera niezależnie.
3. Odliczanie (hh:mm) do resetu każdego okna.
4. Ikona tray per włączony provider, z badge pokazującym % zużycia okna 5h;
   tooltip z pełnymi wartościami; lewy klik = pokaż/ukryj widget paska.
5. Menu kontekstowe (tray i widget): Odśwież, Modele (Claude/Codex on/off),
   Częstotliwość odświeżania, Start z Windows, Reset pozycji, Zakończ.
6. Kolory ostrzegawcze: zielony < 70%, żółty 70–90%, czerwony > 90%.
7. Odświeżanie w tle co N sekund (domyślnie 60; konfigurowalne).

## Źródła danych (twarde wymaganie)

### Claude Code
- Credentiale: `~/.claude/.credentials.json` → pole z tokenem OAuth
  (klucz `claudeAiOauth.accessToken`; zweryfikuj dokładną strukturę na
  lokalnym pliku użytkownika).
- Usage: autoryzowany endpoint usage Anthropic (Bearer token). Dokładny URL
  i format odpowiedzi wyciągnij z kodu CodeZeno/Claude-Code-Usage-Monitor.
- Fallback: jeśli endpoint usage niedostępny — odczyt nagłówków rate-limit
  ze zwykłego zapytania do Messages API (jak robi to CodeZeno).
- Wygasły token: uruchom lokalne `claude` w tle, żeby CLI odświeżyło token,
  potem przeczytaj plik ponownie. Nigdy nie zapisuj credentiali samodzielnie.
- Wsparcie WSL (etap 4): jeśli brak credentiali na Windows, spróbuj
  `\\wsl$\<distro>\home\<user>\.claude\.credentials.json`.

### Codex
- Credentiale: `$CODEX_HOME/auth.json`, fallback `~/.codex/auth.json`.
- Usage: endpoint usage/rate-limits ChatGPT/Codex — URL i format wyciągnij
  z CodeZeno lub steipete/CodexBar (CLI `codexbar usage -p codex`).
- Wygasły token: analogicznie, refresh przez lokalne `codex` CLI.

## Wymagania niefunkcjonalne

- Python 3.11+, PySide6, pywin32, requests. Jeden proces, niskie zużycie CPU.
- Zero telemetrii; sieć tylko do endpointów usage obu providerów.
- Ustawienia: `%APPDATA%/QuotaiX/settings.json`
  (pozycja widgetu, interwał, włączone modele, autostart, język w przyszłości).
- Log: `%TEMP%/quotaix.log`, flaga `--diagnose`.
- Dystrybucja (etap 5): PyInstaller `--onefile --noconsole`; udokumentuj w
  README znane false-positive antywirusów i alternatywę "run from source".

## Plan etapów

### Etap 1 — rdzeń danych (CLI, bez UI)
- `providers/claude.py`, `providers/codex.py`, wspólny model `UsageSnapshot`
  (session_pct, weekly_pct, session_resets_at, weekly_resets_at, raw).
- `python -m src.main --cli` drukuje limity obu providerów w konsoli.
- Testy jednostkowe parsowania odpowiedzi (na zapisanych fixture'ach JSON).
- Definition of done: poprawne wartości zgodne z `claude /usage` i statusem Codexa.

### Etap 2 — tray
- QSystemTrayIcon per provider; badge % rysowany dynamicznie (QPainter).
- Tooltip, menu kontekstowe, wątek pollera (QThread) z backoffem.
- Definition of done: apka żyje w trayu, wartości aktualizują się same.

### Etap 3 — widget na pasku zadań (kluczowy etap)
- Frameless okno PySide6: `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint`
  + styl `WS_EX_TOOLWINDOW` (poza Alt+Tab).
- `win32_taskbar.py`: znajdź `Shell_TrayWnd` (i `Shell_SecondaryTrayWnd` dla
  dodatkowych monitorów), odczytaj prostokąt, umieść widget nad wolnym
  fragmentem paska. Podejście podstawowe: **overlay** (okno topmost
  pozycjonowane na pasku). Podejście opcjonalne za flagą w settings:
  `SetParent` do Shell_TrayWnd (działa dobrze na Win10; na Win11 zostaw overlay).
- Obsłuż: `SetProcessDpiAwareness` (per-monitor DPI), `WM_DISPLAYCHANGE`
  (zmiana rozdzielczości/monitorów), restart `explorer.exe` (wykryj zniknięcie
  Shell_TrayWnd i osadź ponownie), przeciąganie widgetu i zapis pozycji.
- Definition of done: widget stabilnie siedzi na pasku na konfiguracji
  multi-monitor z różnym DPI, przeżywa restart explorera.

### Etap 4 — dopracowanie
- Autostart (klucz Run w rejestrze), wybór monitora, interwał z menu,
  wsparcie credentiali z WSL, obsługa braku zalogowania (stan "zaloguj się
  w claude/codex CLI" zamiast błędu).

### Etap 5 — dystrybucja
- Build PyInstaller, GitHub Actions release, README z instrukcją.

### Etap 6 (przyszłość) — aktywne sesje
- Hooki Claude Code (SessionStart / Stop / Notification) dopisują stan do
  `%APPDATA%/QuotaiX/sessions.json`; widget pokazuje liczbę
  aktywnych sesji i ich projekty. Architektura hooków analogiczna do
  istniejącego projektu toast-notifier użytkownika.

## Poza zakresem (nie implementuj)
- Cookies przeglądarki i jakiekolwiek własne logowanie.
- Inne providery niż Claude i Codex (architektura providers/ ma jednak
  pozwolić na łatwe dodanie kolejnych).
- Śledzenie kosztów z logów JSONL (może wrócić później).
