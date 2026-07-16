# QuotaiX

Lekki widget na pasek zadań **Windows 10/11** pokazujący na żywo limity użycia
**Claude Code** i **OpenAI Codex** — żeby limit nie zaskakiwał w środku pracy.

- paski **5h** i **7d** dla Claude Code (procent zużycia + odliczanie do resetu),
- analogiczne okna (sesyjne + tygodniowe) dla Codexa,
- ikony w trayu z badge % zużycia okna 5h (Claude = kwadrat, Codex = koło),
- kolory ostrzegawcze: 🟢 < 70 %, 🟡 70–90 %, 🔴 > 90 %,
- licznik aktywnych sesji Claude Code (⚡n, opcjonalne hooki),
- zero telemetrii — jedyne połączenia sieciowe to endpointy usage
  Anthropic i OpenAI/ChatGPT.

## Instalacja

### Wymagania wstępne

QuotaiX **nie ma własnego logowania** — czyta credentiale zapisane przez
oficjalne CLI. Zanim uruchomisz aplikację, zaloguj się przynajmniej w jednym:

```
claude   # Claude Code CLI — utworzy ~/.claude/.credentials.json
codex    # Codex CLI — utworzy ~/.codex/auth.json
```

### Wariant A: gotowy plik z Releases (zalecany)

1. Wejdź na stronę [Releases](../../releases) i pobierz `QuotaiX-vX.Y.Z.exe`
   z najnowszego wydania.
2. (Opcjonalnie) zweryfikuj sumę kontrolną z dołączonego pliku `.sha256`:
   `certutil -hashfile QuotaiX-vX.Y.Z.exe SHA256`.
3. Przenieś plik w docelowe miejsce (np. `C:\Tools\QuotaiX\`) i uruchom.
4. Aplikacja pojawi się jako ikony w trayu i widget na pasku zadań.
5. Żeby startowała z systemem: prawy klik na ikonę tray →
   **Start z Windows**.

> **Uwaga — antywirusy.** Pliki budowane PyInstallerem (`--onefile`) bywają
> błędnie flagowane przez niektóre antywirusy (znany false-positive, dotyczy
> wielu projektów open source w Pythonie). Build jest w całości wykonywany
> przez GitHub Actions z tego repozytorium — każde wydanie ma dołączony hash
> SHA-256. Jeśli nie chcesz ufać binarce, użyj wariantu B.

### Wariant B: uruchomienie ze źródeł

Wymagany Python 3.11+.

```
git clone https://github.com/jacekm-devj/QuotaiX.git
cd QuotaiX
pip install -r requirements.txt
python -m src.main
```

Do autostartu ze źródeł służy ten sam przełącznik **Start z Windows** —
wpis w rejestrze wskaże wtedy `pythonw.exe` + `run_quotaix.py`.

### Pierwsze uruchomienie — szybki test

```
python -m src.main --cli
```

wypisze aktualne limity w konsoli (albo komunikat "niezalogowany", jeśli
brakuje credentiali). To najszybszy sposób sprawdzenia, że wszystko działa,
zanim odpalisz pełny widget.

## Jak to działa

### Skąd biorą się dane

**Wyłącznie z lokalnych credentiali CLI** — aplikacja niczego nie zapisuje
i nie loguje się samodzielnie:

| Provider | Credentiale | Endpoint usage |
|---|---|---|
| Claude Code | `~/.claude/.credentials.json` (także z dystrybucji WSL) | `api.anthropic.com/api/oauth/usage` |
| Codex | `$CODEX_HOME/auth.json` lub `~/.codex/auth.json` | `chatgpt.com/backend-api/wham/usage` |

Cykl odświeżania (domyślnie co 60 s, konfigurowalny z menu):

1. QuotaiX czyta token z pliku credentiali CLI.
2. Jeśli token wygasł — uruchamia w tle lokalne `claude`/`codex`, które samo
   go odświeża i nadpisuje plik; QuotaiX czyta plik ponownie. Aplikacja
   **nigdy** nie odświeża ani nie zapisuje tokenów samodzielnie.
3. Pyta endpoint usage o procent zużycia okien i czasy resetu.
   Dla Claude, gdy endpoint usage nie odpowiada, używa zapasowej ścieżki:
   nagłówków rate-limit ze zwykłego zapytania do Messages API.
4. Wynik trafia na ikony tray i widget. Błąd sieci nie crashuje aplikacji —
   widget pokazuje "?" i ponawia próby z rosnącym odstępem (backoff
   wykładniczy, maks. 15 min); stare wartości pozostają widoczne jako
   przygaszone.

### Elementy interfejsu

- **Widget na pasku zadań** — kompaktowy pasek z dwoma wierszami na
  providera: `5h ▓▓░ 34% 01:30` (procent + odliczanie hh:mm do resetu).
  Domyślnie siada na wolnym miejscu paska przy zegarze.
- **Ikony tray** — po jednej na włączonego providera; badge pokazuje %
  zużycia okna 5h, tooltip pełne wartości. **Lewy klik** pokazuje/ukrywa
  widget.
- **Menu kontekstowe** (prawy klik na tray lub widget): Odśwież, Modele
  (Claude/Codex on/off), Częstotliwość odświeżania, Monitor, Start
  z Windows, Reset pozycji, Zakończ.
- **Przeciąganie** — widget można przeciągnąć w dowolne miejsce; pozycja
  zapisuje się automatycznie, „Reset pozycji" przywraca domyślną.

Widget przeżywa restart `explorer.exe` (watchdog wykrywa zniknięcie paska
i osadza się ponownie) oraz zmiany rozdzielczości/monitorów
(`WM_DISPLAYCHANGE`). Obsługiwane są konfiguracje multi-monitor z różnym
DPI — monitor wybierasz z menu.

### Licznik aktywnych sesji (opcjonalny)

QuotaiX może pokazywać liczbę aktualnie działających sesji Claude Code
(⚡n na widgecie). Wymaga to dopisania hooków do `~/.claude/settings.json` —
instrukcja w [hooks/README.md](hooks/README.md). Bez hooków licznik po
prostu się nie pokazuje.

### Pliki konfiguracyjne i logi

| Co | Gdzie |
|---|---|
| Ustawienia | `%APPDATA%/QuotaiX/settings.json` |
| Aktywne sesje | `%APPDATA%/QuotaiX/sessions.json` |
| Log | `%TEMP%/quotaix.log` |

Przydatne flagi uruchomieniowe:

```
python -m src.main --cli      # jednorazowy wydruk limitów w konsoli
python -m src.main --diagnose # szczegółowy log diagnostyczny
python -m src.main --version  # numer wersji
```

Flaga `attach_to_taskbar` w settings.json (domyślnie `false`) włącza
eksperymentalne osadzenie widgetu wewnątrz paska (`SetParent`) — działa
dobrze na Win10; na Win11 zostaw overlay.

## Wydawanie nowej wersji

Release buduje GitHub Actions (Windows, PyInstaller `--onefile --noconsole`)
i publikuje `QuotaiX-vX.Y.Z.exe` + sumę SHA-256 z automatycznymi release
notes. Procedura:

1. Podbij numer w [`src/version.py`](src/version.py) (np. `0.2.0`),
   scommituj i wypchnij na `main`.
2. Uruchom wydanie — jednym z dwóch sposobów:
   - **Z przeglądarki:** zakładka **Actions → Release → Run workflow**,
     wpisz numer wersji (np. `0.2.0`). Workflow sam utworzy tag `v0.2.0`
     i release.
   - **Z terminala:** `git tag v0.2.0 && git push origin v0.2.0`.
3. Workflow odmówi wydania, jeśli tag nie zgadza się z `src/version.py` —
   to zabezpieczenie przed wydaniem binarki z błędnym numerem.

## Rozwój

```
pip install -r requirements-dev.txt
python -m pytest tests/
```

Struktura: `src/providers/` to czysta logika (bez UI — będzie przenoszona
do wersji iOS), `src/ui/` to PySide6 + win32, `src/core/` to poller,
harmonogram i ustawienia. Szczegóły architektury: `CLAUDE.md` i `SPEC.md`.
Testy jednostkowe (parsowanie odpowiedzi, harmonogram, hooki) nie wymagają
PySide6 ani Windows — CI odpala je na Ubuntu i Windows przy każdym pushu.

## Podziękowania

Wzorce i format endpointów usage pochodzą z:
[CodeZeno/Claude-Code-Usage-Monitor](https://github.com/CodeZeno/Claude-Code-Usage-Monitor),
[steipete/CodexBar](https://github.com/steipete/CodexBar),
[niccolo-sabato/claude-usage-widget](https://github.com/niccolo-sabato/claude-usage-widget).
