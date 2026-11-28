# quake2-server-2: panel WWW do zarządzania serwerami Quake 2

## Kontekst
Obecne repo (`quake2-server`) to dojrzałe CLI (`./q2`, ~3300 linii Pythona i Basha). Konfiguracja to ręcznie pisane `.cfg` w `hosts/main/`. Na VPS trafia przez SSH i rsync, a serwery stoją w docker compose. Problemy:
- konfiguracja istnieje w trzech kopiach,
- cvary nie mają opisów ani domyślnych wartości,
- nie da się pobierać demek,
- mapy i q2stats trzeba wgrywać ręcznie,
- `q2_remote.py` to jeden ogromny dispatcher.

Cel: nowy projekt w `../quake2-server-2`, którym zarządza się **wyłącznie z przeglądarki**. Ustalenia:
- panel działa **lokalnie na PC**,
- na każdym VPS stoi **lekki agent**,
- stack to **FastAPI + SvelteKit**,
- obecna konfiguracja zostanie **zaimportowana**.

Zasada główna: **panel trzyma stan docelowy, agent tylko wykonuje.** Panel sam generuje pliki, porównuje je z tym, co raportuje agent (różnice i drift), a po kliknięciu je wdraża.

## Architektura
```
PC: przeglądarka ─► panel (FastAPI + SPA, 127.0.0.1:8770, SQLite)
                     │  tunel SSH (asyncssh, port-forward) + token agenta
VPS: agent (kontener, 127.0.0.1:7070) ─► docker (gry, nginx z plikami), /opt/q2
```
- Agent nigdy nie jest wystawiony publicznie. Panel otwiera tunel SSH do każdego hosta przy starcie i automatycznie go wznawia. SSH służy tylko do bootstrapu i jako transport.
- Agent jest „głupi” i ma stabilne API. Cała logika (szablony, render, diff) siedzi w panelu.

## Układ repo `../quake2-server-2`
```
panel/      backend FastAPI: models (SQLModel/SQLite), catalog, render, diff, agent_client, importer, secrets
web/        SvelteKit (adapter-static, serwowany przez panel), sidebar + zakładki
agent/      FastAPI agent + Dockerfile (docker socket, /opt/q2)
q2lib/      wspólny kod: zapytanie UDP o status, rcon, parsowanie .filelist/pkz
catalog/    YAML: komponenty (mody), definicje cvarów z opisami, szablony
images/     Dockerfile'e silnika i modów (port obecnego Dockerfile)
tests/      pytest (render golden, diff, agent) + Playwright smoke
q2panel     skrypt startowy (uv run …) – otwiera przeglądarkę
```

## Model danych (SQLite, panel)
- **Host**: nazwa, IP, użytkownik i klucz SSH, dostawca, notatki, token agenta, wersja agenta.
- **Component**: q2pro, q2admin, opentdm, openffa i kolejne. Zawiera repo git, ref, przepis budowania i zależności (np. opentdm wymaga q2admin).
- **Template**: mod plus nadpisane wartości cvarów. Przykłady: „OpenTDM 1v1”, „TDM 4v4”, „FFA public”, „FFA instagib turniej”.
- **Server**: host, mod, szablon, nazwa, port (panel podpowiada wolny), mapa startowa, rotacja map, q2stats, włączony/wyłączony.
- **Secret**: rcon, reserved, admin, lrcon, sv_password, token q2stats. Szyfrowane Fernetem, klucz w `~/.config/q2panel/key`.
- **Asset**: plik mapy lub zasobu (sha256, rozmiar, ścieżka w baseq2), przypisany do hostów.
- **Revision**: każde wdrożenie to rewizja (snapshot zrenderowanego pakietu). Rollback = ponowne wdrożenie starej rewizji.

**Warstwy cvarów:** domyślne z katalogu → globalne → host → szablon → serwer. UI przy każdej wartości pokazuje, skąd pochodzi, i ma przycisk „przywróć dziedziczoną”.

## Katalog cvarów (`catalog/*.yaml`)
Przykład wpisu:
```yaml
- name: sv_mvd_maxmaps
  component: q2pro
  type: int        # int|float|bool|string|enum|flags
  default: 1
  range: [0, 100]
  category: Demka
  desc: "Ile map z rzędu nagrywać do jednego pliku MVD"
  restart: map     # none|map|server – co trzeba zrobić, żeby zmiana zadziałała
  secret: false
```
- Formularze w UI są generowane z katalogu: wyszukiwarka, grupy, filtr „tylko zmienione”, walidacja i opis przy każdym polu.
- Cvary spoza katalogu można dodać jako „własne”. Importer zgłasza takie cvary jako kandydatów do opisania.
- Na początek katalog powstaje z obecnych `.cfg`, dokumentacji Q2PRO i `g_*` z OpenTDM i OpenFFA. To ręczna praca, ale jednorazowa.

## Zakładki UI (sidebar)
1. **Status**
   - kafelki wszystkich serwerów: mapa, gracze (nick, frags, ping), uptime, wersja, CPU i RAM,
   - plakietka driftu („różni się od panelu”, „dostępna aktualizacja”),
   - odświeżanie na żywo przez WebSocket.
2. **Serwery**
   - lista i przycisk „Dodaj serwer”: wybór hosta, moda, szablonu i portu,
   - podzakładki każdego serwera: Ogólne, Cvary, Mapy (edytor rotacji z biblioteki assetów), Hasła (pokaż/ukryj/wygeneruj), q2stats, Demka, Logi (na żywo), Konsola rcon,
   - podzakładka **Szablony**: edycja presetów.
   - podzakładka **Mody**: lista komponentów i wersji, dodawanie z listy.
3. **Hostingi**
   - CRUD VPS-ów,
   - przycisk „Bootstrap”: jednorazowo po SSH instaluje docker, hardening (port z `vps-setup.sh`: UFW, ssh, unattended-upgrades) i agenta, potem generuje token,
   - stan tunelu i agenta, zasoby, wolne porty.
4. **Serwer plików**
   - upload drag & drop (.bsp/.pk3/.pkz/tekstury/sky), deduplikacja po sha256,
   - przypisanie do hostów i publikacja do nginx na VPS, z generowaniem `.filelist` i poprawkami dla R1Q2 (gzip off, brak pustych `.filelist`),
   - raport brakujących plików: mapy z rotacji bez pliku do pobrania.
5. **Wdrożenia** (badge z liczbą zmian)
   - globalny widok „co się zmieni” dla każdego hosta i serwera: unified diff plików, zmiany wersji, które kontenery zostaną zrestartowane,
   - przycisk „Wdroż”, historia rewizji, rollback.
6. **Aktualizacje**
   - `git ls-remote` dla komponentów pokazuje nowe tagi i commity,
   - kliknięcie uruchamia build obrazu na agencie (log na żywo), a potem restart serwerów, gdy są puste.

## Render → diff → apply
- `panel/render.py`: deterministycznie z modelu buduje pakiet dla hosta. W pakiecie są:
  - `compose.yml`,
  - `servers/<name>/server.cfg` (jeden spłaszczony plik z komentarzami źródła warstwy),
  - `secrets.cfg` (0600),
  - listy map,
  - konfiguracja q2stats,
  - konfiguracja nginx.
- Agent `GET /state` zwraca hashe i treść zarządzanych plików, obrazy i commity kontenerów, stan compose. Panel liczy diff (`difflib`) i drift.
- Agent `POST /apply` dostaje pakiet i robi kolejno:
  1. zapis atomowy z kopią poprzedniej wersji,
  2. `docker compose up -d` tylko dla zmienionych usług,
  3. sprawdzenie, czy na serwerze są gracze. Jeśli są, zmiana czeka na opróżnienie serwera (agent pilnuje i zrestartuje, gdy serwer się zwolni) albo wchodzi przy „Wymuś”,
  4. przy zmianach typu `restart: map` wystarczy rcon `map` zamiast restartu kontenera.
- Kontenery dostają te same zabezpieczenia co teraz: read-only, cap_drop, limity zasobów, jeden port UDP.

## API agenta (krótko)
- `/health`, `/state`, `/apply`, `/rollback`,
- `/status` (UDP, używa q2lib), `/rcon`, `/logs` (WS),
- `/demos` (lista, pobieranie streamem przez tunel, zip zbiorczy, usuwanie, retencja),
- `/assets` (upload chunkami, publish),
- `/build` (WS z logiem), `/metrics`.

## Do przeniesienia z obecnego repo
- Zapytanie UDP o status: `game_info`/`game_query` z `scripts/q2_remote.py` → `q2lib/status.py`.
- Rcon: `scripts/q2_live.py` → `q2lib/rcon.py`.
- Publikacja downloadów i poprawki R1Q2: `scripts/q2_downloads.py` → `agent/downloads.py`.
- Przycinanie demek: `prune-demos` z `q2_remote.py`.
- Walidacja konfiguracji: reguły z `q2_check.py` i `q2_servers.py` (wykrywanie sekretów w publicznych plikach) → walidacja w panelu.
- Budowanie obrazów: `Dockerfile` (dwa etapy, przypięte digesty, rozwiązywanie refów na commity) → `images/`, bez zdublowanego bloku apt.
- Hardening: odpowiednie fragmenty `scripts/vps-setup.sh` → bootstrap.
- Obejście fsfreeze z OVH (commit 55eef73) zostaje uwzględnione.

## Import i migracja
- `panel/importer.py` wczytuje z `../quake2-server/hosts/main/` i `.q2/hosts.json`:
  - `servers.json`, `versions.env`, łańcuch `exec` z `.cfg` (spłaszczony do warstw: wspólne → szablon, `serverN.cfg` → nadpisania serwera),
  - listy map, flagi q2stats.
- Sekrety importer pobiera jednorazowo z VPS przez agenta.
- Agent pracuje w **nowym katalogu `/opt/q2`** i nie dotyka `/home/debian/q2pro-server`.
- Przejęcie serwerów:
  1. „Porównaj”: zrenderowane cfg kontra obecne na VPS. Muszą być semantycznie równe.
  2. Zatrzymanie starego compose.
  3. Start nowego na tych samych portach.
  4. Jeśli coś pójdzie źle, wracamy do starego compose.

## Etapy
1. **M1:** szkielet (uv, FastAPI, SvelteKit, sidebar), Hostingi, bootstrap agenta, tunel, Status tylko do odczytu.
2. **M2:** katalog cvarów, szablony, Serwery, render, import, widok różnic (bez wdrażania).
3. **M3:** apply i rollback, hasła, mody i aktualizacje z budowaniem obrazów, przejęcie serwerów.
4. **M4:** serwer plików (upload, publish, raport braków) i demka (lista, pobieranie, retencja).
5. **M5:** logi na żywo, konsola rcon, restart przy pustym serwerze, metryki.

## Weryfikacja
- `pytest`:
  - test golden renderu: import `hosts/main` → render → porównanie ze spłaszczonymi obecnymi cfg (te same cvary i wartości),
  - testy diffu i warstw,
  - testy q2lib na pakietach przechwyconych z prawdziwego serwera.
- Agent: testy integracyjne z „fałszywym VPS-em”, czyli kontenerem Debiana z sshd i dockerem (jak fixtures w obecnym `tests/`). Scenariusz: bootstrap → apply → status → rollback.
- Playwright smoke: dodanie hosta, dodanie serwera z szablonu, zmiana cvaru, podgląd diffu, wdrożenie, pobranie demka.
- Na koniec ręcznie na prawdziwym VPS: przejęcie jednego serwera (np. openffa2), połączenie klientem Q2PRO i R1Q2, test pobierania mapy po HTTP.
