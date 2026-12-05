# Înregistrarea meciurilor — plan de implementare

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pentru fiecare joc jucat pe un server străin, un folder cu tot stream-ul botului, capturi REST pe tick, (opțional) datele de spectator și logurile botului din acel joc.

**Architecture:** Un flag `--record-raw` în bot pentru stream-ul brut; un proces separat `tools/recorder.py` cu logică pură izolată (`GameTracker`, `filter_bot_lines`) testată cu `unittest`.

**Tech Stack:** Python 3.11+, `requests`, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-inregistrare-meciuri-design.md`

## Global Constraints
- Niciun apel `/admin/...`; niciun al doilea stream cu cheia echipei.
- `--record-raw` implicit oprit; fără efect asupra deciziilor.
- Cod și comentarii în engleză; documentație în română.

## Review Focus
1. Server care repornește jocul cu același nume (LOBBY după FINISHED) ⇒ folder nou, nu suprascrierea celui vechi.
2. Înregistrator pornit în mijlocul unui joc ⇒ deschide folder și continuă, fără erori.
3. Server inaccesibil temporar ⇒ înregistratorul reîncearcă, nu se oprește.
4. Loguri de bot care conțin mai multe jocuri ⇒ se copiază doar liniile din intervalul jocului.
5. Fără cheie de spectator ⇒ nu încearcă `/stores/{id}` pentru stocul altora și nu deschide stream.

### Task 1: `--record-raw` în bot
**Files:** Modify `spicebot/spicebot/__main__.py`, `spicebot/spicebot/bot.py`.
- [ ] `Bot.__init__(..., record_raw: bool = False)`; dacă e pornit, deschide `<log_dir>/<label>_<stamp>.events.jsonl` și în `run()`, pentru fiecare `(name, data, recv)` scos din coadă, scrie `{"t": recv/1000, "event": name, "data": data}` (flush pe linie).
- [ ] Argument `--record-raw` (`store_true`) în `__main__.py`.
- [ ] Commit.

### Task 2: logica pură a înregistratorului + teste
**Files:** Create `spicebot/tools/recorder.py`, `spicebot/tests/__init__.py`, `spicebot/tests/test_recorder.py`.
- `GameTracker.update(state: dict, now: float) -> list[str]` întoarce acțiuni dintre `"new_game"`, `"snapshot"`, `"finished"`.
- `filter_bot_lines(lines: Iterable[str], t0: float, t1: float) -> list[str]`.
- `game_folder_name(start: float, game_name: str | None) -> str`.
- [ ] Teste: joc nou la schimbarea `gameName`/`mapId`; joc nou la LOBBY după FINISHED; snapshot la tick nou, la schimbare de fază, la schimbare de proprietar în AUCTION, nu la starea identică; `finished` o singură dată; filtrare pe interval; linii invalide ignorate.
- [ ] Implementare, teste PASS, commit.

### Task 3: bucla înregistratorului
**Files:** Modify `spicebot/tools/recorder.py`, `.gitignore`.
- [ ] CLI din spec; bucla de poll cu `RestClient`; scrierea `meta.json`, `snapshots.jsonl`, `final.json`, `bot/`, `theirs/`; stream de spectator cu `SseClient` într-un fir care scrie în `events.jsonl` al jocului curent; reîncercare la erori de rețea.
- [ ] `recordings/` în `.gitignore`. Commit.

### Task 4: probă locală și documentare
- [ ] Server local, meci scurt cu `tools/match.py` + bot extern cu `--record-raw` + înregistrator cu cheia de spectator de demo; verifică folderul jocului.
- [ ] Secțiune în `spicebot/README.md` și în `strategie/03_CUM_FUNCTIONEAZA_BOTUL.md`. Commit.
